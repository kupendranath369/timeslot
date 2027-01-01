"""
Clock-In Stage 3C — Complete HR, Leave, Indian Payroll, Expenses & Reports Router.
Covers Parts B, C, E, F, G, H, J, K.
"""
from __future__ import annotations

import calendar
import csv
import hashlib
import io
import json
from datetime import date, timedelta
from decimal import Decimal, InvalidOperation
from typing import Any, Literal, Optional

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from pydantic import BaseModel, Field
from pymongo import ReturnDocument
from pymongo.errors import DuplicateKeyError

from core import (
    MIN_PASSWORD_LEN,
    NO_ID,
    current_user,
    db,
    hash_pw_async,
    new_id,
    now_utc,
    org_filter,
    org_id_of,
    public_user,
    record_audit,
    require_roles,
    resolve_user_or_rt,
)
from services.payroll_service import (
    DEFAULT_PRORATION_POLICY,
    DEFAULT_STATUTORY_CONFIG,
    D,
    compute_employee_payroll_decimal,
    compute_segmented_employee_payroll,
    money,
    normalize_proration_policy,
    render_payslip_pdf_bytes,
)

router = APIRouter()

# ========================================================================
# PART B — EMPLOYEE LIFECYCLE MANAGEMENT (ONBOARD, CONFIRM, EXIT, SENSITIVE)
# ========================================================================


class EmployeeOnboardIn(BaseModel):
    name: str = Field(..., min_length=2, max_length=120)
    email: str = Field(..., min_length=5, max_length=160)
    employee_code: str = Field(..., min_length=2, max_length=40)
    password: str = Field(..., min_length=MIN_PASSWORD_LEN, max_length=128)
    department: str = "General"
    designation: str = "Associate"
    role: Literal["employee", "hod", "manager", "hr_admin", "org_admin", "principal"] = "employee"
    office_id: Optional[str] = None
    manager_id: Optional[str] = None
    hod_id: Optional[str] = None
    joining_date: str = Field(..., pattern=r"^\d{4}-\d{2}-\d{2}$")
    employment_type: Literal["Full-time", "Part-time", "Contract", "Visiting", "Intern"] = "Full-time"
    employee_category: str = "Staff"
    probation_end_date: Optional[str] = None
    phone: Optional[str] = None
    emergency_contact: Optional[dict[str, str]] = None
    bank_details: Optional[dict[str, str]] = None
    pan: Optional[str] = None
    uan: Optional[str] = None
    monthly_gross: float = Field(default=30000.0, ge=0)


class EmployeeExitIn(BaseModel):
    exit_type: Literal["resignation", "termination", "retirement", "contract_end"]
    last_working_day: str = Field(..., pattern=r"^\d{4}-\d{2}-\d{2}$")
    exit_reason: str = Field(..., min_length=3, max_length=500)
    clearance_checklist: dict[str, bool] = Field(
        default_factory=lambda: {"it_assets": False, "id_card": False, "finance_dues": False, "hr_exit_interview": False}
    )


@router.post("/hr/employees/onboard")
async def onboard_employee(
    body: EmployeeOnboardIn,
    user: dict = Depends(require_roles("hr_admin", "org_admin")),
):
    oid = org_id_of(user)
    from core import release_org_employee_slot, reserve_org_employee_slot, validate_new_password
    validate_new_password(body.password)
    email_l = body.email.strip().lower()
    code_u = body.employee_code.strip().upper()
    org = await db.organisations.find_one({"id": oid}, NO_ID) or {}
    leave_pol = _effective_leave_policies(org)
    init_bal = {k: float(v.get("annual_allocation", 0)) for k, v in leave_pol.items() if k != "lwp"}

    await reserve_org_employee_slot(oid)

    from utils.pii_crypto import encrypt_pii_dict, encrypt_pii_str
    doc = {
        "id": new_id(),
        "org_id": oid,
        "name": body.name.strip(),
        "email": email_l,
        "employee_code": code_u,
        "password_hash": await hash_pw_async(body.password),
        "token_version": 0,
        "department": body.department.strip(),
        "designation": body.designation.strip(),
        "role": body.role,
        "roles": [body.role] if body.role == "employee" else [body.role, "employee"],
        "office_id": body.office_id,
        "manager_id": body.manager_id,
        "hod_id": body.hod_id,
        "joining_date": body.joining_date,
        "employment_type": body.employment_type,
        "employee_category": body.employee_category,
        "employment_status": "probation" if body.probation_end_date else "active",
        "probation_end_date": body.probation_end_date,
        "confirmed_at": None if body.probation_end_date else now_utc().isoformat(),
        "phone": body.phone or "",
        "emergency_contact": body.emergency_contact or {},
        "bank_details": encrypt_pii_dict(body.bank_details) if body.bank_details else {},
        "pan": encrypt_pii_str(body.pan) if body.pan else "",
        "uan": encrypt_pii_str(body.uan) if body.uan else "",
        "monthly_gross": body.monthly_gross,
        "leave_balance": init_bal,
        "documents": [],
        "active": True,
        "created_by": user["id"],
        "created_at": now_utc().isoformat(),
    }
    try:
        await db.users.insert_one(dict(doc))
    except DuplicateKeyError:
        await release_org_employee_slot(oid)
        raise HTTPException(409, "Employee email or employee_code already exists in this organisation")

    await invalidate_affected_payroll_drafts(oid, from_month=body.joining_date[:7], reason="employee_onboarded")
    await record_audit(oid, user["id"], "employee_onboard", "user", doc["id"], after={"employee_code": code_u, "department": doc["department"], "status": doc["employment_status"]})
    return public_user(doc, admin=True)


@router.post("/hr/employees/{emp_id}/confirm")
async def confirm_employee_probation(
    emp_id: str,
    user: dict = Depends(require_roles("hr_admin", "org_admin")),
):
    oid = org_id_of(user)
    emp = await db.users.find_one({"id": emp_id, "org_id": oid}, NO_ID)
    if not emp:
        raise HTTPException(404, "Employee not found")
    ts = now_utc().isoformat()
    await db.users.update_one(
        {"id": emp_id, "org_id": oid},
        {"$set": {"employment_status": "active", "confirmed_at": ts}},
    )
    await record_audit(oid, user["id"], "employee_confirm", "user", emp_id, before={"employment_status": emp.get("employment_status")}, after={"employment_status": "active", "confirmed_at": ts})
    return {"ok": True, "user_id": emp_id, "employment_status": "active", "confirmed_at": ts}


@router.post("/hr/employees/{emp_id}/exit")
async def exit_employee(
    emp_id: str,
    body: EmployeeExitIn,
    user: dict = Depends(require_roles("hr_admin", "org_admin")),
):
    """Process resignation/termination with clearance checklist while preserving all historical records."""
    oid = org_id_of(user)
    emp = await db.users.find_one({"id": emp_id, "org_id": oid}, NO_ID)
    if not emp:
        raise HTTPException(404, "Employee not found")
    # Phase A Asset Management integration: check unreturned assets assigned to this employee
    pending_assets = await db.assets.find(
        {"org_id": oid, "assigned_to": emp_id, "status": "assigned"},
        {"_id": 0, "id": 1, "asset_code": 1, "name": 1, "category": 1},
    ).to_list(100)
    checklist = dict(body.clearance_checklist)
    if pending_assets:
        checklist["it_assets"] = False

    exit_record = {
        "exit_type": body.exit_type,
        "last_working_day": body.last_working_day,
        "exit_reason": body.exit_reason.strip(),
        "clearance_checklist": checklist,
        "pending_assets_count": len(pending_assets),
        "pending_assets": pending_assets,
        "cleared": all(checklist.values()) and len(pending_assets) == 0,
        "processed_by": user["id"],
        "processed_at": now_utc().isoformat(),
    }
    # Preserve user document & all historical attendance/leave/payroll records; deactivate login & invalidate tokens
    await db.users.update_one(
        {"id": emp_id, "org_id": oid},
        {
            "$set": {"active": False, "employment_status": "exited", "exit_record": exit_record},
            "$inc": {"token_version": 1},
        },
    )
    await invalidate_affected_payroll_drafts(oid, from_month=body.last_working_day[:7], reason="employee_exited")
    await record_audit(oid, user["id"], "employee_exit", "user", emp_id, after={"exit_type": body.exit_type, "last_working_day": body.last_working_day})
    return {"ok": True, "user_id": emp_id, "employment_status": "exited", "exit_record": exit_record}


@router.get("/hr/employees/{emp_id}/sensitive")
async def get_employee_sensitive_info(
    emp_id: str,
    user: dict = Depends(current_user),
):
    """Bank details, PAN, UAN & emergency contact strictly restricted to self or org HR/Admin."""
    oid = org_id_of(user)
    is_hr = user.get("role") in ("hr_admin", "org_admin")
    if user["id"] != emp_id and not is_hr:
        raise HTTPException(403, "You are not authorised to view another employee's sensitive records")
    emp = await db.users.find_one({"id": emp_id, "org_id": oid}, NO_ID)
    if not emp:
        raise HTTPException(404, "Employee not found")
    await record_audit(
        oid,
        user["id"],
        "sensitive_pii_accessed",
        "user",
        emp_id,
        meta={"self_access": user["id"] == emp_id, "actor_role": user.get("role")},
    )
    from utils.pii_crypto import decrypt_pii_dict, decrypt_pii_str
    return {
        "user_id": emp["id"],
        "employee_code": emp.get("employee_code"),
        "bank_details": decrypt_pii_dict(emp.get("bank_details")),
        "pan": decrypt_pii_str(emp.get("pan")),
        "uan": decrypt_pii_str(emp.get("uan")),
        "emergency_contact": emp.get("emergency_contact") or {},
    }


# ========================================================================
# PART C — CONFIGURABLE LEAVE POLICIES, ACCRUAL, OVERLAP GUARD & CALENDAR
# ========================================================================

DEFAULT_LEAVE_POLICIES: dict[str, dict[str, Any]] = {
    "casual": {"label": "Casual Leave", "annual_allocation": 12, "monthly_accrual": 1.0, "carry_forward_max": 0, "paid": True, "requires_document": False, "enabled": True},
    "sick": {"label": "Sick Leave", "annual_allocation": 10, "monthly_accrual": 0.83, "carry_forward_max": 5, "paid": True, "requires_document": False, "enabled": True},
    "earned": {"label": "Earned Leave", "annual_allocation": 15, "monthly_accrual": 1.25, "carry_forward_max": 30, "paid": True, "requires_document": False, "enabled": True},
    "maternity": {"label": "Maternity Leave", "annual_allocation": 182, "monthly_accrual": 0.0, "carry_forward_max": 0, "paid": True, "requires_document": True, "enabled": True},
    "paternity": {"label": "Paternity Leave", "annual_allocation": 15, "monthly_accrual": 0.0, "carry_forward_max": 0, "paid": True, "requires_document": False, "enabled": True},
    "comp_off": {"label": "Compensatory Off", "annual_allocation": 0, "monthly_accrual": 0.0, "carry_forward_max": 5, "paid": True, "requires_document": False, "enabled": True},
    "lwp": {"label": "Leave Without Pay", "annual_allocation": 365, "monthly_accrual": 0.0, "carry_forward_max": 0, "paid": False, "requires_document": False, "enabled": True},
    "half_day": {"label": "Half-Day Leave", "annual_allocation": 12, "monthly_accrual": 0.0, "carry_forward_max": 0, "paid": True, "requires_document": False, "enabled": True},
    "short_leave": {"label": "Short Leave", "annual_allocation": 12, "monthly_accrual": 0.0, "carry_forward_max": 0, "paid": True, "requires_document": False, "enabled": True},
    "on_duty": {"label": "On Duty", "annual_allocation": 30, "monthly_accrual": 0.0, "carry_forward_max": 0, "paid": True, "requires_document": False, "enabled": True},
    "academic": {"label": "Academic Leave", "annual_allocation": 15, "monthly_accrual": 0.0, "carry_forward_max": 0, "paid": True, "requires_document": False, "enabled": True},
}


def _effective_leave_policies(org: dict) -> dict[str, dict[str, Any]]:
    custom = org.get("leave_policies") or {}
    merged = {k: dict(v) for k, v in DEFAULT_LEAVE_POLICIES.items()}
    for k, v in custom.items():
        if isinstance(v, dict):
            merged[k] = {**merged.get(k, {"label": k.title(), "paid": True}), **v}
    return merged


class LeaveApplyV2In(BaseModel):
    leave_type: str = Field(..., min_length=2, max_length=40)
    from_date: str = Field(..., pattern=r"^\d{4}-\d{2}-\d{2}$")
    to_date: str = Field(..., pattern=r"^\d{4}-\d{2}-\d{2}$")
    half_day: bool = False
    reason: str = Field(..., min_length=3, max_length=500)
    document_path: Optional[str] = None


@router.get("/hr/leave-policies")
async def get_leave_policies(user: dict = Depends(current_user)):
    oid = org_id_of(user)
    org = await db.organisations.find_one({"id": oid}, NO_ID) or {}
    return _effective_leave_policies(org)


@router.put("/hr/leave-policies")
async def update_leave_policies(
    policies: dict[str, dict[str, Any]],
    user: dict = Depends(require_roles("hr_admin", "org_admin")),
):
    oid = org_id_of(user)
    org = await db.organisations.find_one({"id": oid}, NO_ID) or {}
    before = _effective_leave_policies(org)
    await db.organisations.update_one({"id": oid}, {"$set": {"leave_policies": policies}})
    await record_audit(oid, user["id"], "update_leave_policies", "organisation", oid, before=before, after=policies)
    return {"ok": True, "leave_policies": _effective_leave_policies({"leave_policies": policies})}


@router.post("/hr/leave-policies/accrue")
async def run_monthly_leave_accrual(
    month: str = Query(..., pattern=r"^\d{4}-\d{2}$"),
    user: dict = Depends(require_roles("hr_admin", "org_admin")),
):
    """Idempotent monthly leave accrual respecting carry-forward caps."""
    oid = org_id_of(user)
    try:
        await db.leave_accrual_runs.insert_one({"id": new_id(), "org_id": oid, "month": month, "run_by": user["id"], "created_at": now_utc().isoformat()})
    except DuplicateKeyError:
        raise HTTPException(409, f"Leave accrual for {month} has already been processed")

    org = await db.organisations.find_one({"id": oid}, NO_ID) or {}
    policies = _effective_leave_policies(org)
    emps = await db.users.find({"org_id": oid, "active": True, "role": {"$ne": "super_admin"}}, NO_ID).to_list(2000)
    updated = 0
    for emp in emps:
        bal = dict(emp.get("leave_balance") or {})
        for cat, cfg in policies.items():
            acc = float(cfg.get("monthly_accrual", 0))
            if acc <= 0:
                continue
            cur = float(bal.get(cat, 0))
            cap = float(cfg.get("annual_allocation", 0)) + float(cfg.get("carry_forward_max", 0))
            nxt = round(cur + acc, 2)
            bal[cat] = min(nxt, cap) if cap > 0 else nxt
        await db.users.update_one({"id": emp["id"], "org_id": oid}, {"$set": {"leave_balance": bal}})
        updated += 1
    await record_audit(oid, user["id"], "monthly_leave_accrual", "leave_policy", month, meta={"employees_updated": updated})
    return {"ok": True, "month": month, "employees_updated": updated}


