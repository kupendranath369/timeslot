import hashlib
import os
import re
import secrets
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Literal, Optional

from fastapi import APIRouter, Depends, File, HTTPException, Request, UploadFile
from fastapi.responses import Response
from pydantic import BaseModel, EmailStr, Field
from starlette.concurrency import run_in_threadpool

from core import (
    NO_ID,
    current_user,
    db,
    hash_pw_async,
    make_token,
    new_id,
    new_joining_code,
    now_utc,
    org_id_of,
    public_user,
    record_audit,
    release_org_employee_slot,
    require_roles,
    reserve_org_employee_slot,
    resolve_user_or_rt,
    today_ist,
)
from routers.employee_auth import MIN_PASSWORD_LEN, _dispatch_institutional_email, _mask_email
from storage import build_org_key, get_storage, read_bounded_upload, validate_file_signature, validate_safe_key

router = APIRouter()

ORG_TYPES = ("College", "University", "School", "Company", "Hospital", "Other")
ALLOWED_LOGO_MIMES = {"image/jpeg", "image/png", "image/webp"}
PIN_RE = re.compile(r"^[0-9A-Za-z\- ]{4,10}$")


def _hash_token(raw: str) -> str:
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def _new_org_id() -> str:
    alphabet = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"
    return "ORG-" + "".join(secrets.choice(alphabet) for _ in range(8))


def _validate_phone(val: str) -> str:
    s = (val or "").strip()
    if not s:
        return ""
    digits = re.sub(r"[\s\-\+\(\)]", "", s)
    if not digits.isdigit() or not (7 <= len(digits) <= 15):
        raise HTTPException(400, "Invalid mobile number. Enter 7 to 15 digits.")
    return s


def _normalize_org_doc(o: dict, emp_count: int = 0, pending_inv: int = 0) -> dict:
    item = {k: v for k, v in o.items() if k not in ("biometric_api_key", "_id")}
    sub = item.get("subscription") or {}
    item["org_type"] = item.get("org_type") or item.get("category") or "Other"
    item["max_employees"] = int(item.get("max_employees") or sub.get("max_employees") or 100)
    item["mobile_number"] = item.get("mobile_number") or item.get("contact_number") or ""
    item["employee_count"] = emp_count
    item["pending_hr_invitations"] = pending_inv
    return item


class CreateOrganisationIn(BaseModel):
    name: str = Field(..., min_length=2, max_length=160)
    org_type: Literal["College", "University", "School", "Company", "Hospital", "Other"] = "Company"
    official_email: EmailStr
    contact_person: str = Field(..., min_length=2, max_length=120)
    mobile_number: str = Field(..., min_length=7, max_length=25)
    address: str = Field(default="", max_length=300)
    city: str = Field(default="", max_length=80)
    state: str = Field(default="", max_length=80)
    pin_code: str = Field(default="", max_length=12)
    max_employees: int = Field(default=100, ge=1, le=1000000)
    status: Literal["active", "pending", "suspended"] = "active"
    logo_url: Optional[str] = Field(default=None, max_length=500)


class OrgAdminActionIn(BaseModel):
    name: Optional[str] = Field(default=None, min_length=2, max_length=160)
    org_type: Optional[Literal["College", "University", "School", "Company", "Hospital", "Other"]] = None
    official_email: Optional[EmailStr] = None
    contact_person: Optional[str] = Field(default=None, min_length=2, max_length=120)
    mobile_number: Optional[str] = Field(default=None, min_length=7, max_length=25)
    address: Optional[str] = Field(default=None, max_length=300)
    city: Optional[str] = Field(default=None, max_length=80)
    state: Optional[str] = Field(default=None, max_length=80)
    pin_code: Optional[str] = Field(default=None, max_length=12)
    max_employees: Optional[int] = Field(default=None, ge=1, le=1000000)
    status: Optional[Literal["pending", "active", "suspended", "rejected"]] = None
    logo_url: Optional[str] = Field(default=None, max_length=500)
    notes: Optional[str] = Field(default=None, max_length=500)


class HrInvitationIn(BaseModel):
    name: str = Field(..., min_length=2, max_length=120)
    email: EmailStr
    mobile_number: str = Field(..., min_length=7, max_length=25)
    employee_code: Optional[str] = Field(default=None, max_length=40)
    expires_in_hours: int = Field(default=24, ge=1, le=168)


class AcceptHrInvitationIn(BaseModel):
    token: str = Field(..., min_length=16, max_length=256)
    password: str = Field(..., min_length=MIN_PASSWORD_LEN, max_length=128)
    confirm_password: str = Field(..., min_length=MIN_PASSWORD_LEN, max_length=128)


# ========================================================================
# 1. SUPER ADMIN DASHBOARD (REAL DATABASE-DRIVEN METRICS)
# ========================================================================


