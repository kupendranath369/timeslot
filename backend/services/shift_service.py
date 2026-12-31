"""
Canonical Institutional Shift & Roster Management Service (Stage 5F.2E.3B).

Provides a single authoritative engine for:
- Per-institution shift templates with full configurable policies & validation
- Shift create, edit, duplicate, activate/deactivate, safe delete, and version history
- Strict 5-tier shift assignment priority:
    1. Approved temporary shift override (scope="override")
    2. Individual employee assignment (scope="employee", fallback user.shift_id)
    3. Designation-based assignment (scope="designation")
    4. Department-based assignment (scope="department", canonical department_id + name fallback)
    5. Institution default shift (shifts.is_default=True -> legacy settings -> General Shift)
- Database-backed distributed concurrency locks for overlap-safe roster assignments
- Bulk employee assignment with per-employee validation & clear failure reporting
- Batched schedule resolution (eliminating N+1 queries)
- Dry-run attendance calculation preview for HR
- Deduplicated in-app + optional email shift-change notifications
- Non-destructive duplicate & invalid-record audit before unique index enforcement
"""
from __future__ import annotations

import asyncio
import re
from datetime import date, datetime, timedelta, timezone
from typing import Any, Literal, Optional

from fastapi import HTTPException
from pymongo.errors import DuplicateKeyError

from core import NO_ID, db, logger, new_id, now_utc, record_audit

VALID_WEEKDAYS = ("mon", "tue", "wed", "thu", "fri", "sat", "sun")
VALID_SATURDAY_RULES = (
    "all_off",
    "all_working",
    "alternate_even_off",
    "alternate_odd_off",
    "custom",
)
VALID_TEMPLATE_TYPES = (
    "general",
    "morning",
    "evening",
    "night",
    "teaching",
    "non_teaching",
    "rotational",
    "flexible",
    "part_time",
    "custom",
)
VALID_SHORT_HOURS_ACTIONS = ("hr_review", "auto_half_day")
VALID_MISSED_CHECKOUT_ACTIONS = ("flag_for_review", "auto_close_shift_end", "mark_half_day")
VALID_ROSTER_SCOPES = ("override", "employee", "designation", "department")

SCOPE_PRIORITY_TIER: dict[str, int] = {
    "override": 1,
    "employee": 2,
    "designation": 3,
    "department": 4,
}

_HHMM_RE = re.compile(r"^\d{2}:\d{2}$")
_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")


def parse_hhmm(value: str, field_name: str = "time") -> tuple[int, int, int]:
    if not isinstance(value, str) or not _HHMM_RE.match(value.strip()):
        raise HTTPException(400, f"{field_name} must be in 24-hour HH:MM format")
    h, m = (int(x) for x in value.strip().split(":"))
    if not (0 <= h <= 23 and 0 <= m <= 59):
        raise HTTPException(400, f"{field_name} has invalid hour/minute value (use 00:00-23:59)")
    return h, m, h * 60 + m


def normalize_key(value: Optional[str]) -> str:
    if not value:
        return ""
    return re.sub(r"\s+", " ", str(value).strip().lower())


def parse_iso_date(value: str, field_name: str = "date") -> date:
    if not isinstance(value, str) or not _DATE_RE.match(value.strip()):
        raise HTTPException(400, f"{field_name} must be in YYYY-MM-DD format")
    try:
        return date.fromisoformat(value.strip())
    except ValueError:
        raise HTTPException(400, f"{field_name} is not a valid calendar date")


def format_time_12h(hhmm: Optional[str]) -> str:
    if not hhmm or ":" not in hhmm:
        return ""
    try:
        h, m = (int(x) for x in hhmm.split(":"))
        suffix = "AM" if h < 12 else "PM"
        h12 = h % 12 or 12
        return f"{h12:02d}:{m:02d} {suffix}"
    except Exception:
        return hhmm


def _validate_day_list(days: Optional[list[str]], field_name: str) -> Optional[list[str]]:
    if days is None:
        return None
    out: list[str] = []
    seen: set[str] = set()
    for d in days:
        k = str(d).strip().lower()[:3]
        if k not in VALID_WEEKDAYS:
            raise HTTPException(400, f"Invalid weekday '{d}' in {field_name}")
        if k not in seen:
            out.append(k)
            seen.add(k)
    return out


def _validate_saturday_list(nums: Optional[list[int]], field_name: str) -> list[int]:
    if not nums:
        return []
    out: list[int] = []
    for n in nums:
        try:
            iv = int(n)
        except (TypeError, ValueError):
            raise HTTPException(400, f"Invalid Saturday week number '{n}' in {field_name}")
        if iv < 1 or iv > 5:
            raise HTTPException(400, f"Saturday week number in {field_name} must be between 1 and 5")
        if iv not in out:
            out.append(iv)
    return sorted(out)


def validate_and_normalize_shift_payload(raw: dict[str, Any]) -> dict[str, Any]:
    """Validate all shift policy fields and reject impossible/contradictory combinations."""
    name = str(raw.get("name") or "").strip()
    if len(name) < 2 or len(name) > 100:
        raise HTTPException(400, "Shift name must be between 2 and 100 characters")

    template_type = str(raw.get("template_type") or "general").strip().lower()
    if template_type not in VALID_TEMPLATE_TYPES:
        raise HTTPException(400, f"Unsupported template_type '{template_type}'")

    shift_start = str(raw.get("shift_start") or "").strip()
    shift_end = str(raw.get("shift_end") or "").strip()
    _, _, start_min = parse_hhmm(shift_start, "shift_start")
    _, _, end_min = parse_hhmm(shift_end, "shift_end")
    if start_min == end_min:
        raise HTTPException(400, "Shift start and shift end cannot be identical")
    is_overnight = end_min < start_min

    grace_minutes = int(raw.get("grace_minutes", 15))
    if not (0 <= grace_minutes <= 180):
        raise HTTPException(400, "grace_minutes must be between 0 and 180")

    early_departure_grace_min = raw.get("early_departure_grace_min")
    if early_departure_grace_min is not None:
        early_departure_grace_min = int(early_departure_grace_min)
        if not (0 <= early_departure_grace_min <= 180):
            raise HTTPException(400, "early_departure_grace_min must be between 0 and 180")

    break_minutes = int(raw.get("break_minutes", 60))
    if not (0 <= break_minutes <= 240):
        raise HTTPException(400, "break_minutes must be between 0 and 240")

    break_paid = raw.get("break_paid")
    break_deduction_enabled = raw.get("break_deduction_enabled")
    if break_paid is not None:
        break_paid = bool(break_paid)
    if break_deduction_enabled is not None:
        break_deduction_enabled = bool(break_deduction_enabled)
    if break_deduction_enabled is True and break_paid is True:
        raise HTTPException(
            400,
            "Contradictory break policy: automatic break deduction cannot be enabled when breaks are marked paid",
        )
    if break_deduction_enabled is True and break_minutes == 0:
        raise HTTPException(
            400,
            "Contradictory break policy: break_minutes must be greater than 0 when automatic break deduction is enabled",
        )

    min_hours_for_break_deduction = raw.get("min_hours_for_break_deduction")
    if min_hours_for_break_deduction is not None:
        min_hours_for_break_deduction = float(min_hours_for_break_deduction)
        if not (0.0 <= min_hours_for_break_deduction <= 24.0):
            raise HTTPException(400, "min_hours_for_break_deduction must be between 0 and 24")

    min_working_hours = raw.get("min_working_hours")
    half_day_hours = raw.get("half_day_hours")
    if min_working_hours is not None:
        min_working_hours = float(min_working_hours)
        if not (0.5 <= min_working_hours <= 24.0):
            raise HTTPException(400, "min_working_hours must be between 0.5 and 24")
    if half_day_hours is not None:
        half_day_hours = float(half_day_hours)
        if not (0.25 <= half_day_hours <= 24.0):
            raise HTTPException(400, "half_day_hours must be between 0.25 and 24")
    if min_working_hours is not None and half_day_hours is not None:
        if half_day_hours >= min_working_hours:
            raise HTTPException(400, "half_day_hours must be strictly less than min_working_hours")

    overtime_after_hours = raw.get("overtime_after_hours")
    if overtime_after_hours is not None:
        overtime_after_hours = float(overtime_after_hours)
        if not (0.5 <= overtime_after_hours <= 24.0):
            raise HTTPException(400, "overtime_after_hours must be between 0.5 and 24")
        if min_working_hours is not None and overtime_after_hours < min_working_hours:
            raise HTTPException(400, "overtime_after_hours cannot be less than min_working_hours")

    short_hours_action = raw.get("short_hours_action")
    if short_hours_action is not None:
        short_hours_action = str(short_hours_action).strip().lower()
        if short_hours_action not in VALID_SHORT_HOURS_ACTIONS:
            raise HTTPException(400, f"short_hours_action must be one of {VALID_SHORT_HOURS_ACTIONS}")

    missed_checkout_grace_minutes = raw.get("missed_checkout_grace_minutes")
    if missed_checkout_grace_minutes is not None:
        missed_checkout_grace_minutes = int(missed_checkout_grace_minutes)
        if not (0 <= missed_checkout_grace_minutes <= 720):
            raise HTTPException(400, "missed_checkout_grace_minutes must be between 0 and 720")

    missed_checkout_action = raw.get("missed_checkout_action")
    if missed_checkout_action is not None:
        missed_checkout_action = str(missed_checkout_action).strip().lower()
        if missed_checkout_action not in VALID_MISSED_CHECKOUT_ACTIONS:
            raise HTTPException(400, f"missed_checkout_action must be one of {VALID_MISSED_CHECKOUT_ACTIONS}")

    working_days = _validate_day_list(raw.get("working_days"), "working_days")
    weekly_holidays = _validate_day_list(
        raw.get("weekly_holidays") if raw.get("weekly_holidays") is not None else raw.get("weekly_off_days"),
        "weekly_holidays",
    )
    if working_days is not None and len(working_days) == 0:
        raise HTTPException(400, "At least one working day must be configured")
    if working_days is not None and weekly_holidays is not None:
        overlap_days = set(working_days) & set(weekly_holidays)
        # Allow Saturday to be governed by saturday_rule if both mention sat, otherwise reject conflict
        non_sat_overlap = overlap_days - {"sat"}
        if non_sat_overlap:
            raise HTTPException(
                400,
                f"Days cannot be both working_days and weekly_holidays: {sorted(non_sat_overlap)}",
            )

    saturday_rule = raw.get("saturday_rule")
    if saturday_rule is not None:
        saturday_rule = str(saturday_rule).strip().lower()
        if saturday_rule not in VALID_SATURDAY_RULES:
            raise HTTPException(400, f"saturday_rule must be one of {VALID_SATURDAY_RULES}")

    working_saturdays = _validate_saturday_list(raw.get("working_saturdays"), "working_saturdays")
    off_saturdays = _validate_saturday_list(raw.get("off_saturdays"), "off_saturdays")
    if working_saturdays and off_saturdays and (set(working_saturdays) & set(off_saturdays)):
        raise HTTPException(400, "working_saturdays and off_saturdays cannot contain the same Saturday week numbers")
    if saturday_rule == "custom" and not working_saturdays and not off_saturdays:
        raise HTTPException(400, "custom saturday_rule requires working_saturdays or off_saturdays (1-5)")

    sat_start = raw.get("saturday_shift_start")
    sat_end = raw.get("saturday_shift_end")
    sat_start = str(sat_start).strip() if sat_start else None
    sat_end = str(sat_end).strip() if sat_end else None
    if bool(sat_start) != bool(sat_end):
        raise HTTPException(400, "Both saturday_shift_start and saturday_shift_end must be provided together")
    if sat_start and sat_end:
        if saturday_rule == "all_off":
            raise HTTPException(400, "Cannot configure Saturday working hours when saturday_rule is all_off")
        _, _, s_min = parse_hhmm(sat_start, "saturday_shift_start")
        _, _, e_min = parse_hhmm(sat_end, "saturday_shift_end")
        if s_min == e_min:
            raise HTTPException(400, "saturday_shift_start and saturday_shift_end cannot be identical")

    sat_min_h = raw.get("saturday_min_working_hours")
    sat_half_h = raw.get("saturday_half_day_hours")
    if sat_min_h is not None:
        sat_min_h = float(sat_min_h)
        if not (0.5 <= sat_min_h <= 24.0):
            raise HTTPException(400, "saturday_min_working_hours must be between 0.5 and 24")
    if sat_half_h is not None:
        sat_half_h = float(sat_half_h)
        if not (0.25 <= sat_half_h <= 24.0):
            raise HTTPException(400, "saturday_half_day_hours must be between 0.25 and 24")
    if sat_min_h is not None and sat_half_h is not None and sat_half_h >= sat_min_h:
        raise HTTPException(400, "saturday_half_day_hours must be strictly less than saturday_min_working_hours")

    effective_from = raw.get("effective_from")
    if effective_from:
        parse_iso_date(str(effective_from), "effective_from")
        effective_from = str(effective_from).strip()
    else:
        effective_from = None

    normalized: dict[str, Any] = {
        "name": name,
        "name_lower": normalize_key(name),
        "template_type": template_type,
        "shift_start": shift_start,
        "shift_end": shift_end,
        "is_overnight": is_overnight,
        "grace_minutes": grace_minutes,
        "break_minutes": break_minutes,
        "is_default": bool(raw.get("is_default", False)),
        "active": bool(raw.get("active", True)),
        "working_days": working_days,
        "weekly_holidays": weekly_holidays,
        "saturday_rule": saturday_rule,
        "working_saturdays": working_saturdays,
        "off_saturdays": off_saturdays,
        "saturday_shift_start": sat_start,
        "saturday_shift_end": sat_end,
        "saturday_min_working_hours": sat_min_h,
        "saturday_half_day_hours": sat_half_h,
        "early_departure_grace_min": early_departure_grace_min,
        "break_paid": break_paid,
        "break_deduction_enabled": break_deduction_enabled,
        "min_hours_for_break_deduction": min_hours_for_break_deduction,
        "min_working_hours": min_working_hours,
        "half_day_hours": half_day_hours,
        "short_hours_action": short_hours_action,
        "overtime_after_hours": overtime_after_hours,
        "missed_checkout_grace_minutes": missed_checkout_grace_minutes,
        "missed_checkout_action": missed_checkout_action,
        "effective_from": effective_from,
    }
    return normalized


