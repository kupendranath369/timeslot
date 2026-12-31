"""
Clock-In Stage 3 Router — Institutional Management, Biometric Hardware, Policies,
Shift Rosters, Optional Education Features, Approval Workflows, Privacy & Super Admin Health.
Covers Parts B, D, E, F, G, H, I, J, K.
"""
from __future__ import annotations

import asyncio
import hashlib
import hmac
import secrets
from datetime import date, datetime, timedelta, timezone
from typing import Any, Literal, Optional

from fastapi import APIRouter, Depends, Header, HTTPException, Query
from pydantic import BaseModel, Field
from pymongo import ReturnDocument

from core import (
    NO_ID,
    current_user,
    db,
    new_id,
    now_utc,
    org_filter,
    org_id_of,
    record_audit,
    require_roles,
)
from services.attendance_service import (
    DEFAULT_ATTENDANCE_CONFIG,
    DEFAULT_EXTENDED_POLICY,
    DEFAULT_PRIVACY_POLICY,
    GPS_POLICY_DEFAULTS,
    count_valid_org_campuses,
    get_org_attendance_bundle,
    invalidate_org_cache,
    process_missed_checkouts,
    record_unified_punch,
    resolve_effective_shift,
)

router = APIRouter()

# ========================================================================
# PART B — CONFIGURABLE ATTENDANCE METHODS & CHANNELS
# ========================================================================


class AttendanceConfigIn(BaseModel):
    mobile_gps: Optional[bool] = None
    geofence: Optional[bool] = None
    selfie: Optional[bool] = None
    biometric_hardware: Optional[bool] = None
    web: Optional[bool] = None
    hybrid: Optional[bool] = None
    hardware_only: Optional[bool] = None


@router.get("/attendance/config")
async def get_my_attendance_config(user: dict = Depends(current_user)):
    """Returns effective attendance config & privacy notice for the authenticated employee's org."""
    oid = org_id_of(user)
    org, cfg, methods, policy = await get_org_attendance_bundle(oid, user.get("office_id"))
    privacy = {**DEFAULT_PRIVACY_POLICY, **(org.get("privacy_policy") or {})}
    return {
        "org_id": oid,
        "org_name": org.get("name"),
        "timezone": policy.get("timezone", "Asia/Kolkata"),
        "attendance_config": cfg,
        "attendance_methods": methods,
        "education_mode": bool(org.get("education_mode", False)),
        "privacy": privacy,
    }


@router.get("/org-admin/attendance-config")
async def get_org_attendance_config(user: dict = Depends(require_roles("org_admin", "hr_admin", "principal"))):
    oid = org_id_of(user)
    org, cfg, methods, policy = await get_org_attendance_bundle(oid)
    return {
        "org_id": oid,
        "attendance_config": cfg,
        "attendance_methods": methods,
        "education_mode": bool(org.get("education_mode", False)),
        "timezone": policy.get("timezone", "Asia/Kolkata"),
    }


@router.put("/org-admin/attendance-config")
async def update_org_attendance_config(
    body: AttendanceConfigIn,
    user: dict = Depends(require_roles("org_admin", "hr_admin")),
):
    oid = org_id_of(user)
    org = await db.organisations.find_one({"id": oid}, NO_ID)
    if not org:
        raise HTTPException(404, "Organisation not found")
    before = {**DEFAULT_ATTENDANCE_CONFIG, **(org.get("attendance_config") or {})}
    updates = {k: v for k, v in body.model_dump().items() if v is not None}
    after = {**before, **updates}

    # Sync legacy attendance_methods flags for seamless compatibility
    methods = dict(org.get("attendance_methods") or {})
    if "mobile_gps" in updates:
        methods["gps"] = bool(updates["mobile_gps"])
    if "geofence" in updates:
        methods["geofence"] = bool(updates["geofence"])
    if "selfie" in updates:
        methods["selfie"] = bool(updates["selfie"])
    if "biometric_hardware" in updates:
        methods["biometric_api"] = bool(updates["biometric_hardware"])
    if after.get("hardware_only"):
        after["biometric_hardware"] = True
        methods["biometric_api"] = True

    await db.organisations.update_one(
        {"id": oid},
        {"$set": {"attendance_config": after, "attendance_methods": methods}},
    )
    await record_audit(oid, user["id"], "update_attendance_config", "organisation", oid, before=before, after=after)
    return {"ok": True, "attendance_config": after, "attendance_methods": methods}


# ========================================================================
# PART I — UNIFIED ATTENDANCE PUNCH ENDPOINT (MOBILE / WEB / OFFLINE)
# ========================================================================


class UnifiedPunchIn(BaseModel):
    action: Literal["auto", "in", "out"] = "auto"
    source: Literal["mobile", "web", "offline_sync"] = "mobile"
    method: Literal["gps", "geofence", "selfie", "wfh", "on_duty", "manual_approval"] = "gps"
    request_id: Optional[str] = None
    lat: Optional[float] = None
    lng: Optional[float] = None
    accuracy_m: Optional[float] = None
    is_mocked: bool = False
    selfie_path: Optional[str] = None
    offline_captured_at: Optional[str] = None
    notes: Optional[str] = None


@router.post("/attendance/unified-punch")
async def unified_punch(body: UnifiedPunchIn, user: dict = Depends(current_user)):
    oid = org_id_of(user)
    return await record_unified_punch(
        oid=oid,
        user=user,
        action=body.action,
        source=body.source,
        method=body.method,
        request_id=body.request_id,
        lat=body.lat,
        lng=body.lng,
        accuracy_m=body.accuracy_m,
        is_mocked=body.is_mocked,
        selfie_path=body.selfie_path,
        offline_captured_at=body.offline_captured_at,
        notes=body.notes,
    )


# Part D Biometric Hardware routes moved to routers/biometric_hw.py

# ========================================================================
# PART E — ORGANISATION ATTENDANCE POLICIES
# ========================================================================


