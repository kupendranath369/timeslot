"""
Clock-In — Secure Employee Registration, Verified Email Activation,
Profile Synchronization, Forgot/Reset Password & HR Admin Account Controls.
"""
from __future__ import annotations

import hashlib
import logging
import os
import secrets
import smtplib
from datetime import datetime, timedelta
from email.message import EmailMessage
from typing import Any, Literal, Optional

import requests
from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, EmailStr, Field

from core import (
    IS_PROD,
    NO_ID,
    current_user,
    db,
    get_client_ip,
    hash_pw,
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

logger = logging.getLogger("clockin.auth")
router = APIRouter()

VERIFY_ERROR_MSG = "Unable to verify your employee details. Please contact your HR administrator."
FORGOT_GENERIC_MSG = "If your account is eligible, a password reset link will be sent to your registered institutional email address."
TOKEN_EXPIRY_MINUTES = 15
MIN_PASSWORD_LEN = 12


def _hash_token(raw: str) -> str:
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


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


async def _dispatch_institutional_email(
    oid: str,
    user_id: str,
    to_email: str,
    subject: str,
    body_text: str,
    kind: str,
    token_id: str,
    raw_secret_for_dev_outbox: str = "",
) -> None:
    """
    Deliver transactional email via HTTPS API (Resend, port 443 — compatible with Render Free & Paid)
    or SMTP (TLS/SSL — requires paid Render tier where outbound SMTP ports are open).
    In production, fails closed (HTTP 503) if unconfigured/failed and never persists plaintext secrets.
    """
    provider = (os.environ.get("EMAIL_PROVIDER") or "").strip().lower()
    resend_key = (os.environ.get("RESEND_API_KEY") or "").strip()
    smtp_host = (os.environ.get("SMTP_HOST") or "").strip()
    from_addr = (os.environ.get("SMTP_FROM") or os.environ.get("EMAIL_FROM") or "noreply@clockin.app").strip()
    is_prod = (os.environ.get("APP_ENV") or "development").strip().lower() == "production" or IS_PROD
    delivered_via = "outbox_log"

    use_resend = provider == "resend" or (bool(resend_key) and provider != "smtp")
    if use_resend and resend_key:
        try:
            resp = requests.post(
                "https://api.resend.com/emails",
                headers={"Authorization": f"Bearer {resend_key}", "Content-Type": "application/json"},
                json={"from": from_addr, "to": [to_email], "subject": subject, "text": body_text},
                timeout=15,
            )
            if resp.status_code not in (200, 201, 202):
                raise RuntimeError(f"Resend HTTP {resp.status_code}: {resp.text[:200]}")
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
            msg = EmailMessage()
            msg["Subject"] = subject
            msg["From"] = from_addr
            msg["To"] = to_email
            msg.set_content(body_text)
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
    shift_doc = await db.shifts.find_one({"org_id": oid, "is_default": True}, NO_ID) if oid else None
    roster = await db.rosters.find_one({"org_id": oid, "user_id": user["id"]}, NO_ID) if oid else None
    if roster and roster.get("shift_id"):
        r_shift = await db.shifts.find_one({"id": roster["shift_id"], "org_id": oid}, NO_ID)
        if r_shift:
            shift_doc = r_shift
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
    employee_code: str = Field(..., min_length=2, max_length=40)
    org_code: Optional[str] = Field(default=None, max_length=40)


class RegisterCompleteIn(BaseModel):
    employee_code: str = Field(..., min_length=2, max_length=40)
    org_code: Optional[str] = Field(default=None, max_length=40)
    verification_code: str = Field(..., min_length=6, max_length=128)
    password: str = Field(..., min_length=MIN_PASSWORD_LEN, max_length=128)
    confirm_password: str = Field(..., min_length=MIN_PASSWORD_LEN, max_length=128)


@router.post("/auth/register-employee/initiate")
async def register_employee_initiate(body: RegisterInitiateIn, request: Request):
    """Step 1: Verify Employee ID against HR master, check active org/status, and send verification OTP to HR-registered email."""
    await _enforce_auth_rate_limit("register_init", body.employee_code, request)
    user, org, ambiguous = await _resolve_employee_by_id(body.employee_code, body.org_code)
    if ambiguous:
        raise HTTPException(
            409,
            {"message": "Multiple organisations match this Employee ID. Please enter your Organisation Code.", "require_org_code": True},
        )
    if not user or not org:
        raise HTTPException(404, VERIFY_ERROR_MSG)
    if org.get("status") != "active" or org.get("active") is False:
        raise HTTPException(403, VERIFY_ERROR_MSG)

    acc_status = _compute_account_status(user)
    if acc_status in ("Suspended", "Deactivated"):
        raise HTTPException(403, VERIFY_ERROR_MSG)
    if acc_status == "Active":
        raise HTTPException(
            409,
            {"message": "This employee account is already activated. Please use Login or Forgot Password.", "already_activated": True},
        )
    if not user.get("email"):
        raise HTTPException(400, "No institutional email is registered for your Employee ID. Please contact your HR administrator.")

    # Invalidate prior unused registration tokens for this user
    await db.auth_tokens.update_many(
        {"user_id": user["id"], "kind": "registration_verify", "used": False},
        {"$set": {"used": True}},
    )
    raw_otp = f"{secrets.randbelow(1000000):06d}"
    token_id = new_id()
    now = now_utc()
    expires_dt = now + timedelta(minutes=TOKEN_EXPIRY_MINUTES)
    expires_at = expires_dt.isoformat()
    await db.auth_tokens.insert_one({
        "id": token_id,
        "org_id": org["id"],
        "user_id": user["id"],
        "employee_code": user["employee_code"],
        "kind": "registration_verify",
        "token_hash": _hash_token(raw_otp),
        "used": False,
        "expires_at": expires_at,
        "expires_at_dt": expires_dt,
        "created_at": now.isoformat(),
    })

    await _dispatch_institutional_email(
        oid=org["id"],
        user_id=user["id"],
        to_email=user["email"],
        subject="Clock-In Account Verification Code",
        body_text=f"Hello {user.get('name', 'Employee')},\n\nYour single-use Clock-In verification code is: {raw_otp}\nIt expires in {TOKEN_EXPIRY_MINUTES} minutes.\n\nIf you did not request this, please contact your HR administrator.",
        kind="registration_verify",
        token_id=token_id,
        raw_secret_for_dev_outbox=raw_otp,
    )
    await record_audit(org["id"], user["id"], "employee_registration_initiated", "user", user["id"], after={"employee_code": user["employee_code"]})
    return {
        "ok": True,
        "message": f"A verification code has been sent to your registered institutional email ({_mask_email(user['email'])}). It expires in {TOKEN_EXPIRY_MINUTES} minutes.",
        "masked_email": _mask_email(user["email"]),
        "expires_in_minutes": TOKEN_EXPIRY_MINUTES,
    }


@router.post("/auth/register-employee/complete")
async def register_employee_complete(body: RegisterCompleteIn, request: Request):
    """Step 2: Verify institutional email OTP, enforce 12+ char password, link auth to existing HR record & sync profile."""
    await _enforce_auth_rate_limit("register_complete", body.employee_code, request)
    if body.password != body.confirm_password:
        raise HTTPException(400, "Password and Confirm Password do not match")
    if len(body.password) < MIN_PASSWORD_LEN:
        raise HTTPException(400, f"Password must be at least {MIN_PASSWORD_LEN} characters long")

    user, org, ambiguous = await _resolve_employee_by_id(body.employee_code, body.org_code)
    if ambiguous:
        raise HTTPException(409, {"message": "Please enter your Organisation Code.", "require_org_code": True})
    if not user or not org or org.get("status") != "active":
        raise HTTPException(404, VERIFY_ERROR_MSG)
    acc_status = _compute_account_status(user)
    if acc_status in ("Suspended", "Deactivated"):
        raise HTTPException(403, VERIFY_ERROR_MSG)
    if acc_status == "Active":
        raise HTTPException(409, "This employee account is already activated. Please use Login or Forgot Password.")

    tok_hash = _hash_token(body.verification_code.strip())
    now = now_utc()
    now_iso = now.isoformat()
    # Atomic single-use consumption prevents concurrent replay of the same OTP
    tok_doc = await db.auth_tokens.find_one_and_update(
        {"user_id": user["id"], "org_id": org["id"], "kind": "registration_verify", "token_hash": tok_hash, "used": False},
        {"$set": {"used": True, "used_at": now_iso}},
        projection=NO_ID,
    )
    if not tok_doc:
        raise HTTPException(400, "Invalid or already used verification code")
    if datetime.fromisoformat(tok_doc["expires_at"]) < now:
        raise HTTPException(400, "Verification code has expired. Please request a new code.")
    await db.users.update_one(
        {"id": user["id"], "org_id": org["id"]},
        {
            "$set": {
                "password_hash": hash_pw(body.password),
                "account_status": "active",
                "auth_activated": True,
                "email_verified": True,
                "activated_at": now_iso,
            },
            "$inc": {"token_version": 1},
            "$unset": {"activation_code": ""},
        },
    )
    updated_user = await db.users.find_one({"id": user["id"], "org_id": org["id"]}, NO_ID)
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
    employee_code: str = Field(..., min_length=2, max_length=40)
    org_code: Optional[str] = Field(default=None, max_length=40)


class ResetPasswordIn(BaseModel):
    token: str = Field(..., min_length=16, max_length=256)
    new_password: str = Field(..., min_length=MIN_PASSWORD_LEN, max_length=128)
    confirm_password: str = Field(..., min_length=MIN_PASSWORD_LEN, max_length=128)


@router.post("/auth/forgot-password")
async def forgot_password(body: ForgotPasswordIn, request: Request):
    """
    Resolve Employee ID -> HR-registered institutional email only (never accepts manual email).
    Always returns a generic confirmation message to prevent employee-information disclosure.
    """
    await _enforce_auth_rate_limit("forgot_password", body.employee_code, request)
    user, org, ambiguous = await _resolve_employee_by_id(body.employee_code, body.org_code)
    if ambiguous:
        return {"ok": True, "require_org_code": True, "message": "Please provide your Organisation Code to continue."}

    if user and org and org.get("status") == "active" and _compute_account_status(user) == "Active" and user.get("email"):
        await db.auth_tokens.update_many(
            {"user_id": user["id"], "kind": "password_reset", "used": False},
            {"$set": {"used": True}},
        )
        raw_token = secrets.token_urlsafe(32)
        token_id = new_id()
        now = now_utc()
        expires_dt = now + timedelta(minutes=TOKEN_EXPIRY_MINUTES)
        expires_at = expires_dt.isoformat()
        await db.auth_tokens.insert_one({
            "id": token_id,
            "org_id": org["id"],
            "user_id": user["id"],
            "employee_code": user["employee_code"],
            "kind": "password_reset",
            "token_hash": _hash_token(raw_token),
            "used": False,
            "expires_at": expires_at,
            "expires_at_dt": expires_dt,
            "created_at": now.isoformat(),
        })
        app_url = (os.environ.get("PUBLIC_APP_URL") or "https://clock-in-a4d85.web.app").rstrip("/")
        reset_link = f"{app_url}/reset-password?token={raw_token}"
        await _dispatch_institutional_email(
            oid=org["id"],
            user_id=user["id"],
            to_email=user["email"],
            subject="Clock-In Password Reset Link (Expires in 15 Minutes)",
            body_text=f"Hello {user.get('name', 'Employee')},\n\nUse this single-use link to reset your Clock-In password (valid for {TOKEN_EXPIRY_MINUTES} minutes):\n{reset_link}\n\nIf you did not request this, contact your HR administrator.",
            kind="password_reset",
            token_id=token_id,
            raw_secret_for_dev_outbox=raw_token,
        )
        await record_audit(org["id"], user["id"], "password_reset_requested", "user", user["id"])

    return {"ok": True, "message": FORGOT_GENERIC_MSG}


@router.post("/auth/reset-password")
async def reset_password(body: ResetPasswordIn, request: Request):
    """Consume single-use 15-min reset token, enforce 12+ char password, and revoke all prior sessions."""
    await _enforce_auth_rate_limit("reset_password", body.token[:12], request)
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
    if not user or _compute_account_status(user) in ("Suspended", "Deactivated"):
        raise HTTPException(403, "Account is not eligible for password reset. Please contact HR.")

    await db.users.update_one(
        {"id": user["id"], "org_id": tok_doc["org_id"]},
        {
            "$set": {"password_hash": hash_pw(body.new_password), "account_status": "active", "auth_activated": True, "password_updated_at": now_iso},
            "$inc": {"token_version": 1},
        },
    )
    await record_audit(tok_doc["org_id"], user["id"], "password_reset_completed", "user", user["id"])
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
    await record_audit(oid, user["id"], "hr_create_employee_master", "user", doc["id"], after={"employee_code": code_u, "email": email_l, "account_status": "pending_registration"})

    if body.send_invite:
        raw_otp = f"{secrets.randbelow(1000000):06d}"
        token_id = new_id()
        await db.auth_tokens.insert_one({
            "id": token_id, "org_id": oid, "user_id": doc["id"], "employee_code": code_u,
            "kind": "registration_verify", "token_hash": _hash_token(raw_otp), "used": False,
            "expires_at": (now_utc() + timedelta(minutes=TOKEN_EXPIRY_MINUTES)).isoformat(),
            "created_at": now_iso,
        })
        await _dispatch_institutional_email(
            oid=oid, user_id=doc["id"], to_email=email_l,
            subject="Welcome to Clock-In — Activate Your Account",
            body_text=f"Hello {doc['name']},\n\nYour HR administrator has registered your Employee ID ({code_u}).\nUse Register Employee in Clock-In with verification code: {raw_otp} (valid for {TOKEN_EXPIRY_MINUTES} minutes).",
            kind="registration_verify", token_id=token_id, raw_secret_for_dev_outbox=raw_otp,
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

    await db.auth_tokens.update_many({"user_id": emp_id, "kind": "registration_verify", "used": False}, {"$set": {"used": True}})
    raw_otp = f"{secrets.randbelow(1000000):06d}"
    token_id = new_id()
    await db.auth_tokens.insert_one({
        "id": token_id, "org_id": oid, "user_id": emp_id, "employee_code": emp["employee_code"],
        "kind": "registration_verify", "token_hash": _hash_token(raw_otp), "used": False,
        "expires_at": (now_utc() + timedelta(minutes=TOKEN_EXPIRY_MINUTES)).isoformat(),
        "created_at": now_utc().isoformat(),
    })
    await _dispatch_institutional_email(
        oid=oid, user_id=emp_id, to_email=emp["email"],
        subject="Clock-In Account Activation Invitation (Resent)",
        body_text=f"Hello {emp['name']},\n\nYour HR administrator resent your Clock-In verification code: {raw_otp} (valid for {TOKEN_EXPIRY_MINUTES} minutes).",
        kind="registration_verify", token_id=token_id, raw_secret_for_dev_outbox=raw_otp,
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

    await db.auth_tokens.update_many({"user_id": emp_id, "kind": "password_reset", "used": False}, {"$set": {"used": True}})
    raw_token = secrets.token_urlsafe(32)
    token_id = new_id()
    now = now_utc()
    expires_dt = now + timedelta(minutes=TOKEN_EXPIRY_MINUTES)
    await db.auth_tokens.insert_one({
        "id": token_id, "org_id": oid, "user_id": emp_id, "employee_code": emp["employee_code"],
        "kind": "password_reset", "token_hash": _hash_token(raw_token), "used": False,
        "expires_at": expires_dt.isoformat(),
        "expires_at_dt": expires_dt,
        "created_at": now.isoformat(),
    })
    app_url = (os.environ.get("PUBLIC_APP_URL") or "https://clock-in-a4d85.web.app").rstrip("/")
    reset_link = f"{app_url}/reset-password?token={raw_token}"
    await _dispatch_institutional_email(
        oid=oid, user_id=emp_id, to_email=emp["email"],
        subject="Clock-In Password Reset Initiated by HR",
        body_text=f"Hello {emp['name']},\n\nYour HR administrator initiated a password reset for your Clock-In account.\nUse this single-use link within {TOKEN_EXPIRY_MINUTES} minutes:\n{reset_link}",
        kind="password_reset", token_id=token_id, raw_secret_for_dev_outbox=raw_token,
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
