"""
Clock-In Independent Encrypted File Storage Backup & Restore (Stage 4C.3A / 4C.3B).

Because Cloudflare R2 does not support S3 Object Versioning (`PutBucketVersioning` is
unimplemented), employee documents and profile photographs are backed up independently
as versioned, Fernet-encrypted `.tar.gz.enc` archives with SHA-256 per-file manifests
into the dedicated backup bucket (`clockin-db-backups/file_backups/`) or an isolated
local directory.

Usage (Render Daily Cron Job alongside backup_db.py at 2:00 AM IST = `30 20 * * *` UTC):
    python scripts/backup_storage.py --source r2 --upload-r2 --retention-days 30

Local / Staging Usage:
    python scripts/backup_storage.py --source local --source-dir /path/to/uploads --output-dir /path/to/backups
    python scripts/backup_storage.py --restore-archive /path/to/files_xxx.tar.gz.enc --restore-dir /path/to/restored
"""
from __future__ import annotations

import argparse
import hashlib
import io
import json
import os
import sys
import tarfile
import tempfile
from datetime import datetime, timezone
from pathlib import Path

from cryptography.fernet import Fernet

SCRIPTS_DIR = Path(__file__).resolve().parent
BACKEND_DIR = SCRIPTS_DIR.parent
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))


def _sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _get_fernet() -> Fernet:
    key = (os.environ.get("BACKUP_ENCRYPTION_KEY") or "").strip()
    if not key:
        raise RuntimeError("BACKUP_ENCRYPTION_KEY must be set for encrypted storage backup/restore")
    return Fernet(key.encode("utf-8"))


def _build_r2_source_client():
    import boto3
    from botocore.config import Config
    from backup_db import validate_r2_endpoint

    bucket = (os.environ.get("S3_BUCKET") or "").strip()
    raw_ep = (os.environ.get("S3_ENDPOINT_URL") or "").strip()
    ak = (os.environ.get("S3_ACCESS_KEY_ID") or "").strip()
    sk = (os.environ.get("S3_SECRET_ACCESS_KEY") or "").strip()
    region = (os.environ.get("S3_REGION") or "auto").strip()
    if not all((bucket, raw_ep, ak, sk)):
        raise RuntimeError("S3_BUCKET, S3_ENDPOINT_URL, S3_ACCESS_KEY_ID, and S3_SECRET_ACCESS_KEY are required for --source r2")
    endpoint, _ = validate_r2_endpoint(raw_ep, bucket)
    client = boto3.client(
        "s3",
        endpoint_url=endpoint,
        aws_access_key_id=ak,
        aws_secret_access_key=sk,
        region_name=region,
        config=Config(signature_version="s3v4", s3={"addressing_style": "path"}),
    )
    return client, bucket


def _package_entries(entries: list[tuple[str, bytes]], source_label: str, output_dir: Path) -> dict:
    output_dir.mkdir(parents=True, exist_ok=True)
    ts = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    archive_path = output_dir / f"clockin_files_{ts}.tar.gz.enc"
    manifest_path = output_dir / f"clockin_files_{ts}.manifest.json"

    buf = io.BytesIO()
    file_entries: list[dict] = []
    with tarfile.open(fileobj=buf, mode="w:gz") as tf:
        for rel, raw in sorted(entries, key=lambda x: x[0]):
            info = tarfile.TarInfo(name=rel)
            info.size = len(raw)
            tf.addfile(info, io.BytesIO(raw))
            file_entries.append({"key": rel, "size": len(raw), "sha256": _sha256(raw)})

    plain_tar = buf.getvalue()
    enc_bytes = _get_fernet().encrypt(plain_tar)
    archive_path.write_bytes(enc_bytes)

    manifest = {
        "created_at": datetime.now(timezone.utc).isoformat(),
        "source": source_label,
        "file_count": len(file_entries),
        "archive_filename": archive_path.name,
        "archive_sha256": _sha256(enc_bytes),
        "plaintext_tar_sha256": _sha256(plain_tar),
        "files": file_entries,
    }
    manifest_path.write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    return {"archive_path": str(archive_path), "manifest_path": str(manifest_path), **manifest}