class OrgPolicyIn(BaseModel):
    timezone: Optional[str] = None
    working_days: Optional[list[str]] = None
    weekly_holidays: Optional[list[str]] = None
    saturday_rule: Optional[Literal["all_off", "all_working", "alternate_even_off", "alternate_odd_off", "custom"]] = None
    working_saturdays: Optional[list[int]] = None
    off_saturdays: Optional[list[int]] = None
    shift_start: Optional[str] = None
    shift_end: Optional[str] = None
    grace_minutes: Optional[int] = Field(default=None, ge=0, le=180)
    late_after_minutes: Optional[int] = Field(default=None, ge=0, le=180)
    early_departure_grace_min: Optional[int] = Field(default=None, ge=0, le=180)
    half_day_hours: Optional[float] = Field(default=None, ge=1.0, le=12.0)
    min_working_hours: Optional[float] = Field(default=None, ge=1.0, le=16.0)
    break_minutes: Optional[int] = Field(default=None, ge=0, le=240)
    break_deduction_enabled: Optional[bool] = None
    break_paid: Optional[bool] = None
    min_hours_for_break_deduction: Optional[float] = Field(default=None, ge=1.0, le=16.0)
    overtime_after_hours: Optional[float] = Field(default=None, ge=1.0, le=20.0)
    effective_from: Optional[str] = None
    allow_overnight_shifts: Optional[bool] = None
    allow_multi_session: Optional[bool] = None
    enforce_assigned_campus: Optional[bool] = None
    geofence_on_checkout: Optional[bool] = None
    block_holiday_punch: Optional[bool] = None
    missed_checkout_action: Optional[Literal["flag_for_review", "auto_close_shift_end", "mark_half_day"]] = None
    missed_checkout_grace_minutes: Optional[int] = Field(default=None, ge=30, le=720)
    correction_window_days: Optional[int] = Field(default=None, ge=1, le=90)
    require_offline_approval: Optional[bool] = None
    allow_self_approval: Optional[bool] = None
    campus_policies: Optional[dict[str, dict[str, Any]]] = None
    # Stage 5F.2D.2 — Institutional GPS & Geofencing Policies
    geofence: Optional[bool] = None
    reject_mock_gps: Optional[bool] = None
    reject_low_gps_accuracy: Optional[bool] = None
    max_gps_accuracy_m: Optional[int] = Field(default=None, ge=20, le=1000)
    block_punch_without_campus: Optional[bool] = None
    weekly_off_work_exempt_penalties: Optional[bool] = None
    holiday_work_exempt_penalties: Optional[bool] = None
    overtime_payout_mode: Optional[Literal["disabled", "approved_only", "auto"]] = None
    overtime_hourly_multiplier: Optional[str] = None
    allow_overtime_self_approval: Optional[bool] = None
    overtime_policy_effective_from: Optional[str] = Field(default=None, pattern=r"^\d{4}-\d{2}-\d{2}$")
    legacy_overtime_payout_mode: Optional[Literal["disabled", "approved_only", "auto"]] = None
    comp_off_enabled: Optional[bool] = None
    comp_off_min_hours_half_day: Optional[float] = Field(default=None, ge=1.0, le=12.0)
    comp_off_min_hours_full_day: Optional[float] = Field(default=None, ge=2.0, le=24.0)
    comp_off_expiry_days: Optional[int] = Field(default=None, ge=7, le=365)
    comp_off_requires_hr_approval: Optional[bool] = None
    weekly_off_compensation_mode: Optional[Literal["record_for_review", "comp_off", "overtime", "hr_decision"]] = None
    holiday_compensation_mode: Optional[Literal["record_for_review", "comp_off", "overtime", "hr_decision"]] = None


_POLICY_LOCKS: dict[str, asyncio.Lock] = {}


def _policy_lock(oid: str) -> asyncio.Lock:
    lk = _POLICY_LOCKS.get(oid)
    if lk is None:
        lk = asyncio.Lock()
        _POLICY_LOCKS[oid] = lk
    return lk


@router.get("/org-admin/attendance-policy")
async def get_org_attendance_policy(user: dict = Depends(require_roles("org_admin", "hr_admin", "principal", "hod"))):
    oid = org_id_of(user)
    _, cfg, _, policy = await get_org_attendance_bundle(oid)
    campus_count = await count_valid_org_campuses(oid)
    return {
        **policy,
        "geofence": bool(cfg.get("geofence", True)),
        "campus_configured": campus_count > 0,
        "campus_count": campus_count,
        "gps_defaults": dict(GPS_POLICY_DEFAULTS),
    }


@router.put("/org-admin/attendance-policy")
async def update_org_attendance_policy(
    body: OrgPolicyIn,
    user: dict = Depends(require_roles("org_admin", "hr_admin")),
):
    oid = org_id_of(user)
    updates = {k: v for k, v in body.model_dump().items() if v is not None}
    if "overtime_hourly_multiplier" in updates:
        from services.overtime_service import validate_overtime_multiplier
        updates["overtime_hourly_multiplier"] = validate_overtime_multiplier(updates["overtime_hourly_multiplier"])
    if any(k.startswith("comp_off_") or k.endswith("_compensation_mode") for k in updates):
        from services.comp_off_service import validate_comp_off_policy_updates
        cur_org = await db.organisations.find_one({"id": oid}, {"_id": 0, "attendance_policy": 1}) or {}
        validate_comp_off_policy_updates(updates, cur_org.get("attendance_policy") or {})
    if "overtime_payout_mode" in updates:
        updates["overtime_policy_confirmed_at"] = now_utc().isoformat()
        updates["overtime_policy_confirmed_by"] = user["id"]
    geofence_val = updates.pop("geofence", None)

    now_iso = now_utc().isoformat()
    set_doc: dict[str, Any] = {"policy_updated_at": now_iso}
    for k, v in updates.items():
        set_doc[f"attendance_policy.{k}"] = v
    if geofence_val is not None:
        set_doc["attendance_config.geofence"] = bool(geofence_val)
    if "timezone" in updates:
        set_doc["timezone"] = updates["timezone"]

    # Stage 5F.2E.1: Database-level atomic find_one_and_update(ReturnDocument.BEFORE)
    # serializes concurrent HR policy updates across independent backend workers with
    # zero lost updates and linearizable before/after audit history.
    org_before = await db.organisations.find_one_and_update(
        {"id": oid},
        {"$set": set_doc},
        projection=NO_ID,
        return_document=ReturnDocument.BEFORE,
    )
    if not org_before:
        raise HTTPException(404, "Organisation not found")
    invalidate_org_cache(oid)

    before_policy = {**DEFAULT_EXTENDED_POLICY, **(org_before.get("attendance_policy") or {})}
    before_cfg = {**DEFAULT_ATTENDANCE_CONFIG, **(org_before.get("attendance_config") or {})}
    after_policy = {**before_policy, **updates}
    after_geofence = bool(geofence_val) if geofence_val is not None else bool(before_cfg.get("geofence", True))
    before_snapshot = {**before_policy, "geofence": bool(before_cfg.get("geofence", True))}
    after_snapshot = {**after_policy, "geofence": after_geofence}
    logged_changes = dict(updates)
    if geofence_val is not None:
        logged_changes["geofence"] = after_geofence

    await db.policy_history.insert_one({
        "id": new_id(),
        "org_id": oid,
        "actor_id": user["id"],
        "effective_from": updates.get("overtime_policy_effective_from") or updates.get("effective_from") or now_utc().date().isoformat(),
        "changes": logged_changes,
        "before": before_snapshot,
        "after": after_snapshot,
        "at": now_iso,
    })

    # Stage 5F.2E.10D: Flag unlocked/unpublished draft payroll runs as stale when payroll-affecting policies change
    payroll_affecting_keys = {
        "overtime_payout_mode",
        "overtime_hourly_multiplier",
        "overtime_policy_effective_from",
        "legacy_overtime_payout_mode",
        "weekly_off_work_exempt_penalties",
        "holiday_work_exempt_penalties",
        "comp_off_enabled",
        "weekly_off_compensation_mode",
        "holiday_compensation_mode",
        "overtime_after_hours",
    }
    if any(k in logged_changes for k in payroll_affecting_keys):
        await db.payroll_runs.update_many(
            {"org_id": oid, "locked": {"$ne": True}, "published": {"$ne": True}},
            {
                "$set": {
                    "stale_draft": True,
                    "stale_reason": "policy_changed",
                    "stale_marked_at": now_iso,
                }
            },
        )
        await db.organisations.update_one(
            {"id": oid},
            {"$set": {"overtime_governance_active": True, "governance_schema_version": 2}},
        )
    await record_audit(
        oid,
        user["id"],
        "update_attendance_policy",
        "organisation",
        oid,
        before=before_snapshot,
        after=after_snapshot,
    )
    campus_count = await count_valid_org_campuses(oid)
    return {
        "ok": True,
        "attendance_policy": {
            **after_policy,
            "geofence": after_geofence,
            "campus_configured": campus_count > 0,
            "campus_count": campus_count,
            "gps_defaults": dict(GPS_POLICY_DEFAULTS),
        },
    }


