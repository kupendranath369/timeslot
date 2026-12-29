"""
Independent pluggable file storage service for Clock-In.
- Development default: private local filesystem under backend/uploads/
- Production: private S3-compatible / Cloudflare R2 object storage via boto3
Enforces org-scoped paths, safe UUID filenames, path-traversal protection, and type/size validation.
"""
import os
import re
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Optional
from urllib.parse import unquote, urlparse

from fastapi import HTTPException

BASE_UPLOAD_DIR = Path(os.environ.get("LOCAL_STORAGE_DIR") or (Path(__file__).resolve().parent / "uploads"))

ALLOWED_MIME_EXT: dict[str, str] = {
    "image/jpeg": "jpg",
    "image/jpg": "jpg",
    "image/png": "png",
    "image/webp": "webp",
    "image/heic": "heic",
    "application/pdf": "pdf",
    "text/csv": "csv",
}

_SAFE_SEGMENT = re.compile(r"^[A-Za-z0-9_\-\.]+$")


def validate_file_signature(data: bytes, content_type: str) -> str:
    """Verify actual magic bytes match the declared MIME type to block polyglot/spoofed uploads."""
    ct = (content_type or "").lower().split(";")[0].strip()
    if ct not in ALLOWED_MIME_EXT:
        raise HTTPException(400, f"Unsupported file type: {ct}")
    if not data:
        raise HTTPException(400, "Uploaded file is empty")
    if ct in ("image/jpeg", "image/jpg"):
        if not data.startswith(b"\xff\xd8\xff"):
            raise HTTPException(400, "File content does not match JPEG signature")
        return "image/jpeg"
    if ct == "image/png":
        if not data.startswith(b"\x89PNG\r\n\x1a\n"):
            raise HTTPException(400, "File content does not match PNG signature")
        return "image/png"
    if ct == "image/webp":
        if len(data) < 12 or data[:4] != b"RIFF" or data[8:12] != b"WEBP":
            raise HTTPException(400, "File content does not match WebP signature")
        return "image/webp"
    if ct == "image/heic":
        if len(data) < 12 or data[4:8] != b"ftyp" or data[8:12] not in (b"heic", b"heix", b"hevc", b"mif1", b"msf1"):
            raise HTTPException(400, "File content does not match HEIC signature")
        return "image/heic"
    if ct == "application/pdf":
        if not data.startswith(b"%PDF-"):
            raise HTTPException(400, "File content does not match PDF signature")
        return "application/pdf"
    if ct == "text/csv":
        if b"\x00" in data[:4096]:
            raise HTTPException(400, "Invalid binary content in CSV file")
        return "text/csv"
    raise HTTPException(400, f"Unsupported file type: {ct}")


async def read_bounded_upload(upload_file, max_bytes: int) -> bytes:
    """Read an UploadFile in bounded chunks so oversized payloads fail fast without exhausting memory."""
    chunks: list[bytes] = []
    total = 0
    while True:
        chunk = await upload_file.read(65536)
        if not chunk:
            break
        total += len(chunk)
        if total > max_bytes:
            raise HTTPException(400, f"File exceeds maximum allowed size of {max_bytes // (1024 * 1024)} MB")
        chunks.append(chunk)
    data = b"".join(chunks)
    if not data:
        raise HTTPException(400, "Uploaded file is empty")
    return data


def validate_safe_key(storage_key: str) -> str:
    """Reject any path traversal attempts (.., leading /, backslashes, null bytes)."""
    if not storage_key or "\x00" in storage_key or "\\" in storage_key or storage_key.startswith("/"):
        raise HTTPException(400, "Invalid storage path")
    parts = storage_key.split("/")
    for p in parts:
        if p in ("", ".", "..") or not _SAFE_SEGMENT.match(p):
            raise HTTPException(400, "Invalid storage path segment")
    return storage_key