@router.get("/super-admin/overview")
async def platform_overview(user: dict = Depends(require_roles("super_admin"))):
    orgs = await db.organisations.find({}, NO_ID).sort("created_at", -1).to_list(1000)
    total_users = await db.users.count_documents({"role": {"$ne": "super_admin"}})
    active_users = await db.users.count_documents({"role": {"$ne": "super_admin"}, "active": True})
    today = today_ist().isoformat()
    punches_today = await db.attendance.count_documents({"date": today})
    open_tickets = await db.support_tickets.count_documents({"status": {"$in": ["open", "in_progress"]}})

    now_iso = now_utc().isoformat()
    pending_hr_invitations = await db.hr_invitations.count_documents(
        {"status": "pending", "expires_at": {"$gt": now_iso}}
    )

    counts_raw = await db.users.aggregate(
        [{"$match": {"role": {"$ne": "super_admin"}}}, {"$group": {"_id": "$org_id", "count": {"$sum": 1}}}]
    ).to_list(1000)
    count_map = {r["_id"]: r["count"] for r in counts_raw}

    by_status = {"active": 0, "pending": 0, "suspended": 0, "rejected": 0}
    by_type: dict[str, int] = {}
    for o in orgs:
        st = o.get("status", "active")
        by_status[st] = by_status.get(st, 0) + 1
        ot = o.get("org_type") or o.get("category") or "Other"
        by_type[ot] = by_type.get(ot, 0) + 1

    recent_orgs = [
        {
            "id": o["id"],
            "name": o.get("name", ""),
            "org_type": o.get("org_type") or o.get("category") or "Other",
            "status": o.get("status", "active"),
            "city": o.get("city", ""),
            "state": o.get("state", ""),
            "official_email": o.get("official_email", ""),
            "employee_count": count_map.get(o["id"], 0),
            "max_employees": int(o.get("max_employees") or (o.get("subscription") or {}).get("max_employees") or 100),
            "created_at": o.get("created_at", ""),
        }
        for o in orgs[:5]
    ]

    return {
        "total_organisations": len(orgs),
        "active_organisations": by_status.get("active", 0),
        "suspended_organisations": by_status.get("suspended", 0),
        "pending_organisations": by_status.get("pending", 0),
        "organisations_by_status": by_status,
        "organisations_by_type": by_type,
        "total_registered_employees": total_users,
        "total_employees": total_users,
        "active_employees": active_users,
        "pending_hr_invitations": pending_hr_invitations,
        "recently_registered_organisations": recent_orgs,
        "punches_today": punches_today,
        "open_support_tickets": open_tickets,
        "server_time_utc": now_iso,
    }


@router.get("/super-admin/health")
async def platform_health(user: dict = Depends(require_roles("super_admin"))):
    db_stats = await db.command("dbStats")
    meta_backup = await db.meta.find_one({"id": "latest_backup"}, NO_ID)
    latest_backup = None
    backup_status = "not_run"
    backup_bucket = None
    last_backup_error = None
    if meta_backup:
        if meta_backup.get("status") == "failed":
            backup_status = "failed"
            last_backup_error = meta_backup.get("last_error")
        elif meta_backup.get("backup_id"):
            latest_backup = f"{meta_backup['backup_id']} ({meta_backup.get('created_at', '')})"
            backup_bucket = meta_backup.get("backup_bucket")
            backup_status = "ok"
            try:
                created_dt = datetime.fromisoformat(meta_backup["created_at"])
                if now_utc() - created_dt > timedelta(hours=36):
                    backup_status = "stale"
            except Exception:
                pass
    else:
        backup_dir = os.environ.get("BACKUP_DIR")
        if backup_dir and Path(backup_dir).exists():
            files = sorted([p.name for p in Path(backup_dir).glob("*.bson.gz.enc")], reverse=True)
            if files:
                latest_backup = files[0]
                backup_status = "ok"
    return {
        "api_status": "healthy",
        "database_status": "connected",
        "collections": db_stats.get("collections", 0),
        "objects": db_stats.get("objects", 0),
        "data_size_kb": round(db_stats.get("dataSize", 0) / 1024, 1),
        "storage_size_kb": round(db_stats.get("storageSize", 0) / 1024, 1),
        "backup_status": backup_status,
        "latest_backup": latest_backup or "Not run yet",
        "backup_bucket": backup_bucket,
        "last_backup_error": last_backup_error,
        "checked_at": now_utc().isoformat(),
    }


# ========================================================================
# 2. ORGANISATION MANAGEMENT (CREATE, LIST, SEARCH, DETAIL, EDIT, SUSPEND)
# ========================================================================


