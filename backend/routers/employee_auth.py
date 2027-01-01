"""
Clock-In — Secure Employee Registration, Verified Email Activation,
Profile Synchronization, Forgot/Reset Password & HR Admin Account Controls.
"""
from __future__ import annotations

import hashlib
import hmac
import logging
import os
import re
import secrets
import smtplib
import time
from datetime import datetime, timedelta
from email.message import EmailMessage
from typing import Any, Literal, Optional

import requests
from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.concurrency import run_in_threadpool
from pydantic import BaseModel, EmailStr, Field
from pymongo import ReturnDocument
from pymongo.errors import (
    AutoReconnect,
    ConfigurationError,
    ConnectionFailure,
    DuplicateKeyError,
    ExecutionTimeout,
    InvalidOperation,
    NetworkTimeout,
    OperationFailure,
    ServerSelectionTimeoutError,
    WTimeoutError,
    WriteError,
)

from core import (
    IS_PROD,
    IST,
    MIN_PASSWORD_LEN,
    NO_ID,
    current_user,
    db,
    get_client_ip,
    hash_pw_async,
    make_token,
    new_id,
    now_utc,
    org_id_of,
    public_user,
    record_audit,
    release_org_employee_slot,
    require_roles,
    reserve_org_employee_slot,
)
from utils.auth_email_templates import (
    render_password_changed_email,
    render_password_reset_email,
    render_resend_verification_email,
    render_verification_email,
)

logger = logging.getLogger("clockin.auth")
router = APIRouter()

VERIFY_ERROR_MSG = "Unable to verify your employee details. Please contact your HR administrator."
REGISTER_GENERIC_MSG = (
    "If your organisation code and employee ID match an eligible pending account, "
    "a verification code has been sent to your HR-registered institutional email address."
)
FORGOT_GENERIC_MSG = (
    "If your account is eligible, a password reset link will be sent to your registered institutional email address."
)
OTP_EXPIRY_MINUTES = 10
TOKEN_EXPIRY_MINUTES = 15  # Password reset link validity (15 min)
OTP_RESEND_COOLDOWN_SECONDS = 60
OTP_MAX_ATTEMPTS = 5
# Password minimum length is centralized in core.MIN_PASSWORD_LEN (10 characters)
_UNSAFE_PLACEHOLDER_SENDERS = frozenset({"noreply@clockin.app", "no-reply@clockin.app", "example@example.com"})
_EPHEMERAL_DEV_OTP_SECRET: bytes = secrets.token_bytes(32)
_SIMPLE_EMAIL_RE = re.compile(r"^[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,}$")


def _is_production_env() -> bool:
    return (os.environ.get("APP_ENV") or "development").strip().lower() == "production" or IS_PROD


def _is_strict_auth_config_env() -> bool:
    """True in both production and staging environments where strong auth secrets are mandatory."""
    app_env = (os.environ.get("APP_ENV") or "development").strip().lower()
    return app_env in ("production", "staging") or IS_PROD


def _is_staging_email_restriction_enabled() -> bool:
    """
    Stage 5D.5C.2: Staging email isolation is active whenever STAGING_EMAIL_RESTRICTION_ENABLED
    is truthy OR APP_ENV is explicitly 'staging'. Production (APP_ENV=production with
    STAGING_EMAIL_RESTRICTION_ENABLED unset/false) remains completely unaffected.
    """
    raw = (os.environ.get("STAGING_EMAIL_RESTRICTION_ENABLED") or "").strip().lower()
    if raw in ("1", "true", "yes", "on"):
        return True
    if (os.environ.get("APP_ENV") or "").strip().lower() == "staging":
        return True
    return False


def _parse_staging_email_allowlist() -> frozenset[str]:
    """
    Parse and strictly validate AUTH_EMAIL_ALLOWLIST (comma-separated approved emails).
    Fails closed (raises ValueError) if missing, empty, wildcarded, or malformed.
    """
    raw = (os.environ.get("AUTH_EMAIL_ALLOWLIST") or "").strip()
    if len(raw) >= 2 and raw[0] == raw[-1] and raw[0] in ('"', "'"):
        raw = raw[1:-1].strip()
    if not raw:
        raise ValueError("AUTH_EMAIL_ALLOWLIST is missing or empty while staging email restriction is enabled")

    approved: set[str] = set()
    for part in raw.split(","):
        entry = part.strip()
        if len(entry) >= 2 and entry[0] == entry[-1] and entry[0] in ('"', "'"):
            entry = entry[1:-1].strip()
        if not entry or "*" in entry or "<" in entry or ">" in entry or len(entry) > 254 or not _SIMPLE_EMAIL_RE.match(entry):
            raise ValueError("AUTH_EMAIL_ALLOWLIST contains a malformed or unsafe entry")
        approved.add(entry.lower())

    if not approved:
        raise ValueError("AUTH_EMAIL_ALLOWLIST contains no valid recipient addresses")
    return frozenset(approved)


def validate_staging_email_restriction_config() -> None:
    """
    Called during FastAPI startup so a staging service can NEVER silently start
    with staging email restriction enabled and a missing/empty/malformed allowlist.
    """
    if not _is_staging_email_restriction_enabled():
        return
    try:
        allowlist = _parse_staging_email_allowlist()
    except ValueError as exc:
        logger.error("Staging email restriction startup validation failed (error_code=InvalidStagingEmailAllowlist)")
        raise RuntimeError(str(exc)) from exc
    logger.info("Staging email restriction active (approved_recipient_count=%d)", len(allowlist))


def _enforce_staging_email_recipient_allowlist(recipients: str | list[str]) -> None:
    """
    Enforce staging email recipient allowlist before ANY outbound provider dispatch
    (Resend HTTPS, SMTP fallback, or dev outbox). Rejects unapproved or multi-recipient
    payloads without logging full addresses.
    """
    if not _is_staging_email_restriction_enabled():
        return
    try:
        allowlist = _parse_staging_email_allowlist()
    except ValueError:
        logger.error("Staging email dispatch blocked (error_code=InvalidStagingEmailAllowlist)")
        raise HTTPException(503, "Staging email allowlist is not properly configured.")

    raw_list = [recipients] if isinstance(recipients, str) else list(recipients or [])
    normalized: list[str] = []
    for item in raw_list:
        for seg in re.split(r"[,;]", str(item or "")):
            addr = seg.strip()
            if addr:
                normalized.append(addr)

    if len(normalized) != 1:
        logger.warning(
            "Staging email dispatch blocked (error_code=StagingMultipleOrEmptyRecipients count=%d)",
            len(normalized),
        )
        raise HTTPException(403, "Outbound email delivery is restricted in this staging environment.")

    target = normalized[0]
    if "<" in target or ">" in target or not _SIMPLE_EMAIL_RE.match(target) or target.lower() not in allowlist:
        logger.warning(
            "Staging email dispatch blocked for %s (error_code=StagingRecipientNotAllowlisted)",
            _mask_email(target),
        )
        raise HTTPException(403, "Outbound email delivery is restricted in this staging environment.")


def validate_otp_hmac_config() -> None:
    """
    Stage 5D.5C.9C (SEC-1): Validate OTP_HMAC_SECRET at application startup for
    production and staging environments. Rejects missing, blank/whitespace-only,
    < 32-character values, and values identical to JWT_SECRET without logging secrets.
    """
    if not _is_strict_auth_config_env():
        return
    raw = (os.environ.get("OTP_HMAC_SECRET") or "").strip()
    if not raw:
        logger.error("OTP_HMAC_SECRET startup validation failed (error_code=OtpHmacSecretMissing)")
        raise RuntimeError("OTP_HMAC_SECRET must be configured and non-empty in production/staging.")
    if len(raw) < 32:
        logger.error("OTP_HMAC_SECRET startup validation failed (error_code=OtpHmacSecretTooShort)")
        raise RuntimeError("OTP_HMAC_SECRET must be at least 32 characters in production/staging.")
    jwt_s = (os.environ.get("JWT_SECRET") or "").strip()
    if jwt_s and hmac.compare_digest(raw, jwt_s):
        logger.error("OTP_HMAC_SECRET startup validation failed (error_code=OtpHmacSecretMatchesJwtSecret)")
        raise RuntimeError("OTP_HMAC_SECRET must be distinct from JWT_SECRET in production/staging.")