def build_org_key(org_id: str, category: str, user_id: str, content_type: str) -> tuple[str, str]:
    ct = (content_type or "").lower().split(";")[0].strip()
    if ct not in ALLOWED_MIME_EXT:
        raise HTTPException(400, f"Unsupported file type: {ct}")
    ext = ALLOWED_MIME_EXT[ct]
    key = f"{org_id}/{category}/{user_id}/{uuid.uuid4().hex}.{ext}"
    return validate_safe_key(key), ct


class LocalStorageBackend:
    def __init__(self, root: Path = BASE_UPLOAD_DIR):
        self.root = root.resolve()
        self.root.mkdir(parents=True, exist_ok=True)

    def _resolve(self, key: str) -> Path:
        validate_safe_key(key)
        dest = (self.root / key).resolve()
        if not str(dest).startswith(str(self.root)):
            raise HTTPException(400, "Path traversal blocked")
        return dest

    def put_bytes(self, key: str, data: bytes, content_type: str) -> dict:
        dest = self._resolve(key)
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_bytes(data)
        return {"path": key, "size": len(data), "backend": "local"}

    def get_bytes(self, key: str) -> bytes:
        dest = self._resolve(key)
        if not dest.exists() or not dest.is_file():
            raise HTTPException(404, "File not found")
        return dest.read_bytes()

    def delete(self, key: str) -> bool:
        dest = self._resolve(key)
        if dest.exists() and dest.is_file():
            dest.unlink()
            return True
        return False

    def exists(self, key: str) -> bool:
        dest = self._resolve(key)
        return dest.exists() and dest.is_file()


class S3CompatibleStorageBackend:
    """Private S3 / Cloudflare R2 storage backend (never uses public ACLs)."""

    def __init__(self):
        import boto3
        from botocore.config import Config

        self.bucket = os.environ["S3_BUCKET"]
        endpoint = (os.environ.get("S3_ENDPOINT_URL") or "").strip() or None
        self.is_r2 = (os.environ.get("STORAGE_BACKEND") or "").strip().lower() == "r2" or (
            bool(endpoint) and "r2.cloudflarestorage.com" in endpoint.lower()
        )
        self.client = boto3.client(
            "s3",
            endpoint_url=endpoint,
            aws_access_key_id=os.environ["S3_ACCESS_KEY_ID"],
            aws_secret_access_key=os.environ["S3_SECRET_ACCESS_KEY"],
            region_name=os.environ.get("S3_REGION", "auto"),
            config=Config(
                signature_version="s3v4",
                s3={"addressing_style": "path"},
                retries={"max_attempts": 3, "mode": "standard"},
            ),
        )

    def put_bytes(self, key: str, data: bytes, content_type: str) -> dict:
        validate_safe_key(key)
        kwargs = {
            "Bucket": self.bucket,
            "Key": key,
            "Body": data,
            "ContentType": content_type,
        }
        if not self.is_r2:
            kwargs["ACL"] = "private"
        self.client.put_object(**kwargs)
        return {"path": key, "size": len(data), "backend": "r2" if self.is_r2 else "s3"}

    def get_bytes(self, key: str) -> bytes:
        validate_safe_key(key)
        try:
            resp = self.client.get_object(Bucket=self.bucket, Key=key)
            return resp["Body"].read()
        except Exception:
            raise HTTPException(404, "File not found in object storage")

    def delete(self, key: str) -> bool:
        validate_safe_key(key)
        self.client.delete_object(Bucket=self.bucket, Key=key)
        return True

    def exists(self, key: str) -> bool:
        """Return True if object exists, False ONLY on structured 404/NoSuchKey/NotFound, raise otherwise."""
        validate_safe_key(key)
        try:
            self.client.head_object(Bucket=self.bucket, Key=key)
            return True
        except Exception as exc:
            resp = getattr(exc, "response", None)
            if isinstance(resp, dict):
                code = str((resp.get("Error") or {}).get("Code") or "").strip()
                status = (resp.get("ResponseMetadata") or {}).get("HTTPStatusCode")
                if status in (401, 403) or code in ("AccessDenied", "Forbidden", "NoSuchBucket"):
                    raise
                if code in ("404", "NoSuchKey", "NotFound") and status in (None, 404):
                    return False
                if status == 404 and not code:
                    return False
            raise

    def presigned_get_url(self, key: str, expires_in: int = 120) -> str:
        validate_safe_key(key)
        return self.client.generate_presigned_url(
            "get_object",
            Params={"Bucket": self.bucket, "Key": key},
            ExpiresIn=expires_in,
        )


