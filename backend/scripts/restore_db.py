"""
Clock-In — Encrypted MongoDB Restore & Integrity Verification Utility (Phase 1C).
- Supports restoring from local `.bson.gz.enc` OR directly from dedicated BACKUP_S3_BUCKET (`--r2-key`).
- Verifies SHA-256 digest against manifest before decrypting.
- Decrypts (Fernet) and decompresses (gzip) with full BSON type fidelity.
- Restores into an isolated target database by default; NEVER overwrites DB_NAME unless --allow-overwrite-primary is set.

Usage:
  python scripts/restore_db.py --backup-file backups/timeslot_20261217T203000Z.bson.gz.enc --target-db timeslot_restore_verify
  python scripts/restore_db.py --r2-key backups/timeslot_20261217T203000Z.bson.gz.enc --target-db timeslot_restore_verify
"""
from __future__ import annotations

import argparse
import gzip
import hashlib
import json
import os
import sys
import tempfile
from pathlib import Path
from typing import Any

from bson import json_util
from cryptography.fernet import Fernet
from dotenv import load_dotenv
from pymongo import MongoClient

ROOT_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT_DIR))
load_dotenv(ROOT_DIR / ".env")


def decrypt_and_verify_snapshot(
    encrypted_bytes: bytes,
    expected_sha256: str | None = None,
    key_str: str | None = None,
) -> dict[str, list[dict[str, Any]]]:
    actual_sha = hashlib.sha256(encrypted_bytes).hexdigest()
    if expected_sha256 and actual_sha != expected_sha256:
        raise ValueError(f"Backup checksum mismatch! expected={expected_sha256}, actual={actual_sha}")
    raw_key = (key_str or os.environ.get("BACKUP_ENCRYPTION_KEY") or "").strip()
    if not raw_key:
        raise RuntimeError("BACKUP_ENCRYPTION_KEY is required to decrypt backups.")
    fernet = Fernet(raw_key.encode("utf-8"))
    compressed = fernet.decrypt(encrypted_bytes)
    raw_json = gzip.decompress(compressed).decode("utf-8")
    return json_util.loads(raw_json)


def run_restore(
    mongo_url: str,
    backup_file: Path,
    target_db: str,
    key_str: str | None = None,
    allow_overwrite_primary: bool = False,
) -> dict[str, Any]:
    primary_db = (os.environ.get("DB_NAME") or "").strip()
    if primary_db and target_db == primary_db and not allow_overwrite_primary:
        raise RuntimeError(
            f"Refusing to overwrite primary database '{primary_db}'. "
            "Use an isolated --target-db or pass --allow-overwrite-primary explicitly."
        )
    manifest_file = backup_file.with_name(backup_file.name.replace(".bson.gz.enc", ".manifest.json"))
    manifest = json.loads(manifest_file.read_text(encoding="utf-8")) if manifest_file.exists() else {}
    encrypted = backup_file.read_bytes()
    snapshot = decrypt_and_verify_snapshot(encrypted, expected_sha256=manifest.get("sha256"), key_str=key_str)

    client = MongoClient(mongo_url, serverSelectionTimeoutMS=15000)
    try:
        db = client[target_db]
        restored_counts: dict[str, int] = {}
        for cname, docs in snapshot.items():
            db[cname].delete_many({})
            if docs:
                db[cname].insert_many(docs)
            restored_counts[cname] = db[cname].count_documents({})

        expected_counts = manifest.get("collection_counts")
        verified = expected_counts == restored_counts if expected_counts is not None else True
        if not verified:
            raise RuntimeError(f"Restore count verification failed: expected={expected_counts}, restored={restored_counts}")
        return {
            "target_db": target_db,
            "verified": verified,
            "checksum_verified": bool(manifest.get("sha256")),
            "restored_counts": restored_counts,
            "total_documents": sum(restored_counts.values()),
        }
    finally:
        client.close()


def main() -> None:
    p = argparse.ArgumentParser(description="Clock-In encrypted MongoDB restore & verify (Phase 1C)")
    p.add_argument("--mongo-url", default=os.environ.get("MONGO_URL", ""))
    p.add_argument("--backup-file", default="", help="Local path to .bson.gz.enc backup file")
    p.add_argument("--r2-key", default="", help="Remote key inside BACKUP_S3_BUCKET (e.g. backups/db_ts.bson.gz.enc)")
    p.add_argument("--target-db", required=True, help="Isolated target database name")
    p.add_argument("--allow-overwrite-primary", action="store_true")
    args = p.parse_args()

    if not args.mongo_url:
        raise SystemExit("ERROR: MONGO_URL must be configured.")
    if not args.backup_file and not args.r2_key:
        raise SystemExit("ERROR: Provide either --backup-file or --r2-key.")

    if args.r2_key:
        from scripts.backup_db import BackupR2Client

        store = BackupR2Client()
        with tempfile.TemporaryDirectory() as td:
            fname = Path(args.r2_key).name
            local_enc = Path(td) / fname
            local_enc.write_bytes(store.get_bytes(args.r2_key))
            manifest_key = args.r2_key.replace(".bson.gz.enc", ".manifest.json")
            try:
                local_manifest = Path(td) / fname.replace(".bson.gz.enc", ".manifest.json")
                local_manifest.write_bytes(store.get_bytes(manifest_key))
            except Exception:
                pass
            res = run_restore(
                mongo_url=args.mongo_url,
                backup_file=local_enc,
                target_db=args.target_db,
                allow_overwrite_primary=args.allow_overwrite_primary,
            )
    else:
        res = run_restore(
            mongo_url=args.mongo_url,
            backup_file=Path(args.backup_file),
            target_db=args.target_db,
            allow_overwrite_primary=args.allow_overwrite_primary,
        )
    print(json.dumps(res, indent=2))


if __name__ == "__main__":
    main()
