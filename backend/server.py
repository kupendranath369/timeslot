import asyncio
import logging
import math
import os
import random
import uuid
from contextlib import suppress
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any, List, Literal, Optional
from zoneinfo import ZoneInfo

import bcrypt
import jwt
import requests
from dotenv import load_dotenv
from fastapi import APIRouter, Depends, FastAPI, File, HTTPException, Query, Request, UploadFile
from fastapi.responses import JSONResponse, Response
from motor.motor_asyncio import AsyncIOMotorClient
from pydantic import BaseModel, EmailStr, Field
from pymongo import ASCENDING, DESCENDING, IndexModel, ReturnDocument
from pymongo.errors import DuplicateKeyError
from starlette.concurrency import run_in_threadpool
from starlette.middleware.cors import CORSMiddleware

from core import (
    APP_NAME,
    DEFAULT_ATTENDANCE_METHODS,
    DEFAULT_ATTENDANCE_POLICY,
    DEFAULT_ORG_ID,
    IS_PROD,
    IST,
    JWT_ALG,
    JWT_SECRET,
    MIN_PASSWORD_LEN,
    NO_ID,
    TOKEN_DAYS,
    client,
    current_user,
    db,
    get_client_ip,
    hash_pw,
    hash_pw_async,
    haversine_m,
    logger,
    make_token,
    new_activation_code,
    new_id,
    now_ist,
    now_utc,
    org_filter,
    org_id_of,
    public_user,
    record_audit,
    release_org_employee_slot,
    require_roles,
    reserve_org_employee_slot,
    resolve_user_or_rt,
    today_ist,
    validate_jwt_secret_config,
    validate_new_password,
    verify_pw,
    verify_pw_async,
)
from routers import biometric_hw, employee_auth, employees_ext, organisations, phase_a_hrms, privacy_monitoring, role_dashboards, smart_attendance, stage3_institutional, stage3c_hr_payroll, stage3d_education, super_admin
from services.attendance_service import (
    DEFAULT_ATTENDANCE_CONFIG,
    count_working_days,
    enforce_attendance_channel,
    get_active_or_today_record,
    get_org_attendance_bundle,
    is_weekly_off_date,
    record_unified_punch,
)
from storage import (
    build_org_key,
    claim_internal_file_reference,
    classify_storage_delete_error,
    get_storage,
    is_definitive_db_write_failure,
    is_file_referenced_in_collections,
    read_bounded_upload,
    reconcile_file_deletion_state,
    release_internal_file_reference,
    validate_file_signature,
    validate_safe_key,
)

ROOT_DIR = Path(__file__).parent
load_dotenv(ROOT_DIR / ".env")

INDEXES: dict[str, list[IndexModel]] = {
    "organisations": [
        IndexModel([("id", ASCENDING)], name="id", unique=True),
        IndexModel([("joining_code", ASCENDING)], name="joining_code", unique=True),
        IndexModel([("official_email", ASCENDING)], name="official_email"),
        IndexModel([("status", ASCENDING), ("created_at", DESCENDING)], name="status_created_desc"),
    ],
    "users": [
        IndexModel([("email", ASCENDING)], name="email", unique=True),
        IndexModel([("id", ASCENDING)], name="id", unique=True),
        IndexModel([("org_id", ASCENDING), ("employee_code", ASCENDING)], name="org_employee_code_unique", unique=True, partialFilterExpression={"org_id": {"$type": "string"}}),
        IndexModel([("employee_code", ASCENDING)], name="employee_code_lookup"),
        IndexModel([("org_id", ASCENDING), ("active", ASCENDING), ("role", ASCENDING)], name="org_active_role"),
        IndexModel([("org_id", ASCENDING), ("department", ASCENDING), ("active", ASCENDING)], name="org_dept_active"),
        IndexModel([("org_id", ASCENDING), ("manager_id", ASCENDING), ("active", ASCENDING)], name="org_mgr_active"),
        IndexModel([("google_email", ASCENDING)], name="google_email"),
    ],
    "attendance": [
        IndexModel([("user_id", ASCENDING), ("date", ASCENDING)], name="user_date", unique=True),
        IndexModel([("org_id", ASCENDING), ("id", ASCENDING)], name="org_id_lookup"),
        IndexModel([("org_id", ASCENDING), ("date", ASCENDING)], name="org_date"),
        IndexModel([("date", ASCENDING)], name="date_global_lookup"),
        IndexModel([("org_id", ASCENDING), ("user_id", ASCENDING), ("punch_out", ASCENDING), ("date", DESCENDING)], name="org_user_open_date"),
        IndexModel(
            [("org_id", ASCENDING), ("user_id", ASCENDING), ("last_request_id", ASCENDING)],
            name="org_user_last_req",
            partialFilterExpression={"last_request_id": {"$type": "string"}},
        ),
        IndexModel(
            [("punch_out", ASCENDING), ("missed_checkout_processed_at", ASCENDING), ("org_id", ASCENDING), ("_id", ASCENDING)],
            name="missed_checkout_open_partial",
            partialFilterExpression={"punch_out": None},
        ),
        IndexModel(
            [("org_id", ASCENDING), ("missed_checkout", ASCENDING), ("missed_checkout_notification_sent", ASCENDING), ("_id", ASCENDING)],
            name="missed_checkout_notif_recovery_partial",
            partialFilterExpression={"missed_checkout": True, "missed_checkout_notification_sent": False},
        ),
    ],
    "leaves": [
        IndexModel([("org_id", ASCENDING), ("id", ASCENDING)], name="org_id_lookup"),
        IndexModel([("org_id", ASCENDING), ("user_id", ASCENDING), ("created_at", DESCENDING)], name="org_user_created"),
        IndexModel([("org_id", ASCENDING), ("status", ASCENDING), ("created_at", DESCENDING)], name="org_status_created_desc"),
        IndexModel([("org_id", ASCENDING), ("department", ASCENDING), ("status", ASCENDING)], name="org_dept_status"),
        IndexModel([("org_id", ASCENDING), ("user_id", ASCENDING), ("status", ASCENDING), ("from_date", ASCENDING), ("to_date", ASCENDING)], name="org_user_status_dates"),
        IndexModel([("approver_id", ASCENDING), ("status", ASCENDING)], name="approver_status"),
    ],
    "regularizations": [
        IndexModel([("org_id", ASCENDING), ("id", ASCENDING)], name="org_id_lookup"),
        IndexModel([("org_id", ASCENDING), ("user_id", ASCENDING), ("created_at", DESCENDING)], name="org_user_created"),
        IndexModel([("org_id", ASCENDING), ("status", ASCENDING), ("created_at", DESCENDING)], name="org_status_created_desc"),
        IndexModel([("approver_id", ASCENDING), ("status", ASCENDING)], name="approver_status"),
    ],
    "claims": [
        IndexModel([("org_id", ASCENDING), ("id", ASCENDING)], name="org_id_lookup"),
        IndexModel([("org_id", ASCENDING), ("user_id", ASCENDING), ("created_at", DESCENDING)], name="org_user_created"),
        IndexModel([("org_id", ASCENDING), ("status", ASCENDING), ("created_at", DESCENDING)], name="org_status_created_desc"),
        IndexModel([("approver_id", ASCENDING), ("status", ASCENDING)], name="approver_status"),
    ],
    "payslips": [
        IndexModel([("user_id", ASCENDING), ("month", DESCENDING)], name="user_month", unique=True),
        IndexModel([("org_id", ASCENDING), ("month", DESCENDING)], name="org_month_desc"),
        IndexModel([("org_id", ASCENDING), ("id", ASCENDING)], name="org_id_lookup"),
    ],
    "announcements": [IndexModel([("org_id", ASCENDING), ("created_at", DESCENDING)], name="org_created_desc")],
    "auth_attempts": [
        IndexModel([("key", ASCENDING)], name="key", unique=True),
        IndexModel([("updated_at_dt", ASCENDING)], name="auth_attempts_ttl", expireAfterSeconds=86400),
    ],
    "auth_tokens": [
        IndexModel([("kind", ASCENDING), ("token_hash", ASCENDING)], name="kind_token_hash"),
        IndexModel([("user_id", ASCENDING), ("kind", ASCENDING), ("created_at", DESCENDING)], name="user_kind_created_desc"),
        IndexModel([("expires_at_dt", ASCENDING)], name="auth_tokens_ttl", expireAfterSeconds=0),
    ],
    "auth_otp_cooldowns": [
        IndexModel([("expires_at_dt", ASCENDING)], name="auth_otp_cooldowns_ttl", expireAfterSeconds=0),
    ],
    "auth_rate_limits": [
        IndexModel([("key", ASCENDING), ("at", DESCENDING)], name="key_at"),
        IndexModel([("created_at_dt", ASCENDING)], name="auth_rate_limits_ttl", expireAfterSeconds=3600),
    ],
    "api_rate_limits": [
        IndexModel([("key", ASCENDING), ("window", ASCENDING)], name="key_window_unique", unique=True),
        IndexModel([("expires_at_dt", ASCENDING)], name="api_rate_limits_ttl", expireAfterSeconds=0),
    ],
    "email_outbox": [
        IndexModel([("org_id", ASCENDING), ("created_at", DESCENDING)], name="org_created_desc"),
        IndexModel([("expires_at_dt", ASCENDING)], name="email_outbox_ttl", expireAfterSeconds=0),
    ],
    "holidays": [IndexModel([("org_id", ASCENDING), ("date", ASCENDING)], name="org_date"), IndexModel([("id", ASCENDING)], name="id", unique=True)],
    "geofences": [IndexModel([("org_id", ASCENDING), ("active", ASCENDING)], name="org_active")],
    "offline_attendance": [IndexModel([("org_id", ASCENDING), ("request_id", ASCENDING)], name="org_req", unique=True)],
    "face_profiles": [IndexModel([("org_id", ASCENDING), ("user_id", ASCENDING)], name="org_user", unique=True)],
    "face_verifications": [IndexModel([("org_id", ASCENDING), ("status", ASCENDING), ("created_at", DESCENDING)], name="org_status_created")],
    "punch_requests": [IndexModel([("org_id", ASCENDING), ("request_id", ASCENDING)], name="org_punch_req", unique=True)],
    "notifications": [
        IndexModel([("user_id", ASCENDING), ("created_at", DESCENDING)], name="user_created_desc"),
        IndexModel([("org_id", ASCENDING), ("user_id", ASCENDING), ("created_at", DESCENDING)], name="org_user_created_desc"),
        IndexModel([("org_id", ASCENDING), ("user_id", ASCENDING), ("read", ASCENDING)], name="org_user_read"),
        IndexModel(
            [("org_id", ASCENDING), ("dedup_key", ASCENDING)],
            name="notif_dedup_unique",
            unique=True,
            partialFilterExpression={"dedup_key": {"$type": "string"}},
        ),
    ],
    "audit_logs": [
        IndexModel([("id", ASCENDING)], name="audit_id_unique", unique=True, sparse=True),
        IndexModel([("org_id", ASCENDING), ("created_at", DESCENDING)], name="org_created_desc"),
        IndexModel([("org_id", ASCENDING), ("at", DESCENDING)], name="org_at_desc"),
        IndexModel([("created_at", DESCENDING)], name="created_at_desc"),
        IndexModel([("org_id", ASCENDING), ("entity_type", ASCENDING), ("entity_id", ASCENDING)], name="org_entity_lookup"),
    ],
    "rosters": [
        IndexModel([("org_id", ASCENDING), ("id", ASCENDING)], name="org_roster_id", unique=True, sparse=True),
        IndexModel([("org_id", ASCENDING), ("scope", ASCENDING), ("user_id", ASCENDING), ("effective_from", DESCENDING)], name="org_scope_user_eff"),
        IndexModel([("org_id", ASCENDING), ("scope", ASCENDING), ("user_id", ASCENDING), ("status", ASCENDING), ("effective_from", DESCENDING)], name="org_scope_user_status_eff"),
        IndexModel([("org_id", ASCENDING), ("scope", ASCENDING), ("designation_key", ASCENDING), ("status", ASCENDING), ("effective_from", DESCENDING)], name="org_scope_desig_status_eff"),
        IndexModel([("org_id", ASCENDING), ("scope", ASCENDING), ("department_id", ASCENDING), ("status", ASCENDING), ("effective_from", DESCENDING)], name="org_scope_dept_status_eff"),
        IndexModel([("org_id", ASCENDING), ("shift_id", ASCENDING), ("status", ASCENDING)], name="org_shift_status"),
        IndexModel([("org_id", ASCENDING), ("scope", ASCENDING), ("effective_from", DESCENDING)], name="org_scope_eff"),
    ],
    "roster_locks": [
        IndexModel([("expires_at", ASCENDING)], name="roster_locks_ttl", expireAfterSeconds=0),
    ],
    "shift_history": [
        IndexModel([("org_id", ASCENDING), ("shift_id", ASCENDING), ("at", DESCENDING)], name="org_shift_hist_at"),
        IndexModel([("org_id", ASCENDING), ("at", DESCENDING)], name="org_shift_hist_recent"),
    ],
    "policy_history": [IndexModel([("org_id", ASCENDING), ("at", DESCENDING)], name="org_at_desc")],
    "designations": [IndexModel([("org_id", ASCENDING), ("name", ASCENDING)], name="org_name")],
    "departments": [IndexModel([("org_id", ASCENDING), ("name", ASCENDING)], name="org_name")],
    "offices": [IndexModel([("org_id", ASCENDING), ("id", ASCENDING)], name="org_office_id")],
    "shifts": [
        IndexModel([("org_id", ASCENDING), ("id", ASCENDING)], name="org_shift_id", unique=True, sparse=True),
        IndexModel([("org_id", ASCENDING), ("active", ASCENDING), ("is_default", ASCENDING)], name="org_active_default"),
        IndexModel([("org_id", ASCENDING), ("name", ASCENDING)], name="org_name"),
        IndexModel([("org_id", ASCENDING), ("name_lower", ASCENDING), ("active", ASCENDING)], name="org_name_lower_active"),
    ],
    "settings": [IndexModel([("org_id", ASCENDING), ("id", ASCENDING)], name="org_setting_id")],
    "files": [IndexModel([("storage_path", ASCENDING)], name="storage_path", unique=True), IndexModel([("org_id", ASCENDING), ("owner_id", ASCENDING)], name="org_owner")],
    "privacy_purge_locks": [IndexModel([("expires_at", ASCENDING)], name="expires_at")],
    "biometric_devices": [IndexModel([("org_id", ASCENDING), ("id", ASCENDING)], name="org_dev_id", unique=True)],
    "biometric_mappings": [IndexModel([("org_id", ASCENDING), ("device_id", ASCENDING), ("device_employee_code", ASCENDING)], name="org_dev_emp", unique=True)],
    "biometric_sync_logs": [IndexModel([("org_id", ASCENDING), ("created_at", DESCENDING)], name="org_bio_sync_desc")],
    "biometric_alerts": [IndexModel([("org_id", ASCENDING), ("resolved", ASCENDING), ("created_at", DESCENDING)], name="org_bio_alerts")],
    "biometric_unmapped_events": [IndexModel([("org_id", ASCENDING), ("device_id", ASCENDING), ("event_id", ASCENDING)], name="org_bio_unmapped", unique=True)],
    "biometric_import_batches": [IndexModel([("org_id", ASCENDING), ("created_at", DESCENDING)], name="org_bio_imports")],
    "salary_structures": [IndexModel([("org_id", ASCENDING), ("user_id", ASCENDING)], name="org_sal_user", unique=True)],
    "salary_revisions": [IndexModel([("org_id", ASCENDING), ("user_id", ASCENDING), ("created_at", DESCENDING)], name="org_sal_rev")],
    "payroll_runs": [IndexModel([("org_id", ASCENDING), ("month", ASCENDING)], name="org_payroll_month", unique=True)],
    "payroll_adjustments": [IndexModel([("org_id", ASCENDING), ("run_id", ASCENDING)], name="org_payroll_adj")],
    "leave_accrual_runs": [IndexModel([("org_id", ASCENDING), ("month", ASCENDING)], name="org_leave_accrual", unique=True)],
    "edu_timetables": [IndexModel([("org_id", ASCENDING), ("academic_year", ASCENDING), ("semester", ASCENDING), ("day_of_week", ASCENDING)], name="org_edu_tt")],
    "edu_substitutions": [IndexModel([("org_id", ASCENDING), ("target_date", DESCENDING)], name="org_edu_sub")],
    "edu_on_duty": [IndexModel([("org_id", ASCENDING), ("user_id", ASCENDING), ("created_at", DESCENDING)], name="org_edu_od")],
    "edu_exam_duties": [IndexModel([("org_id", ASCENDING), ("faculty_id", ASCENDING), ("exam_date", ASCENDING), ("session", ASCENDING)], name="org_edu_exam")],
    "edu_calendar": [IndexModel([("org_id", ASCENDING), ("from_date", ASCENDING)], name="org_edu_cal")],
    "academic_timetables": [IndexModel([("org_id", ASCENDING), ("department", ASCENDING), ("day_of_week", ASCENDING)], name="org_dept_day")],
    "extended_requests": [IndexModel([("org_id", ASCENDING), ("user_id", ASCENDING), ("created_at", DESCENDING)], name="org_ext_req")],
    "assets": [IndexModel([("org_id", ASCENDING), ("status", ASCENDING)], name="org_asset_status"), IndexModel([("org_id", ASCENDING), ("assigned_to", ASCENDING)], name="org_asset_assignee")],
    "asset_history": [IndexModel([("org_id", ASCENDING), ("asset_id", ASCENDING), ("created_at", DESCENDING)], name="org_asset_hist")],
    "helpdesk_tickets": [IndexModel([("org_id", ASCENDING), ("status", ASCENDING), ("created_at", DESCENDING)], name="org_hd_status"), IndexModel([("org_id", ASCENDING), ("user_id", ASCENDING)], name="org_hd_user")],
    "tasks": [IndexModel([("org_id", ASCENDING), ("assignee_id", ASCENDING), ("status", ASCENDING)], name="org_task_assignee")],
    "support_tickets": [IndexModel([("org_id", ASCENDING), ("status", ASCENDING), ("created_at", DESCENDING)], name="org_support_status")],
    "profile_change_requests": [IndexModel([("org_id", ASCENDING), ("status", ASCENDING), ("created_at", DESCENDING)], name="org_pcr_status")],
    "employee_documents": [IndexModel([("org_id", ASCENDING), ("user_id", ASCENDING), ("created_at", DESCENDING)], name="org_emp_doc")],
    "invites": [IndexModel([("org_id", ASCENDING), ("email", ASCENDING)], name="org_invite_email")],
    "hr_invitations": [
        IndexModel([("id", ASCENDING)], name="id", unique=True),
        IndexModel([("token_hash", ASCENDING)], name="token_hash", unique=True),
        IndexModel([("org_id", ASCENDING), ("status", ASCENDING), ("created_at", DESCENDING)], name="org_status_created"),
        IndexModel([("expires_at_dt", ASCENDING)], name="hr_invitations_ttl", expireAfterSeconds=0),
        IndexModel([("status", ASCENDING), ("expires_at", ASCENDING)], name="status_expires_at"),
    ],
    # Stage 5F.2E.10B & 10C: Overtime approvals & Compensatory Leave ledger
    "overtime_approvals": [
        IndexModel([("org_id", ASCENDING), ("attendance_id", ASCENDING)], name="org_ot_appr_att_unique", unique=True),
        IndexModel([("org_id", ASCENDING), ("decided_at", DESCENDING)], name="org_ot_appr_decided"),
        IndexModel([("org_id", ASCENDING), ("user_id", ASCENDING), ("date", DESCENDING)], name="org_ot_appr_user_date"),
    ],
    "comp_off_credits": [
        IndexModel([("org_id", ASCENDING), ("source_attendance_id", ASCENDING)], name="org_comp_off_src_att_unique", unique=True),
        IndexModel([("org_id", ASCENDING), ("user_id", ASCENDING), ("expiry_date", ASCENDING)], name="org_comp_off_user_expiry"),
        IndexModel([("org_id", ASCENDING), ("status", ASCENDING), ("expiry_date", ASCENDING)], name="org_comp_off_status_expiry"),
    ],
    "comp_off_transactions": [
        IndexModel([("org_id", ASCENDING), ("user_id", ASCENDING), ("created_at", DESCENDING)], name="org_comp_off_tx_user_at"),
        IndexModel([("org_id", ASCENDING), ("credit_id", ASCENDING), ("created_at", DESCENDING)], name="org_comp_off_tx_credit_at"),
        IndexModel([("org_id", ASCENDING), ("leave_id", ASCENDING)], name="org_comp_off_tx_leave"),
    ],
}