@router.post("/super-admin/organisations")
async def create_organisation(body: CreateOrganisationIn, user: dict = Depends(require_roles("super_admin"))):
    email_l = body.official_email.strip().lower()
    phone = _validate_phone(body.mobile_number)
    pin = body.pin_code.strip()
    if pin and not PIN_RE.match(pin):
        raise HTTPException(400, "Invalid PIN code format (4-10 alphanumeric characters).")

    if await db.organisations.find_one({"official_email": email_l}, {"_id": 0, "id": 1}):
        raise HTTPException(409, f"An organisation with email '{email_l}' already exists.")

    # Auto-generate unique immutable organisation ID and joining code
    org_id = _new_org_id()
    while await db.organisations.find_one({"id": org_id}, {"_id": 0, "id": 1}):
        org_id = _new_org_id()

    jcode = new_joining_code("CI")
    while await db.organisations.find_one({"joining_code": jcode}, {"_id": 0, "id": 1}):
        jcode = new_joining_code("CI")

    now_iso = now_utc().isoformat()
    doc: dict[str, Any] = {
        "id": org_id,
        "name": body.name.strip(),
        "org_type": body.org_type,
        "category": body.org_type,
        "joining_code": jcode,
        "code": jcode,
        "official_email": email_l,
        "contact_person": body.contact_person.strip(),
        "mobile_number": phone,
        "contact_number": phone,
        "address": body.address.strip(),
        "city": body.city.strip(),
        "state": body.state.strip(),
        "pin_code": pin,
        "max_employees": body.max_employees,
        "status": body.status,
        "active": body.status == "active",
        "logo_url": (body.logo_url or "").strip() or None,
        "logo_key": None,
        "subscription": {"plan": "standard", "max_employees": body.max_employees, "status": "active"},
        "attendance_policy": {
            "policy_version": 2,
            "missed_checkout_action": "flag_for_review",
            "missed_checkout_grace_minutes": 60,
        },
        "created_by": user["id"],
        "created_at": now_iso,
        "activated_at": now_iso if body.status == "active" else None,
    }
    await db.organisations.insert_one(dict(doc))

    # Seed default shift configuration for the new organisation
    await db.shifts.insert_one({
        "id": new_id(),
        "org_id": org_id,
        "name": "General Shift",
        "shift_start": "09:30",
        "shift_end": "18:30",
        "grace_minutes": 15,
        "is_default": True,
        "created_at": now_iso,
    })

    await record_audit(
        org_id,
        user["id"],
        "super_admin_org_created",
        "organisation",
        org_id,
        after={"name": doc["name"], "org_type": doc["org_type"], "max_employees": doc["max_employees"], "status": doc["status"]},
    )
    return _normalize_org_doc(doc, emp_count=0, pending_inv=0)


@router.get("/super-admin/organisations")
async def list_all_organisations(
    status: Optional[str] = None,
    org_type: Optional[str] = None,
    search: Optional[str] = None,
    user: dict = Depends(require_roles("super_admin")),
):
    q: dict[str, Any] = {}
    if status and status != "all":
        q["status"] = status
    if org_type and org_type != "all":
        q["$or"] = [{"org_type": org_type}, {"category": org_type}]
    orgs = await db.organisations.find(q, NO_ID).sort("created_at", -1).to_list(500)

    if search and search.strip():
        needle = search.strip().lower()
        orgs = [
            o
            for o in orgs
            if needle in (o.get("name") or "").lower()
            or needle in (o.get("id") or "").lower()
            or needle in (o.get("joining_code") or "").lower()
            or needle in (o.get("official_email") or "").lower()
            or needle in (o.get("city") or "").lower()
            or needle in (o.get("contact_person") or "").lower()
        ]

    counts_raw = await db.users.aggregate(
        [{"$match": {"role": {"$ne": "super_admin"}}}, {"$group": {"_id": "$org_id", "count": {"$sum": 1}}}]
    ).to_list(1000)
    count_map = {r["_id"]: r["count"] for r in counts_raw}

    now_iso = now_utc().isoformat()
    inv_raw = await db.hr_invitations.aggregate(
        [
            {"$match": {"status": "pending", "expires_at": {"$gt": now_iso}}},
            {"$group": {"_id": "$org_id", "count": {"$sum": 1}}},
        ]
    ).to_list(1000)
    inv_map = {r["_id"]: r["count"] for r in inv_raw}

    return [_normalize_org_doc(o, emp_count=count_map.get(o["id"], 0), pending_inv=inv_map.get(o["id"], 0)) for o in orgs]


@router.get("/super-admin/organisations/{org_id}")
async def get_organisation_detail(org_id: str, user: dict = Depends(require_roles("super_admin"))):
    org = await db.organisations.find_one({"id": org_id}, NO_ID)
    if not org:
        raise HTTPException(404, "Organisation not found")
    emp_count = await db.users.count_documents({"org_id": org_id, "role": {"$ne": "super_admin"}})
    hr_admins = await db.users.find(
        {"org_id": org_id, "role": {"$in": ["hr_admin", "org_admin"]}},
        {"_id": 0, "password_hash": 0, "activation_code": 0},
    ).sort("created_at", -1).to_list(50)

    now_iso = now_utc().isoformat()
    invs = await db.hr_invitations.find({"org_id": org_id}, {"_id": 0, "token_hash": 0}).sort("created_at", -1).to_list(100)
    pending_cnt = 0
    for inv in invs:
        if inv.get("status") == "pending" and inv.get("expires_at", "") <= now_iso:
            inv["effective_status"] = "expired"
        else:
            inv["effective_status"] = inv.get("status", "pending")
        if inv["effective_status"] == "pending":
            pending_cnt += 1

    logs = await db.audit_logs.find({"org_id": org_id}, NO_ID).sort("created_at", -1).to_list(25)
    return {
        "organisation": _normalize_org_doc(org, emp_count=emp_count, pending_inv=pending_cnt),
        "hr_admins": hr_admins,
        "hr_invitations": invs,
        "audit_logs": logs,
    }