def backup_local_storage(source_dir: Path, output_dir: Path) -> dict:
    entries: list[tuple[str, bytes]] = []
    if source_dir.exists():
        for fp in sorted(source_dir.rglob("*")):
            if fp.is_file():
                entries.append((fp.relative_to(source_dir).as_posix(), fp.read_bytes()))
    return _package_entries(entries, "local", output_dir)


def backup_r2_storage(output_dir: Path) -> dict:
    s3, bucket = _build_r2_source_client()
    entries: list[tuple[str, bytes]] = []
    paginator = s3.get_paginator("list_objects_v2")
    for page in paginator.paginate(Bucket=bucket):
        for obj in page.get("Contents") or []:
            key = obj["Key"]
            body = s3.get_object(Bucket=bucket, Key=key)["Body"].read()
            entries.append((key, body))
    return _package_entries(entries, f"r2:{bucket}", output_dir)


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
    parser.add_argument("--source", choices=("local", "r2"), default="local")
    parser.add_argument("--source-dir", default=None)
    parser.add_argument("--output-dir", default=None)
    parser.add_argument("--upload-r2", action="store_true", help="Upload encrypted archive + manifest to dedicated BACKUP_S3_BUCKET")
    parser.add_argument("--r2-prefix", default="file_backups/", help="Prefix inside BACKUP_S3_BUCKET")
    parser.add_argument("--retention-days", type=int, default=30, help="Retention days when pruning old archives in R2")
    parser.add_argument("--restore-archive", default=None)
    parser.add_argument("--restore-manifest", default=None)
    parser.add_argument("--restore-dir", default=None)
    args = parser.parse_args()

    try:
        if args.restore_archive:
            if not args.restore_dir:
                raise SystemExit("--restore-dir is required with --restore-archive")
            mp = Path(args.restore_manifest) if args.restore_manifest else Path(str(args.restore_archive).replace(".tar.gz.enc", ".manifest.json"))
            res = restore_encrypted_archive(Path(args.restore_archive), Path(args.restore_dir), mp if mp.exists() else None)
            print(json.dumps(res, indent=2))
            return

        import time as _time
        from utils.backup_monitoring import publish_backup_status

        t0 = _time.perf_counter()
        out_dir = Path(args.output_dir) if args.output_dir else Path(tempfile.mkdtemp(prefix="clockin_file_bkp_"))
        if args.source == "r2":
            res = backup_r2_storage(out_dir)
        else:
            if not args.source_dir:
                raise SystemExit("--source-dir is required when --source local")
            res = backup_local_storage(Path(args.source_dir), out_dir)

        if args.upload_r2:
            from backup_db import BackupR2Client
            r2 = BackupR2Client()
            prefix = args.r2_prefix.strip("/") + "/"
            arc_p = Path(res["archive_path"])
            man_p = Path(res["manifest_path"])
            r2.upload_and_verify(arc_p, f"{prefix}{arc_p.name}", "application/octet-stream")
            r2.upload_and_verify(man_p, f"{prefix}{man_p.name}", "application/json")
            pruned = r2.prune_older_than(prefix, args.retention_days)
            res["uploaded_to_r2"] = True
            res["r2_bucket"] = r2.bucket
            res["r2_prefix"] = prefix
            res["pruned_old_objects"] = pruned

        dur_ms = int((_time.perf_counter() - t0) * 1000)
        publish_backup_status(
            "storage",
            success=True,
            duration_ms=dur_ms,
            size_bytes=Path(res["archive_path"]).stat().st_size,
            file_count=res.get("file_count", 0),
            encrypted=True,
            uploaded_to_r2=bool(res.get("uploaded_to_r2")),
            verified_in_r2=bool(res.get("uploaded_to_r2")),
            retention_days=args.retention_days,
        )
        print(json.dumps(res, indent=2))
    except SystemExit:
        raise
    except Exception as exc:
        try:
            from utils.backup_monitoring import publish_backup_status
            publish_backup_status("storage", success=False, duration_ms=0, error_code=exc)
        except Exception:
            pass
        try:
            from backup_db import send_failure_alert
            send_failure_alert("[Clock-In] Employee Storage Backup FAILED", f"{type(exc).__name__}: {exc}")
        except Exception:
            pass
        print(f"STORAGE BACKUP FAILED: {type(exc).__name__}: {exc}", file=sys.stderr)
        raise SystemExit(1)


if __name__ == "__main__":
    main()
