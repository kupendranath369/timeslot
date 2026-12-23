"""
Clock-In — Isolated Sanitized Backup Monitoring Module (Stage 4C.3D.1).

Security Isolation Guarantees:
- Uses dedicated, separate monitoring credentials (`BACKUP_MONITOR_S3_*`) targeting a
  separate private monitoring bucket (e.g. `clockin-backup-status`) — NEVER grants the
  production Web Service access to `clockin-db-backups` encrypted snapshots,
  `clockin-prod-private` employee files, `BACKUP_ENCRYPTION_KEY`, or `BACKUP_MONGO_URL`.
- Stores strictly sanitized aggregate metadata only (status, timestamps, duration,
  size_bytes, collection_count, total_documents, verification booleans, sanitized
  error_code). NEVER stores PII, database contents, credentials, or raw tracebacks.
- Preserves prior `last_successful_backup` when a subsequent backup attempt fails.
- Reporting failures are non-fatal and never damage existing backups.
- Implements a 60-second TTL in-memory cache with bounded R2 timeouts (3s connect / 4s read).
"""
from __future__ import annotations

import hashlib
import json
import logging
import os
import re
import threading
import time
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Optional
from urllib.parse import urlparse

logger = logging.getLogger("clockin.backup_monitor")

REQUIRED_R2_MONITOR_ENV_VARS = (
    "BACKUP_MONITOR_S3_BUCKET",
    "BACKUP_MONITOR_S3_ENDPOINT_URL",
    "BACKUP_MONITOR_S3_ACCESS_KEY_ID",
    "BACKUP_MONITOR_S3_SECRET_ACCESS_KEY",
)

CACHE_TTL_SECONDS = 60.0
WARN_AGE_HOURS = 26.0
CRIT_AGE_HOURS = 48.0

STATUS_KEYS = {
    "database": "status/database_backup.json",
    "storage": "status/storage_backup.json",
    "journal": "status/incremental_journal.json",
    "missed_checkout_scheduler": "status/missed_checkout_scheduler.json",
    "alert_submission": "status/alert_submission.json",
}

SCHEDULER_DELAY_HOURS = 3.0

ALLOWLISTED_ERROR_CODES = frozenset({
    "ConnectionError",
    "TimeoutError",
    "PermissionError",
    "AccessDenied",
    "NoSuchBucket",
    "NoSuchKey",
    "ValueError",
    "RuntimeError",
    "OSError",
    "PyMongoError",
    "ServerSelectionTimeoutError",
    "AutoReconnect",
    "NetworkTimeout",
    "OperationFailure",
    "ClientError",
    "EndpointConnectionError",
    "ReadTimeoutError",
    "ConnectTimeoutError",
    "HTTPException",
    "StorageBackupSizeLimitExceeded",
    "IncompleteSourceListingError",
    "EmptySourceStorage",
    "MissingConfig",
    "InvalidConfig",
    "AlertNotConfigured",
    "AlertHttpError",
    "AlertRateLimited",
    "AlertTransportError",
    "CheckpointMissing",
    "CheckpointCorrupt",
    "UnhandledError",
})

_ALERT_DEDUP_LOCK = threading.Lock()
DEFAULT_ALERT_COOLDOWN_MINUTES = 60
ALERT_INFLIGHT_LEASE_SECONDS = 120
CAS_MAX_ATTEMPTS = 4

_BACKUP_KIND_TO_ALERT_TYPE = {
    "database": "database_backup",
    "storage": "storage_backup",
    "journal": "incremental_journal",
}

_CACHE: dict[str, Any] = {"fetched_at": 0.0, "checked_at": None, "data": None}


def clear_monitoring_cache() -> None:
    _CACHE["fetched_at"] = 0.0
    _CACHE["checked_at"] = None
    _CACHE["data"] = None


def sanitize_allowlisted_error_code(err: Any) -> str:
    """
    Map an exception or code string strictly to an allowlisted privacy-safe error code.
    Never exposes raw exception messages, stack traces, credentials, or employee data.
    """
    if isinstance(err, BaseException):
        resp_code = (
            getattr(err, "response", {}).get("Error", {}).get("Code")
            if isinstance(getattr(err, "response", None), dict)
            else None
        )
        candidates = [str(resp_code)] if resp_code else []
        candidates.append(type(err).__name__)
        for base in type(err).__mro__:
            candidates.append(base.__name__)
        for cand in candidates:
            cleaned = re.sub(r"[^A-Za-z0-9_]", "", str(cand or ""))[:48]
            if cleaned in ALLOWLISTED_ERROR_CODES:
                return cleaned
        return "UnhandledError"
    cleaned = re.sub(r"[^A-Za-z0-9_]", "", str(err or ""))[:48]
    return cleaned if cleaned in ALLOWLISTED_ERROR_CODES else "UnhandledError"


def sanitize_alert_summary(detail: str, *, max_len: int = 240) -> str:
    """
    Scrub outbound alert text using the centralized privacy-strict Sentry scrubber
    so credentials, tokens, DB URIs, PII, salaries, GPS, and biometrics never leak.
    """
    from utils.sentry_config import scrub_text

    cleaned = scrub_text(str(detail or ""))
    cleaned = re.sub(r"[\r\n\t]+", " ", cleaned).strip()
    return cleaned[:max_len]


ALLOWED_SCHEDULER_INTERVAL_MINUTES = (15, 30, 60, 120)
DEFAULT_SCHEDULER_INTERVAL_MINUTES = 120


def get_scheduler_interval_minutes(override: Optional[int] = None) -> int:
    """Resolve configured missed-checkout scheduler interval (15, 30, 60, or 120 minutes)."""
    raw = override if override is not None else (os.environ.get("MISSED_CHECKOUT_SCHEDULER_INTERVAL_MINUTES") or "").strip()
    if raw == "" or raw is None:
        return DEFAULT_SCHEDULER_INTERVAL_MINUTES
    try:
        val = int(raw)
        if val in ALLOWED_SCHEDULER_INTERVAL_MINUTES:
            return val
    except ValueError:
        pass
    return DEFAULT_SCHEDULER_INTERVAL_MINUTES


