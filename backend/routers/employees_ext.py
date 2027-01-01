import csv
import hashlib
import io
import re
import secrets
from datetime import datetime, timedelta
from pathlib import Path
from typing import List, Literal, Optional

import openpyxl
from fastapi import APIRouter, Depends, File, HTTPException, Request, UploadFile
from fastapi.responses import Response
from pydantic import BaseModel, Field
from starlette.concurrency import run_in_threadpool

from core import (
    NO_ID,
    create_notification,
    current_user,
    db,
    new_activation_code,
    new_id,
    now_utc,
    org_filter,
    org_id_of,
    public_user,
    record_audit,
    require_org_admin,
    resolve_user_or_rt,
    today_ist,
)
from routers.employee_auth import _dispatch_institutional_email
from storage import build_org_key, get_storage, read_bounded_upload, validate_file_signature, validate_safe_key

router = APIRouter()

VALID_PREFIXES = {"Prof.", "Dr.", "Mr.", "Ms.", "Mrs."}
VALID_GENDERS = {"Male", "Female", "Other", "Prefer not to disclose"}
VALID_BLOOD_GROUPS = {
    "A+", "A-", "B+", "B-", "AB+", "AB-", "O+", "O-", "Unknown"
}
VALID_EMPLOYMENT_TYPES = {"Full-time", "Part-time", "Contract", "Intern", "Visiting"}
EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
PIN_RE = re.compile(r"^[0-9A-Za-z\- ]{4,10}$")


def _normalize_blood_group(val: Optional[str]) -> Optional[str]:
    if val is None:
        return None
    s = val.strip()
    if not s:
        return ""
    # Normalize Unicode minus/dashes (U+2212, en-dash, em-dash) to ASCII hyphen
    norm = re.sub(r"[\u2212\u2013\u2014]", "-", s)
    low = re.sub(r"\s+", " ", norm).lower()
    if low in ("unknown", "n/a", "na", "none", "not known", "-"):
        return "Unknown"
    # Accept variants like "o+", "O +ve", "A positive", "ab -ve", "B negative"
    compact = re.sub(r"\s+", "", low)
    compact = compact.replace("positive", "+").replace("+ve", "+")
    compact = compact.replace("negative", "-").replace("-ve", "-")
    canonical = compact.upper()
    if canonical not in VALID_BLOOD_GROUPS:
        raise HTTPException(400, "Invalid blood group selection")
    return canonical


def _normalize_date(val: Optional[str], field_label: str) -> Optional[str]:
    if val is None:
        return None
    s = val.strip()
    if not s:
        return ""
    for fmt in ("%Y-%m-%d", "%d/%m/%Y", "%d-%m-%Y"):
        try:
            return datetime.strptime(s, fmt).strftime("%Y-%m-%d")
        except ValueError:
            continue
    raise HTTPException(400, f"Invalid {field_label} format. Use DD/MM/YYYY or YYYY-MM-DD")


def _validate_phone(val: str, field_label: str) -> str:
    s = val.strip()
    if not s:
        return ""
    digits = re.sub(r"[\s\-\+\(\)]", "", s)
    if not digits.isdigit() or not (7 <= len(digits) <= 15):
        raise HTTPException(400, f"Invalid {field_label}. Enter 7 to 15 digits")
    return s


def _format_address(addr: dict) -> str:
    parts = [
        (addr.get("house_flat") or "").strip(),
        (addr.get("street_locality") or "").strip(),
        (addr.get("city_town_village") or "").strip(),
        (addr.get("district") or "").strip(),
        (addr.get("state") or "").strip(),
    ]
    joined = ", ".join(p for p in parts if p)
    pin = (addr.get("pin_code") or "").strip()
    if pin:
        joined = f"{joined} - {pin}" if joined else pin
    return joined


def _hash_token(raw: str) -> str:
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


class AddressIn(BaseModel):
    house_flat: str = Field(default="", max_length=80)
    street_locality: str = Field(default="", max_length=160)
    city_town_village: str = Field(default="", max_length=100)
    district: str = Field(default="", max_length=100)
    state: str = Field(default="", max_length=100)
    pin_code: str = Field(default="", max_length=12)


class EmergencyContactIn(BaseModel):
    name: str = Field(default="", max_length=100)
    relation: str = Field(default="", max_length=60)
    phone: str = Field(default="", max_length=25)


class EmployeeDocumentIn(BaseModel):
    doc_type: Literal[
        "identity_proof",
        "appointment_letter",
        "educational_certificate",
        "experience_certificate",
        "professional_certification",
        "other",
    ] = "other"
    title: str = Field(..., min_length=2, max_length=140)
    file_url: str = Field(..., min_length=2, max_length=500)
    notes: str = Field(default="", max_length=240)