@router.post("/org-admin/attendance-policy/restore-gps-defaults")
async def restore_gps_policy_defaults(user: dict = Depends(require_roles("org_admin", "hr_admin"))):
    return await update_org_attendance_policy(
        OrgPolicyIn(
            geofence=GPS_POLICY_DEFAULTS["geofence"],
            reject_mock_gps=GPS_POLICY_DEFAULTS["reject_mock_gps"],
            reject_low_gps_accuracy=GPS_POLICY_DEFAULTS["reject_low_gps_accuracy"],
            max_gps_accuracy_m=GPS_POLICY_DEFAULTS["max_gps_accuracy_m"],
            block_punch_without_campus=GPS_POLICY_DEFAULTS["block_punch_without_campus"],
        ),
        user=user,
    )


@router.get("/org-admin/attendance-policy/history")
async def get_attendance_policy_history(
    limit: int = Query(default=30, ge=1, le=200),
    user: dict = Depends(require_roles("org_admin", "hr_admin", "principal")),
):
    oid = org_id_of(user)
    return await db.policy_history.find({"org_id": oid}, NO_ID).sort("at", -1).limit(limit).to_list(limit)


class MissedCheckoutActionIn(BaseModel):
    action: Literal["request_clarification", "correct_and_approve", "reject", "flag_further_review"]
    punch_out_time: Optional[str] = Field(default=None, pattern=r"^\d{2}:\d{2}$")
    remarks: str = Field(default="", max_length=500)


@router.post("/org-admin/missed-checkouts/{att_id}/action")
async def missed_checkout_review_action(
    att_id: str,
    body: MissedCheckoutActionIn,
    user: dict = Depends(require_roles("org_admin", "hr_admin", "principal", "hod")),
):
    oid = org_id_of(user)
    rec = await db.attendance.find_one({"id": att_id, "org_id": oid}, NO_ID)
    if not rec:
        raise HTTPException(404, "Attendance record not found")
    if rec["user_id"] == user["id"]:
        raise HTTPException(403, "Self-approval is not permitted for missed checkout review")
    if user["role"] == "hod":
        emp = await db.users.find_one({"id": rec["user_id"], "org_id": oid}, {"_id": 0, "department": 1})
        if not emp or emp.get("department") != user.get("department"):
            raise HTTPException(403, "HOD can only review missed checkouts within their own department")

    ts = now_utc().isoformat()
    original_snapshot = rec.get("original_record") or {
        "punch_in": rec.get("punch_in"),
        "punch_out": rec.get("punch_out"),
        "status": rec.get("status"),
        "hours": rec.get("hours"),
    }
    upd: dict[str, Any] = {
        "original_record": original_snapshot,
        "missed_checkout_reviewed_by": user["id"],
        "missed_checkout_reviewed_at": ts,
        "missed_checkout_remarks": body.remarks.strip(),
    }

    if body.action == "request_clarification":
        upd["verification_status"] = "clarification_requested"
    elif body.action == "flag_further_review":
        upd["verification_status"] = "escalated_review"
    elif body.action == "reject":
        upd["verification_status"] = "rejected"
    elif body.action == "correct_and_approve":
        if not body.punch_out_time:
            raise HTTPException(400, "punch_out_time (HH:MM) is required to correct and approve")
        from services.attendance_service import validate_and_prepare_checkout_correction
        prepared = await validate_and_prepare_checkout_correction(
            oid=oid,
            user_id=rec["user_id"],
            target_date=rec["date"],
            punch_in_hhmm=None,
            punch_out_hhmm=body.punch_out_time,
            existing_att=rec,
            actor=user,
            source_tag="hr_correction",
            reason=body.remarks.strip(),
            remarks=body.remarks.strip(),
            allow_override_genuine_checkout=False,
        )
        upd.update(prepared["att_set"])

    hist_entry = {
        "action": body.action,
        "actor_id": user["id"],
        "actor_name": user.get("name"),
        "actor_role": user.get("role"),
        "remarks": body.remarks.strip(),
        "at": ts,
    }
    await db.attendance.update_one(
        {"id": att_id, "org_id": oid},
        {"$set": upd, "$push": {"approval_history": hist_entry}},
    )
    await record_audit(oid, user["id"], f"missed_checkout_{body.action}", "attendance", att_id, before=original_snapshot, after=upd)
    updated = await db.attendance.find_one({"id": att_id, "org_id": oid}, NO_ID)
    return {"ok": True, "record": updated}


class CampusUpdateIn(BaseModel):
    name: Optional[str] = Field(default=None, min_length=2, max_length=120)
    address: Optional[str] = Field(default=None, max_length=300)
    lat: Optional[float] = Field(default=None, ge=-90, le=90)
    lng: Optional[float] = Field(default=None, ge=-180, le=180)
    radius_m: Optional[int] = Field(default=None, ge=25, le=10000)


@router.put("/org-admin/branches/{branch_id}")
async def update_branch_campus(
    branch_id: str,
    body: CampusUpdateIn,
    user: dict = Depends(require_roles("org_admin", "hr_admin")),
):
    oid = org_id_of(user)
    before = await db.offices.find_one({"id": branch_id, "org_id": oid}, NO_ID)
    if not before:
        raise HTTPException(404, "Campus not found")
    updates = {k: v for k, v in body.model_dump().items() if v is not None}
    if updates:
        await db.offices.update_one({"id": branch_id, "org_id": oid}, {"$set": updates})
        await db.organisations.update_one({"id": oid}, {"$set": {"policy_updated_at": now_utc().isoformat()}})
        invalidate_org_cache(oid)
        await record_audit(oid, user["id"], "campus_updated", "office", branch_id, before=before, after=updates)
    return await db.offices.find_one({"id": branch_id, "org_id": oid}, NO_ID)


class EmployeeCampusesIn(BaseModel):
    office_id: Optional[str] = None
    authorized_office_ids: list[str] = Field(default_factory=list)


@router.patch("/org-admin/employees/{emp_id}/campuses")
async def assign_employee_campuses(
    emp_id: str,
    body: EmployeeCampusesIn,
    user: dict = Depends(require_roles("org_admin", "hr_admin")),
):
    oid = org_id_of(user)
    emp = await db.users.find_one({"id": emp_id, "org_id": oid}, NO_ID)
    if not emp:
        raise HTTPException(404, "Employee not found")
    auth_ids = list(dict.fromkeys([x for x in body.authorized_office_ids if x]))
    primary = body.office_id or (auth_ids[0] if auth_ids else emp.get("office_id"))
    if primary and primary not in auth_ids:
        auth_ids.insert(0, primary)
    await db.users.update_one(
        {"id": emp_id, "org_id": oid},
        {"$set": {"office_id": primary, "branch_id": primary, "authorized_office_ids": auth_ids}},
    )
    await record_audit(oid, user["id"], "employee_campuses_updated", "user", emp_id, after={"office_id": primary, "authorized_office_ids": auth_ids})
    return {"ok": True, "office_id": primary, "authorized_office_ids": auth_ids}