async def _record_shift_history(
    oid: str,
    shift_id: str,
    action: str,
    actor_id: str,
    version: int,
    before: Optional[dict] = None,
    after: Optional[dict] = None,
    meta: Optional[dict] = None,
) -> None:
    doc = {
        "id": new_id(),
        "org_id": oid,
        "shift_id": shift_id,
        "action": action,
        "version": version,
        "actor_id": actor_id,
        "before": before,
        "after": after,
        "meta": meta or {},
        "at": now_utc().isoformat(),
    }
    await db.shift_history.insert_one(doc)


def _invalidate_cache(oid: str) -> None:
    from services.attendance_service import invalidate_org_cache
    invalidate_org_cache(oid)


async def list_shifts_with_counts(
    oid: str,
    *,
    include_inactive: bool = True,
    include_counts: bool = True,
    skip: int = 0,
    limit: int = 500,
) -> list[dict[str, Any]]:
    q: dict[str, Any] = {"org_id": oid}
    if not include_inactive:
        q["active"] = {"$ne": False}
    shifts = (
        await db.shifts.find(q, NO_ID)
        .sort([("is_default", -1), ("name", 1)])
        .skip(max(0, skip))
        .limit(max(1, min(limit, 1000)))
        .to_list(max(1, min(limit, 1000)))
    )
    if not include_counts or not shifts:
        return shifts

    # Compute assigned employee counts via direct user.shift_id + active employee rosters
    from services.attendance_service import get_org_attendance_bundle, get_org_tz
    _, _, _, pol = await get_org_attendance_bundle(oid)
    today_str = now_utc().astimezone(get_org_tz(pol.get("timezone"))).date().isoformat()

    direct_users, active_rosters = await asyncio.gather(
        db.users.find(
            {"org_id": oid, "active": {"$ne": False}, "shift_id": {"$ne": None}},
            {"_id": 0, "id": 1, "shift_id": 1},
        ).to_list(10000),
        db.rosters.find(
            {
                "org_id": oid,
                "status": {"$ne": "cancelled"},
                "effective_from": {"$lte": today_str},
                "$or": [{"effective_to": None}, {"effective_to": ""}, {"effective_to": {"$gte": today_str}}],
            },
            {"_id": 0, "scope": 1, "user_id": 1, "shift_id": 1, "department_id": 1, "department": 1, "designation_key": 1},
        ).to_list(10000),
    )

    emp_by_shift: dict[str, set[str]] = {}
    roster_counts_by_shift: dict[str, int] = {}
    for u in direct_users:
        sid = u.get("shift_id")
        if sid:
            emp_by_shift.setdefault(sid, set()).add(u["id"])
    for r in active_rosters:
        sid = r.get("shift_id")
        if not sid:
            continue
        roster_counts_by_shift[sid] = roster_counts_by_shift.get(sid, 0) + 1
        if r.get("scope") in ("employee", "override") and r.get("user_id"):
            emp_by_shift.setdefault(sid, set()).add(r["user_id"])

    out: list[dict[str, Any]] = []
    for s in shifts:
        sid = s["id"]
        enriched = {
            **s,
            "active": s.get("active", True),
            "version": int(s.get("version") or 1),
            "shift_start_12h": format_time_12h(s.get("shift_start")),
            "shift_end_12h": format_time_12h(s.get("shift_end")),
            "saturday_shift_start_12h": format_time_12h(s.get("saturday_shift_start")),
            "saturday_shift_end_12h": format_time_12h(s.get("saturday_shift_end")),
            "assigned_employee_count": len(emp_by_shift.get(sid, set())),
            "active_roster_count": roster_counts_by_shift.get(sid, 0),
        }
        out.append(enriched)
    return out


async def create_shift(oid: str, actor_id: str, payload: dict[str, Any]) -> dict[str, Any]:
    norm = validate_and_normalize_shift_payload(payload)
    # Prevent duplicate active shift name within organisation
    dup = await db.shifts.find_one(
        {"org_id": oid, "active": {"$ne": False}, "$or": [{"name_lower": norm["name_lower"]}, {"name": norm["name"]}]},
        NO_ID,
    )
    if dup:
        raise HTTPException(409, f"An active shift named '{norm['name']}' already exists in this organisation")

    if norm["is_default"]:
        await db.shifts.update_many({"org_id": oid}, {"$set": {"is_default": False}})

    ts = now_utc().isoformat()
    doc = {
        "id": new_id(),
        "org_id": oid,
        **norm,
        "version": 1,
        "created_by": actor_id,
        "created_at": ts,
        "updated_by": actor_id,
        "updated_at": ts,
    }
    try:
        await db.shifts.insert_one(dict(doc))
    except DuplicateKeyError:
        raise HTTPException(409, f"An active shift named '{norm['name']}' already exists in this organisation")

    _invalidate_cache(oid)
    await asyncio.gather(
        _record_shift_history(oid, doc["id"], "create", actor_id, 1, before=None, after=doc),
        record_audit(oid, actor_id, "create_shift_template", "shift", doc["id"], after=doc),
    )
    return doc


