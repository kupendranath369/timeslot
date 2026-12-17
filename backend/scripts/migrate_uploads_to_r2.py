"""
Clock-In — Non-Destructive Local Uploads -> Private Cloudflare R2 Migration Script (Phase 1B).
Dry-run by default. Pass --apply to upload to R2 and update MongoDB references.

Usage:
  python scripts/migrate_uploads_to_r2.py          # dry-run inventory
  python scripts/migrate_uploads_to_r2.py --apply  # migrate to R2
"""
from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

from dotenv import load_dotenv
from pymongo import MongoClient

ROOT_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT_DIR))
load_dotenv(ROOT_DIR / ".env")

from storage import S3CompatibleStorageBackend, build_org_key, validate_file_signature  # noqa: E402

EXT_TO_MIME = {".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".png": "image/png", ".webp": "image/webp", ".pdf": "application/pdf"}


def main() -> None:
    p = argparse.ArgumentParser(description="Migrate local Clock-In uploads & avatars to private Cloudflare R2")
    p.add_argument("--apply", action="store_true", help="Perform actual R2 uploads and DB updates (default is dry-run)")
    p.add_argument("--uploads-dir", default=str(ROOT_DIR / "uploads"))
    args = p.parse_args()

    client = MongoClient(os.environ["MONGO_URL"], serverSelectionTimeoutMS=10000)
    db = client[os.environ["DB_NAME"]]
    uploads_dir = Path(args.uploads_dir)
    avatar_dir = uploads_dir / "avatars"

    store = S3CompatibleStorageBackend() if args.apply else None
    migrated_avatars = 0
    skipped_avatars = 0

    if avatar_dir.exists():
        for f in sorted(avatar_dir.iterdir()):
            if not f.is_file():
                continue
            uid = f.stem
            mime = EXT_TO_MIME.get(f.suffix.lower())
            if not mime:
                skipped_avatars += 1
                continue
            user = db.users.find_one({"id": uid}, {"_id": 0, "id": 1, "org_id": 1, "profile_photo_key": 1})
            if not user:
                print(f"[SKIP] Orphan avatar file (no matching user id={uid}): {f.name}")
                skipped_avatars += 1
                continue
            if user.get("profile_photo_key"):
                print(f"[SKIP] User {uid} already has profile_photo_key={user['profile_photo_key']}")
                skipped_avatars += 1
                continue
            raw = f.read_bytes()
            verified_ct = validate_file_signature(raw, mime)
            org_scope = user.get("org_id") or "platform_superadmin"
            key, ct = build_org_key(org_scope, "avatars", uid, verified_ct)
            if args.apply and store:
                store.put_bytes(key, raw, ct)
                db.users.update_one({"id": uid}, {"$set": {"profile_photo_key": key, "profile_photo_mime": ct}})
                print(f"[MIGRATED] {f.name} -> r2://{key}")
            else:
                print(f"[DRY-RUN] Would migrate {f.name} ({len(raw)} bytes) -> r2://{key}")
            migrated_avatars += 1

    local_files = list(db.files.find({"storage_backend": {"$in": [None, "local"]}, "is_deleted": {"$ne": True}}))
    migrated_docs = 0
    for rec in local_files:
        rel = rec.get("storage_path", "")
        src = uploads_dir / rel
        if not src.exists():
            print(f"[WARN] Missing local file on disk for db.files id={rec.get('id')} path={rel}")
            continue
        raw = src.read_bytes()
        if args.apply and store:
            store.put_bytes(rel, raw, rec.get("content_type") or "application/octet-stream")
            db.files.update_one({"id": rec["id"]}, {"$set": {"storage_backend": "r2"}})
            print(f"[MIGRATED] doc {rel} -> r2://{rel}")
        else:
            print(f"[DRY-RUN] Would migrate doc {rel} ({len(raw)} bytes) -> r2://{rel}")
        migrated_docs += 1

    print(f"Summary ({'APPLIED' if args.apply else 'DRY-RUN'}): avatars={migrated_avatars}, skipped_avatars={skipped_avatars}, docs={migrated_docs}")
    client.close()


if __name__ == "__main__":
    main()
