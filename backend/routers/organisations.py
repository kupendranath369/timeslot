import secrets
from typing import List, Literal, Optional

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, EmailStr, Field

from core import (
    DEFAULT_ATTENDANCE_METHODS,
    DEFAULT_ATTENDANCE_POLICY,
    NO_ID,
    ORG_CATEGORIES,
    current_user,
    db,
    hash_pw,
    make_token,
    new_id,
    new_joining_code,
    now_utc,
    org_filter,
    org_id_of,
    public_user,
    record_audit,
    require_org_admin,
    today_ist,
)

router = APIRouter()


class BranchSeedIn(BaseModel):
    name: str = Field(..., min_length=2, max_length=120)
    city: str = Field(default="", max_length=80)
    address: str = Field(default="", max_length=250)
    lat: float = 12.9352
    lng: float = 77.6245
    radius_m: int = Field(default=300, ge=30, le=50000)


class OrgRegisterIn(BaseModel):
    name: str = Field(..., min_length=2, max_length=140)
    logo_url: Optional[str] = None
    category: str = Field(default="IT & Corporate", max_length=80)
    registration_number: Optional[str] = Field(default=None, max_length=80)
    gst_number: Optional[str] = Field(default=None, max_length=40)
    official_email: EmailStr
    contact_number: str = Field(..., min_length=6, max_length=30)
    registered_address: str = Field(..., min_length=4, max_length=300)
    branch_locations: List[BranchSeedIn] = Field(default_factory=list)
    employee_count_estimate: int = Field(default=25, ge=1, le=500000)
    website: Optional[str] = Field(default=None, max_length=200)
    timezone: str = Field(default="Asia/Kolkata", max_length=60)
    admin_name: str = Field(..., min_length=2, max_length=100)
    admin_email: EmailStr
    admin_phone: str = Field(default="", max_length=30)
    admin_password: str = Field(..., min_length=8, max_length=72)


class OrgUpdateIn(BaseModel):
    name: Optional[str] = Field(default=None, min_length=2, max_length=140)
    logo_url: Optional[str] = None
    category: Optional[str] = None
    registration_number: Optional[str] = None
    gst_number: Optional[str] = None
    official_email: Optional[EmailStr] = None
    contact_number: Optional[str] = None
    registered_address: Optional[str] = None
    website: Optional[str] = None
    timezone: Optional[str] = None
    attendance_methods: Optional[dict] = None
    attendance_policy: Optional[dict] = None


class JoinByCodeIn(BaseModel):
    joining_code: str = Field(..., min_length=4, max_length=30)
    name: str = Field(..., min_length=2, max_length=100)
    email: EmailStr
    phone: str = Field(default="", max_length=30)
    password: str = Field(..., min_length=8, max_length=72)
    department: str = Field(default="General", max_length=80)
    designation: str = Field(default="Staff", max_length=80)


class InviteIn(BaseModel):
    channel: Literal["email", "mobile", "qr", "joining_code"] = "email"
    target: str = Field(default="", max_length=140)
    role: Literal["employee", "manager", "hr_admin", "org_admin"] = "employee"
    department: str = Field(default="General", max_length=80)
    branch_id: Optional[str] = None


class DepartmentIn(BaseModel):
    name: str = Field(..., min_length=2, max_length=100)
    code: str = Field(default="", max_length=20)
    head_user_id: Optional[str] = None


class ShiftIn(BaseModel):
    name: str = Field(..., min_length=2, max_length=80)
    shift_start: str = Field(..., pattern=r"^\d{2}:\d{2}$")
    shift_end: str = Field(..., pattern=r"^\d{2}:\d{2}$")
    grace_minutes: int = Field(default=15, ge=0, le=120)
    break_minutes: int = Field(default=60, ge=0, le=180)
    is_default: bool = False


@router.get("/organisations/categories")
async def list_categories():
    return {"categories": ORG_CATEGORIES}