_backend_instance: Optional[object] = None


def reset_storage_cache() -> None:
    global _backend_instance
    _backend_instance = None


def get_storage():
    global _backend_instance
    if _backend_instance is None:
        mode = (os.environ.get("STORAGE_BACKEND") or "local").strip().lower()
        app_env = (os.environ.get("APP_ENV") or "development").strip().lower()
        if mode in ("s3", "r2"):
            _backend_instance = S3CompatibleStorageBackend()
        elif app_env == "production" and os.environ.get("ALLOW_LOCAL_STORAGE_IN_PROD", "false").strip().lower() != "true":
            raise RuntimeError(
                "STORAGE_BACKEND must be set to 'r2' or 's3' in production (ephemeral local disk is blocked)."
            )
        else:
            root = Path(os.environ.get("LOCAL_STORAGE_DIR") or (Path(__file__).resolve().parent / "uploads"))
            _backend_instance = LocalStorageBackend(root=root)
    return _backend_instance


def _configured_internal_hosts() -> set[str]:
    hosts = {"clockin-api-sg.onrender.com", "clock-in-a4d85.web.app", "clock-in-a4d85.firebaseapp.com"}
    for env_k in ("PUBLIC_APP_URL", "API_BASE_URL", "S3_ENDPOINT_URL", "R2_PUBLIC_URL"):
        val = (os.environ.get(env_k) or "").strip()
        if val:
            h = (urlparse(val).hostname or "").strip().lower()
            if h:
                hosts.add(h)
    return hosts


def extract_internal_storage_key(raw_ref: Optional[str]) -> Optional[str]:
    """
    LC-5: Safely parse both relative and absolute URLs to extract internal storage keys.
    - Recognizes `/api/files/<key>` and `/files/<key>` on ANY host (preventing absolute-URL bypass)
      as well as configured internal app/R2 hosts.
    - Rejects encoded traversal (`%2e%2e`, `%2f`, `%5c`, null bytes) and malformed keys.
    - Preserves legitimate external http(s) URLs without ever fetching them.
    """
    if not raw_ref or not isinstance(raw_ref, str):
        return None
    s = raw_ref.strip()
    if not s:
        return None
    low = s.lower()
    if low.startswith("data:"):
        return None

    def _decode_and_check_safe(raw_path: str) -> str:
        # Reject double-encoding or encoded slashes/backslashes/nulls
        dec1 = unquote(raw_path)
        dec2 = unquote(dec1)
        if "\x00" in dec1 or "\x00" in dec2 or "\\" in dec1 or "\\" in dec2:
            raise HTTPException(400, "Invalid storage path")
        if ".." in dec1.split("/") or ".." in dec2.split("/"):
            raise HTTPException(400, "Invalid storage path")
        return validate_safe_key(dec1.lstrip("/"))

    if low.startswith("http://") or low.startswith("https://"):
        parsed = urlparse(s)
        p_path = parsed.path or ""
        host = (parsed.hostname or "").strip().lower()
        for prefix in ("/api/files/", "/files/"):
            if p_path.startswith(prefix):
                return _decode_and_check_safe(p_path[len(prefix):])
        if host in _configured_internal_hosts() or host.endswith(".r2.cloudflarestorage.com"):
            # Strip optional bucket prefix if path-style R2 URL
            trimmed = p_path.lstrip("/")
            bucket = (os.environ.get("S3_BUCKET") or "").strip()
            if bucket and trimmed.startswith(f"{bucket}/"):
                trimmed = trimmed[len(bucket) + 1:]
            if trimmed:
                return _decode_and_check_safe(trimmed)
        return None

    for prefix in ("/api/files/", "/files/"):
        if s.startswith(prefix):
            return _decode_and_check_safe(s[len(prefix):].split("?", 1)[0])

    cleaned = s.split("?", 1)[0].strip()
    if not cleaned:
        return None
    return _decode_and_check_safe(cleaned)


