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
import logging
import os
import secrets
import sys
import tarfile
import tempfile
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Optional

from cryptography.fernet import Fernet

SCRIPTS_DIR = Path(__file__).resolve().parent
BACKEND_DIR = SCRIPTS_DIR.parent
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

logging.basicConfig(level=logging.INFO, format="%(asctime)s [storage-backup] %(levelname)s %(message)s")
log = logging.getLogger("clockin.storage_backup")


def _sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _get_fernet() -> Fernet:
    key = (os.environ.get("BACKUP_ENCRYPTION_KEY") or "").strip()
    if not key:
        raise RuntimeError("BACKUP_ENCRYPTION_KEY must be set for encrypted storage backup/restore")
    return Fernet(key.encode("utf-8"))


def _build_r2_source_client():
    from backup_db import validate_r2_endpoint

    bucket = (os.environ.get("S3_BUCKET") or "").strip()
    raw_ep = (os.environ.get("S3_ENDPOINT_URL") or "").strip()
    ak = (os.environ.get("S3_ACCESS_KEY_ID") or "").strip()
    sk = (os.environ.get("S3_SECRET_ACCESS_KEY") or "").strip()
    region = (os.environ.get("S3_REGION") or "auto").strip()
    if not all((bucket, raw_ep, ak, sk)):
        raise RuntimeError("S3_BUCKET, S3_ENDPOINT_URL, S3_ACCESS_KEY_ID, and S3_SECRET_ACCESS_KEY are required for --source r2")
    endpoint, _ = validate_r2_endpoint(raw_ep, bucket)
    import boto3
    from botocore.config import Config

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
    # Microsecond UTC + random hex suffix prevents accidental same-second backup overwrites
    ts = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S_%fZ")
    uid = secrets.token_hex(3)
    archive_path = output_dir / f"clockin_files_{ts}_{uid}.tar.gz.enc"
    manifest_path = output_dir / f"clockin_files_{ts}_{uid}.manifest.json"

    buf = io.BytesIO()
    file_entries: list[dict] = []
    # Deterministic mtime=0 inside tar ensures identical file sets yield identical plaintext_tar_sha256
    with tarfile.open(fileobj=buf, mode="w:gz", mtime=0) as tf:
        for rel, raw in sorted(entries, key=lambda x: x[0]):
            rel_p = Path(rel)
            if rel_p.is_absolute() or ".." in rel_p.parts:
                raise RuntimeError("Unsafe source object path blocked during packaging")
            info = tarfile.TarInfo(name=rel)
            info.size = len(raw)
            info.mtime = 0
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
        "archive_size_bytes": len(enc_bytes),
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


def _r2_key_exists(r2: Any, key: str) -> bool:
    """Check if an object key already exists in R2 without overwriting it."""
    try:
        r2.client.head_object(Bucket=r2.bucket, Key=key)
        return True
    except Exception as exc:
        code = str(getattr(exc, "response", {}).get("Error", {}).get("Code", ""))
        if code in ("404", "NoSuchKey", "NotFound") or "404" in str(exc) or "NoSuchKey" in str(exc):
            return False
        raise


def _put_and_verify_with_retry(
    r2: Any,
    key: str,
    data: bytes,
    content_type: str,
    *,
    max_attempts: int = 3,
    backoff_seconds: float = 0.5,
) -> None:
    """
    Upload bytes and verify size via the real BackupR2Client interface (`put_bytes` + `verify_object`)
    with bounded retry for transient transport errors. Refuses to overwrite an existing key.
    """
    if _r2_key_exists(r2, key):
        raise RuntimeError("Refusing to overwrite existing backup object in R2")

    last_exc: Optional[BaseException] = None
    for attempt in range(1, max(1, max_attempts) + 1):
        try:
            r2.put_bytes(key, data, content_type)
            r2.verify_object(key, len(data))
            return
        except Exception as exc:
            last_exc = exc
            if attempt < max_attempts:
                log.warning(
                    "Storage backup upload attempt %d/%d failed (%s); retrying",
                    attempt,
                    max_attempts,
                    type(exc).__name__,
                )
                time.sleep(backoff_seconds * attempt)
    raise RuntimeError(f"Storage backup upload failed after {max_attempts} attempts: {type(last_exc).__name__}") from last_exc