def _get_otp_hmac_secret() -> bytes:
    """
    Stage 5D.2 / 5D.5C.9C: Return dedicated server-side OTP HMAC secret from `OTP_HMAC_SECRET`.
    Never hardcodes a secret and never reuses `JWT_SECRET`.
    Fails closed in production/staging if missing, blank, < 32 chars, or identical to JWT_SECRET.
    """
    raw = (os.environ.get("OTP_HMAC_SECRET") or "").strip()
    strict = _is_strict_auth_config_env()
    if raw:
        if strict and len(raw) < 32:
            logger.error("OTP_HMAC_SECRET rejected at runtime (error_code=OtpHmacSecretTooShort)")
            raise HTTPException(503, "Verification service is not properly configured. Please contact your administrator.")
        jwt_s = (os.environ.get("JWT_SECRET") or "").strip()
        if strict and jwt_s and hmac.compare_digest(raw, jwt_s):
            logger.error("OTP_HMAC_SECRET rejected at runtime (error_code=OtpHmacSecretMatchesJwtSecret)")
            raise HTTPException(503, "Verification service is not properly configured. Please contact your administrator.")
        return raw.encode("utf-8")
    if strict:
        logger.error("OTP_HMAC_SECRET is missing in production/staging; refusing OTP operation (error_code=OtpHmacSecretMissing)")
        raise HTTPException(503, "Verification service is not configured for production. Please contact your administrator.")
    return _EPHEMERAL_DEV_OTP_SECRET


def _hash_token(raw: str) -> str:
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def _hmac_otp(raw_otp: str, *, token_id: str, org_id: str, user_id: str, kind: str = "registration_verify") -> str:
    """Compute keyed HMAC-SHA256 bound to token_id, org_id, user_id, and purpose."""
    secret = _get_otp_hmac_secret()
    payload = f"{token_id}:{org_id}:{user_id}:{kind}:{raw_otp.strip()}".encode("utf-8")
    return hmac.new(secret, payload, hashlib.sha256).hexdigest()


def _verify_otp_hash(raw_otp: str, tok_doc: dict) -> bool:
    """Constant-time verification supporting HMAC-SHA256 (v2) and legacy SHA-256 transition."""
    stored = str(tok_doc.get("token_hash") or "")
    if not stored:
        return False
    if int(tok_doc.get("hmac_version") or 0) >= 2:
        expected = _hmac_otp(
            raw_otp,
            token_id=str(tok_doc.get("id") or ""),
            org_id=str(tok_doc.get("org_id") or ""),
            user_id=str(tok_doc.get("user_id") or ""),
            kind=str(tok_doc.get("kind") or "registration_verify"),
        )
        return hmac.compare_digest(expected, stored)
    # Transition compatibility for pre-5D.2 unexpired OTPs
    return hmac.compare_digest(_hash_token(raw_otp.strip()), stored)


async def _acquire_otp_cooldown(oid: str, user_id: str, kind: str, now: datetime) -> bool:
    """
    Atomically enforce the 60-second resend cooldown per (org_id, user_id, kind) using
    MongoDB's native unique `_id` on `auth_otp_cooldowns`.
    Returns True if cooldown slot was acquired, False if still within cooldown window.
    """
    cd_id = f"otp_cd:{oid}:{user_id}:{kind}"
    now_iso = now.isoformat()
    next_dt = now + timedelta(seconds=OTP_RESEND_COOLDOWN_SECONDS)
    next_iso = next_dt.isoformat()
    ttl_dt = now + timedelta(hours=1)

    # 1. Atomic takeover if previous cooldown has elapsed
    upd = await db.auth_otp_cooldowns.update_one(
        {"_id": cd_id, "next_allowed_at": {"$lte": now_iso}},
        {"$set": {"org_id": oid, "user_id": user_id, "kind": kind, "last_sent_at": now_iso, "next_allowed_at": next_iso, "expires_at_dt": ttl_dt}},
    )
    if upd.matched_count == 1:
        return True

    # 2. Check if active unexpired cooldown exists
    existing = await db.auth_otp_cooldowns.find_one({"_id": cd_id})
    if existing and str(existing.get("next_allowed_at") or "") > now_iso:
        return False

    # 3. Atomic first-insert (concurrent workers race on unique `_id`)
    try:
        await db.auth_otp_cooldowns.insert_one({
            "_id": cd_id,
            "org_id": oid,
            "user_id": user_id,
            "kind": kind,
            "last_sent_at": now_iso,
            "next_allowed_at": next_iso,
            "expires_at_dt": ttl_dt,
        })
        return True
    except DuplicateKeyError:
        return False


async def _issue_registration_otp(oid: str, user_doc: dict, now: datetime) -> tuple[str, str]:
    """
    Invalidate all prior unused registration OTPs for `user_doc` and atomically insert a new
    10-minute HMAC-SHA256-protected 6-digit OTP with `expires_at_dt`, `max_attempts=5`,
    and the HR-registered institutional `email` bound at issuance time.
    """
    await db.auth_tokens.update_many(
        {"user_id": user_doc["id"], "org_id": oid, "kind": "registration_verify", "used": False},
        {"$set": {"used": True, "superseded": True, "invalidated_reason": "superseded", "invalidated_at": now.isoformat()}},
    )
    raw_otp = f"{secrets.randbelow(1000000):06d}"
    token_id = new_id()
    expires_dt = now + timedelta(minutes=OTP_EXPIRY_MINUTES)
    tok_hash = _hmac_otp(
        raw_otp,
        token_id=token_id,
        org_id=oid,
        user_id=user_doc["id"],
        kind="registration_verify",
    )
    bound_email = str(user_doc.get("email") or "").strip().lower()
    await db.auth_tokens.insert_one({
        "id": token_id,
        "org_id": oid,
        "user_id": user_doc["id"],
        "employee_code": user_doc["employee_code"],
        "email": bound_email,
        "kind": "registration_verify",
        "token_hash": tok_hash,
        "hmac_version": 2,
        "attempts": 0,
        "max_attempts": OTP_MAX_ATTEMPTS,
        "used": False,
        "expires_at": expires_dt.isoformat(),
        "expires_at_dt": expires_dt,
        "created_at": now.isoformat(),
    })
    return token_id, raw_otp


def _is_definite_db_rejection(exc: BaseException) -> bool:
    """
    Distinguish confirmed MongoDB rejections (the write definitely did NOT commit)
    from ambiguous network/timeout outcomes where the server may have applied the write.
    """
    if isinstance(
        exc,
        (
            NetworkTimeout,
            AutoReconnect,
            ConnectionFailure,
            ExecutionTimeout,
            WTimeoutError,
            ServerSelectionTimeoutError,
            TimeoutError,
            OSError,
        ),
    ):
        return False
    if isinstance(exc, (WriteError, DuplicateKeyError, OperationFailure, InvalidOperation, ConfigurationError)):
        return True
    return False