async def claim_internal_file_reference(
    db_handle: Any,
    oid: str,
    raw_ref: Optional[str],
    *,
    ref_kind: str,
    ref_id: Optional[str] = None,
    owner_id: Optional[str] = None,
    mark_purpose: Optional[str] = None,
    require_db_record: bool = True,
) -> Optional[str]:
    """
    Stage 5C.2C.4 Atomic Idempotent Writer-Side File Reference Claim (LC-1/LC-2/LC-5):
    - Uses `$addToSet` on `active_refs` with stable `"{ref_kind}:{ref_id}"` token so retries
      never inflate reference counts.
    - Blocks deleted, quarantined, delete_attempted, deleted_confirmed, or uncertain_r2_state
      files atomically via a single-document `find_one_and_update` on `db.files`.
    """
    key = extract_internal_storage_key(raw_ref)
    if key is None:
        return raw_ref
    if not key.startswith(f"{oid}/"):
        raise HTTPException(403, "Referenced file does not belong to your organisation")

    filt: dict[str, Any] = {
        "org_id": oid,
        "storage_path": key,
        "is_deleted": False,
        "$and": [
            {"$or": [{"purge_quarantine_token": {"$exists": False}}, {"purge_quarantine_token": None}]},
            {"$or": [{"purge_state": {"$exists": False}}, {"purge_state": None}]},
        ],
    }
    if owner_id:
        filt["owner_id"] = owner_id

    ref_token = f"{ref_kind}:{ref_id}" if ref_id else f"{ref_kind}:unkeyed"
    now_iso = datetime.now(timezone.utc).isoformat()
    set_fields: dict[str, Any] = {"last_referenced_at": now_iso}
    if mark_purpose:
        set_fields["purpose"] = mark_purpose

    updated = await db_handle.files.find_one_and_update(
        filt,
        {
            "$addToSet": {"active_refs": ref_token, "ref_kinds": ref_kind},
            "$set": set_fields,
        },
    )
    if updated is None:
        if not require_db_record:
            existing = await db_handle.files.find_one(
                {"org_id": oid, "storage_path": key},
                {"_id": 0, "is_deleted": 1, "purge_quarantine_token": 1, "purge_state": 1},
            )
            if existing and (
                existing.get("is_deleted")
                or existing.get("purge_quarantine_token")
                or existing.get("purge_state")
            ):
                raise HTTPException(409, "Referenced file has been deleted or quarantined; please upload again")
            return raw_ref
        raise HTTPException(409, "Referenced file is unavailable, deleted, or quarantined; please upload again")
    return raw_ref


async def release_internal_file_reference(
    db_handle: Any,
    oid: str,
    raw_ref: Optional[str],
    *,
    ref_kind: str,
    ref_id: str,
) -> bool:
    """
    LC-1 / LC-3: Atomically release a single entity's reference (`"{ref_kind}:{ref_id}"`)
    from `db.files.active_refs`, preserving references belonging to all other records.
    """
    try:
        key = extract_internal_storage_key(raw_ref)
    except HTTPException:
        return False
    if not key or not key.startswith(f"{oid}/"):
        return False
    ref_token = f"{ref_kind}:{ref_id}"
    res = await db_handle.files.update_one(
        {"org_id": oid, "storage_path": key},
        {"$pull": {"active_refs": ref_token}},
    )
    return res.modified_count > 0


async def replace_internal_file_reference(
    db_handle: Any,
    oid: str,
    old_ref: Optional[str],
    new_ref: Optional[str],
    *,
    ref_kind: str,
    ref_id: str,
    owner_id: Optional[str] = None,
    require_db_record: bool = False,
) -> Optional[str]:
    """LC-3: Claim new reference first, then release obsolete claim only after replacement succeeds."""
    if new_ref and new_ref != old_ref:
        await claim_internal_file_reference(
            db_handle, oid, new_ref, ref_kind=ref_kind, ref_id=ref_id, owner_id=owner_id, require_db_record=require_db_record
        )
    if old_ref and old_ref != new_ref:
        await release_internal_file_reference(db_handle, oid, old_ref, ref_kind=ref_kind, ref_id=ref_id)
    return new_ref