async def ensure_pending_regularization_unique_index() -> bool:
    """
    Non-destructive pre-audit before creating the unique partial index on
    regularizations(org_id, user_id, date) where status='pending'.
    Never deletes existing duplicate documents; skips index creation and logs a
    warning if duplicates already exist so HR/ops can reconcile them safely.
    """
    try:
        dups = await db.regularizations.aggregate([
            {"$match": {"status": "pending"}},
            {"$group": {"_id": {"org_id": "$org_id", "user_id": "$user_id", "date": "$date"}, "count": {"$sum": 1}}},
            {"$match": {"count": {"$gt": 1}}},
            {"$limit": 20},
        ]).to_list(20)
        if dups:
            logger.warning(
                "Skipping reg_pending_org_user_date_unique creation: %d duplicate pending regularization group(s) exist (non-destructive audit; manual cleanup required)",
                len(dups),
            )
            return False
        await db.regularizations.create_indexes([
            IndexModel(
                [("org_id", ASCENDING), ("user_id", ASCENDING), ("date", ASCENDING)],
                name="reg_pending_org_user_date_unique",
                unique=True,
                partialFilterExpression={"status": "pending"},
            )
        ])
        return True
    except Exception as exc:
        logger.error("ensure_pending_regularization_unique_index: %s", exc)
        return False


async def ensure_indexes() -> None:
    async def _ensure_coll(collection: str, models: list[IndexModel]) -> None:
        try:
            await db[collection].create_indexes(models)
        except Exception:
            for model in models:
                try:
                    await db[collection].create_indexes([model])
                except Exception as exc:
                    logger.error("ensure_indexes(%s.%s): %s", collection, model.document["name"], exc)

    items = list(INDEXES.items())
    batch_size = 8
    for i in range(0, len(items), batch_size):
        await asyncio.gather(*(_ensure_coll(c, m) for c, m in items[i:i + batch_size]))
    await ensure_pending_regularization_unique_index()


from utils.sentry_config import capture_exception_safe, init_sentry

init_sentry()

app = FastAPI(
    docs_url=None if IS_PROD else "/docs",
    redoc_url=None if IS_PROD else "/redoc",
    openapi_url=None if IS_PROD else "/openapi.json",
)


@app.exception_handler(Exception)
async def global_exception_handler(request: Request, exc: Exception):
    req_id = uuid.uuid4().hex[:12]
    logger.exception("Unhandled error req_id=%s method=%s path=%s", req_id, request.method, request.url.path)
    from utils.monitoring import record_system_error
    record_system_error(request.url.path, 500, type(exc).__name__, request_id=req_id)
    capture_exception_safe(exc, request_id=req_id)
    headers: dict[str, str] = {}
    origin = request.headers.get("origin")
    if origin and origin in _cors_origins:
        headers["Access-Control-Allow-Origin"] = origin
        headers["Vary"] = "Origin"
    return JSONResponse(
        status_code=500,
        content={"detail": "Internal server error", "request_id": req_id},
        headers=headers,
    )


async def _health_payload():
    try:
        await db.command("ping")
        return {"status": "ok", "database": "connected", "env": "production" if IS_PROD else "non_production"}
    except Exception:
        logger.error("Health check failed: database unreachable")
        return JSONResponse(status_code=503, content={"status": "degraded", "database": "unreachable"})


@app.get("/health", include_in_schema=False)
@app.head("/health", include_in_schema=False)
@app.get("/api/health", include_in_schema=False)
@app.head("/api/health", include_in_schema=False)
async def health():
    return await _health_payload()


api = APIRouter(prefix="/api")

# ---------------------------------------------------------------- helpers

NO_ID = {"_id": 0}


def now_utc() -> datetime:
    return datetime.now(timezone.utc)


def now_ist() -> datetime:
    return datetime.now(IST)


def today_ist() -> date:
    return now_ist().date()


def new_id() -> str:
    return str(uuid.uuid4())


# hash_pw / verify_pw / hash_pw_async / verify_pw_async are imported from core.py


# make_token and public_user are imported from core.py (single source of truth with token_version & roles)