async def _safe_restore_otp_if_recoverable(
    active_tok: dict,
    org_id: str,
    claim_id: str,
    now: datetime,
) -> bool:
    """
    Restore a claimed OTP ONLY when:
    - Activation write is confirmed NOT to have committed;
    - Token has not expired (`expires_at > now`);
    - Token has not exceeded attempts, has not been invalidated, and has not been superseded
      by a newer `registration_verify` token for the same (user_id, org_id).
    """
    try:
        if datetime.fromisoformat(active_tok["expires_at"]) <= now:
            return False
        max_att = int(active_tok.get("max_attempts") or OTP_MAX_ATTEMPTS)
        newer = await db.auth_tokens.find_one(
            {
                "user_id": active_tok["user_id"],
                "org_id": org_id,
                "kind": "registration_verify",
                "id": {"$ne": active_tok["id"]},
                "created_at": {"$gt": str(active_tok.get("created_at") or "")},
            },
            {"_id": 1},
        )
        if newer:
            return False
        res = await db.auth_tokens.update_one(
            {
                "id": active_tok["id"],
                "org_id": org_id,
                "user_id": active_tok["user_id"],
                "kind": "registration_verify",
                "used": True,
                "activation_claim_id": claim_id,
                "superseded": {"$ne": True},
                "invalidated_reason": {"$exists": False},
                "attempts": {"$lt": max_att},
                "expires_at": {"$gt": now.isoformat()},
            },
            {
                "$set": {"used": False, "activation_state": "restored"},
                "$unset": {"used_at": "", "activation_claim_id": ""},
            },
        )
        return getattr(res, "modified_count", 0) == 1
    except Exception:
        return False


async def _clear_otp_cooldown_best_effort(oid: str, user_id: str, kind: str) -> None:
    """Best-effort release of resend cooldown so an uncertain DB failure never causes lockout."""
    try:
        cd_id = f"otp_cd:{oid}:{user_id}:{kind}"
        await db.auth_otp_cooldowns.delete_one({"_id": cd_id})
    except Exception:
        pass


def _mask_email(email: str) -> str:
    if "@" not in email:
        return "***"
    local, domain = email.split("@", 1)
    vis = local[:2] if len(local) > 2 else local[:1]
    return f"{vis}***@{domain}"


def _compute_account_status(u: dict) -> Literal["Pending Registration", "Active", "Suspended", "Deactivated"]:
    st = str(u.get("account_status") or "").lower()
    emp_st = str(u.get("employment_status") or "").lower()
    if st == "deactivated" or emp_st == "exited" or u.get("active") is False:
        return "Deactivated"
    if st == "suspended" or emp_st == "suspended":
        return "Suspended"
    if st == "pending_registration" or not u.get("password_hash"):
        return "Pending Registration"
    return "Active"


async def _enforce_auth_rate_limit(scope: str, ident: str, request: Request, max_attempts: int = 8, window_min: int = 15) -> None:
    ip = get_client_ip(request)
    now = now_utc()
    cutoff = (now - timedelta(minutes=window_min)).isoformat()
    for key in (f"{scope}:ip:{ip}", f"{scope}:id:{ident.lower()}"):
        cnt = await db.auth_rate_limits.count_documents({"key": key, "at": {"$gte": cutoff}})
        if cnt >= max_attempts:
            raise HTTPException(429, f"Too many {scope.replace('_', ' ')} attempts. Please wait {window_min} minutes and try again.")
        await db.auth_rate_limits.insert_one({"key": key, "at": now.isoformat(), "created_at_dt": now})


async def _resolve_employee_by_id(employee_code: str, org_code: Optional[str]) -> tuple[Optional[dict], Optional[dict], bool]:
    """
    Returns (user_doc, org_doc, ambiguous_org).
    If multiple organisations share the same employee_code and org_code is not provided, returns (None, None, True).
    """
    code_u = employee_code.strip().upper()
    if org_code and org_code.strip():
        oc = org_code.strip().upper()
        org = await db.organisations.find_one(
            {"$or": [{"joining_code": oc}, {"code": oc}, {"slug": org_code.strip().lower()}]},
            NO_ID,
        )
        if not org:
            return None, None, False
        user = await db.users.find_one({"org_id": org["id"], "employee_code": code_u}, NO_ID)
        return user, org, False

    matches = await db.users.find({"employee_code": code_u}, NO_ID).to_list(10)
    if not matches:
        return None, None, False
    if len(matches) > 1:
        org_ids = {m.get("org_id") for m in matches if m.get("org_id")}
        if len(org_ids) > 1:
            return None, None, True
    user = matches[0]
    org = await db.organisations.find_one({"id": user.get("org_id")}, NO_ID) if user.get("org_id") else None
    return user, org, False


def _validate_sender_address(is_prod: bool) -> str:
    explicit = (os.environ.get("EMAIL_FROM") or os.environ.get("SMTP_FROM") or "").strip()
    if is_prod:
        if not explicit or "@" not in explicit:
            logger.error("EMAIL_FROM/SMTP_FROM is missing or invalid in production")
            raise HTTPException(503, "Email delivery sender is not configured for production.")
        bare = explicit.split("<")[-1].rstrip(">").strip().lower()
        if bare in _UNSAFE_PLACEHOLDER_SENDERS:
            logger.error("Unsafe placeholder sender address configured in production")
            raise HTTPException(503, "Email delivery sender is not properly configured for production.")
        return explicit
    return explicit or "noreply@clockin.app"


def _send_resend_with_retries(
    *,
    resend_key: str,
    from_addr: str,
    to_email: str,
    subject: str,
    body_text: str,
    body_html: Optional[str],
    idempotency_key: str,
    max_retries: int = 2,
) -> None:
    """Synchronous bounded-retry Resend HTTPS POST (executed in threadpool by caller)."""
    _enforce_staging_email_recipient_allowlist([to_email])
    payload: dict[str, Any] = {
        "from": from_addr,
        "to": [to_email],
        "subject": subject,
        "text": body_text,
    }
    if body_html:
        payload["html"] = body_html
    headers = {
        "Authorization": f"Bearer {resend_key}",
        "Content-Type": "application/json",
        "Idempotency-Key": idempotency_key,
    }
    last_exc: Optional[Exception] = None
    for attempt in range(max_retries + 1):
        try:
            resp = requests.post(
                "https://api.resend.com/emails",
                headers=headers,
                json=payload,
                timeout=12,
            )
            if resp.status_code in (200, 201, 202):
                return
            if resp.status_code == 429 and attempt < max_retries:
                retry_after = resp.headers.get("Retry-After")
                try:
                    delay = min(5.0, max(0.2, float(retry_after))) if retry_after else (0.5 * (2 ** attempt))
                except (TypeError, ValueError):
                    delay = 0.5 * (2 ** attempt)
                time.sleep(delay)
                last_exc = RuntimeError(f"Resend HTTP 429")
                continue
            if 500 <= resp.status_code < 600 and attempt < max_retries:
                time.sleep(0.4 * (2 ** attempt))
                last_exc = RuntimeError(f"Resend HTTP {resp.status_code}")
                continue
            raise RuntimeError(f"Resend HTTP {resp.status_code}")
        except (requests.Timeout, requests.ConnectionError) as exc:
            last_exc = exc
            if attempt < max_retries:
                time.sleep(0.4 * (2 ** attempt))
                continue
            raise
    if last_exc:
        raise last_exc