class ExtendedProfileUpdateIn(BaseModel):
    # Personal
    prefix: Optional[str] = None
    name: Optional[str] = Field(default=None, min_length=2, max_length=100)
    profile_photo_url: Optional[str] = None
    date_of_birth: Optional[str] = None
    gender: Optional[str] = None
    blood_group: Optional[str] = None
    phone: Optional[str] = None
    address: Optional[AddressIn] = None
    residential_address: Optional[str] = None
    emergency_contact: Optional[EmergencyContactIn] = None
    change_reason: Optional[str] = Field(default="", max_length=240)
    # Official / HR-controlled (admin-only; blocked when self-editing)
    email: Optional[str] = None
    employee_code: Optional[str] = None
    branch_id: Optional[str] = None
    office_id: Optional[str] = None
    department: Optional[str] = None
    designation: Optional[str] = None
    employee_category: Optional[str] = None
    employment_type: Optional[str] = None
    joining_date: Optional[str] = None
    manager_id: Optional[str] = None
    educational_qualifications: Optional[str] = None
    professional_experience: Optional[str] = None
    shift_id: Optional[str] = None
    employment_status: Optional[Literal["Active", "Probation", "On Notice", "Suspended", "Inactive"]] = None
    monthly_gross: Optional[int] = None


class ProfileChangeDecisionIn(BaseModel):
    action: Literal["approve", "reject"]
    remarks: str = Field(default="", max_length=300)


class VerifyEmailChangeIn(BaseModel):
    token: str = Field(..., min_length=10, max_length=200)


class TransferEmployeeIn(BaseModel):
    branch_id: Optional[str] = None
    department: Optional[str] = None
    manager_id: Optional[str] = None
    shift_id: Optional[str] = None
    designation: Optional[str] = None
    reason: str = Field(default="", max_length=300)


class StatusToggleIn(BaseModel):
    active: bool
    employment_status: Literal["Active", "Probation", "On Notice", "Suspended", "Inactive"] = "Inactive"
    reason: str = Field(default="", max_length=300)


AVATAR_DIR = Path(__file__).resolve().parent.parent / "uploads" / "avatars"
ALLOWED_IMG = {"image/jpeg": "jpg", "image/png": "png", "image/webp": "webp"}


@router.post("/me/photo")
async def upload_my_photo(file: UploadFile = File(...), user: dict = Depends(current_user)):
    ct = (file.content_type or "").lower().split(";")[0].strip()
    if ct not in ALLOWED_IMG:
        raise HTTPException(400, "Please upload a JPG, PNG, or WebP image")
    raw = await read_bounded_upload(file, 3 * 1024 * 1024)
    verified_ct = validate_file_signature(raw, ct)

    is_sa = user.get("role") == "super_admin" and not user.get("org_id")
    oid = None if is_sa else org_id_of(user)
    storage_scope_org = oid or "platform_superadmin"
    key, ctype = build_org_key(storage_scope_org, "avatars", user["id"], verified_ct)
    store = get_storage()
    result = await run_in_threadpool(store.put_bytes, key, raw, ctype)

    photo_url = f"/me/photo/{user['id']}?v={int(now_utc().timestamp() * 1000)}"
    user_q = {"id": user["id"]} if is_sa else org_filter(user, {"id": user["id"]})
    prev_doc = await db.users.find_one_and_update(
        user_q,
        {
            "$set": {
                "profile_photo_url": photo_url,
                "profile_photo_key": result["path"],
                "profile_photo_mime": ctype,
            }
        },
        projection={"profile_photo_key": 1},
    )
    old_key = (prev_doc or {}).get("profile_photo_key") or user.get("profile_photo_key")
    # Delete the superseded photo only AFTER MongoDB succeeds AND only if it is
    # not the currently referenced photograph (safe under simultaneous replacements).
    if old_key and old_key != result["path"]:
        curr_doc = await db.users.find_one(user_q, {"_id": 0, "profile_photo_key": 1})
        if not curr_doc or curr_doc.get("profile_photo_key") != old_key:
            try:
                await run_in_threadpool(store.delete, old_key)
            except Exception:
                pass
    await record_audit(oid, user["id"], "profile_photo_updated", "user", user["id"])
    return {"profile_photo_url": photo_url}


@router.delete("/me/photo")
async def delete_my_photo(user: dict = Depends(current_user)):
    store = get_storage()
    old_key = user.get("profile_photo_key")
    if old_key:
        try:
            await run_in_threadpool(store.delete, old_key)
        except Exception:
            pass
    for old in AVATAR_DIR.glob(f"{user['id']}.*"):
        old.unlink(missing_ok=True)
    is_sa = user.get("role") == "super_admin" and not user.get("org_id")
    user_q = {"id": user["id"]} if is_sa else org_filter(user, {"id": user["id"]})
    oid = None if is_sa else org_id_of(user)
    await db.users.update_one(
        user_q,
        {"$set": {"profile_photo_url": None, "profile_photo_key": None, "profile_photo_mime": None}},
    )
    await record_audit(oid, user["id"], "profile_photo_removed", "user", user["id"])
    return {"ok": True, "profile_photo_url": None}


