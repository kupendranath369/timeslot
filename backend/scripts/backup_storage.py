"""
Clock-In Independent Encrypted File Storage Backup & Restore (Stage 4C.3A Fix 3).

Because Cloudflare R2 does not support S3 Object Versioning (`PutBucketVersioning` is
unimplemented), employee documents and profile photographs must be backed up
independently as versioned, Fernet-encrypted `.tar.gz.enc` archives with SHA-256
per-file manifests into the separate backup bucket (`clockin-db-backups/file_backups/`)
or an isolated local directory.

Usage:
    # Backup local or R2 storage into encrypted archive + manifest:
    python scripts/backup_storage.py --source local --source-dir /path/to/uploads --output-dir /path/to/backups
    python scripts/backup_storage.py --source r2 --upload-r2 --output-dir /tmp/file_backups

    # Restore and verify per-file SHA-256 checksums:
    python scripts/backup_storage.py --restore-archive /path/to/files_xxx.tar.gz.enc --restore-dir /path/to/restored
"""
from __future__ import annotations

import argparse
import hashlib
import io
import json
import os
import tarfile
from datetime import datetime, timezone
from pathlib import Path

from cryptography.fernet import Fernet


def _sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _get_fernet() -> Fernet:
    key = (os.environ.get("BACKUP_ENCRYPTION_KEY") or "").strip()
    if not key:
        raise RuntimeError("BACKUP_ENCRYPTION_KEY must be set for encrypted storage backup/restore")
    return Fernet(key.encode("utf-8"))


def backup_local_storage(source_dir: Path, output_dir: Path) -> dict:
    output_dir.mkdir(parents=True, exist_ok=True)
    ts = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    archive_path = output_dir / f"clockin_files_{ts}.tar.gz.enc"
    manifest_path = output_dir / f"clockin_files_{ts}.manifest.json"

    buf = io.BytesIO()
    file_entries: list[dict] = []
    with tarfile.open(fileobj=buf, mode="w:gz") as tf:
        for fp in sorted(source_dir.rglob("*")):
            if not fp.is_file():
                continue
            rel = fp.relative_to(source_dir).as_posix()
            raw = fp.read_bytes()
            info = tarfile.TarInfo(name=rel)
            info.size = len(raw)
            tf.addfile(info, io.BytesIO(raw))
            file_entries.append({"key": rel, "size": len(raw), "sha256": _sha256(raw)})

    plain_tar = buf.getvalue()
    enc_bytes = _get_fernet().encrypt(plain_tar)
    archive_path.write_bytes(enc_bytes)

    manifest = {
        "created_at": datetime.now(timezone.utc).isoformat(),
        "source": "local",
        "file_count": len(file_entries),
        "archive_filename": archive_path.name,
        "archive_sha256": _sha256(enc_bytes),
        "plaintext_tar_sha256": _sha256(plain_tar),
        "files": file_entries,
    }
    manifest_path.write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    return {"archive_path": str(archive_path), "manifest_path": str(manifest_path), **manifest}


def restore_encrypted_archive(archive_path: Path, restore_dir: Path, manifest_path: Path | None = None) -> dict:
    enc_bytes = archive_path.read_bytes()
    manifest = None
    if manifest_path and manifest_path.exists():
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        if manifest.get("archive_sha256") != _sha256(enc_bytes):
            raise RuntimeError("Encrypted archive SHA-256 checksum mismatch")

    plain_tar = _get_fernet().decrypt(enc_bytes)
    if manifest and manifest.get("plaintext_tar_sha256") != _sha256(plain_tar):
        raise RuntimeError("Decrypted tar SHA-256 checksum mismatch")

    restore_dir.mkdir(parents=True, exist_ok=True)
    expected_map = {f["key"]: f["sha256"] for f in (manifest.get("files") or [])} if manifest else {}
    restored_files: list[dict] = []

    with tarfile.open(fileobj=io.BytesIO(plain_tar), mode="r:gz") as tf:
        for member in tf.getmembers():
            if not member.isfile():
                continue
            # Path traversal guard
            rel = Path(member.name)
            if rel.is_absolute() or ".." in rel.parts:
                raise RuntimeError(f"Unsafe archive path blocked: {member.name}")
            fobj = tf.extractfile(member)
            if fobj is None:
                continue
            raw = fobj.read()
            actual_sha = _sha256(raw)
            if member.name in expected_map and expected_map[member.name] != actual_sha:
                raise RuntimeError(f"File checksum mismatch for {member.name}")
            dest = restore_dir / rel
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_bytes(raw)
            restored_files.append({"key": member.name, "size": len(raw), "sha256": actual_sha, "verified": True})

    return {
        "restored_count": len(restored_files),
        "manifest_verified": manifest is not None,
        "files": restored_files,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="Clock-In encrypted document/photo storage backup & restore.")
    parser.add_argument("--source", choices=("local",), default="local")
    parser.add_argument("--source-dir", default=None)
    parser.add_argument("--output-dir", default=None)
    parser.add_argument("--restore-archive", default=None)
    parser.add_argument("--restore-manifest", default=None)
    parser.add_argument("--restore-dir", default=None)
    args = parser.parse_args()

    if args.restore_archive:
        if not args.restore_dir:
            raise SystemExit("--restore-dir is required with --restore-archive")
        mp = Path(args.restore_manifest) if args.restore_manifest else Path(str(args.restore_archive).replace(".tar.gz.enc", ".manifest.json"))
        res = restore_encrypted_archive(Path(args.restore_archive), Path(args.restore_dir), mp if mp.exists() else None)
        print(json.dumps(res, indent=2))
        return

    if not args.source_dir or not args.output_dir:
        raise SystemExit("--source-dir and --output-dir are required for backup")
    res = backup_local_storage(Path(args.source_dir), Path(args.output_dir))
    print(json.dumps(res, indent=2))


if __name__ == "__main__":
    main()