@router.patch("/super-admin/organisations/{org_id}")
async def manage_organisation(org_id: str, body: OrgAdminActionIn, user: dict = Depends(require_roles("super_admin"))):
    org = await db.organisations.find_one({"id": org_id}, NO_ID)
    if not org:
        raise HTTPException(404, "Organisation not found")

    upd: dict[str, Any] = {}
    if body.name is not None:
        upd["name"] = body.name.strip()
    if body.org_type is not None:
        upd["org_type"] = body.org_type
        upd["category"] = body.org_type
    if body.official_email is not None:
        email_l = body.official_email.strip().lower()
        dup = await db.organisations.find_one({"official_email": email_l, "id": {"$ne": org_id}}, {"_id": 0, "id": 1})
        if dup:
            raise HTTPException(409, f"Email '{email_l}' is already used by another organisation.")
        upd["official_email"] = email_l
    if body.contact_person is not None:
        upd["contact_person"] = body.contact_person.strip()
    if body.mobile_number is not None:
        phone = _validate_phone(body.mobile_number)
        upd["mobile_number"] = phone
        upd["contact_number"] = phone
    if body.address is not None:
        upd["address"] = body.address.strip()
    if body.city is not None:
        upd["city"] = body.city.strip()
    if body.state is not None:
        upd["state"] = body.state.strip()
    if body.pin_code is not None:
        pin = body.pin_code.strip()
        if pin and not PIN_RE.match(pin):
            raise HTTPException(400, "Invalid PIN code format (4-10 alphanumeric characters).")
        upd["pin_code"] = pin
    if body.logo_url is not None:
        upd["logo_url"] = body.logo_url.strip() or None

    sub = dict(org.get("subscription") or {"plan": "standard", "max_employees": 100, "status": "active"})
    if body.max_employees is not None:
        upd["max_employees"] = body.max_employees
        sub["max_employees"] = body.max_employees
        upd["subscription"] = sub

    prev_status = org.get("status", "active")
    if body.status is not None:
        upd["status"] = body.status
        upd["active"] = body.status == "active"
        if body.status == "active" and not org.get("activated_at"):
            upd["activated_at"] = now_utc().isoformat()
        if body.status == "suspended":
            upd["suspended_at"] = now_utc().isoformat()

    if body.notes is not None:
        upd["super_admin_notes"] = body.notes.strip()

    if not upd:
        raise HTTPException(400, "Nothing to update")

    upd["updated_at"] = now_utc().isoformat()
    await db.organisations.update_one({"id": org_id}, {"$set": upd})

    # Immediate session revocation across the entire organisation upon suspension/rejection
    if body.status in ("suspended", "rejected") and prev_status != body.status:
        await db.users.update_many({"org_id": org_id}, {"$inc": {"token_version": 1}})
    from core import invalidate_org_status_cache
    from services.attendance_service import invalidate_org_cache
    invalidate_org_status_cache(org_id)
    invalidate_org_cache(org_id)

    action_name = "super_admin_org_updated"
    if body.status and body.status != prev_status:
        if body.status == "suspended":
            action_name = "super_admin_org_suspended"
        elif body.status == "active":
            action_name = "super_admin_org_reactivated" if prev_status == "suspended" else "super_admin_org_activated"

    after = await db.organisations.find_one({"id": org_id}, NO_ID)
    await record_audit(org_id, user["id"], action_name, "organisation", org_id, before={"status": prev_status}, after=upd)
    emp_count = await db.users.count_documents({"org_id": org_id, "role": {"$ne": "super_admin"}})
    return _normalize_org_doc(after, emp_count=emp_count)


@router.post("/super-admin/organisations/{org_id}/logo")
async def upload_organisation_logo(org_id: str, file: UploadFile = File(...), user: dict = Depends(require_roles("super_admin"))):
    validate_safe_key(org_id)
    org = await db.organisations.find_one({"id": org_id}, NO_ID)
    if not org:
        raise HTTPException(404, "Organisation not found")
    ct = (file.content_type or "").lower().split(";")[0].strip()
    if ct not in ALLOWED_LOGO_MIMES:
        raise HTTPException(400, "Logo must be a JPG, PNG, or WebP image.")
    raw = await read_bounded_upload(file, 2 * 1024 * 1024)
    verified_ct = validate_file_signature(raw, ct)

    key, ctype = build_org_key(org_id, "logos", user["id"], verified_ct)
    store = get_storage()
    result = await run_in_threadpool(store.put_bytes, key, raw, ctype)
    old_key = org.get("logo_key")

    logo_version = str(int(now_utc().timestamp() * 1000))
    logo_url = f"/api/organisations/{org_id}/logo?v={logo_version}"
    now_iso = now_utc().isoformat()
    await db.organisations.update_one(
        {"id": org_id},
        {
            "$set": {
                "logo_url": logo_url,
                "logo_version": logo_version,
                "logo_key": result["path"],
                "logo_mime": ctype,
                "logo_updated_at": now_iso,
            }
        },
    )
    # Only delete the previous logo AFTER the database update succeeds, so a
    # failed replacement can never destroy the previously working logo.
    if old_key and old_key != result["path"]:
        try:
            await run_in_threadpool(store.delete, old_key)
        except Exception:
            pass
    await record_audit(org_id, user["id"], "super_admin_org_logo_updated", "organisation", org_id)
    return {"logo_url": logo_url, "logo_version": logo_version}