def verify_remote_storage_archive(
    r2: Any,
    remote_arc_key: str,
    expected_archive_sha256: str,
    expected_plaintext_tar_sha256: str,
) -> dict[str, Any]:
    """
    Download the uploaded encrypted storage archive back from R2 and verify actual content integrity:
    1. Ciphertext SHA-256 matches `expected_archive_sha256` (catches same-size corruption).
    2. Fernet decryption succeeds.
    3. Plaintext tar.gz SHA-256 matches `expected_plaintext_tar_sha256`.
    """
    remote_bytes = r2.get_bytes(remote_arc_key)
    actual_enc_sha = _sha256(remote_bytes)
    if actual_enc_sha != expected_archive_sha256:
        raise RuntimeError("Remote storage archive ciphertext SHA-256 mismatch")
    plain_tar = _get_fernet().decrypt(remote_bytes)
    actual_plain_sha = _sha256(plain_tar)
    if actual_plain_sha != expected_plaintext_tar_sha256:
        raise RuntimeError("Remote storage archive plaintext SHA-256 mismatch")
    return {"remote_content_verified": True, "remote_bytes": len(remote_bytes)}


def _latest_remote_plaintext_sha256(r2: Any, prefix: str) -> Optional[str]:
    """Return plaintext_tar_sha256 from the newest remote storage manifest, if any."""
    try:
        objs = [o for o in r2.list_keys(prefix) if str(o.get("Key", "")).endswith(".manifest.json")]
        if not objs:
            return None
        objs.sort(key=lambda o: o.get("LastModified") or datetime.min.replace(tzinfo=timezone.utc), reverse=True)
        latest_man = json.loads(r2.get_bytes(objs[0]["Key"]).decode("utf-8"))
        return latest_man.get("plaintext_tar_sha256")
    except Exception:
        return None