@router.post("/hr/leaves/apply")
async def apply_leave_v2(body: LeaveApplyV2In, user: dict = Depends(current_user)):
    """Policy-aware leave application with holiday exclusion, overlap prevention & balance validation."""
    oid = org_id_of(user)
    d1 = date.fromisoformat(body.from_date)
    d2 = date.fromisoformat(body.to_date)
    if d2 < d1:
        raise HTTPException(400, "to_date cannot precede from_date")
    if body.half_day and d1 != d2:
        raise HTTPException(400, "Half-day leave must be for a single date")

    org = await db.organisations.find_one({"id": oid}, NO_ID) or {}
    policies = _effective_leave_policies(org)
    cat = body.leave_type.strip().lower()
    if cat not in policies:
        raise HTTPException(400, f"Unknown leave category '{cat}'")
    pol = policies[cat]
    if pol.get("requires_document") and not body.document_path:
        raise HTTPException(400, f"Supporting document is required for {pol.get('label', cat)}")

    # Prevent overlapping pending/approved leaves
    overlap = await db.leaves.find_one(
        {
            "org_id": oid,
            "user_id": user["id"],
            "status": {"$nin": ["rejected", "cancelled"]},
            "from_date": {"$lte": body.to_date},
            "to_date": {"$gte": body.from_date},
        },
        NO_ID,
    )
    if overlap:
        raise HTTPException(409, f"Overlapping leave request already exists ({overlap['from_date']} to {overlap['to_date']})")

    # Count working days using the resolved institutional & shift working calendar + campus-aware holidays
    from services.attendance_service import (
        get_org_attendance_bundle,
        is_weekly_off_date,
        merge_shift_policy,
        resolve_effective_shift,
    )
    _, _, _, org_pol = await get_org_attendance_bundle(oid, user.get("office_id"), org_doc=org)
    hol_docs = await db.holidays.find({"org_id": oid, "date": {"$gte": body.from_date, "$lte": body.to_date}}, NO_ID).to_list(200)
    user_office_id = user.get("office_id")
    hol_set: set[str] = set()
    for h in hol_docs:
        h_oids = h.get("office_ids") or []
        h_off = h.get("office_id")
        if (not h_oids and not h_off) or (user_office_id and (user_office_id in h_oids or user_office_id == h_off)):
            hol_set.add(h["date"])

    if body.half_day:
        days = 0.5
    else:
        days = 0.0
        cur = d1
        while cur <= d2:
            d_str = cur.isoformat()
            if d_str not in hol_set:
                eff_shift = await resolve_effective_shift(oid, user, d_str)
                eff_pol, _ = merge_shift_policy(org_pol, eff_shift, cur)
                if not is_weekly_off_date(cur, eff_pol):
                    days += 1.0
            cur += timedelta(days=1)
        if days <= 0:
            raise HTTPException(400, "Selected range contains no working days")

    # Balance check for paid categories (Comp-Off uses the auditable FEFO credit ledger!)
    leave_id = new_id()
    comp_off_allocs: list[dict[str, Any]] = []
    if cat == "comp_off":
        from services.comp_off_service import reserve_comp_off_for_leave
        comp_off_allocs = await reserve_comp_off_for_leave(oid, user["id"], leave_id, days, leave_end_date=body.to_date)
    elif pol.get("paid", True):
        avail = float((user.get("leave_balance") or {}).get(cat, 0))
        if days > avail:
            raise HTTPException(400, f"Insufficient {pol.get('label', cat)} balance ({avail} available, {days} requested)")

    doc = {
        "id": leave_id,
        "org_id": oid,
        "user_id": user["id"],
        "user_name": user.get("name"),
        "department": user.get("department", "General"),
        "leave_type": cat,
        "from_date": body.from_date,
        "to_date": body.to_date,
        "half_day": body.half_day,
        "days": days,
        "paid": bool(pol.get("paid", True)),
        "reason": body.reason.strip(),
        "document_path": body.document_path,
        "status": "pending",
        "approver_id": user.get("manager_id") or user.get("hod_id"),
        "comp_off_allocations": comp_off_allocs if cat == "comp_off" else None,
        "created_at": now_utc().isoformat(),
        "updated_at": now_utc().isoformat(),
    }
    await db.leaves.insert_one(dict(doc))
    await record_audit(oid, user["id"], "apply_leave", "leave", doc["id"], after={"leave_type": cat, "days": days, "from": body.from_date, "to": body.to_date})
    return doc


@router.get("/hr/leaves/department-calendar")
async def department_leave_calendar(
    month: str = Query(..., pattern=r"^\d{4}-\d{2}$"),
    user: dict = Depends(require_roles("hod", "manager", "hr_admin", "org_admin", "principal")),
):
    oid = org_id_of(user)
    q: dict[str, Any] = {
        "org_id": oid,
        "status": {"$in": ["approved", "pending", "pending_hod", "pending_hr", "pending_principal"]},
        "$or": [{"from_date": {"$regex": f"^{month}"}}, {"to_date": {"$regex": f"^{month}"}}],
    }
    if user.get("role") == "hod":
        q["department"] = user.get("department")
    items = await db.leaves.find(q, NO_ID).sort("from_date", 1).to_list(500)
    return {"month": month, "items": items}


# ========================================================================
# PARTS E & F — CONFIGURABLE INDIAN PAYROLL, REVISIONS, LOCKING & PDF
# ========================================================================


class StatutoryConfigIn(BaseModel):
    effective_from: str = Field(..., pattern=r"^\d{4}-\d{2}-\d{2}$")
    epf_enabled: bool = True
    epf_employee_pct: str = "12.00"
    epf_employer_pct: str = "12.00"
    epf_wage_ceiling: str = "15000.00"
    esi_enabled: bool = True
    esi_employee_pct: str = "0.75"
    esi_employer_pct: str = "3.25"
    esi_wage_ceiling: str = "21000.00"
    pt_enabled: bool = True
    pt_slabs: list[dict[str, str]] = Field(default_factory=lambda: DEFAULT_STATUTORY_CONFIG["pt_slabs"])
    tds_enabled: bool = True
    overtime_hourly_multiplier: str = "1.50"
    standard_monthly_days: int = Field(default=30, ge=20, le=31)
    standard_daily_hours: int = Field(default=8, ge=4, le=12)


class AdditionalAllowanceIn(BaseModel):
    name: str = Field(..., min_length=1, max_length=80)
    amount: str = "0.00"
    taxable: bool = True


class SalaryBreakupTemplateIn(BaseModel):
    id: Optional[str] = None
    name: str = Field(..., min_length=2, max_length=80)
    basic_pct: str = "50.00"
    hra_pct: str = "25.00"
    da_pct: str = "0.00"
    special_allowance_pct: str = "25.00"


class SalaryStructureIn(BaseModel):
    effective_from: str = Field(..., pattern=r"^\d{4}-\d{2}-\d{2}$")
    basic: str = "0.00"
    hra: str = "0.00"
    da: str = "0.00"
    special_allowance: str = "0.00"
    other_earnings: str = "0.00"
    additional_allowances: list[AdditionalAllowanceIn] = Field(default_factory=list)
    default_incentive: str = "0.00"
    epf_applicable: bool = True
    esi_applicable: bool = True
    pt_applicable: bool = True
    tds_monthly: str = "0.00"
    salary_advance_deduction: str = "0.00"
    other_deductions: str = "0.00"
    revision_reason: Optional[str] = None
    entry_mode: Literal["gross_template", "detailed"] = "detailed"
    template_name: Optional[str] = None
    expected_version: Optional[int] = Field(default=None, ge=0)


_MAX_SALARY_COMPONENT = Decimal("100000000.00")


def _parse_nonneg_money(val: Any, field_name: str) -> Decimal:
    raw = str(val).strip() if val is not None else "0.00"
    if raw == "":
        return Decimal("0.00")
    try:
        dec = Decimal(raw)
    except (InvalidOperation, ValueError):
        raise HTTPException(400, f"Invalid monetary value for {field_name}")
    if not dec.is_finite():
        raise HTTPException(400, f"Invalid monetary value for {field_name}")
    if dec < Decimal("0.00"):
        raise HTTPException(400, f"{field_name} cannot be negative")
    if dec > _MAX_SALARY_COMPONENT:
        raise HTTPException(400, f"{field_name} exceeds maximum allowed limit")
    return money(dec)


def _month_bounds(month: str) -> tuple[str, str]:
    y, m = map(int, month.split("-"))
    last_day = calendar.monthrange(y, m)[1]
    return f"{y:04d}-{m:02d}-01", f"{y:04d}-{m:02d}-{last_day:02d}"


def _resolve_salary_for_month(
    emp: dict[str, Any],
    month: str,
    current_struct: Optional[dict[str, Any]],
    revisions: list[dict[str, Any]],
) -> tuple[dict[str, Any], dict[str, Any]]:
    """
    Resolve the authoritative salary structure applicable to a payroll month (YYYY-MM).
    Respects effective_from dates across historical, current, mid-month, and future revisions.
    Returns (structure_dict, metadata_dict).
    """
    month_start, month_end = _month_bounds(month)
    snapshot_revs = [
        r for r in (revisions or [])
        if r.get("effective_from") and "basic" in r
    ]
    eligible = [r for r in snapshot_revs if str(r["effective_from"]) <= month_end]
    eligible.sort(key=lambda r: (str(r.get("effective_from") or ""), str(r.get("created_at") or "")), reverse=True)

    if eligible:
        chosen = eligible[0]
        eff = str(chosen["effective_from"])
        mid_month = month_start < eff <= month_end
        warnings: list[str] = []
        if mid_month:
            warnings.append(f"Mid-month salary revision effective {eff} — verify proration if required")
        return chosen, {
            "salary_configured": True,
            "salary_source": "revision",
            "applicable_revision_id": chosen.get("id"),
            "applicable_effective_from": eff,
            "applicable_revision_reason": chosen.get("reason"),
            "mid_month_revision": mid_month,
            "salary_warnings": warnings,
        }

    # Backward compatibility: legacy salary_structures doc without component snapshot in revisions
    if current_struct and str(current_struct.get("effective_from") or "0000-01-01") <= month_end:
        eff = str(current_struct.get("effective_from") or "")
        mid_month = bool(eff) and (month_start < eff <= month_end)
        warnings = []
        if mid_month:
            warnings.append(f"Mid-month salary revision effective {eff} — verify proration if required")
        return current_struct, {
            "salary_configured": True,
            "salary_source": "structure",
            "applicable_revision_id": current_struct.get("id"),
            "applicable_effective_from": eff or None,
            "applicable_revision_reason": current_struct.get("revision_reason"),
            "mid_month_revision": mid_month,
            "salary_warnings": warnings,
        }

    # Check if only future-dated revisions exist for this payroll month
    future_revs = sorted(
        [r for r in snapshot_revs if str(r["effective_from"]) > month_end],
        key=lambda r: str(r["effective_from"]),
    )
    future_eff = (
        str(future_revs[0]["effective_from"])
        if future_revs
        else (
            str(current_struct["effective_from"])
            if current_struct and str(current_struct.get("effective_from") or "") > month_end
            else None
        )
    )

    mg = money(D(emp.get("monthly_gross", 30000)))
    basic = money(mg * D("0.50"))
    hra = money(mg * D("0.25"))
    special = money(mg - basic - hra)
    fallback = {
        "basic": str(basic),
        "hra": str(hra),
        "da": "0.00",
        "special_allowance": str(special),
        "other_earnings": "0.00",
        "epf_applicable": True,
        "esi_applicable": True,
        "pt_applicable": True,
    }
    if future_eff:
        return fallback, {
            "salary_configured": False,
            "salary_source": "fallback_future_revision_pending",
            "applicable_revision_id": None,
            "applicable_effective_from": None,
            "applicable_revision_reason": None,
            "mid_month_revision": False,
            "salary_warnings": [
                f"Configured salary is effective from {future_eff} (after {month}); profile fallback gross used for {month}"
            ],
        }
    return fallback, {
        "salary_configured": False,
        "salary_source": "fallback_unconfigured",
        "applicable_revision_id": None,
        "applicable_effective_from": None,
        "applicable_revision_reason": None,
        "mid_month_revision": False,
        "salary_warnings": ["Salary structure not configured — using profile monthly gross fallback"],
    }


class PayrollRunIn(BaseModel):
    month: str = Field(..., pattern=r"^\d{4}-\d{2}$")
    bonuses: dict[str, str] = Field(default_factory=dict)
    incentives: dict[str, str] = Field(default_factory=dict)
    lop_overrides: dict[str, float] = Field(default_factory=dict)
    overtime_overrides: dict[str, float] = Field(default_factory=dict)


class PayrollAdjustmentIn(BaseModel):
    user_id: str
    amount_delta: str
    reason: str = Field(..., min_length=3, max_length=300)


@router.get("/payroll/statutory-config")
async def get_statutory_config(user: dict = Depends(require_roles("hr_admin", "org_admin", "principal"))):
    oid = org_id_of(user)
    org = await db.organisations.find_one({"id": oid}, NO_ID) or {}
    return {**DEFAULT_STATUTORY_CONFIG, **(org.get("payroll_statutory_config") or {})}


class StatutoryValidateIn(BaseModel):
    reviewer_notes: str = Field(..., min_length=5, max_length=500)
    reviewer_name: Optional[str] = None
    reviewer_qualification: str = "Chartered Accountant / Payroll Specialist"


_STATUTORY_META_KEYS = {
    "statutory_validated",
    "validated_by",
    "validated_by_name",
    "validated_at",
    "reviewer_notes",
    "reviewer_qualification",
    "config_version",
    "config_version_hash",
    "validated_config_version",
    "validated_config_version_hash",
    "compliance_notice",
}


def _statutory_config_hash(cfg: dict[str, Any]) -> str:
    merged = {**DEFAULT_STATUTORY_CONFIG, **(cfg or {})}
    rules_only = {k: v for k, v in merged.items() if k not in _STATUTORY_META_KEYS}
    payload = json.dumps(rules_only, sort_keys=True, default=str)
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()[:16]


def _is_isolated_demo_org(org: dict[str, Any]) -> bool:
    if org.get("is_demo_org") is False:
        return False
    if org.get("is_demo_org") is True:
        return True
    if str(org.get("environment") or "").lower() in ("demo", "test", "sandbox"):
        return True
    slug = str(org.get("slug") or "").lower()
    code = str(org.get("code") or "").upper()
    if any(slug.startswith(p) for p in ("demo", "test", "e2e", "qa", "sandbox", "perf", "3c", "3d", "3e", "stage3")):
        return True
    if any(k in slug for k in ("-test-", "-demo-", "-sandbox-")):
        return True
    if code in ("DEMO", "TEST", "SANDBOX", "CLOCKIN"):
        return True
    return False


@router.post("/payroll/statutory-config/validate")
async def validate_statutory_config(
    body: StatutoryValidateIn,
    user: dict = Depends(require_roles("org_admin", "hr_admin")),
):
    """Authorised sign-off confirming the exact statutory payroll configuration version has been professionally reviewed."""
    oid = org_id_of(user)
    org = await db.organisations.find_one({"id": oid}, NO_ID) or {}
    base_cfg = {**DEFAULT_STATUTORY_CONFIG, **(org.get("payroll_statutory_config") or {})}
    ver = int(base_cfg.get("config_version") or 1)
    ver_hash = _statutory_config_hash(base_cfg)
    cfg = {
        **base_cfg,
        "config_version": ver,
        "config_version_hash": ver_hash,
        "statutory_validated": True,
        "validated_config_version": ver,
        "validated_config_version_hash": ver_hash,
        "validated_by": user["id"],
        "validated_by_name": (body.reviewer_name or user.get("name") or "").strip(),
        "reviewer_qualification": body.reviewer_qualification.strip(),
        "validated_at": now_utc().isoformat(),
        "reviewer_notes": body.reviewer_notes.strip(),
    }
    await db.organisations.update_one({"id": oid}, {"$set": {"payroll_statutory_config": cfg}})
    await record_audit(
        oid,
        user["id"],
        "validate_statutory_config",
        "payroll_config",
        oid,
        after={
            "statutory_validated": True,
            "validated_config_version": ver,
            "validated_config_version_hash": ver_hash,
            "reviewer_qualification": cfg["reviewer_qualification"],
            "reviewer_notes": body.reviewer_notes.strip(),
        },
    )
    return {"ok": True, "statutory_config": cfg}


@router.put("/payroll/statutory-config")
async def update_statutory_config(
    body: StatutoryConfigIn,
    user: dict = Depends(require_roles("hr_admin", "org_admin")),
):
    oid = org_id_of(user)
    org = await db.organisations.find_one({"id": oid}, NO_ID) or {}
    prev = org.get("payroll_statutory_config") or {}
    next_ver = int(prev.get("config_version") or 1) + 1
    raw_cfg = body.model_dump()
    ver_hash = _statutory_config_hash(raw_cfg)
    cfg = {
        **raw_cfg,
        "config_version": next_ver,
        "config_version_hash": ver_hash,
        "statutory_validated": False,
        "validated_config_version": None,
        "validated_config_version_hash": None,
        "validated_by": None,
        "validated_at": None,
        "compliance_notice": DEFAULT_STATUTORY_CONFIG["compliance_notice"],
    }
    await db.organisations.update_one({"id": oid}, {"$set": {"payroll_statutory_config": cfg}})
    await record_audit(oid, user["id"], "update_statutory_config", "payroll_config", oid, after={"config_version": next_ver, "config_version_hash": ver_hash, "statutory_validated": False})
    return {"ok": True, "statutory_config": cfg}


class ProrationPolicyIn(BaseModel):
    proration_method: Literal["calendar_days", "working_days", "fixed_divisor"] = "calendar_days"
    fixed_divisor_days: int = Field(default=30, ge=20, le=31)
    mid_month_revision_confirmed: bool = False