@router.delete("/super-admin/organisations/{org_id}/logo")
async def remove_organisation_logo(org_id: str, user: dict = Depends(require_roles("super_admin"))):
    validate_safe_key(org_id)
    org = await db.organisations.find_one({"id": org_id}, NO_ID)
    if not org:
        raise HTTPException(404, "Organisation not found")
    old_key = org.get("logo_key")
    if old_key:
        store = get_storage()
        try:
            await run_in_threadpool(store.delete, old_key)
        except Exception:
            pass
    now_iso = now_utc().isoformat()
    await db.organisations.update_one(
        {"id": org_id},
        {
            "$set": {
                "logo_url": None,
                "logo_version": None,
                "logo_key": None,
                "logo_mime": None,
                "logo_updated_at": now_iso,
            }
        },
    )
    await record_audit(org_id, user["id"], "super_admin_org_logo_removed", "organisation", org_id)
    return {"ok": True, "logo_url": None, "logo_version": None}


@router.get("/branding/me")
async def get_my_branding(response: Response, user: dict = Depends(current_user)):
    """Return strictly org-isolated branding metadata for the authenticated user."""
    response.headers["Cache-Control"] = "private, no-store"
    if user.get("role") == "super_admin" and not user.get("org_id"):
        return {
            "org_id": None,
            "org_name": "Clock-In",
            "logo_url": None,
            "logo_version": None,
            "has_logo": False,
            "is_super_admin": True,
        }
    oid = org_id_of(user)
    org = await db.organisations.find_one(
        {"id": oid},
        {"_id": 0, "id": 1, "name": 1, "logo_url": 1, "logo_key": 1, "logo_version": 1, "logo_updated_at": 1},
    )
    if not org:
        return {
            "org_id": oid,
            "org_name": "Organisation",
            "logo_url": None,
            "logo_version": None,
            "has_logo": False,
            "is_super_admin": False,
        }
    has_logo = bool(org.get("logo_key") or org.get("logo_url"))
    logo_version = org.get("logo_version")
    logo_url = org.get("logo_url")
    if has_logo and org.get("logo_key") and not logo_url:
        ver = logo_version or "1"
        logo_url = f"/api/organisations/{oid}/logo?v={ver}"
    return {
        "org_id": oid,
        "org_name": org.get("name") or "Organisation",
        "logo_url": logo_url if has_logo else None,
        "logo_version": logo_version if has_logo else None,
        "has_logo": has_logo,
        "is_super_admin": False,
    }


@router.get("/organisations/{org_id}/logo")
async def get_organisation_logo(org_id: str, request: Request):
    validate_safe_key(org_id)
    user = await resolve_user_or_rt(request, scope="org_logo", resource_id=org_id)
    if user.get("role") != "super_admin" and org_id_of(user) != org_id:
        raise HTTPException(403, "Forbidden: you cannot access another organisation's logo")
    org = await db.organisations.find_one({"id": org_id}, {"_id": 0, "logo_key": 1, "logo_mime": 1, "logo_version": 1})
    if not org or not org.get("logo_key"):
        raise HTTPException(404, "Organisation logo not found")
    import hashlib as _hl
    etag = f'"{_hl.sha256(f"logo:{org_id}:{org["logo_key"]}:{org.get("logo_version") or ""}".encode()).hexdigest()[:24]}"'
    cache_headers = {
        "ETag": etag,
        "Cache-Control": "private, max-age=300, must-revalidate",
        "Vary": "Authorization",
        "X-Content-Type-Options": "nosniff",
    }
    inm = (request.headers.get("if-none-match") or "").strip()
    if inm and (inm == etag or inm == f"W/{etag}"):
        return Response(status_code=304, headers=cache_headers)
    store = get_storage()
    data = await run_in_threadpool(store.get_bytes, org["logo_key"])
    return Response(
        content=data,
        media_type=org.get("logo_mime") or "image/png",
        headers=cache_headers,
    )


# ========================================================================
# 3. HR ADMINISTRATOR ONBOARDING & SINGLE-USE SECURE INVITATIONS
# ========================================================================


