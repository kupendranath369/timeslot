"""
Clock-In Encrypted Incremental Change-Journal Exporter & Replayer (Stage 4C.3A Fix 3).

Enables post-backup recovery of attendance updates, checkouts, corrections, audit logs,
and explicit deletion instructions WITHOUT requiring the original database to remain
accessible. Journals are Fernet-encrypted with SHA-256 integrity verification and stored
independently from the primary MongoDB cluster.

Usage:
    # Export incremental changes since T0 into encrypted journal file:
    python scripts/export_incremental_journal.py --export --db-name Clock-In --since 2026-12-19T00:00:00+00:00 --output-dir /path/to/journals

    # Replay encrypted journal onto a restored recovery DB (no access to original DB needed):
    python scripts/export_incremental_journal.py --replay --journal-file /path/to/journal.enc --target-db ClockIn_Recovery
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
from datetime import datetime, timezone
from pathlib import Path

from bson import json_util
from cryptography.fernet import Fernet
from pymongo import MongoClient


def _sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _get_fernet() -> Fernet:
    key = (os.environ.get("BACKUP_ENCRYPTION_KEY") or "").strip()
    if not key:
        raise RuntimeError("BACKUP_ENCRYPTION_KEY must be set for encrypted journal export/replay")
    return Fernet(key.encode("utf-8"))


def export_journal(mongo_url: str, db_name: str, since_iso: str, output_dir: Path) -> dict:
    output_dir.mkdir(parents=True, exist_ok=True)
    client = MongoClient(mongo_url)
    mdb = client[db_name]

    # Capture attendance creations, checkouts, updates, and regularisation corrections since `since_iso`
    attendance_docs = list(
        mdb.attendance.find(
            {
                "$or": [
                    {"last_punch_at": {"$gt": since_iso}},
                    {"punch_in": {"$gt": since_iso}},
                    {"punch_out": {"$gt": since_iso}},
                    {"updated_at": {"$gt": since_iso}},
                    {"regularized_at": {"$gt": since_iso}},
                ]
            },
            {"_id": 0},
        )
    )
    audit_docs = list(mdb.audit_logs.find({"created_at": {"$gt": since_iso}}, {"_id": 0}))
    punch_req_docs = list(mdb.punch_requests.find({"created_at": {"$gt": since_iso}}, {"_id": 0}))
    deletion_docs = list(mdb.deletion_tombstones.find({"deleted_at": {"$gt": since_iso}}, {"_id": 0}))
    client.close()

    payload = {
        "schema_version": 1,
        "exported_at": datetime.now(timezone.utc).isoformat(),
        "since": since_iso,
        "upserts": {
            "attendance": attendance_docs,
            "audit_logs": audit_docs,
            "punch_requests": punch_req_docs,
        },
        "deletions": deletion_docs,
    }
    raw_json = json_util.dumps(payload).encode("utf-8")
    enc_bytes = _get_fernet().encrypt(raw_json)

    ts = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    journal_path = output_dir / f"clockin_journal_{ts}.enc"
    manifest_path = output_dir / f"clockin_journal_{ts}.manifest.json"
    journal_path.write_bytes(enc_bytes)

    manifest = {
        "journal_filename": journal_path.name,
        "exported_at": payload["exported_at"],
        "since": since_iso,
        "enc_sha256": _sha256(enc_bytes),
        "plain_sha256": _sha256(raw_json),
        "counts": {
            "attendance": len(attendance_docs),
            "audit_logs": len(audit_docs),
            "punch_requests": len(punch_req_docs),
            "deletions": len(deletion_docs),
        },
    }
    manifest_path.write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    return {"journal_path": str(journal_path), "manifest_path": str(manifest_path), **manifest}


def replay_journal(mongo_url: str, target_db: str, journal_path: Path, manifest_path: Path | None = None) -> dict:
    primary_db = (os.environ.get("DB_NAME") or "").strip()
    if primary_db and target_db == primary_db:
        raise RuntimeError(f"Refusing to replay journal onto primary DB '{target_db}' without explicit isolation")

    enc_bytes = journal_path.read_bytes()
    if manifest_path and manifest_path.exists():
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        if manifest.get("enc_sha256") != _sha256(enc_bytes):
            raise RuntimeError("Encrypted journal SHA-256 mismatch")

    raw_json = _get_fernet().decrypt(enc_bytes)
    payload = json_util.loads(raw_json.decode("utf-8"))

    client = MongoClient(mongo_url)
    mdb = client[target_db]
    applied = {"attendance_upserted": 0, "audit_logs_upserted": 0, "punch_requests_upserted": 0, "deletions_applied": 0}

    # Apply attendance creations, checkouts, and corrections (replace full latest state by immutable id)
    for doc in payload.get("upserts", {}).get("attendance", []):
        if doc.get("id"):
            mdb.attendance.replace_one({"id": doc["id"]}, doc, upsert=True)
            applied["attendance_upserted"] += 1

    # Apply audit logs idempotently ($setOnInsert by id)
    for doc in payload.get("upserts", {}).get("audit_logs", []):
        if doc.get("id"):
            mdb.audit_logs.update_one({"id": doc["id"]}, {"$setOnInsert": doc}, upsert=True)
            applied["audit_logs_upserted"] += 1

    # Apply punch_requests idempotently
    for doc in payload.get("upserts", {}).get("punch_requests", []):
        if doc.get("org_id") and doc.get("request_id"):
            mdb.punch_requests.update_one(
                {"org_id": doc["org_id"], "request_id": doc["request_id"]},
                {"$set": doc},
                upsert=True,
            )
            applied["punch_requests_upserted"] += 1

    # Apply explicit deletion instructions (tombstones)
    for tomb in payload.get("deletions", []):
        coll_name = tomb.get("collection")
        entity_id = tomb.get("entity_id")
        if coll_name in ("attendance", "files", "employee_documents", "leaves") and entity_id:
            res = mdb[coll_name].delete_one({"id": entity_id})
            applied["deletions_applied"] += res.deleted_count

    client.close()
    return {"target_db": target_db, "since": payload.get("since"), "applied": applied}


def main() -> None:
    parser = argparse.ArgumentParser(description="Clock-In encrypted incremental change-journal export/replay.")
    parser.add_argument("--export", action="store_true")
    parser.add_argument("--replay", action="store_true")
    parser.add_argument("--mongo-url", default=os.environ.get("MONGO_URL"))
    parser.add_argument("--db-name", default=None)
    parser.add_argument("--since", default=None)
    parser.add_argument("--output-dir", default=None)
    parser.add_argument("--journal-file", default=None)
    parser.add_argument("--manifest-file", default=None)
    parser.add_argument("--target-db", default=None)
    args = parser.parse_args()

    if not args.mongo_url:
        raise SystemExit("MONGO_URL is required")

    if args.export:
        if not args.db_name or not args.since or not args.output_dir:
            raise SystemExit("--db-name, --since, and --output-dir are required for --export")
        res = export_journal(args.mongo_url, args.db_name, args.since, Path(args.output_dir))
        print(json.dumps(res, indent=2))
        return

    if args.replay:
        if not args.journal_file or not args.target_db:
            raise SystemExit("--journal-file and --target-db are required for --replay")
        mp = Path(args.manifest_file) if args.manifest_file else Path(str(args.journal_file).replace(".enc", ".manifest.json"))
        res = replay_journal(args.mongo_url, args.target_db, Path(args.journal_file), mp if mp.exists() else None)
        print(json.dumps(res, indent=2))
        return

    raise SystemExit("Specify --export or --replay")


if __name__ == "__main__":
    main()
