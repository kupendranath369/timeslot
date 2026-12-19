"""
Zero-Downtime Idempotent PII Encryption Migration Script (Stage 4B.3 Step 4).

Encrypts plaintext `pan`, `uan`, and `bank_details` fields in `users` using
`utils.pii_crypto` (Fernet `enc:v1:` prefix). Already-encrypted fields are skipped.

Usage:
    python scripts/migrate_encrypt_pii.py --db-name Clock-In-Demo [--dry-run]
"""
from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

from dotenv import load_dotenv
from pymongo import MongoClient

BACKEND_DIR = Path(__file__).resolve().parent.parent
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from utils.pii_crypto import encrypt_pii_dict, encrypt_pii_str, is_encrypted  # noqa: E402


def migrate_db(mongo_url: str, db_name: str, dry_run: bool = False, org_id: str | None = None) -> dict:
    client = MongoClient(mongo_url)
    mdb = client[db_name]
    q = {"org_id": org_id} if org_id else {}
    users = list(mdb.users.find(q, {"_id": 1, "id": 1, "pan": 1, "uan": 1, "bank_details": 1}))
    summary = {"db_name": db_name, "scanned": len(users), "migrated": 0, "already_encrypted": 0, "dry_run": dry_run}

    for u in users:
        upd = {}
        pan = u.get("pan")
        uan = u.get("uan")
        bank = u.get("bank_details")
        if isinstance(pan, str) and pan.strip() and not is_encrypted(pan):
            upd["pan"] = encrypt_pii_str(pan.strip())
        if isinstance(uan, str) and uan.strip() and not is_encrypted(uan):
            upd["uan"] = encrypt_pii_str(uan.strip())
        if isinstance(bank, dict) and bank:
            upd["bank_details"] = encrypt_pii_dict(bank)

        if upd:
            if not dry_run:
                mdb.users.update_one({"_id": u["_id"]}, {"$set": upd})
            summary["migrated"] += 1
        elif is_encrypted(pan) or is_encrypted(uan) or is_encrypted(bank):
            summary["already_encrypted"] += 1
    return summary


def main() -> None:
    load_dotenv(BACKEND_DIR / ".env.demo")
    parser = argparse.ArgumentParser(description="Encrypt plaintext sensitive employee PII fields.")
    parser.add_argument("--db-name", required=True, help="Target MongoDB database name")
    parser.add_argument("--org-id", default=None, help="Optional organisation ID scope")
    parser.add_argument("--dry-run", action="store_true", help="Report counts without mutating records")
    args = parser.parse_args()
    mongo_url = os.environ.get("MONGO_URL")
    if not mongo_url:
        raise SystemExit("MONGO_URL not set")
    res = migrate_db(mongo_url, args.db_name, dry_run=args.dry_run, org_id=args.org_id)
    print(json.dumps(res, indent=2))


if __name__ == "__main__":
    main()