@router.post("/super-admin/organisations/{org_id}/hr-invitations")
async def create_hr_invitation(org_id: str, body: HrInvitationIn, user: dict = Depends(require_roles("super_admin"))):
    org = await db.organisations.find_one({"id": org_id}, NO_ID)
    if not org:
        raise HTTPException(404, "Organisation not found")
    if org.get("status") == "suspended":
        raise HTTPException(400, "Cannot invite an HR Administrator to a suspended organisation. Reactivate it first.")

    email_l = body.email.strip().lower()
    phone = _validate_phone(body.mobile_number)
    max_emp = int(org.get("max_employees") or (org.get("subscription") or {}).get("max_employees") or 100)

    existing_user = await db.users.find_one({"email": email_l}, NO_ID)
    if existing_user and existing_user.get("org_id") != org_id:
        raise HTTPException(409, f"Email '{email_l}' is already registered under another organisation.")

    now = now_utc()
    now_iso = now.isoformat()
    if existing_user:
        if existing_user.get("password_hash") and existing_user.get("role") in ("hr_admin", "org_admin"):
            raise HTTPException(409, f"{email_l} is already an active HR Administrator for this organisation.")
        hr_user_id = existing_user["id"]
        emp_code = existing_user.get("employee_code") or "HR001"
        await db.users.update_one(
            {"id": hr_user_id, "org_id": org_id},
            {"$set": {"name": body.name.strip(), "phone": phone, "role": "hr_admin", "roles": ["hr_admin", "employee"]}},
        )
    else:
        await reserve_org_employee_slot(org_id)
        emp_code = (body.employee_code or "").strip().upper()
        if not emp_code:
            hr_cnt = await db.users.count_documents({"org_id": org_id, "role": "hr_admin"})
            emp_code = f"HR{hr_cnt + 1:03d}"
            while await db.users.find_one({"org_id": org_id, "employee_code": emp_code}, {"_id": 0, "id": 1}):
                hr_cnt += 1
                emp_code = f"HR{hr_cnt + 1:03d}"
        hr_user_id = new_id()
        try:
            await db.users.insert_one({
                "id": hr_user_id,
                "org_id": org_id,
                "name": body.name.strip(),
                "email": email_l,
                "phone": phone,
                "employee_code": emp_code,
                "role": "hr_admin",
                "roles": ["hr_admin", "employee"],
                "designation": "HR Administrator",
                "department": "Human Resources",
                "password_hash": None,
                "account_status": "pending_registration",
                "auth_activated": False,
                "email_verified": False,
                "token_version": 0,
                "leave_balance": {"casual": 12, "sick": 10, "earned": 15},
                "employment_status": "active",
                "active": True,
                "created_by": user["id"],
                "created_at": now_iso,
            })
        except Exception:
            await release_org_employee_slot(org_id)
            raise

    # Revoke any prior pending invitations for this email in this org
    await db.hr_invitations.update_many(
        {"org_id": org_id, "email": email_l, "status": "pending"},
        {"$set": {"status": "revoked", "revoked_at": now_iso, "revoked_by": user["id"]}},
    )

    raw_token = secrets.token_urlsafe(32)
    inv_id = new_id()
    exp_dt = now + timedelta(hours=body.expires_in_hours)
    inv_doc = {
        "id": inv_id,
        "org_id": org_id,
        "org_name": org["name"],
        "user_id": hr_user_id,
        "employee_code": emp_code,
        "name": body.name.strip(),
        "email": email_l,
        "mobile_number": phone,
        "token_hash": _hash_token(raw_token),
        "status": "pending",
        "expires_at": exp_dt.isoformat(),
        "expires_at_dt": exp_dt,
        "invited_by": user["id"],
        "created_at": now_iso,
        "resent_count": 0,
    }
    await db.hr_invitations.insert_one(dict(inv_doc))

    app_url = (os.environ.get("PUBLIC_APP_URL") or "https://clock-in-a4d85.web.app").rstrip("/")
    activation_link = f"{app_url}/activate-hr?token={raw_token}"
    await _dispatch_institutional_email(
        oid=org_id,
        user_id=hr_user_id,
        to_email=email_l,
        subject=f"Clock-In HR Administrator Invitation — {org['name']}",
        body_text=(
            f"Hello {body.name.strip()},\n\n"
            f"You have been invited as the HR Administrator for {org['name']} on Clock-In.\n"
            f"Employee ID: {emp_code}\n\n"
            f"Use this single-use activation link (expires in {body.expires_in_hours} hours) to set your password and activate your account:\n"
            f"{activation_link}\n\n"
            f"If you did not expect this invitation, please ignore this email."
        ),
        kind="hr_invitation",
        token_id=inv_id,
        raw_secret_for_dev_outbox=raw_token,
    )
    await record_audit(
        org_id,
        user["id"],
        "hr_invitation_sent",
        "hr_invitation",
        inv_id,
        after={"email": _mask_email(email_l), "employee_code": emp_code, "expires_at": exp_dt.isoformat()},
    )
    inv_doc.pop("token_hash", None)
    inv_doc.pop("_id", None)
    inv_doc.pop("expires_at_dt", None)
    inv_doc["effective_status"] = "pending"
    return inv_doc