async def _dispatch_institutional_email(
    oid: str,
    user_id: str,
    to_email: str,
    subject: str,
    body_text: str,
    kind: str,
    token_id: str,
    raw_secret_for_dev_outbox: str = "",
    body_html: Optional[str] = None,
    idempotency_key: Optional[str] = None,
) -> None:
    """
    Deliver transactional email via non-blocking HTTPS API (Resend, port 443) with bounded
    retries and Idempotency-Key, or SMTP (TLS/SSL).
    In production, fails closed (HTTP 503) if unconfigured/failed and never persists plaintext secrets.
    In staging (STAGING_EMAIL_RESTRICTION_ENABLED=true), fails closed before ANY provider dispatch
    if the recipient is not explicitly allowlisted in AUTH_EMAIL_ALLOWLIST.
    """
    _enforce_staging_email_recipient_allowlist([to_email])
    provider = (os.environ.get("EMAIL_PROVIDER") or "").strip().lower()
    resend_key = (os.environ.get("RESEND_API_KEY") or "").strip()
    smtp_host = (os.environ.get("SMTP_HOST") or "").strip()
    is_prod = _is_production_env()
    from_addr = _validate_sender_address(is_prod)
    delivered_via = "outbox_log"
    idem_key = idempotency_key or f"clockin-auth-{kind}-{token_id}"

    use_resend = provider == "resend" or (bool(resend_key) and provider != "smtp")
    if use_resend and resend_key:
        try:
            await run_in_threadpool(
                _send_resend_with_retries,
                resend_key=resend_key,
                from_addr=from_addr,
                to_email=to_email,
                subject=subject,
                body_text=body_text,
                body_html=body_html,
                idempotency_key=idem_key,
            )
            delivered_via = "https_resend"
        except Exception as exc:
            logger.error("HTTPS Resend dispatch failed for %s: %s", _mask_email(to_email), type(exc).__name__)
            try:
                from utils.monitoring import record_email_failure
                record_email_failure()
            except Exception:
                pass
            if is_prod:
                raise HTTPException(503, "Email delivery service is temporarily unavailable. Please try again shortly.")
            delivered_via = "https_fallback_outbox"
    elif smtp_host:
        try:
            def _send_smtp() -> None:
                msg = EmailMessage()
                msg["Subject"] = subject
                msg["From"] = from_addr
                msg["To"] = to_email
                msg.set_content(body_text)
                if body_html:
                    msg.add_alternative(body_html, subtype="html")
                port = int(os.environ.get("SMTP_PORT", "587"))
                use_ssl = os.environ.get("SMTP_SSL", "false").strip().lower() == "true" or port == 465
                use_tls = os.environ.get("SMTP_TLS", "true").strip().lower() == "true"
                smtp_user = os.environ.get("SMTP_USER", "")
                smtp_pass = os.environ.get("SMTP_PASS", "")
                if use_ssl:
                    with smtplib.SMTP_SSL(smtp_host, port, timeout=15) as s:
                        if smtp_user and smtp_pass:
                            s.login(smtp_user, smtp_pass)
                        s.send_message(msg)
                else:
                    with smtplib.SMTP(smtp_host, port, timeout=15) as s:
                        if use_tls:
                            s.starttls()
                        if smtp_user and smtp_pass:
                            s.login(smtp_user, smtp_pass)
                        s.send_message(msg)

            await run_in_threadpool(_send_smtp)
            delivered_via = "smtp"
        except Exception as exc:
            logger.error("SMTP dispatch failed for %s: %s", _mask_email(to_email), type(exc).__name__)
            try:
                from utils.monitoring import record_email_failure
                record_email_failure()
            except Exception:
                pass
            if is_prod:
                raise HTTPException(503, "Email delivery service is temporarily unavailable. Please try again shortly.")
            delivered_via = "smtp_fallback_outbox"
    elif is_prod:
        logger.error("Neither RESEND_API_KEY nor SMTP_HOST is configured in production; refusing outbox fallback for %s", kind)
        raise HTTPException(503, "Email delivery is not configured for production. Please contact your administrator.")

    now = now_utc()
    allow_dev_secret = (not is_prod) and (delivered_via not in ("smtp", "https_resend")) and bool(raw_secret_for_dev_outbox)
    await db.email_outbox.insert_one({
        "id": new_id(),
        "org_id": oid,
        "user_id": user_id,
        "to_email": _mask_email(to_email) if is_prod else to_email,
        "subject": subject,
        "kind": kind,
        "token_id": token_id,
        "delivered_via": delivered_via,
        "dev_verification_code": raw_secret_for_dev_outbox if allow_dev_secret else None,
        "created_at": now.isoformat(),
        "expires_at_dt": now + timedelta(days=30),
    })


async def build_synced_profile(user: dict) -> dict[str, Any]:
    """Retrieve authoritative HR-controlled profile fields (read-only for employees)."""
    oid = user.get("org_id")
    org = await db.organisations.find_one({"id": oid}, NO_ID) if oid else {}
    mgr_id = user.get("manager_id") or user.get("hod_id")
    mgr = await db.users.find_one({"id": mgr_id, "org_id": oid}, {"_id": 0, "id": 1, "name": 1, "designation": 1, "role": 1}) if mgr_id else None
    shift_doc = None
    if oid:
        from services.attendance_service import get_org_tz, merge_shift_policy, resolve_effective_shift
        tz = get_org_tz((org or {}).get("timezone"))
        today_local = now_utc().astimezone(tz).date()
        raw_shift = await resolve_effective_shift(oid, user, today_local.isoformat())
        _, shift_doc = merge_shift_policy((org or {}).get("attendance_policy") or {}, raw_shift, today_local)
    return {
        "employee_name": user.get("name"),
        "employee_id": user.get("employee_code"),
        "institution_name": (org or {}).get("name", ""),
        "department": user.get("department", ""),
        "designation": user.get("designation", ""),
        "institutional_email": user.get("email", ""),
        "assigned_role": user.get("role", "employee"),
        "reporting_manager_or_hod": mgr.get("name") if mgr else None,
        "attendance_policy": (org or {}).get("attendance_policy") or {},
        "assigned_work_shift": {
            "name": shift_doc.get("name", "General Shift") if shift_doc else "General Shift",
            "start": shift_doc.get("shift_start", "09:30") if shift_doc else "09:30",
            "end": shift_doc.get("shift_end", "18:30") if shift_doc else "18:30",
        },
        "account_status": _compute_account_status(user),
    }


# ========================================================================
# 1. VERIFIED EMPLOYEE REGISTRATION (2-STEP, NO DUPLICATE RECORDS)
# ========================================================================


class RegisterInitiateIn(BaseModel):
    org_code: str = Field(..., min_length=2, max_length=40)
    employee_code: str = Field(..., min_length=2, max_length=40)
    is_resend: bool = False


class RegisterCompleteIn(BaseModel):
    org_code: str = Field(..., min_length=2, max_length=40)
    employee_code: str = Field(..., min_length=2, max_length=40)
    verification_code: str = Field(..., min_length=6, max_length=128)
    password: str = Field(..., min_length=MIN_PASSWORD_LEN, max_length=128)
    confirm_password: str = Field(..., min_length=MIN_PASSWORD_LEN, max_length=128)