@router.post("/organisations/register")
async def register_organisation(body: OrgRegisterIn):
    admin_email = body.admin_email.lower()
    if await db.users.find_one({"email": admin_email}):
        raise HTTPException(400, "An account with this administrator email already exists")

    org_id = f"org_{new_id()[:8]}"
    prefix = "".join(c for c in body.name.upper() if c.isalnum())[:3] or "ORG"
    joining_code = new_joining_code(prefix)
    biometric_api_key = f"ci_bio_{secrets.token_hex(16)}"

    org_doc = {
        "id": org_id,
        "name": body.name.strip(),
        "logo_url": body.logo_url,
        "category": body.category,
        "registration_number": body.registration_number or "",
        "gst_number": body.gst_number or "",
        "official_email": body.official_email.lower(),
        "contact_number": body.contact_number.strip(),
        "registered_address": body.registered_address.strip(),
        "employee_count_estimate": body.employee_count_estimate,
        "website": body.website or "",
        "timezone": body.timezone or "Asia/Kolkata",
        "joining_code": joining_code,
        "status": "pending",  # Activated by Clock-iN Super Admin
        "subscription": {
            "plan": "starter",
            "max_employees": max(50, body.employee_count_estimate),
            "status": "trial",
        },
        "attendance_methods": dict(DEFAULT_ATTENDANCE_METHODS),
        "attendance_policy": dict(DEFAULT_ATTENDANCE_POLICY),
        "biometric_api_key": biometric_api_key,
        "admin_contact": {
            "name": body.admin_name.strip(),
            "email": admin_email,
            "phone": body.admin_phone.strip(),
        },
        "created_at": now_utc().isoformat(),
    }
    await db.organisations.insert_one(dict(org_doc))

    # Create branches (or one default HQ branch)
    branches = body.branch_locations or [
        BranchSeedIn(name=f"{body.name.strip()} HQ", city="", address=body.registered_address.strip())
    ]
    first_branch_id = None
    for idx, b in enumerate(branches):
        bid = f"{org_id}_br{idx + 1}"
        if not first_branch_id:
            first_branch_id = bid
        bdoc = {
            "id": bid,
            "org_id": org_id,
            "name": b.name,
            "city": b.city,
            "address": b.address,
            "lat": b.lat,
            "lng": b.lng,
            "radius_m": b.radius_m,
            "created_at": now_utc().isoformat(),
        }
        await db.offices.insert_one(dict(bdoc))
        # Also create matching circular geofence
        await db.geofences.insert_one(
            {
                "id": new_id(),
                "org_id": org_id,
                "name": b.name,
                "branch_id": bid,
                "building": "Main Campus",
                "fence_type": "circle",
                "lat": b.lat,
                "lng": b.lng,
                "radius_m": b.radius_m,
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
            }
        )

    # Default shift & department
    await db.shifts.insert_one(
        {
            "id": new_id(),
            "org_id": org_id,
            "name": "General Shift",
            "shift_start": "09:30",
            "shift_end": "18:30",
            "grace_minutes": 15,
            "break_minutes": 60,
            "is_default": True,
            "created_at": now_utc().isoformat(),
        }
    )
    await db.departments.insert_one(
        {
            "id": new_id(),
            "org_id": org_id,
            "name": "Administration",
            "code": "ADMIN",
            "head_user_id": None,
            "created_at": now_utc().isoformat(),
        }
    )
    await db.settings.insert_one(
        {
            "id": f"shift:{org_id}",
            "org_id": org_id,
            "shift_start": "09:30",
            "shift_end": "18:30",
            "grace_minutes": 15,
        }
    )

    admin_id = new_id()
    admin_doc = {
        "id": admin_id,
        "org_id": org_id,
        "email": admin_email,
        "name": body.admin_name.strip(),
        "role": "org_admin",
        "designation": "Organisation Administrator",
        "department": "Administration",
        "employee_code": f"{prefix}0001",
        "office_id": first_branch_id,
        "branch_id": first_branch_id,
        "manager_id": None,
        "monthly_gross": 0,
        "phone": body.admin_phone.strip(),
        "password_hash": hash_pw(body.admin_password),
        "joining_date": today_ist().isoformat(),
        "leave_balance": {"casual": 12, "sick": 10, "earned": 18},
        "employment_type": "Full-time",
        "employee_category": "Admin",
        "employment_status": "Active",
        "active": True,
        "created_at": now_utc().isoformat(),
    }
    await db.users.insert_one(dict(admin_doc))
    await record_audit(org_id, admin_id, "organisation_registered", "organisation", org_id, after={"name": org_doc["name"], "status": "pending"})

    return {
        "ok": True,
        "message": "Organisation registered and pending Super Admin activation.",
        "organisation": {k: v for k, v in org_doc.items() if k not in ("_id", "biometric_api_key")},
    }


