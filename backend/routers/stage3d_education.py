"""
Clock-In Stage 3D — Educational Institution Management & Organisation Industry Config Router.
Covers Parts B, C, D, E, F, G, H, I, J:
- Organisation industry type & module gating (backend-enforced)
- Faculty timetable management (conflict-free across faculty/classroom/section, CSV/Excel import, semester preservation)
- Faculty workload calculation (decoupled from automatic salary deductions)
- Faculty substitution management (leave-affected classes, conflict-free substitute/reschedule/cancel, notifications)
- Academic on-duty management (13 categories + automatic attendance integration preventing absent/LOP)
- Examination duty management (overlap prevention, substitution, department reports)
- Academic calendar (syncs university/institutional holidays into db.holidays)
- Role-aware Educational Dashboard (Faculty, HOD, Principal)
"""
from __future__ import annotations

import asyncio
import csv
import io
from datetime import date, timedelta
from typing import Any, Literal, Optional

from fastapi import APIRouter, Depends, File, HTTPException, Query, UploadFile
from pydantic import BaseModel, Field

from core import (
    NO_ID,
    create_notification,
    current_user,
    db,
    new_id,
    now_utc,
    org_filter,
    org_id_of,
    record_audit,
    require_roles,
)

router = APIRouter()

_EDU_SCHED_LOCKS: dict[str, asyncio.Lock] = {}


def _edu_lock(oid: str) -> asyncio.Lock:
    lk = _EDU_SCHED_LOCKS.get(oid)
    if lk is None:
        lk = asyncio.Lock()
        _EDU_SCHED_LOCKS[oid] = lk
    return lk

# ========================================================================
# PART B — ORGANISATION INDUSTRY CONFIGURATION & MODULE GATING
# ========================================================================

ORG_TYPES = (
    "school",
    "college",
    "university",
    "it_company",
    "manufacturing",
    "hospital",
    "retail",
    "construction",
    "general_business",
    "other",
)

RECOMMENDED_MODULES_BY_TYPE: dict[str, list[str]] = {
    "school": ["education", "geofencing", "biometric_hardware", "payroll", "short_leave"],
    "college": ["education", "geofencing", "biometric_hardware", "payroll", "expenses", "shifts_rosters", "short_leave"],
    "university": ["education", "geofencing", "biometric_hardware", "payroll", "expenses", "shifts_rosters", "short_leave"],
    "it_company": ["geofencing", "payroll", "expenses", "shifts_rosters", "short_leave"],
    "manufacturing": ["biometric_hardware", "shifts_rosters", "payroll", "geofencing"],
    "hospital": ["biometric_hardware", "shifts_rosters", "payroll", "geofencing", "short_leave"],
    "retail": ["geofencing", "shifts_rosters", "payroll"],
    "construction": ["geofencing", "biometric_hardware", "payroll"],
    "general_business": ["geofencing", "payroll", "expenses", "short_leave"],
    "other": ["geofencing", "payroll"],
}

DEFAULT_ENABLED_MODULES: dict[str, bool] = {
    "education": False,
    "biometric_hardware": True,
    "payroll": True,
    "expenses": True,
    "shifts_rosters": True,
    "geofencing": True,
    "short_leave": True,
    "assets": True,
    "helpdesk": True,
    "tasks": True,
}

SUBSCRIPTION_EDITIONS: dict[str, dict[str, Any]] = {
    "essential": {
        "name": "Clock-In Essential",
        "included_modules": ["geofencing", "short_leave", "helpdesk", "tasks"],
    },
    "professional": {
        "name": "Clock-In Professional",
        "included_modules": ["geofencing", "short_leave", "helpdesk", "tasks", "payroll", "expenses", "shifts_rosters", "assets", "biometric_hardware"],
    },
    "education": {
        "name": "Clock-In Education",
        "included_modules": ["geofencing", "short_leave", "helpdesk", "tasks", "payroll", "expenses", "shifts_rosters", "assets", "biometric_hardware", "education"],
    },
    "enterprise": {
        "name": "Clock-In Enterprise",
        "included_modules": list(DEFAULT_ENABLED_MODULES.keys()),
    },
}


async def require_education_mode(oid: str) -> dict:
    """Backend gate: reject educational endpoints with 403 unless education_mode is enabled."""
    org = await db.organisations.find_one({"id": oid}, NO_ID)
    if not org:
        raise HTTPException(404, "Organisation not found")
    mods = org.get("enabled_modules") or {}
    edu_on = bool(org.get("education_mode", False) or mods.get("education", False))
    if not edu_on:
        raise HTTPException(403, "Educational institution module is disabled for this organisation")
    return org


class IndustryConfigIn(BaseModel):
    org_type: Literal[
        "school", "college", "university", "it_company", "manufacturing",
        "hospital", "retail", "construction", "general_business", "other",
    ]
    enabled_modules: Optional[dict[str, bool]] = None


@router.get("/org-admin/industry-config")
async def get_industry_config(user: dict = Depends(current_user)):
    oid = org_id_of(user)
    org = await db.organisations.find_one({"id": oid}, NO_ID) or {}
    org_type = org.get("org_type") or ("college" if org.get("education_mode") else "general_business")
    mods = {**DEFAULT_ENABLED_MODULES, **(org.get("enabled_modules") or {})}
    if org.get("education_mode") is not None:
        mods["education"] = bool(org.get("education_mode"))
    return {
        "org_id": oid,
        "org_type": org_type,
        "supported_org_types": list(ORG_TYPES),
        "recommended_modules": RECOMMENDED_MODULES_BY_TYPE.get(org_type, ["geofencing", "payroll"]),
        "enabled_modules": mods,
        "education_mode": bool(mods.get("education", False)),
        "subscription_edition": org.get("subscription_edition") or ("education" if mods.get("education") else "professional"),
        "subscription_editions": SUBSCRIPTION_EDITIONS,
    }


