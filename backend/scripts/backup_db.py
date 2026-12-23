"""
Clock-In — Automated Encrypted MongoDB Backup Utility (Phase 1C).
- Uses least-privilege BACKUP_MONGO_URL (falls back to MONGO_URL if unset).
- Exports all non-system collections with BSON type fidelity (bson.json_util).
- Compresses (gzip) and encrypts (Fernet AES-128-CBC + HMAC-SHA256) via BACKUP_ENCRYPTION_KEY.
- Uploads to a DEDICATED private backup R2 bucket using separate BACKUP_S3_* credentials
  (strictly isolated from app file storage S3_BUCKET / clockin-prod-private).
- Validates Cloudflare R2 endpoint format (blocks appended bucket paths / invalid URLs) and enforces
  SigV4 + path-style addressing for R2 compatibility (including EU/FedRAMP jurisdictions).
- Verifies uploaded objects via HeadObject before running 30-day retention cleanup.
- Sends failure alerts over HTTPS via Resend API (mail.redether.tech) when configured.

Usage (Render Daily Cron Job at 2:00 AM IST = `30 20 * * *` UTC):
  python scripts/backup_db.py --upload-r2 --retention-days 30 --no-record-meta
  python scripts/backup_db.py --test-r2
"""
from __future__ import annotations

import argparse
import gzip
import hashlib
import json
import logging
import os
import re
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

import requests
from bson import json_util
from cryptography.fernet import Fernet
from dotenv import load_dotenv
from pymongo import MongoClient

ROOT_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT_DIR))
load_dotenv(ROOT_DIR / ".env")

logging.basicConfig(level=logging.INFO, format="%(asctime)s [backup] %(levelname)s %(message)s")
log = logging.getLogger("clockin.backup")

_BUCKET_RE = re.compile(r"^[a-z0-9][a-z0-9\-]{1,61}[a-z0-9]$")


def validate_r2_endpoint(endpoint: str, bucket: str) -> tuple[str, str]:
    """
    Validate and normalize a Cloudflare R2 / S3 endpoint URL.
    Returns (normalized_endpoint, jurisdiction).
    Rejects endpoints with appended bucket names/paths (the #1 cause of R2 ListObjectsV2 NoSuchKey).
    """
    raw = (endpoint or "").strip()
    parsed = urlparse(raw)
    if parsed.scheme != "https" or not parsed.netloc:
        raise RuntimeError(
            "Invalid BACKUP_S3_ENDPOINT_URL: must be a valid https:// account-level endpoint "
            "(e.g. https://<CLOUDFLARE_ACCOUNT_ID>.r2.cloudflarestorage.com)."
        )
    if parsed.query or parsed.fragment:
        raise RuntimeError(
            "Invalid BACKUP_S3_ENDPOINT_URL: must not contain query parameters or URL fragments."
        )
    extra_path = parsed.path.strip("/")
    if extra_path:
        raise RuntimeError(
            f"Invalid BACKUP_S3_ENDPOINT_URL: endpoint must NOT include a bucket name or path ('/{extra_path}'). "
            f"Remove '/{extra_path}' and use only 'https://{parsed.netloc}' — "
            f"the bucket name ('{bucket}') belongs exclusively in BACKUP_S3_BUCKET."
        )
    host = parsed.netloc.lower()
    if host.startswith(f"{bucket.lower()}."):
        raise RuntimeError(
            f"Invalid BACKUP_S3_ENDPOINT_URL: do not prepend bucket name '{bucket}.' to the R2 endpoint host. "
            "Use the account-level host 'https://<CLOUDFLARE_ACCOUNT_ID>.r2.cloudflarestorage.com'."
        )
    if ".eu.r2.cloudflarestorage.com" in host:
        jurisdiction = "eu"
    elif ".fedramp.r2.cloudflarestorage.com" in host:
        jurisdiction = "fedramp"
    elif ".r2.cloudflarestorage.com" in host:
        jurisdiction = "default"
    else:
        jurisdiction = "custom_s3"
    return f"https://{parsed.netloc}", jurisdiction