async def update_shift(oid: str, shift_id: str, actor_id: str, payload: dict[str, Any]) -> dict[str, Any]:
    existing = await db.shifts.find_one({"id": shift_id, "org_id": oid}, NO_ID)
    if not existing:
        raise HTTPException(404, "Shift template not found")

    norm = validate_and_normalize_shift_payload(payload)

    # Check duplicate active name against OTHER shifts
    if norm["active"]:
        dup = await db.shifts.find_one(
            {
                "org_id": oid,
                "id": {"$ne": shift_id},
                "active": {"$ne": False},
                "$or": [{"name_lower": norm["name_lower"]}, {"name": norm["name"]}],
            },
            NO_ID,
        )
        if dup:
            raise HTTPException(409, f"Another active shift named '{norm['name']}' already exists")

    # Cannot deactivate via update if default or referenced
    if not norm["active"] and existing.get("active", True):
        await _assert_shift_can_deactivate(oid, existing)

    if norm["is_default"]:
        if not norm["active"]:
            raise HTTPException(400, "Cannot mark an inactive shift as the institution default")
        await db.shifts.update_many({"org_id": oid, "id": {"$ne": shift_id}}, {"$set": {"is_default": False}})

    next_ver = int(existing.get("version") or 1) + 1
    ts = now_utc().isoformat()
    upd = {
        **norm,
        "version": next_ver,
        "updated_by": actor_id,
        "updated_at": ts,
    }
    await db.shifts.update_one({"id": shift_id, "org_id": oid}, {"$set": upd})
    updated_doc = {**existing, **upd}

    _invalidate_cache(oid)
    await asyncio.gather(
        _record_shift_history(oid, shift_id, "update", actor_id, next_ver, before=existing, after=updated_doc),
        record_audit(oid, actor_id, "update_shift_template", "shift", shift_id, before=existing, after=upd),
    )
    return updated_doc


async def duplicate_shift(
    oid: str,
    shift_id: str,
    actor_id: str,
    new_name: Optional[str] = None,
) -> dict[str, Any]:
    existing = await db.shifts.find_one({"id": shift_id, "org_id": oid}, NO_ID)
    if not existing:
        raise HTTPException(404, "Shift template not found")

    base_name = (new_name or f"{existing['name']} (Copy)").strip()
    candidate = base_name
    idx = 2
    while await db.shifts.find_one(
        {"org_id": oid, "active": {"$ne": False}, "name_lower": normalize_key(candidate)},
        {"_id": 1},
    ):
        candidate = f"{base_name} {idx}"
        idx += 1

    cloned = {k: v for k, v in existing.items() if k not in ("id", "org_id", "version", "created_at", "created_by", "updated_at", "updated_by")}
    cloned["name"] = candidate
    cloned["is_default"] = False
    cloned["active"] = True
    doc = await create_shift(oid, actor_id, cloned)
    await record_audit(
        oid,
        actor_id,
        "duplicate_shift_template",
        "shift",
        doc["id"],
        meta={"source_shift_id": shift_id},
    )
    return doc


async def _assert_shift_can_deactivate(oid: str, shift_doc: dict[str, Any]) -> None:
    shift_id = shift_doc["id"]
    if shift_doc.get("is_default"):
        raise HTTPException(
            409,
            "Cannot deactivate the institution default shift. Assign another shift as default first.",
        )
    from services.attendance_service import get_org_attendance_bundle, get_org_tz
    _, _, _, pol = await get_org_attendance_bundle(oid)
    today_str = now_utc().astimezone(get_org_tz(pol.get("timezone"))).date().isoformat()

    direct_cnt, active_roster_cnt = await asyncio.gather(
        db.users.count_documents({"org_id": oid, "active": {"$ne": False}, "shift_id": shift_id}),
        db.rosters.count_documents(
            {
                "org_id": oid,
                "shift_id": shift_id,
                "status": {"$ne": "cancelled"},
                "$or": [{"effective_to": None}, {"effective_to": ""}, {"effective_to": {"$gte": today_str}}],
            }
        ),
    )
    if direct_cnt > 0 or active_roster_cnt > 0:
        raise HTTPException(
            409,
            f"Cannot deactivate shift '{shift_doc.get('name')}' while it is assigned to {direct_cnt} employee(s) and {active_roster_cnt} active/upcoming roster(s). Reassign them first.",
        )


async def set_shift_status(oid: str, shift_id: str, active: bool, actor_id: str) -> dict[str, Any]:
    existing = await db.shifts.find_one({"id": shift_id, "org_id": oid}, NO_ID)
    if not existing:
        raise HTTPException(404, "Shift template not found")

    if not active:
        await _assert_shift_can_deactivate(oid, existing)
    else:
        # Ensure reactivating doesn't clash with another active shift of the same name
        dup = await db.shifts.find_one(
            {
                "org_id": oid,
                "id": {"$ne": shift_id},
                "active": {"$ne": False},
                "name_lower": normalize_key(existing.get("name")),
            },
            {"_id": 1},
        )
        if dup:
            raise HTTPException(409, f"Another active shift named '{existing.get('name')}' already exists")

    next_ver = int(existing.get("version") or 1) + 1
    ts = now_utc().isoformat()
    upd = {"active": active, "version": next_ver, "updated_by": actor_id, "updated_at": ts}
    await db.shifts.update_one({"id": shift_id, "org_id": oid}, {"$set": upd})
    _invalidate_cache(oid)
    action = "activate_shift_template" if active else "deactivate_shift_template"
    await asyncio.gather(
        _record_shift_history(oid, shift_id, "activate" if active else "deactivate", actor_id, next_ver, before={"active": existing.get("active", True)}, after={"active": active}),
        record_audit(oid, actor_id, action, "shift", shift_id, before={"active": existing.get("active", True)}, after={"active": active}),
    )
    return {**existing, **upd}


async def delete_shift_safe(oid: str, shift_id: str, actor_id: str) -> dict[str, Any]:
    """Prevent destructive deletion of shifts referenced by employees, rosters, or attendance records."""
    existing = await db.shifts.find_one({"id": shift_id, "org_id": oid}, NO_ID)
    if not existing:
        raise HTTPException(404, "Shift template not found")
    if existing.get("is_default"):
        raise HTTPException(409, "Cannot delete the institution default shift. Assign another default first.")

    emp_cnt, roster_cnt, att_cnt = await asyncio.gather(
        db.users.count_documents({"org_id": oid, "shift_id": shift_id}),
        db.rosters.count_documents({"org_id": oid, "shift_id": shift_id}),
        db.attendance.count_documents({"org_id": oid, "shift_snapshot.id": shift_id}),
    )
    if emp_cnt > 0 or roster_cnt > 0 or att_cnt > 0:
        raise HTTPException(
            409,
            f"Shift '{existing.get('name')}' cannot be deleted because it is referenced by "
            f"{emp_cnt} employee(s), {roster_cnt} roster(s), and {att_cnt} attendance record(s). "
            "Deactivate the shift instead to preserve historical integrity.",
        )

    await db.shifts.delete_one({"id": shift_id, "org_id": oid})
    _invalidate_cache(oid)
    await asyncio.gather(
        _record_shift_history(oid, shift_id, "delete", actor_id, int(existing.get("version") or 1) + 1, before=existing, after=None),
        record_audit(oid, actor_id, "delete_shift_template", "shift", shift_id, before=existing),
    )
    return {"ok": True, "deleted": True, "id": shift_id}


async def get_shift_history(oid: str, shift_id: Optional[str] = None, limit: int = 100) -> list[dict[str, Any]]:
    q: dict[str, Any] = {"org_id": oid}
    if shift_id:
        q["shift_id"] = shift_id
    return await db.shift_history.find(q, NO_ID).sort("at", -1).limit(max(1, min(limit, 500))).to_list(max(1, min(limit, 500)))


# ========================================================================
# DISTRIBUTED DB-LEVEL ROSTER CONCURRENCY LOCK
# ========================================================================

class _RosterDBLock:
    """MongoDB-backed per-target lock preventing concurrent overlapping roster writes across workers."""

    def __init__(self, lock_key: str, ttl_seconds: int = 10, wait_timeout: float = 3.0):
        self.lock_key = lock_key
        self.ttl_seconds = ttl_seconds
        self.wait_timeout = wait_timeout
        self.owner_token = new_id()
        self.acquired = False

    async def __aenter__(self):
        deadline = asyncio.get_event_loop().time() + self.wait_timeout
        while True:
            now = now_utc()
            exp = now + timedelta(seconds=self.ttl_seconds)
            # Clear expired stale lock if any
            await db.roster_locks.delete_one({"_id": self.lock_key, "expires_at": {"$lte": now}})
            try:
                await db.roster_locks.insert_one(
                    {"_id": self.lock_key, "owner": self.owner_token, "expires_at": exp}
                )
                self.acquired = True
                return self
            except DuplicateKeyError:
                if asyncio.get_event_loop().time() >= deadline:
                    raise HTTPException(409, "Concurrent roster update in progress for this target. Please retry.")
                await asyncio.sleep(0.05)

    async def __aexit__(self, exc_type, exc, tb):
        if self.acquired:
            try:
                await db.roster_locks.delete_one({"_id": self.lock_key, "owner": self.owner_token})
            except Exception:
                pass


# ========================================================================
# ROSTER ASSIGNMENT, OVERLAP PROTECTION & BULK ASSIGNMENT
# ========================================================================

def _ranges_overlap(a_from: str, a_to: Optional[str], b_from: str, b_to: Optional[str]) -> bool:
    """Closed interval overlap check for YYYY-MM-DD strings (None/'' = open-ended infinity)."""
    a_end = a_to or "9999-12-31"
    b_end = b_to or "9999-12-31"
    return a_from <= b_end and b_from <= a_end


async def _resolve_department_canonical(oid: str, department_id: Optional[str], department_name: Optional[str]) -> tuple[Optional[str], str]:
    if department_id:
        dept_doc = await db.departments.find_one({"org_id": oid, "id": department_id}, NO_ID)
        if not dept_doc:
            raise HTTPException(404, "Department not found in your organisation")
        return dept_doc["id"], dept_doc.get("name") or ""
    if department_name:
        clean_name = department_name.strip()
        dept_doc = await db.departments.find_one(
            {"org_id": oid, "name": {"$regex": f"^{re.escape(clean_name)}$", "$options": "i"}},
            NO_ID,
        )
        if dept_doc:
            return dept_doc["id"], dept_doc.get("name") or clean_name
        return None, clean_name
    raise HTTPException(400, "department_id or department is required for department roster assignment")