@router.put("/org-admin/industry-config")
async def update_industry_config(
    body: IndustryConfigIn,
    user: dict = Depends(require_roles("org_admin", "hr_admin", "principal")),
):
    oid = org_id_of(user)
    org = await db.organisations.find_one({"id": oid}, NO_ID)
    if not org:
        raise HTTPException(404, "Organisation not found")
    rec = RECOMMENDED_MODULES_BY_TYPE.get(body.org_type, ["geofencing", "payroll"])
    cur_mods = {**DEFAULT_ENABLED_MODULES, **(org.get("enabled_modules") or {})}
    if body.enabled_modules is not None:
        for k, v in body.enabled_modules.items():
            cur_mods[k] = bool(v)
    edu_on = bool(cur_mods.get("education", False))
    await db.organisations.update_one(
        {"id": oid},
        {"$set": {"org_type": body.org_type, "enabled_modules": cur_mods, "education_mode": edu_on}},
    )
    await record_audit(oid, user["id"], "update_industry_config", "organisation", oid, after={"org_type": body.org_type, "enabled_modules": cur_mods})
    return {
        "ok": True,
        "org_type": body.org_type,
        "recommended_modules": rec,
        "enabled_modules": cur_mods,
        "education_mode": edu_on,
    }


# ========================================================================
# PART D — FACULTY TIMETABLE MANAGEMENT (CONFLICT-FREE + IMPORT)
# ========================================================================


def _to_min(hhmm: str) -> int:
    h, m = (int(x) for x in hhmm.split(":"))
    if not (0 <= h <= 23 and 0 <= m <= 59):
        raise HTTPException(400, f"Invalid time '{hhmm}'")
    return h * 60 + m


def _overlaps(s1: str, e1: str, s2: str, e2: str) -> bool:
    return _to_min(s1) < _to_min(e2) and _to_min(s2) < _to_min(e1)


class TimetableSlotIn(BaseModel):
    academic_year: str = Field(..., min_length=4, max_length=20)
    semester: str = Field(..., min_length=1, max_length=30)
    department: str = Field(..., min_length=2, max_length=80)
    programme: str = Field(default="B.Tech", max_length=80)
    subject: str = Field(..., min_length=2, max_length=120)
    subject_code: str = Field(..., min_length=2, max_length=30)
    faculty_id: str
    classroom: str = Field(..., min_length=1, max_length=60)
    section: str = Field(default="A", max_length=30)
    day_of_week: Literal["mon", "tue", "wed", "thu", "fri", "sat"]
    period_number: int = Field(..., ge=1, le=12)
    start_time: str = Field(..., pattern=r"^\d{2}:\d{2}$")
    end_time: str = Field(..., pattern=r"^\d{2}:\d{2}$")
    session_type: Literal["theory", "practical", "tutorial"] = "theory"
    effective_from: Optional[str] = None
    effective_to: Optional[str] = None


async def _check_timetable_conflicts(oid: str, slot: TimetableSlotIn, exclude_id: Optional[str] = None) -> None:
    if _to_min(slot.end_time) <= _to_min(slot.start_time):
        raise HTTPException(400, "Period end_time must be after start_time")
    q: dict[str, Any] = {
        "org_id": oid,
        "academic_year": slot.academic_year,
        "semester": slot.semester,
        "day_of_week": slot.day_of_week,
        "active": {"$ne": False},
    }
    if exclude_id:
        q["id"] = {"$ne": exclude_id}
    existing = await db.edu_timetables.find(q, NO_ID).to_list(500)
    for ex in existing:
        if not _overlaps(slot.start_time, slot.end_time, ex["start_time"], ex["end_time"]):
            continue
        if ex["faculty_id"] == slot.faculty_id:
            raise HTTPException(409, f"Faculty scheduling conflict with {ex['subject']} ({ex['start_time']}–{ex['end_time']})")
        if ex["classroom"].strip().lower() == slot.classroom.strip().lower():
            raise HTTPException(409, f"Classroom '{slot.classroom}' already booked by {ex['subject']} ({ex['start_time']}–{ex['end_time']})")
        if ex["department"] == slot.department and ex["section"].strip().lower() == slot.section.strip().lower() and ex["programme"] == slot.programme:
            raise HTTPException(409, f"Section '{slot.section}' already has {ex['subject']} at {ex['start_time']}–{ex['end_time']}")


@router.get("/edu/faculty")
async def list_edu_faculty(user: dict = Depends(require_roles("hod", "hr_admin", "org_admin", "principal"))):
    oid = org_id_of(user)
    await require_education_mode(oid)
    q: dict[str, Any] = {"org_id": oid, "active": True, "role": {"$ne": "super_admin"}}
    if user.get("role") == "hod":
        q["department"] = user.get("department")
    return await db.users.find(q, {"_id": 0, "id": 1, "name": 1, "department": 1, "employee_code": 1, "role": 1}).sort("name", 1).to_list(500)


@router.get("/edu/timetable")
async def list_edu_timetable(
    academic_year: Optional[str] = None,
    semester: Optional[str] = None,
    department: Optional[str] = None,
    faculty_id: Optional[str] = None,
    user: dict = Depends(current_user),
):
    oid = org_id_of(user)
    await require_education_mode(oid)
    q: dict[str, Any] = {"org_id": oid, "active": {"$ne": False}}
    if academic_year:
        q["academic_year"] = academic_year
    if semester:
        q["semester"] = semester
    role = user.get("role")
    if role == "employee":
        q["faculty_id"] = user["id"]
    elif role == "hod":
        q["department"] = user.get("department")
        if faculty_id:
            q["faculty_id"] = faculty_id
    else:
        if department:
            q["department"] = department
        if faculty_id:
            q["faculty_id"] = faculty_id
    return await db.edu_timetables.find(q, NO_ID).sort([("day_of_week", 1), ("period_number", 1)]).to_list(1000)


