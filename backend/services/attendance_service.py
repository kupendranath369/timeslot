"""
Unified Attendance Service (Stage 3 — Parts B, C, E, F, I).

All mobile, web, offline, and hardware biometric attendance events route through
this service for:
- Backend-enforced attendance channel & method configuration
- Organisation timezone-aware shift window & business-date calculations
- Employee-specific & department-wise shift/roster resolution
- Historical shift/policy snapshot preservation
- Atomic duplicate & replay protection
- Audit logging
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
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
    "missed_checkout_action": "flag_for_review",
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


def get_org_tz(tz_name: Optional[str]) -> timezone | ZoneInfo:
    name = (tz_name or "Asia/Kolkata").strip()
    try:
        return ZoneInfo(name)
    except Exception:
        return _FALLBACK_OFFSETS.get(name, IST)


async def get_org_attendance_bundle(oid: str, office_id: Optional[str] = None) -> tuple[dict, dict, dict, dict]:
    """Returns (org, attendance_config, attendance_methods, attendance_policy)."""
    org = await db.organisations.find_one({"id": oid}, NO_ID) or {"id": oid, "name": "Clock-iN", "timezone": "Asia/Kolkata"}
    cfg = {**DEFAULT_ATTENDANCE_CONFIG, **(org.get("attendance_config") or {})}
    methods = {**DEFAULT_ATTENDANCE_METHODS, **(org.get("attendance_methods") or {})}
    policy = {**DEFAULT_EXTENDED_POLICY, **(org.get("attendance_policy") or {})}
    if org.get("timezone"):
        policy["timezone"] = org["timezone"]
    # Apply campus-specific override if configured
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
    """
    Backend enforcement of organisation attendance configuration (Part B).
    Prevents bypassing frontend restrictions via direct API calls.
    """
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

    # Also honour legacy granular method switches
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
    # 1. Employee-specific roster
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

    # 2. Department-wise roster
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

    # 3. Direct user shift_id
    if user.get("shift_id"):
        s = await db.shifts.find_one({"org_id": oid, "id": user["shift_id"]}, NO_ID)
        if s:
            return s

    # 4. Org default shift
    s = await db.shifts.find_one({"org_id": oid, "is_default": True}, NO_ID)
    if s:
        return s

    # 5. Legacy org shift setting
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


async def _find_open_record(oid: str, user_id: str, business_date: str) -> Optional[dict]:
    rec = await db.attendance.find_one(
        {"org_id": oid, "user_id": user_id, "punch_out": None, "punch_in": {"$ne": None}},
        NO_ID,
        sort=[("date", -1)],
    )
    if rec:
        return rec
    return await db.attendance.find_one({"org_id": oid, "user_id": user_id, "date": business_date}, NO_ID)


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
) -> dict:
    """
    Unified atomic attendance punch handler for mobile, web, offline, manual import, and biometric hardware.
    """
    org, cfg, methods, policy = await get_org_attendance_bundle(oid, user.get("office_id"))
    enforce_attendance_channel(cfg, methods, source, method)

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

    # For delayed/historical events targeting a specific past business date, look up that exact date first
    if event_time and biz_date != server_now.astimezone(tz).date().isoformat():
        rec = await db.attendance.find_one({"org_id": oid, "user_id": user["id"], "date": biz_date}, NO_ID)
    else:
        rec = await _find_open_record(oid, user["id"], biz_date)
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

    risk_flags: list[str] = []
    verification_status = "verified"

    # GPS & accuracy checks for mobile/web GPS/geofence
    if source in ("mobile", "web", "offline_sync") and method in ("gps", "geofence"):
        if lat is None or lng is None:
            raise HTTPException(400, "GPS coordinates are required for this attendance method")
        if not (-90 <= lat <= 90 and -180 <= lng <= 180):
            raise HTTPException(400, "Invalid GPS coordinates")
        if is_mocked:
            risk_flags.append("mock_gps_signal")
            verification_status = "flagged"
        max_acc = float(policy.get("max_gps_accuracy_m", 150))
        if accuracy_m is not None and accuracy_m > max_acc:
            risk_flags.append(f"low_gps_accuracy_{int(accuracy_m)}m")
            verification_status = "flagged"

    # Geofence validation across all approved campus locations (db.geofences + db.offices)
    distance_m = None
    workplace = None
    if source in ("mobile", "web", "offline_sync") and method == "geofence" and lat is not None and lng is not None:
        fences = await db.geofences.find({"org_id": oid, "active": True}, NO_ID).to_list(200)
        offices = await db.offices.find({"org_id": oid, "active": {"$ne": False}}, NO_ID).to_list(200)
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
                raise HTTPException(
                    403,
                    f"Outside approved campus location: {best_d}m from {nearest_name} (allowed radius: {nearest_radius}m)",
                )

    # Offline reconciliation: never silently accept unverified offline punches as final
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
        is_late = local_now > (win["shift_start_dt"] + timedelta(minutes=grace))
        status = "wfh" if method == "wfh" else ("on_duty" if method == "on_duty" else ("late" if is_late else "present"))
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
            # Handle out-of-order delayed check-in arriving after an already-recorded punch
            new_punch_in = rec.get("punch_in")
            if new_punch_in and effective_utc < datetime.fromisoformat(new_punch_in):
                new_punch_in = effective_utc.isoformat()
            await db.attendance.update_one(
                {"id": rec["id"], "org_id": oid},
                {
                    "$set": {
                        "punch_in": new_punch_in,
                        "sessions": sessions,
                        "punch_out": None,
                        "source": source,
                        "verification_status": verification_status,
                        "risk_flags": list(set((rec.get("risk_flags") or []) + risk_flags)),
                        "hours": work_h,
                        "break_hours": break_h,
                        "overtime_hours": ot_h,
                        "last_punch_at": server_now.isoformat(),
                    }
                },
            )
            rec = await db.attendance.find_one({"id": rec["id"], "org_id": oid}, NO_ID)
    else:
        # Handle out-of-order event where checkout timestamp precedes stored check-in timestamp
        in_dt = datetime.fromisoformat(sessions[-1]["in"])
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
        # Preserve historical policy/shift snapshot on checkout!
        hist_policy = rec.get("policy_snapshot") or policy
        hist_shift = rec.get("shift_snapshot") or shift_snapshot
        work_h, break_h, ot_h = _compute_metrics(sessions, hist_policy)
        early_grace = int(hist_policy.get("early_departure_grace_min", 15))
        hist_win = compute_shift_window_tz(in_dt.astimezone(tz), hist_shift)
        early_dep = out_dt.astimezone(tz) < (hist_win["shift_end_dt"] - timedelta(minutes=early_grace))
        half_day_h = float(hist_policy.get("half_day_hours", 4.5))
        new_status = rec.get("status", "present")
        if work_h > 0 and work_h < half_day_h and new_status == "present":
            new_status = "half_day"

        await db.attendance.update_one(
            {"id": rec["id"], "org_id": oid},
            {
                "$set": {
                    "punch_in": min(rec["punch_in"], in_dt.isoformat()),
                    "sessions": sessions,
                    "punch_out": out_dt.isoformat(),
                    "hours": work_h,
                    "break_hours": break_h,
                    "overtime_hours": ot_h,
                    "early_departure": early_dep,
                    "status": new_status,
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
        meta={"source": source, "method": method, "device_id": device_id, "verification_status": verification_status},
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