async def _dispatch_shift_change_notification(
    *,
    oid: str,
    emp: dict[str, Any],
    prev_shift: Optional[dict[str, Any]],
    new_shift: dict[str, Any],
    effective_from: str,
    effective_to: Optional[str],
    scope: str,
    notify_email: bool = False,
) -> dict[str, Any]:
    """Create deduplicated in-app notification + optional org-controlled email."""
    uid = emp["id"]
    dedup_key = f"shift_change:{oid}:{uid}:{new_shift['id']}:{effective_from}:{scope}"
    prev_name = (prev_shift or {}).get("name") or "Previous Shift"
    prev_time = (
        f"{format_time_12h(prev_shift.get('shift_start'))} - {format_time_12h(prev_shift.get('shift_end'))}"
        if prev_shift and prev_shift.get("shift_start")
        else ""
    )
    new_time = f"{format_time_12h(new_shift.get('shift_start'))} - {format_time_12h(new_shift.get('shift_end'))}"
    range_txt = f"from {effective_from} to {effective_to}" if effective_to else f"effective {effective_from}"
    msg = f"Your shift has been updated from {prev_name} to {new_shift['name']} ({new_time}) {range_txt}."

    notif_doc = {
        "id": new_id(),
        "org_id": oid,
        "user_id": uid,
        "dedup_key": dedup_key,
        "kind": "shift_change",
        "title": "Shift Schedule Updated",
        "body": msg,
        "message": msg,
        "previous_shift_id": (prev_shift or {}).get("id"),
        "previous_shift_name": prev_name,
        "previous_shift_timing": prev_time,
        "new_shift_id": new_shift["id"],
        "new_shift_name": new_shift["name"],
        "new_shift_timing": new_time,
        "effective_from": effective_from,
        "effective_to": effective_to,
        "scope": scope,
        "read": False,
        "created_at": now_utc().isoformat(),
    }
    in_app_created = False
    try:
        await db.notifications.insert_one(notif_doc)
        in_app_created = True
    except DuplicateKeyError:
        in_app_created = False

    email_sent = False
    if notify_email and in_app_created and emp.get("email"):
        try:
            from routers.employee_auth import _dispatch_institutional_email
            html = (
                f"<p>Hello {emp.get('name') or 'Employee'},</p>"
                f"<p>{msg}</p>"
                f"<p><strong>Previous Shift:</strong> {prev_name} {f'({prev_time})' if prev_time else ''}<br/>"
                f"<strong>New Shift:</strong> {new_shift['name']} ({new_time})<br/>"
                f"<strong>Effective Date:</strong> {effective_from}"
                f"{f' to {effective_to}' if effective_to else ''}</p>"
            )
            await _dispatch_institutional_email(
                oid=oid,
                user_id=uid,
                to_email=emp["email"],
                subject=f"Shift Schedule Updated — {new_shift['name']} ({effective_from})",
                body_text=msg,
                kind="shift_change",
                token_id=notif_doc["id"],
                body_html=html,
                idempotency_key=dedup_key,
            )
            email_sent = True
        except Exception as exc:
            logger.warning("Optional shift-change email failed for user %s: %s", uid, exc)

    return {"in_app_created": in_app_created, "email_sent": email_sent, "dedup_key": dedup_key}


async def assign_roster(
    oid: str,
    actor_id: str,
    *,
    scope: str,
    shift_id: str,
    effective_from: str,
    effective_to: Optional[str] = None,
    user_id: Optional[str] = None,
    department_id: Optional[str] = None,
    department: Optional[str] = None,
    designation: Optional[str] = None,
    auto_close_previous: bool = False,
    source_request_id: Optional[str] = None,
    notes: str = "",
    notify_email: Optional[bool] = None,
) -> dict[str, Any]:
    if scope not in VALID_ROSTER_SCOPES:
        raise HTTPException(400, f"Invalid roster scope '{scope}'")

    eff_from_d = parse_iso_date(effective_from, "effective_from")
    eff_to_d = parse_iso_date(effective_to, "effective_to") if effective_to else None
    if eff_to_d and eff_to_d < eff_from_d:
        raise HTTPException(400, "effective_to cannot be earlier than effective_from")

    shift = await db.shifts.find_one({"id": shift_id, "org_id": oid}, NO_ID)
    if not shift:
        raise HTTPException(404, "Shift template not found in your organisation")
    if shift.get("active") is False:
        raise HTTPException(400, f"Cannot assign inactive shift '{shift.get('name')}'")

    from services.attendance_service import get_org_attendance_bundle, get_org_tz, resolve_effective_shift
    org_doc, _, _, org_pol = await get_org_attendance_bundle(oid)
    tz = get_org_tz(org_pol.get("timezone"))
    today_d = now_utc().astimezone(tz).date()
    is_retroactive = eff_from_d < today_d

    target_emp: Optional[dict] = None
    dept_id: Optional[str] = None
    dept_name: Optional[str] = None
    desig_display: Optional[str] = None
    desig_key: Optional[str] = None

    if scope in ("employee", "override"):
        if not user_id:
            raise HTTPException(400, f"user_id is required for {scope} roster assignment")
        target_emp = await db.users.find_one({"id": user_id, "org_id": oid}, NO_ID)
        if not target_emp:
            raise HTTPException(404, "Employee not found in your organisation")
        dept_name = target_emp.get("department")
        dept_id = target_emp.get("department_id")
        target_query = {"org_id": oid, "scope": scope, "user_id": user_id, "status": {"$ne": "cancelled"}}
        lock_key = f"roster:{oid}:{scope}:{user_id}"
    elif scope == "designation":
        if not designation or not designation.strip():
            raise HTTPException(400, "designation is required for designation roster assignment")
        desig_display = designation.strip()
        desig_key = normalize_key(desig_display)
        target_query = {"org_id": oid, "scope": "designation", "designation_key": desig_key, "status": {"$ne": "cancelled"}}
        lock_key = f"roster:{oid}:designation:{desig_key}"
    else:  # department
        dept_id, dept_name = await _resolve_department_canonical(oid, department_id, department)
        dept_key = dept_id or normalize_key(dept_name)
        if dept_id:
            target_query = {
                "org_id": oid,
                "scope": "department",
                "status": {"$ne": "cancelled"},
                "$or": [{"department_id": dept_id}, {"department": dept_name}],
            }
        else:
            target_query = {"org_id": oid, "scope": "department", "department": dept_name, "status": {"$ne": "cancelled"}}
        lock_key = f"roster:{oid}:department:{dept_key}"

    prev_shift = await resolve_effective_shift(oid, target_emp, effective_from) if target_emp else None

    async with _RosterDBLock(lock_key):
        existing_rosters = await db.rosters.find(target_query, NO_ID).to_list(200)
        for ex in existing_rosters:
            ex_from = ex.get("effective_from") or "0000-01-01"
            ex_to = ex.get("effective_to") or None
            if _ranges_overlap(effective_from, effective_to, ex_from, ex_to):
                # Allow auto-closing an earlier open-ended roster when explicitly requested
                if auto_close_previous and not ex_to and ex_from < effective_from:
                    prev_day = (eff_from_d - timedelta(days=1)).isoformat()
                    await db.rosters.update_one(
                        {"id": ex["id"], "org_id": oid},
                        {"$set": {"effective_to": prev_day, "updated_by": actor_id, "updated_at": now_utc().isoformat()}},
                    )
                    continue
                raise HTTPException(
                    409,
                    f"Overlapping {scope} roster already exists ({ex.get('shift_name')}: {ex_from} to {ex_to or 'ongoing'}). "
                    "End or cancel the existing roster, or set auto_close_previous=true.",
                )

        ts = now_utc().isoformat()
        doc = {
            "id": new_id(),
            "org_id": oid,
            "scope": scope,
            "priority_tier": SCOPE_PRIORITY_TIER[scope],
            "user_id": user_id if scope in ("employee", "override") else None,
            "department_id": dept_id,
            "department": dept_name,
            "designation": desig_display,
            "designation_key": desig_key,
            "shift_id": shift_id,
            "shift_name": shift["name"],
            "effective_from": effective_from,
            "effective_to": effective_to,
            "status": "active",
            "is_retroactive": is_retroactive,
            "source_request_id": source_request_id,
            "notes": (notes or "").strip()[:300],
            "created_by": actor_id,
            "created_at": ts,
            "updated_by": actor_id,
            "updated_at": ts,
        }
        await db.rosters.insert_one(dict(doc))

    await record_audit(
        oid,
        actor_id,
        "assign_roster",
        "roster",
        doc["id"],
        after=doc,
        meta={"scope": scope, "priority_tier": doc["priority_tier"], "is_retroactive": is_retroactive},
    )

    # Dispatch notifications (deduplicated)
    use_email = (
        bool(notify_email)
        if notify_email is not None
        else bool(org_pol.get("shift_change_email_notifications", False))
    )
    if target_emp:
        await _dispatch_shift_change_notification(
            oid=oid,
            emp=target_emp,
            prev_shift=prev_shift,
            new_shift=shift,
            effective_from=effective_from,
            effective_to=effective_to,
            scope=scope,
            notify_email=use_email,
        )
    elif scope in ("designation", "department"):
        emp_q: dict[str, Any] = {"org_id": oid, "active": {"$ne": False}}
        if scope == "department":
            if dept_id:
                emp_q["$or"] = [{"department_id": dept_id}, {"department": dept_name}]
            else:
                emp_q["department"] = dept_name
        else:
            emp_q["designation"] = {"$regex": f"^{re.escape(desig_display or '')}$", "$options": "i"}
        affected = await db.users.find(emp_q, NO_ID).to_list(1000)
        for emp in affected:
            await _dispatch_shift_change_notification(
                oid=oid,
                emp=emp,
                prev_shift=None,
                new_shift=shift,
                effective_from=effective_from,
                effective_to=effective_to,
                scope=scope,
                notify_email=use_email,
            )

    return doc