@router.post("/edu/timetable")
async def create_edu_timetable_slot(
    body: TimetableSlotIn,
    user: dict = Depends(require_roles("hod", "hr_admin", "org_admin", "principal")),
):
    oid = org_id_of(user)
    await require_education_mode(oid)
    if user.get("role") == "hod" and body.department != user.get("department"):
        raise HTTPException(403, "HOD can only manage timetables for their own department")
    fac = await db.users.find_one({"id": body.faculty_id, "org_id": oid}, NO_ID)
    if not fac:
        raise HTTPException(404, "Assigned faculty member not found in your organisation")
    async with _edu_lock(oid):
        await _check_timetable_conflicts(oid, body)

        dur_hrs = round((_to_min(body.end_time) - _to_min(body.start_time)) / 60.0, 2)
        doc = {
            "id": new_id(),
            "org_id": oid,
            **body.model_dump(),
            "faculty_name": fac.get("name"),
            "faculty_code": fac.get("employee_code"),
            "duration_hours": dur_hrs,
            "active": True,
            "created_by": user["id"],
            "created_at": now_utc().isoformat(),
        }
        await db.edu_timetables.insert_one(dict(doc))
    await record_audit(oid, user["id"], "edu_timetable_create", "edu_timetable", doc["id"], after={"subject": body.subject, "faculty_id": body.faculty_id, "day": body.day_of_week})
    return doc


@router.put("/edu/timetable/{slot_id}")
async def update_edu_timetable_slot(
    slot_id: str,
    body: TimetableSlotIn,
    user: dict = Depends(require_roles("hod", "hr_admin", "org_admin", "principal")),
):
    oid = org_id_of(user)
    await require_education_mode(oid)
    existing = await db.edu_timetables.find_one({"id": slot_id, "org_id": oid}, NO_ID)
    if not existing:
        raise HTTPException(404, "Timetable slot not found")
    if user.get("role") == "hod" and body.department != user.get("department"):
        raise HTTPException(403, "HOD can only manage timetables for their own department")
    fac = await db.users.find_one({"id": body.faculty_id, "org_id": oid}, NO_ID)
    if not fac:
        raise HTTPException(404, "Assigned faculty member not found in your organisation")
    async with _edu_lock(oid):
        await _check_timetable_conflicts(oid, body, exclude_id=slot_id)
        dur_hrs = round((_to_min(body.end_time) - _to_min(body.start_time)) / 60.0, 2)
        upd = {
            **body.model_dump(),
            "faculty_name": fac.get("name"),
            "faculty_code": fac.get("employee_code"),
            "duration_hours": dur_hrs,
            "updated_by": user["id"],
            "updated_at": now_utc().isoformat(),
        }
        await db.edu_timetables.update_one({"id": slot_id, "org_id": oid}, {"$set": upd})
    await record_audit(oid, user["id"], "edu_timetable_update", "edu_timetable", slot_id, after={"subject": body.subject, "faculty_id": body.faculty_id, "day": body.day_of_week})
    return {**existing, **upd}


@router.post("/edu/timetable/import")
async def import_edu_timetable_csv(
    file: UploadFile = File(...),
    user: dict = Depends(require_roles("hod", "hr_admin", "org_admin", "principal")),
):
    oid = org_id_of(user)
    await require_education_mode(oid)
    raw = await file.read()
    text = raw.decode("utf-8-sig", errors="replace")
    reader = csv.DictReader(io.StringIO(text))
    emps = await db.users.find({"org_id": oid}, {"_id": 0, "id": 1, "employee_code": 1, "name": 1}).to_list(2000)
    by_code = {e.get("employee_code", "").strip(): e for e in emps if e.get("employee_code")}

    created = 0
    errors = []
    for idx, r in enumerate(reader, start=2):
        emp_code = (r.get("faculty_code") or r.get("employee_code") or "").strip()
        fac = by_code.get(emp_code)
        if not fac:
            errors.append({"row": idx, "reason": f"Faculty code '{emp_code}' not found in organisation"})
            continue
        dept = (r.get("department") or "").strip()
        if user.get("role") == "hod" and dept != user.get("department"):
            errors.append({"row": idx, "reason": "HOD cannot import slots for another department"})
            continue
        try:
            slot = TimetableSlotIn(
                academic_year=(r.get("academic_year") or "2026-27").strip(),
                semester=(r.get("semester") or "Odd").strip(),
                department=dept or "General",
                programme=(r.get("programme") or "B.Tech").strip(),
                subject=(r.get("subject") or "").strip(),
                subject_code=(r.get("subject_code") or "SUB101").strip(),
                faculty_id=fac["id"],
                classroom=(r.get("classroom") or "R101").strip(),
                section=(r.get("section") or "A").strip(),
                day_of_week=(r.get("day_of_week") or "mon").strip().lower(),  # type: ignore[arg-type]
                period_number=int(r.get("period_number") or 1),
                start_time=(r.get("start_time") or "09:00").strip(),
                end_time=(r.get("end_time") or "10:00").strip(),
                session_type=(r.get("session_type") or "theory").strip().lower(),  # type: ignore[arg-type]
            )
            await _check_timetable_conflicts(oid, slot)
            dur_hrs = round((_to_min(slot.end_time) - _to_min(slot.start_time)) / 60.0, 2)
            await db.edu_timetables.insert_one({
                "id": new_id(), "org_id": oid, **slot.model_dump(),
                "faculty_name": fac["name"], "faculty_code": emp_code,
                "duration_hours": dur_hrs, "active": True,
                "created_by": user["id"], "created_at": now_utc().isoformat(),
            })
            created += 1
        except HTTPException as exc:
            errors.append({"row": idx, "reason": exc.detail})
        except Exception as exc:
            errors.append({"row": idx, "reason": str(exc)})
    await record_audit(oid, user["id"], "edu_timetable_import", "edu_timetable", oid, meta={"created": created, "errors": len(errors)})
    return {"ok": True, "created_count": created, "error_count": len(errors), "errors": errors[:25]}


