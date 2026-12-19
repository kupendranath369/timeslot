"""
Unified Attendance Service (Stage 3 + Stage 4B.1 Authoritative Engine).

All mobile, web, offline, and hardware biometric attendance events route through
this service for:
- Trusted server timestamps & organisation timezone-aware shift windows
- Configurable working days, 1st-5th / alternate Saturday rules & weekly holidays
- Multi-campus circular/polygon geofences & optional assigned-campus restriction
- Employee-specific & department-wise shift/roster resolution + overnight shifts
- Approved full-day leave blocking, half-day & short-leave compatibility
- Holiday & weekly-off attendance policy tagging
- Atomic duplicate/replay protection, per-user concurrency lock & 2s double-tap guard
- Idempotent missed-checkout processing (flag_for_review / auto_close_shift_end / mark_half_day)
- Audit logging
"""
from __future__ import annotations

import asyncio
from datetime import date, datetime, timedelta, timezone
from typing import Any, Optional
from zoneinfo import ZoneInfo

from fastapi import HTTPException
from pymongo.errors import DuplicateKeyError

from core import (
    DEFAULT_ATTENDANCE_METHODS,
    DEFAULT_ATTENDANCE_POLICY,
    IST,
    NO_ID,
    db,
    haversine_m,
    new_id,
    now_utc,
    point_in_polygon,
    record_audit,
)

DEFAULT_ATTENDANCE_CONFIG: dict[str, Any] = {
    "mobile_gps": True,
    "geofence": True,
    "selfie": True,
    "biometric_hardware": True,
    "web": True,
    "hybrid": True,
    "hardware_only": False,
}

DEFAULT_EXTENDED_POLICY: dict[str, Any] = {
    **DEFAULT_ATTENDANCE_POLICY,
    "timezone": "Asia/Kolkata",
    "working_days": ["mon", "tue", "wed", "thu", "fri"],
    "weekly_holidays": ["sat", "sun"],
    "saturday_rule": "all_off",  # all_off | all_working | alternate_even_off | alternate_odd_off | custom
    "working_saturdays": [],     # e.g. [1, 3, 5] when saturday_rule == "custom"
    "off_saturdays": [],         # e.g. [2, 4] when saturday_rule == "custom"
    "shift_start": "09:30",
    "shift_end": "18:30",
    "grace_minutes": 15,
    "late_after_minutes": 15,
    "early_departure_grace_min": 15,
    "half_day_hours": 4.5,
    "min_working_hours": 8.0,
    "break_minutes": 60,
    "overtime_after_hours": 9.0,
    "allow_overnight_shifts": True,
    "allow_multi_session": False,
    "enforce_assigned_campus": False,
    "geofence_on_checkout": False,
    "block_holiday_punch": False,
    "missed_checkout_action": "flag_for_review",  # flag_for_review | auto_close_shift_end | mark_half_day
    "missed_checkout_grace_minutes": 120,
    "correction_window_days": 7,
    "require_offline_approval": True,
    "allow_self_approval": False,
    "campus_policies": {},
}

DEFAULT_PRIVACY_POLICY: dict[str, Any] = {
    "photo_retention_days": 90,
    "location_retention_days": 180,
    "face_recognition_enabled": False,
    "selfie_is_not_biometric_notice": (
        "Selfie capture is for visual attendance audit only and is NOT verified facial recognition."
    ),
}

_FALLBACK_OFFSETS = {
    "Asia/Kolkata": IST,
    "Asia/Calcutta": IST,
    "UTC": timezone.utc,
    "Etc/UTC": timezone.utc,
}

_WEEKDAY_KEYS = ["mon", "tue", "wed", "thu", "fri", "sat", "sun"]

_PUNCH_LOCKS: dict[str, asyncio.Lock] = {}


def _punch_lock(uid: str) -> asyncio.Lock:
    lk = _PUNCH_LOCKS.get(uid)
    if lk is None:
        lk = asyncio.Lock()
        _PUNCH_LOCKS[uid] = lk
    return lk


def get_org_tz(tz_name: Optional[str]) -> timezone | ZoneInfo:
    name = (tz_name or "Asia/Kolkata").strip()
    try:
        return ZoneInfo(name)
    except Exception:
        return _FALLBACK_OFFSETS.get(name, IST)