@router.post("/auth/register-employee/initiate")
async def register_employee_initiate(body: RegisterInitiateIn, request: Request):
    """
    Step 1 (Stage 5D.2): Organisation-aware employee verification initiation.
    - Requires Organisation Code + Employee ID.
    - Enforces 60-second atomic resend cooldown and 10-minute HMAC-SHA256 OTP validity.
    - Always returns a uniform HTTP 200 generic response to prevent account, org, email, or status enumeration.
    """
    ident_key = f"{body.org_code.strip().upper()}:{body.employee_code.strip().upper()}"
    await _enforce_auth_rate_limit("register_init", ident_key, request)

    user, org, _ = await _resolve_employee_by_id(body.employee_code, body.org_code)
    eligible = (
        user is not None
        and org is not None
        and org.get("status") == "active"
        and org.get("active") is not False
        and _compute_account_status(user) == "Pending Registration"
        and bool(user.get("email"))
    )

    if eligible:
        now = now_utc()
        acquired = await _acquire_otp_cooldown(org["id"], user["id"], "registration_verify", now)
        if acquired:
            token_id, raw_otp = await _issue_registration_otp(org["id"], user, now)
            render_fn = render_resend_verification_email if body.is_resend else render_verification_email
            subj, txt, htm = render_fn(
                employee_name=user.get("name", "Employee"),
                org_name=org.get("name", "your organisation"),
                employee_code=user["employee_code"],
                otp_code=raw_otp,
                expiry_minutes=OTP_EXPIRY_MINUTES,
            )
            try:
                await _dispatch_institutional_email(
                    oid=org["id"],
                    user_id=user["id"],
                    to_email=user["email"],
                    subject=subj,
                    body_text=txt,
                    body_html=htm,
                    kind="registration_verify",
                    token_id=token_id,
                    raw_secret_for_dev_outbox=raw_otp,
                )
            except HTTPException:
                # Sanitized internal diagnostic already logged; return uniform response to prevent enumeration
                logger.warning("Registration OTP email delivery failed (error_code=EmailDeliveryUnavailable)")
            await record_audit(
                org["id"],
                user["id"],
                "employee_registration_initiated",
                "user",
                user["id"],
                after={"employee_code": user["employee_code"], "resend": bool(body.is_resend)},
            )
        else:
            logger.info("Registration OTP suppressed by 60s resend cooldown")

    return {
        "ok": True,
        "message": REGISTER_GENERIC_MSG,
        "expires_in_minutes": OTP_EXPIRY_MINUTES,
        "cooldown_seconds": OTP_RESEND_COOLDOWN_SECONDS,
    }


@router.post("/auth/register-employee/complete")
async def register_employee_complete(body: RegisterCompleteIn, request: Request):
    """
    Step 2 (Stage 5D.2): Verify 6-digit HMAC-SHA256 OTP (10-min expiry, max 5 attempts,
    atomic single-use consumption), enforce 12+ char password, and activate HR employee record.
    """
    ident_key = f"{body.org_code.strip().upper()}:{body.employee_code.strip().upper()}"
    await _enforce_auth_rate_limit("register_complete", ident_key, request)
    if body.password != body.confirm_password:
        raise HTTPException(400, "Password and Confirm Password do not match")
    if len(body.password) < MIN_PASSWORD_LEN:
        raise HTTPException(400, f"Password must be at least {MIN_PASSWORD_LEN} characters long")

    user, org, _ = await _resolve_employee_by_id(body.employee_code, body.org_code)
    if (
        not user
        or not org
        or org.get("status") != "active"
        or org.get("active") is False
        or _compute_account_status(user) != "Pending Registration"
    ):
        raise HTTPException(400, "Invalid or expired verification details. Please check your code or contact HR.")

    now = now_utc()
    now_iso = now.isoformat()
    active_tok = await db.auth_tokens.find_one(
        {"user_id": user["id"], "org_id": org["id"], "kind": "registration_verify", "used": False},
        NO_ID,
    )
    if not active_tok:
        raise HTTPException(400, "Invalid or expired verification code. Please request a new code.")

    # Enforce expiry independently of MongoDB TTL background thread
    if datetime.fromisoformat(active_tok["expires_at"]) < now:
        await db.auth_tokens.update_one(
            {"id": active_tok["id"], "org_id": org["id"], "used": False},
            {"$set": {"used": True, "invalidated_reason": "expired", "invalidated_at": now_iso}},
        )
        raise HTTPException(400, "Verification code has expired. Please request a new code.")

    max_att = int(active_tok.get("max_attempts") or OTP_MAX_ATTEMPTS)
    if int(active_tok.get("attempts") or 0) >= max_att:
        await db.auth_tokens.update_one(
            {"id": active_tok["id"], "org_id": org["id"], "used": False},
            {"$set": {"used": True, "invalidated_reason": "max_attempts_exceeded", "invalidated_at": now_iso}},
        )
        raise HTTPException(400, "Verification code has been invalidated after too many incorrect attempts. Please request a new code.")

    # Constant-time HMAC verification
    if not _verify_otp_hash(body.verification_code.strip(), active_tok):
        inc_doc = await db.auth_tokens.find_one_and_update(
            {"id": active_tok["id"], "org_id": org["id"], "used": False},
            {"$inc": {"attempts": 1}},
            return_document=ReturnDocument.AFTER,
            projection=NO_ID,
        )
        if inc_doc and int(inc_doc.get("attempts") or 0) >= max_att:
            await db.auth_tokens.update_one(
                {"id": active_tok["id"], "org_id": org["id"], "used": False},
                {"$set": {"used": True, "invalidated_reason": "max_attempts_exceeded", "invalidated_at": now_iso}},
            )
            raise HTTPException(400, "Verification code has been invalidated after 5 incorrect attempts. Please request a new code.")
        raise HTTPException(400, "Invalid or already used verification code")

    # Verify institutional email bound to OTP still matches HR-registered employee email
    tok_email = str(active_tok.get("email") or "").strip().lower()
    user_email = str(user.get("email") or "").strip().lower()
    if tok_email and tok_email != user_email:
        await db.auth_tokens.update_one(
            {"id": active_tok["id"], "org_id": org["id"], "used": False},
            {"$set": {"used": True, "invalidated_reason": "email_changed", "invalidated_at": now_iso}},
        )
        raise HTTPException(400, "Invalid or expired verification code. Please request a new code.")

    # Atomic single-use consumption prevents concurrent replay of the same OTP
    claim_id = new_id()
    consumed = await db.auth_tokens.find_one_and_update(
        {
            "id": active_tok["id"],
            "user_id": user["id"],
            "org_id": org["id"],
            "kind": "registration_verify",
            "used": False,
            "attempts": {"$lt": max_att},
            "expires_at": {"$gt": now_iso},
        },
        {
            "$set": {
                "used": True,
                "used_at": now_iso,
                "activation_claim_id": claim_id,
                "activation_state": "claimed",
            }
        },
        projection=NO_ID,
    )
    if not consumed:
        raise HTTPException(400, "Invalid or already used verification code")

    # Re-verify organisation eligibility at activation time
    org_live = await db.organisations.find_one(
        {"id": org["id"], "status": "active", "active": {"$ne": False}},
        NO_ID,
    )
    if not org_live:
        await db.auth_tokens.update_one(
            {"id": active_tok["id"], "org_id": org["id"], "activation_claim_id": claim_id},
            {"$set": {"invalidated_reason": "org_inactive", "invalidated_at": now_iso, "activation_state": "rejected"}},
        )
        raise HTTPException(400, "Invalid or expired verification details. Please check your code or contact HR.")

    # Atomic conditional employee activation update enforcing all eligibility invariants
    eligibility_filter: dict[str, Any] = {
        "id": user["id"],
        "org_id": org["id"],
        "employee_code": user["employee_code"],
        "active": {"$ne": False},
        "deleted": {"$ne": True},
        "deleted_at": {"$exists": False},
        "auth_activated": {"$ne": True},
        "password_hash": None,
        "account_status": {"$in": ["pending_registration", None, ""]},
        "employment_status": {"$nin": ["suspended", "deactivated", "exited", "terminated"]},
    }
    if tok_email:
        eligibility_filter["email"] = tok_email

    try:
        upd = await db.users.update_one(
            eligibility_filter,
            {
                "$set": {
                    "password_hash": await hash_pw_async(body.password),
                    "account_status": "active",
                    "auth_activated": True,
                    "email_verified": True,
                    "activated_at": now_iso,
                    "activation_claim_id": claim_id,
                },
                "$inc": {"token_version": 1},
                "$unset": {"activation_code": ""},
            },
        )
    except Exception as exc:
        err_now = now_utc()
        if _is_definite_db_rejection(exc):
            # Confirmed DB rejection: activation write did NOT commit; safely restore OTP if still recoverable
            restored = await _safe_restore_otp_if_recoverable(active_tok, org["id"], claim_id, err_now)
            if not restored:
                await _clear_otp_cooldown_best_effort(org["id"], user["id"], "registration_verify")
            logger.error("Employee activation rejected by database (%s); otp_restored=%s", type(exc).__name__, restored)
            raise HTTPException(503, "Unable to complete account activation right now. Please try again.")

        # Ambiguous write outcome (timeout/network/reconnect): NEVER blindly restore OTP and NEVER issue session
        try:
            check_u = await db.users.find_one({"id": user["id"], "org_id": org["id"]}, NO_ID)
        except Exception as read_exc:
            # Confirmation read also failed: keep OTP consumed (no replay), release cooldown so user can request a fresh OTP
            logger.error(
                "Employee activation outcome uncertain (%s) and confirmation read failed (%s)",
                type(exc).__name__,
                type(read_exc).__name__,
            )
            try:
                await db.auth_tokens.update_one(
                    {"id": active_tok["id"], "org_id": org["id"], "activation_claim_id": claim_id},
                    {"$set": {"activation_state": "uncertain_unconfirmed"}},
                )
            except Exception:
                pass
            await _clear_otp_cooldown_best_effort(org["id"], user["id"], "registration_verify")
            raise HTTPException(
                503,
                "We could not confirm account activation right now. Please try signing in or request a new verification code.",
            )

        if check_u and (check_u.get("auth_activated") is True or check_u.get("password_hash")):
            # Ambiguous write actually committed: keep OTP permanently consumed, do NOT restore, do NOT issue session
            try:
                await db.auth_tokens.update_one(
                    {"id": active_tok["id"], "org_id": org["id"], "activation_claim_id": claim_id},
                    {"$set": {"activation_state": "uncertain_committed"}},
                )
            except Exception:
                pass
            logger.warning("Ambiguous activation write confirmed committed; keeping OTP consumed without issuing session")
            raise HTTPException(
                503,
                "We could not confirm account activation right now. Please try signing in or request a new verification code.",
            )

        # Confirmation read succeeded and proved activation did NOT commit: safely restore only if unexpired & not superseded
        restored = await _safe_restore_otp_if_recoverable(active_tok, org["id"], claim_id, err_now)
        if not restored:
            await _clear_otp_cooldown_best_effort(org["id"], user["id"], "registration_verify")
        logger.warning("Ambiguous activation write confirmed uncommitted; otp_restored=%s", restored)
        raise HTTPException(503, "Unable to complete account activation right now. Please try again.")

    if getattr(upd, "matched_count", 0) != 1 or getattr(upd, "modified_count", 0) != 1:
        await db.auth_tokens.update_one(
            {"id": active_tok["id"], "org_id": org["id"], "activation_claim_id": claim_id},
            {"$set": {"invalidated_reason": "eligibility_failed", "invalidated_at": now_iso, "activation_state": "rejected"}},
        )
        raise HTTPException(400, "Invalid or expired verification details. Please check your code or contact HR.")

    updated_user = await db.users.find_one(
        {"id": user["id"], "org_id": org["id"], "auth_activated": True, "activation_claim_id": claim_id},
        NO_ID,
    )
    if not updated_user or _compute_account_status(updated_user) != "Active":
        raise HTTPException(503, "Unable to confirm account activation right now. Please try signing in.")

    await db.auth_tokens.update_one(
        {"id": active_tok["id"], "org_id": org["id"], "activation_claim_id": claim_id},
        {"$set": {"activation_state": "completed"}},
    )
    await record_audit(org["id"], user["id"], "employee_registration_completed", "user", user["id"], after={"employee_code": user["employee_code"], "account_status": "active"})
    token = make_token(updated_user)
    synced = await build_synced_profile(updated_user)
    return {
        "access_token": token,
        "session_token": token,
        "token_type": "bearer",
        "user": public_user(updated_user),
        "synced_profile": synced,
    }