@router.get("/me/photo/{uid}")
async def get_user_photo(uid: str, request: Request):
    validate_safe_key(uid)
    user = await resolve_user_or_rt(request, scope="photo", resource_id=uid)
    # Enforce strict tenant isolation: caller must belong to the same org as uid (or be super_admin)
    if user.get("role") != "super_admin":
        target = await db.users.find_one(
            org_filter(user, {"id": uid}),
            {"_id": 0, "id": 1, "profile_photo_key": 1, "profile_photo_mime": 1},
        )
        if not target:
            raise HTTPException(403, "You are not authorized to access this profile photo")
    else:
        target = await db.users.find_one(
            {"id": uid},
            {"_id": 0, "id": 1, "profile_photo_key": 1, "profile_photo_mime": 1},
        )
        if not target:
            raise HTTPException(404, "Photo not found")

    photo_key = target.get("profile_photo_key")
    if photo_key:
        import hashlib as _hl
        etag = f'"{_hl.sha256(f"photo:{uid}:{photo_key}".encode()).hexdigest()[:24]}"'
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
        data = await run_in_threadpool(store.get_bytes, photo_key)
        mime = target.get("profile_photo_mime") or "image/jpeg"
        return Response(content=data, media_type=mime, headers=cache_headers)

    # Read-only legacy local fallback for pre-migration avatars
    for ext, mime in (("jpg", "image/jpeg"), ("png", "image/png"), ("webp", "image/webp")):
        p = AVATAR_DIR / f"{uid}.{ext}"
        if p.exists():
            return Response(
                content=p.read_bytes(),
                media_type=mime,
                headers={"Cache-Control": "private, no-cache", "X-Content-Type-Options": "nosniff"},
            )
    raise HTTPException(404, "Photo not found")


@router.get("/me/profile")
async def get_my_profile(user: dict = Depends(current_user)):
    is_sa = user.get("role") == "super_admin" and not user.get("org_id")
    if is_sa:
        org = None
        branch = None
        shift = None
        docs = []
        pending_reqs = []
    else:
        org = await db.organisations.find_one({"id": org_id_of(user)}, {"_id": 0, "id": 1, "name": 1, "category": 1, "timezone": 1})
        branch = await db.offices.find_one(org_filter(user, {"id": user.get("branch_id") or user.get("office_id")}), NO_ID)
        from services.attendance_service import get_org_tz, resolve_effective_shift
        tz = get_org_tz((org or {}).get("timezone"))
        today_local = now_utc().astimezone(tz).date().isoformat()
        shift = await resolve_effective_shift(org_id_of(user), user, today_local)
        docs = await db.employee_documents.find(org_filter(user, {"user_id": user["id"]}), NO_ID).sort("created_at", -1).to_list(100)
        pending_reqs = (
            await db.profile_change_requests.find(
                org_filter(user, {"user_id": user["id"], "status": "pending"}), NO_ID
            )
            .sort("created_at", -1)
            .to_list(10)
        )
    u_pub = public_user(user, include_masked_pii=True)
    if not u_pub.get("address"):
        u_pub["address"] = {
            "house_flat": "",
            "street_locality": u_pub.get("residential_address") or "",
            "city_town_village": "",
            "district": "",
            "state": "",
            "pin_code": "",
        }
    return {
        "user": u_pub,
        "organisation": org,
        "branch": branch,
        "shift": shift,
        "documents": docs,
        "pending_change_requests": pending_reqs,
    }


OFFICIAL_ONLY_FIELDS = {
    "email",
    "employee_code",
    "branch_id",
    "office_id",
    "department",
    "designation",
    "employee_category",
    "employment_type",
    "joining_date",
    "manager_id",
    "shift_id",
    "employment_status",
    "monthly_gross",
}