@router.get("/org-admin/campus-attendance")
async def campus_wise_attendance(
    target_date: Optional[str] = None,
    user: dict = Depends(require_roles("org_admin", "hr_admin", "principal")),
):
    oid = org_id_of(user)
    d_str = target_date or now_utc().date().isoformat()
    offices = await db.offices.find({"org_id": oid}, NO_ID).to_list(100)
    recs = await db.attendance.find({"org_id": oid, "date": d_str}, NO_ID).to_list(2000)
    by_wp: dict[str, dict[str, int]] = {}
    for o in offices:
        by_wp[o.get("name", o["id"])] = {"present": 0, "late": 0, "wfh": 0, "total": 0}
    for r in recs:
        wp = r.get("workplace") or ("Work From Home" if r.get("mode") == "wfh" else "Unassigned Campus")
        bucket = by_wp.setdefault(wp, {"present": 0, "late": 0, "wfh": 0, "total": 0})
        bucket["total"] += 1
        st = r.get("status", "present")
        if st == "late":
            bucket["late"] += 1
        elif st == "wfh" or r.get("mode") == "wfh":
            bucket["wfh"] += 1
        else:
            bucket["present"] += 1
    return {"date": d_str, "campuses": [{"campus": k, **v} for k, v in by_wp.items()]}


class DesignationIn(BaseModel):
    name: str = Field(..., min_length=2, max_length=100)
    grade: Optional[str] = Field(default="", max_length=40)


@router.get("/org-admin/designations")
async def list_designations(user: dict = Depends(require_roles("org_admin", "hr_admin", "principal", "hod"))):
    oid = org_id_of(user)
    return await db.designations.find({"org_id": oid}, NO_ID).sort("name", 1).to_list(300)


@router.post("/org-admin/designations")
async def create_designation(body: DesignationIn, user: dict = Depends(require_roles("org_admin", "hr_admin"))):
    oid = org_id_of(user)
    doc = {"id": new_id(), "org_id": oid, "name": body.name.strip(), "grade": (body.grade or "").strip(), "created_at": now_utc().isoformat()}
    await db.designations.insert_one(dict(doc))
    await record_audit(oid, user["id"], "designation_created", "designation", doc["id"], after={"name": doc["name"]})
    return doc


@router.delete("/org-admin/designations/{desig_id}")
async def delete_designation(desig_id: str, user: dict = Depends(require_roles("org_admin", "hr_admin"))):
    oid = org_id_of(user)
    res = await db.designations.delete_one({"id": desig_id, "org_id": oid})
    if res.deleted_count == 0:
        raise HTTPException(404, "Designation not found")
    await record_audit(oid, user["id"], "designation_deleted", "designation", desig_id)
    return {"ok": True}


class DeptRenameIn(BaseModel):
    name: str = Field(..., min_length=2, max_length=100)


@router.put("/org-admin/departments/{dept_id}")
async def rename_department(dept_id: str, body: DeptRenameIn, user: dict = Depends(require_roles("org_admin", "hr_admin"))):
    oid = org_id_of(user)
    dept = await db.departments.find_one({"id": dept_id, "org_id": oid}, NO_ID)
    if not dept:
        raise HTTPException(404, "Department not found")
    new_name = body.name.strip()
    await db.departments.update_one({"id": dept_id, "org_id": oid}, {"$set": {"name": new_name}})
    await record_audit(oid, user["id"], "department_renamed", "department", dept_id, before={"name": dept.get("name")}, after={"name": new_name})
    return {**dept, "name": new_name}


class DocVerifyIn(BaseModel):
    verified: bool = True
    remarks: str = Field(default="", max_length=300)


@router.patch("/org-admin/employees/{emp_id}/documents/{doc_id}/verify")
async def verify_employee_document(
    emp_id: str,
    doc_id: str,
    body: DocVerifyIn,
    user: dict = Depends(require_roles("org_admin", "hr_admin")),
):
    oid = org_id_of(user)
    ts = now_utc().isoformat()
    res = await db.employee_documents.update_one(
        {"id": doc_id, "org_id": oid, "user_id": emp_id},
        {"$set": {"verified": body.verified, "verified_by": user["id"], "verified_at": ts, "verification_remarks": body.remarks.strip()}},
    )
    if res.matched_count == 0:
        raise HTTPException(404, "Employee document not found")
    await record_audit(oid, user["id"], "employee_document_verified", "employee_document", doc_id, after={"verified": body.verified, "emp_id": emp_id})
    return {"ok": True, "verified": body.verified}


@router.get("/org-admin/missed-checkouts")
async def list_missed_checkouts(
    limit: int = Query(default=100, ge=1, le=500),
    user: dict = Depends(require_roles("org_admin", "hr_admin", "principal", "hod")),
):
    oid = org_id_of(user)
    q: dict[str, Any] = {"org_id": oid, "missed_checkout": True}
    if user["role"] == "hod":
        dept = user.get("department")
        dept_uids = [u["id"] for u in await db.users.find({"org_id": oid, "department": dept}, {"_id": 0, "id": 1}).to_list(500)]
        q["user_id"] = {"$in": dept_uids}
    recs = await db.attendance.find(q, NO_ID).sort("date", -1).limit(limit).to_list(limit)
    uids = list({r["user_id"] for r in recs})
    users_map = {
        u["id"]: {"name": u.get("name"), "employee_code": u.get("employee_code"), "department": u.get("department")}
        for u in await db.users.find({"org_id": oid, "id": {"$in": uids}}, {"_id": 0, "id": 1, "name": 1, "employee_code": 1, "department": 1}).to_list(500)
    }
    return [{**r, "employee": users_map.get(r["user_id"], {})} for r in recs]


@router.post("/org-admin/missed-checkouts/run")
async def run_org_missed_checkouts(
    dry_run: bool = False,
    user: dict = Depends(require_roles("org_admin", "hr_admin")),
):
    oid = org_id_of(user)
    return await process_missed_checkouts(org_id=oid, dry_run=dry_run, actor_id=user["id"])


_SENSITIVE_AUDIT_KEYS = {"password", "password_hash", "token", "access_token", "secret", "activation_code", "pan", "bank_details", "uan"}


def _scrub_audit(obj: Any) -> Any:
    if isinstance(obj, dict):
        return {k: ("[REDACTED]" if str(k).lower() in _SENSITIVE_AUDIT_KEYS else _scrub_audit(v)) for k, v in obj.items()}
    if isinstance(obj, list):
        return [_scrub_audit(x) for x in obj]
    return obj


@router.get("/org-admin/audit-logs")
async def get_org_audit_logs(
    limit: int = Query(default=100, ge=1, le=500),
    action: Optional[str] = None,
    actor_id: Optional[str] = None,
    employee_id: Optional[str] = None,
    department: Optional[str] = None,
    from_date: Optional[str] = None,
    to_date: Optional[str] = None,
    search: Optional[str] = None,
    user: dict = Depends(require_roles("org_admin", "hr_admin", "principal")),
):
    oid = org_id_of(user)
    q: dict[str, Any] = {"org_id": oid}
    if action:
        q["action"] = action
    if actor_id:
        q["actor_id"] = actor_id
    if employee_id:
        q["$or"] = [{"entity_id": employee_id}, {"actor_id": employee_id}]
    if department:
        dept_uids = [u["id"] for u in await db.users.find({"org_id": oid, "department": department}, {"_id": 0, "id": 1}).to_list(1000)]
        q["$or"] = [{"entity_id": {"$in": dept_uids}}, {"actor_id": {"$in": dept_uids}}]
    if from_date or to_date:
        at_q: dict[str, Any] = {}
        if from_date:
            at_q["$gte"] = f"{from_date}T00:00:00"
        if to_date:
            at_q["$lte"] = f"{to_date}T23:59:59"
        q["at"] = at_q
    rows = await db.audit_logs.find(q, NO_ID).sort("at", -1).limit(limit).to_list(limit)
    scrubbed = [_scrub_audit(r) for r in rows]
    if search:
        s_l = search.strip().lower()
        scrubbed = [r for r in scrubbed if s_l in str(r).lower()]
    return scrubbed