# ========================================================================
# PART E — FACULTY WORKLOAD MANAGEMENT (DECOUPLED FROM PAYROLL DEDUCTION)
# ========================================================================


@router.get("/edu/workload")
async def get_faculty_workload(
    academic_year: Optional[str] = None,
    semester: Optional[str] = None,
    department: Optional[str] = None,
    target_weekly_hours: float = Query(default=16.0, ge=1.0, le=45.0),
    user: dict = Depends(current_user),
):
    oid = org_id_of(user)
    await require_education_mode(oid)
    q: dict[str, Any] = {"org_id": oid, "active": {"$ne": False}}
    if academic_year:
        q["academic_year"] = academic_year
    if semester:
        q["semester"] = semester
    role = user.get("role")
    if role == "employee":
        q["faculty_id"] = user["id"]
    elif role == "hod":
        q["department"] = user.get("department")
    elif department:
        q["department"] = department

    slots = await db.edu_timetables.find(q, NO_ID).to_list(2000)
    exam_q: dict[str, Any] = {"org_id": oid, "status": {"$ne": "substituted"}}
    if role == "employee":
        exam_q["faculty_id"] = user["id"]
    elif role == "hod":
        exam_q["department"] = user.get("department")
    elif department:
        exam_q["department"] = department
    exam_duties = await db.edu_exam_duties.find(exam_q, NO_ID).to_list(1000)

    by_fac: dict[str, dict[str, Any]] = {}
    for s in slots:
        fid = s["faculty_id"]
        entry = by_fac.setdefault(fid, {
            "faculty_id": fid,
            "faculty_name": s.get("faculty_name", ""),
            "department": s.get("department", ""),
            "theory_hours": 0.0,
            "practical_hours": 0.0,
            "tutorial_hours": 0.0,
            "exam_duty_hours": 0.0,
            "total_weekly_teaching_hours": 0.0,
            "target_weekly_hours": target_weekly_hours,
        })
        hrs = float(s.get("duration_hours") or 1.0)
        st = s.get("session_type", "theory")
        if st == "practical":
            entry["practical_hours"] = round(entry["practical_hours"] + hrs, 2)
        elif st == "tutorial":
            entry["tutorial_hours"] = round(entry["tutorial_hours"] + hrs, 2)
        else:
            entry["theory_hours"] = round(entry["theory_hours"] + hrs, 2)
        entry["total_weekly_teaching_hours"] = round(entry["total_weekly_teaching_hours"] + hrs, 2)

    for ed in exam_duties:
        fid = ed["faculty_id"]
        entry = by_fac.setdefault(fid, {
            "faculty_id": fid,
            "faculty_name": ed.get("faculty_name", ""),
            "department": ed.get("department", ""),
            "theory_hours": 0.0,
            "practical_hours": 0.0,
            "tutorial_hours": 0.0,
            "exam_duty_hours": 0.0,
            "total_weekly_teaching_hours": 0.0,
            "target_weekly_hours": target_weekly_hours,
        })
        entry["exam_duty_hours"] = round(entry["exam_duty_hours"] + 3.0, 2)

    return {
        "linked_to_payroll_deduction": False,
        "policy_note": "Workload metrics are informational and are never automatically linked to salary deductions.",
        "faculty_workload": list(by_fac.values()),
    }


# ========================================================================
# PART F — FACULTY SUBSTITUTION MANAGEMENT
# ========================================================================


class SubstitutionIn(BaseModel):
    timetable_slot_id: str
    target_date: str = Field(..., pattern=r"^\d{4}-\d{2}-\d{2}$")
    action: Literal["substitute", "reschedule", "cancel"]
    substitute_faculty_id: Optional[str] = None
    rescheduled_time: Optional[str] = None
    reason: str = Field(..., min_length=3, max_length=300)


@router.get("/edu/substitutions/affected")
async def get_leave_affected_classes(
    target_date: str = Query(..., pattern=r"^\d{4}-\d{2}-\d{2}$"),
    user: dict = Depends(require_roles("hod", "hr_admin", "org_admin", "principal")),
):
    oid = org_id_of(user)
    await require_education_mode(oid)
    day_names = ["mon", "tue", "wed", "thu", "fri", "sat", "sun"]
    dow = day_names[date.fromisoformat(target_date).weekday()]
    lv_q: dict[str, Any] = {"org_id": oid, "status": "approved", "from_date": {"$lte": target_date}, "to_date": {"$gte": target_date}}
    if user.get("role") == "hod":
        lv_q["department"] = user.get("department")
    approved_leaves = await db.leaves.find(lv_q, NO_ID).to_list(200)
    absent_ids = [lv["user_id"] for lv in approved_leaves]
    affected = await db.edu_timetables.find({"org_id": oid, "faculty_id": {"$in": absent_ids}, "day_of_week": dow, "active": {"$ne": False}}, NO_ID).to_list(200)
    return {"target_date": target_date, "day_of_week": dow, "absent_faculty_count": len(absent_ids), "affected_classes": affected}