@router.patch("/me/profile")
async def update_my_profile(body: ExtendedProfileUpdateIn, user: dict = Depends(current_user)):
    dumped = body.model_dump(exclude_unset=True)
    # Block attempts to modify official HR-controlled fields
    attempted_official = [k for k in dumped.keys() if k in OFFICIAL_ONLY_FIELDS and dumped[k] is not None]

    # Directly self-editable personal fields (all Personal Information saves directly; Official Information remains HR-only)
    raw: dict = {}
    if "name" in dumped and dumped["name"] is not None:
        new_name = dumped["name"].strip()
        if new_name:
            raw["name"] = new_name
    if "date_of_birth" in dumped and dumped["date_of_birth"] is not None:
        raw["date_of_birth"] = _normalize_date(dumped["date_of_birth"], "Date of Birth")
    if "prefix" in dumped and dumped["prefix"] is not None:
        p = dumped["prefix"].strip()
        if p and p not in VALID_PREFIXES:
            raise HTTPException(400, "Invalid prefix selection")
        raw["prefix"] = p
    if "gender" in dumped and dumped["gender"] is not None:
        g = dumped["gender"].strip()
        if g and g not in VALID_GENDERS:
            raise HTTPException(400, "Invalid gender selection")
        raw["gender"] = g
    if "blood_group" in dumped and dumped["blood_group"] is not None:
        raw["blood_group"] = _normalize_blood_group(dumped["blood_group"])
    if "phone" in dumped and dumped["phone"] is not None:
        raw["phone"] = _validate_phone(dumped["phone"], "mobile number")
    if "emergency_contact" in dumped and dumped["emergency_contact"] is not None:
        ec = dumped["emergency_contact"]
        ec_phone = _validate_phone(ec.get("phone") or "", "emergency contact mobile number")
        raw["emergency_contact"] = {
            "name": (ec.get("name") or "").strip(),
            "relation": (ec.get("relation") or "").strip(),
            "phone": ec_phone,
        }
    if "address" in dumped and dumped["address"] is not None:
        ad = dumped["address"]
        pin = (ad.get("pin_code") or "").strip()
        if pin and not PIN_RE.match(pin):
            raise HTTPException(400, "Invalid PIN code format")
        clean_addr = {
            "house_flat": (ad.get("house_flat") or "").strip(),
            "street_locality": (ad.get("street_locality") or "").strip(),
            "city_town_village": (ad.get("city_town_village") or "").strip(),
            "district": (ad.get("district") or "").strip(),
            "state": (ad.get("state") or "").strip(),
            "pin_code": pin,
        }
        raw["address"] = clean_addr
        raw["residential_address"] = _format_address(clean_addr)
    elif "residential_address" in dumped and dumped["residential_address"] is not None:
        raw["residential_address"] = dumped["residential_address"].strip()
    if "educational_qualifications" in dumped and dumped["educational_qualifications"] is not None:
        raw["educational_qualifications"] = dumped["educational_qualifications"].strip()
    if "professional_experience" in dumped and dumped["professional_experience"] is not None:
        raw["professional_experience"] = dumped["professional_experience"].strip()
    if "profile_photo_url" in dumped and dumped["profile_photo_url"] is not None:
        raw["profile_photo_url"] = dumped["profile_photo_url"]

    if attempted_official and not raw:
        raise HTTPException(403, "Official information is read-only and can only be modified by an HR Administrator")
    if not raw:
        raise HTTPException(400, "No editable personal fields provided")

    is_sa = user.get("role") == "super_admin" and not user.get("org_id")
    oid = None if is_sa else org_id_of(user)
    user_q = {"id": user["id"]} if is_sa else org_filter(user, {"id": user["id"]})
    before = {k: user.get(k) for k in raw}
    await db.users.update_one(user_q, {"$set": raw})
    await record_audit(oid, user["id"], "employee_self_profile_updated", "user", user["id"], before=before, after=raw)

    updated = await db.users.find_one({"id": user["id"]}, NO_ID)
    return public_user(updated)


@router.get("/org-admin/employees/{eid}/profile")
async def admin_get_employee_profile(eid: str, user: dict = Depends(require_org_admin())):
    emp = await db.users.find_one(org_filter(user, {"id": eid}), NO_ID)
    if not emp:
        raise HTTPException(404, "Employee not found")
    docs = await db.employee_documents.find(org_filter(user, {"user_id": eid}), NO_ID).sort("created_at", -1).to_list(100)
    u_pub = public_user(emp, admin=True)
    if not u_pub.get("address"):
        u_pub["address"] = {
            "house_flat": "",
            "street_locality": u_pub.get("residential_address") or "",
            "city_town_village": "",
            "district": "",
            "state": "",
            "pin_code": "",
        }
    return {"user": u_pub, "documents": docs}