# ========================================================================
# PART F — SHIFT TEMPLATES & ROSTER MANAGEMENT
# ========================================================================


class ShiftTemplateIn(BaseModel):
    name: str = Field(..., min_length=2, max_length=100)
    template_type: Literal[
        "general", "morning", "evening", "night", "teaching", "non_teaching",
        "rotational", "flexible", "part_time", "custom"
    ] = "general"
    shift_start: str = Field(..., pattern=r"^\d{2}:\d{2}$")
    shift_end: str = Field(..., pattern=r"^\d{2}:\d{2}$")
    grace_minutes: int = Field(default=15, ge=0, le=180)
    early_departure_grace_min: Optional[int] = Field(default=None, ge=0, le=180)
    break_minutes: int = Field(default=60, ge=0, le=240)
    break_paid: Optional[bool] = None
    break_deduction_enabled: Optional[bool] = None
    min_hours_for_break_deduction: Optional[float] = Field(default=None, ge=0.0, le=24.0)
    min_working_hours: Optional[float] = Field(default=None, ge=0.5, le=24.0)
    half_day_hours: Optional[float] = Field(default=None, ge=0.25, le=24.0)
    short_hours_action: Optional[Literal["hr_review", "auto_half_day"]] = None
    overtime_after_hours: Optional[float] = Field(default=None, ge=0.5, le=24.0)
    working_days: Optional[list[str]] = None
    weekly_holidays: Optional[list[str]] = None
    weekly_off_days: Optional[list[str]] = None
    saturday_rule: Optional[Literal["all_off", "all_working", "alternate_even_off", "alternate_odd_off", "custom"]] = None
    working_saturdays: Optional[list[int]] = None
    off_saturdays: Optional[list[int]] = None
    saturday_shift_start: Optional[str] = Field(default=None, pattern=r"^\d{2}:\d{2}$")
    saturday_shift_end: Optional[str] = Field(default=None, pattern=r"^\d{2}:\d{2}$")
    saturday_min_working_hours: Optional[float] = Field(default=None, ge=0.5, le=24.0)
    saturday_half_day_hours: Optional[float] = Field(default=None, ge=0.25, le=24.0)
    missed_checkout_grace_minutes: Optional[int] = Field(default=None, ge=0, le=720)
    missed_checkout_action: Optional[Literal["flag_for_review", "auto_close_shift_end", "mark_half_day"]] = None
    effective_from: Optional[str] = Field(default=None, pattern=r"^\d{4}-\d{2}-\d{2}$")
    is_default: bool = False
    active: bool = True


class ShiftDuplicateIn(BaseModel):
    name: Optional[str] = Field(default=None, min_length=2, max_length=100)


class ShiftStatusIn(BaseModel):
    active: bool


class ShiftPreviewIn(BaseModel):
    date: str = Field(..., pattern=r"^\d{4}-\d{2}-\d{2}$")
    punch_in: str = Field(..., pattern=r"^\d{2}:\d{2}$")
    punch_out: str = Field(..., pattern=r"^\d{2}:\d{2}$")
    shift_id: Optional[str] = None
    shift_override: Optional[dict[str, Any]] = None
    sessions: Optional[list[dict[str, str]]] = None


class RosterAssignIn(BaseModel):
    scope: Literal["override", "employee", "designation", "department"]
    user_id: Optional[str] = None
    department_id: Optional[str] = None
    department: Optional[str] = None
    designation: Optional[str] = None
    shift_id: str
    effective_from: str = Field(..., pattern=r"^\d{4}-\d{2}-\d{2}$")
    effective_to: Optional[str] = Field(default=None, pattern=r"^\d{4}-\d{2}-\d{2}$")
    auto_close_previous: bool = False
    notes: str = Field(default="", max_length=300)
    notify_email: Optional[bool] = None


class RosterBulkAssignIn(BaseModel):
    scope: Literal["employee", "override"] = "employee"
    user_ids: list[str] = Field(..., min_length=1, max_length=500)
    shift_id: str
    effective_from: str = Field(..., pattern=r"^\d{4}-\d{2}-\d{2}$")
    effective_to: Optional[str] = Field(default=None, pattern=r"^\d{4}-\d{2}-\d{2}$")
    auto_close_previous: bool = False
    notes: str = Field(default="", max_length=300)
    notify_email: Optional[bool] = None


class RosterUpdateIn(BaseModel):
    shift_id: Optional[str] = None
    effective_from: Optional[str] = Field(default=None, pattern=r"^\d{4}-\d{2}-\d{2}$")
    effective_to: Optional[str] = Field(default=None, pattern=r"^\d{4}-\d{2}-\d{2}$")
    notes: Optional[str] = Field(default=None, max_length=300)


@router.get("/shifts/templates")
async def list_shift_templates(
    include_inactive: bool = True,
    include_counts: bool = True,
    skip: int = 0,
    limit: int = 500,
    user: dict = Depends(current_user),
):
    from services.shift_service import list_shifts_with_counts
    return await list_shifts_with_counts(
        org_id_of(user),
        include_inactive=include_inactive,
        include_counts=include_counts,
        skip=skip,
        limit=limit,
    )


@router.post("/shifts/templates")
async def create_shift_template(
    body: ShiftTemplateIn,
    user: dict = Depends(require_roles("org_admin", "hr_admin")),
):
    from services.shift_service import create_shift
    return await create_shift(org_id_of(user), user["id"], body.model_dump())


@router.put("/shifts/templates/{shift_id}")
async def update_shift_template(
    shift_id: str,
    body: ShiftTemplateIn,
    user: dict = Depends(require_roles("org_admin", "hr_admin")),
):
    from services.shift_service import update_shift
    return await update_shift(org_id_of(user), shift_id, user["id"], body.model_dump())


@router.post("/shifts/templates/{shift_id}/duplicate")
async def duplicate_shift_template(
    shift_id: str,
    body: Optional[ShiftDuplicateIn] = None,
    user: dict = Depends(require_roles("org_admin", "hr_admin")),
):
    from services.shift_service import duplicate_shift
    return await duplicate_shift(org_id_of(user), shift_id, user["id"], new_name=(body.name if body else None))


@router.patch("/shifts/templates/{shift_id}/status")
async def toggle_shift_template_status(
    shift_id: str,
    body: ShiftStatusIn,
    user: dict = Depends(require_roles("org_admin", "hr_admin")),
):
    from services.shift_service import set_shift_status
    return await set_shift_status(org_id_of(user), shift_id, body.active, user["id"])


@router.delete("/shifts/templates/{shift_id}")
async def delete_shift_template(
    shift_id: str,
    user: dict = Depends(require_roles("org_admin", "hr_admin")),
):
    from services.shift_service import delete_shift_safe
    return await delete_shift_safe(org_id_of(user), shift_id, user["id"])


@router.get("/shifts/history")
async def list_shift_history(
    shift_id: Optional[str] = None,
    limit: int = 100,
    user: dict = Depends(require_roles("org_admin", "hr_admin", "principal")),
):
    from services.shift_service import get_shift_history
    return await get_shift_history(org_id_of(user), shift_id=shift_id, limit=limit)


@router.post("/shifts/preview-calculation")
async def preview_shift_calculation_endpoint(
    body: ShiftPreviewIn,
    user: dict = Depends(require_roles("org_admin", "hr_admin", "principal")),
):
    from services.shift_service import preview_attendance_calculation
    return await preview_attendance_calculation(
        org_id_of(user),
        target_date=body.date,
        punch_in_hhmm=body.punch_in,
        punch_out_hhmm=body.punch_out,
        shift_id=body.shift_id,
        shift_override=body.shift_override,
        sessions_hhmm=body.sessions,
    )


