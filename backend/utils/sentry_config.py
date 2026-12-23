"""
Clock-In Privacy-Strict Sentry Error Monitoring Integration.

- Controlled exclusively via environment variables:
  - SENTRY_ENABLED ("true" / "1" / "yes" to activate; defaults to disabled)
  - SENTRY_DSN (never hardcoded, never logged)
  - SENTRY_ENVIRONMENT (defaults to APP_ENV or "development")
- Error monitoring ONLY:
  - Performance tracing disabled (traces_sample_rate=0.0, before_send_span drops all)
  - Profiling disabled (profile_session_sample_rate=0.0, profiler_mode=None)
  - Application metrics disabled (before_send_metric drops all)
  - Log forwarding disabled (before_send_log drops all, LoggingIntegration disabled)
  - Automatic PII, cookies, request bodies, query params, DB queries, and stack frame
    local variables disabled via Sentry SDK 3.x `data_collection` options.
- Strict recursive `before_send` and `before_breadcrumb` scrubbing guarantees no
  credentials, tokens, employee PII, PAN/UAN/bank details, payroll amounts, GPS
  coordinates, photos/documents, DB URIs, or encryption keys ever leave the backend.
- Fails open safely: if Sentry is disabled, misconfigured, or unavailable, the
  application continues operating normally without errors.
"""
from __future__ import annotations

import logging
import os
import re
from typing import Any, Optional
from urllib.parse import urlparse

logger = logging.getLogger("clockin.sentry")

_SENTRY_ACTIVE = False
_SENTRY_LAST_ERROR: Optional[str] = None
_SENTRY_ALLOWED_ERROR_CODES = frozenset({"InvalidDsn", "BadDsn", "SdkImportError", "SdkInitError"})

_SAFE_REQUEST_HEADERS = frozenset({"content-type", "user-agent", "x-request-id", "accept"})

_SENSITIVE_KEY_SUBSTRINGS = (
    "password",
    "passwd",
    "pwd",
    "secret",
    "token",
    "auth",
    "cookie",
    "jwt",
    "api_key",
    "apikey",
    "dsn",
    "mongo",
    "connection_string",
    "encryption_key",
    "fernet",
    "biometric",
    "pan",
    "uan",
    "bank",
    "account_number",
    "acct",
    "ifsc",
    "salary",
    "gross",
    "net_pay",
    "basic",
    "hra",
    "tds",
    "ctc",
    "deduction",
    "earning",
    "payslip",
    "payroll",
    "email",
    "phone",
    "mobile",
    "employee_name",
    "emp_name",
    "full_name",
    "first_name",
    "last_name",
    "employee_code",
    "emp_id",
    "employee_id",
    "user_id",
    "address",
    "dob",
    "date_of_birth",
    "emergency_contact",
    "lat",
    "lng",
    "latitude",
    "longitude",
    "coord",
    "location",
    "gps",
    "photo",
    "avatar",
    "selfie",
    "document",
    "file_url",
    "storage_path",
    "base64",
)