@router.post("/super-admin/hr-invitations/{inv_id}/resend")
async def resend_hr_invitation(inv_id: str, user: dict = Depends(require_roles("super_admin"))):
    inv = await db.hr_invitations.find_one({"id": inv_id}, NO_ID)
    if not inv:
        raise HTTPException(404, "Invitation not found")
    if inv.get("status") == "accepted":
        raise HTTPException(400, "This invitation has already been accepted.")
    if inv.get("status") == "revoked":
        raise HTTPException(400, "Cannot resend a revoked invitation. Create a new invitation instead.")

    org = await db.organisations.find_one({"id": inv["org_id"]}, NO_ID)
    if not org or org.get("status") == "suspended":
        raise HTTPException(400, "Organisation is not eligible for HR invitations.")

    now = now_utc()
    exp_dt = now + timedelta(hours=24)
    raw_token = secrets.token_urlsafe(32)
    await db.hr_invitations.update_one(
        {"id": inv_id},
        {
            "$set": {
                "token_hash": _hash_token(raw_token),
                "status": "pending",
                "expires_at": exp_dt.isoformat(),
                "expires_at_dt": exp_dt,
                "last_sent_at": now.isoformat(),
            },
            "$inc": {"resent_count": 1},
        },
    )

    app_url = (os.environ.get("PUBLIC_APP_URL") or "https://clock-in-a4d85.web.app").rstrip("/")
    activation_link = f"{app_url}/activate-hr?token={raw_token}"
    await _dispatch_institutional_email(
        oid=inv["org_id"],
        user_id=inv["user_id"],
        to_email=inv["email"],
        subject=f"Reminder: Clock-In HR Administrator Invitation — {org['name']}",
        body_text=(
            f"Hello {inv['name']},\n\n"
            f"A fresh single-use activation link has been issued for your HR Administrator account at {org['name']} (expires in 24 hours):\n"
            f"{activation_link}\n\n"
            f"Previous activation links are no longer valid."
        ),
        kind="hr_invitation",
        token_id=inv_id,
        raw_secret_for_dev_outbox=raw_token,
    )
    await record_audit(inv["org_id"], user["id"], "hr_invitation_resent", "hr_invitation", inv_id)
    updated = await db.hr_invitations.find_one({"id": inv_id}, {"_id": 0, "token_hash": 0, "expires_at_dt": 0})
    updated["effective_status"] = "pending"
    return updated


@router.post("/super-admin/hr-invitations/{inv_id}/revoke")
async def revoke_hr_invitation(inv_id: str, user: dict = Depends(require_roles("super_admin"))):
    inv = await db.hr_invitations.find_one({"id": inv_id}, NO_ID)
    if not inv:
        raise HTTPException(404, "Invitation not found")
    if inv.get("status") == "accepted":
        raise HTTPException(400, "Cannot revoke an already accepted invitation.")

    now_iso = now_utc().isoformat()
    await db.hr_invitations.update_one(
        {"id": inv_id},
        {"$set": {"status": "revoked", "revoked_at": now_iso, "revoked_by": user["id"]}},
    )
    await record_audit(inv["org_id"], user["id"], "hr_invitation_revoked", "hr_invitation", inv_id)
    updated = await db.hr_invitations.find_one({"id": inv_id}, {"_id": 0, "token_hash": 0, "expires_at_dt": 0})
    updated["effective_status"] = "revoked"
    return updated


@router.get("/auth/hr-invitation/{token}")
async def inspect_hr_invitation(token: str):
    """Public validation of an HR Admin activation token (returns non-sensitive metadata only)."""
    tok_hash = _hash_token(token.strip())
    inv = await db.hr_invitations.find_one({"token_hash": tok_hash}, NO_ID)
    if not inv:
        raise HTTPException(400, "This invitation link is invalid.")
    if inv.get("status") == "accepted":
        raise HTTPException(400, "This invitation has already been used. Please sign in.")
    if inv.get("status") == "revoked":
        raise HTTPException(400, "This invitation has been revoked by the platform administrator.")
    if datetime.fromisoformat(inv["expires_at"]) < now_utc():
        raise HTTPException(400, "This invitation link has expired. Ask the Super Admin to resend it.")
    org = await db.organisations.find_one({"id": inv["org_id"]}, {"_id": 0, "name": 1, "status": 1})
    if not org or org.get("status") != "active":
        raise HTTPException(403, "This organisation is currently not active.")
    return {
        "valid": True,
        "org_name": org["name"],
        "name": inv["name"],
        "masked_email": _mask_email(inv["email"]),
        "employee_code": inv.get("employee_code", ""),
        "expires_at": inv["expires_at"],
    }