async def assign_rosters_bulk(
    oid: str,
    actor_id: str,
    *,
    user_ids: list[str],
    shift_id: str,
    effective_from: str,
    effective_to: Optional[str] = None,
    scope: Literal["employee", "override"] = "employee",
    auto_close_previous: bool = False,
    notes: str = "",
    notify_email: Optional[bool] = None,
) -> dict[str, Any]:
    if not user_ids:
        raise HTTPException(400, "user_ids cannot be empty")
    if len(user_ids) > 500:
        raise HTTPException(400, "Bulk assignment supports up to 500 employees per request")

    unique_ids = list(dict.fromkeys(str(u).strip() for u in user_ids if str(u).strip()))
    assigned: list[dict[str, Any]] = []
    failed: list[dict[str, Any]] = []

    for uid in unique_ids:
        try:
            doc = await assign_roster(
                oid,
                actor_id,
                scope=scope,
                shift_id=shift_id,
                effective_from=effective_from,
                effective_to=effective_to,
                user_id=uid,
                auto_close_previous=auto_close_previous,
                notes=notes,
                notify_email=notify_email,
            )
            assigned.append(doc)
        except HTTPException as exc:
            failed.append({"user_id": uid, "status_code": exc.status_code, "reason": str(exc.detail)})

    await record_audit(
        oid,
        actor_id,
        "bulk_assign_roster",
        "roster",
        shift_id,
        meta={
            "scope": scope,
            "requested_count": len(unique_ids),
            "assigned_count": len(assigned),
            "failed_count": len(failed),
            "effective_from": effective_from,
            "effective_to": effective_to,
        },
    )
    return {
        "ok": len(failed) == 0,
        "requested_count": len(unique_ids),
        "assigned_count": len(assigned),
        "failed_count": len(failed),
        "assigned": assigned,
        "failed": failed,
    }


async def update_roster(
    oid: str,
    roster_id: str,
    actor_id: str,
    *,
    shift_id: Optional[str] = None,
    effective_from: Optional[str] = None,
    effective_to: Optional[str] = None,
    notes: Optional[str] = None,
) -> dict[str, Any]:
    existing = await db.rosters.find_one({"id": roster_id, "org_id": oid}, NO_ID)
    if not existing:
        raise HTTPException(404, "Roster assignment not found")
    if existing.get("status") == "cancelled":
        raise HTTPException(400, "Cannot edit a cancelled roster assignment")

    new_shift_id = shift_id or existing["shift_id"]
    new_from = effective_from or existing["effective_from"]
    new_to = effective_to if effective_to is not None else existing.get("effective_to")

    d_from = parse_iso_date(new_from, "effective_from")
    d_to = parse_iso_date(new_to, "effective_to") if new_to else None
    if d_to and d_to < d_from:
        raise HTTPException(400, "effective_to cannot be earlier than effective_from")

    shift = await db.shifts.find_one({"id": new_shift_id, "org_id": oid}, NO_ID)
    if not shift or shift.get("active") is False:
        raise HTTPException(400, "Target shift template not found or inactive")

    scope = existing.get("scope", "employee")
    if scope in ("employee", "override"):
        target_q = {"org_id": oid, "scope": scope, "user_id": existing.get("user_id"), "id": {"$ne": roster_id}, "status": {"$ne": "cancelled"}}
        lock_key = f"roster:{oid}:{scope}:{existing.get('user_id')}"
    elif scope == "designation":
        target_q = {"org_id": oid, "scope": "designation", "designation_key": existing.get("designation_key"), "id": {"$ne": roster_id}, "status": {"$ne": "cancelled"}}
        lock_key = f"roster:{oid}:designation:{existing.get('designation_key')}"
    else:
        target_q = {"org_id": oid, "scope": "department", "id": {"$ne": roster_id}, "status": {"$ne": "cancelled"}}
        if existing.get("department_id"):
            target_q["$or"] = [{"department_id": existing["department_id"]}, {"department": existing.get("department")}]
        else:
            target_q["department"] = existing.get("department")
        lock_key = f"roster:{oid}:department:{existing.get('department_id') or normalize_key(existing.get('department'))}"

    async with _RosterDBLock(lock_key):
        others = await db.rosters.find(target_q, NO_ID).to_list(200)
        for ex in others:
            if _ranges_overlap(new_from, new_to, ex.get("effective_from", "0000-01-01"), ex.get("effective_to")):
                raise HTTPException(409, f"Updated date range overlaps with existing {scope} roster ({ex.get('effective_from')} to {ex.get('effective_to') or 'ongoing'})")

        upd = {
            "shift_id": new_shift_id,
            "shift_name": shift["name"],
            "effective_from": new_from,
            "effective_to": new_to,
            "notes": notes if notes is not None else existing.get("notes", ""),
            "updated_by": actor_id,
            "updated_at": now_utc().isoformat(),
        }
        await db.rosters.update_one({"id": roster_id, "org_id": oid}, {"$set": upd})

    await record_audit(oid, actor_id, "update_roster", "roster", roster_id, before=existing, after=upd)
    return {**existing, **upd}


async def cancel_roster(oid: str, roster_id: str, actor_id: str) -> dict[str, Any]:
    existing = await db.rosters.find_one({"id": roster_id, "org_id": oid}, NO_ID)
    if not existing:
        raise HTTPException(404, "Roster assignment not found")
    upd = {"status": "cancelled", "cancelled_by": actor_id, "cancelled_at": now_utc().isoformat()}
    await db.rosters.update_one({"id": roster_id, "org_id": oid}, {"$set": upd})
    await record_audit(oid, actor_id, "cancel_roster", "roster", roster_id, before=existing, after=upd)
    return {"ok": True, "id": roster_id, "status": "cancelled"}


async def remove_individual_shift_override(oid: str, user_id: str, actor_id: str) -> dict[str, Any]:
    """
    Stage 5F.2E.10E.4B: Explicitly remove an employee's Tier-2 Individual shift override
    (cancelling active `scope='employee'` rosters and clearing legacy `user.shift_id`)
    so the employee cleanly inherits their Designation -> Department -> Institution Default shift.
    Never modifies historical attendance or payroll records.
    """
    emp = await db.users.find_one({"id": user_id, "org_id": oid}, NO_ID)
    if not emp:
        raise HTTPException(404, "Employee not found in your organisation")

    ts = now_utc().isoformat()
    res_rosters = await db.rosters.update_many(
        {"org_id": oid, "user_id": user_id, "scope": "employee", "status": {"$ne": "cancelled"}},
        {"$set": {"status": "cancelled", "cancelled_by": actor_id, "cancelled_at": ts, "updated_at": ts}},
    )
    had_direct = bool(emp.get("shift_id"))
    if had_direct:
        await db.users.update_one({"id": user_id, "org_id": oid}, {"$unset": {"shift_id": ""}})

    await record_audit(
        oid,
        actor_id,
        "remove_individual_shift_override",
        "user",
        user_id,
        before={"shift_id": emp.get("shift_id")},
        after={"cancelled_employee_rosters": int(res_rosters.modified_count), "cleared_direct_shift_id": had_direct},
    )

    refreshed_emp = await db.users.find_one({"id": user_id, "org_id": oid}, NO_ID) or emp
    from core import today_ist
    today_str = today_ist().isoformat()
    resolved_shift, meta = await resolve_effective_shift_detailed(oid, refreshed_emp, today_str)
    return {
        "ok": True,
        "user_id": user_id,
        "cancelled_employee_rosters": int(res_rosters.modified_count),
        "cleared_direct_shift_id": had_direct,
        "resolved_shift": {
            "id": resolved_shift.get("id"),
            "name": resolved_shift.get("name"),
            "shift_start": resolved_shift.get("shift_start"),
            "shift_end": resolved_shift.get("shift_end"),
            "shift_start_12h": format_time_12h(resolved_shift.get("shift_start")),
            "shift_end_12h": format_time_12h(resolved_shift.get("shift_end")),
            "source": meta.get("source"),
            "tier": meta.get("tier"),
        },
    }


# ========================================================================
# STRICT 5-TIER SHIFT RESOLUTION & BATCHED SCHEDULE ENGINE
# ========================================================================

def _select_best_roster(rosters: list[dict], target_date: str, shifts_by_id: dict[str, dict]) -> Optional[tuple[dict, dict]]:
    """Select the highest-precedence active roster for target_date within a single tier."""
    candidates = []
    for r in rosters:
        if r.get("status") == "cancelled":
            continue
        ef = r.get("effective_from") or ""
        et = r.get("effective_to") or ""
        if ef > target_date:
            continue
        if et and et < target_date:
            continue
        sid = r.get("shift_id")
        sdoc = shifts_by_id.get(sid)
        if not sdoc or sdoc.get("active") is False:
            continue
        candidates.append((r, sdoc))
    if not candidates:
        return None
    candidates.sort(
        key=lambda item: (
            item[0].get("effective_from") or "",
            item[0].get("created_at") or "",
            item[0].get("id") or "",
        ),
        reverse=True,
    )
    return candidates[0]


def _resolve_from_preloaded(
    user: dict,
    target_date: str,
    shifts_by_id: dict[str, dict],
    default_s: Optional[dict],
    legacy: Optional[dict],
    rosters: list[dict],
) -> tuple[dict[str, Any], dict[str, Any]]:
    """Pure in-memory 5-tier shift resolver used for both single-date and batched 30-day schedules."""
    uid = user.get("id")
    desig_key = normalize_key(user.get("designation"))
    dept_id = user.get("department_id")
    dept_name_key = normalize_key(user.get("department"))

    # Tier 1: Approved temporary shift override
    t1 = _select_best_roster(
        [r for r in rosters if r.get("scope") == "override" and r.get("user_id") == uid],
        target_date,
        shifts_by_id,
    )
    if t1:
        return t1[1], {"tier": 1, "source": "temporary_override", "roster_id": t1[0].get("id")}

    # Tier 2: Individual employee assignment (roster first, then direct user.shift_id)
    t2 = _select_best_roster(
        [r for r in rosters if r.get("scope") == "employee" and r.get("user_id") == uid],
        target_date,
        shifts_by_id,
    )
    if t2:
        return t2[1], {"tier": 2, "source": "employee_roster", "roster_id": t2[0].get("id")}

    u_sid = user.get("shift_id")
    if u_sid and u_sid in shifts_by_id and shifts_by_id[u_sid].get("active") is not False:
        return shifts_by_id[u_sid], {"tier": 2, "source": "employee_direct", "roster_id": None}

    # Tier 3: Designation-based assignment
    if desig_key:
        t3 = _select_best_roster(
            [
                r for r in rosters
                if r.get("scope") == "designation"
                and (r.get("designation_key") == desig_key or normalize_key(r.get("designation")) == desig_key)
            ],
            target_date,
            shifts_by_id,
        )
        if t3:
            return t3[1], {"tier": 3, "source": "designation_roster", "roster_id": t3[0].get("id")}

    # Tier 4: Department-based assignment (canonical department_id first, then case-insensitive name)
    if dept_id or dept_name_key:
        dept_rosters = [
            r for r in rosters
            if r.get("scope") == "department"
            and (
                (dept_id and r.get("department_id") == dept_id)
                or (dept_name_key and normalize_key(r.get("department")) == dept_name_key)
            )
        ]
        t4 = _select_best_roster(dept_rosters, target_date, shifts_by_id)
        if t4:
            return t4[1], {"tier": 4, "source": "department_roster", "roster_id": t4[0].get("id")}

    # Tier 5: Institution default shift
    if default_s and default_s.get("active") is not False:
        return default_s, {"tier": 5, "source": "org_default", "roster_id": None}

    if legacy:
        return {
            "id": legacy.get("id", "general"),
            "name": legacy.get("name", "General Shift"),
            "template_type": legacy.get("template_type", "general"),
            "shift_start": legacy.get("shift_start", "09:30"),
            "shift_end": legacy.get("shift_end", "18:30"),
            "grace_minutes": int(legacy.get("grace_minutes", 15)),
            "break_minutes": int(legacy.get("break_minutes", 60)),
            "is_overnight": bool(legacy.get("is_overnight", False)),
        }, {"tier": 5, "source": "legacy_default", "roster_id": None}

    return {
        "id": "general",
        "name": "General Shift",
        "template_type": "general",
        "shift_start": "09:30",
        "shift_end": "18:30",
        "grace_minutes": 15,
        "break_minutes": 60,
        "is_overnight": False,
    }, {"tier": 5, "source": "fallback_general", "roster_id": None}