def restore_encrypted_archive(
    archive_path: Path,
    restore_dir: Path,
    manifest_path: Path | None = None,
    *,
    org_id: Optional[str] = None,
) -> dict:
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
    skipped_other_org = 0
    org_prefix = f"{org_id.strip('/')}/" if org_id else None

    with tarfile.open(fileobj=io.BytesIO(plain_tar), mode="r:gz") as tf:
        for member in tf.getmembers():
            if not member.isfile():
                continue
            rel = Path(member.name)
            if rel.is_absolute() or ".." in rel.parts:
                raise RuntimeError("Unsafe archive path blocked during restoration")
            # Enforce organisation-level isolation when org_id is requested
            if org_prefix and not member.name.startswith(org_prefix):
                skipped_other_org += 1
                continue
            fobj = tf.extractfile(member)
            if fobj is None:
                continue
            raw = fobj.read()
            actual_sha = _sha256(raw)
            if member.name in expected_map and expected_map[member.name] != actual_sha:
                raise RuntimeError("Restored file SHA-256 checksum mismatch")
            dest = restore_dir / rel
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_bytes(raw)
            restored_files.append({"key": member.name, "size": len(raw), "sha256": actual_sha, "verified": True})

    return {
        "restored_count": len(restored_files),
        "skipped_other_org_count": skipped_other_org,
        "org_id_filter": org_id,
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
    parser.add_argument("--skip-duplicate", action="store_true", help="Skip R2 upload when archive content SHA-256 matches latest remote backup")
    parser.add_argument("--restore-archive", default=None)
    parser.add_argument("--restore-manifest", default=None)
    parser.add_argument("--restore-dir", default=None)
    parser.add_argument("--org-id", default=None, help="Optional organisation ID filter for isolated restoration")
    args = parser.parse_args()
    t0 = time.perf_counter()

    try:
        if args.restore_archive:
            if not args.restore_dir:
                raise SystemExit("--restore-dir is required with --restore-archive")
            mp = Path(args.restore_manifest) if args.restore_manifest else Path(str(args.restore_archive).replace(".tar.gz.enc", ".manifest.json"))
            res = restore_encrypted_archive(
                Path(args.restore_archive),
                Path(args.restore_dir),
                mp if mp.exists() else None,
                org_id=args.org_id,
            )
            # Redact individual employee file paths from stdout summary
            summary = {k: v for k, v in res.items() if k != "files"}
            print(json.dumps(summary, indent=2))
            return

        from utils.backup_monitoring import publish_backup_status_detailed

        out_dir = Path(args.output_dir) if args.output_dir else Path(tempfile.mkdtemp(prefix="clockin_file_bkp_"))
        if args.source == "r2":
            res = backup_r2_storage(out_dir)
        else:
            if not args.source_dir:
                raise SystemExit("--source-dir is required when --source local")
            res = backup_local_storage(Path(args.source_dir), out_dir)

        remote_verified = False
        duplicate_skipped = False
        if args.upload_r2:
            from backup_db import BackupR2Client
            r2 = BackupR2Client()
            prefix = args.r2_prefix.strip("/") + "/"
            arc_p = Path(res["archive_path"])
            man_p = Path(res["manifest_path"])

            if args.skip_duplicate:
                latest_sha = _latest_remote_plaintext_sha256(r2, prefix)
                if latest_sha and latest_sha == res.get("plaintext_tar_sha256"):
                    duplicate_skipped = True
                    remote_verified = True
                    log.info("Storage backup unchanged since latest remote archive; skipping duplicate upload")

            if not duplicate_skipped:
                arc_bytes = arc_p.read_bytes()
                man_bytes = man_p.read_bytes()
                remote_arc_key = f"{prefix}{arc_p.name}"
                remote_man_key = f"{prefix}{man_p.name}"
                _put_and_verify_with_retry(r2, remote_arc_key, arc_bytes, "application/octet-stream")
                _put_and_verify_with_retry(r2, remote_man_key, man_bytes, "application/json")
                rc = verify_remote_storage_archive(
                    r2,
                    remote_arc_key,
                    res["archive_sha256"],
                    res["plaintext_tar_sha256"],
                )
                remote_verified = bool(rc["remote_content_verified"])
                pruned = r2.prune_older_than(f"{prefix}clockin_files_", args.retention_days)
                res["pruned_old_objects"] = pruned

            res["uploaded_to_r2"] = True
            res["remote_content_verified"] = remote_verified
            res["duplicate_skipped"] = duplicate_skipped
            res["r2_bucket"] = r2.bucket
            res["r2_prefix"] = prefix

        dur_ms = int((time.perf_counter() - t0) * 1000)
        mon_res = publish_backup_status_detailed(
            "storage",
            success=True,
            duration_ms=dur_ms,
            size_bytes=Path(res["archive_path"]).stat().st_size,
            file_count=res.get("file_count", 0),
            encrypted=True,
            uploaded_to_r2=bool(res.get("uploaded_to_r2")),
            verified_in_r2=remote_verified,
            retention_days=args.retention_days,
        )
        # Emit strictly sanitized aggregate summary (no individual employee file names in logs/stdout)
        safe_out = {
            "status": "ok",
            "created_at": res.get("created_at"),
            "archive_filename": res.get("archive_filename"),
            "archive_size_bytes": res.get("archive_size_bytes"),
            "archive_sha256": res.get("archive_sha256"),
            "file_count": res.get("file_count", 0),
            "encrypted": True,
            "uploaded_to_r2": bool(res.get("uploaded_to_r2")),
            "remote_content_verified": remote_verified,
            "duplicate_skipped": duplicate_skipped,
            "pruned_old_objects": res.get("pruned_old_objects", 0),
            "monitoring_configured": mon_res["monitoring_configured"],
            "monitoring_status_published": mon_res["monitoring_status_published"],
            "monitoring_error_code": mon_res["monitoring_error_code"],
        }
        print(json.dumps(safe_out, indent=2))
    except SystemExit:
        raise
    except Exception as exc:
        dur_ms = int((time.perf_counter() - t0) * 1000)
        try:
            from utils.backup_monitoring import publish_backup_status_detailed
            publish_backup_status_detailed("storage", success=False, duration_ms=dur_ms, error_code=exc)
        except Exception:
            pass
        try:
            from backup_db import send_failure_alert
            send_failure_alert("[Clock-In] Employee Storage Backup FAILED", f"Error type: {type(exc).__name__}")
        except Exception:
            pass
        print(f"STORAGE BACKUP FAILED: {type(exc).__name__}", file=sys.stderr)
        raise SystemExit(1)


if __name__ == "__main__":
    main()