_SF1_MISSING_OBJECT_CODES = frozenset({"NoSuchKey", "NotFound", "404"})
_SF1_AUTH_PERM_CODES = frozenset({
    "AccessDenied", "Forbidden", "Unauthorized", "InvalidAccessKeyId",
    "SignatureDoesNotMatch", "ExpiredToken", "InvalidToken", "401", "403",
})
_SF1_BUCKET_OR_CONFIG_CODES = frozenset({"NoSuchBucket", "InvalidBucketName", "PermanentRedirect"})


def classify_storage_delete_error(exc: Exception) -> str:
    """
    Shared SF-1 structured storage deletion error classifier.
    Returns `"already_missing"` ONLY for unambiguous structured missing-object responses;
    returns `"failed"` for auth/permission, missing-bucket, network, timeout, or unknown errors.
    """
    if isinstance(exc, (PermissionError, TimeoutError, ConnectionError, OSError)) and not isinstance(exc, FileNotFoundError):
        return "failed"

    resp = getattr(exc, "response", None)
    if isinstance(resp, dict):
        err_dict = resp.get("Error") if isinstance(resp.get("Error"), dict) else {}
        meta_dict = resp.get("ResponseMetadata") if isinstance(resp.get("ResponseMetadata"), dict) else {}
        code = str(err_dict.get("Code") or "").strip()
        http_status = meta_dict.get("HTTPStatusCode")
        try:
            http_status = int(http_status) if http_status is not None else None
        except (TypeError, ValueError):
            http_status = None

        if http_status in (401, 403) or code in _SF1_AUTH_PERM_CODES:
            return "failed"
        if code in _SF1_BUCKET_OR_CONFIG_CODES:
            return "failed"
        if code in _SF1_MISSING_OBJECT_CODES and http_status in (None, 404):
            return "already_missing"
        if http_status == 404 and not code:
            return "already_missing"
        return "failed"

    if isinstance(exc, FileNotFoundError):
        return "already_missing"

    return "failed"


async def is_file_referenced_in_collections(
    db_handle: Any,
    oid: str,
    storage_path: str,
    *,
    exclude_attendance_ids: Optional[set[str]] = None,
) -> bool:
    """
    Stage 5C.2C.5B shared cross-collection reference check (covers both modern and legacy records
    missing `active_refs`, as well as raw keys, `/api/files/<key>`, `/files/<key>`, and absolute URLs).
    """
    variants = [storage_path, f"/api/files/{storage_path}", f"/files/{storage_path}"]
    abs_regex = {"$regex": rf"(?:^|/api/files/|/files/){re.escape(storage_path)}(?:\?.*)?$"}

    def _field_match(field: str) -> list[dict[str, Any]]:
        return [{field: {"$in": variants}}, {field: abs_regex}]

    # 1. Attendance (excluding optional expiring IDs for retention purge) — strictly org-scoped
    att_or = _field_match("selfie_path") + _field_match("sessions.selfie_path")
    att_q: dict[str, Any] = {"org_id": oid, "$or": att_or}
    if exclude_attendance_ids:
        att_q["id"] = {"$nin": list(exclude_attendance_ids)}
    if await db_handle.attendance.find_one(att_q, {"_id": 0, "id": 1}):
        return True

    # 2. Offline attendance
    if await db_handle.offline_attendance.find_one(
        {"org_id": oid, "$or": _field_match("selfie_url") + _field_match("evidence_url")},
        {"_id": 0, "id": 1},
    ):
        return True

    # 3. User profile photos & org logos
    if await db_handle.users.find_one(
        {"org_id": oid, "$or": _field_match("profile_photo_key") + _field_match("profile_photo_url")},
        {"_id": 0, "id": 1},
    ):
        return True
    if await db_handle.organisations.find_one(
        {"id": oid, "$or": _field_match("logo_key") + _field_match("logo_url")},
        {"_id": 0, "id": 1},
    ):
        return True

    # 4. Employee documents & expense claims
    if await db_handle.employee_documents.find_one(
        {"org_id": oid, "$or": _field_match("file_path") + _field_match("storage_path") + _field_match("url")},
        {"_id": 0, "id": 1},
    ):
        return True
    if await db_handle.claims.find_one(
        {"org_id": oid, "$or": _field_match("receipt_path") + _field_match("receipt_url")},
        {"_id": 0, "id": 1},
    ):
        return True

    # 5. Helpdesk, support, tasks, leaves, announcements, extended requests
    if await db_handle.helpdesk_tickets.find_one(
        {"org_id": oid, "$or": _field_match("attachment_url") + _field_match("comments.attachment_url")},
        {"_id": 0, "id": 1},
    ):
        return True
    if await db_handle.support_tickets.find_one({"org_id": oid, "$or": _field_match("attachment_url")}, {"_id": 0, "id": 1}):
        return True
    if await db_handle.tasks.find_one({"org_id": oid, "$or": _field_match("attachment_url")}, {"_id": 0, "id": 1}):
        return True
    if await db_handle.leaves.find_one({"org_id": oid, "$or": _field_match("attachment_url")}, {"_id": 0, "id": 1}):
        return True
    if await db_handle.announcements.find_one({"org_id": oid, "$or": _field_match("attachment_url")}, {"_id": 0, "id": 1}):
        return True
    if await db_handle.extended_requests.find_one(
        {"org_id": oid, "$or": _field_match("attachment_url") + _field_match("document_url") + _field_match("details.attachment_url") + _field_match("details.document_url")},
        {"_id": 0, "id": 1},
    ):
        return True

    return False