def haversine_m(lat1, lng1, lat2, lng2) -> float:
    r = 6371000
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp, dl = math.radians(lat2 - lat1), math.radians(lng2 - lng1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * r * math.asin(math.sqrt(a))


HOLIDAYS = {
    "2026-01-26": "Republic Day", "2026-03-04": "Holi", "2026-05-01": "Labour Day", "2026-08-15": "Independence Day",
    "2026-10-02": "Gandhi Jayanti", "2026-10-20": "Dussehra", "2026-11-09": "Diwali", "2026-12-25": "Christmas",
    "2027-01-26": "Republic Day",
}


def is_off_day(d: date, hol: Optional[dict] = None, policy: Optional[dict] = None) -> bool:
    return is_weekly_off_date(d, policy) or d.isoformat() in (HOLIDAYS if hol is None else hol)


def business_days(start: date, end: date, hol: Optional[dict] = None, policy: Optional[dict] = None) -> float:
    n, d = 0, start
    while d <= end:
        if not is_off_day(d, hol, policy):
            n += 1
        d += timedelta(days=1)
    return float(n)


def parse_date(s: str) -> date:
    try:
        return date.fromisoformat(s)
    except ValueError:
        raise HTTPException(400, "Invalid date, use YYYY-MM-DD")


def month_label(m: str) -> str:
    return datetime.strptime(m, "%Y-%m").strftime("%B %Y")


def compute_payslip(user: dict, month: str, published: bool = True) -> dict:
    gross = float(user.get("monthly_gross", 50000))
    basic = round(gross * 0.40)
    hra = round(basic * 0.50)
    special = round(gross - basic - hra)
    pf = round(min(basic, 15000) * 0.12)
    pt = 200
    annual = gross * 12
    tds = round(max(0, (annual - 75000 - 1200000)) * 0.15 / 12) if annual > 1275000 else 0
    deductions = pf + pt + tds
    y, m = map(int, month.split("-"))
    days_in_month = (date(y + (m // 12), (m % 12) + 1, 1) - timedelta(days=1)).day
    from utils.pii_crypto import mask_bank_details, mask_pan, mask_uan
    masked_bank = mask_bank_details(user.get("bank_details"))
    bank_label = (
        f"{masked_bank.get('bank_name', 'Bank')} {masked_bank.get('account_number', '')}".strip()
        if masked_bank.get("account_number")
        else user.get("bank") or "Not Provided"
    )
    return {
        "id": new_id(), "user_id": user["id"], "month": month, "month_label": month_label(month),
        "employee_name": user["name"], "employee_code": user["employee_code"], "designation": user["designation"],
        "department": user["department"], "pan": mask_pan(user.get("pan")) or "Not Provided", "uan": mask_uan(user.get("uan")) or "Not Provided",
        "bank": bank_label, "paid_days": days_in_month, "total_days": days_in_month,
        "earnings": [{"label": "Basic", "amount": basic}, {"label": "HRA", "amount": hra}, {"label": "Special Allowance", "amount": special}],
        "deductions": [{"label": "Provident Fund (PF)", "amount": pf}, {"label": "Professional Tax", "amount": pt}] + ([{"label": "Income Tax (TDS)", "amount": tds}] if tds else []),
        "gross": basic + hra + special, "total_deductions": deductions, "net_pay": basic + hra + special - deductions,
        "published": published, "created_at": now_utc().isoformat(),
    }


# ---------------------------------------------------------------- auth deps (imported from core)


async def approver_for(user: dict) -> str:
    if user.get("manager_id"):
        return user["manager_id"]
    hr = await db.users.find_one(org_filter(user, {"role": {"$in": ["hr_admin", "org_admin"]}}), NO_ID)
    return hr["id"] if hr else user["id"]


async def user_names(ids: list[str], org_id: Optional[str] = None) -> dict:
    q: dict = {"id": {"$in": list(set(ids))}}
    if org_id:
        q["org_id"] = org_id
    docs = await db.users.find(q, {"_id": 0, "id": 1, "name": 1, "designation": 1}).to_list(500)
    return {d["id"]: d for d in docs}


async def holiday_map(office_id: Optional[str], org_id: Optional[str] = None) -> dict:
    """Campus-aware holiday lookup supporting both office_ids (array) and office_id (scalar)."""
    q: dict = {}
    if org_id:
        q["org_id"] = org_id
    docs = await db.holidays.find(q, NO_ID).to_list(500)
    out: dict[str, str] = {}
    for d in docs:
        h_oids = d.get("office_ids") or []
        h_oid = d.get("office_id")
        if (not h_oids and not h_oid) or (office_id and (office_id in h_oids or office_id == h_oid)):
            out[d["date"]] = d["name"]
    return out


# ---------------------------------------------------------------- models


class LoginIn(BaseModel):
    email: str = Field(..., min_length=2, max_length=120)  # Employee ID (primary) or work email
    password: str
    org_code: Optional[str] = Field(default=None, max_length=40)


class ActivateIn(BaseModel):
    employee_code: str = Field(..., min_length=3, max_length=20)
    email: EmailStr
    activation_code: str = Field(..., min_length=6, max_length=6)
    password: str = Field(..., min_length=MIN_PASSWORD_LEN, max_length=128)
    org_code: Optional[str] = Field(default=None, max_length=40)


class ChangePasswordIn(BaseModel):
    current_password: str = Field(..., min_length=1, max_length=128)
    new_password: str = Field(..., min_length=MIN_PASSWORD_LEN, max_length=128)
    confirm_password: str = Field(..., min_length=MIN_PASSWORD_LEN, max_length=128)


class GoogleSessionIn(BaseModel):
    session_id: str = Field(..., min_length=4)


class PunchIn(BaseModel):
    action: Literal["auto", "in", "out"] = "auto"
    wfh: bool = False
    lat: Optional[float] = None
    lng: Optional[float] = None
    force_out: bool = False
    request_id: Optional[str] = None
    accuracy_m: Optional[float] = None
    is_mocked: bool = False
    source: Literal["mobile", "web"] = "mobile"


class RegularizeIn(BaseModel):
    date: str
    kind: Literal[
        "missed_punch",
        "time_correction",
        "missed_check_in",
        "missed_check_out",
        "incorrect_attendance",
        "incorrect_working_hours",
        "gps_failure",
        "network_failure",
        "face_verification_failure",
        "official_external_duty",
    ] = "missed_check_in"
    punch_in: str = Field(..., pattern=r"^\d{2}:\d{2}$")
    punch_out: str = Field(..., pattern=r"^\d{2}:\d{2}$")
    reason: str = Field(..., min_length=3, max_length=500)
    supporting_doc_path: Optional[str] = None


class LeaveIn(BaseModel):
    leave_type: Literal["casual", "sick", "earned"]
    from_date: str
    to_date: str
    half_day: bool = False
    reason: str = Field(..., min_length=3, max_length=500)


class ClaimIn(BaseModel):
    category: Literal["Travel", "Food", "Internet", "Medical"]
    amount: float = Field(..., gt=0, le=500000)
    date: str
    description: str = Field("", max_length=300)
    receipt_path: Optional[str] = None


class DecisionIn(BaseModel):
    action: Literal["approve", "reject"]
    comment: str = Field("", max_length=300)


class AnnouncementIn(BaseModel):
    title: str = Field(..., min_length=3, max_length=120)
    body: str = Field(..., min_length=3, max_length=1000)
    tag: str = Field("General", max_length=30)
    attachment_url: Optional[str] = Field(None, max_length=500)


class EmployeeIn(BaseModel):
    name: str = Field(..., min_length=2)
    email: EmailStr
    role: Literal["employee", "manager", "hr_admin"] = "employee"
    designation: str = "Associate"
    department: str = "Engineering"
    manager_id: Optional[str] = None
    office_id: str = "blr"
    monthly_gross: float = Field(50000, gt=0)
    google_email: Optional[EmailStr] = None


class EmployeeUpdate(BaseModel):
    role: Optional[Literal["employee", "manager", "hr_admin"]] = None
    designation: Optional[str] = None
    department: Optional[str] = None
    manager_id: Optional[str] = None
    office_id: Optional[str] = None
    monthly_gross: Optional[float] = None
    active: Optional[bool] = None
    google_email: Optional[str] = None  # "" clears it


class OfficeUpdate(BaseModel):
    name: Optional[str] = None
    lat: float = Field(..., ge=-90, le=90)
    lng: float = Field(..., ge=-180, le=180)
    radius_m: int = Field(..., ge=50, le=10000)


class ShiftUpdate(BaseModel):
    shift_start: str = Field(..., pattern=r"^\d{2}:\d{2}$")
    shift_end: str = Field(..., pattern=r"^\d{2}:\d{2}$")
    grace_minutes: int = Field(15, ge=0, le=120)


class HolidayIn(BaseModel):
    date: str = Field(..., pattern=r"^\d{4}-\d{2}-\d{2}$")
    name: str = Field(..., min_length=2, max_length=60)
    office_ids: List[str] = []  # empty = all offices


class PayrollIn(BaseModel):
    month: str = Field(..., pattern=r"^\d{4}-\d{2}$")
    publish: bool = True


# ---------------------------------------------------------------- settings


async def get_settings(org_id: Optional[str] = None) -> dict:
    if org_id:
        s = await db.settings.find_one({"id": f"shift:{org_id}", "org_id": org_id}, NO_ID)
        if s:
            return s
        s = await db.settings.find_one({"id": "shift", "org_id": org_id}, NO_ID)
        if s:
            return s
    return {"id": f"shift:{org_id or 'default'}", "org_id": org_id, "shift_start": "09:30", "shift_end": "18:30", "grace_minutes": 15}


def hhmm_to_min(s: str) -> int:
    h, m = s.split(":")
    return int(h) * 60 + int(m)


def status_for(punch_in_ist: datetime, wfh: bool, settings: dict) -> str:
    if wfh:
        return "wfh"
    mins = punch_in_ist.hour * 60 + punch_in_ist.minute
    return "late" if mins > hhmm_to_min(settings["shift_start"]) + settings["grace_minutes"] else "present"


# ---------------------------------------------------------------- auth routes


@api.get("/auth/demo-accounts")
async def demo_accounts():
    # Disabled by default for security; never expose plaintext passwords in API responses
    if os.environ.get("ENABLE_DEMO_ACCOUNTS", "false").strip().lower() != "true":
        return []
    return []


MAX_ATTEMPTS = 5
LOCK_MINUTES = 15


async def check_lock(key: str):
    rec = await db.auth_attempts.find_one({"key": key}, NO_ID)
    if rec and rec.get("locked_until") and datetime.fromisoformat(rec["locked_until"]) > now_utc():
        raise HTTPException(429, f"Too many attempts. Try again in {LOCK_MINUTES} minutes.")


async def record_failure(key: str):
    rec = await db.auth_attempts.find_one({"key": key}, NO_ID) or {"count": 0}
    count = rec.get("count", 0) + 1
    now_dt = now_utc()
    upd = {"key": key, "count": count, "updated_at": now_dt.isoformat(), "updated_at_dt": now_dt}
    if count >= MAX_ATTEMPTS:
        upd.update({"count": 0, "locked_until": (now_dt + timedelta(minutes=LOCK_MINUTES)).isoformat()})
    await db.auth_attempts.update_one({"key": key}, {"$set": upd}, upsert=True)


async def clear_failures(key: str):
    await db.auth_attempts.delete_one({"key": key})


def new_activation_code() -> str:
    import secrets
    return f"{secrets.randbelow(1000000):06d}"


def _auth_response(user: dict) -> dict:
    token = make_token(user)
    return {"access_token": token, "session_token": token, "token_type": "bearer", "user": public_user(user)}


@api.post("/auth/login")
async def login(body: LoginIn):
    ident = body.email.strip()
    key = f"login:{ident.lower()}"
    await check_lock(key)
    if "@" in ident:
        user = await db.users.find_one({"email": ident.lower()}, NO_ID)
    else:
        code_u = ident.upper()
        if body.org_code and body.org_code.strip():
            oc = body.org_code.strip().upper()
            org_match = await db.organisations.find_one({"$or": [{"joining_code": oc}, {"code": oc}, {"slug": body.org_code.strip().lower()}]}, NO_ID)
            user = await db.users.find_one({"org_id": org_match["id"], "employee_code": code_u}, NO_ID) if org_match else None
        else:
            matches = await db.users.find({"employee_code": code_u}, NO_ID).to_list(10)
            if len(matches) > 1 and len({m.get("org_id") or DEFAULT_ORG_ID for m in matches}) > 1:
                raise HTTPException(409, {"message": "Multiple organisations match this Employee ID. Please enter your Organisation Code.", "require_org_code": True})
            user = matches[0] if matches else None
    if user and user.get("active", True) and not user.get("password_hash"):
        raise HTTPException(401, "Your account is pending registration. Tap 'Register Employee' to verify your institutional email and create a password.")
    if user and user.get("role") != "super_admin" and user.get("org_id"):
        org_doc = await db.organisations.find_one({"id": user["org_id"]}, {"_id": 0, "status": 1, "active": 1})
        if not org_doc or org_doc.get("status") != "active" or org_doc.get("active") is False:
            raise HTTPException(403, "Your organisation account is inactive. Please contact your HR administrator.")
    if user and str(user.get("account_status") or "").lower() in ("suspended", "deactivated"):
        raise HTTPException(403, "Your account is suspended or deactivated. Please contact your HR administrator.")
    if not user or not (await verify_pw_async(body.password, user.get("password_hash"))) or not user.get("active", True):
        await record_failure(key)
        raise HTTPException(401, "Incorrect Employee ID or password")
    await clear_failures(key)
    return _auth_response(user)


def _legacy_activation_enabled() -> bool:
    """
    Stage 5D.2: Disable legacy plaintext activation_code flow by default in production.
    Can be explicitly toggled via ALLOW_LEGACY_ACTIVATION during controlled transition.
    """
    raw = (os.environ.get("ALLOW_LEGACY_ACTIVATION") or "").strip().lower()
    if raw in ("true", "1", "yes"):
        return True
    if raw in ("false", "0", "no"):
        return False
    is_prod = (os.environ.get("APP_ENV") or "development").strip().lower() == "production" or IS_PROD
    return not is_prod


@api.post("/auth/activate")
async def activate(body: ActivateIn):
    if not _legacy_activation_enabled():
        raise HTTPException(
            410,
            "Legacy activation codes are disabled. Please use 'Register Employee' to verify your institutional email with a 6-digit code.",
        )
    code = body.employee_code.strip().upper()
    key = f"activate:{code}"
    await check_lock(key)
    user = None
    if body.org_code and body.org_code.strip():
        oc = body.org_code.strip().upper()
        org_match = await db.organisations.find_one(
            {"$or": [{"joining_code": oc}, {"code": oc}, {"slug": body.org_code.strip().lower()}]},
            NO_ID,
        )
        if org_match:
            user = await db.users.find_one({"org_id": org_match["id"], "employee_code": code}, NO_ID)
    else:
        matches = await db.users.find({"employee_code": code}, NO_ID).to_list(10)
        if len(matches) > 1 and len({m.get("org_id") or DEFAULT_ORG_ID for m in matches}) > 1:
            raise HTTPException(
                409,
                {
                    "message": "Multiple organisations match this Employee ID. Please enter your Organisation Code.",
                    "require_org_code": True,
                },
            )
        user = matches[0] if matches else None

    if user and user.get("password_hash"):
        raise HTTPException(400, "This account is already active. Sign in with your password or Google.")
    if (
        not user
        or not user.get("org_id")
        or user["email"].lower() != body.email.lower()
        or not user.get("active", True)
        or not user.get("activation_code")
        or user["activation_code"] != body.activation_code.strip()
    ):
        await record_failure(key)
        raise HTTPException(400, "Employee ID, work email or activation code doesn't match. Please check with HR.")

    org_doc = await db.organisations.find_one({"id": user["org_id"]}, {"_id": 0, "status": 1, "active": 1})
    if not org_doc or org_doc.get("status") != "active" or org_doc.get("active") is False:
        raise HTTPException(403, "Your organisation account is inactive. Please contact your HR administrator.")

    await clear_failures(key)
    now_iso = now_utc().isoformat()
    await db.users.update_one(
        {"id": user["id"], "org_id": user["org_id"]},
        {
            "$set": {
                "password_hash": await hash_pw_async(body.password),
                "account_status": "active",
                "auth_activated": True,
                "email_verified": True,
                "activated_at": now_iso,
            },
            "$inc": {"token_version": 1},
            "$unset": {"activation_code": ""},
        },
    )
    user = await db.users.find_one({"id": user["id"], "org_id": user["org_id"]}, NO_ID)
    await record_audit(user["org_id"], user["id"], "employee_activated", "user", user["id"])
    return _auth_response(user)


@api.post("/auth/logout")
async def logout_session(user: dict = Depends(current_user)):
    """Invalidate all active JWT and resource tokens for the authenticated user by incrementing token_version."""
    is_sa = user.get("role") == "super_admin" and not user.get("org_id")
    user_q = {"id": user["id"]} if is_sa else org_filter(user, {"id": user["id"]})
    oid = None if is_sa else org_id_of(user)
    await db.users.update_one(user_q, {"$inc": {"token_version": 1}})
    await record_audit(oid, user["id"], "user_logged_out", "user", user["id"])
    return {"ok": True, "message": "Signed out and all active sessions invalidated."}


@api.post("/auth/change-password")
async def change_password(body: ChangePasswordIn, user: dict = Depends(current_user)):
    """Rotate authenticated user's password and invalidate all prior sessions."""
    if body.new_password != body.confirm_password:
        raise HTTPException(400, "New password and confirm password do not match")
    if body.current_password == body.new_password:
        raise HTTPException(400, "New password must be different from your current password")
    is_sa = user.get("role") == "super_admin" and not user.get("org_id")
    user_q = {"id": user["id"]} if is_sa else org_filter(user, {"id": user["id"]})
    oid = None if is_sa else org_id_of(user)
    full_user = await db.users.find_one(user_q, NO_ID)
    if not full_user or not (await verify_pw_async(body.current_password, full_user.get("password_hash"))):
        raise HTTPException(401, "Current password is incorrect")
    now_iso = now_utc().isoformat()
    await db.users.update_one(
        user_q,
        {
            "$set": {
                "password_hash": await hash_pw_async(body.new_password),
                "must_change_password": False,
                "password_updated_at": now_iso,
            },
            "$inc": {"token_version": 1},
        },
    )
    updated = await db.users.find_one(user_q, NO_ID)
    await record_audit(oid, user["id"], "password_changed", "user", user["id"])
    return _auth_response(updated)


class GoogleIdTokenIn(BaseModel):
    id_token: str = Field(..., min_length=20)


@api.get("/auth/providers")
async def auth_providers():
    cid = (os.environ.get("GOOGLE_CLIENT_ID") or "").strip()
    return {"google_enabled": bool(cid), "google_client_id": cid or None}


@api.post("/auth/google")
async def google_id_token_login(body: GoogleIdTokenIn):
    cid = (os.environ.get("GOOGLE_CLIENT_ID") or "").strip()
    if not cid:
        raise HTTPException(501, "Google sign-in is disabled until GOOGLE_CLIENT_ID is configured.")
    try:
        r = await run_in_threadpool(
            requests.get,
            "https://oauth2.googleapis.com/tokeninfo",
            params={"id_token": body.id_token},
            timeout=10,
        )
    except Exception:
        raise HTTPException(502, "Unable to reach Google token verification service")
    if r.status_code != 200:
        raise HTTPException(401, "Invalid or expired Google ID token")
    info = r.json()
    if info.get("aud") != cid:
        raise HTTPException(401, "Google token audience mismatch")
    if str(info.get("email_verified", "")).lower() != "true":
        raise HTTPException(401, "Google account email is not verified")
    email = (info.get("email") or "").strip().lower()
    if not email:
        raise HTTPException(401, "Google token did not include an email address")
    user = await db.users.find_one({"$or": [{"email": email}, {"google_email": email}], "active": {"$ne": False}}, NO_ID)
    if not user:
        raise HTTPException(403, f"No active Clock-In account found for {email}. Please contact HR or register first.")
    return _auth_response(user)


@api.post("/auth/session")
async def google_session(body: GoogleSessionIn):
    # Legacy Emergent session endpoint removed; use POST /api/auth/google with independent GOOGLE_CLIENT_ID
    if not os.environ.get("GOOGLE_CLIENT_ID"):
        raise HTTPException(501, "Google sign-in is disabled until independent Google OAuth credentials are configured.")
    raise HTTPException(501, "Legacy Emergent session exchange is removed. Use POST /api/auth/google.")


@api.get("/auth/me")
async def me(user: dict = Depends(current_user)):
    return public_user(user)


# ---------------------------------------------------------------- dashboard


async def today_record(user_id: str, oid: Optional[str] = None, tz_name: str = "Asia/Kolkata") -> Optional[dict]:
    if oid:
        return await get_active_or_today_record(oid, user_id, tz_name)
    return await db.attendance.find_one({"user_id": user_id, "date": today_ist().isoformat()}, NO_ID)


@api.get("/dashboard/summary")
async def dashboard_summary(user: dict = Depends(current_user)):
    uid = user["id"]
    oid = org_id_of(user)
    org = await db.organisations.find_one(
        {"id": oid},
        {"_id": 0, "id": 1, "name": 1, "logo_url": 1, "logo_version": 1, "category": 1, "timezone": 1, "joining_code": 1, "attendance_config": 1, "attendance_methods": 1, "attendance_policy": 1, "education_mode": 1},
    )
    org_tz = (org or {}).get("timezone") or ((org or {}).get("attendance_policy") or {}).get("timezone") or "Asia/Kolkata"
    settings, office, rec, anns = await asyncio.gather(
        get_settings(oid),
        db.offices.find_one({"org_id": oid, "id": user.get("office_id", "blr")}, NO_ID),
        today_record(uid, oid, org_tz),
        db.announcements.find({"org_id": oid}, NO_ID).sort("created_at", -1).limit(3).to_list(3),
    )
    pending_leave_statuses = ["pending", "pending_hod", "pending_hr", "pending_principal"]
    my_pending = sum(await asyncio.gather(
        db.leaves.count_documents({"org_id": oid, "user_id": uid, "status": {"$in": pending_leave_statuses}}),
        db.regularizations.count_documents({"org_id": oid, "user_id": uid, "status": "pending"}),
        db.claims.count_documents({"org_id": oid, "user_id": uid, "status": "pending"}),
    ))
    approvals = 0
    role = user.get("role")
    if role in ("hod", "manager", "hr_admin", "org_admin", "principal"):
        if role in ("hod", "manager"):
            depts = user.get("authorized_departments") or [user.get("department", "General")]
            q_leave = {
                "org_id": oid,
                "user_id": {"$ne": uid},
                "department": {"$in": depts},
                "status": {"$in": ["pending_hod", "pending"]},
            }
            q_other = (
                {"org_id": oid, "status": "pending", "user_id": {"$ne": uid}, "approver_id": uid}
                if role == "manager"
                else {"org_id": oid, "status": "pending", "user_id": {"$ne": uid}}
            )
        elif role in ("hr_admin", "org_admin"):
            q_leave = {"org_id": oid, "user_id": {"$ne": uid}, "status": {"$in": ["pending_hr", "pending_hod", "pending"]}}
            q_other = {"org_id": oid, "status": "pending", "user_id": {"$ne": uid}}
        else:  # principal
            q_leave = {"org_id": oid, "user_id": {"$ne": uid}, "status": {"$in": pending_leave_statuses}}
            q_other = {"org_id": oid, "status": "pending", "user_id": {"$ne": uid}}
        approvals = sum(await asyncio.gather(
            db.leaves.count_documents(q_leave),
            db.regularizations.count_documents(q_other),
            db.claims.count_documents(q_other),
        ))
    latest = await db.payslips.find({"org_id": oid, "user_id": uid, "published": True}, {"_id": 0, "month_label": 1, "net_pay": 1, "id": 1}).sort("month", -1).limit(1).to_list(1)
    att_cfg = {**DEFAULT_ATTENDANCE_CONFIG, **((org or {}).get("attendance_config") or {})}
    return {
        "user": public_user(user), "organisation": org, "attendance_config": att_cfg, "server_time": now_utc().isoformat(), "settings": settings, "office": office,
        "today": rec, "leave_balance": user.get("leave_balance", {}), "my_pending": my_pending,
        "approvals_pending": approvals, "announcements": anns, "latest_payslip": latest[0] if latest else None,
    }


# ---------------------------------------------------------------- attendance


@api.post("/attendance/punch")
async def punch(body: PunchIn, user: dict = Depends(current_user)):
    """
    Backward-compatible attendance punch endpoint unified onto the authoritative
    attendance_service.record_unified_punch engine (Stage 4B.1 / Stage 5F.2A.1).
    Supports explicit action="in"|"out" while defaulting to "auto" for older clients.
    """
    oid = org_id_of(user)
    _, cfg, _, _ = await get_org_attendance_bundle(oid, user.get("office_id"))
    method = "wfh" if body.wfh else ("geofence" if cfg.get("geofence", True) else "gps")
    return await record_unified_punch(
        oid=oid,
        user=user,
        action=body.action,
        source=body.source,
        method=method,
        request_id=body.request_id,
        lat=body.lat,
        lng=body.lng,
        accuracy_m=body.accuracy_m,
        is_mocked=body.is_mocked,
        force_out=body.force_out,
    )


@api.get("/attendance/month")
async def attendance_month(month: str = Query(..., pattern=r"^\d{4}-\d{2}$"), user: dict = Depends(current_user)):
    y, m = map(int, month.split("-"))
    first = date(y, m, 1)
    last = date(y + (m // 12), (m % 12) + 1, 1) - timedelta(days=1)
    oid = org_id_of(user)
    recs = await db.attendance.find({"org_id": oid, "user_id": user["id"], "date": {"$gte": first.isoformat(), "$lte": last.isoformat()}}, NO_ID).to_list(40)
    by = {r["date"]: r for r in recs}
    offline_pending = await db.offline_attendance.find(
        {"org_id": oid, "user_id": user["id"], "status": "pending_verification", "date": {"$gte": first.isoformat(), "$lte": last.isoformat()}},
        NO_ID,
    ).to_list(40)
    offline_dates = {o["date"] for o in offline_pending}
    leaves = await db.leaves.find({"org_id": oid, "user_id": user["id"], "status": "approved", "short_leave": {"$ne": True}, "from_date": {"$lte": last.isoformat()}, "to_date": {"$gte": first.isoformat()}}, NO_ID).to_list(50)
    leave_days = set()
    for lv in leaves:
        d = date.fromisoformat(lv["from_date"])
        while d <= date.fromisoformat(lv["to_date"]):
            leave_days.add(d.isoformat())
            d += timedelta(days=1)
    today = today_ist()
    hol = await holiday_map(user.get("office_id"), oid)
    _, _, _, org_policy = await get_org_attendance_bundle(oid, user.get("office_id"))
    joined = user.get("joining_date") or "2000-01-01"
    days = []
    counts = {
        "present": 0, "late": 0, "wfh": 0, "absent": 0, "leave": 0,
        "holiday": 0, "weekly_off": 0, "half_day": 0, "on_duty": 0, "pending_verification": 0,
    }
    working_days = 0
    d = first
    while d <= last:
        k = d.isoformat()
        is_wknd = is_weekly_off_date(d, org_policy)
        is_hol = k in hol
        if not is_wknd and not is_hol and d <= today and k >= joined:
            working_days += 1
        if k in by:
            st = by[k].get("status", "present")
        elif k in offline_dates:
            st = "pending_verification"
        elif is_hol:
            st = "holiday"
        elif is_wknd:
            st = "weekly_off"
        elif k in leave_days:
            st = "leave"
        elif d < today and k >= joined:
            st = "absent"
        else:
            st = "none"
        if st in counts:
            counts[st] += 1
        days.append({"date": k, "status": st, "holiday": hol.get(k)})
        d += timedelta(days=1)
    from services.overtime_service import compute_record_overtime_breakdown, resolve_overtime_payout_mode
    ot_mode = resolve_overtime_payout_mode(org_policy)
    logs = []
    for r in sorted(recs, key=lambda x: x["date"], reverse=True):
        bd = compute_record_overtime_breakdown(r, ot_mode)
        logs.append({
            **r,
            "overtime_approval_status": bd["effective_status"],
            "overtime_approved_hours": float(bd["approved_hours"]),
            "overtime_payable_hours": float(bd["payable_hours"]),
            "overtime_payout_mode": ot_mode,
        })
    total_hours = round(sum(r.get("hours") or 0 for r in recs), 1)
    overtime_hours = round(sum(r.get("overtime_hours") or 0 for r in recs), 1)
    early_departures = sum(1 for r in recs if r.get("early_departure"))
    present_total = counts["present"] + counts["late"] + counts["wfh"] + counts["on_duty"] + counts["half_day"]
    pct = round((present_total / working_days) * 100, 1) if working_days else 0.0
    stats = {
        "total_working_days": working_days,
        "present_days": present_total,
        "absent_days": counts["absent"],
        "leave_days": counts["leave"],
        "late_arrivals": counts["late"],
        "early_departures": early_departures,
        "overtime_hours": overtime_hours,
        "total_working_hours": total_hours,
        "attendance_percentage": pct,
    }
    return {"month": month, "days": days, "logs": logs, "counts": counts, "total_hours": total_hours, "stats": stats}


@api.post("/attendance/regularize")
async def regularize(body: RegularizeIn, user: dict = Depends(current_user)):
    d = parse_date(body.date)
    oid = org_id_of(user)
    from services.attendance_service import get_org_tz
    _, _, _, org_policy = await get_org_attendance_bundle(oid, user.get("office_id"))
    tz = get_org_tz(org_policy.get("timezone"))
    now_srv = now_utc()
    today_org = now_srv.astimezone(tz).date()
    if d > today_org:
        raise HTTPException(400, "You can't regularize a future date")

    # Strict 24-hour HH:MM validation (00:00 - 23:59)
    try:
        ph_in, pm_in = [int(x) for x in body.punch_in.split(":")]
        ph_out, pm_out = [int(x) for x in body.punch_out.split(":")]
        if not (0 <= ph_in <= 23 and 0 <= pm_in <= 59 and 0 <= ph_out <= 23 and 0 <= pm_out <= 59):
            raise ValueError("out of range")
    except Exception:
        raise HTTPException(400, "Invalid time format; use 24-hour HH:MM (00:00–23:59)")

    original_rec = await db.attendance.find_one({"org_id": oid, "user_id": user["id"], "date": body.date}, NO_ID)
    shift_snap = (original_rec or {}).get("shift_snapshot") or {}
    allow_overnight = bool(shift_snap.get("is_overnight") or org_policy.get("allow_overnight_shifts", True))

    pin_local = datetime(d.year, d.month, d.day, ph_in, pm_in, tzinfo=tz)
    pout_local = datetime(d.year, d.month, d.day, ph_out, pm_out, tzinfo=tz)
    if pout_local <= pin_local:
        if allow_overnight:
            pout_local = pout_local + timedelta(days=1)
        else:
            raise HTTPException(400, "Punch-out must be after punch-in")

    dur_h = (pout_local - pin_local).total_seconds() / 3600.0
    if dur_h <= 0 or dur_h > 20.0:
        raise HTTPException(400, "Corrected shift duration must be between 1 minute and 20 hours; escalate longer spans to HR.")

    pout_utc = pout_local.astimezone(timezone.utc)
    if pout_utc > now_srv + timedelta(minutes=2):
        raise HTTPException(400, "Check-out time cannot be in the future")

    # Reject overlapping attendance sessions on adjacent/same days at submission time
    pin_utc = pin_local.astimezone(timezone.utc)
    adj_dates = [(d - timedelta(days=1)).isoformat(), d.isoformat(), (d + timedelta(days=1)).isoformat()]
    adj_recs = await db.attendance.find(
        {"org_id": oid, "user_id": user["id"], "date": {"$in": adj_dates}},
        NO_ID,
    ).to_list(20)
    for other in adj_recs:
        if original_rec and other.get("id") == original_rec.get("id"):
            continue
        o_in_raw = other.get("punch_in")
        if not o_in_raw:
            continue
        try:
            o_in = datetime.fromisoformat(str(o_in_raw).replace("Z", "+00:00"))
            if o_in.tzinfo is None:
                o_in = o_in.replace(tzinfo=timezone.utc)
            o_out_raw = other.get("punch_out")
            if o_out_raw:
                o_out = datetime.fromisoformat(str(o_out_raw).replace("Z", "+00:00"))
                if o_out.tzinfo is None:
                    o_out = o_out.replace(tzinfo=timezone.utc)
            else:
                o_out = o_in + timedelta(minutes=1)
            if pin_utc < o_out and pout_utc > o_in:
                raise HTTPException(409, f"Requested checkout overlaps with attendance record on {other.get('date')}")
        except HTTPException:
            raise
        except Exception:
            continue

    if await db.regularizations.find_one({"org_id": oid, "user_id": user["id"], "date": body.date, "status": "pending"}):
        raise HTTPException(400, "A request for this date is already pending")
    now_iso = now_srv.isoformat()
    doc = {
        "id": new_id(),
        "org_id": oid,
        "user_id": user["id"],
        **body.model_dump(),
        "status": "pending",
        "approver_id": await approver_for(user),
        "comment": "",
        "original_record": original_rec,
        "audit_history": [
            {
                "event": "submitted",
                "actor_id": user["id"],
                "actor_name": user["name"],
                "at": now_iso,
                "original_record": original_rec,
                "requested": {"punch_in": body.punch_in, "punch_out": body.punch_out, "kind": body.kind},
            }
        ],
        "created_at": now_iso,
    }
    try:
        await db.regularizations.insert_one(dict(doc))
    except DuplicateKeyError:
        raise HTTPException(400, "A pending regularization request already exists for this date.")
    await record_audit(oid, user["id"], "regularization_submitted", "regularization", doc["id"], before=original_rec, after=body.model_dump())
    return {k: v for k, v in doc.items() if k != "_id"}


@api.get("/attendance/regularizations")
async def my_regularizations(user: dict = Depends(current_user)):
    return await db.regularizations.find(org_filter(user, {"user_id": user["id"]}), NO_ID).sort("created_at", -1).to_list(100)


# ---------------------------------------------------------------- leaves


@api.post("/leaves")
async def apply_leave(body: LeaveIn, user: dict = Depends(current_user)):
    oid = org_id_of(user)
    f, t = parse_date(body.from_date), parse_date(body.to_date)
    if t < f:
        raise HTTPException(400, "End date must be on or after start date")
    if body.half_day and f != t:
        raise HTTPException(400, "Half-day leave must be for a single date")
    hol = await holiday_map(user.get("office_id"), oid)
    _, _, _, org_policy = await get_org_attendance_bundle(oid, user.get("office_id"))
    days = 0.5 if body.half_day else business_days(f, t, hol, org_policy)
    if body.half_day and is_off_day(f, hol, org_policy):
        days = 0
    if days <= 0:
        raise HTTPException(400, "Selected dates fall on weekends or holidays")
    overlap = await db.leaves.find_one({"org_id": oid, "user_id": user["id"], "status": {"$in": ["pending", "pending_hod", "pending_hr", "pending_principal", "approved"]}, "from_date": {"$lte": body.to_date}, "to_date": {"$gte": body.from_date}})
    if overlap:
        raise HTTPException(400, "You already have a leave request covering these dates")
    pend = await db.leaves.find({"org_id": oid, "user_id": user["id"], "status": {"$in": ["pending", "pending_hod", "pending_hr", "pending_principal"]}, "leave_type": body.leave_type}, {"_id": 0, "days": 1}).to_list(100)
    available = user.get("leave_balance", {}).get(body.leave_type, 0) - sum(p["days"] for p in pend)
    if days > available:
        raise HTTPException(400, f"Insufficient {body.leave_type} leave balance. Available: {available:g} day(s)")
    doc = {"id": new_id(), "org_id": oid, "user_id": user["id"], "department": user.get("department", "General"), **body.model_dump(), "days": days, "status": "pending", "approver_id": await approver_for(user),
           "comment": "", "created_at": now_utc().isoformat()}
    await db.leaves.insert_one(dict(doc))
    return {k: v for k, v in doc.items() if k != "_id"}


@api.get("/leaves")
async def my_leaves(user: dict = Depends(current_user)):
    oid = org_id_of(user)
    items = await db.leaves.find(org_filter(user, {"user_id": user["id"]}), NO_ID).sort("created_at", -1).to_list(200)
    pending_statuses = {"pending", "pending_hod", "pending_hr", "pending_principal"}
    stage_labels = {
        "pending": "Pending Approval",
        "pending_hod": "Pending HOD Approval",
        "pending_hr": "Pending HR Approval",
        "pending_principal": "Pending Principal Approval",
        "approved": "Approved",
        "rejected": "Rejected",
        "cancelled": "Cancelled",
    }
    # Resolve current approver display name by stage/department for pending items
    stage_approver_cache: dict[tuple[str, str], Optional[str]] = {}
    enriched = []
    pending_count = 0
    for item in items:
        st = str(item.get("status") or "").lower()
        is_pend = st in pending_statuses
        if is_pend:
            pending_count += 1
        cur_stage = item.get("current_stage") or (
            "hod" if st == "pending_hod" else "hr_admin" if st == "pending_hr" else "principal" if st == "pending_principal" else None
        )
        approver_name = None
        if is_pend and cur_stage:
            dept = item.get("department") or user.get("department") or "General"
            cache_key = (cur_stage, dept)
            if cache_key not in stage_approver_cache:
                if cur_stage == "hod":
                    aq = {
                        "org_id": oid,
                        "active": True,
                        "id": {"$ne": user["id"]},
                        "$and": [
                            {"$or": [{"role": {"$in": ["hod", "manager"]}}, {"roles": {"$in": ["hod", "manager"]}}]},
                            {"$or": [{"department": dept}, {"authorized_departments": dept}]},
                        ],
                    }
                elif cur_stage == "hr_admin":
                    aq = {"org_id": oid, "active": True, "id": {"$ne": user["id"]}, "$or": [{"role": {"$in": ["hr_admin", "org_admin"]}}, {"roles": {"$in": ["hr_admin", "org_admin"]}}]}
                else:
                    aq = {"org_id": oid, "active": True, "id": {"$ne": user["id"]}, "$or": [{"role": "principal"}, {"roles": "principal"}]}
                ap = await db.users.find_one(aq, {"_id": 0, "name": 1})
                stage_approver_cache[cache_key] = ap.get("name") if ap else None
            approver_name = stage_approver_cache[cache_key]
        enriched.append({
            **item,
            "is_pending": is_pend,
            "status_label": item.get("status_label") or stage_labels.get(st, st.capitalize()),
            "current_approver_name": approver_name,
        })
    pending_days_by_type: dict[str, float] = {}
    for item in items:
        st = str(item.get("status") or "").lower()
        if st in pending_statuses:
            lt = str(item.get("leave_type") or "casual")
            bucket = "casual" if lt in ("short_leave", "half_day") else lt
            pending_days_by_type[bucket] = round(pending_days_by_type.get(bucket, 0.0) + float(item.get("days") or 0), 2)
    raw_bal = dict(user.get("leave_balance") or {})
    available_balance = {
        k: max(0.0, round(float(v or 0) - pending_days_by_type.get(k, 0.0), 2))
        for k, v in raw_bal.items()
    }
    # Stage 5F.2E.10E.4C: Populate authoritative Comp-Off balance from comp_off_credits ledger
    from services.comp_off_service import get_employee_comp_off_summary
    co_sum = await get_employee_comp_off_summary(oid, user["id"])
    raw_bal["comp_off"] = round(float(co_sum.get("available_days", 0.0)) + float(co_sum.get("reserved_days", 0.0)), 1)
    available_balance["comp_off"] = round(float(co_sum.get("available_days", 0.0)), 1)
    return {
        "balance": raw_bal,
        "available_balance": available_balance,
        "pending_days_by_type": pending_days_by_type,
        "pending_count": pending_count,
        "items": enriched,
    }


@api.get("/leaves/preview")
async def leave_preview(from_date: str, to_date: str, half_day: bool = False, user: dict = Depends(current_user)):
    f, t = parse_date(from_date), parse_date(to_date)
    if t < f:
        return {"days": 0}
    oid = org_id_of(user)
    hol = await holiday_map(user.get("office_id"), oid)
    _, _, _, org_policy = await get_org_attendance_bundle(oid, user.get("office_id"))
    return {"days": (0.5 if not is_off_day(f, hol, org_policy) else 0) if half_day else business_days(f, t, hol, org_policy)}


# ---------------------------------------------------------------- payslips & documents


def _format_month_label(ym: Optional[str]) -> str:
    if not ym or len(str(ym)) < 7:
        return str(ym or "Payslip")
    try:
        dt = datetime.strptime(str(ym)[:7], "%Y-%m")
        return dt.strftime("%B %Y")
    except ValueError:
        return str(ym)


def _extract_tds_from_payslip(slip: dict) -> float:
    """Safely extract TDS amount from either legacy list-based or canonical dict-based payslips."""
    deds = slip.get("deductions")
    if isinstance(deds, dict):
        try:
            return float(deds.get("tds") or 0)
        except (TypeError, ValueError):
            return 0.0
    if isinstance(deds, list):
        total = 0.0
        for d in deds:
            if isinstance(d, dict) and "TDS" in str(d.get("label") or "").upper():
                try:
                    total += float(d.get("amount") or 0)
                except (TypeError, ValueError):
                    pass
        return total
    return 0.0


def _parse_optional_float(raw: Any) -> Optional[float]:
    """Parse a financial number preserving legitimate 0 / '0.00' and returning None when missing."""
    if raw is None or isinstance(raw, bool):
        return None
    if isinstance(raw, str) and not raw.strip():
        return None
    try:
        v = float(str(raw).strip())
        if v != v or v in (float("inf"), float("-inf")):
            return None
        return round(v, 2)
    except (TypeError, ValueError):
        return None


def _normalize_payslip_for_client(p: dict, org_name: Optional[str] = None) -> dict:
    """Ensure canonical dict-based and legacy list-based payslips both expose safe UI fields
    without silently coercing missing required financial totals to 0.0."""
    out = dict(p)
    out.setdefault("month_label", _format_month_label(p.get("month")))
    if org_name:
        out.setdefault("organisation_name", org_name)
    out.setdefault("pan", "Not Provided")
    out.setdefault("uan", "Not Provided")
    out.setdefault("bank", "Registered Bank Account")

    # Normalize gross / total_deductions / net_pay preserving legitimate zero while keeping missing as None
    raw_gross = p.get("gross")
    if raw_gross is None:
        raw_gross = p.get("gross_earnings")
    if raw_gross is None:
        raw_gross = p.get("gross_pay")
    gross_val = _parse_optional_float(raw_gross)
    ded_val = _parse_optional_float(p.get("total_deductions"))
    raw_net = p.get("net_pay") if p.get("net_pay") is not None else p.get("net_pay_str")
    net_val = _parse_optional_float(raw_net)

    missing_fields: list[str] = []
    if gross_val is None:
        missing_fields.append("gross_earnings")
    if ded_val is None:
        missing_fields.append("total_deductions")
    if net_val is None:
        missing_fields.append("net_pay")

    out["gross"] = gross_val
    out["total_deductions"] = ded_val
    out["net_pay"] = net_val
    out["financial_data_complete"] = len(missing_fields) == 0
    out["missing_financial_fields"] = missing_fields

    if out.get("paid_days") is None:
        out["paid_days"] = p.get("payable_days", p.get("eligible_days", 0))
    if out.get("total_days") is None:
        out["total_days"] = p.get("standard_days", 30)

    # Convert canonical earnings dict to display list while preserving raw dict under earnings_breakdown
    earn = p.get("earnings")
    if isinstance(earn, dict):
        out["earnings_breakdown"] = earn
        items: list[dict] = []
        for key, label in [
            ("basic", "Basic Salary"),
            ("hra", "House Rent Allowance (HRA)"),
            ("da", "Dearness Allowance (DA)"),
            ("special_allowance", "Special Allowance"),
            ("other_earnings", "Other Earnings"),
            ("overtime_pay", "Overtime Pay"),
            ("bonus", "Bonus"),
            ("incentives", "Incentives"),
        ]:
            try:
                val = float(earn.get(key) or 0)
            except (TypeError, ValueError):
                val = 0.0
            if val > 0 or key == "basic":
                items.append({"label": label, "amount": val})
        add_list = earn.get("additional_allowances")
        if isinstance(add_list, list) and add_list:
            for al in add_list:
                if isinstance(al, dict):
                    try:
                        val = float(al.get("amount") or 0)
                    except (TypeError, ValueError):
                        val = 0.0
                    if val > 0:
                        items.append({"label": str(al.get("name") or "Additional Allowance"), "amount": val})
        else:
            try:
                add_tot = float(earn.get("additional_allowances_total") or 0)
            except (TypeError, ValueError):
                add_tot = 0.0
            if add_tot > 0:
                items.append({"label": "Additional Allowances", "amount": add_tot})
        out["earnings"] = items

    # Convert canonical deductions dict to display list while preserving raw dict under deductions_breakdown
    ded = p.get("deductions")
    if isinstance(ded, dict):
        out["deductions_breakdown"] = ded
        d_items: list[dict] = []
        for key, label in [
            ("epf_employee", "Employee Provident Fund (EPF)"),
            ("esi_employee", "Employee State Insurance (ESI)"),
            ("professional_tax", "Professional Tax (PT)"),
            ("tds", "Tax Deducted at Source (TDS)"),
            ("lop_deduction", "Loss of Pay (LOP)"),
            ("salary_advance", "Salary Advance"),
            ("other_deductions", "Other Deductions"),
        ]:
            try:
                val = float(ded.get(key) or 0)
            except (TypeError, ValueError):
                val = 0.0
            if val > 0:
                d_items.append({"label": label, "amount": val})
        out["deductions"] = d_items

    return out


@api.get("/payslips")
async def my_payslips(user: dict = Depends(current_user)):
    oid = org_id_of(user)
    org_doc = await db.organisations.find_one({"id": oid}, {"_id": 0, "name": 1})
    org_name = (org_doc or {}).get("name")
    raw_slips = await db.payslips.find(
        org_filter(user, {"user_id": user["id"], "published": True, "status": {"$nin": ["draft", "approved"]}}), NO_ID
    ).sort("month", -1).to_list(36)
    return [_normalize_payslip_for_client(s, org_name=org_name) for s in raw_slips]


@api.get("/payslips/{pid}")
async def payslip(pid: str, user: dict = Depends(current_user)):
    p = await db.payslips.find_one(org_filter(user, {"id": pid}), NO_ID)
    is_hr = user.get("role") in ("hr_admin", "org_admin")
    if not p or (p["user_id"] != user["id"] and not is_hr):
        raise HTTPException(404, "Payslip not found")
    if not is_hr and (not p.get("published") or str(p.get("status") or "").lower() in ("draft", "approved")):
        raise HTTPException(403, "Payslip is not published yet")
    org_doc = await db.organisations.find_one({"id": org_id_of(user)}, {"_id": 0, "name": 1})
    return _normalize_payslip_for_client(p, org_name=(org_doc or {}).get("name"))


POLICIES = [
    {"id": "pol-leave", "title": "Leave Policy 2026", "category": "Policy", "body": "Every employee receives 12 Casual, 10 Sick and 18 Earned leaves per calendar year. Casual leaves cannot be carried forward. Earned leaves up to 30 days may be carried forward. Sick leave beyond 2 consecutive days needs a medical certificate. All leave is approved by your reporting manager in Clock-iN."},
    {"id": "pol-wfh", "title": "Work From Home Policy", "category": "Policy", "body": "Employees may work from home up to 2 days per week with manager consent. Mark WFH on the punch card before punching in. Be reachable during core hours 11:00–16:00 IST. Office punches must be recorded within the office geofence."},
    {"id": "pol-reimb", "title": "Reimbursement Policy", "category": "Policy", "body": "Submit claims within 30 days of the expense with a clear receipt. Monthly limits: Internet ₹1,500, Food ₹3,000 (client meetings), Travel as per actuals for approved trips, Medical up to ₹15,000 per year. Approved claims are paid with the next payroll run."},
    {"id": "pol-coc", "title": "Code of Conduct", "category": "Policy", "body": "Clock-In expects every colleague to act with integrity, respect and fairness. Harassment of any kind is not tolerated. Report concerns to your organisation's HR department in confidence. Protect institutional and employee data at all times."},
]


@api.get("/documents")
async def documents(user: dict = Depends(current_user)):
    is_sa = user.get("role") == "super_admin" and not user.get("org_id")
    if is_sa:
        return [*POLICIES]
    oid = org_id_of(user)
    org_doc = await db.organisations.find_one({"id": oid}, {"_id": 0, "name": 1, "tan": 1})
    employer_name = (org_doc or {}).get("name") or "Your Organisation"
    slips = await db.payslips.find(
        org_filter(user, {"user_id": user["id"], "published": True, "status": {"$nin": ["draft", "approved"]}}),
        {"_id": 0, "gross": 1, "gross_earnings": 1, "total_deductions": 1, "net_pay": 1, "deductions": 1},
    ).to_list(36)
    # Compute Form 16 totals strictly from authoritative published payslips (never from current salary)
    annual_gross = round(
        sum(
            val
            for s in slips
            if (val := _parse_optional_float(s.get("gross") if s.get("gross") is not None else s.get("gross_earnings"))) is not None
        ),
        2,
    )
    tds = round(sum(_extract_tds_from_payslip(s) for s in slips), 2)
    from utils.pii_crypto import mask_pan
    pan_display = mask_pan(user.get("pan")) or "Not Provided"
    form16 = {
        "id": "form16-fy2526", "title": "Form 16 · FY 2025-26", "category": "Tax",
        "body": f"Certificate under Section 203 of the Income-tax Act, 1961 for tax deducted at source on salary.\n\nEmployer: {employer_name}\nEmployee: {user.get('name') or 'Employee'} ({pan_display})\nAssessment Year: 2026-27\n\nGross salary: ₹{annual_gross:,.0f}\nStandard deduction: ₹75,000\nTaxable income: ₹{max(0, annual_gross - 75000):,.0f}\nTotal tax deducted (TDS): ₹{tds:,.0f}\n\nThis is a system-generated document.",
    }
    return [form16, *POLICIES]


# ---------------------------------------------------------------- independent storage (local dev / private S3-R2 prod)


@api.post("/upload")
async def upload(
    file: UploadFile = File(...),
    purpose: Optional[str] = Query(default=None, max_length=64),
    user: dict = Depends(current_user),
):
    oid = org_id_of(user)
    data = await read_bounded_upload(file, 8 * 1024 * 1024)
    verified_ct = validate_file_signature(data, file.content_type or "image/jpeg")
    norm_purpose = (purpose or "").strip().lower() or None
    category = "selfies" if norm_purpose == "attendance_selfie" else "receipts"
    key, ctype = build_org_key(oid, category, user["id"], verified_ct)
    store = get_storage()
    result = await run_in_threadpool(store.put_bytes, key, data, ctype)
    file_doc = {
        "id": new_id(),
        "org_id": oid,
        "storage_path": result["path"],
        "storage_backend": result.get("backend", "local"),
        "owner_id": user["id"],
        "content_type": ctype,
        "purpose": norm_purpose,
        "ref_kinds": [norm_purpose] if norm_purpose else [],
        "active_refs": [],
        "active_ref_count": 0,
        "purge_state": None,
        "purge_quarantine_token": None,
        "original_filename": Path(file.filename or "upload").name[:120],
        "size": len(data),
        "is_deleted": False,
        "created_at": now_utc().isoformat(),
    }
    try:
        await db.files.insert_one(file_doc)
    except Exception as insert_exc:
        # Stage 5C.2C.5D (R-2): Distinguish definitive DB write failures from ambiguous
        # network/timeout/failover errors. Never perform compensating physical deletion
        # solely because an immediate confirmation read returns None after an ambiguous write.
        if not is_definitive_db_write_failure(insert_exc):
            try:
                existing = await db.files.find_one({"org_id": oid, "storage_path": result["path"]}, NO_ID)
            except Exception:
                existing = None
            if existing is not None:
                return {"path": existing["storage_path"]}
            logging.getLogger("clockin.storage").warning(
                "Ambiguous upload metadata write (error_code=UploadMetadataAmbiguous, exc_type=%s); preserving storage object",
                type(insert_exc).__name__,
            )
            raise insert_exc

        try:
            existing = await db.files.find_one({"org_id": oid, "storage_path": result["path"]}, NO_ID)
        except Exception:
            # Database unavailable during confirmation: preserve uploaded object (never blindly delete).
            logging.getLogger("clockin.storage").warning(
                "Upload metadata confirmation unavailable (error_code=UploadMetadataAmbiguous); preserving storage object"
            )
            raise insert_exc
        if existing is not None:
            # Write actually committed despite error: preserve object and return path.
            return {"path": existing["storage_path"]}
        # Definitive metadata write failure confirmed absent & unreferenced -> safe compensating delete.
        try:
            if not await is_file_referenced_in_collections(db, oid, result["path"]):
                await run_in_threadpool(store.delete, result["path"])
        except Exception:
            logging.getLogger("clockin.storage").warning(
                "Compensating delete for unpersisted upload object failed (error_code=OrphanCleanupFailed)"
            )
        raise insert_exc
    return {"path": result["path"]}


@api.get("/files/{path:path}")
async def download(path: str, request: Request):
    validate_safe_key(path)
    user = await resolve_user_or_rt(request, scope="file", resource_id=path)
    rec = await db.files.find_one(org_filter(user, {"storage_path": path, "is_deleted": False}), NO_ID)
    if not rec:
        raise HTTPException(404, "File not found")
    if rec["owner_id"] != user["id"] and user["role"] not in ("hr_admin", "org_admin", "principal"):
        allowed = user["role"] in ("manager", "hod") and await db.claims.find_one(org_filter(user, {"receipt_path": path, "approver_id": user["id"]}))
        if not allowed:
            raise HTTPException(403, "You don't have access to this file")
    store = get_storage()
    data = await run_in_threadpool(store.get_bytes, path)
    return Response(content=data, media_type=rec.get("content_type", "application/octet-stream"), headers={"Cache-Control": "private, max-age=3600"})


@api.delete("/files/{path:path}")
async def delete_uploaded_file(path: str, user: dict = Depends(current_user)):
    """
    Stage 5C.2C.5B Issue B: Hardened manual file deletion with:
    - Org isolation (404 cross-org) and owner / HR / org_admin authorization (403).
    - Atomic quarantine gate blocking concurrent reference claims and rejecting active `active_refs` (409).
    - Post-quarantine cross-collection legacy reference validation with atomic restore on conflict (409).
    - CR-1 durable state transitions (`quarantined` -> `delete_attempted` -> `deleted_confirmed` / `uncertain_r2_state`)
      and idempotent recovery on repeated requests.
    """
    validate_safe_key(path)
    oid = org_id_of(user)
    rec = await db.files.find_one({"org_id": oid, "storage_path": path}, NO_ID)
    if not rec:
        raise HTTPException(404, "File not found")
    if rec["owner_id"] != user["id"] and user["role"] not in ("hr_admin", "org_admin"):
        raise HTTPException(403, "You cannot delete this file")

    now_dt = now_utc()
    now_iso = now_dt.isoformat()
    ttl_seconds = 600
    exp_iso = (now_dt + timedelta(seconds=ttl_seconds)).isoformat()
    store = get_storage()

    # 1. Idempotent return if already confirmed deleted
    p_state = rec.get("purge_state")
    if p_state == "deleted_confirmed" or (rec.get("is_deleted") and not p_state and not rec.get("purge_quarantine_token")):
        return {"ok": True, "already_deleted": True}

    # 2. Handle active vs stale/uncertain quarantine states safely before attempting a new delete
    if p_state in ("quarantined", "delete_attempted", "uncertain_r2_state") or rec.get("purge_quarantine_token"):
        q_exp = str(rec.get("purge_quarantine_expires_at") or "")
        is_stale = (not q_exp) or (q_exp <= now_iso)
        if not is_stale and p_state != "uncertain_r2_state":
            raise HTTPException(409, "File deletion is already in progress")
        reconciled = await reconcile_file_deletion_state(db, oid, rec, store, now_dt=now_dt, ttl_seconds=ttl_seconds)
        if reconciled == "deleted_confirmed":
            return {"ok": True, "recovered": True}
        if reconciled == "kept_uncertain":
            raise HTTPException(503, "Storage deletion status could not be confirmed; file remains quarantined for recovery")
        # If reconciled == "restored", proceed to fresh atomic quarantine + reference checks below.

    # 3. Atomic quarantine gate: requires `is_deleted: False`, no active quarantine/state, AND empty `active_refs`
    del_token = new_id()
    q_doc = await db.files.find_one_and_update(
        {
            "org_id": oid,
            "storage_path": path,
            "is_deleted": False,
            "$and": [
                {"$or": [{"purge_quarantine_token": {"$exists": False}}, {"purge_quarantine_token": None}]},
                {"$or": [{"purge_state": {"$exists": False}}, {"purge_state": None}]},
                {"$or": [{"active_refs": {"$exists": False}}, {"active_refs": []}, {"active_refs": None}]},
            ],
        },
        {
            "$set": {
                "is_deleted": True,
                "deleted_at": now_iso,
                "deleted_reason": "manual_delete",
                "purge_state": "quarantined",
                "purge_quarantine_token": del_token,
                "purge_quarantined_at": now_iso,
                "purge_quarantine_expires_at": exp_iso,
            }
        },
    )
    if q_doc is None:
        latest = await db.files.find_one({"org_id": oid, "storage_path": path}, NO_ID)
        if latest and (latest.get("purge_state") == "deleted_confirmed" or (latest.get("is_deleted") and not latest.get("purge_state"))):
            return {"ok": True, "already_deleted": True}
        if latest and (latest.get("active_refs") or []):
            raise HTTPException(409, "File is actively referenced and cannot be deleted")
        raise HTTPException(409, "File is actively referenced or deletion is already in progress")

    # 4. Post-quarantine cross-collection legacy & active reference validation
    if await is_file_referenced_in_collections(db, oid, path):
        # Safe to restore availability because physical delete has NOT been attempted yet
        await db.files.update_one(
            {"org_id": oid, "storage_path": path, "purge_quarantine_token": del_token, "purge_state": "quarantined"},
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
        raise HTTPException(409, "File is actively referenced by an attendance or HRMS record and cannot be deleted")

    # 5. CR-1 State 2: Persist `delete_attempted` BEFORE calling physical storage delete
    da_res = await db.files.update_one(
        {"org_id": oid, "storage_path": path, "purge_quarantine_token": del_token, "purge_state": "quarantined"},
        {"$set": {"purge_state": "delete_attempted", "delete_attempted_at": now_utc().isoformat()}},
    )
    if da_res.matched_count != 1:
        raise HTTPException(409, "File deletion state changed concurrently; please retry")

    # 6. Physical storage deletion with SF-1 structured error classification
    try:
        deleted = await run_in_threadpool(store.delete, path)
        outcome = "deleted" if deleted is not False else "already_missing"
    except Exception as exc:
        outcome = classify_storage_delete_error(exc)

    if outcome == "failed":
        # CR-1 State 4: NEVER restore availability after an uncertain/failed physical delete attempt!
        await db.files.update_one(
            {"org_id": oid, "storage_path": path, "purge_quarantine_token": del_token},
            {"$set": {"is_deleted": True, "purge_state": "uncertain_r2_state", "purge_quarantine_expires_at": exp_iso}},
        )
        raise HTTPException(503, "Storage deletion could not be confirmed; file remains quarantined for recovery")

    # CR-1 State 3: Finalize `deleted_confirmed`
    await db.files.update_one(
        {"org_id": oid, "storage_path": path, "purge_quarantine_token": del_token},
        {
            "$set": {"is_deleted": True, "purge_state": "deleted_confirmed", "r2_deleted_confirmed": True},
            "$unset": {"purge_quarantine_token": "", "purge_quarantine_expires_at": ""},
        },
    )
    return {"ok": True, "status": outcome}


# ---------------------------------------------------------------- claims


@api.post("/claims")
async def create_claim(body: ClaimIn, user: dict = Depends(current_user)):
    oid = org_id_of(user)
    d = parse_date(body.date)
    if d > today_ist():
        raise HTTPException(400, "Expense date can't be in the future")
    claim_id = new_id()
    if body.receipt_path:
        await claim_internal_file_reference(db, oid, body.receipt_path, ref_kind="expense_receipt", ref_id=claim_id, owner_id=user["id"])
    doc = {"id": claim_id, "org_id": oid, "user_id": user["id"], **body.model_dump(), "status": "pending", "approver_id": await approver_for(user),
           "comment": "", "created_at": now_utc().isoformat(), "timeline": [{"status": "pending", "at": now_utc().isoformat()}]}
    try:
        await db.claims.insert_one(dict(doc))
    except Exception:
        if body.receipt_path:
            if not await db.claims.find_one({"id": claim_id, "org_id": oid}, {"_id": 0, "id": 1}):
                await release_internal_file_reference(db, oid, body.receipt_path, ref_kind="expense_receipt", ref_id=claim_id)
        raise
    return {k: v for k, v in doc.items() if k != "_id"}


@api.get("/claims")
async def my_claims(user: dict = Depends(current_user)):
    return await db.claims.find(org_filter(user, {"user_id": user["id"]}), NO_ID).sort("created_at", -1).to_list(200)


@api.post("/claims/{cid}/pay")
async def pay_claim(cid: str, user: dict = Depends(require_roles("hr_admin", "org_admin"))):
    c = await db.claims.find_one(org_filter(user, {"id": cid}), NO_ID)
    if not c or c["status"] != "approved":
        raise HTTPException(400, "Only approved claims can be marked paid")
    await db.claims.update_one(org_filter(user, {"id": cid}), {"$set": {"status": "paid"}, "$push": {"timeline": {"status": "paid", "at": now_utc().isoformat()}}})
    return {"ok": True}


# ---------------------------------------------------------------- approvals


COLL = {"leave": "leaves", "regularization": "regularizations", "claim": "claims"}


@api.get("/approvals")
async def approvals(user: dict = Depends(require_roles("manager", "hod", "principal", "hr_admin", "org_admin"))):
    oid = org_id_of(user)
    role = user["role"]
    q: dict = {"org_id": oid, "status": "pending", "user_id": {"$ne": user["id"]}}
    q_leave: dict = {"org_id": oid, "user_id": {"$ne": user["id"]}}
    if role == "manager":
        q["approver_id"] = user["id"]
        depts = user.get("authorized_departments") or [user.get("department", "General")]
        q_leave["$or"] = [
            {"approver_id": user["id"], "status": "pending"},
            {"department": {"$in": depts}, "status": {"$in": ["pending_hod", "pending"]}},
        ]
    elif role == "hod":
        depts = user.get("authorized_departments") or [user.get("department", "General")]
        dept_uids = [
            u["id"]
            for u in await db.users.find({"org_id": oid, "department": {"$in": depts}}, {"_id": 0, "id": 1}).to_list(500)
            if u["id"] != user["id"]
        ]
        q["user_id"] = {"$in": dept_uids}
        q_leave["department"] = {"$in": depts}
        q_leave["status"] = {"$in": ["pending_hod", "pending"]}
    elif role in ("hr_admin", "org_admin"):
        q_leave["status"] = {"$in": ["pending_hr", "pending_hod", "pending"]}
    elif role == "principal":
        q_leave["status"] = {"$in": ["pending_principal", "pending_hr", "pending_hod", "pending"]}
    leaves, regs, claims = await asyncio.gather(
        db.leaves.find(q_leave, NO_ID).sort("created_at", -1).to_list(200),
        db.regularizations.find(q, NO_ID).sort("created_at", -1).to_list(200),
        db.claims.find(q, NO_ID).sort("created_at", -1).to_list(200),
    )
    to_pay = await db.claims.find({"org_id": oid, "status": "approved"}, NO_ID).sort("created_at", -1).to_list(200) if user["role"] in ("hr_admin", "org_admin") else []
    names = await user_names([x["user_id"] for x in leaves + regs + claims + to_pay], oid)
    tag = lambda items, t: [{**x, "type": t, "employee": names.get(x["user_id"], {})} for x in items]
    return {"leaves": tag(leaves, "leave"), "regularizations": tag(regs, "regularization"), "claims": tag(claims, "claim"), "to_pay": tag(to_pay, "claim")}


@api.post("/approvals/{kind}/{item_id}")
async def decide(kind: Literal["leave", "regularization", "claim"], item_id: str, body: DecisionIn, user: dict = Depends(require_roles("manager", "hod", "principal", "hr_admin", "org_admin"))):
    coll = db[COLL[kind]]
    oid = org_id_of(user)
    item = await coll.find_one({"id": item_id, "org_id": oid}, NO_ID)
    if not item:
        raise HTTPException(404, "Request not found or already processed")
    if kind == "leave" and item.get("status") in ("pending_hod", "pending_hr", "pending_principal"):
        return await role_dashboards.decide_workflow_leave(
            item_id,
            role_dashboards.WorkflowDecisionIn(action=body.action, remarks=body.comment),
            user,
        )
    if item["status"] != "pending":
        raise HTTPException(404, "Request not found or already processed")
    if item["user_id"] == user["id"]:
        raise HTTPException(403, "You can't approve your own request")
    if user["role"] == "manager" and item.get("approver_id") != user["id"]:
        raise HTTPException(403, "This request isn't assigned to you")
    if user["role"] == "hod":
        emp_doc = await db.users.find_one({"id": item["user_id"], "org_id": oid}, {"_id": 0, "department": 1})
        if not emp_doc or emp_doc.get("department") != user.get("department"):
            raise HTTPException(403, "You can only approve requests within your own department")
    status = "approved" if body.action == "approve" else "rejected"
    now_iso = now_utc().isoformat()
    # Atomically claim pending item first to prevent concurrent double-approval / double-deduction
    claimed = await coll.find_one_and_update(
        {"id": item_id, "org_id": oid, "status": "pending"},
        {"$set": {"status": status, "comment": body.comment, "decided_by": user["id"], "decided_at": now_iso}},
        projection=NO_ID,
    )
    if not claimed:
        raise HTTPException(409, "Request was already processed")
    if status == "approved" and kind == "leave":
        emp = await db.users.find_one({"id": item["user_id"], "org_id": oid}, NO_ID)
        bal = (emp or {}).get("leave_balance", {}).get(item["leave_type"], 0)
        if bal < item["days"]:
            await coll.update_one({"id": item_id, "org_id": oid}, {"$set": {"status": "pending"}, "$unset": {"decided_by": "", "decided_at": ""}})
            raise HTTPException(400, "Employee no longer has enough leave balance")
        await db.users.update_one({"id": item["user_id"], "org_id": oid}, {"$inc": {f"leave_balance.{item['leave_type']}": -item["days"]}})
        await coll.update_one({"id": item_id, "org_id": oid}, {"$set": {"balance_deducted": True}})
    if status == "approved" and kind == "regularization":
        from services.attendance_service import validate_and_prepare_checkout_correction

        async def _revert_reg_claim() -> None:
            await coll.update_one(
                {"id": item_id, "org_id": oid},
                {"$set": {"status": "pending"}, "$unset": {"decided_by": "", "decided_at": "", "comment": ""}},
            )

        settings = await get_settings(oid)
        existing_att = await db.attendance.find_one({"org_id": oid, "user_id": item["user_id"], "date": item["date"]}, NO_ID)
        try:
            prepared = await validate_and_prepare_checkout_correction(
                oid=oid,
                user_id=item["user_id"],
                target_date=item["date"],
                punch_in_hhmm=item["punch_in"],
                punch_out_hhmm=item["punch_out"],
                existing_att=existing_att,
                actor=user,
                source_tag="regularization_approved",
                reason=item.get("reason", ""),
                remarks=body.comment or "",
                allow_override_genuine_checkout=(user.get("role") in ("hr_admin", "org_admin")),
            )
        except HTTPException:
            await _revert_reg_claim()
            raise

        new_status = "on_duty" if item.get("kind") == "official_external_duty" else status_for(prepared["pin_local"], False, settings)
        att_set = {**prepared["att_set"], "status": new_status}
        await db.attendance.update_one(
            {"user_id": item["user_id"], "date": item["date"]},
            {
                "$set": att_set,
                "$push": {"approval_history": prepared["hist_entry"]},
                "$setOnInsert": {"id": new_id(), "mode": "on_duty" if item.get("kind") == "official_external_duty" else "office"},
            },
            upsert=True,
        )
    update: dict = {"$set": {"status": status, "comment": body.comment, "decided_by": user["id"], "decided_at": now_iso}}
    if kind == "claim":
        update["$push"] = {"timeline": {"status": status, "at": now_iso}}
    if kind == "regularization":
        update["$push"] = {"audit_history": {"event": status, "actor_id": user["id"], "actor_name": user["name"], "at": now_iso, "comment": body.comment}}
        await record_audit(oid, user["id"], f"regularization_{status}", "regularization", item_id, before=item.get("original_record"), after={"status": status, "comment": body.comment})
    else:
        await record_audit(oid, user["id"], f"{kind}_{status}", kind, item_id, after={"status": status, "comment": body.comment, "target_user_id": item["user_id"]})
    await coll.update_one({"id": item_id}, update)
    return {"ok": True, "status": status}


# ---------------------------------------------------------------- cancel own requests


@api.post("/requests/{kind}/{item_id}/cancel")
async def cancel_request(kind: Literal["leave", "regularization", "claim"], item_id: str, user: dict = Depends(current_user)):
    coll = db[COLL[kind]]
    item = await coll.find_one(org_filter(user, {"id": item_id, "user_id": user["id"]}), NO_ID)
    if not item:
        raise HTTPException(404, "Request not found")
    if item["status"] not in ("pending", "pending_hod", "pending_hr", "pending_principal"):
        raise HTTPException(400, "Only pending requests can be cancelled")
    n = now_utc().isoformat()
    update: dict = {"$set": {"status": "cancelled", "status_label": "Cancelled", "cancelled_at": n}}
    if kind == "claim":
        update["$push"] = {"timeline": {"status": "cancelled", "at": n}}
    res = await coll.update_one(
        org_filter(user, {"id": item_id, "status": {"$in": ["pending", "pending_hod", "pending_hr", "pending_principal"]}}),
        update,
    )
    if res.modified_count == 0:
        raise HTTPException(409, "Request status already changed")
    if kind == "leave" and item.get("leave_type") == "comp_off":
        from services.comp_off_service import release_comp_off_for_leave
        await release_comp_off_for_leave(org_id_of(user), item)
    return {"ok": True, "status": "cancelled"}


# ---------------------------------------------------------------- team board


@api.get("/team/today")
async def team_today(user: dict = Depends(require_roles("manager", "hod", "hr_admin", "org_admin", "principal"))):
    oid = org_id_of(user)
    q: dict = org_filter(user, {"active": True, "id": {"$ne": user["id"]}, "role": {"$ne": "super_admin"}})
    if user["role"] == "manager":
        q["manager_id"] = user["id"]
    elif user["role"] == "hod":
        q["department"] = {"$in": user.get("authorized_departments") or [user.get("department")]}
    members = await db.users.find(q, {"_id": 0, "password_hash": 0}).sort("name", 1).to_list(1000)
    ids = [m["id"] for m in members]
    t = today_ist()
    tk = t.isoformat()
    recs = {r["user_id"]: r for r in await db.attendance.find({"org_id": oid, "user_id": {"$in": ids}, "date": tk}, NO_ID).to_list(1000)}
    leaves = {l["user_id"]: l for l in await db.leaves.find({"org_id": oid, "user_id": {"$in": ids}, "status": "approved", "from_date": {"$lte": tk}, "to_date": {"$gte": tk}}, NO_ID).to_list(1000)}
    offices = {o["id"]: o for o in await db.offices.find({"org_id": oid}, NO_ID).to_list(100)}
    hol_cache: dict = {}
    counts = {"in_office": 0, "wfh": 0, "late": 0, "on_leave": 0, "not_in": 0, "off": 0}
    out = []
    for m in members:
        r, lv = recs.get(m["id"]), leaves.get(m["id"])
        off_id = m.get("office_id")
        if off_id not in hol_cache:
            hol_cache[off_id] = await holiday_map(off_id, oid)
        if r:
            status = "wfh" if r.get("mode") == "wfh" else ("late" if r.get("status") == "late" else "in_office")
        elif lv:
            status = "on_leave"
        elif is_off_day(t, hol_cache[off_id]):
            status = "off"
        else:
            status = "not_in"
        counts[status] += 1
        out.append({
            "id": m["id"], "name": m["name"], "email": m["email"], "designation": m.get("designation", ""),
            "office": offices.get(off_id, {}).get("city", ""), "status": status,
            "punch_in": r.get("punch_in") if r else None, "punch_out": r.get("punch_out") if r else None,
            "hours": r.get("hours", 0) if r else 0, "leave_type": lv.get("leave_type") if lv else None,
            "leave_to": lv.get("to_date") if lv else None, "holiday": hol_cache[off_id].get(tk),
        })
    return {"date": tk, "counts": counts, "members": out}


# ---------------------------------------------------------------- holidays


@api.get("/holidays")
async def list_holidays(year: Optional[int] = None, all_offices: bool = False, user: dict = Depends(current_user)):
    y = year or today_ist().year
    q: dict = org_filter(user, {"date": {"$gte": f"{y}-01-01", "$lte": f"{y}-12-31"}})
    if not (all_offices and user["role"] in ("hr_admin", "org_admin")):
        q["$or"] = [{"office_ids": []}, {"office_ids": user.get("office_id")}]
    return await db.holidays.find(q, NO_ID).sort("date", 1).to_list(500)


async def _validate_offices(ids: List[str], org_id: str):
    if ids:
        found = await db.offices.count_documents({"org_id": org_id, "id": {"$in": ids}})
        if found != len(set(ids)):
            raise HTTPException(400, "Unknown office selected")


async def _check_duplicate(body: HolidayIn, org_id: str, exclude: Optional[str] = None):
    q: dict = {"org_id": org_id, "date": body.date}
    if exclude:
        q["id"] = {"$ne": exclude}
    if body.office_ids:
        q["$or"] = [{"office_ids": []}, {"office_ids": {"$in": body.office_ids}}]
    if await db.holidays.find_one(q):
        raise HTTPException(400, "A holiday already exists on this date for the selected office(s)")


@api.post("/admin/holidays")
async def create_holiday(body: HolidayIn, user: dict = Depends(require_roles("hr_admin", "org_admin"))):
    oid = org_id_of(user)
    parse_date(body.date)
    await _validate_offices(body.office_ids, oid)
    await _check_duplicate(body, oid)
    doc = {"id": new_id(), "org_id": oid, **body.model_dump(), "created_at": now_utc().isoformat()}
    await db.holidays.insert_one(dict(doc))
    return {k: v for k, v in doc.items() if k != "_id"}


@api.put("/admin/holidays/{hid}")
async def update_holiday(hid: str, body: HolidayIn, user: dict = Depends(require_roles("hr_admin", "org_admin"))):
    oid = org_id_of(user)
    parse_date(body.date)
    await _validate_offices(body.office_ids, oid)
    await _check_duplicate(body, oid, hid)
    res = await db.holidays.update_one({"org_id": oid, "id": hid}, {"$set": body.model_dump()})
    if not res.matched_count:
        raise HTTPException(404, "Holiday not found")
    return await db.holidays.find_one({"org_id": oid, "id": hid}, NO_ID)


@api.delete("/admin/holidays/{hid}")
async def delete_holiday(hid: str, user: dict = Depends(require_roles("hr_admin", "org_admin"))):
    res = await db.holidays.delete_one(org_filter(user, {"id": hid}))
    if not res.deleted_count:
        raise HTTPException(404, "Holiday not found")
    return {"ok": True}


# ---------------------------------------------------------------- announcements


@api.get("/announcements")
async def list_announcements(user: dict = Depends(current_user)):
    return await db.announcements.find(org_filter(user), NO_ID).sort("created_at", -1).to_list(50)


@api.post("/announcements")
async def post_announcement(body: AnnouncementIn, user: dict = Depends(require_roles("hr_admin", "org_admin", "principal"))):
    oid = org_id_of(user)
    ann_id = new_id()
    dumped = body.model_dump()
    att_url = dumped.get("attachment_url")
    if att_url:
        await claim_internal_file_reference(db, oid, att_url, ref_kind="announcement_attachment", ref_id=ann_id, require_db_record=False)
    doc = {"id": ann_id, "org_id": oid, **dumped, "posted_by": user["name"], "created_at": now_utc().isoformat()}
    try:
        await db.announcements.insert_one(dict(doc))
    except Exception:
        if att_url:
            if not await db.announcements.find_one({"id": ann_id, "org_id": oid}, {"_id": 0, "id": 1}):
                await release_internal_file_reference(db, oid, att_url, ref_kind="announcement_attachment", ref_id=ann_id)
        raise
    return {k: v for k, v in doc.items() if k != "_id"}


# ---------------------------------------------------------------- admin


@api.get("/admin/employees")
async def employees(user: dict = Depends(require_roles("hr_admin", "org_admin"))):
    docs = await db.users.find(org_filter(user, {"role": {"$ne": "super_admin"}}), NO_ID).sort("name", 1).to_list(1000)
    return [public_user(d, admin=True) for d in docs]


@api.post("/admin/employees")
async def create_employee(body: EmployeeIn, user: dict = Depends(require_roles("hr_admin", "org_admin"))):
    oid = org_id_of(user)
    if await db.users.find_one({"$or": [{"email": body.email.lower()}, {"google_email": body.email.lower()}]}):
        raise HTTPException(400, "An employee with this email (or linked Gmail) already exists")
    gmail = body.google_email.lower() if body.google_email else None
    if gmail and await db.users.find_one({"$or": [{"email": gmail}, {"google_email": gmail}]}):
        raise HTTPException(400, "This Gmail is already linked to another employee")
    await reserve_org_employee_slot(oid)
    codes = await db.users.find({"org_id": oid, "employee_code": {"$regex": r"^TM\d+$"}}, {"_id": 0, "employee_code": 1}).to_list(10000)
    code = f"TM{max([int(c['employee_code'][2:]) for c in codes] + [1000]) + 1}"
    data = body.model_dump()
    doc = {
        "id": new_id(), "org_id": oid, **data, "branch_id": data.get("office_id"), "google_email": gmail,
        "email": body.email.lower(), "employee_code": code, "password_hash": None,
        "account_status": "pending_registration", "auth_activated": False, "email_verified": False,
        "token_version": 0, "activation_code": None,
        "phone": "", "joining_date": today_ist().isoformat(),
        "leave_balance": {"casual": 12, "sick": 10, "earned": 18},
        "employment_status": "active", "active": True,
        "created_at": now_utc().isoformat(),
    }
    try:
        await db.users.insert_one(dict(doc))
    except Exception:
        await release_org_employee_slot(oid)
        raise HTTPException(409, "Please try again — employee ID was just taken")
    return public_user(doc, admin=True)


@api.patch("/admin/employees/{eid}")
async def update_employee(eid: str, body: EmployeeUpdate, user: dict = Depends(require_roles("hr_admin", "org_admin"))):
    upd = {k: v for k, v in body.model_dump().items() if v is not None}
    if not upd:
        raise HTTPException(400, "Nothing to update")
    if "google_email" in upd:
        gmail = upd["google_email"].strip().lower()
        if gmail:
            if "@" not in gmail:
                raise HTTPException(400, "Enter a valid Gmail address")
            if await db.users.find_one({"id": {"$ne": eid}, "$or": [{"email": gmail}, {"google_email": gmail}]}):
                raise HTTPException(400, "This Gmail is already linked to another employee")
        upd["google_email"] = gmail or None
    res = await db.users.update_one(org_filter(user, {"id": eid}), {"$set": upd})
    if not res.matched_count:
        raise HTTPException(404, "Employee not found")
    return public_user(await db.users.find_one({"id": eid}, NO_ID), admin=True)


@api.post("/admin/employees/{eid}/activation-code")
async def reset_activation_code(eid: str, user: dict = Depends(require_roles("hr_admin", "org_admin"))):
    if not _legacy_activation_enabled():
        raise HTTPException(
            410,
            "Plaintext activation codes are deprecated. Use POST /api/hr/accounts/{emp_id}/resend-activation to send a verified email OTP.",
        )
    emp = await db.users.find_one(org_filter(user, {"id": eid}), NO_ID)
    if not emp:
        raise HTTPException(404, "Employee not found")
    if emp.get("password_hash"):
        raise HTTPException(400, "This employee has already activated their account")
    code = new_activation_code()
    await db.users.update_one({"id": eid}, {"$set": {"activation_code": code}})
    await clear_failures(f"activate:{emp['employee_code']}")
    return {"activation_code": code}


@api.get("/offices")
async def offices(user: dict = Depends(current_user)):
    return await db.offices.find(org_filter(user), NO_ID).to_list(100)


@api.put("/admin/offices/{oid}")
async def update_office(oid: str, body: OfficeUpdate, user: dict = Depends(require_roles("hr_admin", "org_admin"))):
    upd = {k: v for k, v in body.model_dump().items() if v is not None}
    res = await db.offices.update_one(org_filter(user, {"id": oid}), {"$set": upd})
    if not res.matched_count:
        raise HTTPException(404, "Office not found")
    return await db.offices.find_one({"id": oid}, NO_ID)


@api.get("/admin/shift")
async def get_shift(user: dict = Depends(current_user)):
    return await get_settings(org_id_of(user))


@api.put("/admin/shift")
async def put_shift(body: ShiftUpdate, user: dict = Depends(require_roles("hr_admin", "org_admin"))):
    oid = org_id_of(user)
    s_min, e_min = hhmm_to_min(body.shift_start), hhmm_to_min(body.shift_end)
    if e_min == s_min:
        raise HTTPException(400, "Shift start and shift end cannot be identical")
    is_overnight = e_min < s_min
    await db.settings.update_one(
        {"id": f"shift:{oid}", "org_id": oid},
        {"$set": {**body.model_dump(), "is_overnight": is_overnight, "id": f"shift:{oid}", "org_id": oid}},
        upsert=True,
    )
    from services.attendance_service import invalidate_org_cache
    invalidate_org_cache(oid)
    await record_audit(oid, user["id"], "update_legacy_shift", "shift", f"shift:{oid}", after=body.model_dump())
    return await get_settings(oid)


@api.get("/admin/payroll")
async def payroll_months(user: dict = Depends(require_roles("hr_admin", "org_admin"))):
    oid = org_id_of(user)
    pipeline = [
        {"$match": {"org_id": oid}},
        {"$group": {"_id": "$month", "count": {"$sum": 1}, "total_net": {"$sum": "$net_pay"}, "published": {"$min": "$published"}}},
        {"$sort": {"_id": -1}},
        {"$limit": 12},
    ]
    rows = await db.payslips.aggregate(pipeline).to_list(12)
    return [{"month": r["_id"], "month_label": month_label(r["_id"]), "count": r["count"], "total_net": r["total_net"], "published": r["published"]} for r in rows]


@api.post("/admin/payroll/generate")
async def generate_payroll(body: PayrollIn, user: dict = Depends(require_roles("hr_admin", "org_admin"))):
    """Legacy route unified onto the canonical effective-dated payroll engine & governance gates."""
    from routers.stage3c_hr_payroll import (
        PayrollRunIn,
        approve_payroll_run,
        generate_payroll_run,
        publish_payroll_run,
        regenerate_payroll_run,
    )

    oid = org_id_of(user)
    existing_run = await db.payroll_runs.find_one({"org_id": oid, "month": body.month}, NO_ID)
    run_payload = PayrollRunIn(month=body.month)
    if existing_run:
        if existing_run.get("locked") or existing_run.get("published"):
            raise HTTPException(409, f"Payroll period {body.month} is published or locked and cannot be regenerated")
        res = await regenerate_payroll_run(existing_run["id"], run_payload, user=user)
        run_id = existing_run["id"]
        count = res.get("slips_generated", 0)
    else:
        res = await generate_payroll_run(run_payload, user=user)
        run_id = res["id"]
        count = res.get("slips_generated", 0)

    if body.publish:
        await approve_payroll_run(run_id, user=user)
        await publish_payroll_run(
            run_id,
            demo_mode=False,
            acknowledge_hr_review=False,
            acknowledge_reason=None,
            user=user,
        )
    return {
        "ok": True,
        "run_id": run_id,
        "count": count,
        "month_label": month_label(body.month),
        "total_gross": res.get("total_gross"),
        "total_net": res.get("total_net"),
    }


@api.post("/admin/payroll/publish")
async def publish_payroll(body: PayrollIn, user: dict = Depends(require_roles("hr_admin", "org_admin"))):
    """Legacy publish route unified onto canonical publish gates; never bypasses statutory/stale/lock checks."""
    from routers.stage3c_hr_payroll import approve_payroll_run, publish_payroll_run

    oid = org_id_of(user)
    run = await db.payroll_runs.find_one({"org_id": oid, "month": body.month}, NO_ID)
    if not run:
        raise HTTPException(404, f"No canonical payroll run found for {body.month}. Generate draft payroll first.")
    if not body.publish:
        if run.get("locked") or run.get("published"):
            raise HTTPException(409, "Published or locked payroll runs are immutable and cannot be unpublished")
        return {"ok": True, "count": 0}
    if run.get("status") == "draft":
        await approve_payroll_run(run["id"], user=user)
    await publish_payroll_run(
        run["id"],
        demo_mode=False,
        acknowledge_hr_review=False,
        acknowledge_reason=None,
        user=user,
    )
    return {"ok": True, "run_id": run["id"], "count": run.get("employee_count", 0)}


# ---------------------------------------------------------------- seed


async def seed():
    if await db.meta.find_one({"id": "seed_v1"}):
        return
    logger.info("Seeding Clock-iN demo data")
    offices_seed = [
        {"id": "blr", "name": "Bengaluru HQ · Koramangala", "city": "Bengaluru", "lat": 12.9352, "lng": 77.6245, "radius_m": 300},
        {"id": "bom", "name": "Mumbai · BKC", "city": "Mumbai", "lat": 19.0607, "lng": 72.8656, "radius_m": 300},
        {"id": "del", "name": "Delhi NCR · Cyber City", "city": "Gurugram", "lat": 28.4950, "lng": 77.0895, "radius_m": 300},
    ]
    for o in offices_seed:
        await db.offices.update_one({"id": o["id"]}, {"$setOnInsert": o}, upsert=True)
    await db.settings.update_one({"id": "shift"}, {"$setOnInsert": {"id": "shift", "shift_start": "09:30", "shift_end": "18:30", "grace_minutes": 15}}, upsert=True)

    hr_id, mgr_id, emp_id = new_id(), new_id(), new_id()
    people = [
        {"id": hr_id, "email": "hr@timemark.in", "pw": "HrAdmin@123", "name": "Kavya Iyer", "role": "hr_admin", "designation": "HR Business Partner", "department": "People Ops", "manager_id": None, "office_id": "blr", "monthly_gross": 120000, "employee_code": "TM1001"},
        {"id": mgr_id, "email": "manager@timemark.in", "pw": "Manager@123", "name": "Rohan Mehta", "role": "manager", "designation": "Engineering Manager", "department": "Engineering", "manager_id": hr_id, "office_id": "blr", "monthly_gross": 185000, "employee_code": "TM1002"},
        {"id": emp_id, "email": "employee@timemark.in", "pw": "Employee@123", "name": "Aarav Sharma", "role": "employee", "designation": "Software Engineer II", "department": "Engineering", "manager_id": mgr_id, "office_id": "blr", "monthly_gross": 95000, "employee_code": "TM1003"},
        {"id": new_id(), "email": "priya.nair@timemark.in", "pw": "Welcome@123", "name": "Priya Nair", "role": "employee", "designation": "Product Designer", "department": "Design", "manager_id": mgr_id, "office_id": "bom", "monthly_gross": 88000, "employee_code": "TM1004"},
        {"id": new_id(), "email": "vikram.singh@timemark.in", "pw": "Welcome@123", "name": "Vikram Singh", "role": "employee", "designation": "QA Engineer", "department": "Engineering", "manager_id": mgr_id, "office_id": "del", "monthly_gross": 72000, "employee_code": "TM1005"},
    ]
    rnd = random.Random(42)
    for p in people:
        pw = p.pop("pw")
        doc = {**p, "password_hash": hash_pw(pw), "phone": f"+91 98{rnd.randint(10000000, 99999999)}", "joining_date": "2023-04-03",
               "pan": f"{''.join(rnd.choice('ABCDEFGHJKLMNPQRSTUVWXYZ') for _ in range(5))}{rnd.randint(1000, 9999)}F", "uan": f"1009{rnd.randint(10000000, 99999999)}",
               "bank": f"HDFC Bank ••{rnd.randint(1000, 9999)}", "leave_balance": {"casual": 8, "sick": 7, "earned": 14.5}, "active": True, "created_at": now_utc().isoformat()}
        await db.users.update_one({"email": p["email"]}, {"$setOnInsert": doc}, upsert=True)
    users = await db.users.find({}, NO_ID).to_list(100)
    by_email = {u["email"]: u for u in users}
    hr_id, mgr_id, emp_id = by_email["hr@timemark.in"]["id"], by_email["manager@timemark.in"]["id"], by_email["employee@timemark.in"]["id"]

    # attendance for the last ~70 days
    today = today_ist()
    for u in users:
        d = today - timedelta(days=70)
        while d < today:
            if not is_off_day(d):
                r = rnd.random()
                if r < 0.06:
                    d += timedelta(days=1)
                    continue  # absent
                mode = "wfh" if r < 0.22 else "office"
                late = 0.22 <= r < 0.32
                start_min = (9 * 60 + 40 + rnd.randint(5, 50)) if late else (9 * 60 + rnd.randint(0, 40))
                dur = rnd.randint(500, 570)
                pin = datetime.combine(d, datetime.min.time(), IST) + timedelta(minutes=start_min)
                pout = pin + timedelta(minutes=dur)
                await db.attendance.update_one({"user_id": u["id"], "date": d.isoformat()}, {"$setOnInsert": {
                    "id": new_id(), "user_id": u["id"], "date": d.isoformat(), "punch_in": pin.astimezone(timezone.utc).isoformat(),
                    "punch_out": pout.astimezone(timezone.utc).isoformat(), "mode": mode, "status": "wfh" if mode == "wfh" else ("late" if late else "present"),
                    "hours": round(dur / 60, 2), "regularized": False}}, upsert=True)
            d += timedelta(days=1)

    # payslips: previous 6 months
    for u in users:
        y, m = today.year, today.month
        for _ in range(6):
            m -= 1
            if m == 0:
                y, m = y - 1, 12
            slip = compute_payslip(u, f"{y}-{m:02d}", True)
            await db.payslips.update_one({"user_id": u["id"], "month": slip["month"]}, {"$setOnInsert": slip}, upsert=True)

    def ago(days):
        return (now_utc() - timedelta(days=days)).isoformat()

    def biz(offset):
        d = today + timedelta(days=offset)
        while is_off_day(d):
            d += timedelta(days=1)
        return d.isoformat()

    priya = by_email["priya.nair@timemark.in"]["id"]
    vikram = by_email["vikram.singh@timemark.in"]["id"]
    leaves = [
        {"user_id": emp_id, "leave_type": "earned", "from_date": biz(-40), "to_date": biz(-40), "half_day": False, "reason": "Family function in Mysuru", "days": 1, "status": "approved", "approver_id": mgr_id, "comment": "Enjoy!", "created_at": ago(45)},
        {"user_id": emp_id, "leave_type": "sick", "from_date": biz(-20), "to_date": biz(-20), "half_day": True, "reason": "Doctor appointment", "days": 0.5, "status": "rejected", "approver_id": mgr_id, "comment": "Please use WFH for half-day appointments", "created_at": ago(22)},
        {"user_id": emp_id, "leave_type": "casual", "from_date": biz(10), "to_date": biz(11), "half_day": False, "reason": "Personal errands", "days": 2, "status": "pending", "approver_id": mgr_id, "comment": "", "created_at": ago(1)},
        {"user_id": priya, "leave_type": "earned", "from_date": biz(14), "to_date": biz(18), "half_day": False, "reason": "Trip to Goa with family", "days": business_days(date.fromisoformat(biz(14)), date.fromisoformat(biz(18))), "status": "pending", "approver_id": mgr_id, "comment": "", "created_at": ago(2)},
        {"user_id": vikram, "leave_type": "sick", "from_date": biz(1), "to_date": biz(1), "half_day": False, "reason": "Fever and cold", "days": 1, "status": "pending", "approver_id": mgr_id, "comment": "", "created_at": ago(0)},
        {"user_id": mgr_id, "leave_type": "casual", "from_date": biz(20), "to_date": biz(20), "half_day": False, "reason": "Bank work", "days": 1, "status": "pending", "approver_id": hr_id, "comment": "", "created_at": ago(1)},
    ]
    for lv in leaves:
        await db.leaves.insert_one({"id": new_id(), **lv})
    regs = [
        {"user_id": vikram, "date": biz(-3) if date.fromisoformat(biz(-3)) < today else (today - timedelta(days=3)).isoformat(), "kind": "missed_punch", "punch_in": "09:20", "punch_out": "18:40", "reason": "Forgot to punch out after client call", "status": "pending", "approver_id": mgr_id, "comment": "", "created_at": ago(1)},
        {"user_id": priya, "date": (today - timedelta(days=6)).isoformat(), "kind": "time_correction", "punch_in": "09:25", "punch_out": "18:30", "reason": "Metro delay, was at the office gate on time", "status": "pending", "approver_id": mgr_id, "comment": "", "created_at": ago(2)},
    ]
    for r in regs:
        await db.regularizations.insert_one({"id": new_id(), **r})
    claims = [
        {"user_id": emp_id, "category": "Internet", "amount": 1199, "date": (today - timedelta(days=12)).isoformat(), "description": "Airtel broadband – November", "status": "paid", "timeline": [{"status": "pending", "at": ago(12)}, {"status": "approved", "at": ago(10)}, {"status": "paid", "at": ago(5)}]},
        {"user_id": emp_id, "category": "Travel", "amount": 2450, "date": (today - timedelta(days=6)).isoformat(), "description": "Uber to client office, Whitefield", "status": "approved", "timeline": [{"status": "pending", "at": ago(6)}, {"status": "approved", "at": ago(4)}]},
        {"user_id": emp_id, "category": "Food", "amount": 860, "date": (today - timedelta(days=2)).isoformat(), "description": "Team lunch with client", "status": "pending", "timeline": [{"status": "pending", "at": ago(2)}]},
        {"user_id": priya, "category": "Medical", "amount": 3200, "date": (today - timedelta(days=4)).isoformat(), "description": "Eye check-up and glasses", "status": "pending", "timeline": [{"status": "pending", "at": ago(3)}]},
    ]
    for c in claims:
        await db.claims.insert_one({"id": new_id(), **c, "receipt_path": None, "approver_id": mgr_id, "comment": "", "created_at": c["timeline"][0]["at"]})
    anns = [
        {"title": "Diwali bonus credited 🎉", "body": "The festive bonus has been credited with your October salary. Wishing you and your family a bright Diwali!", "tag": "Payroll", "created_at": ago(30)},
        {"title": "New WFH policy is live", "body": "You can now work from home up to 2 days a week. Remember to toggle WFH on the punch card before punching in.", "tag": "Policy", "created_at": ago(9)},
        {"title": "Year-end town hall on Dec 19", "body": "Join us at Bengaluru HQ or on the live stream at 4:00 PM IST. Snacks and awards await!", "tag": "Event", "created_at": ago(1)},
    ]
    for a in anns:
        await db.announcements.insert_one({"id": new_id(), **a, "posted_by": "Kavya Iyer"})
    await db.meta.insert_one({"id": "seed_v1", "at": now_utc().isoformat()})


async def seed_holidays():
    if await db.meta.find_one({"id": "holidays_v1"}):
        return
    for k, name in HOLIDAYS.items():
        await db.holidays.update_one({"date": k, "office_ids": []}, {"$setOnInsert": {"id": new_id(), "date": k, "name": name, "office_ids": [], "created_at": now_utc().isoformat()}}, upsert=True)
    extra = [("2026-09-14", "Ganesh Chaturthi", ["bom"]), ("2026-11-01", "Karnataka Rajyotsava", ["blr"]), ("2026-03-14", "Holi (Delhi NCR)", ["del"])]
    for k, name, offs in extra:
        await db.holidays.update_one({"date": k, "name": name}, {"$setOnInsert": {"id": new_id(), "date": k, "name": name, "office_ids": offs, "created_at": now_utc().isoformat()}}, upsert=True)
    await db.meta.insert_one({"id": "holidays_v1", "at": now_utc().isoformat()})


async def migrate_multitenant_v2():
    """Idempotent non-destructive migration attaching org_id to all existing records + seeding default org & Super Admin."""
    import secrets as _sec
    default_org = {
        "id": DEFAULT_ORG_ID,
        "name": "Clock-iN Technologies Pvt. Ltd.",
        "logo_url": None,
        "category": "IT & Corporate",
        "registration_number": "CIN-U72900KA2023PTC172901",
        "gst_number": "29AABCC1234F1Z5",
        "official_email": "hr@timemark.in",
        "contact_number": "+91 80 4123 4567",
        "registered_address": "Koramangala, Bengaluru 560034",
        "employee_count_estimate": 50,
        "website": "https://clockin.app",
        "timezone": "Asia/Kolkata",
        "joining_code": "CLOCKIN1",
        "status": "active",
        "subscription": {"plan": "enterprise", "max_employees": 500, "status": "active"},
        "attendance_methods": dict(DEFAULT_ATTENDANCE_METHODS),
        "attendance_policy": dict(DEFAULT_ATTENDANCE_POLICY),
        "biometric_api_key": f"ci_bio_{_sec.token_hex(16)}",
        "admin_contact": {"name": "Kavya Iyer", "email": "hr@timemark.in", "phone": "+91 9800000001"},
        "created_at": now_utc().isoformat(),
    }
    await db.organisations.update_one({"id": DEFAULT_ORG_ID}, {"$setOnInsert": default_org}, upsert=True)

    # Secure Super Admin bootstrapping via environment variables only (never hardcode production credentials)
    await bootstrap_superadmin_from_env()

    # Stage 5F.2B: Skip repeated full-collection migration scans on subsequent boots once completed
    force_mig = os.environ.get("FORCE_STARTUP_MIGRATION", "").strip().lower() == "true"
    mig_marker = await db.meta.find_one({"id": "multitenant_v2_migrated"}, {"_id": 0, "id": 1})
    if mig_marker and not force_mig:
        return

    # Quarantine any legacy orphan records missing org_id (NEVER auto-assign unknown ownership)
    for coll_name in ("users", "attendance", "leaves", "regularizations", "claims", "payslips", "announcements", "holidays", "offices", "settings", "files"):
        q: dict = {"org_id": {"$exists": False}}
        if coll_name == "users":
            q["role"] = {"$ne": "super_admin"}
        orphans = await db[coll_name].find(q, NO_ID).to_list(500)
        if orphans:
            for doc in orphans:
                await db.quarantine_orphan_records.update_one(
                    {"source_collection": coll_name, "source_id": doc.get("id")},
                    {"$setOnInsert": {"source_collection": coll_name, "source_id": doc.get("id"), "record": doc, "quarantined_at": now_utc().isoformat()}},
                    upsert=True,
                )
            logger.warning("Quarantined %d orphan document(s) from %s for manual review", len(orphans), coll_name)

    # Safe index migration: create & validate compound org_employee_code_unique BEFORE dropping global employee_code_unique
    try:
        await db.users.create_indexes([
            IndexModel(
                [("org_id", ASCENDING), ("employee_code", ASCENDING)],
                name="org_employee_code_unique",
                unique=True,
                partialFilterExpression={"org_id": {"$type": "string"}},
            )
        ])
        idxs = await db.users.index_information()
        if "org_employee_code_unique" in idxs:
            if "employee_code_unique" in idxs:
                await db.users.drop_index("employee_code_unique")
                logger.info("Dropped legacy global index employee_code_unique after validating org_employee_code_unique")
            if "org_employee_code" in idxs:
                await db.users.drop_index("org_employee_code")
    except Exception as exc:
        logger.error("Index migration error on users: %s", exc)

    # Seed circular geofences from existing offices if none exist for default org
    if await db.geofences.count_documents({"org_id": DEFAULT_ORG_ID}) == 0:
        for o in await db.offices.find({"org_id": DEFAULT_ORG_ID}, NO_ID).to_list(100):
            await db.geofences.insert_one({
                "id": new_id(),
                "org_id": DEFAULT_ORG_ID,
                "name": o["name"],
                "branch_id": o["id"],
                "building": "Main Office",
                "fence_type": "circle",
                "lat": o["lat"],
                "lng": o["lng"],
                "radius_m": o.get("radius_m", 300),
                "polygon": [],
                "scope": "branch",
                "department_ids": [],
                "employee_ids": [],
                "temporary": False,
                "valid_from": None,
                "valid_to": None,
                "on_duty": False,
                "active": True,
                "created_at": now_utc().isoformat(),
            })

    if await db.shifts.count_documents({"org_id": DEFAULT_ORG_ID}) == 0:
        await db.shifts.insert_one({
            "id": new_id(), "org_id": DEFAULT_ORG_ID, "name": "General Shift",
            "shift_start": "09:30", "shift_end": "18:30", "grace_minutes": 15, "break_minutes": 60,
            "is_default": True, "created_at": now_utc().isoformat(),
        })
    if await db.departments.count_documents({"org_id": DEFAULT_ORG_ID}) == 0:
        for dname, dcode in [("Engineering", "ENG"), ("People Ops", "HR"), ("Design", "DES")]:
            await db.departments.insert_one({"id": new_id(), "org_id": DEFAULT_ORG_ID, "name": dname, "code": dcode, "head_user_id": None, "created_at": now_utc().isoformat()})
    await db.meta.update_one(
        {"id": "multitenant_v2_migrated"},
        {"$set": {"id": "multitenant_v2_migrated", "version": 2, "completed_at": now_utc().isoformat()}},
        upsert=True,
    )


async def seed_sunrise_demo():
    """Seed isolated fictional demo institution: Sunrise Institute of Technology (§14)."""
    import secrets as _sec
    oid = "org_sunrise"
    if not await db.organisations.find_one({"id": oid}):
        await db.organisations.insert_one({
            "id": oid,
            "name": "Sunrise Institute of Technology",
            "logo_url": None,
            "category": "School / College",
            "registration_number": "SIT-EDU-2024-001",
            "gst_number": "",
            "official_email": "hr@sunrise.edu",
            "contact_number": "+91 80 2233 4455",
            "registered_address": "Knowledge Park, Bengaluru 560064",
            "employee_count_estimate": 120,
            "website": "https://sunrise.edu",
            "timezone": "Asia/Kolkata",
            "joining_code": "SUNRISE1",
            "status": "active",
            "is_demo": True,
            "subscription": {"plan": "campus", "max_employees": 300, "status": "active"},
            "attendance_methods": dict(DEFAULT_ATTENDANCE_METHODS),
            "attendance_policy": dict(DEFAULT_ATTENDANCE_POLICY),
            "leave_workflow": ["hod", "principal"],
            "biometric_api_key": f"ci_bio_{_sec.token_hex(16)}",
            "admin_contact": {"name": "Meera Nair", "email": "hr@sunrise.edu", "phone": "+91 9845000003"},
            "created_at": now_utc().isoformat(),
        })
        await db.offices.insert_one({
            "id": "sit_main",
            "org_id": oid,
            "name": "Sunrise Main Campus",
            "city": "Bengaluru",
            "address": "Knowledge Park, Bengaluru 560064",
            "lat": 12.9716,
            "lng": 77.5946,
            "radius_m": 300,
            "created_at": now_utc().isoformat(),
        })
        await db.geofences.insert_one({
            "id": new_id(),
            "org_id": oid,
            "name": "Sunrise Main Campus",
            "branch_id": "sit_main",
            "building": "Academic Block A",
            "fence_type": "circle",
            "lat": 12.9716,
            "lng": 77.5946,
            "radius_m": 300,
            "polygon": [],
            "scope": "branch",
            "department_ids": [],
            "employee_ids": [],
            "temporary": False,
            "valid_from": None,
            "valid_to": None,
            "on_duty": False,
            "active": True,
            "created_at": now_utc().isoformat(),
        })
        await db.shifts.insert_one({
            "id": new_id(), "org_id": oid, "name": "Academic Day Shift",
            "shift_start": "09:00", "shift_end": "17:00", "grace_minutes": 15, "break_minutes": 45,
            "is_default": True, "created_at": now_utc().isoformat(),
        })
        for dname, dcode in [("Chemistry", "CHEM"), ("Computer Science", "CSE"), ("Administration", "ADMIN")]:
            await db.departments.insert_one({"id": new_id(), "org_id": oid, "name": dname, "code": dcode, "head_user_id": None, "created_at": now_utc().isoformat()})

    sunrise_users = [
        {"email": "principal@sunrise.edu", "name": "Dr. Rajeshwar Rao", "role": "principal", "roles": ["principal", "employee"], "designation": "Institution Head (Principal)", "department": "Administration", "employee_code": "SIT001", "authorized_departments": ["Chemistry", "Computer Science", "Administration"]},
        {"email": "hr@sunrise.edu", "name": "Meera Nair", "role": "hr_admin", "roles": ["hr_admin", "employee"], "designation": "Human Resources Manager", "department": "Administration", "employee_code": "SIT002", "authorized_departments": ["Chemistry", "Computer Science", "Administration"]},
        {"email": "hod.chem@sunrise.edu", "name": "Dr. Suresh Kulkarni", "role": "hod", "roles": ["hod", "employee"], "designation": "Head of Chemistry Department", "department": "Chemistry", "employee_code": "SIT003", "authorized_departments": ["Chemistry"]},
        {"email": "ananya.chem@sunrise.edu", "name": "Dr. Ananya Sharma", "role": "employee", "roles": ["employee"], "designation": "Assistant Professor, Chemistry", "department": "Chemistry", "employee_code": "SIT004", "authorized_departments": []},
    ]
    for u in sunrise_users:
        if not await db.users.find_one({"email": u["email"]}):
            await db.users.insert_one({
                "id": new_id(),
                "org_id": oid,
                **u,
                "office_id": "sit_main",
                "branch_id": "sit_main",
                "manager_id": None,
                "monthly_gross": 92000,
                "phone": "+91 9876543210",
                "password_hash": hash_pw("Sunrise@123"),
                "joining_date": "2024-06-01",
                "leave_balance": {"casual": 12, "sick": 10, "earned": 18},
                "employee_category": "Faculty",
                "employment_type": "Full-time",
                "employment_status": "Active",
                "active": True,
                "is_demo": True,
                "created_at": now_utc().isoformat(),
            })


api.include_router(organisations.router)
api.include_router(super_admin.router)
api.include_router(employees_ext.router)
api.include_router(smart_attendance.router)
api.include_router(role_dashboards.router)
api.include_router(stage3_institutional.router)
api.include_router(biometric_hw.router)
api.include_router(stage3c_hr_payroll.router)
api.include_router(stage3d_education.router)
api.include_router(phase_a_hrms.router)
api.include_router(privacy_monitoring.router)
api.include_router(employee_auth.router)
app.include_router(api)

_cors_raw = os.environ.get("CORS_ORIGINS", "http://localhost:3000,http://127.0.0.1:3000")
_cors_origins = [o.strip() for o in _cors_raw.split(",") if o.strip() and o.strip() != "*"]
app.add_middleware(
    CORSMiddleware,
    allow_credentials=False,
    allow_origins=_cors_origins or ["http://localhost:3000"],
    allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
    allow_headers=["Authorization", "Content-Type", "X-Biometric-Key"],
    expose_headers=["Content-Disposition"],
)

# Stage 5F.2B / 5F.2D.1: Campus-Wi-Fi-safe rate limiter with optional MongoDB atomic multi-worker store.
# - Verified authenticated JWT traffic is keyed per user (`user:{org}:{sub}`) with a high
#   per-IP safety-net cap so hundreds of employees sharing one campus NAT IP never hit 429.
# - Unauthenticated or invalid-token traffic remains strictly IP-rate-limited.
# - RATE_LIMIT_STORE: "auto" (default: "mongo" if WEB_CONCURRENCY > 1 else "memory"), "mongo", or "memory".
# - If the shared MongoDB store fails, gracefully falls back to the local sliding-window limiter.
_rate_buckets: dict[str, list[float]] = {}
RATE_LIMIT_USER_PER_MIN = max(30, int(os.environ.get("RATE_LIMIT_USER_PER_MIN", "120")))
RATE_LIMIT_UNAUTH_IP_PER_MIN = max(30, int(os.environ.get("RATE_LIMIT_UNAUTH_IP_PER_MIN", "120")))
RATE_LIMIT_AUTH_IP_PER_MIN = max(300, int(os.environ.get("RATE_LIMIT_AUTH_IP_PER_MIN", "3000")))


def _use_shared_mongo_rate_limit() -> bool:
    mode = (os.environ.get("RATE_LIMIT_STORE") or "auto").strip().lower()
    if mode == "mongo":
        return True
    if mode == "memory":
        return False
    try:
        return int(os.environ.get("WEB_CONCURRENCY", "1")) > 1
    except ValueError:
        return False


def _verified_rate_limit_user_key(request: Request) -> Optional[str]:
    auth = request.headers.get("authorization") or ""
    if not auth.lower().startswith("bearer "):
        return None
    tok = auth[7:].strip()
    if not tok:
        return None
    try:
        payload = jwt.decode(tok, JWT_SECRET, algorithms=[JWT_ALG])
        sub = payload.get("sub")
        if not sub:
            return None
        oid = payload.get("org_id") or "global"
        return f"user:{oid}:{sub}"
    except Exception:
        return None


def _check_sliding_window(bucket_key: str, limit: int, now_ts: float) -> bool:
    if len(_rate_buckets) > 10000:
        stale = [k for k, v in _rate_buckets.items() if not v or now_ts - v[-1] >= 60.0]
        for k in stale:
            _rate_buckets.pop(k, None)
    bucket = [t for t in _rate_buckets.get(bucket_key, []) if now_ts - t < 60.0]
    if len(bucket) >= limit:
        _rate_buckets[bucket_key] = bucket
        return False
    bucket.append(now_ts)
    _rate_buckets[bucket_key] = bucket
    return True


async def _check_rate_limit(bucket_key: str, limit: int, now_ts: float) -> bool:
    if not _use_shared_mongo_rate_limit():
        return _check_sliding_window(bucket_key, limit, now_ts)
    window_id = int(now_ts // 60)
    expires_dt = datetime.fromtimestamp((window_id + 2) * 60, tz=timezone.utc)
    try:
        doc = await db.api_rate_limits.find_one_and_update(
            {"key": bucket_key, "window": window_id},
            {"$inc": {"count": 1}, "$setOnInsert": {"expires_at_dt": expires_dt}},
            upsert=True,
            return_document=ReturnDocument.AFTER,
        )
        return int((doc or {}).get("count", 1)) <= limit
    except DuplicateKeyError:
        # Rare race on simultaneous first upsert in a fresh window: retry increment once
        try:
            doc = await db.api_rate_limits.find_one_and_update(
                {"key": bucket_key, "window": window_id},
                {"$inc": {"count": 1}},
                return_document=ReturnDocument.AFTER,
            )
            return int((doc or {}).get("count", 1)) <= limit
        except Exception:
            return _check_sliding_window(bucket_key, limit, now_ts)
    except Exception as exc:
        logger.warning("Shared MongoDB rate-limit fallback to local memory: %s", type(exc).__name__)
        return _check_sliding_window(bucket_key, limit, now_ts)


@app.middleware("http")
async def rate_limit_middleware(request: Request, call_next):
    if request.url.path not in ("/health", "/api/health"):
        ip = get_client_ip(request)
        now_ts = now_utc().timestamp()
        user_key = _verified_rate_limit_user_key(request)
        if user_key:
            # Per-user limit + high-ceiling campus IP abuse safety net
            ok_user, ok_ip = await asyncio.gather(
                _check_rate_limit(user_key, RATE_LIMIT_USER_PER_MIN, now_ts),
                _check_rate_limit(f"authip:{ip}", RATE_LIMIT_AUTH_IP_PER_MIN, now_ts),
            )
            if not ok_user or not ok_ip:
                return Response(content='{"detail":"Rate limit exceeded. Try again shortly."}', status_code=429, media_type="application/json")
        else:
            if not (await _check_rate_limit(f"ip:{ip}", RATE_LIMIT_UNAUTH_IP_PER_MIN, now_ts)):
                return Response(content='{"detail":"Rate limit exceeded. Try again shortly."}', status_code=429, media_type="application/json")
    import time as _t
    from utils.monitoring import record_request_latency, record_system_error
    t0 = _t.perf_counter()
    resp = await call_next(request)
    elapsed_ms = (_t.perf_counter() - t0) * 1000.0
    record_request_latency(elapsed_ms, resp.status_code)
    if resp.status_code >= 500:
        record_system_error(request.url.path, resp.status_code, f"HTTP {resp.status_code}")
    resp.headers.setdefault("X-Content-Type-Options", "nosniff")
    resp.headers.setdefault("X-Frame-Options", "DENY")
    resp.headers.setdefault("Referrer-Policy", "strict-origin-when-cross-origin")
    if IS_PROD:
        resp.headers.setdefault("Strict-Transport-Security", "max-age=31536000; includeSubDomains")
    return resp


_DISALLOWED_BOOTSTRAP_PASSWORDS = {"SuperAdmin@123", "Admin@123", "Password@123", "Welcome@123", "Sunrise@123"}


async def bootstrap_superadmin_from_env() -> None:
    """Create initial Super Admin strictly from environment variables if none exists; never uses hardcoded secrets."""
    existing = await db.users.find_one({"role": "super_admin"}, {"_id": 0, "id": 1})
    if existing:
        return
    sa_email = (os.environ.get("SUPERADMIN_EMAIL") or "").strip().lower()
    sa_password = (os.environ.get("SUPERADMIN_INITIAL_PASSWORD") or "").strip()
    if not sa_email or not sa_password:
        logger.warning(
            "No Super Admin exists and SUPERADMIN_EMAIL/SUPERADMIN_INITIAL_PASSWORD are not set. "
            "Run `python scripts/bootstrap_superadmin.py --bootstrap` to initialize one securely."
        )
        return
    if len(sa_password) < MIN_PASSWORD_LEN or sa_password in _DISALLOWED_BOOTSTRAP_PASSWORDS:
        logger.error("SUPERADMIN_INITIAL_PASSWORD rejected: must be at least %d characters and not a default password.", MIN_PASSWORD_LEN)
        return
    await db.users.insert_one({
        "id": new_id(),
        "org_id": None,
        "email": sa_email,
        "name": (os.environ.get("SUPERADMIN_NAME") or "Clock-iN Platform Owner").strip(),
        "role": "super_admin",
        "designation": "Super Administrator",
        "department": "Platform Operations",
        "employee_code": "SA0001",
        "password_hash": hash_pw(sa_password),
        "token_version": 1,
        "must_change_password": True,
        "active": True,
        "created_at": now_utc().isoformat(),
    })
    logger.info("Bootstrapped initial Super Admin account for %s (must_change_password=True)", sa_email)


@app.on_event("startup")
async def startup():
    app.state.index_task = asyncio.create_task(ensure_indexes())
    demo_enabled = (not IS_PROD) and (os.environ.get("ENABLE_DEMO_ACCOUNTS", "false").strip().lower() == "true")
    try:
        if demo_enabled:
            await seed()
            await seed_holidays()
        await migrate_multitenant_v2()
        if demo_enabled:
            await seed_sunrise_demo()
    except Exception as exc:
        logger.exception("seed/migration failed: %s", exc)
    get_storage()
    validate_jwt_secret_config()
    employee_auth.validate_otp_hmac_config()
    employee_auth.validate_staging_email_restriction_config()


@app.on_event("shutdown")
async def shutdown_db_client():
    app.state.index_task.cancel()
    with suppress(asyncio.CancelledError):
        await app.state.index_task
    client.close()