def is_weekly_off_date(d: date, policy: Optional[dict] = None) -> bool:
    """
    Determine whether date `d` is a weekly holiday under the organisation's policy.
    Supports configurable working_days, weekly_holidays, and 1st-5th / alternate Saturday rules.
    """
    pol = {**DEFAULT_EXTENDED_POLICY, **(policy or {})}
    day_key = _WEEKDAY_KEYS[d.weekday()]
    working = {str(x).strip().lower()[:3] for x in (pol.get("working_days") or [])}
    weekly_off = {str(x).strip().lower()[:3] for x in (pol.get("weekly_holidays") or pol.get("weekly_off_days") or [])}

    if day_key == "sat":
        sat_rule = str(pol.get("saturday_rule") or "").strip().lower()
        sat_nth = ((d.day - 1) // 7) + 1  # 1..5
        if sat_rule == "all_working":
            return False
        if sat_rule == "all_off":
            return "sat" not in working
        if sat_rule == "alternate_even_off":
            return sat_nth in (2, 4)
        if sat_rule == "alternate_odd_off":
            return sat_nth in (1, 3, 5)
        if sat_rule == "custom":
            off_sats = {int(x) for x in (pol.get("off_saturdays") or []) if str(x).isdigit()}
            work_sats = {int(x) for x in (pol.get("working_saturdays") or []) if str(x).isdigit()}
            if off_sats:
                return sat_nth in off_sats
            if work_sats:
                return sat_nth not in work_sats

    if working:
        return day_key not in working
    if weekly_off:
        return day_key in weekly_off
    return d.weekday() >= 5


def count_working_days(start: date, end: date, policy: Optional[dict] = None, hol_map: Optional[dict] = None) -> float:
    hols = hol_map or {}
    n, d = 0, start
    while d <= end:
        if not is_weekly_off_date(d, policy) and d.isoformat() not in hols:
            n += 1
        d += timedelta(days=1)
    return float(n)


async def get_org_attendance_bundle(oid: str, office_id: Optional[str] = None) -> tuple[dict, dict, dict, dict]:
    """Returns (org, attendance_config, attendance_methods, attendance_policy)."""
    org = await db.organisations.find_one({"id": oid}, NO_ID) or {"id": oid, "name": "Clock-iN", "timezone": "Asia/Kolkata"}
    cfg = {**DEFAULT_ATTENDANCE_CONFIG, **(org.get("attendance_config") or {})}
    methods = {**DEFAULT_ATTENDANCE_METHODS, **(org.get("attendance_methods") or {})}
    policy = {**DEFAULT_EXTENDED_POLICY, **(org.get("attendance_policy") or {})}
    if org.get("timezone"):
        policy["timezone"] = org["timezone"]
    if office_id and isinstance(policy.get("campus_policies"), dict):
        campus_override = policy["campus_policies"].get(office_id)
        if isinstance(campus_override, dict):
            policy = {**policy, **campus_override}
    return org, cfg, methods, policy


def enforce_attendance_channel(
    cfg: dict,
    methods: dict,
    source: str,
    method: str,
) -> None:
    """Backend enforcement of organisation attendance configuration."""
    if source == "manual_import":
        return

    if cfg.get("hardware_only"):
        if source != "biometric_hardware":
            raise HTTPException(
                403,
                "Organisation is configured for hardware-only attendance. Mobile and web punches are disabled.",
            )
        if not cfg.get("biometric_hardware", True):
            raise HTTPException(403, "Hardware biometric attendance is disabled by your organisation")
        return

    if source in ("mobile", "offline_sync"):
        if not cfg.get("mobile_gps", True) and not cfg.get("hybrid", True):
            raise HTTPException(403, "Mobile attendance is disabled by your organisation")
    elif source == "web":
        if not cfg.get("web", True) and not cfg.get("hybrid", True):
            raise HTTPException(403, "Web attendance is disabled by your organisation")
    elif source == "biometric_hardware":
        if not cfg.get("biometric_hardware", True):
            raise HTTPException(403, "Hardware biometric attendance is disabled by your organisation")
        return

    if method == "selfie" and not cfg.get("selfie", True):
        raise HTTPException(403, "Selfie attendance is disabled by your organisation")
    if method == "geofence" and not cfg.get("geofence", True):
        raise HTTPException(403, "Geofencing attendance is disabled by your organisation")
    if method == "gps" and not cfg.get("mobile_gps", True) and not cfg.get("web", True):
        raise HTTPException(403, "GPS attendance is disabled by your organisation")

    if method in methods and not methods.get(method, False):
        raise HTTPException(403, f"Attendance method '{method}' is disabled by your organisation")


async def resolve_effective_shift(oid: str, user: dict, target_date: str) -> dict:
    """
    Resolve effective shift for a user on target_date (YYYY-MM-DD):
    1. Active employee-specific roster assignment
    2. Active department-wise roster assignment
    3. User's assigned shift_id
    4. Org default shift
    5. Legacy org shift setting or General Shift
    """
    emp_roster = await db.rosters.find_one(
        {
            "org_id": oid,
            "scope": "employee",
            "user_id": user["id"],
            "effective_from": {"$lte": target_date},
            "$or": [{"effective_to": None}, {"effective_to": ""}, {"effective_to": {"$gte": target_date}}],
        },
        NO_ID,
        sort=[("effective_from", -1)],
    )
    if emp_roster and emp_roster.get("shift_id"):
        s = await db.shifts.find_one({"org_id": oid, "id": emp_roster["shift_id"]}, NO_ID)
        if s:
            return s

    dept = user.get("department")
    if dept:
        dept_roster = await db.rosters.find_one(
            {
                "org_id": oid,
                "scope": "department",
                "department": dept,
                "effective_from": {"$lte": target_date},
                "$or": [{"effective_to": None}, {"effective_to": ""}, {"effective_to": {"$gte": target_date}}],
            },
            NO_ID,
            sort=[("effective_from", -1)],
        )
        if dept_roster and dept_roster.get("shift_id"):
            s = await db.shifts.find_one({"org_id": oid, "id": dept_roster["shift_id"]}, NO_ID)
            if s:
                return s

    if user.get("shift_id"):
        s = await db.shifts.find_one({"org_id": oid, "id": user["shift_id"]}, NO_ID)
        if s:
            return s

    s = await db.shifts.find_one({"org_id": oid, "is_default": True}, NO_ID)
    if s:
        return s

    legacy = await db.settings.find_one({"id": f"shift:{oid}"}, NO_ID) or await db.settings.find_one({"id": "shift"}, NO_ID)
    if legacy:
        return {
            "id": legacy.get("id", "general"),
            "name": legacy.get("name", "General Shift"),
            "template_type": legacy.get("template_type", "general"),
            "shift_start": legacy.get("shift_start", "09:30"),
            "shift_end": legacy.get("shift_end", "18:30"),
            "grace_minutes": int(legacy.get("grace_minutes", 15)),
            "break_minutes": int(legacy.get("break_minutes", 60)),
        }

    return {
        "id": "general",
        "name": "General Shift",
        "template_type": "general",
        "shift_start": "09:30",
        "shift_end": "18:30",
        "grace_minutes": 15,
        "break_minutes": 60,
    }


def compute_shift_window_tz(local_dt: datetime, shift: dict) -> dict:
    """Timezone-aware shift window computation supporting overnight shifts."""
    sh, sm = (int(x) for x in shift.get("shift_start", "09:30").split(":"))
    eh, em = (int(x) for x in shift.get("shift_end", "18:30").split(":"))
    start_min = sh * 60 + sm
    end_min = eh * 60 + em
    is_overnight = end_min <= start_min
    cur_min = local_dt.hour * 60 + local_dt.minute
    tz = local_dt.tzinfo or IST

    if is_overnight and cur_min < start_min - 120:
        biz_date = local_dt.date() - timedelta(days=1)
    else:
        biz_date = local_dt.date()

    shift_start_dt = datetime(biz_date.year, biz_date.month, biz_date.day, sh, sm, tzinfo=tz)
    end_date = biz_date + timedelta(days=1) if is_overnight else biz_date
    shift_end_dt = datetime(end_date.year, end_date.month, end_date.day, eh, em, tzinfo=tz)
    return {
        "business_date": biz_date.isoformat(),
        "shift_start_dt": shift_start_dt,
        "shift_end_dt": shift_end_dt,
        "is_overnight": is_overnight,
    }


def _compute_metrics(sessions: list[dict], policy: dict) -> tuple[float, float, float]:
    work_sec = 0.0
    break_sec = 0.0
    prev_out: Optional[datetime] = None
    for s in sessions:
        pin = datetime.fromisoformat(s["in"])
        if prev_out is not None and pin > prev_out:
            break_sec += (pin - prev_out).total_seconds()
        if s.get("out"):
            pout = datetime.fromisoformat(s["out"])
            work_sec += max(0.0, (pout - pin).total_seconds())
            prev_out = pout
        else:
            prev_out = None
    work_h = round(work_sec / 3600.0, 2)
    break_h = round(break_sec / 3600.0, 2)
    ot_after = float(policy.get("overtime_after_hours", 9.0))
    ot_h = round(max(0.0, work_h - ot_after), 2)
    return work_h, break_h, ot_h


def _is_open_record_stale(rec: dict, server_now: datetime, tz: timezone | ZoneInfo) -> bool:
    """
    Returns True if an open punch_in record is older than shift_end + 6 hours
    (genuine missed checkout from a prior shift, NOT an active overnight shift).
    """
    pin_str = rec.get("punch_in")
    if not pin_str:
        return True
    try:
        pin_dt = datetime.fromisoformat(pin_str.replace("Z", "+00:00"))
        if pin_dt.tzinfo is None:
            pin_dt = pin_dt.replace(tzinfo=timezone.utc)
    except Exception:
        return True

    shift = rec.get("shift_snapshot") or {"shift_start": "09:30", "shift_end": "18:30"}
    win = compute_shift_window_tz(pin_dt.astimezone(tz), shift)
    cutoff_utc = win["shift_end_dt"].astimezone(timezone.utc) + timedelta(hours=6)
    return server_now > cutoff_utc


async def get_active_or_today_record(oid: str, user_id: str, tz_name: str = "Asia/Kolkata") -> Optional[dict]:
    """
    Returns an active (non-stale) open shift record (including active overnight shifts),
    or today's attendance record in the organisation's timezone.
    """
    tz = get_org_tz(tz_name)
    server_now = now_utc()
    today_str = server_now.astimezone(tz).date().isoformat()

    open_rec = await db.attendance.find_one(
        {"org_id": oid, "user_id": user_id, "punch_out": None, "punch_in": {"$ne": None}, "missed_checkout": {"$ne": True}},
        NO_ID,
        sort=[("date", -1)],
    )
    if open_rec and not _is_open_record_stale(open_rec, server_now, tz):
        return open_rec

    return await db.attendance.find_one({"org_id": oid, "user_id": user_id, "date": today_str}, NO_ID)


async def _find_open_record(oid: str, user_id: str, business_date: str, server_now: datetime, tz: timezone | ZoneInfo) -> Optional[dict]:
    open_rec = await db.attendance.find_one(
        {"org_id": oid, "user_id": user_id, "punch_out": None, "punch_in": {"$ne": None}, "missed_checkout": {"$ne": True}},
        NO_ID,
        sort=[("date", -1)],
    )
    if open_rec:
        if not _is_open_record_stale(open_rec, server_now, tz):
            return open_rec
        # Stale open record from an earlier day: flag for HR review instead of fabricating a 24h+ shift!
        await db.attendance.update_one(
            {"id": open_rec["id"], "org_id": oid, "punch_out": None},
            {
                "$set": {
                    "missed_checkout": True,
                    "verification_status": "needs_hr_review",
                    "missed_checkout_flagged_at": server_now.isoformat(),
                }
            },
        )
    return await db.attendance.find_one({"org_id": oid, "user_id": user_id, "date": business_date}, NO_ID)


async def _check_approved_leave(oid: str, user_id: str, biz_date: str) -> dict:
    """
    Check approved leaves covering biz_date.
    Returns {"full_day": bool, "half_day": bool, "short_leave": bool, "leave_id": str | None}.
    """
    lv = await db.leaves.find_one(
        {
            "org_id": oid,
            "user_id": user_id,
            "status": "approved",
            "from_date": {"$lte": biz_date},
            "to_date": {"$gte": biz_date},
        },
        NO_ID,
    )
    if not lv:
        return {"full_day": False, "half_day": False, "short_leave": False, "leave_id": None}
    dur = str(lv.get("duration_type") or "").lower()
    is_short = dur == "short_leave"
    is_half = bool(lv.get("half_day")) or dur == "half_day" or float(lv.get("days") or 1) == 0.5
    return {
        "full_day": not is_half and not is_short,
        "half_day": is_half,
        "short_leave": is_short,
        "leave_id": lv.get("id"),
    }


async def _lookup_holiday(oid: str, office_id: Optional[str], biz_date: str) -> Optional[str]:
    h = await db.holidays.find_one(
        {
            "org_id": oid,
            "date": biz_date,
            "$or": [{"office_id": None}, {"office_id": ""}, {"office_id": office_id}],
        },
        NO_ID,
    )
    return h.get("name") if h else None


async def record_unified_punch(
    *,
    oid: str,
    user: dict,
    action: str = "auto",
    source: str = "mobile",
    method: str = "gps",
    request_id: Optional[str] = None,
    event_id: Optional[str] = None,
    device_id: Optional[str] = None,
    lat: Optional[float] = None,
    lng: Optional[float] = None,
    accuracy_m: Optional[float] = None,
    is_mocked: bool = False,
    selfie_path: Optional[str] = None,
    offline_captured_at: Optional[str] = None,
    event_time: Optional[datetime] = None,
    notes: Optional[str] = None,
    force_out: bool = False,
) -> dict:
    """
    Authoritative atomic attendance punch handler for mobile, web, offline,
    manual import, and biometric hardware.
    """
    org, cfg, methods, policy = await get_org_attendance_bundle(oid, user.get("office_id"))
    enforce_attendance_channel(cfg, methods, source, method)

    async with _punch_lock(user["id"]):
        # Atomic DB-level replay & duplicate request protection
        dedup_key = request_id or event_id
        if dedup_key:
            try:
                await db.punch_requests.insert_one(
                    {
                        "org_id": oid,
                        "request_id": dedup_key,
                        "user_id": user["id"],
                        "source": source,
                        "device_id": device_id,
                        "created_at": now_utc().isoformat(),
                    }
                )
            except DuplicateKeyError:
                raise HTTPException(409, "Duplicate or replayed attendance request detected")

        server_now = now_utc()
        effective_utc = event_time.astimezone(timezone.utc) if event_time else server_now
        tz = get_org_tz(policy.get("timezone"))
        local_now = effective_utc.astimezone(tz)
        shift = await resolve_effective_shift(oid, user, local_now.date().isoformat())
        win = compute_shift_window_tz(local_now, shift)
        biz_date = win["business_date"]

        if event_time and biz_date != server_now.astimezone(tz).date().isoformat():
            rec = await db.attendance.find_one({"org_id": oid, "user_id": user["id"], "date": biz_date}, NO_ID)
        else:
            rec = await _find_open_record(oid, user["id"], biz_date, server_now, tz)

        sessions = list((rec or {}).get("sessions") or [])
        if rec and not sessions and rec.get("punch_in"):
            sessions = [{"in": rec["punch_in"], "out": rec.get("punch_out"), "method": rec.get("mode", "office")}]

        open_session = sessions[-1] if sessions and not sessions[-1].get("out") else None
        resolved_action = action
        if resolved_action == "auto":
            resolved_action = "out" if open_session else "in"
        if resolved_action == "in" and open_session:
            raise HTTPException(409, "You already have an active check-in. Check out first.")
        if resolved_action == "out" and not open_session:
            raise HTTPException(400, "No active check-in found to check out from.")
        if resolved_action == "in" and rec and rec.get("date") != biz_date:
            rec = None
            sessions = []

        # Single-session completion guard (unless allow_multi_session is explicitly enabled)
        if (
            resolved_action == "in"
            and rec
            and rec.get("punch_out")
            and not policy.get("allow_multi_session", False)
            and source in ("mobile", "web")
        ):
            raise HTTPException(400, "You've already completed today's shift")

        # Double-tap protection on check-out (<2s after check-in)
        if resolved_action == "out" and open_session and not force_out and source not in ("biometric_hardware", "manual_import"):
            in_dt_check = datetime.fromisoformat(open_session["in"].replace("Z", "+00:00"))
            if in_dt_check.tzinfo is None:
                in_dt_check = in_dt_check.replace(tzinfo=timezone.utc)
            if (effective_utc - in_dt_check).total_seconds() < 2.0:
                raise HTTPException(409, "Duplicate concurrent punch request detected; please wait before punching out")

        # Approved leave verification (fixes HTTP 500 KeyError on workflow leave stubs!)
        leave_info = {"full_day": False, "half_day": False, "short_leave": False, "leave_id": None}
        if resolved_action == "in":
            leave_info = await _check_approved_leave(oid, user["id"], biz_date)
            if leave_info["full_day"]:
                raise HTTPException(
                    400,
                    "You are on approved leave today. Cancel your leave or contact HR before punching in.",
                )
            # If a leave stub exists with status=="leave" and punch_in==None for a full-day leave not found in db.leaves
            if rec and rec.get("status") == "leave" and not rec.get("punch_in") and not (leave_info["half_day"] or leave_info["short_leave"]):
                raise HTTPException(
                    400,
                    "You are marked on approved leave today. Cancel your leave or contact HR before punching in.",
                )

        # Holiday & weekly-off policy check
        holiday_name = await _lookup_holiday(oid, user.get("office_id"), biz_date) if resolved_action == "in" else None
        is_weekly_off_work = is_weekly_off_date(date.fromisoformat(biz_date), policy) if resolved_action == "in" else False
        if resolved_action == "in" and holiday_name and policy.get("block_holiday_punch", False):
            raise HTTPException(400, f"Today is a public holiday ({holiday_name}). Attendance punching is disabled.")

        risk_flags: list[str] = []
        verification_status = "verified"

        # GPS & accuracy checks (on check-in, or on check-out if geofence_on_checkout is enabled)
        require_geo = resolved_action == "in" or bool(policy.get("geofence_on_checkout", False))
        if require_geo and source in ("mobile", "web", "offline_sync") and method in ("gps", "geofence"):
            if lat is None or lng is None:
                raise HTTPException(400, "Location is needed to punch from office. Turn on WFH if you're working remotely.")
            if not (-90 <= lat <= 90 and -180 <= lng <= 180):
                raise HTTPException(400, "Invalid GPS coordinates")
            if is_mocked:
                risk_flags.append("mock_gps_signal")
                verification_status = "flagged"
            max_acc = float(policy.get("max_gps_accuracy_m", 150))
            if accuracy_m is not None and accuracy_m > max_acc:
                risk_flags.append(f"low_gps_accuracy_{int(accuracy_m)}m")
                verification_status = "flagged"

        # Geofence validation across approved campus locations (supports assigned campus restriction)
        distance_m = None
        workplace = None
        if require_geo and source in ("mobile", "web", "offline_sync") and method == "geofence" and lat is not None and lng is not None:
            fences = await db.geofences.find({"org_id": oid, "active": True}, NO_ID).to_list(200)
            offices = await db.offices.find({"org_id": oid, "active": {"$ne": False}}, NO_ID).to_list(200)
            enforce_assigned = bool(policy.get("enforce_assigned_campus", False))
            assigned_office_id = user.get("office_id")

            if enforce_assigned and assigned_office_id:
                assigned_fences = [f for f in fences if f.get("office_id") == assigned_office_id]
                assigned_offices = [o for o in offices if o.get("id") == assigned_office_id]
                if assigned_fences or assigned_offices:
                    fences = assigned_fences
                    offices = assigned_offices

            campuses: list[dict] = list(fences)
            seen_coords = {(round(f.get("lat", 0), 5), round(f.get("lng", 0), 5)) for f in fences if f.get("lat") is not None}
            for o in offices:
                if o.get("lat") is not None and o.get("lng") is not None:
                    key_c = (round(o["lat"], 5), round(o["lng"], 5))
                    if key_c not in seen_coords:
                        campuses.append({
                            "name": o.get("name", "Campus"),
                            "fence_type": "circle",
                            "lat": o["lat"],
                            "lng": o["lng"],
                            "radius_m": o.get("radius_m", 300),
                        })
            if campuses:
                inside = False
                best_d = None
                nearest_name = "Approved Campus"
                nearest_radius = 300
                for f in campuses:
                    if f.get("fence_type") == "polygon" and len(f.get("polygon") or []) >= 3:
                        if point_in_polygon(lat, lng, f["polygon"]):
                            inside = True
                            distance_m = 0
                            workplace = f.get("name")
                            break
                    elif f.get("lat") is not None and f.get("lng") is not None:
                        d = round(haversine_m(lat, lng, f["lat"], f["lng"]))
                        rad = int(f.get("radius_m", 300))
                        if best_d is None or d < best_d:
                            best_d = d
                            nearest_name = f.get("name") or "Approved Campus"
                            nearest_radius = rad
                        if d <= rad:
                            inside = True
                            distance_m = d
                            workplace = f.get("name") or "Approved Campus"
                            break
                if not inside:
                    distance_m = best_d
                    dist_label = f"{best_d / 1000:.1f} km" if (best_d or 0) >= 1000 else f"{best_d} m"
                    raise HTTPException(
                        400,
                        f"You're {dist_label} from {nearest_name}. Move within {nearest_radius} m or switch to WFH.",
                    )

        if source == "offline_sync":
            risk_flags.append("offline_captured")
            if policy.get("require_offline_approval", True):
                verification_status = "pending_approval"

        shift_snapshot = {
            "id": shift.get("id", "general"),
            "name": shift.get("name", "General Shift"),
            "template_type": shift.get("template_type", "general"),
            "shift_start": shift.get("shift_start", "09:30"),
            "shift_end": shift.get("shift_end", "18:30"),
            "grace_minutes": int(shift.get("grace_minutes", policy.get("grace_minutes", 15))),
            "break_minutes": int(shift.get("break_minutes", policy.get("break_minutes", 60))),
            "is_overnight": win["is_overnight"],
            "timezone": policy.get("timezone", "Asia/Kolkata"),
        }

        if resolved_action == "in":
            sess = {
                "in": effective_utc.isoformat(),
                "out": None,
                "source": source,
                "method": method,
                "device_id": device_id,
                "event_id": event_id,
                "device_event_at": effective_utc.isoformat() if event_time else None,
                "server_received_at": server_now.isoformat(),
                "in_lat": lat,
                "in_lng": lng,
                "accuracy_m": accuracy_m,
                "selfie_path": selfie_path,
                "offline_captured_at": offline_captured_at,
                "notes": notes,
            }
            sessions.append(sess)
            grace = int(shift_snapshot["grace_minutes"])
            is_late = (not leave_info["half_day"] and not leave_info["short_leave"]) and (
                local_now > (win["shift_start_dt"] + timedelta(minutes=grace))
            )
            status = (
                "wfh" if method == "wfh"
                else ("on_duty" if method == "on_duty"
                      else ("half_day" if leave_info["half_day"]
                            else ("late" if is_late else "present")))
            )
            work_h, break_h, ot_h = _compute_metrics(sessions, policy)

            if not rec:
                rec = {
                    "id": new_id(),
                    "org_id": oid,
                    "user_id": user["id"],
                    "date": biz_date,
                    "punch_in": effective_utc.isoformat(),
                    "punch_out": None,
                    "device_event_at": effective_utc.isoformat() if event_time else None,
                    "server_received_at": server_now.isoformat(),
                    "source": source,
                    "device_id": device_id,
                    "event_id": event_id,
                    "mode": "wfh" if method == "wfh" else ("on_duty" if method == "on_duty" else "office"),
                    "method": method,
                    "in_lat": lat,
                    "in_lng": lng,
                    "in_distance_m": distance_m,
                    "workplace": workplace,
                    "verification_status": verification_status,
                    "risk_flags": risk_flags,
                    "sessions": sessions,
                    "status": status,
                    "is_late": is_late,
                    "early_departure": False,
                    "is_holiday_work": bool(holiday_name),
                    "holiday_name": holiday_name,
                    "is_weekly_off_work": is_weekly_off_work,
                    "has_half_day_leave": leave_info["half_day"],
                    "has_short_leave": leave_info["short_leave"],
                    "leave_id": leave_info["leave_id"],
                    "hours": work_h,
                    "break_hours": break_h,
                    "overtime_hours": ot_h,
                    "regularized": False,
                    "shift_snapshot": shift_snapshot,
                    "policy_snapshot": {
                        "min_working_hours": float(policy.get("min_working_hours", 8.0)),
                        "half_day_hours": float(policy.get("half_day_hours", 4.5)),
                        "overtime_after_hours": float(policy.get("overtime_after_hours", 9.0)),
                        "early_departure_grace_min": int(policy.get("early_departure_grace_min", 15)),
                    },
                    "last_punch_at": server_now.isoformat(),
                }
                try:
                    await db.attendance.insert_one(dict(rec))
                except DuplicateKeyError:
                    raise HTTPException(409, "Simultaneous duplicate attendance record detected")
                rec.pop("_id", None)
            else:
                new_punch_in = rec.get("punch_in") or effective_utc.isoformat()
                if rec.get("punch_in") and effective_utc < datetime.fromisoformat(rec["punch_in"].replace("Z", "+00:00")):
                    new_punch_in = effective_utc.isoformat()
                await db.attendance.update_one(
                    {"id": rec["id"], "org_id": oid},
                    {
                        "$set": {
                            "punch_in": new_punch_in,
                            "sessions": sessions,
                            "punch_out": None,
                            "mode": "wfh" if method == "wfh" else ("on_duty" if method == "on_duty" else "office"),
                            "method": method,
                            "status": status,
                            "is_late": is_late,
                            "has_half_day_leave": leave_info["half_day"],
                            "has_short_leave": leave_info["short_leave"],
                            "leave_id": leave_info["leave_id"],
                            "is_holiday_work": bool(holiday_name),
                            "holiday_name": holiday_name,
                            "is_weekly_off_work": is_weekly_off_work,
                            "source": source,
                            "verification_status": verification_status,
                            "risk_flags": list(set((rec.get("risk_flags") or []) + risk_flags)),
                            "hours": work_h,
                            "break_hours": break_h,
                            "overtime_hours": ot_h,
                            "shift_snapshot": shift_snapshot,
                            "last_punch_at": server_now.isoformat(),
                        }
                    },
                )
                rec = await db.attendance.find_one({"id": rec["id"], "org_id": oid}, NO_ID)
        else:
            in_dt = datetime.fromisoformat(sessions[-1]["in"].replace("Z", "+00:00"))
            if in_dt.tzinfo is None:
                in_dt = in_dt.replace(tzinfo=timezone.utc)
            if effective_utc < in_dt:
                sessions[-1]["out"] = sessions[-1]["in"]
                sessions[-1]["in"] = effective_utc.isoformat()
                out_dt = in_dt
                in_dt = effective_utc
                risk_flags.append("out_of_order_event_reconciled")
            else:
                sessions[-1]["out"] = effective_utc.isoformat()
                out_dt = effective_utc
            sessions[-1]["out_source"] = source
            sessions[-1]["out_device_id"] = device_id
            sessions[-1]["out_lat"] = lat
            sessions[-1]["out_lng"] = lng
            sessions[-1]["out_server_received_at"] = server_now.isoformat()

            hist_policy = rec.get("policy_snapshot") or policy
            hist_shift = rec.get("shift_snapshot") or shift_snapshot
            work_h, break_h, ot_h = _compute_metrics(sessions, hist_policy)
            early_grace = int(hist_policy.get("early_departure_grace_min", 15))
            hist_win = compute_shift_window_tz(in_dt.astimezone(tz), hist_shift)
            exempt_early = bool(rec.get("has_half_day_leave") or rec.get("has_short_leave"))
            early_dep = (not exempt_early) and (out_dt.astimezone(tz) < (hist_win["shift_end_dt"] - timedelta(minutes=early_grace)))
            half_day_h = float(hist_policy.get("half_day_hours", 4.5))
            new_status = rec.get("status", "present")
            if rec.get("has_half_day_leave"):
                new_status = "half_day"
            elif work_h > 0 and work_h < half_day_h and new_status in ("present", "late") and not rec.get("has_short_leave"):
                new_status = "half_day"

            await db.attendance.update_one(
                {"id": rec["id"], "org_id": oid},
                {
                    "$set": {
                        "punch_in": min(rec["punch_in"], in_dt.isoformat()),
                        "sessions": sessions,
                        "punch_out": out_dt.isoformat(),
                        "out_lat": lat,
                        "out_lng": lng,
                        "hours": work_h,
                        "break_hours": break_h,
                        "overtime_hours": ot_h,
                        "early_departure": early_dep,
                        "status": new_status,
                        "checkout_source": source,
                        "auto_closed": False,
                        "verification_status": verification_status if verification_status != "verified" else rec.get("verification_status", "verified"),
                        "risk_flags": list(set((rec.get("risk_flags") or []) + risk_flags)),
                        "last_punch_at": server_now.isoformat(),
                    }
                },
            )
            rec = await db.attendance.find_one({"id": rec["id"], "org_id": oid}, NO_ID)

        await record_audit(
            oid,
            user["id"],
            f"attendance_{resolved_action}",
            "attendance",
            rec["id"],
            meta={
                "source": source,
                "method": method,
                "device_id": device_id,
                "verification_status": verification_status,
                "date": rec.get("date"),
                "status": rec.get("status"),
            },
        )
        return {
            "action": resolved_action,
            "record": rec,
            "shift": rec.get("shift_snapshot") or shift_snapshot,
            "distance_m": distance_m,
            "workplace": workplace or rec.get("workplace"),
            "verification_status": rec.get("verification_status"),
            "risk_flags": rec.get("risk_flags") or [],
        }


async def process_missed_checkouts(
    *,
    org_id: Optional[str] = None,
    dry_run: bool = False,
    actor_id: str = "system_scheduler",
) -> dict:
    """
    Idempotent, overnight-shift-safe missed checkout processor (Stage 4B.1 Step 4).

    Policies supported per organisation (`attendance_policy.missed_checkout_action`):
    - "flag_for_review" (DEFAULT): flags record for HR review; never fabricates punch_out or deducts salary.
    - "auto_close_shift_end": explicitly closes at shift_end_dt with auto_closed=True & checkout_source="system_auto_close".
    - "mark_half_day": explicitly marks status="half_day" with auto_adjusted=True & verification_status="needs_hr_review".
    """
    server_now = now_utc()
    query: dict[str, Any] = {
        "punch_out": None,
        "punch_in": {"$ne": None},
        "missed_checkout_processed_at": None,
    }
    if org_id:
        query["org_id"] = org_id

    open_recs = await db.attendance.find(query, NO_ID).to_list(2000)
    org_cache: dict[str, dict] = {}
    summary = {
        "scanned": len(open_recs),
        "processed": 0,
        "skipped_active_shift": 0,
        "actions": {"flag_for_review": 0, "auto_close_shift_end": 0, "mark_half_day": 0},
        "dry_run": dry_run,
        "record_ids": [],
    }

    for rec in open_recs:
        oid = rec.get("org_id")
        if not oid:
            continue
        if oid not in org_cache:
            _, _, _, pol = await get_org_attendance_bundle(oid)
            org_cache[oid] = pol
        pol = org_cache[oid]
        tz = get_org_tz(pol.get("timezone"))
        grace_min = int(pol.get("missed_checkout_grace_minutes", 120))

        try:
            pin_dt = datetime.fromisoformat(rec["punch_in"].replace("Z", "+00:00"))
            if pin_dt.tzinfo is None:
                pin_dt = pin_dt.replace(tzinfo=timezone.utc)
        except Exception:
            continue

        shift = rec.get("shift_snapshot") or {"shift_start": pol.get("shift_start", "09:30"), "shift_end": pol.get("shift_end", "18:30")}
        win = compute_shift_window_tz(pin_dt.astimezone(tz), shift)
        cutoff_utc = win["shift_end_dt"].astimezone(timezone.utc) + timedelta(minutes=grace_min)

        # Protect active day & overnight shifts
        if server_now < cutoff_utc:
            summary["skipped_active_shift"] += 1
            continue

        action = str(pol.get("missed_checkout_action") or "flag_for_review").strip().lower()
        if action not in ("flag_for_review", "auto_close_shift_end", "mark_half_day"):
            action = "flag_for_review"

        update_fields: dict[str, Any] = {
            "missed_checkout": True,
            "missed_checkout_action_applied": action,
            "missed_checkout_processed_at": server_now.isoformat(),
        }
        risk_flags = list(set((rec.get("risk_flags") or []) + ["missed_checkout"]))
        update_fields["risk_flags"] = risk_flags

        if action == "flag_for_review":
            update_fields["verification_status"] = "needs_hr_review"
            update_fields["auto_closed"] = False
            update_fields["auto_adjusted"] = False
        elif action == "auto_close_shift_end":
            close_utc = win["shift_end_dt"].astimezone(timezone.utc)
            if close_utc <= pin_dt:
                close_utc = pin_dt + timedelta(hours=1)
            sessions = list(rec.get("sessions") or [])
            if sessions and not sessions[-1].get("out"):
                sessions[-1]["out"] = close_utc.isoformat()
                sessions[-1]["out_source"] = "system_auto_close"
            else:
                sessions = [{"in": rec["punch_in"], "out": close_utc.isoformat(), "out_source": "system_auto_close"}]
            work_h, break_h, ot_h = _compute_metrics(sessions, rec.get("policy_snapshot") or pol)
            update_fields.update({
                "punch_out": close_utc.isoformat(),
                "sessions": sessions,
                "hours": work_h,
                "break_hours": break_h,
                "overtime_hours": ot_h,
                "auto_closed": True,
                "auto_adjusted": True,
                "checkout_source": "system_auto_close",
                "verification_status": "auto_closed_review",
            })
        elif action == "mark_half_day":
            update_fields.update({
                "status": "half_day",
                "auto_closed": False,
                "auto_adjusted": True,
                "verification_status": "needs_hr_review",
            })

        if not dry_run:
            # Atomic idempotency guard: only update if still unprocessed & punch_out is still None
            res = await db.attendance.update_one(
                {
                    "id": rec["id"],
                    "org_id": oid,
                    "punch_out": None,
                    "missed_checkout_processed_at": None,
                },
                {"$set": update_fields},
            )
            if res.modified_count == 0:
                continue
            await record_audit(
                oid,
                actor_id,
                f"missed_checkout_{action}",
                "attendance",
                rec["id"],
                before={"punch_out": None, "status": rec.get("status")},
                after={"missed_checkout": True, "action": action, "auto_closed": update_fields.get("auto_closed", False)},
            )

        summary["processed"] += 1
        summary["actions"][action] += 1
        summary["record_ids"].append(rec["id"])

    return summary
