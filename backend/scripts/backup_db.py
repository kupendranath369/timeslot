"""
Clock-In — Automated Encrypted MongoDB Backup Utility (P0-5).
- Exports all non-system collections with BSON type fidelity (bson.json_util).
- Compresses (gzip) and encrypts (Fernet AES-128-CBC + HMAC-SHA256) using BACKUP_ENCRYPTION_KEY.
- Writes SHA-256 checksum & manifest; optionally uploads to private Cloudflare R2 / S3.
- Enforces retention pruning and records non-sensitive backup metadata.

Usage:
  python scripts/backup_db.py [--db-name DB] [--output-dir DIR] [--upload-r2] [--retention-days 30]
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

from bson import json_util
from cryptography.fernet import Fernet
from dotenv import load_dotenv
from pymongo import MongoClient

ROOT_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT_DIR))
load_dotenv(ROOT_DIR / ".env")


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


def run_backup(
    mongo_url: str,
    db_name: str,
    output_dir: Path,
    key_str: str | None = None,
    upload_r2: bool = False,
    retention_days: int = 30,
    record_meta: bool = True,
) -> dict[str, Any]:
    client = MongoClient(mongo_url, serverSelectionTimeoutMS=10000)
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

        manifest = {
            "backup_id": f"{db_name}_{ts}",
            "db_name": db_name,
            "created_at": datetime.now(timezone.utc).isoformat(),
            "file": enc_path.name,
            "size_bytes": len(encrypted),
            "sha256": sha256_hex,
            "collection_counts": counts,
            "total_documents": sum(counts.values()),
            "uploaded_to_r2": False,
        }

        if upload_r2:
            from storage import S3CompatibleStorageBackend

            store = S3CompatibleStorageBackend()
            store.put_bytes(f"backups/{enc_path.name}", encrypted, "application/octet-stream")
            store.put_bytes(f"backups/{manifest_path.name}", json.dumps(manifest, indent=2).encode("utf-8"), "application/json")
            manifest["uploaded_to_r2"] = True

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
            database["meta"].update_one(
                {"id": "latest_backup"},
                {"$set": {"id": "latest_backup", **manifest}},
                upsert=True,
            )

        return {"enc_path": str(enc_path), "manifest_path": str(manifest_path), "manifest": manifest}
    finally:
        client.close()


def main() -> None:
    p = argparse.ArgumentParser(description="Clock-In encrypted MongoDB backup")
    p.add_argument("--mongo-url", default=os.environ.get("MONGO_URL", ""), help="MongoDB connection URI")
    p.add_argument("--db-name", default=os.environ.get("DB_NAME", ""), help="Source database name")
    p.add_argument("--output-dir", default=os.environ.get("BACKUP_DIR") or str(ROOT_DIR / "backups"), help="Local backup directory")
    p.add_argument("--upload-r2", action="store_true", help="Upload encrypted backup to configured R2/S3 bucket")
    p.add_argument("--retention-days", type=int, default=int(os.environ.get("BACKUP_RETENTION_DAYS", "30")))
    args = p.parse_args()

    if not args.mongo_url or not args.db_name:
        raise SystemExit("ERROR: MONGO_URL and DB_NAME must be configured.")

    res = run_backup(
        mongo_url=args.mongo_url,
        db_name=args.db_name,
        output_dir=Path(args.output_dir),
        upload_r2=args.upload_r2,
        retention_days=args.retention_days,
    )
    print(json.dumps(res["manifest"], indent=2))


if __name__ == "__main__":
    main()