def _mask_endpoint_host(endpoint: str) -> str:
    host = urlparse(endpoint).netloc
    parts = host.split(".")
    if len(parts) >= 3 and len(parts[0]) > 6:
        parts[0] = f"{parts[0][:4]}...{parts[0][-4:]}"
    return ".".join(parts)


class BackupR2Client:
    """Dedicated Cloudflare R2 / S3 client scoped exclusively to BACKUP_S3_* credentials & bucket."""

    def __init__(self) -> None:
        self.bucket = (os.environ.get("BACKUP_S3_BUCKET") or "").strip()
        raw_endpoint = (os.environ.get("BACKUP_S3_ENDPOINT_URL") or "").strip()
        access_key = (os.environ.get("BACKUP_S3_ACCESS_KEY_ID") or "").strip()
        secret_key = (os.environ.get("BACKUP_S3_SECRET_ACCESS_KEY") or "").strip()
        self.region = (os.environ.get("BACKUP_S3_REGION") or "auto").strip()

        if not all([self.bucket, raw_endpoint, access_key, secret_key]):
            raise RuntimeError(
                "Dedicated backup storage credentials are incomplete. Required: "
                "BACKUP_S3_BUCKET, BACKUP_S3_ENDPOINT_URL, BACKUP_S3_ACCESS_KEY_ID, BACKUP_S3_SECRET_ACCESS_KEY."
            )
        if not _BUCKET_RE.match(self.bucket):
            raise RuntimeError(
                f"Invalid BACKUP_S3_BUCKET '{self.bucket}': must be 3-63 lowercase letters, digits, or hyphens (no slashes)."
            )

        app_bucket = (os.environ.get("S3_BUCKET") or "").strip()
        if app_bucket and self.bucket == app_bucket:
            raise RuntimeError(
                f"BACKUP_S3_BUCKET ('{self.bucket}') must be separate from production file bucket S3_BUCKET ('{app_bucket}')."
            )

        self.endpoint, self.jurisdiction = validate_r2_endpoint(raw_endpoint, self.bucket)

        import boto3
        from botocore.config import Config

        log.info(
            "Initialized BackupR2Client bucket=%s host=%s jurisdiction=%s region=%s addressing_style=path",
            self.bucket,
            _mask_endpoint_host(self.endpoint),
            self.jurisdiction,
            self.region,
        )
        self.client = boto3.client(
            "s3",
            endpoint_url=self.endpoint,
            aws_access_key_id=access_key,
            aws_secret_access_key=secret_key,
            region_name=self.region,
            config=Config(
                signature_version="s3v4",
                s3={"addressing_style": "path"},
                retries={"max_attempts": 3, "mode": "standard"},
            ),
        )

    def put_bytes(self, key: str, data: bytes, content_type: str) -> None:
        self.client.put_object(Bucket=self.bucket, Key=key, Body=data, ContentType=content_type)

    def verify_object(self, key: str, expected_size: int) -> int:
        resp = self.client.head_object(Bucket=self.bucket, Key=key)
        actual_size = int(resp.get("ContentLength", -1))
        if actual_size != expected_size:
            raise RuntimeError(
                f"Uploaded object size mismatch for '{key}': expected={expected_size}, actual={actual_size}"
            )
        return actual_size

    def get_bytes(self, key: str) -> bytes:
        resp = self.client.get_object(Bucket=self.bucket, Key=key)
        return resp["Body"].read()

    def list_keys(self, prefix: str) -> list[dict[str, Any]]:
        items: list[dict[str, Any]] = []
        paginator = self.client.get_paginator("list_objects_v2")
        try:
            for page in paginator.paginate(Bucket=self.bucket, Prefix=prefix):
                contents = page.get("Contents") or []
                items.extend(contents)
        except Exception as exc:
            log.error(
                "ListObjectsV2 failed on bucket=%s prefix=%s host=%s jurisdiction=%s: %s",
                self.bucket,
                prefix,
                _mask_endpoint_host(getattr(self, "endpoint", "")),
                getattr(self, "jurisdiction", "unknown"),
                exc,
            )
            raise
        return items

    def delete_object(self, key: str) -> None:
        self.client.delete_object(Bucket=self.bucket, Key=key)

    def prune_older_than(self, prefix: str, retention_days: int) -> int:
        if retention_days <= 0:
            return 0
        cutoff = datetime.now(timezone.utc) - timedelta(days=retention_days)
        objects = self.list_keys(prefix)
        if not objects:
            log.info("Retention cleanup: bucket=%s prefix=%s has 0 objects; nothing to prune.", self.bucket, prefix)
            return 0
        deleted = 0
        for obj in objects:
            lm = obj.get("LastModified")
            if lm and lm < cutoff:
                self.delete_object(obj["Key"])
                deleted += 1
        log.info(
            "Retention cleanup complete: bucket=%s prefix=%s scanned=%d pruned=%d retention_days=%d",
            self.bucket,
            prefix,
            len(objects),
            deleted,
            retention_days,
        )
        return deleted