@router.get("/shifts/summary")
async def get_shift_summary_endpoint(
    as_of_date: Optional[str] = None,
    user: dict = Depends(require_roles("org_admin", "hr_admin", "principal")),
):
    from services.shift_service import get_shift_summary_dashboard
    return await get_shift_summary_dashboard(org_id_of(user), as_of_date=as_of_date)


@router.get("/shifts/employees")
async def list_shift_employees_endpoint(
    search: Optional[str] = None,
    status: Literal["all", "assigned", "unassigned", "default_shift"] = "all",
    department: Optional[str] = None,
    designation: Optional[str] = None,
    shift_id: Optional[str] = None,
    page: int = 1,
    page_size: int = 25,
    as_of_date: Optional[str] = None,
    user: dict = Depends(require_roles("org_admin", "hr_admin", "principal")),
):
    from services.shift_service import list_employees_shift_overview
    return await list_employees_shift_overview(
        org_id_of(user),
        search=search,
        status=status,
        department=department,
        designation=designation,
        shift_id=shift_id,
        page=page,
        page_size=page_size,
        as_of_date=as_of_date,
    )


@router.post("/shifts/employees/{user_id}/remove-override")
async def remove_employee_individual_override_endpoint(
    user_id: str,
    user: dict = Depends(require_roles("org_admin", "hr_admin")),
):
    from services.shift_service import remove_individual_shift_override
    return await remove_individual_shift_override(org_id_of(user), user_id, user["id"])


@router.get("/shifts/my-today")
async def get_my_today_shift(
    target_date: Optional[str] = None,
    user: dict = Depends(current_user),
):
    from services.shift_service import get_employee_today_shift
    return await get_employee_today_shift(org_id_of(user), user, target_date=target_date)


@router.get("/rosters")
async def list_rosters(
    scope: Optional[str] = None,
    include_cancelled: bool = False,
    limit: int = 500,
    user: dict = Depends(require_roles("org_admin", "hr_admin", "hod", "principal")),
):
    q = org_filter(user)
    if user.get("role") == "hod":
        q["department"] = user.get("department")
    if scope:
        q["scope"] = scope
    if not include_cancelled:
        q["status"] = {"$ne": "cancelled"}
    return await db.rosters.find(q, NO_ID).sort("effective_from", -1).limit(max(1, min(limit, 1000))).to_list(max(1, min(limit, 1000)))


@router.post("/rosters")
async def assign_roster_endpoint(
    body: RosterAssignIn,
    user: dict = Depends(require_roles("org_admin", "hr_admin")),
):
    from services.shift_service import assign_roster
    return await assign_roster(
        org_id_of(user),
        user["id"],
        scope=body.scope,
        shift_id=body.shift_id,
        effective_from=body.effective_from,
        effective_to=body.effective_to,
        user_id=body.user_id,
        department_id=body.department_id,
        department=body.department,
        designation=body.designation,
        auto_close_previous=body.auto_close_previous,
        notes=body.notes,
        notify_email=body.notify_email,
    )


@router.post("/rosters/bulk")
async def assign_rosters_bulk_endpoint(
    body: RosterBulkAssignIn,
    user: dict = Depends(require_roles("org_admin", "hr_admin")),
):
    from services.shift_service import assign_rosters_bulk
    return await assign_rosters_bulk(
        org_id_of(user),
        user["id"],
        user_ids=body.user_ids,
        shift_id=body.shift_id,
        effective_from=body.effective_from,
        effective_to=body.effective_to,
        scope=body.scope,
        auto_close_previous=body.auto_close_previous,
        notes=body.notes,
        notify_email=body.notify_email,
    )


@router.put("/rosters/{roster_id}")
async def update_roster_endpoint(
    roster_id: str,
    body: RosterUpdateIn,
    user: dict = Depends(require_roles("org_admin", "hr_admin")),
):
    from services.shift_service import update_roster
    return await update_roster(
        org_id_of(user),
        roster_id,
        user["id"],
        shift_id=body.shift_id,
        effective_from=body.effective_from,
        effective_to=body.effective_to,
        notes=body.notes,
    )


@router.delete("/rosters/{roster_id}")
async def cancel_roster_endpoint(
    roster_id: str,
    user: dict = Depends(require_roles("org_admin", "hr_admin")),
):
    from services.shift_service import cancel_roster
    return await cancel_roster(org_id_of(user), roster_id, user["id"])


@router.get("/rosters/schedule")
async def get_roster_schedule(
    period: Literal["weekly", "monthly"] = "weekly",
    start_date: Optional[str] = None,
    user_id: Optional[str] = None,
    user: dict = Depends(current_user),
):
    from services.shift_service import get_employee_schedule_batched
    oid = org_id_of(user)
    target_user = user
    if user_id and user_id != user["id"]:
        if user.get("role") not in ("org_admin", "hr_admin", "hod", "principal"):
            raise HTTPException(403, "Employees may only view their own shift schedule")
        other = await db.users.find_one({"id": user_id, "org_id": oid}, NO_ID)
        if not other:
            raise HTTPException(404, "Employee not found in your organisation")
        if user.get("role") == "hod" and other.get("department") != user.get("department"):
            raise HTTPException(403, "HOD can only view schedules within their own department")
        target_user = other
    return await get_employee_schedule_batched(oid, target_user, period=period, start_date=start_date)


# ========================================================================
# PART G — OPTIONAL EDUCATIONAL INSTITUTION FEATURES
# ========================================================================


class EducationConfigIn(BaseModel):
    education_mode: bool


class TimetableEntryIn(BaseModel):
    user_id: str
    department: str
    day_of_week: Literal["mon", "tue", "wed", "thu", "fri", "sat", "sun"]
    start_time: str = Field(..., pattern=r"^\d{2}:\d{2}$")
    end_time: str = Field(..., pattern=r"^\d{2}:\d{2}$")
    subject: str = Field(..., min_length=2, max_length=120)
    room: Optional[str] = None


class AcademicOnDutyIn(BaseModel):
    category: Literal["exam_duty", "university_exam_duty", "external_academic", "workshop_conference", "official_duty"]
    from_date: str = Field(..., pattern=r"^\d{4}-\d{2}-\d{2}$")
    to_date: str = Field(..., pattern=r"^\d{4}-\d{2}-\d{2}$")
    institution_or_venue: str = Field(..., min_length=2, max_length=200)
    reason: str = Field(..., min_length=3, max_length=500)


@router.put("/org-admin/education-config")
async def set_education_mode(
    body: EducationConfigIn,
    user: dict = Depends(require_roles("org_admin", "hr_admin", "principal")),
):
    oid = org_id_of(user)
    await db.organisations.update_one({"id": oid}, {"$set": {"education_mode": body.education_mode}})
    await record_audit(oid, user["id"], "set_education_mode", "organisation", oid, after={"education_mode": body.education_mode})
    return {"ok": True, "education_mode": body.education_mode}


@router.get("/academic/timetable")
async def list_academic_timetable(
    department: Optional[str] = None,
    user: dict = Depends(current_user),
):
    q = org_filter(user)
    role = user.get("role")
    if role == "employee":
        q["user_id"] = user["id"]
    elif role == "hod":
        q["department"] = user.get("department")
    elif department:
        q["department"] = department
    return await db.academic_timetables.find(q, NO_ID).sort([("day_of_week", 1), ("start_time", 1)]).to_list(500)