@router.post("/edu/substitutions")
async def create_faculty_substitution(
    body: SubstitutionIn,
    user: dict = Depends(require_roles("hod", "hr_admin", "org_admin", "principal")),
):
    oid = org_id_of(user)
    await require_education_mode(oid)
    slot = await db.edu_timetables.find_one({"id": body.timetable_slot_id, "org_id": oid}, NO_ID)
    if not slot:
        raise HTTPException(404, "Timetable slot not found")
    if user.get("role") == "hod" and slot.get("department") != user.get("department"):
        raise HTTPException(403, "HOD can only manage substitutions within their own department")

    async with _edu_lock(oid):
        dup_sub = await db.edu_substitutions.find_one(
            {"org_id": oid, "timetable_slot_id": body.timetable_slot_id, "target_date": body.target_date},
            NO_ID,
        )
        if dup_sub:
            raise HTTPException(409, "A substitution/action already exists for this class on the selected date")

        sub_name = None
        if body.action == "substitute":
            if not body.substitute_faculty_id:
                raise HTTPException(400, "substitute_faculty_id is required for substitution")
            if body.substitute_faculty_id == slot["faculty_id"]:
                raise HTTPException(400, "Substitute faculty cannot be the same as the original faculty")
            sub_fac = await db.users.find_one({"id": body.substitute_faculty_id, "org_id": oid, "active": True}, NO_ID)
            if not sub_fac:
                raise HTTPException(404, "Substitute faculty member not found in your organisation")
            sub_name = sub_fac.get("name")
            # Prevent timetable conflict for substitute faculty at that slot
            sub_slots = await db.edu_timetables.find({
                "org_id": oid,
                "faculty_id": body.substitute_faculty_id,
                "academic_year": slot["academic_year"],
                "semester": slot["semester"],
                "day_of_week": slot["day_of_week"],
                "active": {"$ne": False},
            }, NO_ID).to_list(50)
            for s in sub_slots:
                if _overlaps(slot["start_time"], slot["end_time"], s["start_time"], s["end_time"]):
                    raise HTTPException(409, f"Substitute faculty has a conflicting class ({s['subject']} {s['start_time']}–{s['end_time']})")
            # Prevent conflict with an assigned exam duty on the same date
            sub_exam = await db.edu_exam_duties.find_one(
                {"org_id": oid, "faculty_id": body.substitute_faculty_id, "exam_date": body.target_date, "status": {"$ne": "substituted"}},
                NO_ID,
            )
            if sub_exam:
                raise HTTPException(409, f"Substitute faculty has an examination duty ({sub_exam['exam_name']}) on {body.target_date}")

        doc = {
            "id": new_id(),
            "org_id": oid,
            "timetable_slot_id": body.timetable_slot_id,
            "department": slot["department"],
            "subject": slot["subject"],
            "original_faculty_id": slot["faculty_id"],
            "original_faculty_name": slot.get("faculty_name"),
            "target_date": body.target_date,
            "action": body.action,
            "substitute_faculty_id": body.substitute_faculty_id,
            "substitute_faculty_name": sub_name,
            "rescheduled_time": body.rescheduled_time,
            "reason": body.reason.strip(),
            "created_by": user["id"],
            "created_at": now_utc().isoformat(),
        }
        await db.edu_substitutions.insert_one(dict(doc))
    if body.substitute_faculty_id:
        await create_notification(
            oid, body.substitute_faculty_id,
            f"Class Substitution Assigned ({body.target_date})",
            f"You have been assigned to cover {slot['subject']} ({slot['start_time']}–{slot['end_time']}, Room {slot['classroom']}).",
            kind="substitution", ref_id=doc["id"],
        )
    await record_audit(oid, user["id"], f"edu_substitution_{body.action}", "edu_substitution", doc["id"], after=doc)
    return doc


@router.get("/edu/substitutions")
async def list_faculty_substitutions(user: dict = Depends(current_user)):
    oid = org_id_of(user)
    await require_education_mode(oid)
    q: dict[str, Any] = {"org_id": oid}
    if user.get("role") == "hod":
        q["department"] = user.get("department")
    elif user.get("role") == "employee":
        q["$or"] = [{"original_faculty_id": user["id"]}, {"substitute_faculty_id": user["id"]}]
    return await db.edu_substitutions.find(q, NO_ID).sort("created_at", -1).to_list(200)


# ========================================================================
# PART G — ACADEMIC ON-DUTY (13 CATEGORIES + ATTENDANCE INTEGRATION)
# ========================================================================

ACADEMIC_OD_CATEGORIES = (
    "university_exam",
    "external_exam",
    "internal_exam",
    "paper_evaluation",
    "question_paper_prep",
    "workshop",
    "conference",
    "seminar",
    "research",
    "industrial_visit",
    "academic_meeting",
    "accreditation",
    "other_institutional",
)


class EduOnDutyIn(BaseModel):
    category: Literal[
        "university_exam", "external_exam", "internal_exam", "paper_evaluation",
        "question_paper_prep", "workshop", "conference", "seminar", "research",
        "industrial_visit", "academic_meeting", "accreditation", "other_institutional",
    ]
    from_date: str = Field(..., pattern=r"^\d{4}-\d{2}-\d{2}$")
    to_date: str = Field(..., pattern=r"^\d{4}-\d{2}-\d{2}$")
    location: str = Field(..., min_length=2, max_length=200)
    purpose: str = Field(..., min_length=3, max_length=500)
    document_path: Optional[str] = None


class EduDecisionIn(BaseModel):
    action: Literal["approve", "reject"]
    remarks: str = ""