@router.patch("/org-admin/employees/{eid}/profile")
async def admin_update_employee_profile(eid: str, body: ExtendedProfileUpdateIn, user: dict = Depends(require_org_admin())):
    emp = await db.users.find_one(org_filter(user, {"id": eid}), NO_ID)
    if not emp:
        raise HTTPException(404, "Employee not found")
    oid = org_id_of(user)
    dumped = body.model_dump(exclude_unset=True)
    dumped.pop("change_reason", None)
    upd: dict = {}

    if "prefix" in dumped and dumped["prefix"] is not None:
        p = dumped["prefix"].strip()
        if p and p not in VALID_PREFIXES:
            raise HTTPException(400, "Invalid prefix selection")
        upd["prefix"] = p
    if "name" in dumped and dumped["name"] is not None:
        upd["name"] = dumped["name"].strip()
    if "gender" in dumped and dumped["gender"] is not None:
        g = dumped["gender"].strip()
        if g and g not in VALID_GENDERS:
            raise HTTPException(400, "Invalid gender selection")
        upd["gender"] = g
    if "date_of_birth" in dumped and dumped["date_of_birth"] is not None:
        upd["date_of_birth"] = _normalize_date(dumped["date_of_birth"], "Date of Birth")
    if "joining_date" in dumped and dumped["joining_date"] is not None:
        upd["joining_date"] = _normalize_date(dumped["joining_date"], "Joining Date")
    if "blood_group" in dumped and dumped["blood_group"] is not None:
        upd["blood_group"] = _normalize_blood_group(dumped["blood_group"])
    if "phone" in dumped and dumped["phone"] is not None:
        upd["phone"] = _validate_phone(dumped["phone"], "mobile number")
    if "emergency_contact" in dumped and dumped["emergency_contact"] is not None:
        ec = dumped["emergency_contact"]
        ec_phone = _validate_phone(ec.get("phone") or "", "emergency contact mobile number")
        upd["emergency_contact"] = {
            "name": (ec.get("name") or "").strip(),
            "relation": (ec.get("relation") or "").strip(),
            "phone": ec_phone,
        }
    if "address" in dumped and dumped["address"] is not None:
        ad = dumped["address"]
        pin = (ad.get("pin_code") or "").strip()
        if pin and not PIN_RE.match(pin):
            raise HTTPException(400, "Invalid PIN code format")
        clean_addr = {
            "house_flat": (ad.get("house_flat") or "").strip(),
            "street_locality": (ad.get("street_locality") or "").strip(),
            "city_town_village": (ad.get("city_town_village") or "").strip(),
            "district": (ad.get("district") or "").strip(),
            "state": (ad.get("state") or "").strip(),
            "pin_code": pin,
        }
        upd["address"] = clean_addr
        upd["residential_address"] = _format_address(clean_addr)
    elif "residential_address" in dumped and dumped["residential_address"] is not None:
        upd["residential_address"] = dumped["residential_address"].strip()

    if "employment_type" in dumped and dumped["employment_type"] is not None:
        et = dumped["employment_type"].strip()
        if et and et not in VALID_EMPLOYMENT_TYPES:
            raise HTTPException(400, "Invalid employment type")
        upd["employment_type"] = et

    if "employee_code" in dumped and dumped["employee_code"] is not None:
        new_code = dumped["employee_code"].strip().upper()
        if new_code and new_code != (emp.get("employee_code") or "").upper():
            dup = await db.users.find_one({"org_id": oid, "employee_code": new_code, "id": {"$ne": eid}}, {"_id": 0, "id": 1})
            if dup:
                raise HTTPException(409, "Employee ID already exists in this organisation")
            upd["employee_code"] = new_code

    for passthrough in (
        "profile_photo_url",
        "branch_id",
        "office_id",
        "department",
        "designation",
        "employee_category",
        "manager_id",
        "educational_qualifications",
        "professional_experience",
        "shift_id",
        "employment_status",
        "monthly_gross",
    ):
        if passthrough in dumped and dumped[passthrough] is not None:
            upd[passthrough] = dumped[passthrough]

    if "branch_id" in upd and "office_id" not in upd:
        upd["office_id"] = upd["branch_id"]

    # Institutional email change requires secure verification token
    email_verification = None
    if "email" in dumped and dumped["email"] is not None:
        new_email = dumped["email"].strip().lower()
        if new_email and new_email != (emp.get("email") or "").lower():
            if not EMAIL_RE.match(new_email):
                raise HTTPException(400, "Invalid institutional email address")
            dup_em = await db.users.find_one({"org_id": oid, "email": new_email, "id": {"$ne": eid}}, {"_id": 0, "id": 1})
            if dup_em:
                raise HTTPException(409, "An employee with this email already exists in this organisation")
            raw_token = secrets.token_urlsafe(24)
            now = now_utc()
            exp = now + timedelta(minutes=15)
            await db.auth_tokens.update_many(
                {"user_id": eid, "org_id": oid, "kind": "email_change", "used": False},
                {"$set": {"used": True}},
            )
            token_id = new_id()
            await db.auth_tokens.insert_one(
                {
                    "id": token_id,
                    "kind": "email_change",
                    "org_id": oid,
                    "user_id": eid,
                    "old_email": emp.get("email"),
                    "new_email": new_email,
                    "token_hash": _hash_token(raw_token),
                    "initiated_by": user["id"],
                    "used": False,
                    "expires_at": exp.isoformat(),
                    "expires_at_dt": exp,
                    "created_at": now.isoformat(),
                }
            )
            await _dispatch_institutional_email(
                oid=oid,
                user_id=eid,
                to_email=new_email,
                subject="Verify your new Clock-In institutional email",
                body_text=(
                    f"Hello {emp.get('name', 'Employee')},\n\n"
                    f"Use this single-use verification token to confirm your Clock-In email change to {new_email}:\n"
                    f"{raw_token}\n\nThis token expires in 15 minutes."
                ),
                kind="email_change_verification",
                token_id=token_id,
                raw_secret_for_dev_outbox=raw_token,
            )
            await record_audit(
                oid,
                user["id"],
                "employee_email_change_initiated",
                "user",
                eid,
                before={"email": emp.get("email")},
                after={"pending_email": new_email},
            )
            email_verification = {
                "pending_email": new_email,
                "expires_in_minutes": 15,
                "delivery": "institutional_email",
            }

    if not upd and not email_verification:
        raise HTTPException(400, "Nothing to update")

    if upd:
        before = {k: emp.get(k) for k in upd}
        await db.users.update_one(org_filter(user, {"id": eid}), {"$set": upd})
        await record_audit(oid, user["id"], "employee_profile_updated", "user", eid, before=before, after=upd)

    after = await db.users.find_one({"id": eid}, NO_ID)
    out = public_user(after, admin=True)
    if email_verification:
        out["email_verification"] = email_verification
    return out