@router.post("/academic/timetable")
async def create_timetable_entry(
    body: TimetableEntryIn,
    user: dict = Depends(require_roles("org_admin", "hr_admin", "hod", "principal")),
):
    oid = org_id_of(user)
    if user.get("role") == "hod" and body.department != user.get("department"):
        raise HTTPException(403, "HOD can only manage timetables within their own department")
    emp = await db.users.find_one({"id": body.user_id, "org_id": oid}, NO_ID)
    if not emp:
        raise HTTPException(404, "Faculty member not found in your organisation")
    doc = {
        "id": new_id(),
        "org_id": oid,
        **body.model_dump(),
        "faculty_name": emp.get("name"),
        "created_by": user["id"],
        "created_at": now_utc().isoformat(),
    }
    await db.academic_timetables.insert_one(dict(doc))
    await record_audit(oid, user["id"], "create_timetable", "academic_timetable", doc["id"], after=doc)
    return doc


@router.post("/academic/on-duty")
async def submit_academic_on_duty(
    body: AcademicOnDutyIn,
    user: dict = Depends(current_user),
):
    oid = org_id_of(user)
    doc = {
        "id": new_id(),
        "org_id": oid,
        "request_type": "on_duty",
        "category": body.category,
        "user_id": user["id"],
        "user_name": user.get("name"),
        "department": user.get("department"),
        "from_date": body.from_date,
        "to_date": body.to_date,
        "venue": body.institution_or_venue,
        "reason": body.reason,
        "status": "pending",
        "created_at": now_utc().isoformat(),
    }
    await db.extended_requests.insert_one(dict(doc))
    await record_audit(oid, user["id"], "submit_on_duty", "extended_request", doc["id"], after=doc)
    return doc


@router.get("/academic/department-report")
async def academic_department_report(
    month: Optional[str] = None,
    user: dict = Depends(require_roles("org_admin", "hr_admin", "principal", "hod")),
):
    oid = org_id_of(user)
    month_prefix = month or date.today().strftime("%Y-%m")
    emp_q: dict[str, Any] = {"org_id": oid, "active": {"$ne": False}, "role": {"$ne": "super_admin"}}
    if user.get("role") == "hod":
        emp_q["department"] = user.get("department")
    emps = await db.users.find(emp_q, {"_id": 0, "id": 1, "name": 1, "department": 1, "employee_category": 1}).to_list(1000)
    emp_ids = [e["id"] for e in emps]
    att = await db.attendance.find(
        {"org_id": oid, "user_id": {"$in": emp_ids}, "date": {"$regex": f"^{month_prefix}"}},
        NO_ID,
    ).to_list(10000)

    by_dept: dict[str, dict[str, Any]] = {}
    emp_dept = {e["id"]: e.get("department") or "General" for e in emps}
    for e in emps:
        d = e.get("department") or "General"
        by_dept.setdefault(d, {"department": d, "total_employees": 0, "present_days": 0, "late_days": 0, "on_duty_days": 0, "total_hours": 0.0})
        by_dept[d]["total_employees"] += 1
    for a in att:
        d = emp_dept.get(a["user_id"], "General")
        if d not in by_dept:
            continue
        by_dept[d]["present_days"] += 1
        if a.get("status") == "late" or a.get("is_late"):
            by_dept[d]["late_days"] += 1
        if a.get("status") == "on_duty" or a.get("mode") == "on_duty":
            by_dept[d]["on_duty_days"] += 1
        by_dept[d]["total_hours"] = round(by_dept[d]["total_hours"] + float(a.get("hours") or 0), 2)
    return {"month": month_prefix, "departments": list(by_dept.values())}


# ========================================================================
# PART H — CONFIGURABLE APPROVAL WORKFLOWS & EXTENDED REQUESTS
# ========================================================================

DEFAULT_WORKFLOWS = {
    "leave": ["hod", "hr_admin"],
    "on_duty": ["hod", "principal"],
    "regularization": ["hod", "hr_admin"],
    "missed_punch": ["hod", "hr_admin"],
    "shift_change": ["hod", "hr_admin"],
    "overtime": ["hod", "hr_admin"],
}


class ApprovalWorkflowsIn(BaseModel):
    workflows: dict[str, list[Literal["hod", "hr_admin", "principal", "org_admin"]]]
    allow_self_approval: Optional[bool] = None


class ExtendedRequestIn(BaseModel):
    request_type: Literal["on_duty", "missed_punch", "shift_change", "overtime"]
    target_date: str = Field(..., pattern=r"^\d{4}-\d{2}-\d{2}$")
    details: dict[str, Any] = Field(default_factory=dict)
    reason: str = Field(..., min_length=3, max_length=500)


class ApprovalActionIn(BaseModel):
    action: Literal["approve", "reject"]
    comment: Optional[str] = None


@router.get("/org-admin/approval-workflows")
async def get_approval_workflows(user: dict = Depends(require_roles("org_admin", "hr_admin", "principal"))):
    oid = org_id_of(user)
    org = await db.organisations.find_one({"id": oid}, NO_ID) or {}
    wf = {**DEFAULT_WORKFLOWS, **(org.get("approval_workflows") or {})}
    policy = org.get("attendance_policy") or {}
    return {"workflows": wf, "allow_self_approval": bool(policy.get("allow_self_approval", False))}


@router.put("/org-admin/approval-workflows")
async def update_approval_workflows(
    body: ApprovalWorkflowsIn,
    user: dict = Depends(require_roles("org_admin", "hr_admin")),
):
    oid = org_id_of(user)
    org = await db.organisations.find_one({"id": oid}, NO_ID) or {}
    before = org.get("approval_workflows") or DEFAULT_WORKFLOWS
    upd: dict[str, Any] = {"approval_workflows": body.workflows}
    if body.allow_self_approval is not None:
        policy = {**DEFAULT_EXTENDED_POLICY, **(org.get("attendance_policy") or {}), "allow_self_approval": body.allow_self_approval}
        upd["attendance_policy"] = policy
    await db.organisations.update_one({"id": oid}, {"$set": upd})
    await record_audit(oid, user["id"], "update_approval_workflows", "organisation", oid, before=before, after=body.workflows)
    return {"ok": True, "workflows": body.workflows}


@router.post("/requests/extended")
async def create_extended_request(body: ExtendedRequestIn, user: dict = Depends(current_user)):
    oid = org_id_of(user)
    req_id = new_id()
    det = body.details if isinstance(body.details, dict) else {}
    att_ref = det.get("attachment_url") or det.get("document_url")
    if att_ref:
        from storage import claim_internal_file_reference, release_internal_file_reference
        await claim_internal_file_reference(db, oid, att_ref, ref_kind="extended_request_attachment", ref_id=req_id, require_db_record=False)
    doc = {
        "id": req_id,
        "org_id": oid,
        "request_type": body.request_type,
        "user_id": user["id"],
        "user_name": user.get("name"),
        "department": user.get("department"),
        "target_date": body.target_date,
        "details": body.details,
        "attachment_url": att_ref,
        "reason": body.reason,
        "status": "pending",
        "created_at": now_utc().isoformat(),
    }
    try:
        await db.extended_requests.insert_one(dict(doc))
    except Exception:
        if att_ref:
            if not await db.extended_requests.find_one({"id": req_id, "org_id": oid}, {"_id": 0, "id": 1}):
                await release_internal_file_reference(db, oid, att_ref, ref_kind="extended_request_attachment", ref_id=req_id)
        raise
    await record_audit(oid, user["id"], f"create_{body.request_type}", "extended_request", doc["id"], after=doc)
    return doc