def run_r2_integration_test(r2_client: BackupR2Client | None = None) -> dict[str, Any]:
    """Non-destructive R2 smoke test: upload -> HeadObject -> ListObjectsV2 -> GetObject -> delete test object only."""
    store = r2_client or BackupR2Client()
    ts = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    test_key = f"backups/_r2_healthcheck_{ts}.txt"
    payload = f"clockin-r2-healthcheck-{ts}".encode("utf-8")
    try:
        log.info("R2 test: uploading %s (%d bytes)", test_key, len(payload))
        store.put_bytes(test_key, payload, "text/plain")
        verified_size = store.verify_object(test_key, len(payload))
        listed = store.list_keys("backups/")
        found_in_list = any(obj.get("Key") == test_key for obj in listed)
        if not found_in_list:
            raise RuntimeError(f"ListObjectsV2 did not return newly uploaded test key '{test_key}'")
        downloaded = store.get_bytes(test_key)
        if downloaded != payload:
            raise RuntimeError("Downloaded test object bytes did not match uploaded payload")
        log.info("R2 test: upload, HeadObject, ListObjectsV2 (%d objects), and GetObject all PASSED", len(listed))
        return {
            "ok": True,
            "bucket": store.bucket,
            "test_key": test_key,
            "verified_size": verified_size,
            "listed_objects": len(listed),
            "download_match": True,
        }
    finally:
        try:
            store.delete_object(test_key)
            log.info("R2 test: cleaned up temporary test object %s", test_key)
        except Exception:
            pass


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


MAX_RETRY_AFTER_WAIT_SECONDS = 30.0


def _parse_retry_after_seconds(header_val: str | None) -> float | None:
    """Parse HTTP Retry-After header (delta-seconds or HTTP-date) without truncating."""
    if not header_val:
        return None
    raw = str(header_val).strip()
    if not raw:
        return None
    try:
        return max(0.0, float(raw))
    except ValueError:
        pass
    try:
        from email.utils import parsedate_to_datetime
        dt = parsedate_to_datetime(raw)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        delta = (dt - datetime.now(timezone.utc)).total_seconds()
        return max(0.0, delta)
    except Exception:
        return None


