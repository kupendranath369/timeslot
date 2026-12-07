import csv
import io
from pathlib import Path
from typing import List, Literal, Optional

import openpyxl
from fastapi import APIRouter, Depends, File, HTTPException, Request, UploadFile
from fastapi.responses import Response
from pydantic import BaseModel, Field

from core import (
    NO_ID,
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

router = APIRouter()


class EmergencyContactIn(BaseModel):
    name: str = ""
    relation: str = ""
    phone: str = ""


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
    name: Optional[str] = Field(default=None, min_length=2, max_length=100)
    profile_photo_url: Optional[str] = None
    date_of_birth: Optional[str] = None
    gender: Optional[str] = None
    phone: Optional[str] = None
    residential_address: Optional[str] = None
    emergency_contact: Optional[EmergencyContactIn] = None
    # Professional (admin-only fields ignored when self-editing)
    branch_id: Optional[str] = None
    office_id: Optional[str] = None
    department: Optional[str] = None
    designation: Optional[str] = None
    employee_category: Optional[str] = None  # Teaching, Non-Teaching, Staff, Faculty, Worker, Admin
    employment_type: Optional[str] = None  # Full-time, Part-time, Contract, Intern, Visiting
    joining_date: Optional[str] = None
    manager_id: Optional[str] = None
    educational_qualifications: Optional[str] = None
    professional_experience: Optional[str] = None
    shift_id: Optional[str] = None
    employment_status: Optional[Literal["Active", "Probation", "On Notice", "Suspended", "Inactive"]] = None
    monthly_gross: Optional[int] = None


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
    ct = (file.content_type or "").lower()
    if ct not in ALLOWED_IMG:
        raise HTTPException(400, "Please upload a JPG, PNG, or WebP image")
    raw = await file.read()
    if not raw or len(raw) > 3 * 1024 * 1024:
        raise HTTPException(400, "Photo must be under 3 MB")
    AVATAR_DIR.mkdir(parents=True, exist_ok=True)
    ext = ALLOWED_IMG[ct]
    # Remove older avatar extensions for this user
    for old in AVATAR_DIR.glob(f"{user['id']}.*"):
        old.unlink(missing_ok=True)
    dest = AVATAR_DIR / f"{user['id']}.{ext}"
    dest.write_bytes(raw)
    photo_url = f"/me/photo/{user['id']}?v={int(now_utc().timestamp())}"
    await db.users.update_one({"id": user["id"]}, {"$set": {"profile_photo_url": photo_url}})
    return {"profile_photo_url": photo_url}


@router.get("/me/photo/{uid}")
async def get_user_photo(uid: str, request: Request):
    user = await resolve_user_or_rt(request, scope="photo", resource_id=uid)
    # Enforce strict tenant isolation: caller must belong to the same org as uid (or be super_admin)
    if user.get("role") != "super_admin":
        target = await db.users.find_one(org_filter(user, {"id": uid}), {"_id": 0, "id": 1})
        if not target:
            raise HTTPException(403, "You are not authorized to access this profile photo")
    for ext, mime in (("jpg", "image/jpeg"), ("png", "image/png"), ("webp", "image/webp")):
        p = AVATAR_DIR / f"{uid}.{ext}"
        if p.exists():
            return Response(content=p.read_bytes(), media_type=mime, headers={"Cache-Control": "private, no-cache"})
    raise HTTPException(404, "Photo not found")


@router.get("/me/profile")
async def get_my_profile(user: dict = Depends(current_user)):
    org = await db.organisations.find_one({"id": org_id_of(user)}, {"_id": 0, "id": 1, "name": 1, "category": 1, "timezone": 1})
    branch = await db.offices.find_one(org_filter(user, {"id": user.get("branch_id") or user.get("office_id")}), NO_ID)
    shift = None
    if user.get("shift_id"):
        shift = await db.shifts.find_one(org_filter(user, {"id": user["shift_id"]}), NO_ID)
    if not shift:
        shift = await db.shifts.find_one(org_filter(user, {"is_default": True}), NO_ID)
    docs = await db.employee_documents.find(org_filter(user, {"user_id": user["id"]}), NO_ID).sort("created_at", -1).to_list(100)
    return {
        "user": public_user(user),
        "organisation": org,
        "branch": branch,
        "shift": shift,
        "documents": docs,
    }


@router.patch("/me/profile")
async def update_my_profile(body: ExtendedProfileUpdateIn, user: dict = Depends(current_user)):
    # Self-service only allows personal & qualification fields
    allowed = {"name", "profile_photo_url", "date_of_birth", "gender", "phone", "residential_address", "emergency_contact", "educational_qualifications", "professional_experience"}
    raw = {k: v for k, v in body.model_dump().items() if v is not None and k in allowed}
    if not raw:
        raise HTTPException(400, "No editable personal fields provided")
    await db.users.update_one(org_filter(user, {"id": user["id"]}), {"$set": raw})
    updated = await db.users.find_one({"id": user["id"]}, NO_ID)
    return public_user(updated)


@router.get("/org-admin/employees/{eid}/profile")
async def admin_get_employee_profile(eid: str, user: dict = Depends(require_org_admin())):
    emp = await db.users.find_one(org_filter(user, {"id": eid}), NO_ID)
    if not emp:
        raise HTTPException(404, "Employee not found")
    docs = await db.employee_documents.find(org_filter(user, {"user_id": eid}), NO_ID).sort("created_at", -1).to_list(100)
    return {"user": public_user(emp, admin=True), "documents": docs}


@router.patch("/org-admin/employees/{eid}/profile")
async def admin_update_employee_profile(eid: str, body: ExtendedProfileUpdateIn, user: dict = Depends(require_org_admin())):
    emp = await db.users.find_one(org_filter(user, {"id": eid}), NO_ID)
    if not emp:
        raise HTTPException(404, "Employee not found")
    upd = {k: v for k, v in body.model_dump().items() if v is not None}
    if "branch_id" in upd and "office_id" not in upd:
        upd["office_id"] = upd["branch_id"]
    if not upd:
        raise HTTPException(400, "Nothing to update")
    await db.users.update_one(org_filter(user, {"id": eid}), {"$set": upd})
    after = await db.users.find_one({"id": eid}, NO_ID)
    await record_audit(org_id_of(user), user["id"], "employee_profile_updated", "user", eid, after=upd)
    return public_user(after, admin=True)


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
        await db.users.insert_one(dict(doc))
        seen_emails.add(email)
        seen_codes.add(code)
        created.append({"row": idx, "name": name, "email": email, "employee_code": code, "activation_code": doc["activation_code"]})

    await record_audit(oid, user["id"], "employees_bulk_imported", "user", oid, after={"created": len(created), "duplicates": len(duplicates), "errors": len(errors)})
    return {
        "total_rows": len(rows),
        "created_count": len(created),
        "duplicate_count": len(duplicates),
        "error_count": len(errors),
        "created": created,
        "duplicates": duplicates,
        "errors": errors,
    }