@router.post("/org-admin/employees/{eid}/verify-email-change")
async def verify_employee_email_change(eid: str, body: VerifyEmailChangeIn, user: dict = Depends(require_org_admin())):
    oid = org_id_of(user)
    emp = await db.users.find_one(org_filter(user, {"id": eid}), NO_ID)
    if not emp:
        raise HTTPException(404, "Employee not found")
    tok_hash = _hash_token(body.token.strip())
    now = now_utc()
    rec = await db.auth_tokens.find_one_and_update(
        {"org_id": oid, "user_id": eid, "kind": "email_change", "token_hash": tok_hash, "used": False},
        {"$set": {"used": True, "used_at": now.isoformat()}},
        projection=NO_ID,
    )
    if not rec:
        raise HTTPException(400, "Invalid or already used email verification token")
    if rec.get("expires_at", "") < now.isoformat():
        raise HTTPException(400, "Email verification token has expired")
    new_email = rec["new_email"]
    dup = await db.users.find_one({"org_id": oid, "email": new_email, "id": {"$ne": eid}}, {"_id": 0, "id": 1})
    if dup:
        raise HTTPException(409, "Email is already in use by another employee")
    await db.users.update_one(org_filter(user, {"id": eid}), {"$set": {"email": new_email}})
    await record_audit(
        oid,
        user["id"],
        "employee_email_change_verified",
        "user",
        eid,
        before={"email": emp.get("email")},
        after={"email": new_email},
    )
    updated = await db.users.find_one({"id": eid}, NO_ID)
    return public_user(updated, admin=True)


@router.get("/org-admin/profile-change-requests")
async def list_profile_change_requests(status: Optional[str] = "pending", user: dict = Depends(require_org_admin())):
    q: dict = {}
    if status and status != "all":
        q["status"] = status
    items = await db.profile_change_requests.find(org_filter(user, q), NO_ID).sort("created_at", -1).to_list(100)
    return items


@router.post("/org-admin/profile-change-requests/{req_id}/decide")
async def decide_profile_change_request(req_id: str, body: ProfileChangeDecisionIn, user: dict = Depends(require_org_admin())):
    oid = org_id_of(user)
    req = await db.profile_change_requests.find_one(org_filter(user, {"id": req_id}), NO_ID)
    if not req:
        raise HTTPException(404, "Profile change request not found")
    if req.get("status") != "pending":
        raise HTTPException(400, f"Request is already {req.get('status')}")
    now_iso = now_utc().isoformat()
    if body.action == "approve":
        changes = req.get("requested_values") or {}
        if changes:
            await db.users.update_one(org_filter(user, {"id": req["user_id"]}), {"$set": changes})
        await db.profile_change_requests.update_one(
            org_filter(user, {"id": req_id}),
            {"$set": {"status": "approved", "decided_by": user["id"], "remarks": body.remarks.strip(), "updated_at": now_iso}},
        )
        await record_audit(
            oid,
            user["id"],
            "profile_identity_change_approved",
            "user",
            req["user_id"],
            before=req.get("current_values"),
            after=changes,
            meta={"request_id": req_id, "remarks": body.remarks.strip()},
        )
        await create_notification(
            oid,
            req["user_id"],
            "Profile Change Approved",
            "HR has approved and updated your requested profile identity changes.",
            kind="profile_change",
            ref_id=req_id,
        )
    else:
        await db.profile_change_requests.update_one(
            org_filter(user, {"id": req_id}),
            {"$set": {"status": "rejected", "decided_by": user["id"], "remarks": body.remarks.strip(), "updated_at": now_iso}},
        )
        await record_audit(
            oid,
            user["id"],
            "profile_identity_change_rejected",
            "profile_change_request",
            req_id,
            meta={"remarks": body.remarks.strip()},
        )
        await create_notification(
            oid,
            req["user_id"],
            "Profile Change Rejected",
            f"HR declined your profile change request.{f' Reason: {body.remarks.strip()}' if body.remarks.strip() else ''}",
            kind="profile_change",
            ref_id=req_id,
        )
    return await db.profile_change_requests.find_one(org_filter(user, {"id": req_id}), NO_ID)