def _build_user_roster_filter(oid: str, user: dict, min_date: str, max_date: str) -> dict[str, Any]:
    uid = user.get("id")
    desig_key = normalize_key(user.get("designation"))
    dept_id = user.get("department_id")
    dept_name = user.get("department")

    scope_or: list[dict[str, Any]] = [
        {"scope": "override", "user_id": uid},
        {"scope": "employee", "user_id": uid},
    ]
    if desig_key:
        scope_or.append({"scope": "designation", "designation_key": desig_key})
        if user.get("designation"):
            scope_or.append({"scope": "designation", "designation": user.get("designation")})
    if dept_id:
        scope_or.append({"scope": "department", "department_id": dept_id})
    if dept_name:
        scope_or.append({"scope": "department", "department": dept_name})

    return {
        "org_id": oid,
        "status": {"$ne": "cancelled"},
        "effective_from": {"$lte": max_date},
        "$and": [
            {"$or": scope_or},
            {"$or": [{"effective_to": None}, {"effective_to": ""}, {"effective_to": {"$gte": min_date}}]},
        ],
    }


async def resolve_effective_shift_detailed(
    oid: str,
    user: dict,
    target_date: str,
) -> tuple[dict[str, Any], dict[str, Any]]:
    from services.attendance_service import _get_org_shifts_cached
    q = _build_user_roster_filter(oid, user, target_date, target_date)
    (shifts_by_id, default_s, legacy), rosters = await asyncio.gather(
        _get_org_shifts_cached(oid),
        db.rosters.find(q, NO_ID).to_list(500),
    )
    return _resolve_from_preloaded(user, target_date, shifts_by_id, default_s, legacy, rosters)


async def get_employee_schedule_batched(
    oid: str,
    user: dict,
    *,
    period: Literal["weekly", "monthly"] = "weekly",
    start_date: Optional[str] = None,
) -> dict[str, Any]:
    """Resolve 7-day or 30-day schedule using 1 roster query (zero N+1 queries) and org timezone."""
    from services.attendance_service import (
        _get_org_shifts_cached,
        get_org_attendance_bundle,
        get_org_tz,
        is_weekly_off_date,
        merge_shift_policy,
    )
    _, _, _, org_pol = await get_org_attendance_bundle(oid)
    tz = get_org_tz(org_pol.get("timezone"))
    start = parse_iso_date(start_date, "start_date") if start_date else now_utc().astimezone(tz).date()
    days_count = 7 if period == "weekly" else 30
    end = start + timedelta(days=days_count - 1)

    q = _build_user_roster_filter(oid, user, start.isoformat(), end.isoformat())
    (shifts_by_id, default_s, legacy), rosters, hol_docs = await asyncio.gather(
        _get_org_shifts_cached(oid),
        db.rosters.find(q, NO_ID).to_list(1000),
        db.holidays.find({"org_id": oid, "date": {"$gte": start.isoformat(), "$lte": end.isoformat()}}, NO_ID).to_list(100),
    )

    user_office_id = user.get("office_id")
    hol_map: dict[str, str] = {}
    for h in hol_docs:
        h_oids = h.get("office_ids") or []
        h_oid = h.get("office_id")
        if (not h_oids and not h_oid) or (user_office_id and (user_office_id in h_oids or user_office_id == h_oid)):
            hol_map[h["date"]] = h.get("name", "Holiday")

    schedule = []
    for i in range(days_count):
        cur_d = start + timedelta(days=i)
        d_str = cur_d.isoformat()
        shift, meta = _resolve_from_preloaded(user, d_str, shifts_by_id, default_s, legacy, rosters)
        eff_pol, eff_shift = merge_shift_policy(org_pol, shift, cur_d)
        is_off = is_weekly_off_date(cur_d, eff_pol)
        hol_name = hol_map.get(d_str)
        schedule.append({
            "date": d_str,
            "weekday": VALID_WEEKDAYS[cur_d.weekday()],
            "shift_id": eff_shift.get("id"),
            "shift_name": eff_shift.get("name"),
            "shift_start": eff_shift.get("shift_start"),
            "shift_end": eff_shift.get("shift_end"),
            "shift_start_12h": format_time_12h(eff_shift.get("shift_start")),
            "shift_end_12h": format_time_12h(eff_shift.get("shift_end")),
            "is_overnight": bool(eff_shift.get("is_overnight", False)),
            "is_saturday_short_shift": bool(eff_shift.get("is_saturday_short_shift", False)),
            "template_type": eff_shift.get("template_type", "general"),
            "priority_tier": meta["tier"],
            "assignment_source": meta["source"],
            "is_weekly_off": is_off,
            "holiday_name": hol_name,
        })
    return {
        "period": period,
        "timezone": org_pol.get("timezone", "Asia/Kolkata"),
        "user_id": user["id"],
        "days": schedule,
    }


async def get_employee_today_shift(oid: str, user: dict, target_date: Optional[str] = None) -> dict[str, Any]:
    from services.attendance_service import (
        _lookup_holiday,
        get_org_attendance_bundle,
        get_org_tz,
        is_weekly_off_date,
        merge_shift_policy,
    )
    _, _, _, org_pol = await get_org_attendance_bundle(oid)
    tz = get_org_tz(org_pol.get("timezone"))
    cur_d = parse_iso_date(target_date, "date") if target_date else now_utc().astimezone(tz).date()
    d_str = cur_d.isoformat()

    (shift, meta), hol_name = await asyncio.gather(
        resolve_effective_shift_detailed(oid, user, d_str),
        _lookup_holiday(oid, user.get("office_id"), d_str),
    )
    eff_pol, eff_shift = merge_shift_policy(org_pol, shift, cur_d)
    is_off = is_weekly_off_date(cur_d, eff_pol)
    return {
        "date": d_str,
        "weekday": VALID_WEEKDAYS[cur_d.weekday()],
        "timezone": eff_pol.get("timezone", "Asia/Kolkata"),
        "shift": {
            **eff_shift,
            "shift_start_12h": format_time_12h(eff_shift.get("shift_start")),
            "shift_end_12h": format_time_12h(eff_shift.get("shift_end")),
        },
        "priority_tier": meta["tier"],
        "assignment_source": meta["source"],
        "roster_id": meta.get("roster_id"),
        "is_weekly_off": is_off,
        "holiday_name": hol_name,
        "effective_policy": {
            "grace_minutes": int(eff_shift.get("grace_minutes", eff_pol.get("grace_minutes", 15))),
            "early_departure_grace_min": int(eff_pol.get("early_departure_grace_min", 15)),
            "break_minutes": int(eff_shift.get("break_minutes", eff_pol.get("break_minutes", 60))),
            "break_paid": bool(eff_pol.get("break_paid", True)),
            "break_deduction_enabled": bool(eff_pol.get("break_deduction_enabled", False)),
            "min_working_hours": float(eff_pol.get("min_working_hours", 8.0)),
            "half_day_hours": float(eff_pol.get("half_day_hours", 4.5)),
            "short_hours_action": eff_pol.get("short_hours_action", "hr_review"),
            "overtime_after_hours": float(eff_pol.get("overtime_after_hours", 9.0)),
            "saturday_rule": eff_pol.get("saturday_rule", "all_off"),
            "working_days": eff_pol.get("working_days", ["mon", "tue", "wed", "thu", "fri"]),
            "weekly_holidays": eff_pol.get("weekly_holidays", ["sat", "sun"]),
        },
    }


