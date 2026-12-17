"""
Clock-In — Phase 1B Production Cutover Preflight & Token Invalidation Utility.
Strictly read-only by default. Pass --apply only after explicit approval.

Checks & actions:
1. Verifies required production env vars (presence only; never prints secret values).
2. Audits biometric face_profiles encryption dependency before any JWT_SECRET rotation.
3. Separates seeded demo accounts from legitimate institutional accounts.
4. Audits (and with --apply, invalidates) legacy unused auth_tokens and scrubs plaintext dev_verification_code.
"""
from __future__ import annotations

import argparse
import os
import sys
from datetime import datetime, timezone
from pathlib import Path

from dotenv import load_dotenv
from pymongo import MongoClient

ROOT_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT_DIR))
load_dotenv(ROOT_DIR / ".env")

REQUIRED_PROD_VARS = [
    "APP_ENV",
    "MONGO_URL",
    "DB_NAME",
    "JWT_SECRET",
    "JWT_EXPIRY_HOURS",
    "BIOMETRIC_SECRET",
    "CORS_ORIGINS",
    "PUBLIC_APP_URL",
    "ENABLE_DEMO_ACCOUNTS",
    "STORAGE_BACKEND",
    "S3_BUCKET",
    "S3_ENDPOINT_URL",
    "S3_ACCESS_KEY_ID",
    "S3_SECRET_ACCESS_KEY",
    "BACKUP_ENCRYPTION_KEY",
]

SEEDED_DEMO_EMAILS = {
    "hr@timemark.in",
    "manager@timemark.in",
    "employee@timemark.in",
    "priya.nair@timemark.in",
    "vikram.singh@timemark.in",
    "principal@sunrise.edu",
    "hr@sunrise.edu",
    "hod.chem@sunrise.edu",
    "ananya.chem@sunrise.edu",
}


def main() -> None:
    p = argparse.ArgumentParser(description="Clock-In Phase 1B cutover preflight & legacy token invalidation")
    p.add_argument("--apply", action="store_true", help="Apply legacy token invalidation & outbox scrubbing")
    args = p.parse_args()

    missing = [k for k in REQUIRED_PROD_VARS if not (os.environ.get(k) or "").strip()]
    email_ok = bool((os.environ.get("RESEND_API_KEY") or "").strip() or (os.environ.get("SMTP_HOST") or "").strip())
    print(f"Env Check: {len(REQUIRED_PROD_VARS) - len(missing)}/{len(REQUIRED_PROD_VARS)} set | email_configured={email_ok}")
    if missing:
        print("Missing env vars:", ", ".join(missing))

    client = MongoClient(os.environ["MONGO_URL"], serverSelectionTimeoutMS=10000)
    db = client[os.environ["DB_NAME"]]

    fp_count = db.face_profiles.count_documents({})
    print(f"Biometric face_profiles count: {fp_count} (safe to set BIOMETRIC_SECRET & rotate JWT_SECRET: {fp_count == 0})")

    users = list(db.users.find({}, {"_id": 0, "id": 1, "email": 1, "role": 1, "org_id": 1, "active": 1, "is_demo": 1}))
    demo = [u for u in users if u.get("is_demo") or (u.get("email", "").lower() in SEEDED_DEMO_EMAILS)]
    sa = [u for u in users if u.get("role") == "super_admin"]
    legit = [u for u in users if u not in demo and u not in sa]
    print(f"Accounts: super_admin={len(sa)}, seeded_demo={len(demo)}, legitimate_institutional={len(legit)}")

    unused_tokens = db.auth_tokens.count_documents({"used": False})
    plaintext_outbox = db.email_outbox.count_documents({"dev_verification_code": {"$ne": None}})
    print(f"Legacy tokens: unused_auth_tokens={unused_tokens}, plaintext_outbox_codes={plaintext_outbox}")

    if args.apply:
        now_iso = datetime.now(timezone.utc).isoformat()
        t_res = db.auth_tokens.update_many(
            {"used": False},
            {"$set": {"used": True, "used_at": now_iso, "invalidated_reason": "phase1b_security_cutover"}},
        )
        o_res = db.email_outbox.update_many(
            {"dev_verification_code": {"$ne": None}},
            {"$set": {"dev_verification_code": None}},
        )
        print(f"[APPLIED] Invalidated {t_res.modified_count} legacy token(s); scrubbed {o_res.modified_count} outbox code(s).")
    else:
        print("[DRY-RUN] No database records were modified. Re-run with --apply after approval.")

    client.close()


if __name__ == "__main__":
    main()