@router.post("/org-admin/employees/{eid}/documents")
async def add_employee_document(eid: str, body: EmployeeDocumentIn, user: dict = Depends(require_org_admin())):
    emp = await db.users.find_one(org_filter(user, {"id": eid}), NO_ID)
    if not emp:
        raise HTTPException(404, "Employee not found")
    doc = {
        "id": new_id(),
        "org_id": org_id_of(user),
        "user_id": eid,
        **body.model_dump(),
        "uploaded_by": user["id"],
        "created_at": now_utc().isoformat(),
    }
    await db.employee_documents.insert_one(dict(doc))
    return {k: v for k, v in doc.items() if k != "_id"}


@router.post("/me/documents")
async def add_my_document(body: EmployeeDocumentIn, user: dict = Depends(current_user)):
    doc = {
        "id": new_id(),
        "org_id": org_id_of(user),
        "user_id": user["id"],
        **body.model_dump(),
        "uploaded_by": user["id"],
        "created_at": now_utc().isoformat(),
    }
    await db.employee_documents.insert_one(dict(doc))
    return {k: v for k, v in doc.items() if k != "_id"}


@router.post("/org-admin/employees/{eid}/transfer")
async def transfer_employee(eid: str, body: TransferEmployeeIn, user: dict = Depends(require_org_admin())):
    emp = await db.users.find_one(org_filter(user, {"id": eid}), NO_ID)
    if not emp:
        raise HTTPException(404, "Employee not found")
    upd = {}
    if body.branch_id:
        upd["branch_id"] = body.branch_id
        upd["office_id"] = body.branch_id
    if body.department:
        upd["department"] = body.department
    if body.manager_id is not None:
        upd["manager_id"] = body.manager_id or None
    if body.shift_id:
        upd["shift_id"] = body.shift_id
    if body.designation:
        upd["designation"] = body.designation
    if not upd:
        raise HTTPException(400, "Specify at least one transfer field")
    before = {k: emp.get(k) for k in upd}
    await db.users.update_one(org_filter(user, {"id": eid}), {"$set": upd})
    await record_audit(org_id_of(user), user["id"], "employee_transferred", "user", eid, before=before, after=upd, meta={"reason": body.reason})
    return public_user(await db.users.find_one({"id": eid}, NO_ID), admin=True)


@router.post("/org-admin/employees/{eid}/status")
async def set_employee_status(eid: str, body: StatusToggleIn, user: dict = Depends(require_org_admin())):
    if eid == user["id"]:
        raise HTTPException(400, "You cannot deactivate your own account")
    emp = await db.users.find_one(org_filter(user, {"id": eid}), NO_ID)
    if not emp:
        raise HTTPException(404, "Employee not found")
    upd = {"active": body.active, "employment_status": "Active" if body.active else body.employment_status}
    await db.users.update_one(org_filter(user, {"id": eid}), {"$set": upd})
    from routers.stage3c_hr_payroll import invalidate_affected_payroll_drafts
    eff_month = str(emp.get("joining_date") or "")[:7] if body.active else now_utc().date().isoformat()[:7]
    await invalidate_affected_payroll_drafts(org_id_of(user), from_month=eff_month or None, reason="employee_status_changed")
    await record_audit(org_id_of(user), user["id"], "employee_status_changed", "user", eid, before={"active": emp.get("active")}, after=upd, meta={"reason": body.reason})
    return public_user(await db.users.find_one({"id": eid}, NO_ID), admin=True)


@router.get("/org-admin/employees/bulk-template")
async def download_bulk_template(request: Request):
    user = await resolve_user_or_rt(request, scope="bulk_template")
    if user["role"] not in ("hr_admin", "org_admin"):
        raise HTTPException(403, "You don't have access to this resource")
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow([
        "name",
        "email",
        "employee_code",
        "phone",
        "role",
        "department",
        "designation",
        "employee_category",
        "employment_type",
        "joining_date",
        "monthly_gross",
    ])
    w.writerow([
        "Ananya Rao",
        "ananya.rao@example.com",
        "EMP2001",
        "+91 9876543210",
        "employee",
        "Engineering",
        "Software Engineer",
        "Staff",
        "Full-time",
        today_ist().isoformat(),
        "75000",
    ])
    return Response(
        content=buf.getvalue(),
        media_type="text/csv",
        headers={"Content-Disposition": 'attachment; filename="clockin_employees_template.csv"'},
    )


def _parse_rows(filename: str, raw: bytes) -> List[dict]:
    fn = filename.lower()
    if fn.endswith(".xlsx"):
        wb = openpyxl.load_workbook(io.BytesIO(raw), read_only=True, data_only=True)
        ws = wb.active
        rows = list(ws.iter_rows(values_only=True))
        if not rows:
            return []
        headers = [str(h or "").strip().lower() for h in rows[0]]
        out = []
        for r in rows[1:]:
            if not any(r):
                continue
            out.append({headers[i]: ("" if i >= len(r) or r[i] is None else str(r[i]).strip()) for i in range(len(headers))})
        return out
    # Default CSV
    text = raw.decode("utf-8-sig", errors="replace")
    reader = csv.DictReader(io.StringIO(text))
    return [{(k or "").strip().lower(): (v or "").strip() for k, v in row.items()} for row in reader if any((v or "").strip() for v in row.values())]