async def reconcile_file_deletion_state(
    db_handle: Any,
    oid: str,
    fdoc: dict[str, Any],
    store: Any,
    *,
    now_dt: datetime,
    ttl_seconds: int = 600,
) -> str:
    """
    CR-1 shared single-file deletion recovery helper (safe for both attendance selfies and HRMS files;
    never mutates attendance or HRMS collections).
    Returns one of: `"deleted_confirmed"`, `"restored"`, `"kept_uncertain"`.
    """
    from datetime import timedelta
    from fastapi.concurrency import run_in_threadpool

    sp = fdoc.get("storage_path")
    p_state = fdoc.get("purge_state")
    q_tok = fdoc.get("purge_quarantine_token")
    next_exp = (now_dt + timedelta(seconds=max(60, int(ttl_seconds)))).isoformat()

    match_q: dict[str, Any] = {"org_id": oid, "storage_path": sp}
    if q_tok is not None:
        match_q["purge_quarantine_token"] = q_tok

    if fdoc.get("r2_deleted_confirmed") or p_state == "deleted_confirmed":
        await db_handle.files.update_one(
            match_q,
            {
                "$set": {"purge_state": "deleted_confirmed", "r2_deleted_confirmed": True, "is_deleted": True},
                "$unset": {"purge_quarantine_token": "", "purge_quarantine_expires_at": ""},
            },
        )
        return "deleted_confirmed"

    if p_state == "quarantined":
        await db_handle.files.update_one(
            {**match_q, "purge_state": "quarantined"},
            {
                "$set": {"is_deleted": False},
                "$unset": {
                    "deleted_at": "",
                    "deleted_reason": "",
                    "purge_quarantine_token": "",
                    "purge_quarantined_at": "",
                    "purge_quarantine_expires_at": "",
                    "purge_state": "",
                },
            },
        )
        return "restored"

    exists_fn = getattr(store, "exists", None)
    if not callable(exists_fn):
        await db_handle.files.update_one(
            match_q,
            {"$set": {"is_deleted": True, "purge_state": "uncertain_r2_state", "purge_quarantine_expires_at": next_exp}},
        )
        return "kept_uncertain"

    try:
        still_exists = await run_in_threadpool(exists_fn, sp)
    except Exception:
        await db_handle.files.update_one(
            match_q,
            {"$set": {"is_deleted": True, "purge_state": "uncertain_r2_state", "purge_quarantine_expires_at": next_exp}},
        )
        return "kept_uncertain"

    if not still_exists:
        await db_handle.files.update_one(
            match_q,
            {
                "$set": {"is_deleted": True, "purge_state": "deleted_confirmed", "r2_deleted_confirmed": True},
                "$unset": {"purge_quarantine_token": "", "purge_quarantine_expires_at": ""},
            },
        )
        return "deleted_confirmed"

    # R-1 (Stage 5C.2C.5D): Once `delete_attempted` or `uncertain_r2_state` has been persisted,
    # NEVER restore `is_deleted: False` merely because `exists()` is True — a delayed worker
    # may still wake up and execute physical deletion. Instead, keep the object quarantined
    # (`is_deleted: True`) and idempotently complete physical deletion so recovery eventually
    # resolves to `deleted_confirmed` without ever exposing the object to new active references.
    if p_state in ("delete_attempted", "uncertain_r2_state"):
        delete_fn = getattr(store, "delete", None)
        if not callable(delete_fn):
            await db_handle.files.update_one(
                match_q,
                {"$set": {"is_deleted": True, "purge_state": "uncertain_r2_state", "purge_quarantine_expires_at": next_exp}},
            )
            return "kept_uncertain"
        try:
            del_res = await run_in_threadpool(delete_fn, sp)
            outcome = "deleted" if del_res is not False else "already_missing"
        except Exception as exc:
            outcome = classify_storage_delete_error(exc)
        if outcome in ("deleted", "already_missing"):
            await db_handle.files.update_one(
                match_q,
                {
                    "$set": {"is_deleted": True, "purge_state": "deleted_confirmed", "r2_deleted_confirmed": True},
                    "$unset": {"purge_quarantine_token": "", "purge_quarantine_expires_at": ""},
                },
            )
            return "deleted_confirmed"
        await db_handle.files.update_one(
            match_q,
            {"$set": {"is_deleted": True, "purge_state": "uncertain_r2_state", "purge_quarantine_expires_at": next_exp}},
        )
        return "kept_uncertain"

    # Legacy pre-CR-1 quarantine record (no `purge_state`) confirmed still present -> safe to restore
    await db_handle.files.update_one(
        match_q,
        {
            "$set": {"is_deleted": False},
            "$unset": {
                "deleted_at": "",
                "deleted_reason": "",
                "purge_quarantine_token": "",
                "purge_quarantined_at": "",
                "purge_quarantine_expires_at": "",
                "purge_state": "",
            },
        },
    )
    return "restored"