@router.get("/auth/synced-profile")
async def get_synced_profile(user: dict = Depends(current_user)):
    """Read-only HR-synchronized employee profile."""
    return await build_synced_profile(user)


# ========================================================================
# 2. FORGOT PASSWORD & SINGLE-USE 15-MIN RESET
# ========================================================================


class ForgotPasswordIn(BaseModel):
    email: Optional[EmailStr] = None
    employee_code: Optional[str] = Field(default=None, min_length=2, max_length=40)
    org_code: Optional[str] = Field(default=None, max_length=40)


class ResetPasswordIn(BaseModel):
    token: str = Field(..., min_length=16, max_length=256)
    new_password: str = Field(..., min_length=MIN_PASSWORD_LEN, max_length=128)
    confirm_password: str = Field(..., min_length=MIN_PASSWORD_LEN, max_length=128)


@router.post("/auth/forgot-password")
async def forgot_password(body: ForgotPasswordIn, request: Request):
    """
    Stage 5D.2: Supports institutional email OR (Organisation Code + Employee ID).
    Sends reset link strictly to HR-registered institutional email and ALWAYS returns
    a uniform generic response (never leaks account existence or cross-org collisions).
    """
    ident = (str(body.email).strip().lower() if body.email else f"{(body.org_code or '').strip().upper()}:{(body.employee_code or '').strip().upper()}")
    await _enforce_auth_rate_limit("forgot_password", ident or "empty", request)

    user: Optional[dict] = None
    org: Optional[dict] = None
    if body.email:
        user = await db.users.find_one({"email": str(body.email).strip().lower()}, NO_ID)
        if user and user.get("org_id"):
            org = await db.organisations.find_one({"id": user["org_id"]}, NO_ID)
    elif body.employee_code and body.org_code and body.org_code.strip():
        user, org, _ = await _resolve_employee_by_id(body.employee_code, body.org_code)

    if user and org and org.get("status") == "active" and org.get("active") is not False and _compute_account_status(user) == "Active" and user.get("email"):
        await db.auth_tokens.update_many(
            {"user_id": user["id"], "org_id": org["id"], "kind": "password_reset", "used": False},
            {"$set": {"used": True, "invalidated_reason": "superseded"}},
        )
        raw_token = secrets.token_urlsafe(32)
        token_id = new_id()
        now = now_utc()
        expires_dt = now + timedelta(minutes=TOKEN_EXPIRY_MINUTES)
        await db.auth_tokens.insert_one({
            "id": token_id,
            "org_id": org["id"],
            "user_id": user["id"],
            "employee_code": user.get("employee_code", ""),
            "kind": "password_reset",
            "token_hash": _hash_token(raw_token),
            "used": False,
            "expires_at": expires_dt.isoformat(),
            "expires_at_dt": expires_dt,
            "created_at": now.isoformat(),
        })
        app_url = (os.environ.get("PUBLIC_APP_URL") or "https://clock-in-a4d85.web.app").rstrip("/")
        reset_link = f"{app_url}/reset-password?token={raw_token}"
        subj, txt, htm = render_password_reset_email(
            employee_name=user.get("name", "Employee"),
            org_name=org.get("name", "your organisation"),
            reset_link=reset_link,
            expiry_minutes=TOKEN_EXPIRY_MINUTES,
            initiated_by_hr=False,
        )
        try:
            await _dispatch_institutional_email(
                oid=org["id"],
                user_id=user["id"],
                to_email=user["email"],
                subject=subj,
                body_text=txt,
                body_html=htm,
                kind="password_reset",
                token_id=token_id,
                raw_secret_for_dev_outbox=raw_token,
            )
        except HTTPException:
            logger.warning("Password reset email delivery failed (error_code=EmailDeliveryUnavailable)")
        await record_audit(org["id"], user["id"], "password_reset_requested", "user", user["id"])

    return {"ok": True, "message": FORGOT_GENERIC_MSG}