_VALUE_REDACT_PATTERNS: tuple[tuple[re.Pattern[str], str], ...] = (
    # MongoDB / DB connection strings
    (re.compile(r"mongodb(?:\+srv)?://[^\s'\"<>]+", re.I), "[DB_URI_REDACTED]"),
    # Any URL containing embedded credentials (including Sentry DSNs)
    (re.compile(r"https?://[^@\s'\"<>:]+:[^@\s'\"<>]+@[^\s'\"<>]+", re.I), "[CREDENTIAL_URL_REDACTED]"),
    # Data URIs / inline base64 photos or PDFs
    (re.compile(r"data:(?:image|application)/[A-Za-z0-9.+-]+;base64,[A-Za-z0-9+/=]+", re.I), "[MEDIA_REDACTED]"),
    # Encrypted PII ciphertexts (enc:v1:...)
    (re.compile(r"enc:v1:[A-Za-z0-9_\-=]+"), "[CIPHERTEXT_REDACTED]"),
    # Bearer tokens and raw JWTs
    (re.compile(r"\bBearer\s+[A-Za-z0-9._\-]+", re.I), "Bearer [REDACTED]"),
    (re.compile(r"\beyJ[A-Za-z0-9_\-]{8,}\.eyJ[A-Za-z0-9_\-]{8,}\.[A-Za-z0-9_\-]{8,}\b"), "[JWT_REDACTED]"),
    # Currency / salary figures (run before key=value so commas in ₹52,000 are fully scrubbed)
    (re.compile(r"(?:₹|INR|Rs\.?)\s?[\d,]+(?:\.\d+)?", re.I), "[AMOUNT_REDACTED]"),
    # 44-char urlsafe base64 Fernet keys (note '=' is non-word so use lookarounds, not \b)
    (re.compile(r"(?<![A-Za-z0-9_\-])[A-Za-z0-9_\-]{43}=(?![A-Za-z0-9_\-=])"), "[KEY_REDACTED]"),
    # Explicit key=value or JSON "key": "value" secrets/PII/payroll/GPS
    (
        re.compile(
            r"((?:[A-Za-z0-9_]*_)?(?:password|passwd|secret|token|api_key|jwt_secret|pii_encryption_key|backup_encryption_key|biometric_secret|mongo_url|sentry_dsn|pan|uan|account_number|ifsc|bank_account|salary|net_pay|gross|monthly_gross|ctc|employee_name|emp_name|full_name|employee_code|emp_id|employee_id|user_id|phone|mobile|email|photo|selfie|document)\b[\"']?\s*[:=]\s*[\"']?)([^,\"'\s}\]]+)",
            re.I,
        ),
        r"\1[REDACTED]",
    ),
    (
        re.compile(r"(\b(?:lat|lng|latitude|longitude)\b[\"']?\s*[:=]\s*[\"']?)(-?\d{1,3}\.\d+)", re.I),
        r"\1[GPS_REDACTED]",
    ),
    # GPS coordinate pairs e.g. 12.9716, 77.5946
    (re.compile(r"(?<!\d)-?(?:[1-8]?\d\.\d{3,8})\s*,\s*-?(?:1[0-7]\d|\d{1,2})\.\d{3,8}(?!\d)"), "[GPS_REDACTED]"),
    # Email addresses
    (re.compile(r"\b[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,}\b"), "[EMAIL_REDACTED]"),
    # Indian PAN (5 uppercase letters + 4 digits + 1 uppercase letter)
    (re.compile(r"\b[A-Z]{5}[0-9]{4}[A-Z]\b"), "[PAN_REDACTED]"),
    # Indian IFSC (4 uppercase letters + 0 + 6 alphanumeric)
    (re.compile(r"\b[A-Z]{4}0[A-Z0-9]{6}\b"), "[IFSC_REDACTED]"),
    # Indian / E.164 phone numbers
    (re.compile(r"(?:\+91[\-\s]?|(?<!\d))[6-9]\d{9}\b"), "[PHONE_REDACTED]"),
    # 12–18 digit numeric IDs (UAN, bank accounts, Aadhaar-length numbers)
    (re.compile(r"\b\d{12,18}\b"), "[NUMBER_REDACTED]"),
    # Uploaded employee photo / document paths
    (re.compile(r"/(?:api/)?(?:files|me/photo|uploads|avatars|receipts)/[^\s'\"?]+", re.I), "[FILE_PATH_REDACTED]"),
)


def _is_truthy(val: Optional[str]) -> bool:
    return str(val or "").strip().lower() in ("1", "true", "yes", "on")


def _is_sensitive_key(key: Any) -> bool:
    lk = str(key or "").strip().lower()
    if not lk:
        return False
    return any(term in lk for term in _SENSITIVE_KEY_SUBSTRINGS)


def scrub_text(value: str) -> str:
    text = str(value or "")
    for pat, repl in _VALUE_REDACT_PATTERNS:
        text = pat.sub(repl, text)
    return text


def _scrub_obj(obj: Any, depth: int = 0) -> Any:
    if depth > 12:
        return "[TRUNCATED]"
    if isinstance(obj, str):
        return scrub_text(obj)
    if isinstance(obj, dict):
        cleaned: dict[str, Any] = {}
        for k, v in obj.items():
            if _is_sensitive_key(k):
                cleaned[str(k)] = "[REDACTED]"
            else:
                cleaned[str(k)] = _scrub_obj(v, depth + 1)
        return cleaned
    if isinstance(obj, list):
        return [_scrub_obj(item, depth + 1) for item in obj]
    if isinstance(obj, tuple):
        return [_scrub_obj(item, depth + 1) for item in obj]
    return obj