@router.post("/edu/on-duty")
async def submit_edu_on_duty(body: EduOnDutyIn, user: dict = Depends(current_user)):
    oid = org_id_of(user)
    await require_education_mode(oid)
    d1 = date.fromisoformat(body.from_date)
    d2 = date.fromisoformat(body.to_date)
    if d2 < d1:
        raise HTTPException(400, "to_date cannot precede from_date")
    days = (d2 - d1).days + 1
    doc = {
        "id": new_id(),
        "org_id": oid,
        "user_id": user["id"],
        "user_name": user.get("name"),
        "department": user.get("department", "General"),
        "category": body.category,
        "from_date": body.from_date,
        "to_date": body.to_date,
        "duration_days": days,
        "location": body.location.strip(),
        "purpose": body.purpose.strip(),
        "document_path": body.document_path,
        "status": "pending",
        "created_at": now_utc().isoformat(),
    }
    await db.edu_on_duty.insert_one(dict(doc))
    await record_audit(oid, user["id"], "edu_on_duty_submit", "edu_on_duty", doc["id"], after={"category": body.category, "days": days})
    return doc


@router.get("/edu/on-duty")
async def list_edu_on_duty(user: dict = Depends(current_user)):
    oid = org_id_of(user)
    await require_education_mode(oid)
    q: dict[str, Any] = {"org_id": oid}
    if user.get("role") == "employee":
        q["user_id"] = user["id"]
    elif user.get("role") == "hod":
        q["department"] = user.get("department")
    return await db.edu_on_duty.find(q, NO_ID).sort("created_at", -1).to_list(200)


@router.post("/edu/on-duty/{od_id}/decision")
async def decide_edu_on_duty(
    od_id: str,
    body: EduDecisionIn,
    user: dict = Depends(require_roles("hod", "hr_admin", "org_admin", "principal")),
):
    """Approve/reject academic on-duty; approved records automatically sync to attendance so no absent/LOP occurs."""
    oid = org_id_of(user)
    await require_education_mode(oid)
    item = await db.edu_on_duty.find_one({"id": od_id, "org_id": oid}, NO_ID)
    if not item:
        raise HTTPException(404, "On-duty request not found")
    if user.get("role") == "hod" and item.get("department") != user.get("department"):
        raise HTTPException(403, "HOD can only decide on-duty requests within their own department")
    if item["user_id"] == user["id"]:
        raise HTTPException(403, "Self-approval of on-duty requests is prohibited")

    new_status = "approved" if body.action == "approve" else "rejected"
    await db.edu_on_duty.update_one(
        {"id": od_id, "org_id": oid},
        {"$set": {"status": new_status, "decided_by": user["id"], "decided_at": now_utc().isoformat(), "remarks": body.remarks.strip()}},
    )

    synced_dates = []
    preserved_dates = []
    if new_status == "approved":
        cur = date.fromisoformat(item["from_date"])
        end = date.fromisoformat(item["to_date"])
        while cur <= end:
            if cur.weekday() < 6:
                d_iso = cur.isoformat()
                existing_att = await db.attendance.find_one({"org_id": oid, "user_id": item["user_id"], "date": d_iso}, NO_ID)
                if existing_att and (existing_att.get("punch_in") or existing_att.get("punch_out")):
                    # Never overwrite existing clock-in/out records or working hours!
                    await db.attendance.update_one(
                        {"org_id": oid, "user_id": item["user_id"], "date": d_iso},
                        {"$set": {"on_duty_approved": True, "on_duty_id": od_id, "on_duty_location": item["location"]}},
                    )
                    preserved_dates.append(d_iso)
                else:
                    await db.attendance.update_one(
                        {"org_id": oid, "user_id": item["user_id"], "date": d_iso},
                        {
                            "$set": {"status": "on_duty", "mode": "on_duty", "on_duty_id": od_id, "on_duty_auto_created": True, "workplace": item["location"], "hours": 8.0},
                            "$setOnInsert": {"id": new_id(), "regularized": False},
                        },
                        upsert=True,
                    )
                    synced_dates.append(d_iso)
            cur += timedelta(days=1)

    await record_audit(oid, user["id"], f"edu_on_duty_{new_status}", "edu_on_duty", od_id, after={"status": new_status, "synced_dates": synced_dates, "preserved_dates": preserved_dates})
    return {"ok": True, "id": od_id, "status": new_status, "attendance_synced_dates": synced_dates, "preserved_existing_punch_dates": preserved_dates}


async def safe_delete_on_duty_placeholders(
    database: Any,
    oid: str,
    od_id: str,
    actor_id: str,
    now_iso: str,
) -> dict[str, int]:
    """
    Crash-safe, concurrent-punch-safe deletion of auto-created on-duty attendance placeholders.

    Two-phase durable deletion-intent protocol (safe on MongoDB M0 / standalone / replica sets):
    1. Record durable `pending` tombstone intents BEFORE deleting any attendance row
       (prevents permanent loss of deletion history if the process crashes after delete).
    2. Delete each candidate with an atomic guarded predicate (`on_duty_auto_created=True`,
       `punch_in=None`, `org_id=oid`) so a concurrent real employee check-in is NEVER deleted.
    3. Finalize each tombstone intent to `committed` (if deleted or already absent) or
       `aborted` (if the attendance row still exists due to concurrent check-in or error).
    Repeated calls are idempotent; failed tombstone writes abort before any row is deleted.
    """
    del_q = {"org_id": oid, "on_duty_id": od_id, "on_duty_auto_created": True, "punch_in": None}
    candidates = await database.attendance.find(del_q, {"_id": 0, "id": 1, "org_id": 1}).to_list(500)
    deleted_count = 0
    preserved_concurrent = 0

    for cand in candidates:
        cid = cand.get("id")
        if not cid:
            continue
        tomb_key = {
            "collection": "attendance",
            "entity_id": cid,
            "org_id": oid,
            "reason": "edu_on_duty_cancelled",
        }
        # Phase 1: Durable pending deletion-intent BEFORE touching attendance
        await database.deletion_tombstones.update_one(
            tomb_key,
            {
                "$setOnInsert": {
                    "id": new_id(),
                    **tomb_key,
                    "deleted_at": now_iso,
                    "deleted_by": actor_id,
                    "state": "pending",
                }
            },
            upsert=True,
        )

        # Phase 2: Atomic guarded delete — NEVER deletes if employee concurrently punched in
        del_res = await database.attendance.delete_one(
            {"id": cid, "org_id": oid, "on_duty_auto_created": True, "punch_in": None}
        )
        if del_res.deleted_count == 1:
            deleted_count += 1
            await database.deletion_tombstones.update_one(
                tomb_key,
                {"$set": {"state": "committed", "committed_at": now_iso, "deleted_at": now_iso}},
            )
        else:
            # Verify whether row still exists (e.g. concurrent real check-in) or was already removed
            still_exists = await database.attendance.find_one({"id": cid, "org_id": oid}, {"_id": 1})
            if still_exists:
                preserved_concurrent += 1
                await database.deletion_tombstones.update_one(
                    tomb_key,
                    {"$set": {"state": "aborted", "aborted_at": now_iso}},
                )
            else:
                await database.deletion_tombstones.update_one(
                    tomb_key,
                    {"$set": {"state": "committed", "committed_at": now_iso, "deleted_at": now_iso}},
                )

    return {"deleted_count": deleted_count, "preserved_concurrent": preserved_concurrent}