@router.get("/payroll/proration-policy")
async def get_proration_policy(user: dict = Depends(require_roles("hr_admin", "org_admin", "principal"))):
    oid = org_id_of(user)
    org = await db.organisations.find_one({"id": oid}, NO_ID) or {}
    return normalize_proration_policy(org.get("payroll_proration_policy"))


@router.put("/payroll/proration-policy")
async def update_proration_policy(
    body: ProrationPolicyIn,
    user: dict = Depends(require_roles("hr_admin", "org_admin")),
):
    oid = org_id_of(user)
    org = await db.organisations.find_one({"id": oid}, NO_ID) or {}
    prev = normalize_proration_policy(org.get("payroll_proration_policy"))
    ts = now_utc().isoformat()
    nxt = normalize_proration_policy({
        **prev,
        "proration_method": body.proration_method,
        "fixed_divisor_days": body.fixed_divisor_days,
        "mid_month_revision_confirmed": body.mid_month_revision_confirmed,
        "policy_version": int(prev.get("policy_version") or 1) + 1,
        "updated_by": user["id"],
        "updated_by_name": user.get("name"),
        "updated_at": ts,
    })
    await db.organisations.update_one({"id": oid}, {"$set": {"payroll_proration_policy": nxt}})
    stale_res = await db.payroll_runs.update_many(
        {"org_id": oid, "locked": {"$ne": True}, "published": {"$ne": True}},
        {
            "$set": {
                "status": "draft",
                "stale_draft": True,
                "stale_reason": "payroll_proration_policy_changed",
                "stale_updated_at": ts,
            }
        },
    )
    await record_audit(
        oid,
        user["id"],
        "update_payroll_proration_policy",
        "payroll_config",
        oid,
        before=prev,
        after=nxt,
        meta={"stale_drafts_flagged": stale_res.modified_count},
    )
    return {"ok": True, "proration_policy": nxt, "stale_drafts_flagged": stale_res.modified_count}


def _fallback_structure_from_profile(emp: dict[str, Any]) -> dict[str, Any]:
    mg = money(D(emp.get("monthly_gross", 30000)))
    basic = money(mg * D("0.50"))
    hra = money(mg * D("0.25"))
    special = money(mg - basic - hra)
    return {
        "basic": str(basic),
        "hra": str(hra),
        "da": "0.00",
        "special_allowance": str(special),
        "other_earnings": "0.00",
        "epf_applicable": True,
        "esi_applicable": True,
        "pt_applicable": True,
    }