@router.get("/organisations/by-code/{joining_code}")
async def lookup_org_by_code(joining_code: str):
    org = await db.organisations.find_one(
        {"joining_code": joining_code.strip().upper()},
        {"_id": 0, "id": 1, "name": 1, "logo_url": 1, "category": 1, "status": 1, "joining_code": 1},
    )
    if not org:
        raise HTTPException(404, "No organisation found with that joining code")
    if org.get("status") != "active":
        raise HTTPException(403, f"Organisation '{org['name']}' is not active yet ({org.get('status')})")
    return org


@router.post("/organisations/join")
async def join_organisation(body: JoinByCodeIn):
    code = body.joining_code.strip().upper()
    org = await db.organisations.find_one({"joining_code": code}, NO_ID)
    if not org:
        raise HTTPException(404, "Invalid organisation joining code")
    if org.get("status") != "active":
        raise HTTPException(403, "This organisation is not active yet")
    email = body.email.lower()
    if await db.users.find_one({"email": email}):
        raise HTTPException(400, "An account with this email already exists")

    oid = org["id"]
    count = await db.users.count_documents({"org_id": oid})
    prefix = "".join(c for c in org["name"].upper() if c.isalnum())[:3] or "EMP"
    emp_code = f"{prefix}{1001 + count}"
    first_office = await db.offices.find_one({"org_id": oid}, NO_ID)
    branch_id = first_office["id"] if first_office else None

    user_doc = {
        "id": new_id(),
        "org_id": oid,
        "email": email,
        "name": body.name.strip(),
        "role": "employee",
        "designation": body.designation.strip() or "Staff",
        "department": body.department.strip() or "General",
        "employee_code": emp_code,
        "office_id": branch_id,
        "branch_id": branch_id,
        "manager_id": None,
        "monthly_gross": 50000,
        "phone": body.phone.strip(),
        "password_hash": hash_pw(body.password),
        "joining_date": today_ist().isoformat(),
        "leave_balance": {"casual": 12, "sick": 10, "earned": 18},
        "employment_type": "Full-time",
        "employee_category": "Staff",
        "employment_status": "Active",
        "active": True,
        "created_at": now_utc().isoformat(),
    }
    await db.users.insert_one(dict(user_doc))
    await record_audit(oid, user_doc["id"], "employee_joined_by_code", "user", user_doc["id"], after={"email": email, "employee_code": emp_code})
    return {"token": make_token(user_doc), "user": public_user(user_doc), "organisation": {"id": oid, "name": org["name"]}}


@router.get("/org-admin/organisation")
async def get_my_organisation(user: dict = Depends(current_user)):
    oid = org_id_of(user)
    org = await db.organisations.find_one({"id": oid}, NO_ID)
    if not org:
        raise HTTPException(404, "Organisation not found")
    if user["role"] not in ("hr_admin", "org_admin", "super_admin"):
        org.pop("biometric_api_key", None)
    return org


@router.put("/org-admin/organisation")
async def update_my_organisation(body: OrgUpdateIn, user: dict = Depends(require_org_admin())):
    oid = org_id_of(user)
    upd = {k: v for k, v in body.model_dump().items() if v is not None}
    if not upd:
        raise HTTPException(400, "Nothing to update")
    before = await db.organisations.find_one({"id": oid}, NO_ID)
    if "attendance_methods" in upd:
        merged = {**DEFAULT_ATTENDANCE_METHODS, **(before.get("attendance_methods") or {}), **upd["attendance_methods"]}
        upd["attendance_methods"] = {k: bool(v) for k, v in merged.items() if k in DEFAULT_ATTENDANCE_METHODS}
    if "attendance_policy" in upd:
        upd["attendance_policy"] = {**DEFAULT_ATTENDANCE_POLICY, **(before.get("attendance_policy") or {}), **upd["attendance_policy"]}
    await db.organisations.update_one({"id": oid}, {"$set": upd})
    after = await db.organisations.find_one({"id": oid}, NO_ID)
    await record_audit(oid, user["id"], "organisation_updated", "organisation", oid, before=before, after=after)
    return after


@router.post("/org-admin/organisation/rotate-biometric-key")
async def rotate_biometric_key(user: dict = Depends(require_org_admin())):
    oid = org_id_of(user)
    key = f"ci_bio_{secrets.token_hex(16)}"
    await db.organisations.update_one({"id": oid}, {"$set": {"biometric_api_key": key}})
    return {"biometric_api_key": key}


# --- Branches, Departments, Shifts, Invites ---