def compute_next_scheduler_run_utc(
    now: Optional[datetime] = None,
    *,
    interval_hours: Optional[int] = None,
    interval_minutes: Optional[int] = None,
) -> str:
    """
    Next expected missed-checkout scheduler run aligned to UTC clock boundaries
    for supported intervals: 15, 30, 60, or 120 minutes.
    """
    ref = (now or datetime.now(timezone.utc)).astimezone(timezone.utc)
    if interval_minutes is not None:
        step_min = get_scheduler_interval_minutes(interval_minutes)
    elif interval_hours is not None:
        step_min = max(15, int(interval_hours) * 60)
    else:
        step_min = get_scheduler_interval_minutes()

    minutes_since_midnight = ref.hour * 60 + ref.minute
    next_slot_min = ((minutes_since_midnight // step_min) + 1) * step_min
    day_start = ref.replace(hour=0, minute=0, second=0, microsecond=0)
    candidate = day_start + timedelta(minutes=next_slot_min)
    return candidate.isoformat()


def is_scheduler_configured() -> bool:
    """Check whether missed-checkout scheduler is explicitly marked enabled via env var."""
    return str(os.environ.get("MISSED_CHECKOUT_SCHEDULER_ENABLED") or "").strip().lower() in (
        "1",
        "true",
        "yes",
        "on",
    )


def is_uptime_monitor_configured() -> bool:
    """Validate UPTIME_MONITOR_URL is a non-empty https:// URL before reporting Configured."""
    raw = (os.environ.get("UPTIME_MONITOR_URL") or "").strip()
    if not raw:
        return False
    parsed = urlparse(raw)
    return parsed.scheme == "https" and bool(parsed.netloc)


def sanitize_error_code(err: Any) -> str:
    """Return a short, privacy-safe error identifier (never raw exception details/PII)."""
    if isinstance(err, BaseException):
        resp_code = getattr(err, "response", {}).get("Error", {}).get("Code") if isinstance(getattr(err, "response", None), dict) else None
        raw = str(resp_code) if resp_code else type(err).__name__
    else:
        raw = str(err or "UnknownError")
    cleaned = re.sub(r"[^A-Za-z0-9_]", "", raw)[:48]
    return cleaned or "UnknownError"


def validate_monitor_endpoint(endpoint: str, bucket: str = "") -> tuple[bool, Optional[str]]:
    """
    Validate Cloudflare R2 monitoring endpoint format without logging or exposing URL values.
    Requires account-level https://<host> with no appended bucket path, query, or embedded credentials.
    """
    raw = (endpoint or "").strip().rstrip("/")
    parsed = urlparse(raw)
    if parsed.scheme != "https" or not parsed.netloc:
        return False, "InvalidEndpointFormat"
    if parsed.username or parsed.password:
        return False, "EndpointContainsCredentials"
    if parsed.query or parsed.fragment:
        return False, "InvalidEndpointFormat"
    if parsed.path and parsed.path != "/":
        if bucket and bucket.lower() in parsed.path.lower():
            return False, "EndpointContainsBucketPath"
        return False, "EndpointContainsPath"
    return True, None


def diagnose_monitor_configuration() -> dict[str, Any]:
    """
    Inspect monitoring configuration state safely.
    Returns ONLY variable names, boolean flags, and sanitized error codes — never values or secrets.
    """
    if (os.environ.get("BACKUP_MONITOR_LOCAL_DIR") or "").strip():
        return {
            "configured": True,
            "backend": "local",
            "missing_vars": [],
            "empty_vars": [],
            "endpoint_valid": True,
            "error_code": None,
        }

    missing_vars: list[str] = []
    empty_vars: list[str] = []
    for var_name in REQUIRED_R2_MONITOR_ENV_VARS:
        if var_name not in os.environ:
            missing_vars.append(var_name)
        elif not (os.environ.get(var_name) or "").strip():
            empty_vars.append(var_name)

    if missing_vars or empty_vars:
        err_code = "EmptyMonitorConfig" if (empty_vars and not missing_vars) else "MissingMonitorConfig"
        return {
            "configured": False,
            "backend": "none",
            "missing_vars": missing_vars,
            "empty_vars": empty_vars,
            "endpoint_valid": False,
            "error_code": err_code,
        }

    bucket = (os.environ.get("BACKUP_MONITOR_S3_BUCKET") or "").strip()
    endpoint = (os.environ.get("BACKUP_MONITOR_S3_ENDPOINT_URL") or "").strip()
    ep_ok, ep_err = validate_monitor_endpoint(endpoint, bucket)
    if not ep_ok:
        return {
            "configured": False,
            "backend": "r2",
            "missing_vars": [],
            "empty_vars": [],
            "endpoint_valid": False,
            "error_code": ep_err or "InvalidEndpointFormat",
        }

    return {
        "configured": True,
        "backend": "r2",
        "missing_vars": [],
        "empty_vars": [],
        "endpoint_valid": True,
        "error_code": None,
    }


def compute_next_daily_backup_utc(now: Optional[datetime] = None) -> str:
    """Next daily 2:00 AM IST (= 20:30 UTC) scheduled backup timestamp in ISO-8601 UTC."""
    ref = (now or datetime.now(timezone.utc)).astimezone(timezone.utc)
    candidate = ref.replace(hour=20, minute=30, second=0, microsecond=0)
    if candidate <= ref:
        candidate += timedelta(days=1)
    return candidate.isoformat()


def compute_next_hourly_journal_utc(now: Optional[datetime] = None, *, minute: int = 15) -> str:
    """
    Next hourly incremental journal run at `15 * * * *` UTC (= 45 minutes past every hour IST).
    Always returns an ISO-8601 UTC timestamp strictly after `now`.
    """
    ref = (now or datetime.now(timezone.utc)).astimezone(timezone.utc)
    candidate = ref.replace(minute=minute, second=0, microsecond=0)
    if candidate <= ref:
        candidate += timedelta(hours=1)
    return candidate.isoformat()


def _parse_iso(ts: Optional[str]) -> Optional[datetime]:
    if not ts or not isinstance(ts, str):
        return None
    try:
        dt = datetime.fromisoformat(ts.replace("Z", "+00:00"))
        return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)
    except Exception:
        return None


class LocalMonitorStore:
    """File-backed monitoring store for isolated local/CI testing (zero network calls)."""

    _LOCK = threading.Lock()

    def __init__(self, root_dir: Path) -> None:
        self.root = root_dir

    def is_configured(self) -> bool:
        return True

    @staticmethod
    def _etag_for_bytes(raw: bytes) -> str:
        return f'"{hashlib.sha256(raw).hexdigest()}"'

    def get_json_with_etag(self, key: str) -> tuple[Optional[dict[str, Any]], str, Optional[str]]:
        p = self.root / key
        with self._LOCK:
            if not p.exists():
                return None, "missing", None
            try:
                raw = p.read_bytes()
                data = json.loads(raw.decode("utf-8"))
                if not isinstance(data, dict):
                    return None, "corrupt", None
                return data, "ok", self._etag_for_bytes(raw)
            except Exception:
                return None, "corrupt", None

    def get_json(self, key: str) -> tuple[Optional[dict[str, Any]], str]:
        data, status, _etag = self.get_json_with_etag(key)
        return data, status

    def put_json_conditional(
        self,
        key: str,
        payload: dict[str, Any],
        *,
        if_match: Optional[str] = None,
        if_none_match: Optional[str] = None,
    ) -> tuple[bool, Optional[str]]:
        p = self.root / key
        raw = json.dumps(payload, indent=2).encode("utf-8")
        with self._LOCK:
            exists = p.exists()
            if if_none_match == "*" and exists:
                return False, "PreconditionFailed"
            if if_match is not None:
                if not exists:
                    return False, "PreconditionFailed"
                current_etag = self._etag_for_bytes(p.read_bytes())
                if current_etag != if_match:
                    return False, "PreconditionFailed"
            p.parent.mkdir(parents=True, exist_ok=True)
            tmp = p.with_suffix(f".{uuid.uuid4().hex[:8]}.tmp")
            tmp.write_bytes(raw)
            tmp.replace(p)
            return True, self._etag_for_bytes(raw)

    def put_json(self, key: str, payload: dict[str, Any]) -> None:
        self.put_json_conditional(key, payload)


class R2MonitorStore:
    """
    Separate Cloudflare R2 client scoped exclusively to BACKUP_MONITOR_S3_* credentials.
    Enforces bounded timeouts (3s connect, 4s read, max 1 attempt) so R2 outages never
    hang the Super Admin System Health endpoint.
    Supports atomic ETag conditional PutObject (`If-None-Match: "*"` and `If-Match`).
    """

    def __init__(self) -> None:
        self.bucket = (os.environ.get("BACKUP_MONITOR_S3_BUCKET") or "").strip()
        self.endpoint = (os.environ.get("BACKUP_MONITOR_S3_ENDPOINT_URL") or "").strip().rstrip("/")
        self.access_key = (os.environ.get("BACKUP_MONITOR_S3_ACCESS_KEY_ID") or "").strip()
        self.secret_key = (os.environ.get("BACKUP_MONITOR_S3_SECRET_ACCESS_KEY") or "").strip()
        self.region = (os.environ.get("BACKUP_MONITOR_S3_REGION") or "auto").strip()
        self._client = None

    def is_configured(self) -> bool:
        return all((self.bucket, self.endpoint, self.access_key, self.secret_key))

    def _get_client(self):
        if self._client is None:
            import boto3
            from botocore.config import Config

            self._client = boto3.client(
                "s3",
                endpoint_url=self.endpoint,
                aws_access_key_id=self.access_key,
                aws_secret_access_key=self.secret_key,
                region_name=self.region,
                config=Config(
                    signature_version="s3v4",
                    s3={"addressing_style": "path"},
                    connect_timeout=3,
                    read_timeout=4,
                    retries={"max_attempts": 1},
                ),
            )
        return self._client

    def get_json_with_etag(self, key: str) -> tuple[Optional[dict[str, Any]], str, Optional[str]]:
        if not self.is_configured():
            return None, "not_configured", None
        try:
            resp = self._get_client().get_object(Bucket=self.bucket, Key=key)
            raw = resp["Body"].read()
            etag = resp.get("ETag")
        except Exception as exc:
            err_code = str(getattr(exc, "response", {}).get("Error", {}).get("Code", ""))
            if err_code in ("NoSuchKey", "404") or "NoSuchKey" in str(exc):
                return None, "missing", None
            logger.warning("Backup monitor R2 read unavailable (%s)", type(exc).__name__)
            return None, "unavailable", None
        try:
            data = json.loads(raw.decode("utf-8"))
            if not isinstance(data, dict):
                return None, "corrupt", None
            return data, "ok", str(etag) if etag else None
        except Exception:
            return None, "corrupt", None

    def get_json(self, key: str) -> tuple[Optional[dict[str, Any]], str]:
        data, status, _etag = self.get_json_with_etag(key)
        return data, status

    def put_json_conditional(
        self,
        key: str,
        payload: dict[str, Any],
        *,
        if_match: Optional[str] = None,
        if_none_match: Optional[str] = None,
    ) -> tuple[bool, Optional[str]]:
        if not self.is_configured():
            raise RuntimeError("Backup monitoring R2 credentials not configured")
        body = json.dumps(payload, indent=2).encode("utf-8")
        kwargs: dict[str, Any] = {
            "Bucket": self.bucket,
            "Key": key,
            "Body": body,
            "ContentType": "application/json",
        }
        if if_none_match is not None:
            kwargs["IfNoneMatch"] = if_none_match
        elif if_match is not None:
            kwargs["IfMatch"] = if_match
        try:
            resp = self._get_client().put_object(**kwargs)
            return True, str(resp.get("ETag")) if isinstance(resp, dict) and resp.get("ETag") else None
        except Exception as exc:
            resp_meta = getattr(exc, "response", None) if isinstance(getattr(exc, "response", None), dict) else {}
            err_code = str(resp_meta.get("Error", {}).get("Code", ""))
            http_code = resp_meta.get("ResponseMetadata", {}).get("HTTPStatusCode")
            if err_code in ("PreconditionFailed", "ConditionalRequestConflict") or http_code in (409, 412):
                return False, "PreconditionFailed"
            raise

    def put_json(self, key: str, payload: dict[str, Any]) -> None:
        self.put_json_conditional(key, payload)


def get_default_monitor_store() -> Optional[Any]:
    local_dir = (os.environ.get("BACKUP_MONITOR_LOCAL_DIR") or "").strip()
    if local_dir:
        return LocalMonitorStore(Path(local_dir))
    r2 = R2MonitorStore()
    if r2.is_configured():
        return r2
    return None


def publish_backup_status_detailed(
    kind: str,
    *,
    success: bool,
    duration_ms: int,
    size_bytes: Optional[int] = None,
    collection_count: Optional[int] = None,
    total_documents: Optional[int] = None,
    file_count: Optional[int] = None,
    encrypted: bool = False,
    uploaded_to_r2: bool = False,
    verified_in_r2: bool = False,
    continuity_verified: Optional[bool] = None,
    recovery_verified: Optional[bool] = None,
    retention_days: Optional[int] = None,
    error_code: Any = None,
    store: Optional[Any] = None,
) -> dict[str, Any]:
    """
    Publish sanitized aggregate backup status to the isolated monitoring store and return
    safe diagnostic metadata (`monitoring_configured`, `monitoring_status_published`, `monitoring_error_code`).
    - Never logs credentials, raw exception messages, headers, or environment values.
    - Preserves prior `last_successful_backup` on failed attempts.
    - Non-fatal: never raises to callers so independent database backup success is preserved.
    """
    key = STATUS_KEYS.get(kind)
    if not key:
        logger.warning("Backup monitoring publication skipped: invalid kind (error_code=InvalidMonitorKind)")
        return {
            "monitoring_configured": False,
            "monitoring_status_published": False,
            "monitoring_error_code": "InvalidMonitorKind",
        }

    if store is None:
        diag = diagnose_monitor_configuration()
        if not diag["configured"]:
            if diag["missing_vars"] or diag["empty_vars"]:
                logger.info(
                    "Backup monitoring publication skipped: missing_vars=%s empty_vars=%s error_code=%s",
                    diag["missing_vars"],
                    diag["empty_vars"],
                    diag["error_code"],
                )
            else:
                logger.warning(
                    "Backup monitoring publication skipped: invalid R2 endpoint format (error_code=%s)",
                    diag["error_code"],
                )
            return {
                "monitoring_configured": False,
                "monitoring_status_published": False,
                "monitoring_error_code": diag["error_code"],
            }
        backend_label = diag["backend"]
        active_store = get_default_monitor_store()
    else:
        backend_label = "custom"
        active_store = store

    if active_store is None:
        logger.info("Backup monitoring publication skipped: monitor store unavailable (error_code=MissingMonitorConfig)")
        return {
            "monitoring_configured": False,
            "monitoring_status_published": False,
            "monitoring_error_code": "MissingMonitorConfig",
        }

    logger.info(
        "Backup monitoring configuration detected (backend=%s, kind=%s); attempting publication",
        backend_label,
        kind,
    )

    now_iso = datetime.now(timezone.utc).isoformat()
    try:
        existing, status = active_store.get_json(key)
        doc: dict[str, Any] = dict(existing) if (status == "ok" and isinstance(existing, dict)) else {}
        doc["schema_version"] = 1
        doc["kind"] = kind
        doc["updated_at"] = now_iso

        attempt_record: dict[str, Any] = {
            "at": now_iso,
            "status": "ok" if success else "failed",
            "duration_ms": max(0, int(duration_ms)),
        }
        if not success:
            attempt_record["error_code"] = sanitize_error_code(error_code)

        doc["last_attempt"] = attempt_record

        if success:
            success_block: dict[str, Any] = {
                "at": now_iso,
                "duration_ms": max(0, int(duration_ms)),
                "encrypted": bool(encrypted),
                "uploaded_to_r2": bool(uploaded_to_r2),
                "verified_in_r2": bool(verified_in_r2),
            }
            if size_bytes is not None:
                success_block["size_bytes"] = int(size_bytes)
            if collection_count is not None:
                success_block["collection_count"] = int(collection_count)
            if total_documents is not None:
                success_block["total_documents"] = int(total_documents)
            if file_count is not None:
                success_block["file_count"] = int(file_count)
            if retention_days is not None:
                success_block["retention_days"] = int(retention_days)
            if continuity_verified is not None:
                success_block["continuity_verified"] = bool(continuity_verified)
            if recovery_verified is not None:
                success_block["recovery_verified"] = bool(recovery_verified)
            doc["last_successful_backup"] = success_block
        else:
            # Preserve any existing `last_successful_backup` untouched!
            doc["last_failed_backup"] = {
                "at": now_iso,
                "duration_ms": max(0, int(duration_ms)),
                "error_code": sanitize_error_code(error_code),
            }

        active_store.put_json(key, doc)
        logger.info("Backup monitoring publication successful (kind=%s, key=%s)", kind, key)
        if success:
            mapped_alert_type = _BACKUP_KIND_TO_ALERT_TYPE.get(kind)
            if mapped_alert_type:
                clear_alert_cooldown(mapped_alert_type, store=active_store)
        return {
            "monitoring_configured": True,
            "monitoring_status_published": True,
            "monitoring_error_code": None,
        }
    except Exception as exc:
        err_code = sanitize_error_code(exc)
        logger.warning("Backup monitoring publication failed (non-fatal, kind=%s, error_code=%s)", kind, err_code)
        return {
            "monitoring_configured": True,
            "monitoring_status_published": False,
            "monitoring_error_code": err_code,
        }


def publish_backup_status(
    kind: str,
    *,
    success: bool,
    duration_ms: int,
    size_bytes: Optional[int] = None,
    collection_count: Optional[int] = None,
    total_documents: Optional[int] = None,
    file_count: Optional[int] = None,
    encrypted: bool = False,
    uploaded_to_r2: bool = False,
    verified_in_r2: bool = False,
    continuity_verified: Optional[bool] = None,
    recovery_verified: Optional[bool] = None,
    retention_days: Optional[int] = None,
    error_code: Any = None,
    store: Optional[Any] = None,
) -> bool:
    """Backward-compatible boolean wrapper around publish_backup_status_detailed()."""
    result = publish_backup_status_detailed(
        kind,
        success=success,
        duration_ms=duration_ms,
        size_bytes=size_bytes,
        collection_count=collection_count,
        total_documents=total_documents,
        file_count=file_count,
        encrypted=encrypted,
        uploaded_to_r2=uploaded_to_r2,
        verified_in_r2=verified_in_r2,
        continuity_verified=continuity_verified,
        recovery_verified=recovery_verified,
        retention_days=retention_days,
        error_code=error_code,
        store=store,
    )
    return bool(result["monitoring_status_published"])


def evaluate_backup_health(
    doc: Optional[dict[str, Any]],
    fetch_status: str,
    *,
    now: Optional[datetime] = None,
    warn_hours: float = WARN_AGE_HOURS,
    crit_hours: float = CRIT_AGE_HOURS,
    include_next_schedule: bool = True,
    schedule_mode: str = "daily",
) -> dict[str, Any]:
    """
    Evaluate a monitoring status document into one of the 6 canonical states:
    Healthy | Warning | Stale | Failed | Not configured | Monitoring unavailable.
    Never reports an unavailable or corrupt source as Healthy.
    For hourly schedules, `next_scheduled_backup` is populated ONLY when the job is
    actually configured/active (never fabricating a scheduled job before enablement).
    """
    ref_now = (now or datetime.now(timezone.utc)).astimezone(timezone.utc)
    initial_next = (
        compute_next_daily_backup_utc(ref_now)
        if (include_next_schedule and schedule_mode == "daily")
        else None
    )
    base: dict[str, Any] = {
        "status": "Not configured",
        "severity": "grey",
        "last_successful_backup": None,
        "last_attempt": None,
        "last_failed_backup": None,
        "backup_age_hours": None,
        "duration_ms": None,
        "size_bytes": None,
        "collection_count": None,
        "total_documents": None,
        "file_count": None,
        "encrypted": None,
        "uploaded_to_r2": None,
        "verified_in_r2": None,
        "continuity_verified": None,
        "recovery_verified": False,
        "failure_category": None,
        "next_scheduled_backup": initial_next,
        "source": "r2_monitor" if fetch_status != "not_configured" else "none",
    }

    if fetch_status == "not_configured":
        return base
    if fetch_status in ("unavailable", "corrupt"):
        base["status"] = "Monitoring unavailable"
        base["severity"] = "grey"
        base["reason"] = "corrupt_manifest" if fetch_status == "corrupt" else "monitor_unreachable"
        return base
    if fetch_status == "missing" or not isinstance(doc, dict):
        base["status"] = "Not configured"
        base["severity"] = "grey"
        base["reason"] = "manifest_missing"
        return base

    last_ok = doc.get("last_successful_backup") if isinstance(doc.get("last_successful_backup"), dict) else None
    last_att = doc.get("last_attempt") if isinstance(doc.get("last_attempt"), dict) else None
    last_fail = doc.get("last_failed_backup") if isinstance(doc.get("last_failed_backup"), dict) else None

    base["last_attempt"] = last_att
    base["last_failed_backup"] = last_fail

    ok_dt = _parse_iso(last_ok.get("at")) if last_ok else None
    fail_dt = _parse_iso(last_fail.get("at")) if last_fail else None

    if last_ok and ok_dt:
        age_hours = round(max(0.0, (ref_now - ok_dt).total_seconds() / 3600.0), 2)
        base.update({
            "last_successful_backup": last_ok.get("at"),
            "backup_age_hours": age_hours,
            "duration_ms": last_ok.get("duration_ms"),
            "size_bytes": last_ok.get("size_bytes"),
            "collection_count": last_ok.get("collection_count"),
            "total_documents": last_ok.get("total_documents"),
            "file_count": last_ok.get("file_count"),
            "encrypted": last_ok.get("encrypted"),
            "uploaded_to_r2": last_ok.get("uploaded_to_r2"),
            "verified_in_r2": last_ok.get("verified_in_r2"),
            "continuity_verified": last_ok.get("continuity_verified"),
            "recovery_verified": bool(last_ok.get("recovery_verified", False)),
        })
        # Fail closed for hourly incremental journals: missing/null/false continuity_verified MUST NOT produce Healthy
        if schedule_mode == "hourly":
            continuity_ok = last_ok.get("continuity_verified") is True
        else:
            continuity_ok = last_ok.get("continuity_verified", True) is not False

        integrity_ok = (
            (last_ok.get("encrypted") is True)
            and (last_ok.get("uploaded_to_r2") is True)
            and (last_ok.get("verified_in_r2") is True)
        )
        verified_ok = integrity_ok and continuity_ok
        newer_failure = bool(fail_dt and fail_dt > ok_dt)

        if not integrity_ok:
            base["status"] = "Failed"
            base["severity"] = "red"
            base["failure_category"] = "integrity_failure"
        elif not continuity_ok:
            base["status"] = "Failed"
            base["severity"] = "red"
            base["failure_category"] = "continuity_failure"
        elif age_hours > crit_hours:
            base["status"] = "Failed" if newer_failure else "Stale"
            base["severity"] = "red"
            base["failure_category"] = "export_failure" if newer_failure else "stale_backup"
        elif age_hours > warn_hours or newer_failure:
            base["status"] = "Warning"
            base["severity"] = "amber"
            base["failure_category"] = "export_failure" if newer_failure else "aging_backup"
        else:
            base["status"] = "Healthy"
            base["severity"] = "green"
            base["failure_category"] = None
        if include_next_schedule and schedule_mode == "hourly":
            base["next_scheduled_backup"] = compute_next_hourly_journal_utc(ref_now)
    elif last_fail:
        base["status"] = "Failed"
        base["severity"] = "red"
        base["failure_category"] = "export_failure"
        if include_next_schedule and schedule_mode == "hourly":
            base["next_scheduled_backup"] = compute_next_hourly_journal_utc(ref_now)
    else:
        base["status"] = "Monitoring unavailable"
        base["severity"] = "grey"
        base["reason"] = "corrupt_manifest"

    return base


def publish_scheduler_status(
    *,
    success: bool,
    duration_ms: int,
    records_processed: int = 0,
    failures_count: int = 0,
    audits_recovered: int = 0,
    error_code: Any = None,
    interval_minutes: Optional[int] = None,
    store: Optional[Any] = None,
) -> dict[str, Any]:
    """
    Publish strictly sanitized persistent status for the missed-checkout scheduler
    to `status/missed_checkout_scheduler.json` in the isolated monitoring bucket.
    - Non-fatal: never raises and never interrupts attendance processing.
    - Preserves `last_successful_run` untouched when a subsequent execution fails.
    - Never triggers outbound alerts (prevents recursive monitoring alerts).
    """
    key = STATUS_KEYS["missed_checkout_scheduler"]
    if store is None:
        diag = diagnose_monitor_configuration()
        if not diag["configured"]:
            return {
                "monitoring_configured": False,
                "monitoring_status_published": False,
                "monitoring_error_code": diag["error_code"],
            }
        active_store = get_default_monitor_store()
    else:
        active_store = store

    if active_store is None:
        return {
            "monitoring_configured": False,
            "monitoring_status_published": False,
            "monitoring_error_code": "MissingMonitorConfig",
        }

    now_iso = datetime.now(timezone.utc).isoformat()
    safe_err = sanitize_allowlisted_error_code(error_code) if not success else None
    try:
        existing, status = active_store.get_json(key)
        doc: dict[str, Any] = dict(existing) if (status == "ok" and isinstance(existing, dict)) else {}
        doc["schema_version"] = 1
        doc["kind"] = "missed_checkout_scheduler"
        doc["updated_at"] = now_iso
        doc["interval_minutes"] = get_scheduler_interval_minutes(interval_minutes)

        attempt: dict[str, Any] = {
            "at": now_iso,
            "status": "ok" if success else "failed",
            "duration_ms": max(0, int(duration_ms)),
            "records_processed": max(0, int(records_processed)),
            "failures_count": max(0, int(failures_count)),
        }
        if safe_err:
            attempt["error_code"] = safe_err
        doc["last_attempt"] = attempt

        if success:
            doc["last_successful_run"] = {
                "at": now_iso,
                "duration_ms": max(0, int(duration_ms)),
                "records_processed": max(0, int(records_processed)),
                "failures_count": max(0, int(failures_count)),
                "audits_recovered": max(0, int(audits_recovered)),
            }
        else:
            doc["last_failed_run"] = {
                "at": now_iso,
                "duration_ms": max(0, int(duration_ms)),
                "records_processed": max(0, int(records_processed)),
                "failures_count": max(0, int(failures_count)),
                "error_code": safe_err,
            }

        active_store.put_json(key, doc)
        if success:
            clear_alert_cooldown("missed_checkout_scheduler", store=active_store)
        return {
            "monitoring_configured": True,
            "monitoring_status_published": True,
            "monitoring_error_code": None,
        }
    except Exception as exc:
        err = sanitize_allowlisted_error_code(exc)
        logger.warning("Scheduler monitoring publication failed (non-fatal, error_code=%s)", err)
        return {
            "monitoring_configured": True,
            "monitoring_status_published": False,
            "monitoring_error_code": err,
        }


def evaluate_scheduler_health(
    doc: Optional[dict[str, Any]],
    fetch_status: str,
    *,
    now: Optional[datetime] = None,
    configured: Optional[bool] = None,
    delay_hours: Optional[float] = None,
    interval_minutes: Optional[int] = None,
) -> dict[str, Any]:
    """
    Evaluate persistent missed-checkout scheduler status into one of 6 canonical states:
    Not configured | Pending first run | Healthy | Delayed | Failed | Monitoring unavailable.
    Never reports Healthy when no successful execution has occurred.
    Automatically scales next-run and Delayed thresholds to 15/30/60/120 min intervals.
    """
    ref_now = (now or datetime.now(timezone.utc)).astimezone(timezone.utc)
    is_cfg = is_scheduler_configured() if configured is None else bool(configured)
    doc_interval = doc.get("interval_minutes") if isinstance(doc, dict) else None
    eff_interval_min = get_scheduler_interval_minutes(
        interval_minutes if interval_minutes is not None else doc_interval
    )
    eff_delay_hours = (
        float(delay_hours)
        if delay_hours is not None
        else (
            max(round((eff_interval_min * 2.5) / 60.0, 2), 0.75)
            if eff_interval_min < 120
            else float(SCHEDULER_DELAY_HOURS)
        )
    )

    base: dict[str, Any] = {
        "status": "Not configured",
        "severity": "grey",
        "last_attempted_execution": None,
        "last_successful_execution": None,
        "last_failed_execution": None,
        "duration_ms": None,
        "records_processed": None,
        "failures_count": None,
        "error_code": None,
        "interval_minutes": eff_interval_min,
        "next_expected_execution": compute_next_scheduler_run_utc(ref_now, interval_minutes=eff_interval_min) if is_cfg else None,
        "last_monitoring_update": None,
        "age_hours": None,
        "source": "r2_monitor" if fetch_status != "not_configured" else "none",
    }

    if fetch_status == "not_configured":
        return base
    if fetch_status in ("unavailable", "corrupt"):
        base["status"] = "Monitoring unavailable"
        base["severity"] = "grey"
        base["reason"] = "corrupt_manifest" if fetch_status == "corrupt" else "monitor_unreachable"
        return base
    if fetch_status == "missing" or not isinstance(doc, dict):
        if is_cfg:
            base["status"] = "Pending first run"
            base["severity"] = "amber"
            base["reason"] = "awaiting_first_execution"
        else:
            base["status"] = "Not configured"
            base["severity"] = "grey"
            base["reason"] = "manifest_missing"
        return base

    last_ok = doc.get("last_successful_run") if isinstance(doc.get("last_successful_run"), dict) else None
    last_att = doc.get("last_attempt") if isinstance(doc.get("last_attempt"), dict) else None
    last_fail = doc.get("last_failed_run") if isinstance(doc.get("last_failed_run"), dict) else None

    base["last_monitoring_update"] = doc.get("updated_at")
    base["last_attempted_execution"] = last_att.get("at") if last_att else None
    base["last_failed_execution"] = last_fail.get("at") if last_fail else None
    # Once a manifest exists, scheduler has executed at least once -> expose next expected execution if configured
    if is_cfg or last_ok or last_att:
        base["next_expected_execution"] = compute_next_scheduler_run_utc(ref_now, interval_minutes=eff_interval_min)

    ok_dt = _parse_iso(last_ok.get("at")) if last_ok else None
    fail_dt = _parse_iso(last_fail.get("at")) if last_fail else None

    if last_ok and ok_dt:
        age_hours = round(max(0.0, (ref_now - ok_dt).total_seconds() / 3600.0), 2)
        base.update({
            "last_successful_execution": last_ok.get("at"),
            "duration_ms": last_ok.get("duration_ms"),
            "records_processed": last_ok.get("records_processed"),
            "failures_count": last_ok.get("failures_count"),
            "age_hours": age_hours,
        })
        newer_failure = bool(fail_dt and fail_dt > ok_dt)
        if newer_failure:
            base["status"] = "Failed"
            base["severity"] = "red"
            base["error_code"] = last_fail.get("error_code") if last_fail else None
        elif age_hours > eff_delay_hours:
            base["status"] = "Delayed"
            base["severity"] = "amber"
        else:
            base["status"] = "Healthy"
            base["severity"] = "green"
    elif last_fail and fail_dt:
        base.update({
            "status": "Failed",
            "severity": "red",
            "duration_ms": last_fail.get("duration_ms"),
            "records_processed": last_fail.get("records_processed"),
            "failures_count": last_fail.get("failures_count"),
            "error_code": last_fail.get("error_code"),
        })
    else:
        base["status"] = "Monitoring unavailable"
        base["severity"] = "grey"
        base["reason"] = "corrupt_manifest"

    return base


def get_alert_cooldown_minutes(override: Optional[int] = None) -> int:
    """Resolve operational alert deduplication cooldown in minutes (default 60)."""
    if override is not None:
        return max(0, int(override))
    raw = (os.environ.get("ALERT_COOLDOWN_MINUTES") or "").strip()
    if not raw:
        return DEFAULT_ALERT_COOLDOWN_MINUTES
    try:
        return max(0, int(raw))
    except ValueError:
        return DEFAULT_ALERT_COOLDOWN_MINUTES


def _normalize_alert_type(alert_type: str) -> str:
    return re.sub(r"[^a-z0-9_]", "", str(alert_type or "system").lower())[:40] or "system"


def _read_store_with_etag(active_store: Any, key: str) -> tuple[Optional[dict[str, Any]], str, Optional[str]]:
    if hasattr(active_store, "get_json_with_etag"):
        return active_store.get_json_with_etag(key)
    data, status = active_store.get_json(key)
    return data, status, None


def _write_store_conditional(
    active_store: Any,
    key: str,
    payload: dict[str, Any],
    *,
    status: str,
    etag: Optional[str],
) -> tuple[bool, Optional[str]]:
    if hasattr(active_store, "put_json_conditional"):
        if status == "missing":
            return active_store.put_json_conditional(key, payload, if_none_match="*")
        if etag:
            return active_store.put_json_conditional(key, payload, if_match=etag)
        return active_store.put_json_conditional(key, payload)
    active_store.put_json(key, payload)
    return True, None


def build_alert_idempotency_key(
    alert_type: str,
    error_code: Any,
    *,
    incident_id: Optional[str] = None,
    now: Optional[datetime] = None,
    cooldown_minutes: Optional[int] = None,
) -> str:
    """
    Build a Resend Idempotency-Key that stays identical across all retries of the
    same incident, while generating a fresh key for each genuine new incident after
    recovery or cooldown expiry (avoiding Resend's 24-hour key retention conflicts).
    """
    safe_type = _normalize_alert_type(alert_type)
    safe_code = sanitize_allowlisted_error_code(error_code)
    token = re.sub(r"[^A-Za-z0-9_-]", "", str(incident_id or ""))[:24]
    if not token:
        token = uuid.uuid4().hex[:12]
    return f"clockin-alert-{safe_type}-{safe_code}-{token}"[:200]


def acquire_alert_dispatch_slot(
    alert_type: str,
    error_code: Any,
    *,
    cooldown_minutes: Optional[int] = None,
    store: Optional[Any] = None,
    now: Optional[datetime] = None,
) -> tuple[bool, str, str]:
    """
    Check persistent R2 alert deduplication state (`status/alert_submission.json`)
    and atomically claim an in-flight lease using ETag conditional PutObject
    (`If-None-Match: "*"` on creation, `If-Match: <etag>` on update).
    - Separate alert types and error codes never suppress one another.
    - Failed submissions do NOT activate cooldown (only confirmed submissions do).
    - Concurrent workers racing for the same (alert_type, error_code) resolve via
      CAS conflict re-read so at most one worker dispatches.
    - Returns `(allowed, reason, incident_id)` where `incident_id` is a fresh token
      for this genuine incident (preventing Resend 24h idempotency collisions after
      recovery or cooldown expiry).
    """
    cd_min = get_alert_cooldown_minutes(cooldown_minutes)
    fresh_incident = uuid.uuid4().hex[:12]
    if cd_min <= 0:
        return True, "cooldown_disabled", fresh_incident

    ref = (now or datetime.now(timezone.utc)).astimezone(timezone.utc)
    safe_type = _normalize_alert_type(alert_type)
    safe_code = sanitize_allowlisted_error_code(error_code)
    dedup_key = f"{safe_type}:{safe_code}"
    key = STATUS_KEYS["alert_submission"]

    with _ALERT_DEDUP_LOCK:
        active_store = store if store is not None else get_default_monitor_store()
        if active_store is None:
            return True, "store_unconfigured", fresh_incident
        try:
            for _attempt in range(CAS_MAX_ATTEMPTS):
                existing, status, etag = _read_store_with_etag(active_store, key)
                if status in ("unavailable", "corrupt"):
                    return True, "store_unavailable", fresh_incident
                doc: dict[str, Any] = dict(existing) if (status == "ok" and isinstance(existing, dict)) else {}
                dedup = dict(doc.get("dedup_state") or {}) if isinstance(doc.get("dedup_state"), dict) else {}
                entry = dedup.get(dedup_key) if isinstance(dedup.get(dedup_key), dict) else {}

                last_sub = entry.get("last_submitted_at")
                if isinstance(last_sub, str) and last_sub:
                    last_dt = _parse_iso(last_sub)
                    if last_dt is not None and (ref - last_dt) < timedelta(minutes=cd_min):
                        return False, "cooldown_active", ""

                inflight = entry.get("inflight_until")
                if isinstance(inflight, str) and inflight:
                    inf_dt = _parse_iso(inflight)
                    if inf_dt is not None and ref < inf_dt:
                        return False, "inflight_duplicate", ""

                new_entry = dict(entry)
                new_entry["inflight_until"] = (ref + timedelta(seconds=ALERT_INFLIGHT_LEASE_SECONDS)).isoformat()
                new_entry["incident_id"] = fresh_incident
                dedup[dedup_key] = new_entry
                doc["schema_version"] = 1
                doc["kind"] = "alert_submission"
                doc["dedup_state"] = dedup
                written, err_reason = _write_store_conditional(
                    active_store, key, doc, status=status, etag=etag
                )
                if written:
                    return True, "acquired", fresh_incident
                if err_reason != "PreconditionFailed":
                    return True, "store_unavailable", fresh_incident
            # CAS conflict persisted across all rounds -> another worker won the slot
            return False, "cas_conflict", ""
        except Exception as exc:
            logger.warning(
                "Alert dedup store unavailable; proceeding fail-open (error_code=%s)",
                sanitize_allowlisted_error_code(exc),
            )
            return True, "store_unavailable", fresh_incident


def renew_alert_dispatch_lease(
    alert_type: str,
    error_code: Any,
    incident_id: str,
    *,
    store: Optional[Any] = None,
    now: Optional[datetime] = None,
) -> bool:
    """
    Extend the in-flight lease before a retry sleep so slow HTTP timeouts or
    Retry-After waits cannot let another worker dispatch a duplicate alert.
    """
    if not incident_id:
        return False
    ref = (now or datetime.now(timezone.utc)).astimezone(timezone.utc)
    safe_type = _normalize_alert_type(alert_type)
    safe_code = sanitize_allowlisted_error_code(error_code)
    dedup_key = f"{safe_type}:{safe_code}"
    key = STATUS_KEYS["alert_submission"]

    with _ALERT_DEDUP_LOCK:
        active_store = store if store is not None else get_default_monitor_store()
        if active_store is None:
            return False
        try:
            for _attempt in range(CAS_MAX_ATTEMPTS):
                existing, status, etag = _read_store_with_etag(active_store, key)
                if status != "ok" or not isinstance(existing, dict):
                    return False
                dedup = dict(existing.get("dedup_state") or {}) if isinstance(existing.get("dedup_state"), dict) else {}
                entry = dict(dedup.get(dedup_key) or {}) if isinstance(dedup.get(dedup_key), dict) else {}
                if entry.get("incident_id") != incident_id:
                    return False
                entry["inflight_until"] = (ref + timedelta(seconds=ALERT_INFLIGHT_LEASE_SECONDS)).isoformat()
                dedup[dedup_key] = entry
                doc = dict(existing)
                doc["dedup_state"] = dedup
                written, err_reason = _write_store_conditional(
                    active_store, key, doc, status=status, etag=etag
                )
                if written:
                    return True
                if err_reason != "PreconditionFailed":
                    return False
        except Exception as exc:
            logger.warning(
                "Alert lease renewal failed (non-fatal, error_code=%s)",
                sanitize_allowlisted_error_code(exc),
            )
    return False


def finalize_alert_dispatch_slot(
    alert_type: str,
    error_code: Any,
    *,
    submitted: bool,
    incident_id: Optional[str] = None,
    store: Optional[Any] = None,
    now: Optional[datetime] = None,
) -> None:
    """
    Release in-flight lease and record cooldown timestamp ONLY when the provider
    accepted the alert submission (`submitted=True`), using ETag CAS so concurrent
    updates to other alert keys are never overwritten. Non-fatal on R2 errors.
    """
    ref = (now or datetime.now(timezone.utc)).astimezone(timezone.utc)
    safe_type = _normalize_alert_type(alert_type)
    safe_code = sanitize_allowlisted_error_code(error_code)
    dedup_key = f"{safe_type}:{safe_code}"
    key = STATUS_KEYS["alert_submission"]

    with _ALERT_DEDUP_LOCK:
        active_store = store if store is not None else get_default_monitor_store()
        if active_store is None:
            return
        try:
            for _attempt in range(CAS_MAX_ATTEMPTS):
                existing, status, etag = _read_store_with_etag(active_store, key)
                if status in ("unavailable", "corrupt"):
                    return
                doc: dict[str, Any] = dict(existing) if (status == "ok" and isinstance(existing, dict)) else {}
                dedup = dict(doc.get("dedup_state") or {}) if isinstance(doc.get("dedup_state"), dict) else {}
                entry = dict(dedup.get(dedup_key) or {}) if isinstance(dedup.get(dedup_key), dict) else {}
                if incident_id and entry.get("incident_id") not in (None, incident_id):
                    # Another incident already owns this slot; do not clobber it
                    return
                entry.pop("inflight_until", None)
                if submitted:
                    entry["last_submitted_at"] = ref.isoformat()
                else:
                    entry.pop("incident_id", None)
                if entry:
                    dedup[dedup_key] = entry
                else:
                    dedup.pop(dedup_key, None)
                doc["schema_version"] = 1
                doc["kind"] = "alert_submission"
                doc["dedup_state"] = dedup
                written, err_reason = _write_store_conditional(
                    active_store, key, doc, status=status, etag=etag
                )
                if written or err_reason != "PreconditionFailed":
                    return
        except Exception as exc:
            logger.warning(
                "Alert dedup finalize failed (non-fatal, error_code=%s)",
                sanitize_allowlisted_error_code(exc),
            )


def clear_alert_cooldown(
    alert_type: str,
    *,
    store: Optional[Any] = None,
) -> None:
    """
    Clear deduplication suppression entries for `alert_type` after a successful
    recovery run using ETag CAS so any subsequent new failure alerts immediately.
    """
    safe_type = _normalize_alert_type(alert_type)
    prefix = f"{safe_type}:"
    key = STATUS_KEYS["alert_submission"]

    with _ALERT_DEDUP_LOCK:
        active_store = store if store is not None else get_default_monitor_store()
        if active_store is None:
            return
        try:
            for _attempt in range(CAS_MAX_ATTEMPTS):
                existing, status, etag = _read_store_with_etag(active_store, key)
                if status != "ok" or not isinstance(existing, dict):
                    return
                dedup = existing.get("dedup_state")
                if not isinstance(dedup, dict):
                    return
                filtered = {k: v for k, v in dedup.items() if not str(k).startswith(prefix)}
                if len(filtered) == len(dedup):
                    return
                doc = dict(existing)
                doc["dedup_state"] = filtered
                written, err_reason = _write_store_conditional(
                    active_store, key, doc, status=status, etag=etag
                )
                if written or err_reason != "PreconditionFailed":
                    return
        except Exception as exc:
            logger.warning(
                "Alert cooldown clear failed (non-fatal, error_code=%s)",
                sanitize_allowlisted_error_code(exc),
            )


def publish_alert_submission_status(
    *,
    submitted: bool,
    alert_type: str = "system",
    http_status: Optional[int] = None,
    error_code: Any = None,
    configured: bool = True,
    store: Optional[Any] = None,
) -> dict[str, Any]:
    """
    Record outbound alert provider submission status (NOT confirmed inbox delivery)
    in `status/alert_submission.json`. Non-fatal and never triggers recursive alerts.
    """
    key = STATUS_KEYS["alert_submission"]
    if store is None:
        diag = diagnose_monitor_configuration()
        if not diag["configured"]:
            return {
                "monitoring_configured": False,
                "monitoring_status_published": False,
                "monitoring_error_code": diag["error_code"],
            }
        active_store = get_default_monitor_store()
    else:
        active_store = store

    if active_store is None:
        return {
            "monitoring_configured": False,
            "monitoring_status_published": False,
            "monitoring_error_code": "MissingMonitorConfig",
        }

    now_iso = datetime.now(timezone.utc).isoformat()
    safe_type = re.sub(r"[^a-z0-9_]", "", str(alert_type or "system").lower())[:40] or "system"
    safe_err = None if submitted else sanitize_allowlisted_error_code(error_code or ("AlertNotConfigured" if not configured else "AlertTransportError"))
    attempt_status = "submitted" if submitted else ("not_configured" if not configured else "failed")

    try:
        for _attempt in range(CAS_MAX_ATTEMPTS):
            existing, status, etag = _read_store_with_etag(active_store, key)
            doc: dict[str, Any] = dict(existing) if (status == "ok" and isinstance(existing, dict)) else {}
            doc["schema_version"] = 1
            doc["kind"] = "alert_submission"
            doc["updated_at"] = now_iso
            doc["last_attempt"] = {
                "at": now_iso,
                "status": attempt_status,
                "channel": "resend_https",
                "alert_type": safe_type,
                "http_status": int(http_status) if http_status is not None else None,
                "error_code": safe_err,
                "delivery_confirmed": False,
            }
            if submitted:
                doc["last_successful_submission"] = {
                    "at": now_iso,
                    "channel": "resend_https",
                    "alert_type": safe_type,
                    "http_status": int(http_status) if http_status is not None else None,
                    "delivery_confirmed": False,
                }
            written, err_reason = _write_store_conditional(
                active_store, key, doc, status=status, etag=etag
            )
            if written:
                return {
                    "monitoring_configured": True,
                    "monitoring_status_published": True,
                    "monitoring_error_code": None,
                }
            if err_reason != "PreconditionFailed":
                break
        return {
            "monitoring_configured": True,
            "monitoring_status_published": False,
            "monitoring_error_code": "UnhandledError",
        }
    except Exception as exc:
        err = sanitize_allowlisted_error_code(exc)
        logger.warning("Alert submission monitoring write failed (non-fatal, error_code=%s)", err)
        return {
            "monitoring_configured": True,
            "monitoring_status_published": False,
            "monitoring_error_code": err,
        }


def evaluate_alert_submission_health(
    doc: Optional[dict[str, Any]],
    fetch_status: str,
) -> dict[str, Any]:
    """
    Evaluate alert submission status while explicitly distinguishing provider
    submission acceptance from confirmed email delivery (`delivery_confirmed` is
    always False without provider delivery-webhook evidence).
    """
    base: dict[str, Any] = {
        "last_submission_status": "Not configured",
        "last_successful_submission": None,
        "last_attempt": None,
        "delivery_confirmed": False,
        "last_monitoring_update": None,
        "source": "r2_monitor" if fetch_status != "not_configured" else "none",
    }
    if fetch_status == "not_configured":
        return base
    if fetch_status in ("unavailable", "corrupt"):
        base["last_submission_status"] = "Monitoring unavailable"
        base["reason"] = "corrupt_manifest" if fetch_status == "corrupt" else "monitor_unreachable"
        return base
    if fetch_status == "missing" or not isinstance(doc, dict):
        base["last_submission_status"] = "No alerts submitted"
        return base

    last_att = doc.get("last_attempt") if isinstance(doc.get("last_attempt"), dict) else None
    last_ok = doc.get("last_successful_submission") if isinstance(doc.get("last_successful_submission"), dict) else None
    base["last_monitoring_update"] = doc.get("updated_at")
    base["last_attempt"] = last_att
    base["last_successful_submission"] = last_ok.get("at") if last_ok else None
    base["delivery_confirmed"] = False

    if last_att:
        st = last_att.get("status")
        if st == "submitted":
            base["last_submission_status"] = "Submitted"
        elif st == "not_configured":
            base["last_submission_status"] = "Not configured"
        elif st == "failed":
            base["last_submission_status"] = "Failed"
        else:
            base["last_submission_status"] = "Monitoring unavailable"
    elif last_ok:
        base["last_submission_status"] = "Submitted"
    else:
        base["last_submission_status"] = "Monitoring unavailable"
        base["reason"] = "corrupt_manifest"

    return base


def get_cached_backup_monitoring_snapshot(
    store: Optional[Any] = None,
    *,
    force_refresh: bool = False,
    now_monotonic: Optional[float] = None,
) -> dict[str, Any]:
    """
    Fetch & evaluate database, private storage, incremental journal, missed-checkout
    scheduler, and alert-submission monitoring statuses with a 60-second in-memory cache.
    """
    mono = now_monotonic if now_monotonic is not None else time.monotonic()
    if (
        store is None
        and not force_refresh
        and _CACHE["data"] is not None
        and (mono - _CACHE["fetched_at"]) < CACHE_TTL_SECONDS
    ):
        age_sec = round(max(0.0, mono - _CACHE["fetched_at"]), 1)
        cached = dict(_CACHE["data"])
        cached["monitoring_freshness"] = {
            "status": "cached" if age_sec > 5.0 else "fresh",
            "cache_age_seconds": age_sec,
            "cache_ttl_seconds": int(CACHE_TTL_SECONDS),
            "checked_at": _CACHE["checked_at"],
        }
        return cached

    checked_at = datetime.now(timezone.utc).isoformat()
    active_store = store if store is not None else get_default_monitor_store()
    if active_store is None:
        snap = {
            "database": evaluate_backup_health(None, "not_configured", include_next_schedule=True),
            "storage": evaluate_backup_health(None, "not_configured", include_next_schedule=True),
            "journal": evaluate_backup_health(None, "not_configured", include_next_schedule=False),
            "missed_checkout_scheduler": evaluate_scheduler_health(None, "not_configured"),
            "alert_submission": evaluate_alert_submission_health(None, "not_configured"),
            "checked_at": checked_at,
            "monitoring_freshness": {
                "status": "unavailable",
                "cache_age_seconds": 0.0,
                "cache_ttl_seconds": int(CACHE_TTL_SECONDS),
                "checked_at": checked_at,
            },
        }
    else:
        db_doc, db_st = active_store.get_json(STATUS_KEYS["database"])
        st_doc, st_st = active_store.get_json(STATUS_KEYS["storage"])
        jr_doc, jr_st = active_store.get_json(STATUS_KEYS["journal"])
        sc_doc, sc_st = active_store.get_json(STATUS_KEYS["missed_checkout_scheduler"])
        al_doc, al_st = active_store.get_json(STATUS_KEYS["alert_submission"])
        any_unavailable = any(s in ("unavailable", "corrupt") for s in (db_st, st_st, jr_st, sc_st, al_st))
        snap = {
            "database": evaluate_backup_health(db_doc, db_st, warn_hours=26.0, crit_hours=48.0, include_next_schedule=True, schedule_mode="daily"),
            "storage": evaluate_backup_health(st_doc, st_st, warn_hours=26.0, crit_hours=48.0, include_next_schedule=True, schedule_mode="daily"),
            "journal": evaluate_backup_health(jr_doc, jr_st, warn_hours=2.0, crit_hours=6.0, include_next_schedule=True, schedule_mode="hourly"),
            "missed_checkout_scheduler": evaluate_scheduler_health(sc_doc, sc_st),
            "alert_submission": evaluate_alert_submission_health(al_doc, al_st),
            "checked_at": checked_at,
            "monitoring_freshness": {
                "status": "unavailable" if any_unavailable else "fresh",
                "cache_age_seconds": 0.0,
                "cache_ttl_seconds": int(CACHE_TTL_SECONDS),
                "checked_at": checked_at,
            },
        }

    if store is None:
        _CACHE["fetched_at"] = mono
        _CACHE["checked_at"] = checked_at
        _CACHE["data"] = snap
    return snap