@router.post("/auth/hr-invitation/accept")
async def accept_hr_invitation(body: AcceptHrInvitationIn):
    """Atomically consume single-use HR invitation token, set 12+ char password, and activate HR Admin account."""
    if body.password != body.confirm_password:
        raise HTTPException(400, "Password and Confirm Password do not match.")
    if len(body.password) < MIN_PASSWORD_LEN:
        raise HTTPException(400, f"Password must be at least {MIN_PASSWORD_LEN} characters long.")

    tok_hash = _hash_token(body.token.strip())
    now = now_utc()
    now_iso = now.isoformat()
    # Pre-check organisation status so suspended orgs do not burn a pending invitation
    preview = await db.hr_invitations.find_one({"token_hash": tok_hash, "status": "pending"}, {"_id": 0, "org_id": 1})
    if preview:
        pre_org = await db.organisations.find_one({"id": preview["org_id"]}, {"_id": 0, "status": 1})
        if not pre_org or pre_org.get("status") != "active":
            raise HTTPException(403, "This organisation is currently suspended or inactive.")

    inv = await db.hr_invitations.find_one_and_update(
        {"token_hash": tok_hash, "status": "pending"},
        {"$set": {"status": "accepted", "accepted_at": now_iso}},
        projection=NO_ID,
    )
    if not inv:
        raise HTTPException(400, "This invitation link is invalid, revoked, or has already been used.")
    if datetime.fromisoformat(inv["expires_at"]) < now:
        await db.hr_invitations.update_one({"id": inv["id"]}, {"$set": {"status": "expired"}})
        raise HTTPException(400, "This invitation link has expired. Ask the Super Admin to resend it.")

    org = await db.organisations.find_one({"id": inv["org_id"]}, {"_id": 0, "id": 1, "name": 1, "status": 1})
    if not org or org.get("status") != "active":
        await db.hr_invitations.update_one(
            {"id": inv["id"], "status": "accepted"},
            {"$set": {"status": "pending"}, "$unset": {"accepted_at": ""}},
        )
        raise HTTPException(403, "This organisation is currently suspended or inactive.")

    await db.users.update_one(
        {"id": inv["user_id"], "org_id": inv["org_id"]},
        {
            "$set": {
                "password_hash": await hash_pw_async(body.password),
                "account_status": "active",
                "auth_activated": True,
                "email_verified": True,
                "active": True,
                "activated_at": now_iso,
            },
            "$inc": {"token_version": 1},
        },
    )
    hr_user = await db.users.find_one({"id": inv["user_id"], "org_id": inv["org_id"]}, NO_ID)
    await record_audit(inv["org_id"], hr_user["id"], "hr_invitation_accepted", "user", hr_user["id"])
    token = make_token(hr_user)
    return {
        "access_token": token,
        "session_token": token,
        "token_type": "bearer",
        "user": public_user(hr_user),
    }


# ========================================================================
# 4. SUPPORT TICKETS, PLATFORM ANNOUNCEMENTS & AUDIT LOGS
# ========================================================================


class SupportTicketIn(BaseModel):
    subject: str = Field(..., min_length=3, max_length=160)
    message: str = Field(..., min_length=5, max_length=1500)
    priority: Literal["low", "medium", "high"] = "medium"
    attachment_url: Optional[str] = Field(default=None, max_length=500)


class TicketUpdateIn(BaseModel):
    status: Literal["open", "in_progress", "resolved", "closed"]
    response: str = Field(default="", max_length=1000)


@router.post("/support/tickets")
async def create_support_ticket(body: SupportTicketIn, user: dict = Depends(current_user)):
    oid = org_id_of(user)
    tid = new_id()
    if body.attachment_url:
        from storage import claim_internal_file_reference, release_internal_file_reference
        await claim_internal_file_reference(db, oid, body.attachment_url, ref_kind="support_attachment", ref_id=tid, require_db_record=False)
    doc = {
        "id": tid,
        "org_id": oid,
        "user_id": user["id"],
        "user_name": user["name"],
        "user_email": user["email"],
        "subject": body.subject.strip(),
        "message": body.message.strip(),
        "priority": body.priority,
        "attachment_url": body.attachment_url,
        "status": "open",
        "response": "",
        "created_at": now_utc().isoformat(),
    }
    try:
        await db.support_tickets.insert_one(dict(doc))
    except Exception:
        if body.attachment_url:
            if not await db.support_tickets.find_one({"id": tid, "org_id": oid}, {"_id": 0, "id": 1}):
                await release_internal_file_reference(db, oid, body.attachment_url, ref_kind="support_attachment", ref_id=tid)
        raise
    doc.pop("_id", None)
    return doc


@router.get("/super-admin/tickets")
async def list_support_tickets(user: dict = Depends(require_roles("super_admin"))):
    return await db.support_tickets.find({}, NO_ID).sort("created_at", -1).to_list(100)


@router.patch("/super-admin/tickets/{tid}")
async def update_support_ticket(tid: str, body: TicketUpdateIn, user: dict = Depends(require_roles("super_admin"))):
    res = await db.support_tickets.update_one(
        {"id": tid},
        {"$set": {"status": body.status, "response": body.response.strip(), "updated_at": now_utc().isoformat(), "handled_by": user["id"]}},
    )
    if not res.matched_count:
        raise HTTPException(404, "Support ticket not found")
    return await db.support_tickets.find_one({"id": tid}, NO_ID)


class PlatformAnnouncementIn(BaseModel):
    title: str = Field(..., min_length=2, max_length=140)
    body: str = Field(..., min_length=3, max_length=1000)


@router.get("/super-admin/announcements")
async def list_platform_announcements(user: dict = Depends(current_user)):
    return await db.platform_announcements.find({}, NO_ID).sort("created_at", -1).to_list(20)


@router.post("/super-admin/announcements")
async def create_platform_announcement(body: PlatformAnnouncementIn, user: dict = Depends(require_roles("super_admin"))):
    doc = {"id": new_id(), "title": body.title.strip(), "body": body.body.strip(), "posted_by": user["name"], "created_at": now_utc().isoformat()}
    await db.platform_announcements.insert_one(dict(doc))
    doc.pop("_id", None)
    return doc


@router.get("/super-admin/audit-logs")
async def platform_audit_logs(limit: int = 80, user: dict = Depends(require_roles("super_admin"))):
    return await db.audit_logs.find({}, NO_ID).sort("created_at", -1).to_list(min(limit, 500))