@router.get("/org-admin/branches")
async def list_branches(user: dict = Depends(current_user)):
    return await db.offices.find(org_filter(user), NO_ID).to_list(200)


@router.post("/org-admin/branches")
async def create_branch(body: BranchSeedIn, user: dict = Depends(require_org_admin())):
    oid = org_id_of(user)
    bid = f"{oid}_br_{new_id()[:6]}"
    doc = {"id": bid, "org_id": oid, **body.model_dump(), "created_at": now_utc().isoformat()}
    await db.offices.insert_one(dict(doc))
    await db.geofences.insert_one(
        {
            "id": new_id(),
            "org_id": oid,
            "name": body.name,
            "branch_id": bid,
            "building": "Main",
            "fence_type": "circle",
            "lat": body.lat,
            "lng": body.lng,
            "radius_m": body.radius_m,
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
        }
    )
    return {k: v for k, v in doc.items() if k != "_id"}


@router.delete("/org-admin/branches/{bid}")
async def delete_branch(bid: str, user: dict = Depends(require_org_admin())):
    res = await db.offices.delete_one(org_filter(user, {"id": bid}))
    if not res.deleted_count:
        raise HTTPException(404, "Branch not found")
    return {"ok": True}


@router.get("/org-admin/departments")
async def list_departments(user: dict = Depends(current_user)):
    return await db.departments.find(org_filter(user), NO_ID).sort("name", 1).to_list(200)


@router.post("/org-admin/departments")
async def create_department(body: DepartmentIn, user: dict = Depends(require_org_admin())):
    oid = org_id_of(user)
    doc = {"id": new_id(), "org_id": oid, **body.model_dump(), "created_at": now_utc().isoformat()}
    await db.departments.insert_one(dict(doc))
    return {k: v for k, v in doc.items() if k != "_id"}


@router.delete("/org-admin/departments/{did}")
async def delete_department(did: str, user: dict = Depends(require_org_admin())):
    res = await db.departments.delete_one(org_filter(user, {"id": did}))
    if not res.deleted_count:
        raise HTTPException(404, "Department not found")
    return {"ok": True}


@router.get("/org-admin/shifts")
async def list_shifts(user: dict = Depends(current_user)):
    return await db.shifts.find(org_filter(user), NO_ID).sort("name", 1).to_list(100)


@router.post("/org-admin/shifts")
async def create_shift(body: ShiftIn, user: dict = Depends(require_org_admin())):
    oid = org_id_of(user)
    if body.is_default:
        await db.shifts.update_many({"org_id": oid}, {"$set": {"is_default": False}})
    doc = {"id": new_id(), "org_id": oid, **body.model_dump(), "created_at": now_utc().isoformat()}
    await db.shifts.insert_one(dict(doc))
    return {k: v for k, v in doc.items() if k != "_id"}


@router.delete("/org-admin/shifts/{sid}")
async def delete_shift(sid: str, user: dict = Depends(require_org_admin())):
    res = await db.shifts.delete_one(org_filter(user, {"id": sid}))
    if not res.deleted_count:
        raise HTTPException(404, "Shift not found")
    return {"ok": True}


@router.get("/org-admin/invites")
async def list_invites(user: dict = Depends(require_org_admin())):
    org = await db.organisations.find_one({"id": org_id_of(user)}, {"_id": 0, "joining_code": 1, "name": 1})
    invites = await db.invites.find(org_filter(user), NO_ID).sort("created_at", -1).to_list(100)
    return {"joining_code": org.get("joining_code") if org else "", "org_name": org.get("name") if org else "", "invites": invites}


@router.post("/org-admin/invites")
async def create_invite(body: InviteIn, user: dict = Depends(require_org_admin())):
    oid = org_id_of(user)
    org = await db.organisations.find_one({"id": oid}, {"_id": 0, "joining_code": 1, "name": 1})
    token = secrets.token_urlsafe(12)
    doc = {
        "id": new_id(),
        "org_id": oid,
        "channel": body.channel,
        "target": body.target.strip(),
        "role": body.role,
        "department": body.department,
        "branch_id": body.branch_id,
        "invite_token": token,
        "joining_code": org.get("joining_code") if org else "",
        "qr_payload": f"CLOCKIN_JOIN|{org.get('joining_code', '')}|{token}",
        "status": "sent",
        "invited_by": user["id"],
        "created_at": now_utc().isoformat(),
    }
    await db.invites.insert_one(dict(doc))
    return {k: v for k, v in doc.items() if k != "_id"}