@router.post("/auth/reset-password")
async def reset_password(body: ResetPasswordIn, request: Request):
    """Consume single-use 15-min reset token, enforce 12+ char password, revoke sessions, and notify user."""
    ip = get_client_ip(request)
    await _enforce_auth_rate_limit("reset_password", f"ip_only:{ip}", request)
    if body.new_password != body.confirm_password:
        raise HTTPException(400, "New password and confirm password do not match")
    if len(body.new_password) < MIN_PASSWORD_LEN:
        raise HTTPException(400, f"Password must be at least {MIN_PASSWORD_LEN} characters long")

    tok_hash = _hash_token(body.token.strip())
    now = now_utc()
    now_iso = now.isoformat()
    # Atomic single-use consumption prevents concurrent replay of reset tokens
    tok_doc = await db.auth_tokens.find_one_and_update(
        {"kind": "password_reset", "token_hash": tok_hash, "used": False},
        {"$set": {"used": True, "used_at": now_iso}},
        projection=NO_ID,
    )
    if not tok_doc:
        raise HTTPException(400, "This password reset link is invalid or has already been used.")
    if datetime.fromisoformat(tok_doc["expires_at"]) < now:
        raise HTTPException(400, "This password reset link has expired. Please request a new reset link.")

    user = await db.users.find_one({"id": tok_doc["user_id"], "org_id": tok_doc["org_id"]}, NO_ID)
    org = await db.organisations.find_one({"id": tok_doc["org_id"]}, NO_ID)
    if (
        not user
        or not org
        or org.get("status") != "active"
        or org.get("active") is False
        or _compute_account_status(user) in ("Suspended", "Deactivated")
    ):
        raise HTTPException(403, "Account is not eligible for password reset. Please contact HR.")

    await db.users.update_one(
        {"id": user["id"], "org_id": tok_doc["org_id"]},
        {
            "$set": {"password_hash": await hash_pw_async(body.new_password), "account_status": "active", "auth_activated": True, "password_updated_at": now_iso},
            "$inc": {"token_version": 1},
        },
    )
    await record_audit(tok_doc["org_id"], user["id"], "password_reset_completed", "user", user["id"])

    # Send non-fatal security confirmation email (Template D)
    if user.get("email"):
        changed_ist = now.astimezone(IST).strftime("%d %b %Y, %I:%M %p IST")
        subj, txt, htm = render_password_changed_email(
            employee_name=user.get("name", "Employee"),
            org_name=org.get("name", "your organisation"),
            changed_at_ist=changed_ist,
        )
        try:
            await _dispatch_institutional_email(
                oid=tok_doc["org_id"],
                user_id=user["id"],
                to_email=user["email"],
                subject=subj,
                body_text=txt,
                body_html=htm,
                kind="password_changed_notice",
                token_id=f"pwchg-{tok_doc['id']}",
            )
        except Exception:
            logger.warning("Password-changed confirmation email failed (non-fatal)")

    return {"ok": True, "message": "Your password has been reset successfully. You may now log in with your Employee ID."}


# ========================================================================
# 3. HR ADMIN ACCOUNT CONTROLS (ORG-ISOLATED, ZERO PASSWORD EXPOSURE)
# ========================================================================


class HrEmployeeMasterIn(BaseModel):
    name: str = Field(..., min_length=2, max_length=120)
    employee_code: str = Field(..., min_length=2, max_length=40)
    email: EmailStr
    department: str = "General"
    designation: str = "Associate"
    role: Literal["employee", "hod", "manager", "hr_admin", "org_admin", "principal"] = "employee"
    manager_id: Optional[str] = None
    hod_id: Optional[str] = None
    office_id: Optional[str] = None
    joining_date: str = Field(..., pattern=r"^\d{4}-\d{2}-\d{2}$")
    monthly_gross: float = Field(default=30000.0, ge=0)
    send_invite: bool = True


class HrAccountStatusIn(BaseModel):
    status: Literal["active", "suspended", "deactivated"]
    reason: str = Field(default="", max_length=300)


@router.post("/hr/accounts/create")
async def hr_create_employee_master(
    body: HrEmployeeMasterIn,
    request: Request,
    user: dict = Depends(require_roles("hr_admin", "org_admin")),
):
    """HR creates an employee master record in 'Pending Registration' status (no password set by HR)."""
    oid = org_id_of(user)
    code_u = body.employee_code.strip().upper()
    email_l = body.email.strip().lower()

    if await db.users.find_one({"org_id": oid, "employee_code": code_u}):
        raise HTTPException(409, f"Employee ID '{code_u}' already exists in your organisation")
    if await db.users.find_one({"org_id": oid, "email": email_l}):
        raise HTTPException(409, f"Institutional email '{email_l}' is already registered in your organisation")

    await reserve_org_employee_slot(oid)

    now_iso = now_utc().isoformat()
    doc = {
        "id": new_id(),
        "org_id": oid,
        "name": body.name.strip(),
        "employee_code": code_u,
        "email": email_l,
        "password_hash": None,
        "account_status": "pending_registration",
        "auth_activated": False,
        "email_verified": False,
        "token_version": 0,
        "department": body.department.strip(),
        "designation": body.designation.strip(),
        "role": body.role,
        "roles": [body.role] if body.role == "employee" else [body.role, "employee"],
        "manager_id": body.manager_id,
        "hod_id": body.hod_id,
        "office_id": body.office_id,
        "joining_date": body.joining_date,
        "monthly_gross": body.monthly_gross,
        "leave_balance": {"casual": 12, "sick": 10, "earned": 15},
        "employment_status": "active",
        "active": True,
        "created_by": user["id"],
        "created_at": now_iso,
    }
    try:
        await db.users.insert_one(dict(doc))
    except Exception:
        await release_org_employee_slot(oid)
        raise HTTPException(409, f"Employee ID '{code_u}' or email '{email_l}' was just registered")
    from routers.stage3c_hr_payroll import invalidate_affected_payroll_drafts
    await invalidate_affected_payroll_drafts(oid, from_month=body.joining_date[:7], reason="employee_created")
    await record_audit(oid, user["id"], "hr_create_employee_master", "user", doc["id"], after={"employee_code": code_u, "email": email_l, "account_status": "pending_registration"})

    if body.send_invite:
        now_inv = now_utc()
        org_doc = await db.organisations.find_one({"id": oid}, {"_id": 0, "name": 1}) or {}
        token_id, raw_otp = await _issue_registration_otp(oid, doc, now_inv)
        subj, txt, htm = render_verification_email(
            employee_name=doc["name"],
            org_name=org_doc.get("name", "your organisation"),
            employee_code=code_u,
            otp_code=raw_otp,
            expiry_minutes=OTP_EXPIRY_MINUTES,
        )
        await _dispatch_institutional_email(
            oid=oid,
            user_id=doc["id"],
            to_email=email_l,
            subject=subj,
            body_text=txt,
            body_html=htm,
            kind="registration_verify",
            token_id=token_id,
            raw_secret_for_dev_outbox=raw_otp,
        )

    out = public_user(doc, admin=True)
    out["account_status_label"] = _compute_account_status(doc)
    return out