@router.post("/org-admin/employees/bulk-import")
async def bulk_import_employees(file: UploadFile = File(...), user: dict = Depends(require_org_admin())):
    raw = await file.read()
    if not raw or len(raw) > 5 * 1024 * 1024:
        raise HTTPException(400, "File must be non-empty and under 5 MB")
    try:
        rows = _parse_rows(file.filename or "import.csv", raw)
    except Exception as exc:
        raise HTTPException(400, f"Could not parse file: {exc}")
    if not rows:
        raise HTTPException(400, "No employee rows found in file")

    oid = org_id_of(user)
    first_office = await db.offices.find_one({"org_id": oid}, NO_ID)
    default_branch = first_office["id"] if first_office else None

    existing_emails = {
        u["email"].lower()
        async for u in db.users.find({}, {"_id": 0, "email": 1})
    }
    existing_codes = {
        u["employee_code"].upper()
        async for u in db.users.find({"org_id": oid}, {"_id": 0, "employee_code": 1})
        if u.get("employee_code")
    }

    seen_emails: set[str] = set()
    seen_codes: set[str] = set()
    created, errors, duplicates = [], [], []
    base_count = await db.users.count_documents({"org_id": oid})

    for idx, row in enumerate(rows, start=2):
        name = row.get("name", "").strip()
        email = row.get("email", "").strip().lower()
        code = row.get("employee_code", "").strip().upper()
        if not name or not email or "@" not in email:
            errors.append({"row": idx, "email": email, "error": "Missing or invalid name/email"})
            continue
        if email in existing_emails or email in seen_emails:
            duplicates.append({"row": idx, "email": email, "reason": "Duplicate email"})
            continue
        if not code:
            base_count += 1
            code = f"CI{1000 + base_count}"
        if code in existing_codes or code in seen_codes:
            duplicates.append({"row": idx, "email": email, "employee_code": code, "reason": "Duplicate employee ID"})
            continue

        role = row.get("role", "employee").lower()
        if role not in ("employee", "manager", "hr_admin", "org_admin"):
            role = "employee"
        try:
            gross = int(float(row.get("monthly_gross") or 50000))
        except ValueError:
            gross = 50000

        doc = {
            "id": new_id(),
            "org_id": oid,
            "name": name,
            "email": email,
            "employee_code": code,
            "phone": row.get("phone", ""),
            "role": role,
            "department": row.get("department") or "General",
            "designation": row.get("designation") or "Staff",
            "employee_category": row.get("employee_category") or "Staff",
            "employment_type": row.get("employment_type") or "Full-time",
            "joining_date": row.get("joining_date") or today_ist().isoformat(),
            "monthly_gross": gross,
            "office_id": default_branch,
            "branch_id": default_branch,
            "manager_id": None,
            "password_hash": None,
            "activation_code": new_activation_code(),
            "leave_balance": {"casual": 12, "sick": 10, "earned": 18},
            "employment_status": "Active",
            "active": True,
            "created_at": now_utc().isoformat(),
        }
        from core import release_org_employee_slot, reserve_org_employee_slot
        try:
            await reserve_org_employee_slot(oid)
        except HTTPException as lim_err:
            errors.append({"row": idx, "email": email, "error": lim_err.detail})
            continue
        try:
            await db.users.insert_one(dict(doc))
        except Exception as ins_err:
            await release_org_employee_slot(oid)
            errors.append({"row": idx, "email": email, "error": str(ins_err)[:120]})
            continue
        seen_emails.add(email)
        seen_codes.add(code)
        created.append({"row": idx, "name": name, "email": email, "employee_code": code, "activation_code": doc["activation_code"]})

    await record_audit(oid, user["id"], "employees_bulk_imported", "user", oid, after={"created": len(created), "duplicates": len(duplicates), "errors": len(errors)})
    err_buf = io.StringIO()
    err_w = csv.writer(err_buf)
    err_w.writerow(["Row", "Email", "Employee Code", "Category", "Reason"])
    for d in duplicates:
        err_w.writerow([d.get("row"), d.get("email"), d.get("employee_code", ""), "duplicate", d.get("reason")])
    for e in errors:
        err_w.writerow([e.get("row"), e.get("email"), "", "error", e.get("error")])
    return {
        "total_rows": len(rows),
        "created_count": len(created),
        "duplicate_count": len(duplicates),
        "error_count": len(errors),
        "created": created,
        "duplicates": duplicates,
        "errors": errors,
        "errors_csv": err_buf.getvalue() if (duplicates or errors) else "",
    }
