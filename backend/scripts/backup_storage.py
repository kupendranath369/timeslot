"""
Clock-In Independent Encrypted File Storage Backup & Restore (Stage 4C.3A / 4C.3B / Stage 4).

Because Cloudflare R2 does not support S3 Object Versioning (`PutBucketVersioning` is
unimplemented), employee documents and profile photographs are backed up independently
as versioned, Fernet-encrypted `.tar.gz.enc` archives with SHA-256 per-file manifests
into the dedicated backup bucket (`clockin-db-backups/file_backups/`) or an isolated
local directory.

Memory Safety (Render Starter — 512 MB RAM):
Because archive packaging and Fernet encryption occur in memory (peak RAM ~3.3x
uncompressed source size + ~100 MB Python/boto3 baseline), a conservative default
maximum source size guard of 100 MiB (`DEFAULT_MAX_SOURCE_BYTES = 100 * 1024 * 1024`)
is enforced before and during source enumeration. Override via `--max-source-mb` or
`STORAGE_BACKUP_MAX_SOURCE_MB` only on higher-memory hosts.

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
import re
import secrets
import shutil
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

# Conservative default for 512 MB Render Starter (~3.3x peak RAM during in-memory tar + Fernet).
DEFAULT_MAX_SOURCE_MB = 100
DEFAULT_MAX_SOURCE_BYTES = DEFAULT_MAX_SOURCE_MB * 1024 * 1024
APPROVED_STORAGE_PREFIX = "file_backups/"
_VALID_BUCKET_RE = re.compile(r"^[a-z0-9][a-z0-9\-]{1,61}[a-z0-9]$")


class StorageBackupSizeLimitExceeded(RuntimeError):
    """Raised when cumulative source storage size exceeds the configured in-memory safety limit."""


class IncompleteSourceListingError(RuntimeError):
    """Raised when source storage enumeration is truncated, incomplete, or fails mid-read."""


def validate_bucket_name(raw_bucket: str, env_var_name: str) -> str:
    """Validate an S3/R2 bucket name without echoing raw values in error messages."""
    cleaned = (raw_bucket or "").strip()
    if not cleaned:
        raise ValueError(f"{env_var_name} is missing or empty")
    if "/" in cleaned or "\\" in cleaned or ".." in cleaned or not _VALID_BUCKET_RE.match(cleaned):
        raise ValueError(f"{env_var_name} has an invalid bucket name format")
    return cleaned


def validate_storage_bucket_separation(
    *,
    source: str,
    upload_r2: bool,
    source_bucket: Optional[str] = None,
    backup_bucket: Optional[str] = None,
    require_env: bool = True,
) -> dict[str, Optional[str]]:
    """
    Validate required bucket names and prevent S3_BUCKET and BACKUP_S3_BUCKET from
    referencing the same bucket BEFORE any storage listing, download, upload, or pruning.
    """
    raw_src = source_bucket if source_bucket is not None else (os.environ.get("S3_BUCKET") or "")
    raw_bkp = backup_bucket if backup_bucket is not None else (os.environ.get("BACKUP_S3_BUCKET") or "")

    src_bucket: Optional[str] = None
    bkp_bucket: Optional[str] = None
    if source == "r2":
        if require_env or raw_src.strip():
            src_bucket = validate_bucket_name(raw_src, "S3_BUCKET")
    if upload_r2:
        if require_env or raw_bkp.strip():
            bkp_bucket = validate_bucket_name(raw_bkp, "BACKUP_S3_BUCKET")
    if src_bucket and bkp_bucket and src_bucket.lower() == bkp_bucket.lower():
        raise ValueError(
            "Unsafe storage backup configuration: S3_BUCKET and BACKUP_S3_BUCKET must reference separate buckets"
        )
    return {"source_bucket": src_bucket, "backup_bucket": bkp_bucket}


def _resolve_max_source_bytes(cli_max_mb: Optional[float] = None) -> int:
    """Resolve configurable in-memory source size guard in bytes (CLI > env > conservative 100 MiB default)."""
    if cli_max_mb is not None:
        if cli_max_mb <= 0:
            raise ValueError("--max-source-mb must be a positive number")
        return int(cli_max_mb * 1024 * 1024)
    raw_bytes = (os.environ.get("STORAGE_BACKUP_MAX_SOURCE_BYTES") or "").strip()
    if raw_bytes:
        val = int(raw_bytes)
        if val <= 0:
            raise ValueError("STORAGE_BACKUP_MAX_SOURCE_BYTES must be positive")
        return val
    raw_mb = (os.environ.get("STORAGE_BACKUP_MAX_SOURCE_MB") or "").strip()
    if raw_mb:
        val = float(raw_mb)
        if val <= 0:
            raise ValueError("STORAGE_BACKUP_MAX_SOURCE_MB must be positive")
        return int(val * 1024 * 1024)
    return DEFAULT_MAX_SOURCE_BYTES


def _validate_r2_storage_prefix(raw_prefix: str) -> str:
    """Restrict private storage backup uploads and retention strictly to the approved `file_backups/` prefix."""
    cleaned = (raw_prefix or "").strip().strip("/")
    if not cleaned or ".." in cleaned.split("/"):
        raise ValueError("Invalid --r2-prefix: must be inside file_backups/")
    normalized = f"{cleaned}/"
    if normalized != APPROVED_STORAGE_PREFIX and not normalized.startswith(APPROVED_STORAGE_PREFIX):
        raise ValueError(f"Unsafe --r2-prefix: must start with '{APPROVED_STORAGE_PREFIX}'")
    return normalized


def _sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _get_fernet() -> Fernet:
    key = (os.environ.get("BACKUP_ENCRYPTION_KEY") or "").strip()
    if not key:
        raise RuntimeError("BACKUP_ENCRYPTION_KEY must be set for encrypted storage backup/restore")
    return Fernet(key.encode("utf-8"))


def _build_r2_source_client():
    from backup_db import validate_r2_endpoint

    raw_bucket = (os.environ.get("S3_BUCKET") or "").strip()
    raw_ep = (os.environ.get("S3_ENDPOINT_URL") or "").strip()
    ak = (os.environ.get("S3_ACCESS_KEY_ID") or "").strip()
    sk = (os.environ.get("S3_SECRET_ACCESS_KEY") or "").strip()
    region = (os.environ.get("S3_REGION") or "auto").strip()
    if not all((raw_bucket, raw_ep, ak, sk)):
        raise RuntimeError("S3_BUCKET, S3_ENDPOINT_URL, S3_ACCESS_KEY_ID, and S3_SECRET_ACCESS_KEY are required for --source r2")
    bucket = validate_bucket_name(raw_bucket, "S3_BUCKET")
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


def _package_entries(
    entries: list[tuple[str, bytes]],
    source_label: str,
    output_dir: Path,
    *,
    max_source_bytes: int = DEFAULT_MAX_SOURCE_BYTES,
) -> dict:
    total_source_bytes = sum(len(raw) for _, raw in entries)
    if total_source_bytes > max_source_bytes:
        raise StorageBackupSizeLimitExceeded(
            f"Source storage size ({total_source_bytes} bytes) exceeds configured limit ({max_source_bytes} bytes)"
        )

    if not entries:
        return {
            "created_at": datetime.now(timezone.utc).isoformat(),
            "source": source_label,
            "file_count": 0,
            "total_source_bytes": 0,
            "archive_path": None,
            "manifest_path": None,
            "archive_filename": None,
            "archive_size_bytes": 0,
            "archive_sha256": None,
            "plaintext_tar_sha256": None,
            "files": [],
            "empty_source": True,
        }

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
        "total_source_bytes": total_source_bytes,
        "archive_filename": archive_path.name,
        "archive_size_bytes": len(enc_bytes),
        "archive_sha256": _sha256(enc_bytes),
        "plaintext_tar_sha256": _sha256(plain_tar),
        "files": file_entries,
        "empty_source": False,
    }
    manifest_path.write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    return {"archive_path": str(archive_path), "manifest_path": str(manifest_path), **manifest}


def backup_local_storage(
    source_dir: Path,
    output_dir: Path,
    *,
    max_source_bytes: int = DEFAULT_MAX_SOURCE_BYTES,
) -> dict:
    if not source_dir.exists() or not source_dir.is_dir():
        raise FileNotFoundError("Local source directory does not exist or is inaccessible")
    entries: list[tuple[str, bytes]] = []
    cumulative_bytes = 0
    for fp in sorted(source_dir.rglob("*")):
        if fp.is_file():
            file_size = fp.stat().st_size
            if cumulative_bytes + file_size > max_source_bytes:
                raise StorageBackupSizeLimitExceeded(
                    f"Cumulative local source size exceeds configured limit ({max_source_bytes} bytes)"
                )
            raw = fp.read_bytes()
            if cumulative_bytes + len(raw) > max_source_bytes:
                raise StorageBackupSizeLimitExceeded(
                    f"Cumulative local source size exceeds configured limit ({max_source_bytes} bytes)"
                )
            cumulative_bytes += len(raw)
            entries.append((fp.relative_to(source_dir).as_posix(), raw))
    return _package_entries(entries, "local", output_dir, max_source_bytes=max_source_bytes)


def backup_r2_storage(
    output_dir: Path,
    *,
    max_source_bytes: int = DEFAULT_MAX_SOURCE_BYTES,
) -> dict:
    s3, bucket = _build_r2_source_client()
    entries: list[tuple[str, bytes]] = []
    cumulative_bytes = 0
    last_page_truncated = False
    paginator = s3.get_paginator("list_objects_v2")
    for page in paginator.paginate(Bucket=bucket):
        if not isinstance(page, dict):
            raise IncompleteSourceListingError("Malformed source storage listing page")
        is_truncated = bool(page.get("IsTruncated", False))
        if is_truncated and not page.get("NextContinuationToken"):
            raise IncompleteSourceListingError(
                "Source storage listing truncated without NextContinuationToken"
            )
        last_page_truncated = is_truncated
        for obj in page.get("Contents") or []:
            key = obj["Key"]
            reported_size = obj.get("Size")
            if reported_size is not None and (cumulative_bytes + int(reported_size)) > max_source_bytes:
                raise StorageBackupSizeLimitExceeded(
                    f"Cumulative R2 source size exceeds configured limit ({max_source_bytes} bytes)"
                )
            body = s3.get_object(Bucket=bucket, Key=key)["Body"].read()
            if reported_size is not None and len(body) != int(reported_size):
                raise IncompleteSourceListingError("Incomplete source object download: byte length mismatch")
            if cumulative_bytes + len(body) > max_source_bytes:
                raise StorageBackupSizeLimitExceeded(
                    f"Cumulative R2 source size exceeds configured limit ({max_source_bytes} bytes)"
                )
            cumulative_bytes += len(body)
            entries.append((key, body))
    if last_page_truncated:
        raise IncompleteSourceListingError("Source storage listing ended while still truncated")
    return _package_entries(entries, f"r2:{bucket}", output_dir, max_source_bytes=max_source_bytes)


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
    parser.add_argument("--r2-prefix", default=APPROVED_STORAGE_PREFIX, help="Prefix inside BACKUP_S3_BUCKET (restricted to file_backups/)")
    parser.add_argument("--retention-days", type=int, default=30, help="Retention days when pruning old archives in R2")
    parser.add_argument("--skip-duplicate", action="store_true", help="Skip R2 upload when archive content SHA-256 matches latest remote backup")
    parser.add_argument(
        "--max-source-mb",
        type=float,
        default=None,
        help=(
            f"Maximum cumulative source size in MiB before failing safely "
            f"(default: {DEFAULT_MAX_SOURCE_MB} MiB conservative guard for 512 MB Render Starter; "
            f"also configurable via STORAGE_BACKUP_MAX_SOURCE_MB)"
        ),
    )
    parser.add_argument("--restore-archive", default=None)
    parser.add_argument("--restore-manifest", default=None)
    parser.add_argument("--restore-dir", default=None)
    parser.add_argument("--org-id", default=None, help="Optional organisation ID filter for isolated restoration")
    args = parser.parse_args()
    t0 = time.perf_counter()
    created_temp_dir: Optional[Path] = None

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

        # Stage 5C.2B: Validate configured env bucket names & separation BEFORE any storage operations
        validate_storage_bucket_separation(source=args.source, upload_r2=bool(args.upload_r2), require_env=False)
        max_source_bytes = _resolve_max_source_bytes(args.max_source_mb)
        prefix = _validate_r2_storage_prefix(args.r2_prefix) if args.upload_r2 else APPROVED_STORAGE_PREFIX

        if args.output_dir:
            out_dir = Path(args.output_dir)
        else:
            created_temp_dir = Path(tempfile.mkdtemp(prefix="clockin_file_bkp_"))
            out_dir = created_temp_dir

        if args.source == "r2":
            res = backup_r2_storage(out_dir, max_source_bytes=max_source_bytes)
        else:
            if not args.source_dir:
                raise SystemExit("--source-dir is required when --source local")
            res = backup_local_storage(Path(args.source_dir), out_dir, max_source_bytes=max_source_bytes)

        # Empty source protection: NEVER upload empty archive, NEVER prune prior valid backups,
        # and NEVER publish a misleading Healthy/success=True backup status.
        if res.get("file_count", 0) == 0:
            log.warning(
                "Source storage is empty (0 files); skipping R2 upload and retention pruning to preserve existing backups"
            )
            dur_ms = int((time.perf_counter() - t0) * 1000)
            mon_res = publish_backup_status_detailed(
                "storage",
                success=False,
                duration_ms=dur_ms,
                size_bytes=0,
                file_count=0,
                encrypted=False,
                uploaded_to_r2=False,
                verified_in_r2=False,
                retention_days=args.retention_days,
                error_code="EmptySourceStorage",
            )
            safe_out = {
                "status": "empty_source",
                "created_at": res.get("created_at"),
                "archive_filename": None,
                "archive_size_bytes": 0,
                "archive_sha256": None,
                "file_count": 0,
                "total_source_bytes": 0,
                "encrypted": False,
                "uploaded_to_r2": False,
                "remote_content_verified": False,
                "duplicate_skipped": False,
                "pruned_old_objects": 0,
                "empty_source": True,
                "monitoring_configured": mon_res["monitoring_configured"],
                "monitoring_status_published": mon_res["monitoring_status_published"],
                "monitoring_error_code": mon_res["monitoring_error_code"],
            }
            print(json.dumps(safe_out, indent=2))
            return

        remote_verified = False
        duplicate_skipped = False
        if args.upload_r2:
            from backup_db import BackupR2Client
            r2 = BackupR2Client()
            resolved_src_bucket = str(res.get("source") or "")[3:] if str(res.get("source") or "").startswith("r2:") else None
            validate_storage_bucket_separation(
                source=args.source,
                upload_r2=True,
                source_bucket=resolved_src_bucket,
                backup_bucket=getattr(r2, "bucket", ""),
                require_env=True,
            )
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
                # Defense-in-depth: prune ONLY after verified non-empty backup and strictly under file_backups/clockin_files_
                if remote_verified and res.get("file_count", 0) > 0:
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
            "total_source_bytes": res.get("total_source_bytes", 0),
            "encrypted": True,
            "uploaded_to_r2": bool(res.get("uploaded_to_r2")),
            "remote_content_verified": remote_verified,
            "duplicate_skipped": duplicate_skipped,
            "pruned_old_objects": res.get("pruned_old_objects", 0),
            "empty_source": False,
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
            from utils.backup_monitoring import sanitize_allowlisted_error_code
            err_code = sanitize_allowlisted_error_code(exc)
            send_failure_alert(
                "[Clock-In] Employee Storage Backup FAILED",
                f"Error code: {err_code}",
                alert_type="storage_backup",
                error_code=err_code,
            )
        except Exception:
            pass
        print(f"STORAGE BACKUP FAILED: {type(exc).__name__}", file=sys.stderr)
        raise SystemExit(1)
    finally:
        # Always clean up script-created temp dirs; NEVER delete user-specified --output-dir
        if created_temp_dir is not None and created_temp_dir.exists():
            shutil.rmtree(created_temp_dir, ignore_errors=True)


if __name__ == "__main__":
    main()