def _build_employee_salary_segments(
    emp: dict[str, Any],
    month: str,
    current_struct: Optional[dict[str, Any]],
    revisions: list[dict[str, Any]],
    *,
    mid_month_confirmed: bool = False,
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """
    Build contiguous effective-dated salary segments for `emp` within `month` (YYYY-MM),
    respecting joining_date, last_working_day / exit_record, multiple revisions in one month,
    future revisions (excluded), and explicit missing-historical-revision warnings.
    """
    month_start_s, month_end_s = _month_bounds(month)
    m_start = date.fromisoformat(month_start_s)
    m_end = date.fromisoformat(month_end_s)

    elig_start = m_start
    elig_end = m_end
    warnings: list[str] = []

    join_s = str(emp.get("joining_date") or "").strip()
    if len(join_s) == 10:
        try:
            j_d = date.fromisoformat(join_s)
            if j_d > elig_start:
                elig_start = j_d
        except ValueError:
            pass

    exit_s = str(
        emp.get("last_working_day")
        or (emp.get("exit_record") or {}).get("last_working_day")
        or ""
    ).strip()
    if len(exit_s) == 10:
        try:
            e_d = date.fromisoformat(exit_s)
            if e_d < elig_end:
                elig_end = e_d
        except ValueError:
            pass

    full_month_employed = (elig_start == m_start and elig_end == m_end)
    if elig_start > elig_end:
        return [], {
            "salary_configured": current_struct is not None,
            "salary_source": "not_employed_in_period",
            "applicable_revision_id": None,
            "applicable_effective_from": None,
            "applicable_revision_reason": None,
            "mid_month_revision": False,
            "full_month_employed": False,
            "missing_historical_revision": False,
            "salary_warnings": ["Employee not active during this payroll period"],
        }

    elig_start_s = elig_start.isoformat()
    elig_end_s = elig_end.isoformat()

    # Collect snapshot-bearing revisions and deduplicate by effective_from (latest created_at wins per date)
    snapshot_revs = [r for r in (revisions or []) if r.get("effective_from") and "basic" in r]
    by_eff: dict[str, dict[str, Any]] = {}
    for rv in sorted(snapshot_revs, key=lambda r: (str(r.get("effective_from") or ""), str(r.get("created_at") or ""))):
        eff_k = str(rv["effective_from"])
        by_eff[eff_k] = rv

    sorted_effs = sorted(by_eff.keys())
    in_or_before = [k for k in sorted_effs if k <= elig_end_s]

    if in_or_before:
        # Base revision covering elig_start (latest effective_from <= elig_start_s)
        prior_effs = [k for k in in_or_before if k <= elig_start_s]
        mid_effs = [k for k in in_or_before if elig_start_s < k <= elig_end_s]

        segments: list[dict[str, Any]] = []
        missing_hist = False

        if prior_effs:
            base_rev = by_eff[prior_effs[-1]]
            first_end = (date.fromisoformat(mid_effs[0]) - timedelta(days=1)).isoformat() if mid_effs else elig_end_s
            segments.append({
                "start_date": elig_start_s,
                "end_date": first_end,
                "revision_id": base_rev.get("id"),
                "effective_from": str(base_rev["effective_from"]),
                "revision_reason": base_rev.get("reason"),
                "salary_source": "revision",
                "structure": base_rev,
            })
        else:
            # Revision starts mid-month with NO prior historical revision covering elig_start..first_mid-1
            missing_hist = True
            first_mid_d = date.fromisoformat(mid_effs[0])
            gap_end = (first_mid_d - timedelta(days=1)).isoformat()
            warnings.append(
                f"No historical salary revision covers {elig_start_s} to {gap_end}; profile fallback gross applied — review before approval"
            )
            segments.append({
                "start_date": elig_start_s,
                "end_date": gap_end,
                "revision_id": None,
                "effective_from": None,
                "revision_reason": "Missing historical revision (profile fallback)",
                "salary_source": "missing_historical_revision",
                "structure": _fallback_structure_from_profile(emp),
            })

        for idx, m_eff in enumerate(mid_effs):
            rv = by_eff[m_eff]
            seg_end = (
                (date.fromisoformat(mid_effs[idx + 1]) - timedelta(days=1)).isoformat()
                if idx + 1 < len(mid_effs)
                else elig_end_s
            )
            segments.append({
                "start_date": m_eff,
                "end_date": seg_end,
                "revision_id": rv.get("id"),
                "effective_from": str(rv["effective_from"]),
                "revision_reason": rv.get("reason"),
                "salary_source": "revision",
                "structure": rv,
            })

        mid_month = len(mid_effs) > 0
        if mid_month and not mid_month_confirmed:
            warnings.append(
                "Mid-month salary revision applied using current proration policy — confirm proration policy before approval"
            )
        last_seg = segments[-1]
        return segments, {
            "salary_configured": True,
            "salary_source": "multi_revision" if len(segments) > 1 else "revision",
            "applicable_revision_id": last_seg.get("revision_id"),
            "applicable_effective_from": last_seg.get("effective_from"),
            "applicable_revision_reason": last_seg.get("revision_reason"),
            "mid_month_revision": mid_month,
            "full_month_employed": full_month_employed,
            "missing_historical_revision": missing_hist,
            "salary_warnings": warnings,
        }

    # Backward compatibility: legacy salary_structures doc without snapshot in salary_revisions
    if current_struct and str(current_struct.get("effective_from") or "0000-01-01") <= elig_end_s:
        eff = str(current_struct.get("effective_from") or "")
        mid_month = bool(eff) and (elig_start_s < eff <= elig_end_s)
        if mid_month:
            warnings.append(f"Mid-month legacy salary structure effective {eff} — verify historical period")
        return [
            {
                "start_date": elig_start_s,
                "end_date": elig_end_s,
                "revision_id": current_struct.get("id"),
                "effective_from": eff or None,
                "revision_reason": current_struct.get("revision_reason"),
                "salary_source": "structure",
                "structure": current_struct,
            }
        ], {
            "salary_configured": True,
            "salary_source": "structure",
            "applicable_revision_id": current_struct.get("id"),
            "applicable_effective_from": eff or None,
            "applicable_revision_reason": current_struct.get("revision_reason"),
            "mid_month_revision": mid_month,
            "full_month_employed": full_month_employed,
            "missing_historical_revision": False,
            "salary_warnings": warnings,
        }

    # Future-only revision or completely unconfigured — NEVER fabricate salary from users.monthly_gross!
    future_eff = sorted_effs[0] if sorted_effs else (
        str(current_struct["effective_from"])
        if current_struct and str(current_struct.get("effective_from") or "") > elig_end_s
        else None
    )
    if future_eff:
        warnings.append(
            f"Salary Not Configured for {month} (configured revision takes effect {future_eff}) — excluded from payroll totals"
        )
        src = "future_revision_pending"
    else:
        warnings.append("Salary Not Configured — excluded from payroll totals; configure verified salary before finalisation")
        src = "not_configured"

    return [], {
        "salary_configured": False,
        "salary_excluded_from_payroll": True,
        "salary_source": src,
        "applicable_revision_id": None,
        "applicable_effective_from": None,
        "applicable_revision_reason": None,
        "mid_month_revision": False,
        "full_month_employed": full_month_employed,
        "missing_historical_revision": False,
        "salary_warnings": warnings,
    }


async def invalidate_affected_payroll_drafts(
    oid: str,
    *,
    from_month: Optional[str],
    reason: str,
    ts: Optional[str] = None,
) -> int:
    """
    Invalidate unlocked, unpublished payroll drafts for `oid` from `from_month` onward.
    Never modifies unrelated earlier months or published/locked payroll records.
    """
    q: dict[str, Any] = {
        "org_id": oid,
        "locked": {"$ne": True},
        "published": {"$ne": True},
    }
    if from_month and len(from_month) == 7:
        q["month"] = {"$gte": from_month}
    res = await db.payroll_runs.update_many(
        q,
        {
            "$set": {
                "status": "draft",
                "stale_draft": True,
                "stale_reason": reason,
                "stale_updated_at": ts or now_utc().isoformat(),
            }
        },
    )
    return int(res.modified_count)


def _canonical_salary_snapshot(doc: dict[str, Any]) -> dict[str, Any]:
    """
    Canonical decimal-normalized representation of all salary structure fields
    for exact-duplicate detection and changed_fields diffing.
    """
    allowances_norm = sorted(
        [
            (
                str(a.get("name") or "").strip(),
                str(money(D(a.get("amount", 0)))),
                bool(a.get("taxable", True)),
            )
            for a in (doc.get("additional_allowances") or [])
            if isinstance(a, dict)
        ],
        key=lambda x: (x[0], x[1], x[2]),
    )
    return {
        "effective_from": str(doc.get("effective_from") or "").strip(),
        "basic": str(money(D(doc.get("basic", 0)))),
        "hra": str(money(D(doc.get("hra", 0)))),
        "da": str(money(D(doc.get("da", 0)))),
        "special_allowance": str(money(D(doc.get("special_allowance", 0)))),
        "other_earnings": str(money(D(doc.get("other_earnings", 0)))),
        "additional_allowances": allowances_norm,
        "default_incentive": str(money(D(doc.get("default_incentive", 0)))),
        "epf_applicable": bool(doc.get("epf_applicable", True)),
        "esi_applicable": bool(doc.get("esi_applicable", True)),
        "pt_applicable": bool(doc.get("pt_applicable", True)),
        "tds_monthly": str(money(D(doc.get("tds_monthly", 0)))),
        "salary_advance_deduction": str(money(D(doc.get("salary_advance_deduction", 0)))),
        "other_deductions": str(money(D(doc.get("other_deductions", 0)))),
    }


def _diff_salary_snapshots(prev_snap: dict[str, Any], new_snap: dict[str, Any]) -> list[str]:
    return sorted(k for k in new_snap.keys() if prev_snap.get(k) != new_snap.get(k))


def _compute_payroll_snapshot_digest(slips: list[dict[str, Any]]) -> tuple[list[str], str]:
    """Deterministic identity list and SHA-256 digest of eligible payroll rows."""
    rows = sorted(
        [
            {
                "u": str(s.get("user_id") or ""),
                "cfg": bool(s.get("salary_configured")),
                "fmg": str(s.get("fixed_monthly_gross") or "0.00"),
                "g": str(s.get("gross_earnings") or "0.00"),
                "d": str(s.get("total_deductions") or "0.00"),
                "n": str(s.get("net_pay_str") or "0.00"),
                "rev": str(s.get("applicable_revision_id") or ""),
                "eff": str(s.get("applicable_effective_from") or ""),
                "pm": str(s.get("proration_method") or ""),
            }
            for s in slips
        ],
        key=lambda r: r["u"],
    )
    user_ids = [r["u"] for r in rows]
    digest = hashlib.sha256(json.dumps(rows, sort_keys=True).encode("utf-8")).hexdigest()[:24]
    return user_ids, digest


@router.get("/payroll/salary-templates")
async def get_salary_templates(user: dict = Depends(require_roles("hr_admin", "org_admin"))):
    """Institution-configured salary breakup templates (no arbitrary hardcoded defaults)."""
    oid = org_id_of(user)
    org = await db.organisations.find_one({"id": oid}, {"_id": 0, "salary_breakup_templates": 1}) or {}
    return {"templates": org.get("salary_breakup_templates") or []}


@router.put("/payroll/salary-templates")
async def update_salary_templates(
    templates: list[SalaryBreakupTemplateIn],
    user: dict = Depends(require_roles("hr_admin", "org_admin")),
):
    oid = org_id_of(user)
    normalized: list[dict[str, Any]] = []
    for tpl in templates:
        b = _parse_nonneg_money(tpl.basic_pct, f"{tpl.name}.basic_pct")
        h = _parse_nonneg_money(tpl.hra_pct, f"{tpl.name}.hra_pct")
        d = _parse_nonneg_money(tpl.da_pct, f"{tpl.name}.da_pct")
        s = _parse_nonneg_money(tpl.special_allowance_pct, f"{tpl.name}.special_allowance_pct")
        if money(b + h + d + s) != Decimal("100.00"):
            raise HTTPException(
                400,
                f"Template '{tpl.name}' component percentages must sum to exactly 100.00% (got {money(b + h + d + s)}%)",
            )
        normalized.append({
            "id": tpl.id or new_id(),
            "name": tpl.name.strip(),
            "basic_pct": str(b),
            "hra_pct": str(h),
            "da_pct": str(d),
            "special_allowance_pct": str(s),
        })
    await db.organisations.update_one({"id": oid}, {"$set": {"salary_breakup_templates": normalized}})
    await record_audit(oid, user["id"], "update_salary_templates", "payroll_config", oid, after={"count": len(normalized)})
    return {"ok": True, "templates": normalized}


@router.get("/payroll/structures")
async def list_salary_structures(
    user: dict = Depends(require_roles("hr_admin", "org_admin")),
):
    """Organisation-scoped Employee Salary Dashboard summary (HR/Org Admin only)."""
    oid = org_id_of(user)
    today_iso = now_utc().date().isoformat()
    emps = await db.users.find(
        {"org_id": oid, "active": True, "role": {"$ne": "super_admin"}},
        NO_ID,
    ).sort("employee_code", 1).to_list(2000)
    structs = {s["user_id"]: s for s in await db.salary_structures.find({"org_id": oid}, NO_ID).to_list(2000)}
    future_revs_by_u: dict[str, list[dict[str, Any]]] = {}
    for rv in await db.salary_revisions.find(
        {"org_id": oid, "effective_from": {"$gt": today_iso}},
        NO_ID,
    ).sort("effective_from", 1).to_list(5000):
        future_revs_by_u.setdefault(rv["user_id"], []).append(rv)

    items = []
    configured_total = Decimal("0.00")
    configured_count = 0
    pending_revision_count = 0
    departments_set: set[str] = set()
    designations_set: set[str] = set()
    for emp in emps:
        uid = emp["id"]
        st = structs.get(uid)
        is_cfg = st is not None
        dept = str(emp.get("department") or "General")
        desig = str(emp.get("designation") or "Staff")
        departments_set.add(dept)
        designations_set.add(desig)
        fut = future_revs_by_u.get(uid) or []
        has_pending_rev = len(fut) > 0
        if has_pending_rev:
            pending_revision_count += 1
        fixed_gross_str = st.get("fixed_monthly_gross") if is_cfg else None
        annualised_str = str(money(D(fixed_gross_str) * D(12))) if fixed_gross_str is not None else None
        if is_cfg:
            configured_count += 1
            configured_total += D(fixed_gross_str or "0.00")
        legacy_mg = money(D(emp.get("monthly_gross", 0)))
        items.append({
            "user_id": uid,
            "employee_name": emp.get("name"),
            "employee_code": emp.get("employee_code"),
            "department": dept,
            "designation": desig,
            "configured": is_cfg,
            "pending_revision": has_pending_rev,
            "next_revision_effective_from": fut[0].get("effective_from") if has_pending_rev else None,
            "next_revision_gross": fut[0].get("new_gross") if has_pending_rev else None,
            "fixed_monthly_gross": fixed_gross_str,
            "annualised_gross": annualised_str,
            "effective_from": st.get("effective_from") if is_cfg else None,
            "revision_reason": st.get("revision_reason") if is_cfg else None,
            "legacy_profile_monthly_gross": str(legacy_mg) if legacy_mg > Decimal("0.00") else None,
            "version": int(st.get("version") or 1) if is_cfg else 0,
            "updated_at": st.get("updated_at") if is_cfg else None,
        })
    return {
        "employee_count": len(items),
        "configured_count": configured_count,
        "unconfigured_count": len(items) - configured_count,
        "pending_revision_count": pending_revision_count,
        "configured_monthly_gross_total": str(money(configured_total)),
        "departments": sorted(departments_set),
        "designations": sorted(designations_set),
        "items": items,
    }


def _resolve_salary_predecessor(
    revisions: list[dict[str, Any]],
    current_struct: Optional[dict[str, Any]],
    proposed_effective_from: str,
) -> tuple[Optional[dict[str, Any]], Optional[dict[str, Any]], Optional[dict[str, Any]]]:
    """
    Resolve effective-date-aware predecessor for a proposed salary revision.
    Returns (comparison_doc, same_date_doc, prior_doc).
    - Never blindly relies on today's active salary, insertion order, or furthest future revision.
    - Includes scheduled future revisions whose effective_from < proposed_effective_from.
    - Excludes revisions whose effective_from > proposed_effective_from.
    - Keeps same-date revisions separate for same-date duplicate/replacement handling.
    """
    candidates: list[dict[str, Any]] = []
    for rv in revisions or []:
        if rv and rv.get("effective_from") and ("basic" in rv or rv.get("fixed_monthly_gross") is not None or rv.get("new_gross") is not None):
            candidates.append(rv)
    if current_struct and current_struct.get("effective_from"):
        candidates.append(current_struct)

    def _sort_key(doc: dict[str, Any]) -> tuple[str, str, int]:
        eff = str(doc.get("effective_from") or "")
        ts = str(doc.get("created_at") or doc.get("updated_at") or "")
        ver = int(doc.get("version") or 0)
        return (eff, ts, ver)

    same_date_candidates = [c for c in candidates if str(c.get("effective_from") or "") == proposed_effective_from]
    prior_candidates = [c for c in candidates if str(c.get("effective_from") or "") < proposed_effective_from]

    same_date_doc = max(same_date_candidates, key=_sort_key) if same_date_candidates else None
    prior_doc = max(prior_candidates, key=_sort_key) if prior_candidates else None
    comparison_doc = same_date_doc if same_date_doc is not None else prior_doc
    return comparison_doc, same_date_doc, prior_doc


@router.put("/payroll/structures/{emp_id}")
async def upsert_salary_structure(
    emp_id: str,
    body: SalaryStructureIn,
    user: dict = Depends(require_roles("hr_admin", "org_admin")),
):
    oid = org_id_of(user)
    emp = await db.users.find_one({"id": emp_id, "org_id": oid}, NO_ID)
    if not emp:
        raise HTTPException(404, "Employee not found in your organisation")

    try:
        date.fromisoformat(body.effective_from)
    except ValueError:
        raise HTTPException(400, "Invalid effective_from date; expected YYYY-MM-DD")

    basic = _parse_nonneg_money(body.basic, "basic")
    hra = _parse_nonneg_money(body.hra, "hra")
    da = _parse_nonneg_money(body.da, "da")
    special = _parse_nonneg_money(body.special_allowance, "special_allowance")
    other_earn = _parse_nonneg_money(body.other_earnings, "other_earnings")
    default_inc = _parse_nonneg_money(body.default_incentive, "default_incentive")
    tds = _parse_nonneg_money(body.tds_monthly, "tds_monthly")
    sal_adv = _parse_nonneg_money(body.salary_advance_deduction, "salary_advance_deduction")
    other_ded = _parse_nonneg_money(body.other_deductions, "other_deductions")

    clean_allowances: list[dict[str, Any]] = []
    add_allow_total = Decimal("0.00")
    for idx, item in enumerate(body.additional_allowances or []):
        nm = item.name.strip()
        if not nm:
            raise HTTPException(400, f"Additional allowance #{idx + 1} requires a name")
        amt = _parse_nonneg_money(item.amount, f"additional_allowances[{nm}]")
        add_allow_total += amt
        clean_allowances.append({"name": nm, "amount": str(amt), "taxable": bool(item.taxable)})
    add_allow_total = money(add_allow_total)
    gross = money(basic + hra + da + special + other_earn + add_allow_total)

    # Protect historical published/locked payroll periods from unauthorised retroactive salary overwrites
    eff_month = body.effective_from[:7]
    retro_locked = await db.payroll_runs.find_one(
        {
            "org_id": oid,
            "month": {"$gte": eff_month},
            "$or": [{"published": True}, {"locked": True}],
        },
        NO_ID,
    )
    if retro_locked:
        raise HTTPException(
            409,
            f"Cannot create a retroactive salary revision effective {body.effective_from} because payroll for {retro_locked['month']} is already published or locked. Use a later effective date or record a formal payroll adjustment.",
        )

    reason_clean = (body.revision_reason or "").strip() or "Salary structure update"
    ts = now_utc().isoformat()
    today_iso = now_utc().date().isoformat()

    prev = await db.salary_structures.find_one({"org_id": oid, "user_id": emp_id}, NO_ID)
    prev_version = int(prev.get("version") or 1) if prev else 0
    if body.expected_version is not None and body.expected_version != prev_version:
        raise HTTPException(
            409,
            f"Salary structure was modified concurrently (expected version {body.expected_version}, current version {prev_version}). Reload and retry.",
        )

    next_version = prev_version + 1
    normalized_fields = {
        "effective_from": body.effective_from,
        "basic": str(basic),
        "hra": str(hra),
        "da": str(da),
        "special_allowance": str(special),
        "other_earnings": str(other_earn),
        "additional_allowances": clean_allowances,
        "additional_allowances_total": str(add_allow_total),
        "default_incentive": str(default_inc),
        "epf_applicable": bool(body.epf_applicable),
        "esi_applicable": bool(body.esi_applicable),
        "pt_applicable": bool(body.pt_applicable),
        "tds_monthly": str(tds),
        "salary_advance_deduction": str(sal_adv),
        "other_deductions": str(other_ded),
        "revision_reason": reason_clean,
        "entry_mode": body.entry_mode,
        "template_name": body.template_name,
        "fixed_monthly_gross": str(gross),
    }

    is_future_revision = (
        prev is not None
        and str(prev.get("effective_from") or "") <= today_iso
        and body.effective_from > today_iso
    )
    is_historical_backfill = (
        prev is not None
        and str(prev.get("effective_from") or "") > body.effective_from
    )

    # Load all employee revisions (org-scoped) for chronological effective-date predecessor resolution
    all_emp_revs = await db.salary_revisions.find(
        {"org_id": oid, "user_id": emp_id},
        NO_ID,
    ).to_list(200)

    comparison_doc, same_date_doc, prior_doc = _resolve_salary_predecessor(
        all_emp_revs, prev, body.effective_from
    )

    # Canonical exact-duplicate detection against the authoritative effective-date reference
    new_snap = _canonical_salary_snapshot(normalized_fields)
    ref_doc = comparison_doc
    if ref_doc is not None and "basic" in ref_doc:
        ref_snap = _canonical_salary_snapshot(ref_doc)
        changed_fields = _diff_salary_snapshots(ref_snap, new_snap)
        if not changed_fields:
            raise HTTPException(
                409,
                "No salary structure changes detected; duplicate revision not created.",
            )
    else:
        changed_fields = sorted(new_snap.keys())

    if is_future_revision or is_historical_backfill:
        # Preserve the currently active structure in salary_structures while scheduling a future revision
        # or recording an earlier historical revision without clobbering today's active salary.
        fut_match: dict[str, Any] = {"org_id": oid, "user_id": emp_id}
        if "version" in prev:
            fut_match["version"] = prev["version"]
        else:
            fut_match["version"] = {"$exists": False}

        set_fields: dict[str, Any] = {
            "version": next_version,
            "updated_by": user["id"],
            "updated_at": ts,
        }
        if is_future_revision:
            # Track the earliest upcoming future revision chronologically (> today_iso)
            upcoming_all = [
                r for r in all_emp_revs
                if str(r.get("effective_from") or "") > today_iso
                and str(r.get("effective_from") or "") != body.effective_from
            ]
            upcoming_all.append({"effective_from": body.effective_from, "new_gross": str(gross)})
            earliest_fut = min(upcoming_all, key=lambda r: str(r.get("effective_from") or ""))
            set_fields["next_revision_effective_from"] = earliest_fut["effective_from"]
            set_fields["next_revision_gross"] = str(
                earliest_fut.get("new_gross") or earliest_fut.get("fixed_monthly_gross") or gross
            )

        updated_doc = await db.salary_structures.find_one_and_update(
            fut_match,
            {"$set": set_fields},
            projection=NO_ID,
            return_document=ReturnDocument.AFTER,
        )
        if not updated_doc:
            raise HTTPException(409, "Salary structure was modified concurrently. Reload and retry.")
        doc = updated_doc
    else:
        doc = {
            "id": prev["id"] if prev else new_id(),
            "org_id": oid,
            "user_id": emp_id,
            **normalized_fields,
            "version": next_version,
            "updated_by": user["id"],
            "updated_by_name": user.get("name"),
            "updated_at": ts,
        }
        if prev is None:
            try:
                await db.salary_structures.insert_one(dict(doc))
            except DuplicateKeyError:
                raise HTTPException(409, "Salary structure was created concurrently. Reload and retry.")
        else:
            match_q: dict[str, Any] = {"org_id": oid, "user_id": emp_id}
            if "version" in prev:
                match_q["version"] = prev["version"]
            else:
                match_q["version"] = {"$exists": False}
            replaced = await db.salary_structures.find_one_and_replace(
                match_q,
                dict(doc),
                projection=NO_ID,
                return_document=ReturnDocument.AFTER,
            )
            if not replaced:
                raise HTTPException(409, "Salary structure was modified concurrently. Reload and retry.")
            doc = replaced
        await db.users.update_one({"id": emp_id, "org_id": oid}, {"$set": {"monthly_gross": float(gross)}})

    # Record immutable salary revision snapshot using effective-date chronological predecessor
    comp_gross_raw = None
    if comparison_doc is not None:
        if comparison_doc.get("fixed_monthly_gross") is not None:
            comp_gross_raw = comparison_doc.get("fixed_monthly_gross")
        elif comparison_doc.get("new_gross") is not None:
            comp_gross_raw = comparison_doc.get("new_gross")
    prev_gross_dec = D(comp_gross_raw) if comp_gross_raw is not None else None
    prev_eff_from = comparison_doc.get("effective_from") if comparison_doc is not None else None
    inc_amt_str = str(money(gross - prev_gross_dec)) if prev_gross_dec is not None else None
    inc_pct_str = (
        str(money(((gross - prev_gross_dec) / prev_gross_dec) * D(100)))
        if (prev_gross_dec is not None and prev_gross_dec > Decimal("0.00"))
        else None
    )
    if comparison_doc is None:
        change_type = "initial"
    elif prev_gross_dec is not None and gross > prev_gross_dec:
        change_type = "increment"
    elif prev_gross_dec is not None and gross < prev_gross_dec:
        change_type = "decrement"
    else:
        change_type = "structural_revision"

    rev_doc = {
        "id": new_id(),
        "org_id": oid,
        "user_id": emp_id,
        **normalized_fields,
        "previous_gross": str(money(prev_gross_dec)) if prev_gross_dec is not None else None,
        "previous_effective_from": prev_eff_from,
        "new_gross": str(gross),
        "increment_amount": inc_amt_str,
        "increment_pct": inc_pct_str,
        "change_type": change_type,
        "changed_fields": changed_fields,
        "reason": reason_clean,
        "version": next_version,
        "revised_by": user["id"],
        "revised_by_name": user.get("name"),
        "created_at": ts,
    }
    await db.salary_revisions.insert_one(dict(rev_doc))

    # Invalidate unlocked, unpublished payroll drafts for affected months (month >= effective_from[:7])
    stale_count = await invalidate_affected_payroll_drafts(
        oid,
        from_month=eff_month,
        reason="salary_structure_changed",
        ts=ts,
    )
    published_affected = await db.payroll_runs.count_documents(
        {
            "org_id": oid,
            "month": {"$gte": eff_month},
            "$or": [{"published": True}, {"locked": True}],
        }
    )

    await record_audit(
        oid,
        user["id"],
        "upsert_salary_structure",
        "salary_structure",
        emp_id,
        before=(
            {"fixed_monthly_gross": str(money(prev_gross_dec)), "effective_from": prev_eff_from}
            if comparison_doc is not None and prev_gross_dec is not None
            else None
        ),
        after={
            "fixed_monthly_gross": str(gross),
            "effective_from": body.effective_from,
            "version": next_version,
            "change_type": change_type,
            "changed_fields": changed_fields,
            "previous_gross": str(money(prev_gross_dec)) if prev_gross_dec is not None else None,
            "previous_effective_from": prev_eff_from,
            "increment_amount": inc_amt_str,
            "increment_pct": inc_pct_str,
            "future_scheduled": is_future_revision,
            "stale_drafts_flagged": stale_count,
        },
    )
    return {
        **doc,
        "revision_id": rev_doc["id"],
        "previous_gross": str(money(prev_gross_dec)) if prev_gross_dec is not None else None,
        "previous_effective_from": prev_eff_from,
        "increment_amount": inc_amt_str,
        "increment_pct": inc_pct_str,
        "change_type": change_type,
        "changed_fields": changed_fields,
        "future_scheduled": is_future_revision,
        "stale_drafts_flagged": stale_count,
        "published_periods_protected": published_affected,
    }


@router.get("/payroll/structures/{emp_id}")
async def get_salary_structure(emp_id: str, user: dict = Depends(current_user)):
    oid = org_id_of(user)
    if user["id"] != emp_id and user.get("role") not in ("hr_admin", "org_admin"):
        raise HTTPException(403, "Restricted salary information")
    emp = await db.users.find_one({"id": emp_id, "org_id": oid}, NO_ID)
    if not emp:
        raise HTTPException(404, "Employee not found in your organisation")
    st = await db.salary_structures.find_one({"org_id": oid, "user_id": emp_id}, NO_ID)
    revs = await db.salary_revisions.find({"org_id": oid, "user_id": emp_id}, NO_ID).sort([("effective_from", -1), ("created_at", -1)]).to_list(100)
    org = await db.organisations.find_one({"id": oid}, NO_ID) or {}
    proration_policy = normalize_proration_policy(org.get("payroll_proration_policy"))
    today_iso = now_utc().date().isoformat()
    upcoming = [r for r in revs if str(r.get("effective_from") or "") > today_iso]
    return {
        "user_id": emp["id"],
        "employee_name": emp.get("name"),
        "employee_code": emp.get("employee_code"),
        "department": emp.get("department"),
        "designation": emp.get("designation"),
        "profile_monthly_gross": str(money(D(emp.get("monthly_gross", 0)))),
        "configured": st is not None,
        "version": int(st.get("version") or 1) if st else 0,
        "structure": st,
        "latest_revision": revs[0] if revs else None,
        "upcoming_revisions": upcoming,
        "revisions": revs,
        "proration_policy": proration_policy,
    }


async def _build_payroll_preview_rows(oid: str, body: PayrollRunIn) -> tuple[dict, list[dict]]:
    from services.attendance_service import get_org_attendance_bundle, is_weekly_off_date
    from services.overtime_service import (
        compute_overtime_eligibility,
        compute_record_overtime_breakdown,
        validate_overtime_multiplier,
    )

    org = await db.organisations.find_one({"id": oid}, NO_ID) or {}
    org_policy = org.get("attendance_policy") or {}
    proration_policy = normalize_proration_policy(org.get("payroll_proration_policy"))
    statutory = {**DEFAULT_STATUTORY_CONFIG, **(org.get("payroll_statutory_config") or {})}
    if org_policy.get("overtime_hourly_multiplier"):
        statutory["overtime_hourly_multiplier"] = validate_overtime_multiplier(
            org_policy.get("overtime_hourly_multiplier"),
            default=str(statutory.get("overtime_hourly_multiplier") or "1.50"),
        )

    month_start_s, month_end_s = _month_bounds(body.month)
    _, _, _, eff_org_att_pol = await get_org_attendance_bundle(oid, None, org_doc=org)
    hol_docs = await db.holidays.find(
        {"org_id": oid, "date": {"$gte": month_start_s, "$lte": month_end_s}},
        NO_ID,
    ).to_list(200)
    org_hol_dates = {
        str(h["date"])
        for h in hol_docs
        if not h.get("office_ids") and not h.get("office_id")
    }

    def _is_org_working_day(d: date) -> bool:
        if d.isoformat() in org_hol_dates:
            return False
        return not is_weekly_off_date(d, eff_org_att_pol)

    # Include active employees plus recently exited employees whose last_working_day falls in or after this month
    emps = await db.users.find(
        {
            "org_id": oid,
            "role": {"$ne": "super_admin"},
            "$or": [
                {"active": True},
                {"last_working_day": {"$gte": month_start_s}},
                {"exit_record.last_working_day": {"$gte": month_start_s}},
            ],
        },
        NO_ID,
    ).to_list(2000)
    structs = {s["user_id"]: s for s in await db.salary_structures.find({"org_id": oid}, NO_ID).to_list(2000)}
    revs_by_u: dict[str, list[dict[str, Any]]] = {}
    for rv in await db.salary_revisions.find({"org_id": oid}, NO_ID).to_list(10000):
        revs_by_u.setdefault(rv["user_id"], []).append(rv)

    # Stage 5F.2E.10B: Shared canonical overtime eligibility engine (NEVER feeds raw unapproved overtime_hours!)
    att_rows = await db.attendance.find({"org_id": oid, "date": {"$regex": f"^{body.month}"}}, NO_ID).to_list(20000)
    ot_elig = compute_overtime_eligibility(att_rows, org_policy)
    payout_mode = ot_elig["payout_mode"]
    ot_by_u = ot_elig["by_user"]

    missed_dates_by_u: dict[str, list[str]] = {}
    hr_review_dates_by_u: dict[str, list[str]] = {}
    half_day_att_by_u: dict[str, set[str]] = {}
    ot_by_u_date: dict[str, dict[str, Decimal]] = {}
    for a in att_rows:
        uid = a["user_id"]
        d_str = str(a.get("date") or "")
        if a.get("missed_checkout") is True and not a.get("punch_out") and a.get("verification_status") != "verified":
            missed_dates_by_u.setdefault(uid, []).append(d_str)
        if a.get("hr_review_required") is True and a.get("verification_status") != "verified":
            hr_review_dates_by_u.setdefault(uid, []).append(d_str)
        if str(a.get("status") or "").lower() == "half_day" and d_str:
            half_day_att_by_u.setdefault(uid, set()).add(d_str)
        if d_str and float(a.get("overtime_hours") or 0) > 0:
            rec_bd = compute_record_overtime_breakdown(a, payout_mode)
            pay_h = rec_bd["payable_hours"]
            if pay_h > Decimal("0.00"):
                u_map = ot_by_u_date.setdefault(uid, {})
                u_map[d_str] = u_map.get(d_str, Decimal("0.00")) + pay_h

    # Validate manual overtime_overrides against organisation overtime payout policy
    for ov_uid, ov_val in (body.overtime_overrides or {}).items():
        ov_dec = D(ov_val)
        if ov_dec < Decimal("0.00"):
            raise HTTPException(400, "Manual overtime override cannot be negative")
        if payout_mode == "disabled" and ov_dec > Decimal("0.00"):
            raise HTTPException(400, "Overtime payment is disabled (Track Only mode); non-zero overtime overrides are not permitted")
        if payout_mode == "approved_only":
            u_approved = (ot_by_u.get(ov_uid) or {}).get("approved_hours", Decimal("0.00"))
            if ov_dec > u_approved:
                raise HTTPException(
                    400,
                    f"Manual overtime override ({ov_dec}h) cannot exceed HR-approved overtime hours ({u_approved}h) under HR Approval Required mode",
                )
        elif payout_mode == "auto":
            u_elig = (ot_by_u.get(ov_uid) or {}).get("payable_hours", Decimal("0.00"))
            if ov_dec > u_elig:
                raise HTTPException(
                    400,
                    f"Manual overtime override ({ov_dec}h) cannot exceed eligible recorded overtime hours ({u_elig}h) under Automatic Payment mode",
                )

    # Load all approved leaves overlapping this month for date-accurate LOP, paid leave & Comp-Off reconciliation
    month_leaves = await db.leaves.find(
        {
            "org_id": oid,
            "status": "approved",
            "from_date": {"$lte": month_end_s},
            "to_date": {"$gte": month_start_s},
        },
        NO_ID,
    ).to_list(5000)

    lop_by_u_date: dict[str, dict[str, Decimal]] = {}
    paid_leave_dates_by_u: dict[str, set[str]] = {}
    comp_off_by_u: dict[str, Decimal] = {}

    m_start_d = date.fromisoformat(month_start_s)
    m_end_d = date.fromisoformat(month_end_s)

    for lv in month_leaves:
        uid = lv["user_id"]
        ltype = str(lv.get("leave_type") or "").lower()
        try:
            f_d = max(m_start_d, date.fromisoformat(str(lv["from_date"])))
            t_d = min(m_end_d, date.fromisoformat(str(lv["to_date"])))
        except (ValueError, KeyError):
            continue
        is_half = bool(lv.get("half_day"))
        cur_d = f_d
        while cur_d <= t_d:
            ds = cur_d.isoformat()
            if ltype == "lwp":
                if _is_org_working_day(cur_d) or is_half:
                    u_lmap = lop_by_u_date.setdefault(uid, {})
                    add_v = Decimal("0.50") if is_half else Decimal("1.00")
                    u_lmap[ds] = max(u_lmap.get(ds, Decimal("0.00")), add_v)
            else:
                paid_leave_dates_by_u.setdefault(uid, set()).add(ds)
                if ltype == "comp_off":
                    comp_off_by_u[uid] = comp_off_by_u.get(uid, Decimal("0.00")) + (Decimal("0.50") if is_half else Decimal("1.00"))
            cur_d += timedelta(days=1)

    # Merge uncompensated half-day attendance into lop_by_u_date WITHOUT double-deducting same-date LWP or paid leaves
    for uid, hd_dates in half_day_att_by_u.items():
        paid_set = paid_leave_dates_by_u.get(uid, set())
        u_lmap = lop_by_u_date.setdefault(uid, {})
        for ds in hd_dates:
            if ds in paid_set:
                continue
            u_lmap[ds] = max(u_lmap.get(ds, Decimal("0.00")), Decimal("0.50"))

    slips = []
    for emp in emps:
        uid = emp["id"]
        segments, sal_meta = _build_employee_salary_segments(
            emp,
            body.month,
            structs.get(uid),
            revs_by_u.get(uid, []),
            mid_month_confirmed=proration_policy["mid_month_revision_confirmed"],
        )
        if not segments:
            if sal_meta.get("salary_source") == "not_employed_in_period":
                continue
            # Employee is employed during this month but has NO verified salary structure -> NEVER fabricate salary!
            legacy_mg = money(D(emp.get("monthly_gross", 0)))
            unresolved_dates = sorted(set(d for d in missed_dates_by_u.get(uid, []) if d))
            hr_review_dates = sorted(set(d for d in hr_review_dates_by_u.get(uid, []) if d))
            u_ot_raw = ot_by_u.get(uid) or {}
            pending_ot_cnt = int(u_ot_raw.get("pending_count", 0))
            pending_ot_dates = sorted(set(u_ot_raw.get("pending_dates") or []))
            slips.append({
                "user_id": uid,
                "employee_name": emp.get("name"),
                "employee_code": emp.get("employee_code"),
                "department": emp.get("department"),
                "designation": emp.get("designation"),
                "month": body.month,
                "salary_configured": False,
                "salary_excluded_from_payroll": True,
                "salary_source": sal_meta["salary_source"],
                "legacy_profile_monthly_gross": str(legacy_mg) if legacy_mg > Decimal("0.00") else None,
                "applicable_revision_id": None,
                "applicable_effective_from": None,
                "applicable_revision_reason": None,
                "mid_month_revision": False,
                "missing_historical_revision": False,
                "comp_off_days_used": float(money(comp_off_by_u.get(uid, Decimal("0.00")))),
                "calculation_warnings": list(sal_meta.get("salary_warnings") or []),
                "overtime_payout_mode": payout_mode,
                "recorded_overtime_hours": float(u_ot_raw.get("recorded_hours", Decimal("0.00"))),
                "pending_overtime_hours": float(u_ot_raw.get("pending_hours", Decimal("0.00"))),
                "approved_overtime_hours": float(u_ot_raw.get("approved_hours", Decimal("0.00"))),
                "rejected_overtime_hours": float(u_ot_raw.get("rejected_hours", Decimal("0.00"))),
                "payable_overtime_hours": 0.0,
                "pending_overtime_count": pending_ot_cnt,
                "pending_overtime_dates": pending_ot_dates,
                "unresolved_missed_checkouts_count": len(unresolved_dates),
                "unresolved_missed_checkout_dates": unresolved_dates,
                "hr_review_pending_count": len(hr_review_dates),
                "hr_review_pending_dates": hr_review_dates,
                "needs_hr_review": len(unresolved_dates) > 0 or len(hr_review_dates) > 0 or pending_ot_cnt > 0,
                "proration_method": proration_policy["proration_method"],
                "rounding_mode": "ROUND_HALF_UP",
                "standard_days": _month_bounds(body.month)[1].split("-")[-1] and int(_month_bounds(body.month)[1].split("-")[-1]),
                "eligible_days": 0.0,
                "payable_days": 0.0,
                "lop_days": 0.0,
                "overtime_hours": 0.0,
                "salary_periods": [],
                "earnings": {
                    "basic": "0.00", "hra": "0.00", "da": "0.00", "special_allowance": "0.00",
                    "other_earnings": "0.00", "additional_allowances_total": "0.00", "additional_allowances": [],
                    "overtime_pay": "0.00", "bonus": "0.00", "incentives": "0.00",
                },
                "deductions": {
                    "lop_deduction": "0.00", "epf_employee": "0.00", "esi_employee": "0.00",
                    "professional_tax": "0.00", "tds": "0.00", "salary_advance": "0.00", "other_deductions": "0.00",
                },
                "employer_contributions": {"epf_employer": "0.00", "esi_employer": "0.00"},
                "fixed_monthly_gross": "0.00",
                "gross_earnings": "0.00",
                "total_deductions": "0.00",
                "net_pay_str": "0.00",
                "gross_pay": 0.0,
                "net_pay": 0.0,
            })
            continue

        comp_off_used = float(money(comp_off_by_u.get(uid, Decimal("0.00"))))
        u_ot = ot_by_u.get(uid) or {}
        rec_ot_h = float(u_ot.get("recorded_hours", Decimal("0.00")))
        pend_ot_h = float(u_ot.get("pending_hours", Decimal("0.00")))
        appr_ot_h = float(u_ot.get("approved_hours", Decimal("0.00")))
        rej_ot_h = float(u_ot.get("rejected_hours", Decimal("0.00")))
        elig_payable_ot_h = float(u_ot.get("payable_hours", Decimal("0.00")))
        has_ot_ov = uid in (body.overtime_overrides or {})
        ot_h = float(body.overtime_overrides[uid]) if has_ot_ov else elig_payable_ot_h

        calc = compute_segmented_employee_payroll(
            month=body.month,
            segments=segments,
            statutory=statutory,
            proration_policy=proration_policy,
            lop_by_date=lop_by_u_date.get(uid),
            lop_days_override=body.lop_overrides.get(uid) if uid in (body.lop_overrides or {}) else None,
            overtime_by_date=ot_by_u_date.get(uid),
            overtime_hours_override=body.overtime_overrides[uid] if has_ot_ov else None,
            bonus=body.bonuses.get(uid, "0.00"),
            incentives=body.incentives.get(uid, "0.00"),
            is_working_day_fn=_is_org_working_day,
            full_month_employed=sal_meta["full_month_employed"],
        )

        unresolved_dates = sorted(set(d for d in missed_dates_by_u.get(uid, []) if d))
        hr_review_dates = sorted(set(d for d in hr_review_dates_by_u.get(uid, []) if d))
        pending_ot_cnt = int(u_ot.get("pending_count", 0))
        pending_ot_dates = sorted(set(u_ot.get("pending_dates") or []))
        calc_warnings = list(sal_meta.get("salary_warnings") or [])
        if unresolved_dates:
            calc_warnings.append(f"{len(unresolved_dates)} unresolved missed checkout(s)")
        if hr_review_dates:
            calc_warnings.append(f"{len(hr_review_dates)} attendance record(s) pending HR review")
        if pending_ot_cnt > 0:
            calc_warnings.append(f"{pending_ot_cnt} pending overtime approval(s) ({pend_ot_h}h)")
        slips.append({
            "user_id": uid,
            "employee_name": emp.get("name"),
            "employee_code": emp.get("employee_code"),
            "department": emp.get("department"),
            "designation": emp.get("designation"),
            "month": body.month,
            "salary_configured": sal_meta["salary_configured"],
            "salary_source": sal_meta["salary_source"],
            "applicable_revision_id": sal_meta["applicable_revision_id"],
            "applicable_effective_from": sal_meta["applicable_effective_from"],
            "applicable_revision_reason": sal_meta["applicable_revision_reason"],
            "mid_month_revision": sal_meta["mid_month_revision"],
            "missing_historical_revision": sal_meta["missing_historical_revision"],
            "comp_off_days_used": comp_off_used,
            "calculation_warnings": calc_warnings,
            "overtime_payout_mode": payout_mode,
            "recorded_overtime_hours": rec_ot_h,
            "pending_overtime_hours": pend_ot_h,
            "approved_overtime_hours": appr_ot_h,
            "rejected_overtime_hours": rej_ot_h,
            "payable_overtime_hours": ot_h,
            "pending_overtime_count": pending_ot_cnt,
            "pending_overtime_dates": pending_ot_dates,
            "unresolved_missed_checkouts_count": len(unresolved_dates),
            "unresolved_missed_checkout_dates": unresolved_dates,
            "hr_review_pending_count": len(hr_review_dates),
            "hr_review_pending_dates": hr_review_dates,
            "needs_hr_review": (
                len(unresolved_dates) > 0
                or len(hr_review_dates) > 0
                or pending_ot_cnt > 0
                or sal_meta["missing_historical_revision"]
            ),
            **calc,
        })
    statutory["_overtime_payout_mode"] = payout_mode
    statutory["_proration_policy"] = proration_policy
    return statutory, slips


@router.post("/payroll/runs/preview")
async def preview_payroll_run(body: PayrollRunIn, user: dict = Depends(require_roles("hr_admin", "org_admin"))):
    oid = org_id_of(user)
    statutory, slips = await _build_payroll_preview_rows(oid, body)
    total_fixed_gross = money(sum((D(s["fixed_monthly_gross"]) for s in slips), Decimal("0.00")))
    total_gross = money(sum((D(s["gross_earnings"]) for s in slips), Decimal("0.00")))
    total_deductions = money(sum((D(s["total_deductions"]) for s in slips), Decimal("0.00")))
    total_net = money(sum((D(s["net_pay_str"]) for s in slips), Decimal("0.00")))
    total_overtime_pay = money(sum((D((s.get("earnings") or {}).get("overtime_pay", "0.00")) for s in slips), Decimal("0.00")))
    total_lop_deduction = money(sum((D((s.get("deductions") or {}).get("lop_deduction", "0.00")) for s in slips), Decimal("0.00")))
    total_epf_employee = money(sum((D((s.get("deductions") or {}).get("epf_employee", "0.00")) for s in slips), Decimal("0.00")))
    total_esi_employee = money(sum((D((s.get("deductions") or {}).get("esi_employee", "0.00")) for s in slips), Decimal("0.00")))
    total_pt = money(sum((D((s.get("deductions") or {}).get("professional_tax", "0.00")) for s in slips), Decimal("0.00")))
    total_other_deductions = money(
        sum(
            (
                D((s.get("deductions") or {}).get("tds", "0.00"))
                + D((s.get("deductions") or {}).get("salary_advance", "0.00"))
                + D((s.get("deductions") or {}).get("other_deductions", "0.00"))
                for s in slips
            ),
            Decimal("0.00"),
        )
    )
    configured_emps = sum(1 for s in slips if s.get("salary_configured"))
    unconfigured_emps = len(slips) - configured_emps
    excluded_unconfigured = [
        {
            "user_id": s["user_id"],
            "employee_code": s.get("employee_code"),
            "employee_name": s.get("employee_name"),
            "department": s.get("department"),
            "designation": s.get("designation"),
            "legacy_profile_monthly_gross": s.get("legacy_profile_monthly_gross"),
        }
        for s in slips
        if not s.get("salary_configured")
    ]
    missing_salary_warning = (
        f"{unconfigured_emps} active employee(s) do not have a verified salary structure configured "
        f"({', '.join(str(x.get('employee_code') or x.get('employee_name')) for x in excluded_unconfigured[:5])}). "
        "They are excluded from payroll totals and payroll finalisation (approval/publication) is blocked until configured."
        if unconfigured_emps > 0
        else None
    )
    unresolved_total = sum(int(s.get("unresolved_missed_checkouts_count", 0)) for s in slips)
    hr_review_hours_total = sum(int(s.get("hr_review_pending_count", 0)) for s in slips)
    pending_ot_total = sum(int(s.get("pending_overtime_count", 0)) for s in slips)
    pending_ot_hours_total = round(sum(float(s.get("pending_overtime_hours", 0.0)) for s in slips), 2)
    affected_emps = sum(1 for s in slips if s.get("needs_hr_review"))
    total_review_items = unresolved_total + hr_review_hours_total + pending_ot_total

    existing_run_doc = await db.payroll_runs.find_one({"org_id": oid, "month": body.month}, NO_ID)
    existing_run = None
    draft_diff_gross = None
    draft_diff_net = None
    if existing_run_doc:
        run_gross = money(D(existing_run_doc.get("total_gross", "0.00")))
        run_net = money(D(existing_run_doc.get("total_net", "0.00")))
        draft_diff_gross = str(money(run_gross - total_gross))
        draft_diff_net = str(money(run_net - total_net))
        existing_run = {
            "id": existing_run_doc.get("id"),
            "month": existing_run_doc.get("month"),
            "status": existing_run_doc.get("status"),
            "published": bool(existing_run_doc.get("published")),
            "locked": bool(existing_run_doc.get("locked")),
            "stale_draft": bool(existing_run_doc.get("stale_draft")),
            "stale_reason": existing_run_doc.get("stale_reason"),
            "employee_count": existing_run_doc.get("employee_count"),
            "total_gross": str(run_gross),
            "total_net": str(run_net),
            "created_at": existing_run_doc.get("created_at"),
            "regenerated_at": existing_run_doc.get("regenerated_at"),
            "published_at": existing_run_doc.get("published_at"),
        }

    proration_pol = statutory.get("_proration_policy", DEFAULT_PRORATION_POLICY)
    mid_month_codes = [str(s.get("employee_code") or s["user_id"]) for s in slips if s.get("mid_month_revision")]
    mid_month_confirmed = bool(proration_pol.get("mid_month_revision_confirmed", False))
    mid_month_block = len(mid_month_codes) > 0 and not mid_month_confirmed

    return {
        "month": body.month,
        "employee_count": len(slips),
        "configured_employees_count": configured_emps,
        "unconfigured_employees_count": unconfigured_emps,
        "excluded_unconfigured_employees": excluded_unconfigured,
        "missing_salary_warning": missing_salary_warning,
        "mid_month_revision_employees_count": len(mid_month_codes),
        "mid_month_revision_employee_codes": mid_month_codes,
        "mid_month_policy_confirmed": mid_month_confirmed,
        "mid_month_policy_block_required": mid_month_block,
        "configured_monthly_gross_total": str(total_fixed_gross),
        "total_gross": str(total_gross),
        "total_deductions": str(total_deductions),
        "total_net": str(total_net),
        "total_overtime_pay": str(total_overtime_pay),
        "total_lop_deduction": str(total_lop_deduction),
        "total_epf_employee": str(total_epf_employee),
        "total_esi_employee": str(total_esi_employee),
        "total_pt": str(total_pt),
        "total_other_deductions": str(total_other_deductions),
        "existing_run": existing_run,
        "draft_diff_gross": draft_diff_gross,
        "draft_diff_net": draft_diff_net,
        "proration_policy": proration_pol,
        "overtime_payout_mode": statutory.get("_overtime_payout_mode", "approved_only"),
        "overtime_hourly_multiplier": statutory.get("overtime_hourly_multiplier", "1.50"),
        "pending_overtime_total": pending_ot_total,
        "pending_overtime_hours_total": pending_ot_hours_total,
        "compliance_notice": statutory.get("compliance_notice"),
        "unresolved_missed_checkouts_total": unresolved_total,
        "hr_review_pending_attendance_total": hr_review_hours_total,
        "employees_with_unresolved_missed_checkouts": affected_emps,
        "hr_review_required": total_review_items > 0,
        "hr_review_warning": (
            f"{total_review_items} HR-review-pending item(s) "
            f"({unresolved_total} missed checkout, {hr_review_hours_total} short/insufficient hours, {pending_ot_total} pending overtime [{pending_ot_hours_total}h]) "
            f"across {affected_emps} employee(s) require HR review before publishing payroll."
            if total_review_items > 0
            else None
        ),
        "slips": slips,
    }


@router.post("/payroll/runs/generate")
async def generate_payroll_run(body: PayrollRunIn, user: dict = Depends(require_roles("hr_admin", "org_admin"))):
    oid = org_id_of(user)
    existing_run = await db.payroll_runs.find_one({"org_id": oid, "month": body.month}, NO_ID)
    if existing_run:
        if existing_run.get("locked"):
            raise HTTPException(409, f"Payroll period {body.month} is locked and cannot be regenerated")
        raise HTTPException(409, f"Payroll run for {body.month} already exists (duplicate payroll prevented)")

    statutory, slips = await _build_payroll_preview_rows(oid, body)
    total_gross = money(sum((D(s["gross_earnings"]) for s in slips), Decimal("0.00")))
    total_net = money(sum((D(s["net_pay_str"]) for s in slips), Decimal("0.00")))

    unconfigured_codes = [str(s.get("employee_code") or s["user_id"]) for s in slips if not s.get("salary_configured")]
    mid_month_codes = [str(s.get("employee_code") or s["user_id"]) for s in slips if s.get("mid_month_revision")]
    proration_pol = statutory.get("_proration_policy", DEFAULT_PRORATION_POLICY)
    mid_month_confirmed = bool(proration_pol.get("mid_month_revision_confirmed", False))
    eligible_user_ids, snapshot_digest = _compute_payroll_snapshot_digest(slips)
    run_id = new_id()
    run_doc = {
        "id": run_id,
        "org_id": oid,
        "month": body.month,
        "status": "draft",
        "locked": False,
        "published": False,
        "employee_count": len(slips),
        "eligible_user_ids": eligible_user_ids,
        "snapshot_digest": snapshot_digest,
        "unconfigured_employees_count": len(unconfigured_codes),
        "unconfigured_employee_codes": unconfigured_codes,
        "mid_month_revision_employees_count": len(mid_month_codes),
        "mid_month_revision_employee_codes": mid_month_codes,
        "mid_month_policy_confirmed": mid_month_confirmed,
        "mid_month_policy_block_required": len(mid_month_codes) > 0 and not mid_month_confirmed,
        "total_gross": str(total_gross),
        "total_net": str(total_net),
        "statutory_snapshot": statutory,
        "generated_by": user["id"],
        "created_at": now_utc().isoformat(),
    }
    try:
        await db.payroll_runs.insert_one(dict(run_doc))
    except DuplicateKeyError:
        raise HTTPException(409, f"Duplicate payroll run for {body.month}")

    for s in slips:
        slip_doc = {
            "id": new_id(),
            "org_id": oid,
            "run_id": run_id,
            "published": False,
            "status": "draft",
            "created_at": now_utc().isoformat(),
            **s,
        }
        await db.payslips.replace_one({"org_id": oid, "user_id": s["user_id"], "month": body.month}, slip_doc, upsert=True)

    await record_audit(oid, user["id"], "payroll_generate", "payroll_run", run_id, after={"month": body.month, "count": len(slips), "total_net": str(total_net)})
    return {**run_doc, "slips_generated": len(slips)}


@router.post("/payroll/runs/{run_id}/regenerate")
async def regenerate_payroll_run(
    run_id: str,
    body: Optional[PayrollRunIn] = None,
    user: dict = Depends(require_roles("hr_admin", "org_admin")),
):
    """Regenerate an unlocked, unpublished draft/stale payroll run with current overtime eligibility."""
    oid = org_id_of(user)
    run = await db.payroll_runs.find_one({"id": run_id, "org_id": oid}, NO_ID)
    if not run:
        raise HTTPException(404, "Payroll run not found")
    if run.get("locked") or run.get("published"):
        raise HTTPException(409, "Published or locked payroll runs are immutable and cannot be regenerated")

    payload = body or PayrollRunIn(month=run["month"])
    if payload.month != run["month"]:
        raise HTTPException(400, "Regeneration month must match the existing payroll run month")

    statutory, slips = await _build_payroll_preview_rows(oid, payload)
    total_gross = money(sum((D(s["gross_earnings"]) for s in slips), Decimal("0.00")))
    total_net = money(sum((D(s["net_pay_str"]) for s in slips), Decimal("0.00")))
    ts = now_utc().isoformat()

    unconfigured_codes = [str(s.get("employee_code") or s["user_id"]) for s in slips if not s.get("salary_configured")]
    mid_month_codes = [str(s.get("employee_code") or s["user_id"]) for s in slips if s.get("mid_month_revision")]
    proration_pol = statutory.get("_proration_policy", DEFAULT_PRORATION_POLICY)
    mid_month_confirmed = bool(proration_pol.get("mid_month_revision_confirmed", False))
    eligible_user_ids, snapshot_digest = _compute_payroll_snapshot_digest(slips)
    await db.payroll_runs.update_one(
        {"id": run_id, "org_id": oid, "locked": {"$ne": True}, "published": {"$ne": True}},
        {
            "$set": {
                "status": "draft",
                "stale_draft": False,
                "stale_reason": None,
                "employee_count": len(slips),
                "eligible_user_ids": eligible_user_ids,
                "snapshot_digest": snapshot_digest,
                "unconfigured_employees_count": len(unconfigured_codes),
                "unconfigured_employee_codes": unconfigured_codes,
                "mid_month_revision_employees_count": len(mid_month_codes),
                "mid_month_revision_employee_codes": mid_month_codes,
                "mid_month_policy_confirmed": mid_month_confirmed,
                "mid_month_policy_block_required": len(mid_month_codes) > 0 and not mid_month_confirmed,
                "total_gross": str(total_gross),
                "total_net": str(total_net),
                "statutory_snapshot": statutory,
                "regenerated_by": user["id"],
                "regenerated_at": ts,
            }
        },
    )
    for s in slips:
        slip_doc = {
            "id": new_id(),
            "org_id": oid,
            "run_id": run_id,
            "published": False,
            "status": "draft",
            "created_at": ts,
            **s,
        }
        await db.payslips.replace_one({"org_id": oid, "user_id": s["user_id"], "month": run["month"]}, slip_doc, upsert=True)

    await record_audit(oid, user["id"], "payroll_regenerate", "payroll_run", run_id, after={"month": run["month"], "total_net": str(total_net)})
    return {"ok": True, "id": run_id, "month": run["month"], "status": "draft", "stale_draft": False, "total_gross": str(total_gross), "total_net": str(total_net), "slips_generated": len(slips)}


async def _verify_live_payroll_consistency(oid: str, run: dict[str, Any]) -> None:
    """
    Live-verify eligible employee identities, salary coverage, mid-month proration policy
    confirmation, and calculation snapshot before approving or publishing payroll.
    Detects newly added, removed/exited, or same-count substituted employees as well as
    changed salary/attendance calculations and unconfirmed mid-month proration policies.
    """
    live_statutory, live_slips = await _build_payroll_preview_rows(oid, PayrollRunIn(month=run["month"]))
    live_unconf = [str(s.get("employee_code") or s["user_id"]) for s in live_slips if not s.get("salary_configured")]
    if live_unconf:
        codes = ", ".join(live_unconf[:5])
        raise HTTPException(
            409,
            f"Cannot finalize payroll for {run['month']}: {len(live_unconf)} employee(s) have Salary Not Configured ({codes}). Configure verified salary structures and regenerate the draft first.",
        )

    live_proration = live_statutory.get("_proration_policy") or DEFAULT_PRORATION_POLICY
    live_mid_month = [str(s.get("employee_code") or s["user_id"]) for s in live_slips if s.get("mid_month_revision")]
    if live_mid_month and not bool(live_proration.get("mid_month_revision_confirmed", False)):
        codes = ", ".join(live_mid_month[:5])
        raise HTTPException(
            409,
            f"Payroll approval is blocked for {run['month']} because {len(live_mid_month)} employee(s) ({codes}) "
            "have a mid-month salary revision and your salary proration policy is not yet confirmed. "
            "Confirm your salary proration policy under Payroll Reconciliation before proceeding.",
        )

    live_ids, live_digest = _compute_payroll_snapshot_digest(live_slips)
    stored_ids = run.get("eligible_user_ids")
    if stored_ids is None:
        # Backward compatibility for pre-12H runs: derive stored employee IDs from generated payslips
        stored_slips = await db.payslips.find(
            {"org_id": oid, "run_id": run["id"]},
            {"_id": 0, "user_id": 1},
        ).to_list(2000)
        stored_ids = sorted(str(s["user_id"]) for s in stored_slips)

    live_set = set(live_ids)
    stored_set = set(str(x) for x in stored_ids)
    if live_set != stored_set:
        added = len(live_set - stored_set)
        removed = len(stored_set - live_set)
        raise HTTPException(
            409,
            f"Payroll draft for {run['month']} is out of sync with current eligible employees "
            f"(+{added} added, -{removed} removed). Please regenerate the payroll draft before finalising.",
        )

    stored_digest = run.get("snapshot_digest")
    if stored_digest:
        if live_digest != stored_digest:
            raise HTTPException(
                409,
                f"Payroll draft for {run['month']} no longer matches live salary or attendance calculations. "
                "Please regenerate the payroll draft before finalising.",
            )
    else:
        live_gross = str(money(sum((D(s["gross_earnings"]) for s in live_slips), Decimal("0.00"))))
        live_net = str(money(sum((D(s["net_pay_str"]) for s in live_slips), Decimal("0.00"))))
        if live_gross != str(run.get("total_gross")) or live_net != str(run.get("total_net")):
            raise HTTPException(
                409,
                f"Payroll draft for {run['month']} totals differ from live calculations. "
                "Please regenerate the payroll draft before finalising.",
            )


@router.post("/payroll/runs/{run_id}/approve")
async def approve_payroll_run(run_id: str, user: dict = Depends(require_roles("org_admin", "principal", "hr_admin"))):
    oid = org_id_of(user)
    run = await db.payroll_runs.find_one({"id": run_id, "org_id": oid}, NO_ID)
    if not run:
        raise HTTPException(404, "Payroll run not found")
    if run.get("locked"):
        raise HTTPException(409, "Payroll run is already locked")
    if run.get("status") != "draft":
        raise HTTPException(
            409,
            f"Payroll run for {run['month']} is already {run.get('status') or 'processed'} and cannot be approved again.",
        )
    if run.get("stale_draft") is True and not run.get("published"):
        reason_lbl = (run.get("stale_reason") or "underlying payroll data changed").replace("_", " ")
        raise HTTPException(
            409,
            f"Payroll draft for {run['month']} is stale ({reason_lbl}). Please regenerate the payroll draft before approving.",
        )
    unconf_cnt = int(run.get("unconfigured_employees_count") or 0)
    if unconf_cnt > 0:
        codes = ", ".join((run.get("unconfigured_employee_codes") or [])[:5])
        raise HTTPException(
            409,
            f"Cannot approve payroll for {run['month']}: {unconf_cnt} employee(s) have Salary Not Configured ({codes}). Configure verified salary structures and regenerate the draft first.",
        )
    await _verify_live_payroll_consistency(oid, run)

    cond: dict[str, Any] = {
        "id": run_id,
        "org_id": oid,
        "status": "draft",
        "locked": {"$ne": True},
        "stale_draft": {"$ne": True},
    }
    if run.get("snapshot_digest"):
        cond["snapshot_digest"] = run["snapshot_digest"]
    approved_doc = await db.payroll_runs.find_one_and_update(
        cond,
        {"$set": {"status": "approved", "approved_by": user["id"], "approved_at": now_utc().isoformat()}},
        projection=NO_ID,
        return_document=ReturnDocument.AFTER,
    )
    if not approved_doc:
        raise HTTPException(409, "Payroll draft changed concurrently during approval. Please regenerate and retry.")
    await record_audit(oid, user["id"], "payroll_approve", "payroll_run", run_id)
    return {"ok": True, "id": run_id, "status": "approved"}


@router.post("/payroll/runs/{run_id}/publish")
async def publish_payroll_run(
    run_id: str,
    demo_mode: bool = Query(default=False),
    acknowledge_hr_review: bool = Query(default=False),
    acknowledge_reason: Optional[str] = Query(default=None, max_length=300),
    user: dict = Depends(require_roles("org_admin", "hr_admin")),
):
    oid = org_id_of(user)
    run = await db.payroll_runs.find_one({"id": run_id, "org_id": oid}, NO_ID)
    if not run:
        raise HTTPException(404, "Payroll run not found")
    if run.get("published") or run.get("status") == "published":
        raise HTTPException(409, f"Payroll run for {run['month']} is already published.")
    if run.get("stale_draft") is True and not run.get("published"):
        reason_lbl = (run.get("stale_reason") or "underlying payroll data changed").replace("_", " ")
        raise HTTPException(
            409,
            f"Payroll draft for {run['month']} is stale ({reason_lbl}) after generation. "
            "Please regenerate and re-approve the payroll run before publishing.",
        )
    if run.get("status") != "approved":
        raise HTTPException(400, "Payroll run must be approved before publication")
    unconf_cnt = int(run.get("unconfigured_employees_count") or 0)
    if unconf_cnt > 0 and not run.get("published"):
        codes = ", ".join((run.get("unconfigured_employee_codes") or [])[:5])
        raise HTTPException(
            409,
            f"Cannot publish payroll for {run['month']}: {unconf_cnt} employee(s) have Salary Not Configured ({codes}). Configure verified salary structures and regenerate the draft first.",
        )
    if not run.get("published"):
        await _verify_live_payroll_consistency(oid, run)
    org = await db.organisations.find_one({"id": oid}, NO_ID) or {}
    from services.overtime_service import resolve_overtime_payout_mode
    ot_mode = resolve_overtime_payout_mode(org.get("attendance_policy") or {})
    # Stage 5F.2E.3B + 3C + 3D.1 + 10B: Always count HR-review-pending attendance AND pending overtime
    pending_hr_cnt = await db.attendance.count_documents(
        {
            "org_id": oid,
            "date": {"$regex": f"^{run['month']}"},
            "verification_status": {"$ne": "verified"},
            "$or": [
                {"hr_review_required": True},
                {"missed_checkout": True, "punch_out": None},
            ],
        }
    )
    pending_ot_cnt = (
        await db.attendance.count_documents(
            {
                "org_id": oid,
                "date": {"$regex": f"^{run['month']}"},
                "overtime_hours": {"$gt": 0},
                "overtime_approval_status": {"$in": ["pending", None, ""]},
            }
        )
        if ot_mode == "approved_only"
        else 0
    )
    total_gate_cnt = pending_hr_cnt + pending_ot_cnt
    clean_ack_reason = (acknowledge_reason or "").strip() or None
    if total_gate_cnt > 0:
        if not acknowledge_hr_review:
            raise HTTPException(
                409,
                f"{total_gate_cnt} pending HR review item(s) ({pending_hr_cnt} attendance, {pending_ot_cnt} overtime) exist for {run['month']}. "
                "Resolve them or pass acknowledge_hr_review=true with acknowledge_reason to finalize payroll.",
            )
        if not clean_ack_reason or len(clean_ack_reason) < 3:
            raise HTTPException(
                400,
                "An explicit acknowledge_reason (at least 3 characters) is required when publishing payroll with pending HR review items.",
            )
    # Part D: Enforce versioned statutory validation gate & restrict demonstration payroll to isolated test/demo orgs
    stat_cfg = org.get("payroll_statutory_config") or {}
    if demo_mode:
        if not _is_isolated_demo_org(org):
            raise HTTPException(
                403,
                "Demonstration payroll is restricted to isolated test or demonstration organisations and cannot bypass real payroll validation.",
            )
    else:
        current_hash = _statutory_config_hash(stat_cfg)
        is_valid = bool(stat_cfg.get("statutory_validated", False)) and (
            stat_cfg.get("validated_config_version_hash") == current_hash
        )
        if not is_valid:
            raise HTTPException(
                400,
                "Real payroll publication is blocked until the current statutory payroll configuration version is professionally reviewed and validated.",
            )
    pub_ts = now_utc().isoformat()
    ack_applied = bool(acknowledge_hr_review and pending_hr_cnt > 0)
    pub_cond: dict[str, Any] = {
        "id": run_id,
        "org_id": oid,
        "status": "approved",
        "published": {"$ne": True},
        "stale_draft": {"$ne": True},
        "unconfigured_employees_count": {"$in": [0, None]},
    }
    if run.get("snapshot_digest"):
        pub_cond["snapshot_digest"] = run["snapshot_digest"]
    pub_updated = await db.payroll_runs.find_one_and_update(
        pub_cond,
        {
            "$set": {
                "status": "published",
                "published": True,
                "governance_schema_version": 2,
                "overtime_governance_enforced": True,
                "demo_mode": demo_mode,
                "is_demonstration": demo_mode,
                "real_payroll_certified": not demo_mode,
                "validated_config_version": stat_cfg.get("validated_config_version") if not demo_mode else None,
                "validated_config_version_hash": stat_cfg.get("validated_config_version_hash") if not demo_mode else None,
                "published_by": user["id"],
                "published_at": pub_ts,
                "hr_review_acknowledged": ack_applied,
                "hr_review_acknowledged_by": user["id"] if ack_applied else None,
                "hr_review_acknowledged_at": pub_ts if ack_applied else None,
                "hr_review_acknowledged_count": pending_hr_cnt if ack_applied else 0,
                "hr_review_acknowledge_reason": clean_ack_reason if ack_applied else None,
            }
        },
        projection=NO_ID,
        return_document=ReturnDocument.AFTER,
    )
    if not pub_updated:
        raise HTTPException(
            409,
            "Payroll run was already published or changed concurrently. Refresh and verify payroll status before retrying.",
        )
    await db.payslips.update_many(
        {"org_id": oid, "run_id": run_id},
        {"$set": {"published": True, "status": "published", "demo_mode": demo_mode, "is_demonstration": demo_mode}},
    )
    await record_audit(
        oid,
        user["id"],
        "payroll_publish",
        "payroll_run",
        run_id,
        meta={
            "demo_mode": demo_mode,
            "acknowledge_hr_review": ack_applied,
            "pending_hr_review_count": pending_hr_cnt,
            "acknowledge_reason": clean_ack_reason if ack_applied else None,
            "acknowledged_at": pub_ts if ack_applied else None,
        },
    )
    return {"ok": True, "id": run_id, "status": "published", "demo_mode": demo_mode, "is_demonstration": demo_mode}


@router.post("/payroll/runs/{run_id}/lock")
async def lock_payroll_run(run_id: str, user: dict = Depends(require_roles("org_admin", "hr_admin"))):
    oid = org_id_of(user)
    run = await db.payroll_runs.find_one({"id": run_id, "org_id": oid}, NO_ID)
    if not run:
        raise HTTPException(404, "Payroll run not found")
    if run.get("locked"):
        raise HTTPException(409, "Payroll run is already locked")
    if not run.get("published") or run.get("status") != "published":
        raise HTTPException(400, "Only approved and published payroll runs can be locked.")
    if run.get("stale_draft") is True:
        raise HTTPException(409, "Cannot lock a stale payroll run. Regenerate and republish first.")
    if int(run.get("unconfigured_employees_count") or 0) > 0:
        raise HTTPException(409, "Cannot lock an incomplete payroll run with unconfigured employees.")

    locked_doc = await db.payroll_runs.find_one_and_update(
        {
            "id": run_id,
            "org_id": oid,
            "locked": {"$ne": True},
            "published": True,
            "status": "published",
            "stale_draft": {"$ne": True},
            "unconfigured_employees_count": {"$in": [0, None]},
        },
        {"$set": {"locked": True, "locked_by": user["id"], "locked_at": now_utc().isoformat()}},
        projection=NO_ID,
        return_document=ReturnDocument.AFTER,
    )
    if not locked_doc:
        raise HTTPException(409, "Payroll run state changed concurrently and cannot be locked.")
    await record_audit(oid, user["id"], "payroll_lock", "payroll_run", run_id)
    return {"ok": True, "id": run_id, "locked": True}


@router.post("/payroll/runs/{run_id}/adjustments")
async def add_payroll_adjustment(
    run_id: str,
    body: PayrollAdjustmentIn,
    user: dict = Depends(require_roles("hr_admin", "org_admin")),
):
    """Formal audited adjustment record for post-lock payroll corrections."""
    oid = org_id_of(user)
    run = await db.payroll_runs.find_one({"id": run_id, "org_id": oid}, NO_ID)
    if not run:
        raise HTTPException(404, "Payroll run not found")
    doc = {
        "id": new_id(),
        "org_id": oid,
        "run_id": run_id,
        "month": run["month"],
        "user_id": body.user_id,
        "amount_delta": str(money(D(body.amount_delta))),
        "reason": body.reason.strip(),
        "created_by": user["id"],
        "created_at": now_utc().isoformat(),
    }
    await db.payroll_adjustments.insert_one(dict(doc))
    await record_audit(oid, user["id"], "payroll_adjustment", "payroll_adjustment", doc["id"], after=doc)
    return doc


@router.get("/payroll/runs")
async def list_payroll_runs(user: dict = Depends(require_roles("hr_admin", "org_admin", "principal"))):
    oid = org_id_of(user)
    org = await db.organisations.find_one({"id": oid}, NO_ID) or {}
    proration_pol = normalize_proration_policy(org.get("payroll_proration_policy"))
    policy_confirmed = bool(proration_pol.get("mid_month_revision_confirmed", False))
    runs = await db.payroll_runs.find(org_filter(user), NO_ID).sort("month", -1).to_list(36)
    for r in runs:
        if r.get("published") or r.get("locked"):
            r.setdefault("mid_month_policy_block_required", False)
            continue
        mm_cnt = r.get("mid_month_revision_employees_count")
        if mm_cnt is None:
            # Backward compatibility for runs generated before Stage 12M.5F (e.g. existing March staging run)
            mm_cnt = await db.payslips.count_documents(
                {"org_id": oid, "run_id": r["id"], "mid_month_revision": True}
            )
            r["mid_month_revision_employees_count"] = int(mm_cnt)
        r["mid_month_policy_confirmed"] = policy_confirmed
        r["mid_month_policy_block_required"] = int(mm_cnt or 0) > 0 and not policy_confirmed
    return runs


@router.get("/payroll/payslips/{slip_id}")
async def get_single_payslip(slip_id: str, user: dict = Depends(current_user)):
    oid = org_id_of(user)
    slip = await db.payslips.find_one({"id": slip_id, "org_id": oid}, NO_ID)
    if not slip:
        raise HTTPException(404, "Payslip not found")
    is_hr = user.get("role") in ("hr_admin", "org_admin")
    if slip["user_id"] != user["id"] and not is_hr:
        raise HTTPException(403, "You are not authorised to access another employee's payslip")
    if not is_hr and not slip.get("published"):
        raise HTTPException(403, "Payslip is not published yet")
    return slip


@router.get("/payroll/payslips/{slip_id}/pdf")
async def download_payslip_pdf(slip_id: str, request: Request):
    user = await resolve_user_or_rt(request, scope="hr_report")
    oid = org_id_of(user)
    slip = await db.payslips.find_one({"id": slip_id, "org_id": oid}, NO_ID)
    if not slip:
        raise HTTPException(404, "Payslip not found")
    is_hr = user.get("role") in ("hr_admin", "org_admin")
    if slip["user_id"] != user["id"] and not is_hr:
        raise HTTPException(403, "You are not authorised to download another employee's payslip")
    if not is_hr and (not slip.get("published") or str(slip.get("status") or "").lower() in ("draft", "approved")):
        raise HTTPException(403, "Payslip is not published yet")
    org = await db.organisations.find_one(
        {"id": oid},
        {"_id": 0, "name": 1, "address": 1, "registered_address": 1, "city": 1, "state": 1, "pincode": 1},
    ) or {}
    emp_user = await db.users.find_one(
        {"id": slip["user_id"], "org_id": oid},
        {"_id": 0, "joining_date": 1, "date_of_joining": 1, "pan": 1, "uan": 1, "bank_details": 1, "bank_account": 1, "bank_name": 1},
    ) or {}
    from utils.pii_crypto import mask_bank_details, mask_pan, mask_uan
    masked_pan = mask_pan(emp_user.get("pan")) or (
        str(slip.get("pan")) if slip.get("pan") and str(slip.get("pan")) != "Not Provided" else ""
    )
    masked_uan = mask_uan(emp_user.get("uan")) or (
        str(slip.get("uan")) if slip.get("uan") and str(slip.get("uan")) != "Not Provided" else ""
    )
    masked_bank_str = ""
    raw_bank = emp_user.get("bank_details") or emp_user.get("bank_account")
    if raw_bank:
        mb = mask_bank_details(raw_bank)
        if isinstance(mb, dict) and mb:
            bname = str(mb.get("bank_name") or emp_user.get("bank_name") or "").strip()
            acct = str(mb.get("account_number") or mb.get("account_no") or "").strip()
            masked_bank_str = " · ".join(p for p in (bname, acct) if p)
        elif isinstance(raw_bank, str) and raw_bank.strip():
            s_acc = raw_bank.strip()
            masked_bank_str = f"****{s_acc[-4:]}" if len(s_acc) >= 4 else "****"
            if emp_user.get("bank_name"):
                masked_bank_str = f"{emp_user['bank_name']} · {masked_bank_str}"
    user_info = {
        "joining_date": str(emp_user.get("joining_date") or emp_user.get("date_of_joining") or "").strip(),
        "masked_pan": masked_pan,
        "masked_uan": masked_uan,
        "masked_bank": masked_bank_str,
    }
    try:
        pdf_bytes = render_payslip_pdf_bytes(slip, org.get("name", "Clock-In"), org_info=org, user_info=user_info)
    except ValueError as exc:
        raise HTTPException(422, str(exc))
    import re as _re
    safe_code = _re.sub(r"[^A-Za-z0-9_-]+", "_", str(slip.get("employee_code") or "EMP")).strip("_") or "EMP"
    safe_month = _re.sub(r"[^0-9-]+", "", str(slip.get("month") or "")) or "payslip"
    return Response(
        content=pdf_bytes,
        media_type="application/pdf",
        headers={"Content-Disposition": f'attachment; filename="Payslip_{safe_code}_{safe_month}.pdf"'},
    )


# ========================================================================
# PART G — EXPENSE & REIMBURSEMENT MANAGEMENT
# ========================================================================

DEFAULT_EXPENSE_CATEGORIES = ["Travel", "Food", "Accommodation", "Fuel", "Medical", "Internet", "Other"]


class ClaimSubmitV2In(BaseModel):
    category: str = Field(..., min_length=2, max_length=60)
    amount: str
    date: str = Field(..., pattern=r"^\d{4}-\d{2}-\d{2}$")
    description: str = Field(..., min_length=3, max_length=500)
    receipt_path: Optional[str] = None


class ClaimDecisionIn(BaseModel):
    action: Literal["approve", "reject", "mark_reimbursed"]
    rejection_reason: Optional[str] = None


@router.get("/hr/expense-categories")
async def get_expense_categories(user: dict = Depends(current_user)):
    oid = org_id_of(user)
    org = await db.organisations.find_one({"id": oid}, {"_id": 0, "expense_categories": 1}) or {}
    return org.get("expense_categories") or DEFAULT_EXPENSE_CATEGORIES


@router.put("/hr/expense-categories")
async def update_expense_categories(
    categories: list[str],
    user: dict = Depends(require_roles("hr_admin", "org_admin")),
):
    oid = org_id_of(user)
    clean = [c.strip() for c in categories if c.strip()]
    if not clean:
        raise HTTPException(400, "At least one expense category is required")
    await db.organisations.update_one({"id": oid}, {"$set": {"expense_categories": clean}})
    await record_audit(oid, user["id"], "update_expense_categories", "organisation", oid, after=clean)
    return {"ok": True, "categories": clean}


@router.post("/hr/claims/submit")
async def submit_claim_v2(body: ClaimSubmitV2In, user: dict = Depends(current_user)):
    oid = org_id_of(user)
    amt = money(D(body.amount))
    if amt <= Decimal("0.00"):
        raise HTTPException(400, "Claim amount must be greater than zero")

    # Duplicate claim detection
    dup = await db.claims.find_one(
        {
            "org_id": oid,
            "user_id": user["id"],
            "category": body.category.strip(),
            "date": body.date,
            "amount": float(amt),
            "status": {"$nin": ["rejected", "cancelled"]},
        },
        NO_ID,
    )
    if dup:
        raise HTTPException(409, "Duplicate expense claim detected for the same category, date, and amount")

    claim_id = new_id()
    if body.receipt_path:
        from storage import claim_internal_file_reference
        await claim_internal_file_reference(db, oid, body.receipt_path, ref_kind="expense_receipt", ref_id=claim_id, owner_id=user["id"], require_db_record=False)
    doc = {
        "id": claim_id,
        "org_id": oid,
        "user_id": user["id"],
        "user_name": user.get("name"),
        "department": user.get("department", "General"),
        "category": body.category.strip(),
        "amount": float(amt),
        "amount_str": str(amt),
        "date": body.date,
        "description": body.description.strip(),
        "receipt_path": body.receipt_path,
        "status": "pending",
        "reimbursement_status": "unpaid",
        "rejection_reason": None,
        "created_at": now_utc().isoformat(),
    }
    try:
        await db.claims.insert_one(dict(doc))
    except Exception:
        if body.receipt_path:
            from storage import release_internal_file_reference
            await release_internal_file_reference(db, oid, body.receipt_path, ref_kind="expense_receipt", ref_id=claim_id)
        raise
    await record_audit(oid, user["id"], "submit_expense_claim", "claim", doc["id"], after={"category": doc["category"], "amount": str(amt)})
    return doc


@router.post("/hr/claims/{claim_id}/decision")
async def decide_claim_v2(
    claim_id: str,
    body: ClaimDecisionIn,
    user: dict = Depends(require_roles("hod", "manager", "hr_admin", "org_admin", "principal")),
):
    oid = org_id_of(user)
    claim = await db.claims.find_one({"id": claim_id, "org_id": oid}, NO_ID)
    if not claim:
        raise HTTPException(404, "Expense claim not found")
    if user.get("role") == "hod" and claim.get("department") != user.get("department"):
        raise HTTPException(403, "HOD can only decide claims within their own department")
    if claim["user_id"] == user["id"]:
        raise HTTPException(403, "Self-approval of expense claims is prohibited")
    if body.action == "reject" and not (body.rejection_reason or "").strip():
        raise HTTPException(400, "rejection_reason is required when rejecting a claim")

    upd: dict[str, Any] = {"decided_by": user["id"], "decided_at": now_utc().isoformat()}
    if body.action == "approve":
        upd["status"] = "approved"
    elif body.action == "reject":
        upd["status"] = "rejected"
        upd["rejection_reason"] = body.rejection_reason.strip()
    elif body.action == "mark_reimbursed":
        if user.get("role") not in ("hr_admin", "org_admin"):
            raise HTTPException(403, "Only HR or Organisation Admin can mark claims reimbursed")
        if claim.get("status") != "approved":
            raise HTTPException(400, "Claim must be approved before marking reimbursed")
        upd["status"] = "paid"
        upd["reimbursement_status"] = "reimbursed_recorded"

    await db.claims.update_one({"id": claim_id, "org_id": oid}, {"$set": upd})
    await record_audit(oid, user["id"], f"claim_{body.action}", "claim", claim_id, after=upd)
    return {"ok": True, "id": claim_id, **upd}


@router.get("/hr/claims/monthly-report")
async def monthly_expense_report(
    month: str = Query(..., pattern=r"^\d{4}-\d{2}$"),
    user: dict = Depends(require_roles("hr_admin", "org_admin", "principal", "hod")),
):
    oid = org_id_of(user)
    q: dict[str, Any] = {"org_id": oid, "date": {"$regex": f"^{month}"}}
    if user.get("role") == "hod":
        q["department"] = user.get("department")
    rows = await db.claims.find(q, NO_ID).to_list(2000)
    by_cat: dict[str, Decimal] = {}
    total = Decimal("0.00")
    for r in rows:
        amt = D(r.get("amount", 0))
        cat = r.get("category", "Other")
        by_cat[cat] = by_cat.get(cat, Decimal("0.00")) + amt
        total += amt
    return {
        "month": month,
        "count": len(rows),
        "total_amount": str(money(total)),
        "by_category": {k: str(money(v)) for k, v in by_cat.items()},
    }


# ========================================================================
# PARTS J & K — HR WORKFORCE SUMMARY & UNIFIED ORG-ISOLATED EXPORTS
# ========================================================================


@router.get("/hr/workforce-summary")
async def hr_workforce_summary(user: dict = Depends(require_roles("hr_admin", "org_admin", "principal"))):
    oid = org_id_of(user)
    total = await db.users.count_documents({"org_id": oid, "role": {"$ne": "super_admin"}})
    active = await db.users.count_documents({"org_id": oid, "active": True, "role": {"$ne": "super_admin"}})
    inactive = max(0, total - active)
    probation = await db.users.count_documents({"org_id": oid, "employment_status": "probation"})
    exited = await db.users.count_documents({"org_id": oid, "employment_status": "exited"})
    pending_leaves = await db.leaves.count_documents({"org_id": oid, "status": {"$in": ["pending", "pending_hod", "pending_hr", "pending_principal"]}})
    pending_claims = await db.claims.count_documents({"org_id": oid, "status": "pending"})
    pending_ext = await db.extended_requests.count_documents({"org_id": oid, "status": "pending"})
    latest_run = await db.payroll_runs.find({"org_id": oid}, NO_ID).sort("month", -1).limit(1).to_list(1)
    return {
        "total_employees": total,
        "active_employees": active,
        "inactive_employees": inactive,
        "probation_count": probation,
        "exited_count": exited,
        "pending_approvals": {
            "leaves": pending_leaves,
            "claims": pending_claims,
            "extended_requests": pending_ext,
            "total": pending_leaves + pending_claims + pending_ext,
        },
        "latest_payroll_run": latest_run[0] if latest_run else None,
    }


@router.get("/reports/export/{report_type}")
async def unified_report_export(
    report_type: Literal["employees", "leave_balances", "payroll_register", "claims", "rosters", "overtime"],
    request: Request,
    month: Optional[str] = None,
):
    user = await resolve_user_or_rt(request, scope="hr_report")
    if user.get("role") not in ("hr_admin", "org_admin", "principal", "hod"):
        raise HTTPException(403, "Not authorised to export reports")
    oid = org_id_of(user)
    if report_type == "payroll_register" and user.get("role") not in ("hr_admin", "org_admin"):
        raise HTTPException(403, "Only HR or Organisation Admin can export payroll registers")

    month_prefix = month or date.today().strftime("%Y-%m")
    buf = io.StringIO()
    w = csv.writer(buf)

    if report_type == "employees":
        q: dict[str, Any] = {"org_id": oid, "role": {"$ne": "super_admin"}}
        if user.get("role") == "hod":
            q["department"] = user.get("department")
        w.writerow(["Employee Code", "Name", "Email", "Department", "Designation", "Role", "Status", "Joining Date"])
        for u in await db.users.find(q, NO_ID).sort("name", 1).to_list(2000):
            w.writerow([u.get("employee_code"), u.get("name"), u.get("email"), u.get("department"), u.get("designation"), u.get("role"), u.get("employment_status", "active" if u.get("active", True) else "inactive"), u.get("joining_date")])
    elif report_type == "leave_balances":
        q = {"org_id": oid, "active": True, "role": {"$ne": "super_admin"}}
        if user.get("role") == "hod":
            q["department"] = user.get("department")
        w.writerow(["Employee Code", "Name", "Department", "Casual", "Sick", "Earned"])
        for u in await db.users.find(q, NO_ID).to_list(2000):
            b = u.get("leave_balance") or {}
            w.writerow([u.get("employee_code"), u.get("name"), u.get("department"), b.get("casual", 0), b.get("sick", 0), b.get("earned", 0)])
    elif report_type == "payroll_register":
        w.writerow([
            "Month", "Employee Code", "Name", "Department", "Proration Method",
            "Eligible Days", "Payable Days", "LOP Days", "Basic", "HRA", "DA",
            "Special Allowance", "Overtime Pay", "Gross", "EPF", "ESI", "PT",
            "Total Deductions", "Net Pay", "Published",
        ])
        for s in await db.payslips.find({"org_id": oid, "month": month_prefix}, NO_ID).to_list(2000):
            earn = s.get("earnings") if isinstance(s.get("earnings"), dict) else {}
            ded = s.get("deductions") if isinstance(s.get("deductions"), dict) else {}
            w.writerow([
                s.get("month"), s.get("employee_code"), s.get("employee_name"), s.get("department"),
                s.get("proration_method", "calendar_days"),
                s.get("eligible_days", s.get("standard_days", 30)),
                s.get("payable_days", 30), s.get("lop_days", 0),
                earn.get("basic", "0.00"), earn.get("hra", "0.00"), earn.get("da", "0.00"),
                earn.get("special_allowance", "0.00"), earn.get("overtime_pay", "0.00"),
                s.get("gross_earnings", s.get("gross_pay", 0)),
                ded.get("epf_employee", "0.00"), ded.get("esi_employee", "0.00"), ded.get("professional_tax", "0.00"),
                s.get("total_deductions", 0), s.get("net_pay_str", s.get("net_pay", 0)),
                s.get("published", False),
            ])
    elif report_type == "claims":
        q = {"org_id": oid, "date": {"$regex": f"^{month_prefix}"}}
        if user.get("role") == "hod":
            q["department"] = user.get("department")
        w.writerow(["Date", "Employee", "Department", "Category", "Amount", "Status", "Reimbursement"])
        for c in await db.claims.find(q, NO_ID).to_list(2000):
            w.writerow([c.get("date"), c.get("user_name"), c.get("department"), c.get("category"), c.get("amount"), c.get("status"), c.get("reimbursement_status", "")])
    elif report_type == "rosters":
        q = {"org_id": oid}
        if user.get("role") == "hod":
            q["department"] = user.get("department")
        w.writerow(["Scope", "Department", "User ID", "Shift Name", "Effective From", "Effective To"])
        for r in await db.rosters.find(q, NO_ID).to_list(1000):
            w.writerow([r.get("scope"), r.get("department"), r.get("user_id") or "", r.get("shift_name"), r.get("effective_from"), r.get("effective_to") or ""])
    elif report_type == "overtime":
        from services.overtime_service import compute_record_overtime_breakdown, resolve_overtime_payout_mode
        org_doc = await db.organisations.find_one({"id": oid}, NO_ID) or {}
        ot_mode = resolve_overtime_payout_mode(org_doc.get("attendance_policy") or {})
        w.writerow(["Date", "User ID", "Status", "Classification", "Hours", "Recorded Overtime", "Approval Status", "Approved Hours", "Payable Hours"])
        ot_q: dict[str, Any] = {"org_id": oid, "date": {"$regex": f"^{month_prefix}"}, "overtime_hours": {"$gt": 0}}
        if user.get("role") == "hod":
            dept_uids = [
                u["id"]
                for u in await db.users.find({"org_id": oid, "department": user.get("department")}, {"_id": 0, "id": 1}).to_list(1000)
            ]
            ot_q["user_id"] = {"$in": dept_uids}
        for a in await db.attendance.find(ot_q, NO_ID).to_list(5000):
            bd = compute_record_overtime_breakdown(a, ot_mode)
            w.writerow([
                a.get("date"),
                a.get("user_id"),
                a.get("status"),
                a.get("attendance_classification", a.get("status")),
                a.get("hours", 0),
                float(bd["recorded_hours"]),
                bd["effective_status"],
                float(bd["approved_hours"]),
                float(bd["payable_hours"]),
            ])

    return Response(
        content=buf.getvalue(),
        media_type="text/csv",
        headers={"Content-Disposition": f'attachment; filename="clockin_{report_type}_{month_prefix}.csv"'},
    )


class OvertimeDecisionIn(BaseModel):
    action: Literal["approve", "partial", "reject"]
    approved_hours: Optional[float] = Field(default=None, ge=0.0, le=24.0)
    remarks: Optional[str] = Field(default=None, max_length=300)


@router.get("/overtime/approvals")
async def get_overtime_approvals_queue(
    status: Optional[str] = Query(default="all"),
    from_date: Optional[str] = Query(default=None),
    to_date: Optional[str] = Query(default=None),
    department: Optional[str] = Query(default=None),
    search: Optional[str] = Query(default=None),
    user: dict = Depends(require_roles("hr_admin", "org_admin", "principal")),
):
    from services.overtime_service import list_overtime_approvals
    return await list_overtime_approvals(
        org_id_of(user),
        status_filter=status,
        from_date=from_date,
        to_date=to_date,
        department=department,
        search=search,
    )


@router.post("/overtime/approvals/{attendance_id}/decide")
async def post_overtime_approval_decision(
    attendance_id: str,
    body: OvertimeDecisionIn,
    user: dict = Depends(require_roles("hr_admin", "org_admin", "principal")),
):
    from services.overtime_service import decide_overtime_approval
    return await decide_overtime_approval(
        org_id_of(user),
        attendance_id,
        action=body.action,
        approved_hours=body.approved_hours,
        remarks=body.remarks,
        actor=user,
    )


@router.get("/overtime/approvals/history")
async def get_overtime_approvals_history(
    limit: int = Query(default=50, ge=1, le=200),
    user: dict = Depends(require_roles("hr_admin", "org_admin", "principal")),
):
    oid = org_id_of(user)
    rows = await db.overtime_approvals.find({"org_id": oid}, NO_ID).sort("decided_at", -1).limit(limit).to_list(limit)
    return {"items": rows}


class CompOffDecisionIn(BaseModel):
    action: Literal["approve_half", "approve_full", "reject"]
    remarks: Optional[str] = Field(default=None, max_length=300)


@router.get("/comp-off/dashboard")
async def get_comp_off_hr_dashboard(
    status: Optional[str] = Query(default="all"),
    user: dict = Depends(require_roles("hr_admin", "org_admin", "principal")),
):
    from services.comp_off_service import list_hr_comp_off_dashboard
    return await list_hr_comp_off_dashboard(org_id_of(user), status_filter=status)


@router.post("/comp-off/approvals/{attendance_id}/decide")
async def post_comp_off_decision(
    attendance_id: str,
    body: CompOffDecisionIn,
    user: dict = Depends(require_roles("hr_admin", "org_admin", "principal")),
):
    from services.comp_off_service import decide_comp_off_approval
    return await decide_comp_off_approval(
        org_id_of(user),
        attendance_id,
        action=body.action,
        remarks=body.remarks,
        actor=user,
    )


@router.get("/comp-off/my-summary")
async def get_my_comp_off_summary(user: dict = Depends(current_user)):
    from services.comp_off_service import get_employee_comp_off_summary
    return await get_employee_comp_off_summary(org_id_of(user), user["id"])


@router.post("/leaves/{leave_id}/cancel")
async def cancel_pending_leave(leave_id: str, user: dict = Depends(current_user)):
    """Permitted employee cancellation of own pending leave — releases reserved Comp-Off credits cleanly."""
    oid = org_id_of(user)
    item = await db.leaves.find_one({"id": leave_id, "org_id": oid}, NO_ID)
    if not item:
        raise HTTPException(404, "Leave request not found")
    if item["user_id"] != user["id"] and user.get("role") not in ("hr_admin", "org_admin"):
        raise HTTPException(403, "Not authorized to cancel this leave request")
    if item.get("status") not in ("pending", "pending_hod", "pending_hr", "pending_principal"):
        raise HTTPException(400, f"Cannot cancel a leave request with status '{item.get('status')}'")
    ts = now_utc().isoformat()
    await db.leaves.update_one(
        {"id": leave_id, "org_id": oid},
        {"$set": {"status": "cancelled", "status_label": "Cancelled", "cancelled_by": user["id"], "cancelled_at": ts, "updated_at": ts}},
    )
    if item.get("leave_type") == "comp_off":
        from services.comp_off_service import release_comp_off_for_leave
        await release_comp_off_for_leave(oid, item)
    await record_audit(oid, user["id"], "leave_cancelled", "leave", leave_id)
    return {"ok": True, "id": leave_id, "status": "cancelled"}
