"""
Clock-In — Automated Encrypted MongoDB Backup Utility (Phase 1C).
- Uses least-privilege BACKUP_MONGO_URL (falls back to MONGO_URL if unset).
- Exports all non-system collections with BSON type fidelity (bson.json_util).
- Compresses (gzip) and encrypts (Fernet AES-128-CBC + HMAC-SHA256) via BACKUP_ENCRYPTION_KEY.
- Uploads to a DEDICATED private backup R2 bucket using separate BACKUP_S3_* credentials
  (strictly isolated from app file storage S3_BUCKET / clockin-prod-private).
- Enforces 30-day retention pruning on both local disk and remote R2 `backups/` prefix.
- Sends failure alerts over HTTPS via Resend API (mail.redether.tech) when configured.
- Records non-sensitive backup status metadata for Super Admin health monitoring.

Usage (Render Daily Cron Job at 2:00 AM IST = `30 20 * * *` UTC):
  python scripts/backup_db.py --upload-r2 --retention-days 30
"""
from __future__ import annotations

import argparse
import gzip
import hashlib
import json
import os
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import requests
from bson import json_util
from cryptography.fernet import Fernet
from dotenv import load_dotenv
from pymongo import MongoClient

ROOT_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT_DIR))
load_dotenv(ROOT_DIR / ".env")


class BackupR2Client:
    """Dedicated Cloudflare R2 / S3 client scoped exclusively to BACKUP_S3_* credentials & bucket."""

    def __init__(self) -> None:
        self.bucket = (os.environ.get("BACKUP_S3_BUCKET") or "").strip()
        endpoint = (os.environ.get("BACKUP_S3_ENDPOINT_URL") or "").strip()
        access_key = (os.environ.get("BACKUP_S3_ACCESS_KEY_ID") or "").strip()
        secret_key = (os.environ.get("BACKUP_S3_SECRET_ACCESS_KEY") or "").strip()
        region = (os.environ.get("BACKUP_S3_REGION") or "auto").strip()

        if not all([self.bucket, endpoint, access_key, secret_key]):
            raise RuntimeError(
                "Dedicated backup storage credentials are incomplete. Required: "
                "BACKUP_S3_BUCKET, BACKUP_S3_ENDPOINT_URL, BACKUP_S3_ACCESS_KEY_ID, BACKUP_S3_SECRET_ACCESS_KEY."
            )

        app_bucket = (os.environ.get("S3_BUCKET") or "").strip()
        if app_bucket and self.bucket == app_bucket:
            raise RuntimeError(
                f"BACKUP_S3_BUCKET ('{self.bucket}') must be separate from production file bucket S3_BUCKET ('{app_bucket}')."
            )

        import boto3

        self.client = boto3.client(
            "s3",
            endpoint_url=endpoint,
            aws_access_key_id=access_key,
            aws_secret_access_key=secret_key,
            region_name=region,
        )

    def put_bytes(self, key: str, data: bytes, content_type: str) -> None:
        self.client.put_object(Bucket=self.bucket, Key=key, Body=data, ContentType=content_type)

    def get_bytes(self, key: str) -> bytes:
        resp = self.client.get_object(Bucket=self.bucket, Key=key)
        return resp["Body"].read()

    def prune_older_than(self, prefix: str, retention_days: int) -> int:
        if retention_days <= 0:
            return 0
        cutoff = datetime.now(timezone.utc) - timedelta(days=retention_days)
        deleted = 0
        paginator = self.client.get_paginator("list_objects_v2")
        for page in paginator.paginate(Bucket=self.bucket, Prefix=prefix):
            for obj in page.get("Contents", []):
                lm = obj.get("LastModified")
                if lm and lm < cutoff:
                    self.client.delete_object(Bucket=self.bucket, Key=obj["Key"])
                    deleted += 1
        return deleted