async def preview_attendance_calculation(
    oid: str,
    *,
    target_date: str,
    punch_in_hhmm: str,
    punch_out_hhmm: str,
    shift_id: Optional[str] = None,
    shift_override: Optional[dict[str, Any]] = None,
    sessions_hhmm: Optional[list[dict[str, str]]] = None,
) -> dict[str, Any]:
    """Dry-run attendance calculation simulator for HR Shift Management preview."""
    from services.attendance_service import (
        _compute_metrics,
        classify_attendance_hours,
        compute_shift_window_tz,
        get_org_attendance_bundle,
        get_org_tz,
        is_weekly_off_date,
        merge_shift_policy,
        resolve_non_working_day_context,
    )
    _, _, _, org_pol = await get_org_attendance_bundle(oid)
    tz = get_org_tz(org_pol.get("timezone"))
    d = parse_iso_date(target_date, "date")

    if shift_override:
        shift_doc = validate_and_normalize_shift_payload(shift_override)
    elif shift_id:
        shift_doc = await db.shifts.find_one({"id": shift_id, "org_id": oid}, NO_ID)
        if not shift_doc:
            raise HTTPException(404, "Shift template not found")
    else:
        shift_doc = await db.shifts.find_one({"org_id": oid, "is_default": True, "active": {"$ne": False}}, NO_ID) or {
            "id": "general",
            "name": "General Shift",
            "shift_start": org_pol.get("shift_start", "09:30"),
            "shift_end": org_pol.get("shift_end", "18:30"),
            "grace_minutes": int(org_pol.get("grace_minutes", 15)),
            "break_minutes": int(org_pol.get("break_minutes", 60)),
        }

    eff_pol, eff_shift = merge_shift_policy(org_pol, shift_doc, d)
    is_off = is_weekly_off_date(d, eff_pol)
    # Direct org-scoped holiday lookup for dry-run preview (always reflects latest holidays without mutating hot punch cache)
    hol_doc = await db.holidays.find_one(
        {
            "org_id": oid,
            "date": target_date,
            "$or": [
                {"office_id": {"$in": [None, ""]}, "office_ids": {"$exists": False}},
                {"office_id": {"$exists": False}, "office_ids": {"$exists": False}},
                {"office_ids": []},
                {"office_ids": None},
            ],
        },
        {"_id": 0, "name": 1},
    )
    holiday_name = hol_doc.get("name") if hol_doc else None
    nwd = resolve_non_working_day_context(
        is_weekly_off=is_off,
        is_holiday=bool(holiday_name),
        holiday_name=holiday_name,
        has_working_day_override=False,
        policy=eff_pol,
    )

    raw_sessions = sessions_hhmm or [{"in": punch_in_hhmm, "out": punch_out_hhmm}]
    sessions: list[dict[str, str]] = []
    for idx, s in enumerate(raw_sessions):
        ih, im, i_min = parse_hhmm(s["in"], f"sessions[{idx}].in")
        oh, om, o_min = parse_hhmm(s["out"], f"sessions[{idx}].out")
        in_dt = datetime(d.year, d.month, d.day, ih, im, tzinfo=tz)
        out_day = d + timedelta(days=1) if o_min <= i_min else d
        out_dt = datetime(out_day.year, out_day.month, out_day.day, oh, om, tzinfo=tz)
        sessions.append({"in": in_dt.astimezone(timezone.utc).isoformat(), "out": out_dt.astimezone(timezone.utc).isoformat()})

    first_in_dt = datetime.fromisoformat(sessions[0]["in"]).astimezone(tz)
    last_out_dt = datetime.fromisoformat(sessions[-1]["out"]).astimezone(tz)
    win = compute_shift_window_tz(first_in_dt, eff_shift)
    grace = int(eff_shift.get("grace_minutes", eff_pol.get("grace_minutes", 15)))
    early_grace = int(eff_pol.get("early_departure_grace_min", 15))

    is_late = (not nwd["exempt_penalties"]) and (first_in_dt > (win["shift_start_dt"] + timedelta(minutes=grace)))
    late_minutes = max(0, int((first_in_dt - win["shift_start_dt"]).total_seconds() // 60)) if is_late else 0
    early_dep = (not nwd["exempt_penalties"]) and (last_out_dt < (win["shift_end_dt"] - timedelta(minutes=early_grace)))
    early_departure_minutes = max(0, int((win["shift_end_dt"] - last_out_dt).total_seconds() // 60)) if early_dep else 0
    net_h, break_h, ot_h, gross_h, ded_break_h = _compute_metrics(sessions, eff_pol, eff_shift)
    ot_threshold = float(eff_pol.get("overtime_after_hours", 9.0))
    cls_res = classify_attendance_hours(
        work_h=net_h,
        policy=eff_pol,
        base_status="late" if is_late else "present",
        has_half_day_leave=False,
        has_short_leave=False,
        is_weekly_off=is_off,
        is_holiday=bool(holiday_name),
        holiday_name=holiday_name,
        has_working_day_override=False,
    )

    from services.overtime_service import resolve_overtime_payout_mode
    from services.comp_off_service import evaluate_comp_off_eligibility
    eff_ot_mode = resolve_overtime_payout_mode(org_pol, target_date=target_date)
    co_elig = evaluate_comp_off_eligibility(
        {
            "punch_in": "preview",
            "punch_out": "preview",
            "hours": net_h,
            "is_weekly_off_work": is_off,
            "is_holiday_work": bool(holiday_name),
            "hr_review_required": cls_res["hr_review_required"],
            "has_working_day_override": False,
        },
        org_pol,
    )

    return {
        "date": target_date,
        "business_date": win["business_date"],
        "shift_name": eff_shift.get("name"),
        "shift_start": eff_shift.get("shift_start"),
        "shift_end": eff_shift.get("shift_end"),
        "shift_start_12h": format_time_12h(eff_shift.get("shift_start")),
        "shift_end_12h": format_time_12h(eff_shift.get("shift_end")),
        "is_overnight": win["is_overnight"],
        "is_saturday_short_shift": bool(eff_shift.get("is_saturday_short_shift", False)),
        "saturday_rule": eff_pol.get("saturday_rule", "all_off"),
        "is_weekly_off": is_off,
        "is_holiday": bool(holiday_name),
        "holiday_name": holiday_name,
        "overlap_holiday_and_weekly_off": nwd["overlap_holiday_and_weekly_off"],
        "compensation_basis": nwd["compensation_basis"],
        "penalties_exempted": nwd["exempt_penalties"],
        "is_late": is_late,
        "late_minutes": late_minutes,
        "early_departure": early_dep,
        "early_departure_minutes": early_departure_minutes,
        "gross_hours": gross_h,
        "recorded_break_hours": break_h,
        "deducted_break_hours": ded_break_h,
        "net_work_hours": net_h,
        "overtime_hours": ot_h,
        "overtime_threshold_hours": ot_threshold,
        "overtime_approval_status": "recorded_unapproved",
        "effective_overtime_payout_mode": eff_ot_mode,
        "comp_off_eligible": co_elig["eligible"],
        "comp_off_eligible_days": co_elig["eligible_days"],
        "status": cls_res["status"],
        "attendance_classification": cls_res["classification"],
        "hr_review_required": cls_res["hr_review_required"],
        "risk_flags": cls_res["risk_flags"],
        "thresholds": {
            "min_working_hours": float(eff_pol.get("min_working_hours", 8.0)),
            "half_day_hours": float(eff_pol.get("half_day_hours", 4.5)),
            "overtime_after_hours": ot_threshold,
            "short_hours_action": eff_pol.get("short_hours_action", "hr_review"),
        },
    }


async def audit_shift_and_roster_integrity(oid: Optional[str] = None) -> dict[str, Any]:
    """Read-only duplicate and invalid-record audit prior to unique index enforcement."""
    q: dict[str, Any] = {"org_id": oid} if oid else {}
    shifts = await db.shifts.find(q, NO_ID).to_list(5000)
    rosters = await db.rosters.find(q, NO_ID).to_list(10000)

    seen_names: dict[tuple[str, str], list[str]] = {}
    invalid_shifts: list[dict] = []
    for s in shifts:
        if s.get("active") is False:
            continue
        key = (str(s.get("org_id") or ""), normalize_key(s.get("name")))
        seen_names.setdefault(key, []).append(str(s.get("id")))
        if s.get("shift_start") == s.get("shift_end"):
            invalid_shifts.append({"id": s.get("id"), "org_id": s.get("org_id"), "reason": "identical_start_end"})

    duplicate_shift_names = [
        {"org_id": k[0], "name_lower": k[1], "shift_ids": v}
        for k, v in seen_names.items()
        if len(v) > 1
    ]

    invalid_rosters: list[dict] = []
    for r in rosters:
        ef = r.get("effective_from")
        et = r.get("effective_to")
        if ef and et and et < ef:
            invalid_rosters.append({"id": r.get("id"), "org_id": r.get("org_id"), "reason": "effective_to_before_effective_from"})

    return {
        "total_shifts": len(shifts),
        "total_rosters": len(rosters),
        "duplicate_active_shift_names": duplicate_shift_names,
        "invalid_shifts": invalid_shifts,
        "invalid_rosters": invalid_rosters,
        "safe_for_unique_shift_name_index": len(duplicate_shift_names) == 0,
    }


# ========================================================================
# STAGE 5F.2E.4 — O(N) INSTITUTION SHIFT SUMMARY & PAGINATED EMPLOYEE OVERVIEW
# ========================================================================

SOURCE_FRIENDLY_LABELS: dict[str, str] = {
    "temporary_override": "Temporary Shift",
    "employee_roster": "Individual",
    "employee_direct": "Individual",
    "designation_roster": "By Designation",
    "department_roster": "By Department",
    "org_default": "Default Shift",
    "legacy_default": "Default Shift",
    "fallback_general": "Default Shift",
}


def _index_active_rosters_for_date(
    rosters: list[dict],
    target_date: str,
    shifts_by_id: dict[str, dict],
) -> dict[str, dict[str, tuple[dict, dict]]]:
    """
    Pre-index active rosters for target_date into O(1) lookup dicts per tier so
    resolving 10,000+ employees runs in linear O(N + R) time with zero N+1 queries.
    """
    buckets: dict[str, dict[str, list[tuple[dict, dict]]]] = {
        "override": {},
        "employee": {},
        "designation": {},
        "dept_id": {},
        "dept_name": {},
    }
    for r in rosters:
        if r.get("status") == "cancelled":
            continue
        ef = r.get("effective_from") or ""
        et = r.get("effective_to") or ""
        if ef > target_date or (et and et < target_date):
            continue
        sdoc = shifts_by_id.get(r.get("shift_id"))
        if not sdoc or sdoc.get("active") is False:
            continue
        sc = r.get("scope")
        if sc == "override" and r.get("user_id"):
            buckets["override"].setdefault(r["user_id"], []).append((r, sdoc))
        elif sc == "employee" and r.get("user_id"):
            buckets["employee"].setdefault(r["user_id"], []).append((r, sdoc))
        elif sc == "designation":
            dk = r.get("designation_key") or normalize_key(r.get("designation"))
            if dk:
                buckets["designation"].setdefault(dk, []).append((r, sdoc))
        elif sc == "department":
            if r.get("department_id"):
                buckets["dept_id"].setdefault(r["department_id"], []).append((r, sdoc))
            dn = normalize_key(r.get("department"))
            if dn:
                buckets["dept_name"].setdefault(dn, []).append((r, sdoc))

    def _pick(items: list[tuple[dict, dict]]) -> tuple[dict, dict]:
        if len(items) == 1:
            return items[0]
        items.sort(
            key=lambda it: (it[0].get("effective_from") or "", it[0].get("created_at") or "", it[0].get("id") or ""),
            reverse=True,
        )
        return items[0]

    return {k: {tk: _pick(tv) for tk, tv in v.items()} for k, v in buckets.items()}


def _resolve_indexed_user_shift(
    emp: dict,
    idx: dict[str, dict[str, tuple[dict, dict]]],
    shifts_by_id: dict[str, dict],
    default_s: Optional[dict],
    legacy: Optional[dict],
) -> tuple[dict, str, Optional[dict]]:
    """O(1) per-employee 5-tier shift resolution returning (shift_doc, source_key, roster_doc_or_none)."""
    uid = emp.get("id")
    if uid and uid in idx["override"]:
        r, s = idx["override"][uid]
        return s, "temporary_override", r
    if uid and uid in idx["employee"]:
        r, s = idx["employee"][uid]
        return s, "employee_roster", r
    u_sid = emp.get("shift_id")
    if u_sid and u_sid in shifts_by_id and shifts_by_id[u_sid].get("active") is not False:
        return shifts_by_id[u_sid], "employee_direct", None
    dk = normalize_key(emp.get("designation"))
    if dk and dk in idx["designation"]:
        r, s = idx["designation"][dk]
        return s, "designation_roster", r
    did = emp.get("department_id")
    if did and did in idx["dept_id"]:
        r, s = idx["dept_id"][did]
        return s, "department_roster", r
    dn = normalize_key(emp.get("department"))
    if dn and dn in idx["dept_name"]:
        r, s = idx["dept_name"][dn]
        return s, "department_roster", r
    if default_s and default_s.get("active") is not False:
        return default_s, "org_default", None
    if legacy:
        return {
            "id": legacy.get("id", "general"),
            "name": legacy.get("name", "General Shift"),
            "shift_start": legacy.get("shift_start", "09:30"),
            "shift_end": legacy.get("shift_end", "18:30"),
            "is_overnight": bool(legacy.get("is_overnight", False)),
        }, "legacy_default", None
    return {
        "id": "general",
        "name": "General Shift",
        "shift_start": "09:30",
        "shift_end": "18:30",
        "is_overnight": False,
    }, "fallback_general", None


async def get_shift_summary_dashboard(oid: str, as_of_date: Optional[str] = None) -> dict[str, Any]:
    """
    Institution-scoped shift summary counts without double counting (O(N + R), 3 parallel queries):
    - total_employees: active non-super-admin employees in org
    - assigned_employees: active employees with an effective explicit shift assignment (Tiers 1-4)
    - unassigned_employees: active employees without an explicit assignment (relying on Default Shift)
    - default_shift_employees: active employees currently falling back to Default Shift (Tier 5)
    - active_shifts: active shift templates in org
    """
    from services.attendance_service import _get_org_shifts_cached, get_org_attendance_bundle, get_org_tz
    _, _, _, org_pol = await get_org_attendance_bundle(oid)
    tz_name = org_pol.get("timezone", "Asia/Kolkata")
    today_str = parse_iso_date(as_of_date, "as_of_date").isoformat() if as_of_date else now_utc().astimezone(get_org_tz(tz_name)).date().isoformat()

    (shifts_by_id, default_s, legacy), active_rosters, emps = await asyncio.gather(
        _get_org_shifts_cached(oid),
        db.rosters.find(
            {
                "org_id": oid,
                "status": {"$ne": "cancelled"},
                "effective_from": {"$lte": today_str},
                "$or": [{"effective_to": None}, {"effective_to": ""}, {"effective_to": {"$gte": today_str}}],
            },
            NO_ID,
        ).to_list(20000),
        db.users.find(
            {"org_id": oid, "active": {"$ne": False}, "role": {"$ne": "super_admin"}},
            {"_id": 0, "id": 1, "shift_id": 1, "department_id": 1, "department": 1, "designation": 1},
        ).to_list(50000),
    )

    idx = _index_active_rosters_for_date(active_rosters, today_str, shifts_by_id)
    assigned_cnt = 0
    default_cnt = 0
    for emp in emps:
        _, src_key, _ = _resolve_indexed_user_shift(emp, idx, shifts_by_id, default_s, legacy)
        if src_key in ("temporary_override", "employee_roster", "employee_direct", "designation_roster", "department_roster"):
            assigned_cnt += 1
        else:
            default_cnt += 1

    total_emps = len(emps)
    all_shifts = list(shifts_by_id.values())
    active_shifts_cnt = sum(1 for s in all_shifts if s.get("active") is not False)
    return {
        "total_employees": total_emps,
        "assigned_employees": assigned_cnt,
        "unassigned_employees": total_emps - assigned_cnt,
        "default_shift_employees": default_cnt,
        "active_shifts": active_shifts_cnt,
        "inactive_shifts": len(all_shifts) - active_shifts_cnt,
        "total_shifts": len(all_shifts),
        "timezone": tz_name,
        "as_of_date": today_str,
    }


async def list_employees_shift_overview(
    oid: str,
    *,
    search: Optional[str] = None,
    status: Literal["all", "assigned", "unassigned", "default_shift"] = "all",
    department: Optional[str] = None,
    designation: Optional[str] = None,
    shift_id: Optional[str] = None,
    page: int = 1,
    page_size: int = 25,
    as_of_date: Optional[str] = None,
) -> dict[str, Any]:
    """
    Paginated, searchable, filterable employee shift overview (O(N + R), zero N+1 queries).
    Designed to handle 10,000+ employees without loading the full dataset into the frontend.
    """
    from services.attendance_service import _get_org_shifts_cached, get_org_attendance_bundle, get_org_tz
    _, _, _, org_pol = await get_org_attendance_bundle(oid)
    tz_name = org_pol.get("timezone", "Asia/Kolkata")
    today_str = parse_iso_date(as_of_date, "as_of_date").isoformat() if as_of_date else now_utc().astimezone(get_org_tz(tz_name)).date().isoformat()

    emp_q: dict[str, Any] = {"org_id": oid, "active": {"$ne": False}, "role": {"$ne": "super_admin"}}
    if department and department.strip() and department.strip().lower() != "all":
        emp_q["department"] = department.strip()
    if designation and designation.strip() and designation.strip().lower() != "all":
        emp_q["designation"] = designation.strip()
    if search and search.strip():
        rx = {"$regex": re.escape(search.strip()), "$options": "i"}
        emp_q["$or"] = [
            {"name": rx},
            {"employee_code": rx},
            {"department": rx},
            {"designation": rx},
            {"email": rx},
        ]

    (shifts_by_id, default_s, legacy), active_rosters, emps = await asyncio.gather(
        _get_org_shifts_cached(oid),
        db.rosters.find(
            {
                "org_id": oid,
                "status": {"$ne": "cancelled"},
                "effective_from": {"$lte": today_str},
                "$or": [{"effective_to": None}, {"effective_to": ""}, {"effective_to": {"$gte": today_str}}],
            },
            NO_ID,
        ).to_list(20000),
        db.users.find(
            emp_q,
            {"_id": 0, "id": 1, "name": 1, "employee_code": 1, "department": 1, "department_id": 1, "designation": 1, "shift_id": 1},
        ).sort("name", 1).to_list(50000),
    )

    idx = _index_active_rosters_for_date(active_rosters, today_str, shifts_by_id)
    matched: list[dict[str, Any]] = []
    dept_facets: set[str] = set()
    desig_facets: set[str] = set()

    for emp in emps:
        if emp.get("department"):
            dept_facets.add(str(emp["department"]))
        if emp.get("designation"):
            desig_facets.add(str(emp["designation"]))
        sdoc, src_key, rdoc = _resolve_indexed_user_shift(emp, idx, shifts_by_id, default_s, legacy)
        is_explicit = src_key in ("temporary_override", "employee_roster", "employee_direct", "designation_roster", "department_roster")
        if status == "assigned" and not is_explicit:
            continue
        if status in ("unassigned", "default_shift") and is_explicit:
            continue
        if shift_id and shift_id.strip() and shift_id.strip().lower() != "all":
            if sdoc.get("id") != shift_id.strip():
                continue
        matched.append({
            "user_id": emp["id"],
            "name": emp.get("name") or "",
            "employee_code": emp.get("employee_code") or "",
            "department": emp.get("department") or "",
            "department_id": emp.get("department_id"),
            "designation": emp.get("designation") or "",
            "current_shift_id": sdoc.get("id"),
            "current_shift_name": sdoc.get("name") or "General Shift",
            "shift_start": sdoc.get("shift_start") or "09:30",
            "shift_end": sdoc.get("shift_end") or "18:30",
            "shift_start_12h": format_time_12h(sdoc.get("shift_start") or "09:30"),
            "shift_end_12h": format_time_12h(sdoc.get("shift_end") or "18:30"),
            "is_overnight": bool(sdoc.get("is_overnight", False)),
            "assignment_status": "assigned" if is_explicit else "default_shift",
            "assignment_source_key": src_key,
            "assignment_source": SOURCE_FRIENDLY_LABELS.get(src_key, "Default Shift"),
            "effective_from": rdoc.get("effective_from") if rdoc else None,
            "effective_to": rdoc.get("effective_to") if rdoc else None,
            "roster_id": rdoc.get("id") if rdoc else None,
        })

    safe_size = max(1, min(int(page_size), 100))
    total = len(matched)
    total_pages = max(1, (total + safe_size - 1) // safe_size)
    safe_page = max(1, min(int(page), total_pages))
    start_i = (safe_page - 1) * safe_size
    page_items = matched[start_i:start_i + safe_size]

    return {
        "total": total,
        "page": safe_page,
        "page_size": safe_size,
        "total_pages": total_pages,
        "as_of_date": today_str,
        "timezone": tz_name,
        "items": page_items,
        "facets": {
            "departments": sorted(dept_facets),
            "designations": sorted(desig_facets),
        },
    }
