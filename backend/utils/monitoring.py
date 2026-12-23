"""
Privacy-Safe Structured Monitoring & Telemetry (Stage 4B.3 Steps 8 & 9).

Tracks real runtime metrics without fabricating values:
- Rolling API response times (avg / P95)
- Attendance success & failure counters
- Privacy-scrubbed HTTP 500 error log (never logs passwords, tokens, keys, PAN, bank, or GPS coords)
- Background job execution status
- External monitoring configuration status ("Not configured" when unset)
"""
from __future__ import annotations

import os
import re
from collections import deque
from datetime import datetime, timezone
from typing import Any

_LATENCY_WINDOW: deque[float] = deque(maxlen=500)
_RECENT_ERRORS: deque[dict[str, Any]] = deque(maxlen=50)
_COUNTERS: dict[str, int] = {
    "requests_total": 0,
    "http_500_total": 0,
    "attendance_success": 0,
    "attendance_failure": 0,
    "email_failures": 0,
}
_JOB_STATUS: dict[str, dict[str, Any]] = {}

_SCRUB_PATTERNS = [
    (re.compile(r"(Bearer\s+)[A-Za-z0-9._-]+", re.I), r"\1[REDACTED]"),
    (re.compile(r"(password|passwd|token|secret|api_key|pan|uan|account_number)([\"']?\s*[:=]\s*[\"']?)([^,\"'\s}]+)", re.I), r"\1\2[REDACTED]"),
    (re.compile(r"(\b(?:lat|lng|latitude|longitude)\b[\"']?\s*[:=]\s*)(-?\d+\.\d+)", re.I), r"\1[GPS_REDACTED]"),
]


def scrub_log_text(text: str) -> str:
    s = str(text or "")
    for pat, repl in _SCRUB_PATTERNS:
        s = pat.sub(repl, s)
    return s[:500]


def record_request_latency(ms: float, status_code: int) -> None:
    _COUNTERS["requests_total"] += 1
    _LATENCY_WINDOW.append(round(float(ms), 2))
    if status_code >= 500:
        _COUNTERS["http_500_total"] += 1


def record_attendance_metric(success: bool) -> None:
    key = "attendance_success" if success else "attendance_failure"
    _COUNTERS[key] += 1


def record_email_failure() -> None:
    """
    Increment the in-memory per-worker counter for final failed outbound email
    submissions (transactional or operational alerts after retries are exhausted).
    Scope: current API/worker process lifetime; resets on process restart/redeploy.
    Never raises or triggers recursive alerts.
    """
    _COUNTERS["email_failures"] += 1


def record_job_run(job_name: str, status: str, detail: str = "") -> None:
    _JOB_STATUS[job_name] = {
        "status": status,
        "detail": scrub_log_text(detail),
        "at": datetime.now(timezone.utc).isoformat(),
    }


def record_system_error(path: str, status_code: int, message: str, request_id: str = "") -> None:
    _RECENT_ERRORS.appendleft({
        "at": datetime.now(timezone.utc).isoformat(),
        "path": scrub_log_text(path),
        "status_code": status_code,
        "message": scrub_log_text(message),
        "request_id": request_id,
    })


def get_runtime_telemetry() -> dict[str, Any]:
    from utils.backup_monitoring import is_uptime_monitor_configured
    from utils.sentry_config import get_sentry_status_label

    lats = sorted(_LATENCY_WINDOW)
    avg_ms = round(sum(lats) / len(lats), 1) if lats else None
    p95_ms = round(lats[min(len(lats) - 1, int(0.95 * len(lats)))], 1) if lats else None
    return {
        "api_response_time_avg_ms": avg_ms,
        "api_response_time_p95_ms": p95_ms,
        "sample_count": len(lats),
        "counters": dict(_COUNTERS),
        "background_jobs": dict(_JOB_STATUS),
        "recent_errors": list(_RECENT_ERRORS)[:20],
        "external_monitoring": {
            "sentry": get_sentry_status_label(),
            "uptime_monitor": "Configured" if is_uptime_monitor_configured() else "Not configured",
        },
    }