def send_failure_alert(
    subject: str,
    error_detail: str,
    *,
    alert_type: str = "system",
    error_code: Any = None,
    record_monitoring: bool = True,
    max_retries: int = 2,
    backoff_base_sec: float = 0.5,
    jitter_max_sec: float = 0.25,
    cooldown_minutes: int | None = None,
    store: Any = None,
    sleep_fn: Any = None,
    now_fn: Any = None,
) -> bool:
    """
    Dispatch privacy-scrubbed failure alert over HTTPS via Resend API (port 443).
    - Bounded retry: up to `max_retries` (default 2) after initial attempt on transient
      network errors, HTTP 5xx, and HTTP 429 (respecting Retry-After). Never retries
      permanent 4xx validation/auth errors.
    - Stable `Idempotency-Key` header across retries to prevent duplicates on timeout.
    - Persistent R2-backed cooldown/deduplication keyed by (alert_type, error_code).
    - Increments `record_email_failure()` exactly once on final failure (never per retry).
    - Records provider submission status (never confirmed inbox delivery) into isolated
      monitoring without ever triggering recursive alerts.
    """
    import random
    import time as _time
    from utils.backup_monitoring import (
        acquire_alert_dispatch_slot,
        build_alert_idempotency_key,
        finalize_alert_dispatch_slot,
        publish_alert_submission_status,
        renew_alert_dispatch_lease,
        sanitize_alert_summary,
        sanitize_allowlisted_error_code,
    )

    safe_subject = sanitize_alert_summary(subject, max_len=140)
    safe_code = sanitize_allowlisted_error_code(error_code) if error_code is not None else sanitize_allowlisted_error_code(error_detail)
    safe_detail = (
        f"Error code: {safe_code}"
        if error_code is not None
        else sanitize_alert_summary(error_detail, max_len=240)
    )

    api_key = (os.environ.get("RESEND_API_KEY") or "").strip()
    alert_to = (os.environ.get("BACKUP_ALERT_EMAIL") or "").strip()
    alert_from = (os.environ.get("BACKUP_ALERT_FROM") or os.environ.get("SMTP_FROM") or "alerts@mail.redether.tech").strip()
    if not api_key or not alert_to:
        if record_monitoring:
            try:
                publish_alert_submission_status(
                    submitted=False,
                    alert_type=alert_type,
                    configured=False,
                    error_code="AlertNotConfigured",
                    store=store,
                )
            except Exception:
                pass
        return False

    ref_now = (now_fn() if callable(now_fn) else datetime.now(timezone.utc)).astimezone(timezone.utc)
    sleeper = sleep_fn if callable(sleep_fn) else _time.sleep
    retries = max(0, min(2, int(max_retries)))

    allowed, _slot_reason, incident_id = acquire_alert_dispatch_slot(
        alert_type,
        safe_code,
        cooldown_minutes=cooldown_minutes,
        store=store,
        now=ref_now,
    )
    if not allowed:
        log.info(
            "Operational alert suppressed by cooldown/dedup (alert_type=%s, error_code=%s, reason=%s)",
            alert_type,
            safe_code,
            _slot_reason,
        )
        return False

    idem_key = build_alert_idempotency_key(
        alert_type,
        safe_code,
        incident_id=incident_id,
    )
    headers = {
        "Authorization": f"Bearer {api_key}",
        "Content-Type": "application/json",
        "Idempotency-Key": idem_key,
    }
    payload = {
        "from": alert_from,
        "to": [e.strip() for e in alert_to.split(",") if e.strip()],
        "subject": safe_subject,
        "text": (
            f"Clock-In Automated Monitoring Alert\n"
            f"Timestamp (UTC): {ref_now.isoformat()}\n\n"
            f"Sanitized Summary:\n{safe_detail}\n\n"
            f"Action Required: Inspect Render Cron Job logs and verify MongoDB Atlas / R2 connectivity."
        ),
    }

    last_http_status: int | None = None
    last_error_code: str = "AlertTransportError"

    for attempt in range(retries + 1):
        try:
            resp = requests.post(
                "https://api.resend.com/emails",
                headers=headers,
                json=payload,
                timeout=15,
            )
            last_http_status = int(resp.status_code)
            if last_http_status in (200, 201, 202):
                finalize_alert_dispatch_slot(
                    alert_type,
                    safe_code,
                    submitted=True,
                    incident_id=incident_id,
                    store=store,
                    now=ref_now,
                )
                if record_monitoring:
                    try:
                        publish_alert_submission_status(
                            submitted=True,
                            alert_type=alert_type,
                            http_status=last_http_status,
                            error_code=None,
                            configured=True,
                            store=store,
                        )
                    except Exception:
                        pass
                return True

            if last_http_status == 429:
                last_error_code = "AlertRateLimited"
                if attempt < retries:
                    resp_headers = getattr(resp, "headers", None) or {}
                    ra_val = resp_headers.get("Retry-After") or resp_headers.get("retry-after") if hasattr(resp_headers, "get") else None
                    ra_secs = _parse_retry_after_seconds(ra_val)
                    if ra_secs is not None and ra_secs > MAX_RETRY_AFTER_WAIT_SECONDS:
                        # Never retry prematurely before server's Retry-After window
                        break
                    delay = (
                        ra_secs
                        if ra_secs is not None
                        else (backoff_base_sec * (2 ** attempt)) + random.uniform(0.0, max(0.0, jitter_max_sec))
                    )
                    renew_alert_dispatch_lease(
                        alert_type, safe_code, incident_id, store=store, now=ref_now
                    )
                    sleeper(delay)
                    continue
                break

            if 500 <= last_http_status <= 599:
                last_error_code = "AlertHttpError"
                if attempt < retries:
                    delay = (backoff_base_sec * (2 ** attempt)) + random.uniform(0.0, max(0.0, jitter_max_sec))
                    renew_alert_dispatch_lease(
                        alert_type, safe_code, incident_id, store=store, now=ref_now
                    )
                    sleeper(delay)
                    continue
                break

            # Permanent 4xx validation / auth rejection — do NOT retry
            last_error_code = "AlertHttpError"
            break
        except Exception as exc:
            last_http_status = None
            last_error_code = sanitize_allowlisted_error_code(exc)
            if attempt < retries:
                delay = (backoff_base_sec * (2 ** attempt)) + random.uniform(0.0, max(0.0, jitter_max_sec))
                renew_alert_dispatch_lease(
                    alert_type, safe_code, incident_id, store=store, now=ref_now
                )
                sleeper(delay)
                continue
            break

    # Final failure path: release lease without activating cooldown, count failure ONCE
    finalize_alert_dispatch_slot(
        alert_type,
        safe_code,
        submitted=False,
        incident_id=incident_id,
        store=store,
        now=ref_now,
    )
    try:
        from utils.monitoring import record_email_failure
        record_email_failure()
    except Exception:
        pass
    log.warning(
        "Operational alert delivery failed after retries (alert_type=%s, error_code=%s, http_status=%s)",
        alert_type,
        last_error_code,
        last_http_status,
    )
    if record_monitoring:
        try:
            publish_alert_submission_status(
                submitted=False,
                alert_type=alert_type,
                http_status=last_http_status,
                error_code=last_error_code,
                configured=True,
                store=store,
            )
        except Exception:
            pass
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
        log.info(
            "Snapshot created: db=%s collections=%d docs=%d encrypted_bytes=%d sha256=%s...",
            db_name,
            len(counts),
            sum(counts.values()),
            len(encrypted),
            sha256_hex[:16],
        )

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
            "verified_in_r2": False,
            "backup_bucket": None,
            "pruned_remote_objects": 0,
            "retention_days": retention_days,
        }

        if upload_r2:
            store = r2_client or BackupR2Client()
            enc_key = f"backups/{enc_path.name}"
            manifest_key = f"backups/{manifest_path.name}"

            log.info("Uploading encrypted backup to bucket=%s key=%s", store.bucket, enc_key)
            store.put_bytes(enc_key, encrypted, "application/octet-stream")
            store.verify_object(enc_key, len(encrypted))
            log.info("Verified uploaded backup in R2: key=%s size=%d", enc_key, len(encrypted))

            manifest["uploaded_to_r2"] = True
            manifest["verified_in_r2"] = True
            manifest["backup_bucket"] = store.bucket

            manifest["pruned_remote_objects"] = store.prune_older_than("backups/", retention_days)

            manifest_bytes = json.dumps(manifest, indent=2).encode("utf-8")
            store.put_bytes(manifest_key, manifest_bytes, "application/json")
            store.verify_object(manifest_key, len(manifest_bytes))
            log.info("Uploaded & verified manifest in R2: key=%s", manifest_key)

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
    p.add_argument("--test-r2", action="store_true", help="Run non-destructive R2 upload/list/download/cleanup smoke test")
    p.add_argument("--no-record-meta", action="store_true", help="Skip writing backup status into db.meta (strictly read-only DB mode)")
    p.add_argument("--retention-days", type=int, default=int(os.environ.get("BACKUP_RETENTION_DAYS", "30")))
    args = p.parse_args()

    if args.test_r2:
        try:
            res = run_r2_integration_test()
            print(json.dumps(res, indent=2))
            return
        except Exception as exc:
            raise SystemExit(f"R2 INTEGRATION TEST FAILED: {type(exc).__name__}: {exc}")

    if not args.mongo_url or not args.db_name:
        msg = "BACKUP_MONGO_URL (or MONGO_URL) and DB_NAME must be configured."
        send_failure_alert(
            "[Clock-In] Backup FAILED: Missing DB Configuration",
            "Error code: MissingConfig",
            alert_type="database_backup",
            error_code="MissingConfig",
        )
        raise SystemExit(f"ERROR: {msg}")

    import time as _time
    from utils.backup_monitoring import publish_backup_status, publish_backup_status_detailed

    t0 = _time.perf_counter()
    try:
        res = run_backup(
            mongo_url=args.mongo_url,
            db_name=args.db_name,
            output_dir=Path(args.output_dir),
            upload_r2=args.upload_r2,
            retention_days=args.retention_days,
            record_meta=not args.no_record_meta,
        )
        dur_ms = int((_time.perf_counter() - t0) * 1000)
        man = res["manifest"]
        # Publish sanitized status ONLY after backup & R2 verification succeeded (non-fatal)
        mon_res = publish_backup_status_detailed(
            "database",
            success=True,
            duration_ms=dur_ms,
            size_bytes=man.get("size_bytes"),
            collection_count=len(man.get("collection_counts") or {}),
            total_documents=man.get("total_documents"),
            encrypted=True,
            uploaded_to_r2=bool(man.get("uploaded_to_r2")),
            verified_in_r2=bool(man.get("verified_in_r2")),
            retention_days=args.retention_days,
        )
        out_summary = dict(man)
        out_summary["monitoring_configured"] = mon_res["monitoring_configured"]
        out_summary["monitoring_status_published"] = mon_res["monitoring_status_published"]
        out_summary["monitoring_error_code"] = mon_res["monitoring_error_code"]
        print(json.dumps(out_summary, indent=2))
    except Exception as exc:
        dur_ms = int((_time.perf_counter() - t0) * 1000)
        from utils.backup_monitoring import sanitize_allowlisted_error_code
        err_code = sanitize_allowlisted_error_code(exc)
        publish_backup_status("database", success=False, duration_ms=dur_ms, error_code=err_code)
        if not args.no_record_meta and os.environ.get("MONGO_URL"):
            _record_meta_status(
                os.environ["MONGO_URL"],
                args.db_name,
                {"status": "failed", "last_error": err_code, "failed_at": datetime.now(timezone.utc).isoformat()},
            )
        send_failure_alert(
            "[Clock-In] Automated Backup FAILED",
            f"Error code: {err_code}",
            alert_type="database_backup",
            error_code=err_code,
        )
        raise SystemExit(f"BACKUP FAILED: {err_code}")


if __name__ == "__main__":
    main()