def _sanitize_request_block(req: dict[str, Any]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    if "method" in req:
        out["method"] = req["method"]
    if "url" in req and isinstance(req["url"], str):
        # Strip query string completely from request URL and scrub path
        base_url = req["url"].split("?", 1)[0]
        out["url"] = scrub_text(base_url)
    # Explicitly omit data (request body), cookies, query_string, env
    headers = req.get("headers")
    if isinstance(headers, dict):
        safe_headers: dict[str, str] = {}
        for hk, hv in headers.items():
            if str(hk).lower() in _SAFE_REQUEST_HEADERS:
                safe_headers[str(hk)] = scrub_text(str(hv))
        out["headers"] = safe_headers
    return out


def _strip_stack_vars(event: dict[str, Any]) -> None:
    for container_key in ("exception", "threads"):
        container = event.get(container_key)
        if not isinstance(container, dict):
            continue
        values = container.get("values")
        if not isinstance(values, list):
            continue
        for item in values:
            if not isinstance(item, dict):
                continue
            st = item.get("stacktrace")
            if isinstance(st, dict) and isinstance(st.get("frames"), list):
                for frame in st["frames"]:
                    if isinstance(frame, dict):
                        frame.pop("vars", None)


def sentry_before_send(event: dict[str, Any], hint: dict[str, Any]) -> Optional[dict[str, Any]]:
    """
    Strict privacy-first filter applied to every outgoing Sentry error event.
    Removes user identity, request bodies/cookies/private headers, stack frame
    local variables, and scrubs all remaining strings and nested structures.
    """
    try:
        # Remove user identity & tracing contexts completely
        event.pop("user", None)
        if isinstance(event.get("contexts"), dict):
            event["contexts"].pop("trace", None)

        # Sanitize HTTP request metadata strictly
        if isinstance(event.get("request"), dict):
            event["request"] = _sanitize_request_block(event["request"])

        # Strip all stack frame local variables
        _strip_stack_vars(event)

        # Recursively scrub remaining fields (exceptions, message, breadcrumbs, extra, tags, contexts)
        for field in ("message", "logentry", "exception", "breadcrumbs", "extra", "tags", "contexts"):
            if field in event:
                event[field] = _scrub_obj(event[field])

        return event
    except Exception:
        # Fail safe: never transmit an unscrubbed event if scrubbing encounters an unexpected structure
        return None


def sentry_before_breadcrumb(crumb: dict[str, Any], hint: dict[str, Any]) -> Optional[dict[str, Any]]:
    """Drop noisy/PII log and DB breadcrumbs; scrub any remaining error breadcrumbs."""
    try:
        category = str(crumb.get("category") or "").lower()
        if category in ("log", "query", "db", "httplib", "requests", "urllib3"):
            return None
        return _scrub_obj(crumb)
    except Exception:
        return None


def _normalize_dsn(raw: Optional[str]) -> str:
    """Strip whitespace and matching surrounding single/double quotes safely."""
    s = str(raw or "").strip()
    if len(s) >= 2 and s[0] == s[-1] and s[0] in ('"', "'"):
        s = s[1:-1].strip()
    return s


def validate_sentry_dsn(raw: Optional[str]) -> tuple[Optional[str], Optional[str]]:
    """
    Validate a Sentry DSN using structural and SDK-compatible rules without
    ever logging or returning raw DSN values in error messages.
    Returns (normalized_dsn, None) when valid, (None, None) when genuinely empty,
    or (None, allowlisted_error_code) when malformed.
    """
    dsn = _normalize_dsn(raw)
    if not dsn:
        return None, None
    # Reject accidental env-var prefix (e.g. "SENTRY_DSN=https://...") or whitespace inside value
    if re.match(r"^[A-Za-z_][A-Za-z0-9_]*=", dsn) or any(ch.isspace() for ch in dsn):
        return None, "InvalidDsn"

    parsed = urlparse(dsn)
    if parsed.scheme not in ("https", "http"):
        return None, "InvalidDsn"
    if not parsed.username or not parsed.hostname:
        return None, "InvalidDsn"
    path_parts = [p for p in (parsed.path or "").split("/") if p]
    if not path_parts or not path_parts[-1].isdigit():
        return None, "InvalidDsn"

    # Cross-check with Sentry SDK's own Dsn parser when the SDK is importable
    try:
        from sentry_sdk.utils import BadDsn, Dsn

        try:
            Dsn(dsn)
        except BadDsn:
            return None, "BadDsn"
    except ImportError:
        # Defer SDK import error reporting to init_sentry()
        pass

    return dsn, None


def is_sentry_active() -> bool:
    return _SENTRY_ACTIVE


def get_sentry_last_error() -> Optional[str]:
    return _SENTRY_LAST_ERROR


def get_sentry_status_label() -> str:
    """
    Return one of 5 canonical, privacy-safe status labels:
    - "Configured": SDK successfully initialized (does not claim confirmed event delivery).
    - "Not configured": SENTRY_DSN is genuinely missing or empty.
    - "Disabled": SENTRY_DSN is present but SENTRY_ENABLED is not enabled.
    - "Invalid DSN": SENTRY_ENABLED is enabled but SENTRY_DSN failed validation.
    - "Initialization failed": SENTRY_ENABLED is enabled with a valid DSN, but SDK init failed.
    """
    if _SENTRY_ACTIVE:
        return "Configured"
    raw_dsn = _normalize_dsn(os.environ.get("SENTRY_DSN"))
    if not raw_dsn:
        return "Not configured"
    if not _is_truthy(os.environ.get("SENTRY_ENABLED")):
        return "Disabled"
    if _SENTRY_LAST_ERROR in ("InvalidDsn", "BadDsn"):
        return "Invalid DSN"
    _, dsn_err = validate_sentry_dsn(raw_dsn)
    if dsn_err in ("InvalidDsn", "BadDsn"):
        return "Invalid DSN"
    return "Initialization failed"


def init_sentry(transport: Any = None) -> bool:
    """
    Initialize Sentry SDK for error-only monitoring when SENTRY_ENABLED=true and SENTRY_DSN is valid.
    Returns True if activated, False otherwise. Never raises on missing/invalid config or SDK failure,
    and never logs DSN values, credentials, or raw exception messages.
    """
    global _SENTRY_ACTIVE, _SENTRY_LAST_ERROR
    _SENTRY_ACTIVE = False
    _SENTRY_LAST_ERROR = None

    enabled = _is_truthy(os.environ.get("SENTRY_ENABLED"))
    raw_dsn = os.environ.get("SENTRY_DSN")
    if not enabled or not _normalize_dsn(raw_dsn):
        return False

    dsn, dsn_err = validate_sentry_dsn(raw_dsn)
    if dsn_err or not dsn:
        _SENTRY_LAST_ERROR = dsn_err if dsn_err in _SENTRY_ALLOWED_ERROR_CODES else "InvalidDsn"
        logger.warning("Sentry initialization skipped (error_code=%s)", _SENTRY_LAST_ERROR)
        return False

    environment = (os.environ.get("SENTRY_ENVIRONMENT") or os.environ.get("APP_ENV") or "development").strip()

    try:
        import sentry_sdk
        from sentry_sdk.integrations.fastapi import FastApiIntegration
        from sentry_sdk.integrations.logging import LoggingIntegration
        from sentry_sdk.utils import BadDsn
    except ImportError:
        _SENTRY_LAST_ERROR = "SdkImportError"
        logger.warning("Sentry initialization skipped (error_code=%s)", _SENTRY_LAST_ERROR)
        return False

    try:
        init_kwargs: dict[str, Any] = {
            "dsn": dsn,
            "environment": environment,
            # Error monitoring ONLY — disable tracing, profiling, sessions, logs, metrics
            "sample_rate": 1.0,
            "traces_sample_rate": 0.0,
            "traces_sampler": None,
            "profile_session_sample_rate": 0.0,
            "profiler_mode": None,
            "auto_session_tracking": False,
            "send_client_reports": False,
            "max_request_body_size": "never",
            "enable_db_query_source": False,
            "enable_http_request_source": False,
            # Sentry SDK 3.x strict zero-PII data collection policy
            "data_collection": {
                "user_info": False,
                "cookies": {"mode": "off"},
                "http_headers": {
                    "request": {
                        "mode": "allowlist",
                        "terms": sorted(_SAFE_REQUEST_HEADERS),
                    }
                },
                "http_bodies": [],
                "url_query_params": {"mode": "off"},
                "database_query_data": False,
                "queues": False,
                "stack_frame_variables": False,
                "frame_context_lines": 3,
            },
            # Error-only FastAPI integration; explicitly disable log forwarding integration
            "integrations": [FastApiIntegration(middleware_spans=False)],
            "disabled_integrations": [LoggingIntegration()],
            # Strict privacy filters & hard drop of any spans/logs/metrics
            "before_send": sentry_before_send,
            "before_breadcrumb": sentry_before_breadcrumb,
            "before_send_log": lambda log, hint: None,
            "before_send_metric": lambda metric, hint: None,
            "before_send_span": lambda span, hint: None,
        }
        if transport is not None:
            init_kwargs["transport"] = transport

        sentry_sdk.init(**init_kwargs)
        _SENTRY_ACTIVE = True
        _SENTRY_LAST_ERROR = None
        logger.info("Sentry error-only monitoring initialized (environment=%s)", environment)
        return True
    except BadDsn:
        _SENTRY_ACTIVE = False
        _SENTRY_LAST_ERROR = "BadDsn"
        logger.warning("Sentry initialization skipped (error_code=%s)", _SENTRY_LAST_ERROR)
        return False
    except Exception:
        _SENTRY_ACTIVE = False
        _SENTRY_LAST_ERROR = "SdkInitError"
        logger.warning("Sentry initialization skipped (error_code=%s)", _SENTRY_LAST_ERROR)
        return False


def capture_exception_safe(exc: BaseException, request_id: str = "") -> None:
    """Capture an exception into Sentry when active; never raises if Sentry is disabled or unavailable."""
    if not _SENTRY_ACTIVE:
        return
    try:
        import sentry_sdk

        with sentry_sdk.new_scope() as scope:
            if request_id:
                scope.set_tag("request_id", str(request_id)[:32])
            sentry_sdk.capture_exception(exc)
    except Exception:
        pass