def is_definitive_db_write_failure(exc: Exception) -> bool:
    """
    R-2 (Stage 5C.2C.5D): Distinguish definitive database write rejections from ambiguous
    network, timeout, failover, or retryable errors where the write may still commit on primary.
    Returns False (ambiguous -> preserve uploaded object) for any network/timeout/reconnect error.
    """
    from pymongo.errors import (
        AutoReconnect,
        ConnectionFailure,
        DuplicateKeyError,
        ExecutionTimeout,
        NetworkTimeout,
        NotPrimaryError,
        PyMongoError,
        ServerSelectionTimeoutError,
        WTimeoutError,
        WriteError,
    )

    if isinstance(
        exc,
        (
            AutoReconnect,
            NetworkTimeout,
            ConnectionFailure,
            ExecutionTimeout,
            WTimeoutError,
            NotPrimaryError,
            ServerSelectionTimeoutError,
            TimeoutError,
            ConnectionError,
            OSError,
        ),
    ):
        return False

    has_label = getattr(exc, "has_error_label", None)
    if callable(has_label):
        try:
            if has_label("RetryableWriteError") or has_label("UnknownTransactionCommitResult"):
                return False
        except Exception:
            return False

    if isinstance(exc, (DuplicateKeyError, WriteError)):
        return True

    # Unknown PyMongoError subclasses default to ambiguous (fail-safe: preserve object)
    if isinstance(exc, PyMongoError):
        return False

    # Non-network application/validation/runtime errors are definitive failures
    return True