@router.get("/requests/extended")
async def list_extended_requests(user: dict = Depends(current_user)):
    q = org_filter(user)
    role = user.get("role")
    if role == "employee":
        q["user_id"] = user["id"]
    elif role == "hod":
        q["department"] = user.get("department")
    return await db.extended_requests.find(q, NO_ID).sort("created_at", -1).to_list(300)


@router.post("/requests/extended/{req_id}/action")
async def act_on_extended_request(
    req_id: str,
    body: ApprovalActionIn,
    user: dict = Depends(require_roles("hod", "hr_admin", "principal", "org_admin")),
):
    oid = org_id_of(user)
    req = await db.extended_requests.find_one({"id": req_id, "org_id": oid}, NO_ID)
    if not req:
        raise HTTPException(404, "Request not found")

    # HOD department isolation
    if user.get("role") == "hod" and req.get("department") != user.get("department"):
        raise HTTPException(403, "HOD can only approve requests within their own department")

    # Self-approval prevention unless explicitly enabled in org policy
    org = await db.organisations.find_one({"id": oid}, NO_ID) or {}
    allow_self = bool((org.get("attendance_policy") or {}).get("allow_self_approval", False))
    if req["user_id"] == user["id"] and not allow_self:
        raise HTTPException(403, "Self-approval is prohibited by organisation policy")

    new_status = "approved" if body.action == "approve" else "rejected"
    created_override_id: Optional[str] = None
    if new_status == "approved" and req.get("request_type") == "shift_change":
        payload = req.get("payload") or {}
        target_shift_id = payload.get("shift_id") or payload.get("requested_shift_id")
        eff_from = payload.get("effective_from") or payload.get("date") or req.get("from_date")
        eff_to = payload.get("effective_to") or payload.get("to_date") or req.get("to_date") or eff_from
        if target_shift_id and eff_from:
            from services.shift_service import assign_roster
            override_doc = await assign_roster(
                oid,
                user["id"],
                scope="override",
                shift_id=str(target_shift_id),
                effective_from=str(eff_from),
                effective_to=str(eff_to) if eff_to else None,
                user_id=req["user_id"],
                auto_close_previous=True,
                source_request_id=req_id,
                notes=f"Approved shift_change request {req_id}",
            )
            created_override_id = override_doc["id"]

    await db.extended_requests.update_one(
        {"id": req_id, "org_id": oid},
        {
            "$set": {
                "status": new_status,
                "acted_by": user["id"],
                "acted_at": now_utc().isoformat(),
                "comment": body.comment or "",
                **({"roster_override_id": created_override_id} if created_override_id else {}),
            }
        },
    )
    await record_audit(
        oid,
        user["id"],
        f"{new_status}_{req['request_type']}",
        "extended_request",
        req_id,
        before={"status": req["status"]},
        after={"status": new_status, "comment": body.comment or "", "roster_override_id": created_override_id},
    )
    return {"ok": True, "id": req_id, "status": new_status, "roster_override_id": created_override_id}


# ========================================================================
# PART J — PRIVACY, RETENTION & FACE RECOGNITION POLICY
# ========================================================================


class PrivacyPolicyIn(BaseModel):
    photo_retention_days: int = Field(..., ge=7, le=3650)
    location_retention_days: int = Field(..., ge=7, le=3650)


@router.get("/org-admin/privacy-policy")
async def get_privacy_policy(user: dict = Depends(require_roles("org_admin", "hr_admin", "principal"))):
    oid = org_id_of(user)
    org = await db.organisations.find_one({"id": oid}, NO_ID) or {}
    return {**DEFAULT_PRIVACY_POLICY, **(org.get("privacy_policy") or {}), "face_recognition_enabled": False}


@router.put("/org-admin/privacy-policy")
async def update_privacy_policy(
    body: PrivacyPolicyIn,
    user: dict = Depends(require_roles("org_admin", "hr_admin")),
):
    oid = org_id_of(user)
    policy = {
        **DEFAULT_PRIVACY_POLICY,
        "photo_retention_days": body.photo_retention_days,
        "location_retention_days": body.location_retention_days,
        "face_recognition_enabled": False,
    }
    await db.organisations.update_one({"id": oid}, {"$set": {"privacy_policy": policy}})
    await record_audit(oid, user["id"], "update_privacy_policy", "organisation", oid, after=policy)
    return {"ok": True, "privacy_policy": policy}


@router.post("/org-admin/privacy/purge-expired")
async def purge_expired_privacy_data(
    dry_run: bool = True,
    user: dict = Depends(require_roles("org_admin", "hr_admin")),
):
    oid = org_id_of(user)
    org = await db.organisations.find_one({"id": oid}, NO_ID) or {}
    priv = {**DEFAULT_PRIVACY_POLICY, **(org.get("privacy_policy") or {})}
    loc_cutoff = (date.today() - timedelta(days=int(priv["location_retention_days"]))).isoformat()
    q = {"org_id": oid, "date": {"$lt": loc_cutoff}, "in_lat": {"$ne": None}}
    expired_loc_count = await db.attendance.count_documents(q)
    if not dry_run and expired_loc_count > 0:
        await db.attendance.update_many(q, {"$set": {"in_lat": None, "in_lng": None, "last_lat": None, "last_lng": None}})
        await record_audit(oid, user["id"], "purge_expired_locations", "attendance", oid, meta={"count": expired_loc_count, "cutoff": loc_cutoff})
    return {"dry_run": dry_run, "location_cutoff_date": loc_cutoff, "affected_location_records": expired_loc_count}


# ========================================================================
# PART K — SUPER ADMIN HEALTH & SECURITY SUMMARY (NO SENSITIVE PII)
# ========================================================================


@router.get("/super-admin/health-summary")
async def super_admin_health_summary(user: dict = Depends(require_roles("super_admin"))):
    """
    Platform-level health, org counts, biometric sync failure counts, and security events.
    Strictly excludes sensitive employee PII (no emails, phones, PAN, UAN, bank, salary, addresses, photos).
    """
    orgs = await db.organisations.find({}, {"_id": 0, "id": 1, "name": 1, "status": 1, "education_mode": 1, "created_at": 1}).to_list(500)
    org_summaries = []
    for o in orgs:
        emp_count = await db.users.count_documents({"org_id": o["id"], "role": {"$ne": "super_admin"}})
        sync_failures = await db.biometric_sync_logs.count_documents({"org_id": o["id"], "status": {"$in": ["failed", "rejected"]}})
        open_alerts = await db.biometric_alerts.count_documents({"org_id": o["id"], "resolved": False})
        org_summaries.append({
            "org_id": o["id"],
            "name": o.get("name"),
            "status": o.get("status", "active"),
            "education_mode": bool(o.get("education_mode", False)),
            "employee_count": emp_count,
            "biometric_sync_failures": sync_failures,
            "open_biometric_alerts": open_alerts,
        })
    recent_security_events = await db.audit_logs.count_documents(
        {"action": {"$in": ["rotate_biometric_secret", "update_attendance_config", "update_approval_workflows", "purge_expired_locations"]}}
    )
    total_sync_failures = await db.biometric_sync_logs.count_documents({"status": {"$in": ["failed", "rejected"]}})
    return {
        "app_health": "ok",
        "timestamp": now_utc().isoformat(),
        "total_organisations": len(orgs),
        "total_biometric_sync_failures": total_sync_failures,
        "security_event_count": recent_security_events,
        "organisations": org_summaries,
    }