def _get_fernet(key_str: str | None = None) -> Fernet:
    raw_key = (key_str or os.environ.get("BACKUP_ENCRYPTION_KEY") or "").strip()
    if not raw_key:
        raise RuntimeError(
            "BACKUP_ENCRYPTION_KEY is required (generate one with: "
            "python -c 'from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())')"
        )
    return Fernet(raw_key.encode("utf-8"))


def encrypt_snapshot(collections_data: dict[str, list[dict[str, Any]]], key_str: str | None = None) -> tuple[bytes, str]:
    """Serialize collections with BSON fidelity, gzip, and Fernet-encrypt. Returns (ciphertext, sha256_hex)."""
    fernet = _get_fernet(key_str)
    serialized = json_util.dumps(collections_data).encode("utf-8")
    compressed = gzip.compress(serialized, compresslevel=6)
    encrypted = fernet.encrypt(compressed)
    digest = hashlib.sha256(encrypted).hexdigest()
    return encrypted, digest


def send_failure_alert(subject: str, error_detail: str) -> bool:
    """Dispatch failure alert over HTTPS via Resend API (port 443; compatible with Render Free & Paid)."""
    api_key = (os.environ.get("RESEND_API_KEY") or "").strip()
    alert_to = (os.environ.get("BACKUP_ALERT_EMAIL") or "").strip()
    alert_from = (os.environ.get("BACKUP_ALERT_FROM") or os.environ.get("SMTP_FROM") or "alerts@mail.redether.tech").strip()
    if not api_key or not alert_to:
        return False
    try:
        resp = requests.post(
            "https://api.resend.com/emails",
            headers={"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"},
            json={
                "from": alert_from,
                "to": [e.strip() for e in alert_to.split(",") if e.strip()],
                "subject": subject,
                "text": (
                    f"Clock-In Automated Backup Alert\n"
                    f"Timestamp (UTC): {datetime.now(timezone.utc).isoformat()}\n\n"
                    f"Error Detail:\n{error_detail}\n\n"
                    f"Action Required: Inspect Render Cron Job logs and verify MongoDB Atlas / R2 connectivity."
                ),
            },
            timeout=15,
        )
        return resp.status_code in (200, 201, 202)
    except Exception:
        return False


def _record_meta_status(mongo_url: str, db_name: str, payload: dict[str, Any]) -> None:
    """Best-effort metadata write (gracefully skipped if backup user is strictly read-only)."""
    client = MongoClient(mongo_url, serverSelectionTimeoutMS=8000)
    try:
        client[db_name]["meta"].update_one(
            {"id": "latest_backup"},
            {"$set": {"id": "latest_backup", **payload}},
            upsert=True,
        )
    except Exception:
        pass
    finally:
        client.close()


