"""
Clock-In — Secure Super Admin Bootstrapping, Credential Rotation & Session Invalidation CLI.
Never hardcodes credentials. Safe to run in production against configured MONGO_URL / DB_NAME.

Usage:
  python scripts/bootstrap_superadmin.py --bootstrap --email admin@yourdomain.com
  python scripts/bootstrap_superadmin.py --rotate-password --email admin@yourdomain.com
  python scripts/bootstrap_superadmin.py --revoke-sessions --email admin@yourdomain.com
  python scripts/bootstrap_superadmin.py --disable-demo-accounts
"""
from __future__ import annotations

import argparse
import asyncio
import getpass
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from core import db, hash_pw, new_id, now_utc, record_audit  # noqa: E402

MIN_PW_LEN = 12
DISALLOWED = {"SuperAdmin@123", "HrAdmin@123", "Manager@123", "Employee@123", "Welcome@123", "Sunrise@123", "Password@123"}
DEMO_EMAILS = [
    "superadmin@clockin.app",
    "hr@timemark.in",
    "manager@timemark.in",
    "employee@timemark.in",
    "priya.nair@timemark.in",
    "vikram.singh@timemark.in",
    "principal@sunrise.edu",
    "hr@sunrise.edu",
    "hod.chem@sunrise.edu",
    "ananya.chem@sunrise.edu",
]


def _read_strong_password(env_var: str = "SUPERADMIN_NEW_PASSWORD") -> str:
    pw = (os.environ.get(env_var) or "").strip()
    if not pw:
        pw = getpass.getpass("Enter strong password (min 12 chars): ").strip()
        confirm = getpass.getpass("Confirm password: ").strip()
        if pw != confirm:
            raise SystemExit("ERROR: Passwords do not match.")
    if len(pw) < MIN_PW_LEN or pw in DISALLOWED:
        raise SystemExit(f"ERROR: Password must be at least {MIN_PW_LEN} characters and not a known default password.")
    return pw


async def cmd_bootstrap(email: str, name: str) -> None:
    email_l = email.strip().lower()
    existing = await db.users.find_one({"email": email_l})
    if existing:
        raise SystemExit(f"ERROR: Account {email_l} already exists. Use --rotate-password instead.")
    pw = _read_strong_password("SUPERADMIN_INITIAL_PASSWORD")
    uid = new_id()
    await db.users.insert_one({
        "id": uid,
        "org_id": None,
        "email": email_l,
        "name": name.strip() or "Clock-In Platform Owner",
        "role": "super_admin",
        "designation": "Super Administrator",
        "department": "Platform Operations",
        "employee_code": "SA0001",
        "password_hash": hash_pw(pw),
        "token_version": 1,
        "must_change_password": False,
        "active": True,
        "created_at": now_utc().isoformat(),
    })
    await record_audit(None, uid, "superadmin_bootstrapped", "user", uid)
    print(f"OK: Bootstrapped Super Admin {email_l} (id={uid})")


async def cmd_rotate_password(email: str) -> None:
    email_l = email.strip().lower()
    u = await db.users.find_one({"email": email_l, "role": "super_admin"})
    if not u:
        raise SystemExit(f"ERROR: Super Admin {email_l} not found.")
    pw = _read_strong_password("SUPERADMIN_NEW_PASSWORD")
    await db.users.update_one(
        {"id": u["id"]},
        {
            "$set": {
                "password_hash": hash_pw(pw),
                "must_change_password": False,
                "password_updated_at": now_utc().isoformat(),
            },
            "$inc": {"token_version": 1},
        },
    )
    await record_audit(None, u["id"], "superadmin_password_rotated", "user", u["id"])
    print(f"OK: Rotated password and invalidated all active sessions for {email_l}")


async def cmd_revoke_sessions(email: str) -> None:
    email_l = email.strip().lower()
    res = await db.users.update_one({"email": email_l}, {"$inc": {"token_version": 1}})
    if res.matched_count == 0:
        raise SystemExit(f"ERROR: User {email_l} not found.")
    print(f"OK: Revoked all active sessions for {email_l} (token_version incremented)")


async def cmd_disable_demo_accounts(exclude_email: str | None = None) -> None:
    targets = [e for e in DEMO_EMAILS if e != (exclude_email or "").strip().lower()]
    res = await db.users.update_many(
        {"email": {"$in": targets}},
        {"$set": {"active": False, "account_status": "deactivated"}, "$inc": {"token_version": 1}},
    )
    print(f"OK: Disabled {res.modified_count} seeded demo account(s) without deleting any records.")


def main() -> None:
    p = argparse.ArgumentParser(description="Clock-In Super Admin security management CLI")
    p.add_argument("--bootstrap", action="store_true", help="Create a new Super Admin account")
    p.add_argument("--rotate-password", action="store_true", help="Rotate Super Admin password & invalidate sessions")
    p.add_argument("--revoke-sessions", action="store_true", help="Revoke all sessions for an email")
    p.add_argument("--disable-demo-accounts", action="store_true", help="Disable seeded demo accounts (non-destructive)")
    p.add_argument("--email", default=os.environ.get("SUPERADMIN_EMAIL", ""), help="Target account email")
    p.add_argument("--name", default="Clock-In Platform Owner", help="Super Admin display name")
    p.add_argument("--exclude-email", default=None, help="Email to exclude when disabling demo accounts")
    args = p.parse_args()

    if args.bootstrap:
        if not args.email:
            raise SystemExit("ERROR: --email is required for --bootstrap")
        asyncio.run(cmd_bootstrap(args.email, args.name))
    elif args.rotate_password:
        if not args.email:
            raise SystemExit("ERROR: --email is required for --rotate-password")
        asyncio.run(cmd_rotate_password(args.email))
    elif args.revoke_sessions:
        if not args.email:
            raise SystemExit("ERROR: --email is required for --revoke-sessions")
        asyncio.run(cmd_revoke_sessions(args.email))
    elif args.disable_demo_accounts:
        asyncio.run(cmd_disable_demo_accounts(args.exclude_email))
    else:
        p.print_help()


if __name__ == "__main__":
    main()