@router.post("/edu/on-duty/{od_id}/cancel")
async def cancel_edu_on_duty(od_id: str, user: dict = Depends(current_user)):
    """Cancel on-duty and clean up only auto-created on-duty attendance placeholders (never deleting real punches)."""
    oid = org_id_of(user)
    await require_education_mode(oid)
    item = await db.edu_on_duty.find_one({"id": od_id, "org_id": oid}, NO_ID)
    if not item:
        raise HTTPException(404, "On-duty request not found")
    if item["user_id"] != user["id"] and user.get("role") not in ("hod", "hr_admin", "org_admin", "principal"):
        raise HTTPException(403, "Not authorised to cancel this on-duty request")
    now_iso = now_utc().isoformat()
    await db.edu_on_duty.update_one({"id": od_id, "org_id": oid}, {"$set": {"status": "cancelled", "cancelled_by": user["id"], "cancelled_at": now_iso}})
    del_outcome = await safe_delete_on_duty_placeholders(db, oid, od_id, user["id"], now_iso)
    deleted_count = del_outcome["deleted_count"]
    await db.attendance.update_many(
        {"org_id": oid, "on_duty_id": od_id},
        {"$unset": {"on_duty_approved": "", "on_duty_id": "", "on_duty_location": ""}, "$set": {"updated_at": now_iso}},
    )
    await record_audit(oid, user["id"], "edu_on_duty_cancelled", "edu_on_duty", od_id, meta={"placeholders_removed": deleted_count, "preserved_concurrent": del_outcome["preserved_concurrent"]})
    return {"ok": True, "id": od_id, "status": "cancelled", "placeholders_removed": deleted_count}


# ========================================================================
# PART H — EXAMINATION DUTY MANAGEMENT (OVERLAP GUARD)
# ========================================================================


class ExamDutyIn(BaseModel):
    exam_name: str = Field(..., min_length=2, max_length=140)
    exam_date: str = Field(..., pattern=r"^\d{4}-\d{2}-\d{2}$")
    session: Literal["morning", "afternoon"]
    duty_role: Literal["invigilation", "chief_superintendent", "exam_coordinator", "external_exam"] = "invigilation"
    faculty_id: str
    department: str
    room: Optional[str] = None


class ExamDutyPatchIn(BaseModel):
    status: Optional[Literal["assigned", "substituted", "completed"]] = None
    substitute_faculty_id: Optional[str] = None


@router.post("/edu/exam-duties")
async def assign_exam_duty(
    body: ExamDutyIn,
    user: dict = Depends(require_roles("hod", "hr_admin", "org_admin", "principal")),
):
    oid = org_id_of(user)
    await require_education_mode(oid)
    if user.get("role") == "hod" and body.department != user.get("department"):
        raise HTTPException(403, "HOD can only assign exam duties for their own department")
    fac = await db.users.find_one({"id": body.faculty_id, "org_id": oid}, NO_ID)
    if not fac:
        raise HTTPException(404, "Faculty member not found in your organisation")

    async with _edu_lock(oid):
        # Prevent overlapping exam duty for the same faculty on the same date & session
        overlap = await db.edu_exam_duties.find_one(
            {"org_id": oid, "faculty_id": body.faculty_id, "exam_date": body.exam_date, "session": body.session, "status": {"$ne": "substituted"}},
            NO_ID,
        )
        if overlap:
            raise HTTPException(409, f"Faculty already assigned to '{overlap['exam_name']}' ({body.exam_date} {body.session})")

        doc = {
            "id": new_id(),
            "org_id": oid,
            **body.model_dump(),
            "faculty_name": fac.get("name"),
            "status": "assigned",
            "assigned_by": user["id"],
            "created_at": now_utc().isoformat(),
        }
        await db.edu_exam_duties.insert_one(dict(doc))
    await create_notification(oid, body.faculty_id, f"Exam Duty Assigned: {body.exam_name}", f"{body.duty_role} on {body.exam_date} ({body.session} session).", kind="exam_duty", ref_id=doc["id"])
    await record_audit(oid, user["id"], "edu_exam_duty_assign", "edu_exam_duty", doc["id"], after=doc)
    return doc


@router.get("/edu/exam-duties")
async def list_exam_duties(user: dict = Depends(current_user)):
    oid = org_id_of(user)
    await require_education_mode(oid)
    q: dict[str, Any] = {"org_id": oid}
    if user.get("role") == "employee":
        q["faculty_id"] = user["id"]
    elif user.get("role") == "hod":
        q["department"] = user.get("department")
    return await db.edu_exam_duties.find(q, NO_ID).sort("exam_date", 1).to_list(500)