def run_backup(
    mongo_url: str,
    db_name: str,
    output_dir: Path,
    key_str: str | None = None,
    upload_r2: bool = False,
    retention_days: int = 30,
    record_meta: bool = True,
    r2_client: BackupR2Client | None = None,
) -> dict[str, Any]:
    client = MongoClient(mongo_url, serverSelectionTimeoutMS=15000)
    try:
        database = client[db_name]
        coll_names = sorted(c for c in database.list_collection_names() if not c.startswith("system."))
        snapshot: dict[str, list[dict[str, Any]]] = {}
        counts: dict[str, int] = {}
        for cname in coll_names:
            docs = list(database[cname].find({}))
            snapshot[cname] = docs
            counts[cname] = len(docs)

        encrypted, sha256_hex = encrypt_snapshot(snapshot, key_str=key_str)
        ts = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
        output_dir.mkdir(parents=True, exist_ok=True)
        enc_path = output_dir / f"{db_name}_{ts}.bson.gz.enc"
        manifest_path = output_dir / f"{db_name}_{ts}.manifest.json"
        enc_path.write_bytes(encrypted)

        manifest: dict[str, Any] = {
            "backup_id": f"{db_name}_{ts}",
            "db_name": db_name,
            "status": "ok",
            "created_at": datetime.now(timezone.utc).isoformat(),
            "file": enc_path.name,
            "size_bytes": len(encrypted),
            "sha256": sha256_hex,
            "collection_counts": counts,
            "total_documents": sum(counts.values()),
            "uploaded_to_r2": False,
            "backup_bucket": None,
            "pruned_remote_objects": 0,
            "retention_days": retention_days,
        }

        if upload_r2:
            store = r2_client or BackupR2Client()
            store.put_bytes(f"backups/{enc_path.name}", encrypted, "application/octet-stream")
            manifest["uploaded_to_r2"] = True
            manifest["backup_bucket"] = store.bucket
            manifest["pruned_remote_objects"] = store.prune_older_than("backups/", retention_days)
            store.put_bytes(
                f"backups/{manifest_path.name}",
                json.dumps(manifest, indent=2).encode("utf-8"),
                "application/json",
            )

        manifest_path.write_text(json.dumps(manifest, indent=2), encoding="utf-8")

        # Retention pruning for local encrypted backups
        if retention_days > 0:
            cutoff = datetime.now(timezone.utc) - timedelta(days=retention_days)
            for p in output_dir.glob(f"{db_name}_*.bson.gz.enc"):
                mtime = datetime.fromtimestamp(p.stat().st_mtime, tz=timezone.utc)
                if mtime < cutoff:
                    p.unlink(missing_ok=True)
                    p.with_name(p.name.replace(".bson.gz.enc", ".manifest.json")).unlink(missing_ok=True)

        if record_meta:
            meta_url = (os.environ.get("MONGO_URL") or mongo_url).strip()
            _record_meta_status(meta_url, db_name, manifest)

        return {"enc_path": str(enc_path), "manifest_path": str(manifest_path), "manifest": manifest}
    finally:
        client.close()


def main() -> None:
    p = argparse.ArgumentParser(description="Clock-In encrypted MongoDB backup (Phase 1C)")
    p.add_argument("--mongo-url", default=(os.environ.get("BACKUP_MONGO_URL") or os.environ.get("MONGO_URL") or ""), help="Read-only backup MongoDB URI")
    p.add_argument("--db-name", default=os.environ.get("DB_NAME", ""), help="Source database name")
    p.add_argument("--output-dir", default=os.environ.get("BACKUP_DIR") or str(ROOT_DIR / "backups"), help="Local backup directory")
    p.add_argument("--upload-r2", action="store_true", help="Upload encrypted backup to dedicated BACKUP_S3_BUCKET")
    p.add_argument("--no-record-meta", action="store_true", help="Skip writing backup status into db.meta (strictly read-only DB mode)")
    p.add_argument("--retention-days", type=int, default=int(os.environ.get("BACKUP_RETENTION_DAYS", "30")))
    args = p.parse_args()

    if not args.mongo_url or not args.db_name:
        msg = "BACKUP_MONGO_URL (or MONGO_URL) and DB_NAME must be configured."
        send_failure_alert("[Clock-In] Backup FAILED: Missing DB Configuration", msg)
        raise SystemExit(f"ERROR: {msg}")

    try:
        res = run_backup(
            mongo_url=args.mongo_url,
            db_name=args.db_name,
            output_dir=Path(args.output_dir),
            upload_r2=args.upload_r2,
            retention_days=args.retention_days,
            record_meta=not args.no_record_meta,
        )
        print(json.dumps(res["manifest"], indent=2))
    except Exception as exc:
        err_text = f"{type(exc).__name__}: {exc}"
        if not args.no_record_meta and os.environ.get("MONGO_URL"):
            _record_meta_status(
                os.environ["MONGO_URL"],
                args.db_name,
                {"status": "failed", "last_error": err_text[:400], "failed_at": datetime.now(timezone.utc).isoformat()},
            )
        send_failure_alert(f"[Clock-In] Automated Backup FAILED ({args.db_name})", err_text)
        raise SystemExit(f"BACKUP FAILED: {err_text}")


if __name__ == "__main__":
    main()
