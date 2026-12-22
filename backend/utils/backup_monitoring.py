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

import json
import logging
import os
import re
import time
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
}

_CACHE: dict[str, Any] = {"fetched_at": 0.0, "data": None}


def clear_monitoring_cache() -> None:
    _CACHE["fetched_at"] = 0.0
    _CACHE["data"] = None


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

    def __init__(self, root_dir: Path) -> None:
        self.root = root_dir

    def is_configured(self) -> bool:
        return True

    def get_json(self, key: str) -> tuple[Optional[dict[str, Any]], str]:
        p = self.root / key
        if not p.exists():
            return None, "missing"
        try:
            data = json.loads(p.read_text(encoding="utf-8"))
            if not isinstance(data, dict):
                return None, "corrupt"
            return data, "ok"
        except Exception:
            return None, "corrupt"

    def put_json(self, key: str, payload: dict[str, Any]) -> None:
        p = self.root / key
        p.parent.mkdir(parents=True, exist_ok=True)
        tmp = p.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(payload, indent=2), encoding="utf-8")
        tmp.replace(p)


class R2MonitorStore:
    """
    Separate Cloudflare R2 client scoped exclusively to BACKUP_MONITOR_S3_* credentials.
    Enforces bounded timeouts (3s connect, 4s read, max 1 attempt) so R2 outages never
    hang the Super Admin System Health endpoint.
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

    def get_json(self, key: str) -> tuple[Optional[dict[str, Any]], str]:
        if not self.is_configured():
            return None, "not_configured"
        try:
            resp = self._get_client().get_object(Bucket=self.bucket, Key=key)
            raw = resp["Body"].read()
        except Exception as exc:
            err_code = str(getattr(exc, "response", {}).get("Error", {}).get("Code", ""))
            if err_code in ("NoSuchKey", "404") or "NoSuchKey" in str(exc):
                return None, "missing"
            logger.warning("Backup monitor R2 read unavailable (%s)", type(exc).__name__)
            return None, "unavailable"
        try:
            data = json.loads(raw.decode("utf-8"))
            if not isinstance(data, dict):
                return None, "corrupt"
            return data, "ok"
        except Exception:
            return None, "corrupt"

    def put_json(self, key: str, payload: dict[str, Any]) -> None:
        if not self.is_configured():
            raise RuntimeError("Backup monitoring R2 credentials not configured")
        body = json.dumps(payload, indent=2).encode("utf-8")
        self._get_client().put_object(
            Bucket=self.bucket,
            Key=key,
            Body=body,
            ContentType="application/json",
        )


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


def get_cached_backup_monitoring_snapshot(
    store: Optional[Any] = None,
    *,
    force_refresh: bool = False,
    now_monotonic: Optional[float] = None,
) -> dict[str, Any]:
    """
    Fetch & evaluate database, private storage, and incremental journal monitoring
    statuses with a 60-second in-memory cache.
    """
    mono = now_monotonic if now_monotonic is not None else time.monotonic()
    if (
        store is None
        and not force_refresh
        and _CACHE["data"] is not None
        and (mono - _CACHE["fetched_at"]) < CACHE_TTL_SECONDS
    ):
        return _CACHE["data"]

    active_store = store if store is not None else get_default_monitor_store()
    if active_store is None:
        snap = {
            "database": evaluate_backup_health(None, "not_configured", include_next_schedule=True),
            "storage": evaluate_backup_health(None, "not_configured", include_next_schedule=True),
            "journal": evaluate_backup_health(None, "not_configured", include_next_schedule=False),
        }
    else:
        db_doc, db_st = active_store.get_json(STATUS_KEYS["database"])
        st_doc, st_st = active_store.get_json(STATUS_KEYS["storage"])
        jr_doc, jr_st = active_store.get_json(STATUS_KEYS["journal"])
        snap = {
            "database": evaluate_backup_health(db_doc, db_st, warn_hours=26.0, crit_hours=48.0, include_next_schedule=True, schedule_mode="daily"),
            "storage": evaluate_backup_health(st_doc, st_st, warn_hours=26.0, crit_hours=48.0, include_next_schedule=True, schedule_mode="daily"),
            "journal": evaluate_backup_health(jr_doc, jr_st, warn_hours=2.0, crit_hours=6.0, include_next_schedule=True, schedule_mode="hourly"),
        }

    if store is None:
        _CACHE["fetched_at"] = mono
        _CACHE["data"] = snap
    return snap