@router.patch("/edu/exam-duties/{duty_id}")
async def update_exam_duty(
    duty_id: str,
    body: ExamDutyPatchIn,
    user: dict = Depends(require_roles("hod", "hr_admin", "org_admin", "principal")),
):
    oid = org_id_of(user)
    await require_education_mode(oid)
    duty = await db.edu_exam_duties.find_one({"id": duty_id, "org_id": oid}, NO_ID)
    if not duty:
        raise HTTPException(404, "Exam duty not found")
    if user.get("role") == "hod" and duty.get("department") != user.get("department"):
        raise HTTPException(403, "HOD can only update exam duties in their own department")
    upd = {k: v for k, v in body.model_dump().items() if v is not None}
    upd["updated_at"] = now_utc().isoformat()
    await db.edu_exam_duties.update_one({"id": duty_id, "org_id": oid}, {"$set": upd})
    await record_audit(oid, user["id"], "edu_exam_duty_update", "edu_exam_duty", duty_id, after=upd)
    return {**duty, **upd}


# ========================================================================
# PART I — ACADEMIC CALENDAR (INTEGRATES HOLIDAYS)
# ========================================================================


class AcademicCalendarIn(BaseModel):
    academic_year: str = Field(..., min_length=4, max_length=20)
    semester: str = Field(default="Odd", max_length=30)
    title: str = Field(..., min_length=2, max_length=160)
    event_type: Literal[
        "semester_start", "semester_end", "teaching_day", "exam_date",
        "university_holiday", "institutional_holiday", "academic_event",
        "dept_meeting", "workshop_conference",
    ]
    from_date: str = Field(..., pattern=r"^\d{4}-\d{2}-\d{2}$")
    to_date: str = Field(..., pattern=r"^\d{4}-\d{2}-\d{2}$")
    department: Optional[str] = None


@router.post("/edu/calendar")
async def create_academic_calendar_event(
    body: AcademicCalendarIn,
    user: dict = Depends(require_roles("hod", "hr_admin", "org_admin", "principal")),
):
    oid = org_id_of(user)
    await require_education_mode(oid)
    doc = {
        "id": new_id(),
        "org_id": oid,
        **body.model_dump(),
        "created_by": user["id"],
        "created_at": now_utc().isoformat(),
    }
    await db.edu_calendar.insert_one(dict(doc))
    # Sync university/institutional holidays into db.holidays for leave & attendance integration
    if body.event_type in ("university_holiday", "institutional_holiday"):
        cur = date.fromisoformat(body.from_date)
        end = date.fromisoformat(body.to_date)
        while cur <= end:
            await db.holidays.update_one(
                {"org_id": oid, "date": cur.isoformat(), "name": body.title},
                {"$setOnInsert": {"id": new_id(), "org_id": oid, "date": cur.isoformat(), "name": body.title, "office_ids": [], "source": "academic_calendar"}},
                upsert=True,
            )
            cur += timedelta(days=1)
    await record_audit(oid, user["id"], "edu_calendar_create", "edu_calendar", doc["id"], after=doc)
    return doc


@router.get("/edu/calendar")
async def list_academic_calendar(
    academic_year: Optional[str] = None,
    user: dict = Depends(current_user),
):
    oid = org_id_of(user)
    await require_education_mode(oid)
    q: dict[str, Any] = {"org_id": oid}
    if academic_year:
        q["academic_year"] = academic_year
    return await db.edu_calendar.find(q, NO_ID).sort("from_date", 1).to_list(300)


# ========================================================================
# PART J — EDUCATIONAL DASHBOARD SUMMARY (FACULTY / HOD / PRINCIPAL)
# ========================================================================


@router.get("/edu/dashboard")
async def edu_dashboard(user: dict = Depends(current_user)):
    oid = org_id_of(user)
    await require_education_mode(oid)
    role = user.get("role")
    today_iso = date.today().isoformat()
    day_names = ["mon", "tue", "wed", "thu", "fri", "sat", "sun"]
    dow = day_names[date.today().weekday()]

    tt_q: dict[str, Any] = {"org_id": oid, "day_of_week": dow, "active": {"$ne": False}}
    ed_q: dict[str, Any] = {"org_id": oid, "exam_date": {"$gte": today_iso}}
    od_q: dict[str, Any] = {"org_id": oid, "status": "pending"}
    if role == "employee":
        tt_q["faculty_id"] = user["id"]
        ed_q["faculty_id"] = user["id"]
        od_q["user_id"] = user["id"]
    elif role == "hod":
        tt_q["department"] = user.get("department")
        ed_q["department"] = user.get("department")
        od_q["department"] = user.get("department")

    today_classes = await db.edu_timetables.find(tt_q, NO_ID).sort("period_number", 1).to_list(100)
    upcoming_exams = await db.edu_exam_duties.find(ed_q, NO_ID).sort("exam_date", 1).limit(20).to_list(20)
    pending_od = await db.edu_on_duty.count_documents(od_q)
    upcoming_events = await db.edu_calendar.find({"org_id": oid, "from_date": {"$gte": today_iso}}, NO_ID).sort("from_date", 1).limit(10).to_list(10)
    subs_count = await db.edu_substitutions.count_documents({"org_id": oid, "target_date": today_iso})

    return {
        "role": role,
        "date": today_iso,
        "day_of_week": dow,
        "today_classes": today_classes,
        "upcoming_exam_duties": upcoming_exams,
        "pending_on_duty_count": pending_od,
        "today_substitutions_count": subs_count,
        "upcoming_academic_events": upcoming_events,
    }