@router.get("/hr/accounts")
async def hr_list_employee_accounts(user: dict = Depends(require_roles("hr_admin", "org_admin"))):
    """List organisation employees with registration & account status (single query, never exposes passwords)."""
    oid = org_id_of(user)
    rows = await db.users.find(
        {"org_id": oid, "role": {"$ne": "super_admin"}},
        {"_id": 0, "activation_code": 0},
    ).sort("name", 1).to_list(1000)
    out = []
    for r in rows:
        has_pw = bool(r.pop("password_hash", None))
        r["has_password"] = has_pw
        r["account_status_label"] = _compute_account_status({**r, "password_hash": "set" if has_pw else None})
        out.append(r)
    return out


@router.post("/hr/accounts/{emp_id}/status")
async def hr_update_account_status(
    emp_id: str,
    body: HrAccountStatusIn,
    user: dict = Depends(require_roles("hr_admin", "org_admin")),
):
    """Activate, suspend, or deactivate an employee; automatically revokes active sessions on suspend/deactivate."""
    oid = org_id_of(user)
    if emp_id == user["id"] and body.status != "active":
        raise HTTPException(400, "You cannot suspend or deactivate your own account")
    emp = await db.users.find_one({"id": emp_id, "org_id": oid}, NO_ID)
    if not emp:
        raise HTTPException(404, "Employee not found in your organisation")

    is_active = body.status == "active"
    next_acc_status = "pending_registration" if (is_active and not emp.get("password_hash")) else body.status
    upd: dict[str, Any] = {
        "$set": {
            "active": is_active,
            "account_status": next_acc_status,
            "employment_status": "suspended" if body.status == "suspended" else ("deactivated" if body.status == "deactivated" else "active"),
            "status_updated_by": user["id"],
            "status_updated_at": now_utc().isoformat(),
        }
    }
    if not is_active:
        upd["$inc"] = {"token_version": 1}  # Automatically revoke active sessions

    await db.users.update_one({"id": emp_id, "org_id": oid}, upd)
    from routers.stage3c_hr_payroll import invalidate_affected_payroll_drafts
    eff_month = str(emp.get("joining_date") or "")[:7] if is_active else now_utc().date().isoformat()[:7]
    await invalidate_affected_payroll_drafts(oid, from_month=eff_month or None, reason=f"employee_status_{body.status}")
    if not is_active:
        await db.auth_tokens.update_many(
            {"user_id": emp_id, "org_id": oid, "used": False},
            {"$set": {"used": True, "invalidated_reason": f"account_{body.status}", "invalidated_at": now_utc().isoformat()}},
        )
    await record_audit(oid, user["id"], f"hr_account_{body.status}", "user", emp_id, after={"status": body.status, "reason": body.reason.strip()})
    return {"ok": True, "user_id": emp_id, "account_status_label": _compute_account_status({**emp, "active": is_active, "account_status": next_acc_status})}


@router.post("/hr/accounts/{emp_id}/resend-activation")
async def hr_resend_activation(
    emp_id: str,
    user: dict = Depends(require_roles("hr_admin", "org_admin")),
):
    oid = org_id_of(user)
    emp = await db.users.find_one({"id": emp_id, "org_id": oid}, NO_ID)
    if not emp:
        raise HTTPException(404, "Employee not found in your organisation")
    if _compute_account_status(emp) != "Pending Registration":
        raise HTTPException(400, "Employee account is already active or not pending registration")
    if not emp.get("email"):
        raise HTTPException(400, "Employee has no institutional email address")

    now_rs = now_utc()
    if not await _acquire_otp_cooldown(oid, emp_id, "registration_verify", now_rs):
        raise HTTPException(429, f"Please wait {OTP_RESEND_COOLDOWN_SECONDS} seconds before resending another verification code.")

    org_doc = await db.organisations.find_one({"id": oid}, {"_id": 0, "name": 1}) or {}
    token_id, raw_otp = await _issue_registration_otp(oid, emp, now_rs)
    subj, txt, htm = render_resend_verification_email(
        employee_name=emp["name"],
        org_name=org_doc.get("name", "your organisation"),
        employee_code=emp["employee_code"],
        otp_code=raw_otp,
        expiry_minutes=OTP_EXPIRY_MINUTES,
    )
    await _dispatch_institutional_email(
        oid=oid,
        user_id=emp_id,
        to_email=emp["email"],
        subject=subj,
        body_text=txt,
        body_html=htm,
        kind="registration_verify",
        token_id=token_id,
        raw_secret_for_dev_outbox=raw_otp,
    )
    await record_audit(oid, user["id"], "hr_resend_activation", "user", emp_id)
    return {"ok": True, "message": f"Activation invitation resent to {_mask_email(emp['email'])}"}


@router.post("/hr/accounts/{emp_id}/initiate-reset")
async def hr_initiate_password_reset(
    emp_id: str,
    user: dict = Depends(require_roles("hr_admin", "org_admin")),
):
    """HR initiates a secure 15-min single-use password reset link (HR never sees or sets the password)."""
    oid = org_id_of(user)
    emp = await db.users.find_one({"id": emp_id, "org_id": oid}, NO_ID)
    if not emp:
        raise HTTPException(404, "Employee not found in your organisation")
    if not emp.get("email"):
        raise HTTPException(400, "Employee has no institutional email address")

    now = now_utc()
    await db.auth_tokens.update_many(
        {"user_id": emp_id, "org_id": oid, "kind": "password_reset", "used": False},
        {"$set": {"used": True, "superseded": True, "invalidated_reason": "superseded", "invalidated_at": now.isoformat()}},
    )
    raw_token = secrets.token_urlsafe(32)
    token_id = new_id()
    expires_dt = now + timedelta(minutes=TOKEN_EXPIRY_MINUTES)
    await db.auth_tokens.insert_one({
        "id": token_id, "org_id": oid, "user_id": emp_id, "employee_code": emp["employee_code"],
        "kind": "password_reset", "token_hash": _hash_token(raw_token), "used": False,
        "expires_at": expires_dt.isoformat(),
        "expires_at_dt": expires_dt,
        "created_at": now.isoformat(),
    })
    org_doc = await db.organisations.find_one({"id": oid}, {"_id": 0, "name": 1}) or {}
    app_url = (os.environ.get("PUBLIC_APP_URL") or "https://clock-in-a4d85.web.app").rstrip("/")
    reset_link = f"{app_url}/reset-password?token={raw_token}"
    subj, txt, htm = render_password_reset_email(
        employee_name=emp["name"],
        org_name=org_doc.get("name", "your organisation"),
        reset_link=reset_link,
        expiry_minutes=TOKEN_EXPIRY_MINUTES,
        initiated_by_hr=True,
    )
    await _dispatch_institutional_email(
        oid=oid,
        user_id=emp_id,
        to_email=emp["email"],
        subject=subj,
        body_text=txt,
        body_html=htm,
        kind="password_reset",
        token_id=token_id,
        raw_secret_for_dev_outbox=raw_token,
    )
    await record_audit(oid, user["id"], "hr_initiate_password_reset", "user", emp_id)
    return {"ok": True, "message": f"Secure password reset link sent to {_mask_email(emp['email'])}"}


@router.post("/hr/accounts/{emp_id}/revoke-sessions")
async def hr_revoke_sessions(
    emp_id: str,
    user: dict = Depends(require_roles("hr_admin", "org_admin")),
):
    """Immediately revoke all active JWT sessions for an employee by incrementing token_version."""
    oid = org_id_of(user)
    emp = await db.users.find_one({"id": emp_id, "org_id": oid}, NO_ID)
    if not emp:
        raise HTTPException(404, "Employee not found in your organisation")
    await db.users.update_one({"id": emp_id, "org_id": oid}, {"$inc": {"token_version": 1}})
    await record_audit(oid, user["id"], "hr_revoke_sessions", "user", emp_id)
    return {"ok": True, "message": f"All active sessions revoked for {emp['name']}"}
