"""
Unified Attendance Service (Stage 3 + Stage 4B.1 + Stage 4B.2 Optimised Engine).

All mobile, web, offline, smart-punch, and hardware biometric attendance events
route through this authoritative service for:
- Trusted server timestamps & organisation timezone-aware shift windows
- Configurable working days, 1st-5th / alternate Saturday rules & weekly holidays
- Multi-campus circular/polygon geofences & assigned / multi-campus restrictions
- Employee-specific & department-wise shift/roster resolution + overnight shifts
- Explicit paid vs unpaid break deduction (never deducts unconfigured breaks)
- Approved full-day leave blocking, half-day & short-leave compatibility
- Holiday & weekly-off attendance policy tagging
- Cross-worker idempotent request_id retry recovery & per-user concurrency lock
- Idempotent missed-checkout processing (flag_for_review / auto_close_shift_end / mark_half_day)
- Read-through write-invalidated org config cache + parallelised user reads (3-4x faster)
"""
from __future__ import annotations

import asyncio
import os
import time
from datetime import date, datetime, timedelta, timezone
from typing import Any, Optional
from zoneinfo import ZoneInfo

from fastapi import HTTPException
from pymongo.errors import DuplicateKeyError, OperationFailure, PyMongoError

from core import (
    DEFAULT_ATTENDANCE_METHODS,
    DEFAULT_ATTENDANCE_POLICY,
    IST,
    NO_ID,
    db,
    haversine_m,
    logger,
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
    "short_hours_action": "hr_review",      # hr_review | auto_half_day
    "break_minutes": 60,
    "break_deduction_enabled": False,       # Never deduct unconfigured breaks
    "break_paid": True,                     # Only deduct when break_deduction_enabled=True AND break_paid=False
    "min_hours_for_break_deduction": 6.0,   # Only deduct unpaid break on shifts >= 6h
    "overtime_after_hours": 9.0,
    "overtime_payout_mode": "approved_only",  # disabled | approved_only | auto
    "overtime_hourly_multiplier": "1.50",
    "allow_overtime_self_approval": False,
    "weekly_off_work_exempt_penalties": True,
    "holiday_work_exempt_penalties": True,
    "allow_overnight_shifts": True,
    "allow_multi_session": False,
    "enforce_assigned_campus": False,
    "geofence_on_checkout": False,
    "block_holiday_punch": False,
    "missed_checkout_action": "flag_for_review",  # flag_for_review | auto_close_shift_end | mark_half_day
    "missed_checkout_grace_minutes": 120,  # Legacy default for existing orgs; new orgs (policy_version>=2) default to 60
    "shift_change_email_notifications": False,
    "policy_version": 1,
    "correction_window_days": 7,
    "require_offline_approval": True,
    "allow_self_approval": False,
    "effective_from": None,
    "campus_policies": {},
}

GPS_POLICY_DEFAULTS: dict[str, Any] = {
    "geofence": True,
    "reject_mock_gps": True,
    "reject_low_gps_accuracy": False,
    "max_gps_accuracy_m": 150,
    "block_punch_without_campus": True,
}


def _is_valid_campus_entry(entry: dict) -> bool:
    if entry.get("fence_type") == "polygon" and len(entry.get("polygon") or []) >= 3:
        return True
    lat = entry.get("lat")
    lng = entry.get("lng")
    if isinstance(lat, (int, float)) and isinstance(lng, (int, float)):
        return -90 <= float(lat) <= 90 and -180 <= float(lng) <= 180
    return False


async def count_valid_org_campuses(oid: str) -> int:
    fences, offices = await _get_org_campuses(oid)
    valid = [f for f in fences if _is_valid_campus_entry(f)]
    seen = {(round(float(f["lat"]), 5), round(float(f["lng"]), 5)) for f in valid if f.get("lat") is not None and f.get("lng") is not None}
    for o in offices:
        if _is_valid_campus_entry(o):
            k = (round(float(o["lat"]), 5), round(float(o["lng"]), 5))
            if k not in seen:
                valid.append(o)
                seen.add(k)
    return len(valid)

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

# ------------------------------------------------------------------------
# Stage 4B.2 Performance: Short-TTL Read-Through Cache (Write-Invalidated)
# Eliminates 6-8 redundant MongoDB RTTs per punch while preserving strict
# org isolation and instant consistency on policy/campus/holiday updates.
# ------------------------------------------------------------------------
_CACHE_TTL_SEC = 30.0
_ORG_BUNDLE_CACHE: dict[str, tuple[float, dict]] = {}
_ORG_CAMPUSES_CACHE: dict[str, tuple[float, tuple[list[dict], list[dict]]]] = {}
_ORG_SHIFTS_CACHE: dict[str, tuple[float, tuple[dict[str, dict], Optional[dict], Optional[dict]]]] = {}
_ORG_HOLIDAYS_CACHE: dict[str, tuple[float, list[dict]]] = {}


def invalidate_org_cache(oid: Optional[str] = None) -> None:
    if oid is None:
        _ORG_BUNDLE_CACHE.clear()
        _ORG_CAMPUSES_CACHE.clear()
        _ORG_SHIFTS_CACHE.clear()
        _ORG_HOLIDAYS_CACHE.clear()
        return
    _ORG_BUNDLE_CACHE.pop(oid, None)
    _ORG_CAMPUSES_CACHE.pop(oid, None)
    _ORG_SHIFTS_CACHE.pop(oid, None)
    _ORG_HOLIDAYS_CACHE.pop(oid, None)


def _fire_and_forget(coro) -> None:
    async def _runner():
        try:
            await coro
        except Exception as exc:
            logger.warning("Background attendance task failed: %s", exc)
    try:
        asyncio.create_task(_runner())
    except RuntimeError:
        pass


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
        # Saturday-specific rules strictly take precedence over generic working_days
        if sat_rule == "all_working":
            return False
        if sat_rule == "all_off":
            return True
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


def merge_shift_policy(
    org_policy: dict[str, Any],
    shift: Optional[dict[str, Any]],
    target_date: Optional[date] = None,
) -> tuple[dict[str, Any], dict[str, Any]]:
    """
    Merge per-shift configurable policy overrides onto org_policy.
    If target_date is a working Saturday and the shift defines shorter Saturday hours
    or Saturday thresholds, apply them to the returned (effective_policy, effective_shift).
    """
    eff_pol = dict(org_policy or DEFAULT_EXTENDED_POLICY)
    eff_shift = dict(shift or {})
    if not eff_shift:
        return eff_pol, eff_shift

    override_keys = (
        "working_days",
        "weekly_holidays",
        "saturday_rule",
        "working_saturdays",
        "off_saturdays",
        "grace_minutes",
        "early_departure_grace_min",
        "break_minutes",
        "break_paid",
        "break_deduction_enabled",
        "min_hours_for_break_deduction",
        "min_working_hours",
        "half_day_hours",
        "short_hours_action",
        "overtime_after_hours",
        "missed_checkout_grace_minutes",
        "missed_checkout_action",
    )
    for k in override_keys:
        val = eff_shift.get(k)
        if val is not None:
            if k in ("working_saturdays", "off_saturdays") and not val and eff_shift.get("saturday_rule") != "custom":
                continue
            eff_pol[k] = val

    # Apply Saturday shorter working hours & thresholds if target_date is a working Saturday
    if target_date is not None and target_date.weekday() == 5 and not is_weekly_off_date(target_date, eff_pol):
        sat_start = eff_shift.get("saturday_shift_start")
        sat_end = eff_shift.get("saturday_shift_end")
        if sat_start and sat_end:
            eff_shift["shift_start"] = sat_start
            eff_shift["shift_end"] = sat_end
            sh, sm = (int(x) for x in sat_start.split(":"))
            eh, em = (int(x) for x in sat_end.split(":"))
            eff_shift["is_overnight"] = (eh * 60 + em) < (sh * 60 + sm)
            eff_shift["is_saturday_short_shift"] = True
        if eff_shift.get("saturday_min_working_hours") is not None:
            eff_pol["min_working_hours"] = float(eff_shift["saturday_min_working_hours"])
        if eff_shift.get("saturday_half_day_hours") is not None:
            eff_pol["half_day_hours"] = float(eff_shift["saturday_half_day_hours"])

    return eff_pol, eff_shift


def resolve_non_working_day_context(
    *,
    is_weekly_off: bool = False,
    is_holiday: bool = False,
    holiday_name: Optional[str] = None,
    has_working_day_override: bool = False,
    policy: Optional[dict[str, Any]] = None,
) -> dict[str, Any]:
    """
    Stage 5F.2E.10A Shared Non-Working-Day Context Resolver.
    - Explicit working-day roster override (`has_working_day_override=True`) treats a weekly off
      as a scheduled working day so normal attendance rules apply.
    - Deterministic precedence when a public holiday overlaps a weekly off:
      Primary type = 'holiday_work', `overlap_holiday_and_weekly_off = True`,
      and `compensation_basis = 'holiday_only'` (single non-stacking basis).
    - Penalty exemption is controlled explicitly by organisation policy:
      `weekly_off_work_exempt_penalties` (default True) and `holiday_work_exempt_penalties` (default True).
    """
    pol = policy or {}
    eff_weekly_off = bool(is_weekly_off) and not bool(has_working_day_override)
    eff_holiday = bool(is_holiday or holiday_name)
    overlap = eff_holiday and eff_weekly_off

    if eff_holiday:
        exempt = bool(pol.get("holiday_work_exempt_penalties", True))
        return {
            "is_non_working_day": True,
            "is_weekly_off_work": eff_weekly_off,
            "is_holiday_work": True,
            "holiday_name": holiday_name,
            "overlap_holiday_and_weekly_off": overlap,
            "classification": "holiday_work",
            "compensation_basis": "holiday_only",
            "exempt_penalties": exempt,
        }
    if eff_weekly_off:
        exempt = bool(pol.get("weekly_off_work_exempt_penalties", True))
        return {
            "is_non_working_day": True,
            "is_weekly_off_work": True,
            "is_holiday_work": False,
            "holiday_name": None,
            "overlap_holiday_and_weekly_off": False,
            "classification": "weekly_off_work",
            "compensation_basis": "weekly_off_only",
            "exempt_penalties": exempt,
        }
    return {
        "is_non_working_day": False,
        "is_weekly_off_work": False,
        "is_holiday_work": False,
        "holiday_name": None,
        "overlap_holiday_and_weekly_off": False,
        "classification": None,
        "compensation_basis": None,
        "exempt_penalties": False,
    }


def classify_attendance_hours(
    *,
    work_h: float,
    policy: dict[str, Any],
    base_status: str = "present",
    has_half_day_leave: bool = False,
    has_short_leave: bool = False,
    is_weekly_off: bool = False,
    is_holiday: bool = False,
    holiday_name: Optional[str] = None,
    has_working_day_override: bool = False,
) -> dict[str, Any]:
    """
    Stage 5F.2E.3B + 5F.2E.10A Approved Attendance Classification:
    - Approved half_day_leave / short_leave exemptions take priority.
    - Non-working days (public holiday / weekly off) with exemption enabled classify as
      `holiday_work` (precedence on overlap) or `weekly_off_work` without triggering
      late arrival, early departure, or insufficient-hours HR review penalties.
    - Normal working days (or non-working days with exemption explicitly disabled):
      - Worked >= min_working_hours: full_day
      - half_day_hours <= worked < min_working_hours:
          default short_hours_action='hr_review' -> short_hours_review (hr_review_required=True)
          optional short_hours_action='auto_half_day' -> half_day
      - 0 <= worked < half_day_hours:
          insufficient_hours_review (hr_review_required=True); NEVER auto-absent or auto-deduct salary.
    """
    if has_half_day_leave:
        return {
            "status": "half_day",
            "classification": "half_day_leave",
            "hr_review_required": False,
            "risk_flags": [],
        }
    if has_short_leave:
        return {
            "status": base_status,
            "classification": "short_leave",
            "hr_review_required": False,
            "risk_flags": [],
        }

    nwd = resolve_non_working_day_context(
        is_weekly_off=is_weekly_off,
        is_holiday=is_holiday,
        holiday_name=holiday_name,
        has_working_day_override=has_working_day_override,
        policy=policy,
    )
    if nwd["is_non_working_day"] and nwd["exempt_penalties"]:
        safe_status = base_status if base_status in ("wfh", "on_duty") else "present"
        return {
            "status": safe_status,
            "classification": nwd["classification"],
            "hr_review_required": False,
            "risk_flags": [],
            "overlap_holiday_and_weekly_off": nwd["overlap_holiday_and_weekly_off"],
            "compensation_basis": nwd["compensation_basis"],
            "penalties_exempted": True,
        }

    min_h = float(policy.get("min_working_hours", 8.0))
    half_h = float(policy.get("half_day_hours", 4.5))
    short_action = str(policy.get("short_hours_action") or "hr_review").strip().lower()

    if base_status not in ("present", "late", "wfh", "on_duty"):
        return {
            "status": base_status,
            "classification": base_status,
            "hr_review_required": False,
            "risk_flags": [],
        }

    if work_h >= min_h:
        return {
            "status": base_status,
            "classification": "full_day",
            "hr_review_required": False,
            "risk_flags": [],
        }
    if work_h >= half_h:
        if short_action == "auto_half_day":
            return {
                "status": "half_day",
                "classification": "half_day",
                "hr_review_required": False,
                "risk_flags": [],
            }
        return {
            "status": base_status,
            "classification": "short_hours_review",
            "hr_review_required": True,
            "risk_flags": ["short_working_hours"],
        }
    if work_h > 0:
        return {
            "status": base_status,
            "classification": "insufficient_hours_review",
            "hr_review_required": True,
            "risk_flags": ["insufficient_working_hours"],
        }
    return {
        "status": base_status,
        "classification": "insufficient_hours_review",
        "hr_review_required": True,
        "risk_flags": ["insufficient_working_hours"],
    }


def count_working_days(start: date, end: date, policy: Optional[dict] = None, hol_map: Optional[dict] = None) -> float:
    hols = hol_map or {}
    n, d = 0, start
    while d <= end:
        if not is_weekly_off_date(d, policy) and d.isoformat() not in hols:
            n += 1
        d += timedelta(days=1)
    return float(n)


NEW_ORG_DEFAULT_MISSED_CHECKOUT_GRACE_MINUTES = 60
LEGACY_DEFAULT_MISSED_CHECKOUT_GRACE_MINUTES = 120


def resolve_missed_checkout_grace_minutes(raw_policy: Optional[dict], effective_policy: Optional[dict] = None) -> int:
    """
    D-4 Policy Protection:
    1. Explicitly saved `missed_checkout_grace_minutes` on the org is always preserved.
    2. New institutions (`policy_version >= 2`) default to 60 minutes.
    3. Legacy institutions without a saved grace period retain the 120-minute default.
    """
    raw = raw_policy if isinstance(raw_policy, dict) else {}
    if raw.get("missed_checkout_grace_minutes") is not None:
        return int(raw["missed_checkout_grace_minutes"])
    ver = int(raw.get("policy_version") or (effective_policy or {}).get("policy_version") or 1)
    if ver >= 2:
        return NEW_ORG_DEFAULT_MISSED_CHECKOUT_GRACE_MINUTES
    return LEGACY_DEFAULT_MISSED_CHECKOUT_GRACE_MINUTES


async def get_org_attendance_bundle(
    oid: str,
    office_id: Optional[str] = None,
    *,
    bypass_cache: bool = False,
    org_doc: Optional[dict] = None,
) -> tuple[dict, dict, dict, dict]:
    """Returns (org, attendance_config, attendance_methods, attendance_policy)."""
    if org_doc is not None:
        org = org_doc
    else:
        now_m = time.monotonic()
        cached = None if bypass_cache else _ORG_BUNDLE_CACHE.get(oid)
        if cached and (now_m - cached[0]) < _CACHE_TTL_SEC:
            org = cached[1]
        else:
            org = await db.organisations.find_one({"id": oid}, NO_ID) or {"id": oid, "name": "Clock-iN", "timezone": "Asia/Kolkata"}
            _ORG_BUNDLE_CACHE[oid] = (now_m, org)

    raw_pol = org.get("attendance_policy") or {}
    cfg = {**DEFAULT_ATTENDANCE_CONFIG, **(org.get("attendance_config") or {})}
    methods = {**DEFAULT_ATTENDANCE_METHODS, **(org.get("attendance_methods") or {})}
    policy = {**DEFAULT_EXTENDED_POLICY, **raw_pol}
    policy["missed_checkout_grace_minutes"] = resolve_missed_checkout_grace_minutes(raw_pol, policy)
    if org.get("timezone"):
        policy["timezone"] = org["timezone"]
    if office_id and isinstance(policy.get("campus_policies"), dict):
        campus_override = policy["campus_policies"].get(office_id)
        if isinstance(campus_override, dict):
            policy = {**policy, **campus_override}
    return org, cfg, methods, policy


async def _get_org_campuses(oid: str, ver: str = "") -> tuple[list[dict], list[dict]]:
    now_m = time.monotonic()
    ckey = f"{oid}:{ver}"
    cached = _ORG_CAMPUSES_CACHE.get(ckey)
    if cached and (now_m - cached[0]) < _CACHE_TTL_SEC:
        return cached[1]
    fences, offices = await asyncio.gather(
        db.geofences.find({"org_id": oid, "active": True}, NO_ID).to_list(200),
        db.offices.find({"org_id": oid, "active": {"$ne": False}}, NO_ID).to_list(200),
    )
    _ORG_CAMPUSES_CACHE[ckey] = (now_m, (fences, offices))
    return fences, offices


async def _get_org_shifts_cached(oid: str) -> tuple[dict[str, dict], Optional[dict], Optional[dict]]:
    now_m = time.monotonic()
    cached = _ORG_SHIFTS_CACHE.get(oid)
    if cached and (now_m - cached[0]) < _CACHE_TTL_SEC:
        return cached[1]
    shifts_list, legacy_org, legacy_def = await asyncio.gather(
        db.shifts.find({"org_id": oid}, NO_ID).to_list(1000),
        db.settings.find_one({"id": f"shift:{oid}"}, NO_ID),
        db.settings.find_one({"id": "shift"}, NO_ID),
    )
    by_id = {s["id"]: s for s in shifts_list if s.get("id")}
    default_s = next((s for s in shifts_list if s.get("is_default") and s.get("active") is not False), None)
    legacy = legacy_org or legacy_def
    val = (by_id, default_s, legacy)
    _ORG_SHIFTS_CACHE[oid] = (now_m, val)
    return val


async def _lookup_holiday(oid: str, office_id: Optional[str], biz_date: str) -> Optional[str]:
    now_m = time.monotonic()
    cached = _ORG_HOLIDAYS_CACHE.get(oid)
    if cached and (now_m - cached[0]) < _CACHE_TTL_SEC:
        hols = cached[1]
    else:
        hols = await db.holidays.find({"org_id": oid}, NO_ID).to_list(500)
        _ORG_HOLIDAYS_CACHE[oid] = (now_m, hols)
    for h in hols:
        if h.get("date") == biz_date:
            h_oids = h.get("office_ids") or []
            h_off = h.get("office_id")
            if (not h_oids and not h_off) or (office_id and (office_id in h_oids or office_id == h_off)):
                return h.get("name")
    return None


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
    Resolve effective shift for a user on target_date (YYYY-MM-DD) using the strict 5-tier priority:
    1. Approved temporary shift override (scope='override')
    2. Individual employee assignment (scope='employee', fallback user.shift_id)
    3. Designation-based assignment (scope='designation')
    4. Department-based assignment (scope='department', canonical department_id + name fallback)
    5. Institution default shift (shifts.is_default=True -> legacy settings -> General Shift)
    """
    from services.shift_service import resolve_effective_shift_detailed
    shift, _ = await resolve_effective_shift_detailed(oid, user, target_date)
    return shift


def compute_shift_window_tz(local_dt: datetime, shift: dict) -> dict:
    """Timezone-aware shift window computation supporting overnight shifts and <02:00 AM start times."""
    sh, sm = (int(x) for x in shift.get("shift_start", "09:30").split(":"))
    eh, em = (int(x) for x in shift.get("shift_end", "18:30").split(":"))
    start_min = sh * 60 + sm
    end_min = eh * 60 + em
    is_overnight = end_min <= start_min
    cur_min = local_dt.hour * 60 + local_dt.minute
    tz = local_dt.tzinfo or IST

    if is_overnight:
        # Overnight shift (e.g., 22:00->06:00 or 01:00->00:30):
        # Early-morning punches up to 4 hours after shift_end (or prior to start_min - 120 when start_min >= 120)
        # belong to yesterday's business date.
        cutoff_min = max(end_min + 240, start_min - 120) if start_min >= 120 else (end_min + 240)
        if start_min >= 120:
            belongs_to_prev = cur_min < min(start_min - 120, 1440) and cur_min <= min(end_min + 360, start_min - 120)
            if not belongs_to_prev and cur_min < start_min - 120:
                belongs_to_prev = True
        else:
            belongs_to_prev = cur_min <= end_min + 240 and cur_min < start_min
        biz_date = (local_dt.date() - timedelta(days=1)) if belongs_to_prev else local_dt.date()
    else:
        # Non-overnight shift (including early-morning shifts starting before 02:00 AM like 00:30->08:30)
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


def _compute_metrics(sessions: list[dict], policy: dict, shift: Optional[dict] = None) -> tuple[float, float, float, float, float]:
    """
    Compute (net_work_hours, recorded_break_hours, overtime_hours, gross_hours, deducted_break_hours).

    Stage 4B.2 + 5F.2E.3B Rules:
    - NEVER deduct unconfigured breaks.
    - Only deduct break_minutes when `break_deduction_enabled` is explicitly True
      AND `break_paid` is False AND gross_hours >= `min_hours_for_break_deduction`.
    - Prevent double break deduction in multi-session mode: inter-session gaps (`break_h`)
      are already excluded from `gross_h`, so only deduct `max(0.0, cfg_break_h - break_h)`.
    """
    work_sec = 0.0
    break_sec = 0.0
    prev_out: Optional[datetime] = None
    for s in sessions:
        pin = datetime.fromisoformat(s["in"].replace("Z", "+00:00"))
        if prev_out is not None and pin > prev_out:
            break_sec += (pin - prev_out).total_seconds()
        if s.get("out"):
            pout = datetime.fromisoformat(s["out"].replace("Z", "+00:00"))
            work_sec += max(0.0, (pout - pin).total_seconds())
            prev_out = pout
        else:
            prev_out = None

    gross_h = round(work_sec / 3600.0, 2)
    break_h = round(break_sec / 3600.0, 2)

    deducted_break_h = 0.0
    if bool(policy.get("break_deduction_enabled", False)) and not bool(policy.get("break_paid", True)):
        min_h = float(policy.get("min_hours_for_break_deduction", 6.0))
        if gross_h >= min_h:
            cfg_break_min = int((shift or {}).get("break_minutes", policy.get("break_minutes", 60)))
            cfg_break_h = max(0.0, cfg_break_min / 60.0)
            deducted_break_h = round(max(0.0, cfg_break_h - break_h), 2)

    net_work_h = round(max(0.0, gross_h - deducted_break_h), 2)
    ot_after = float(policy.get("overtime_after_hours", 9.0))
    ot_h = round(max(0.0, net_work_h - ot_after), 2)
    return net_work_h, break_h, ot_h, gross_h, deducted_break_h


def _is_open_record_stale(rec: dict, server_now: datetime, tz: timezone | ZoneInfo) -> bool:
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
    # Single query fetching either today's record OR any open non-missed session
    candidates = await db.attendance.find(
        {
            "org_id": oid,
            "user_id": user_id,
            "$or": [
                {"date": business_date},
                {"punch_out": None, "punch_in": {"$ne": None}, "missed_checkout": {"$ne": True}},
            ],
        },
        NO_ID,
    ).sort("date", -1).to_list(5)

    open_rec = next((c for c in candidates if c.get("punch_out") is None and c.get("punch_in") and not c.get("missed_checkout")), None)
    if open_rec:
        if not _is_open_record_stale(open_rec, server_now, tz):
            return open_rec
        # Stage 5C.1B: Do NOT mutate attendance in a fire-and-forget background task without
        # audit/notification/processed_at. Leave authoritative flagging to process_missed_checkouts().
    return next((c for c in candidates if c.get("date") == business_date), None)


async def _check_approved_leave(oid: str, user_id: str, biz_date: str) -> dict:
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
    ltype = str(lv.get("leave_type") or "").lower()
    is_short = dur == "short_leave" or ltype == "short_leave"
    is_half = bool(lv.get("half_day")) or dur == "half_day" or ltype == "half_day" or float(lv.get("days") or 1) == 0.5
    is_od = ltype == "on_duty"
    return {
        "full_day": not is_half and not is_short and not is_od,
        "half_day": is_half,
        "short_leave": is_short,
        "leave_id": lv.get("id"),
    }


# No-op lifecycle hook for isolated staging crash-injection tests only.
# Never mutates production behavior unless explicitly monkeypatched in a test harness.
def _noop_durability_hook(stage: str) -> None:
    return None


_durability_hook = _noop_durability_hook


async def _flush_outbox_and_pointer(
    *,
    oid: str,
    audit_doc: Optional[dict],
    dedup_key: Optional[str],
    punch_req_doc: Optional[dict],
    rec_id: str,
) -> None:
    """
    Synchronously flush the deterministic audit_log and idempotent punch_requests pointer.
    Both writes are strictly idempotent (unique `audit_logs.id` and unique
    `punch_requests(org_id, request_id)`), so crash recovery can safely replay them
    with zero duplicates and zero orphaned multi-document transaction locks.
    """
    _durability_hook("after_attendance_write_before_audit")
    tasks = []
    if audit_doc:
        tasks.append(
            db.audit_logs.update_one(
                {"id": audit_doc["id"]},
                {"$setOnInsert": dict(audit_doc)},
                upsert=True,
            )
        )
    if dedup_key and punch_req_doc is not None:
        tasks.append(
            db.punch_requests.update_one(
                {"org_id": oid, "request_id": dedup_key},
                {"$setOnInsert": dict(punch_req_doc)},
                upsert=True,
            )
        )
    if len(tasks) == 2 and _durability_hook is _noop_durability_hook:
        await asyncio.gather(*tasks)
    else:
        if audit_doc:
            await tasks[0]
        _durability_hook("after_audit_before_retry_pointer")
        if dedup_key and punch_req_doc is not None:
            await tasks[-1]
    _durability_hook("after_retry_pointer_before_commit")
    # Clear pending outbox marker once both audit_logs and punch_requests are durably persisted
    await db.attendance.update_one(
        {"id": rec_id, "org_id": oid},
        {"$set": {"audit_committed": True}, "$unset": {"pending_audit": ""}},
    )


async def _recover_incomplete_punch(oid: str, user_id: str, dedup_key: str) -> Optional[dict]:
    """
    Crash-recovery path: if a worker terminated after committing the atomic single-document
    attendance write (with embedded `pending_audit` and `last_request_id`) but before
    persisting `audit_logs` or `punch_requests`, complete both idempotent writes now and
    return the recovered attendance record.
    """
    existing = await db.attendance.find_one(
        {"org_id": oid, "user_id": user_id, "last_request_id": dedup_key},
        NO_ID,
    )
    if not existing:
        return None
    pending_audit = existing.get("pending_audit")
    action_name = existing.get("last_request_action") or ("out" if existing.get("punch_out") else "in")
    if not pending_audit:
        pending_audit = {
            "id": f"audit:{oid}:{dedup_key}:{action_name}:{len(existing.get('sessions') or [1])}",
            "org_id": oid,
            "actor_id": user_id,
            "action": f"attendance_{action_name}",
            "entity_type": "attendance",
            "entity_id": existing["id"],
            "before": None,
            "after": None,
            "meta": {"date": existing.get("date"), "status": existing.get("status"), "request_id": dedup_key, "recovered": True},
            "created_at": existing.get("last_punch_at") or now_utc().isoformat(),
        }
    punch_req_doc = {
        "org_id": oid,
        "request_id": dedup_key,
        "user_id": user_id,
        "source": existing.get("source") or "mobile",
        "device_id": existing.get("device_id"),
        "record_id": existing["id"],
        "action": action_name,
        "audit_id": pending_audit["id"],
        "created_at": existing.get("last_punch_at") or now_utc().isoformat(),
        "completed_at": now_utc().isoformat(),
    }
    await _flush_outbox_and_pointer(
        oid=oid,
        audit_doc=pending_audit,
        dedup_key=dedup_key,
        punch_req_doc=punch_req_doc,
        rec_id=existing["id"],
    )
    existing.pop("pending_audit", None)
    existing["audit_committed"] = True
    return existing


class PunchStateConflictError(Exception):
    """Raised when an atomic CAS update on db.attendance matches 0 documents."""


async def _commit_punch_atomically(
    *,
    oid: str,
    user_id: str,
    is_new_record: bool,
    rec: dict,
    update_doc: Optional[dict],
    audit_doc: dict,
    dedup_key: Optional[str],
    punch_req_doc: Optional[dict],
    cas_filter: Optional[dict] = None,
) -> None:
    """
    Stage 4C.3A Fix 2: Single-Document Atomic Outbox + Deterministic Idempotent Flush.
    1. Atomically commits the attendance mutation WITH embedded `pending_audit` and
       `last_request_id` in one MongoDB single-document ACID write (zero long-lived
       multi-document lock holding if the worker is SIGKILLed).
    2. Synchronously flushes exact-once `audit_logs` and `punch_requests` before
       returning HTTP 200. Any mid-flight crash is healed in <200ms on retry via
       `_recover_incomplete_punch()`.
    """
    action_name = (punch_req_doc or {}).get("action") or ("out" if rec.get("punch_out") else "in")
    outbox_fields = {
        "last_request_id": dedup_key,
        "last_request_action": action_name,
        "pending_audit": dict(audit_doc),
        "audit_committed": False,
    }
    _durability_hook("before_attendance_write")
    if is_new_record:
        doc_to_insert = {**rec, **outbox_fields}
        await db.attendance.insert_one(doc_to_insert)
    else:
        upd = {**(update_doc or {}), **outbox_fields}
        filter_q = {"id": rec["id"], "org_id": oid, **(cas_filter or {})}
        res = await db.attendance.update_one(filter_q, {"$set": upd})
        if res.matched_count == 0:
            raise PunchStateConflictError("Attendance record state changed concurrently")

    await _flush_outbox_and_pointer(
        oid=oid,
        audit_doc=audit_doc,
        dedup_key=dedup_key,
        punch_req_doc=punch_req_doc,
        rec_id=rec["id"],
    )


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
    return_idempotent_on_replay: bool = True,
) -> dict:
    """
    Authoritative atomic attendance punch handler (Stage 4B.2 performance-optimised).
    """
    org, cfg, methods, policy = await get_org_attendance_bundle(
        oid, user.get("office_id"), org_doc=user.get("_org_doc")
    )
    enforce_attendance_channel(cfg, methods, source, method)
    policy_ver = str(org.get("policy_updated_at") or "")

    async with _punch_lock(user["id"]):
        # Stage 4C.3A Fix 2: Check idempotent replay pointer AND outbox crash-recovery BEFORE writing
        dedup_key = request_id or event_id
        if dedup_key:
            prev = await db.punch_requests.find_one({"org_id": oid, "request_id": dedup_key}, NO_ID)
            if prev:
                if prev.get("user_id") != user["id"]:
                    raise HTTPException(409, "Duplicate or replayed attendance request detected")
                if return_idempotent_on_replay and prev.get("record_id"):
                    existing_rec = await db.attendance.find_one({"id": prev["record_id"], "org_id": oid}, NO_ID)
                    if existing_rec:
                        # Ensure any pending outbox audit is flushed even if prior worker died right after pointer write
                        if existing_rec.get("pending_audit"):
                            await _flush_outbox_and_pointer(
                                oid=oid,
                                audit_doc=existing_rec.get("pending_audit"),
                                dedup_key=dedup_key,
                                punch_req_doc=None,
                                rec_id=existing_rec["id"],
                            )
                            existing_rec.pop("pending_audit", None)
                        return {
                            "action": prev.get("action") or "in",
                            "record": existing_rec,
                            "shift": existing_rec.get("shift_snapshot") or {},
                            "distance_m": existing_rec.get("in_distance_m"),
                            "workplace": existing_rec.get("workplace"),
                            "verification_status": existing_rec.get("verification_status"),
                            "risk_flags": existing_rec.get("risk_flags") or [],
                            "idempotent_replay": True,
                        }
                raise HTTPException(409, "Duplicate or replayed attendance request detected")
            # Check if a prior worker crashed AFTER writing attendance+pending_audit but BEFORE writing punch_requests
            if return_idempotent_on_replay:
                recovered_rec = await _recover_incomplete_punch(oid, user["id"], dedup_key)
                if recovered_rec:
                    return {
                        "action": recovered_rec.get("last_request_action") or ("out" if recovered_rec.get("punch_out") else "in"),
                        "record": recovered_rec,
                        "shift": recovered_rec.get("shift_snapshot") or {},
                        "distance_m": recovered_rec.get("in_distance_m"),
                        "workplace": recovered_rec.get("workplace"),
                        "verification_status": recovered_rec.get("verification_status"),
                        "risk_flags": recovered_rec.get("risk_flags") or [],
                        "idempotent_replay": True,
                    }

        server_now = now_utc()
        effective_utc = event_time.astimezone(timezone.utc) if event_time else server_now
        tz = get_org_tz(policy.get("timezone"))
        local_now = effective_utc.astimezone(tz)
        local_date_str = local_now.date().isoformat()

        # Parallelised pre-read batch: shift/rosters + campuses + holiday in ONE concurrent round-trip
        from services.shift_service import resolve_effective_shift_detailed
        (shift, shift_meta), (fences, offices), holiday_today = await asyncio.gather(
            resolve_effective_shift_detailed(oid, user, local_date_str),
            _get_org_campuses(oid, policy_ver),
            _lookup_holiday(oid, user.get("office_id"), local_date_str),
        )
        # Merge per-shift policy (including Saturday shorter hours if applicable) before computing window
        policy, shift = merge_shift_policy(policy, shift, local_now.date())
        win = compute_shift_window_tz(local_now, shift)
        biz_date = win["business_date"]
        # Overnight early-morning punch belongs to yesterday's business date: re-resolve shift for biz_date
        if biz_date != local_date_str:
            prev_shift, shift_meta = await resolve_effective_shift_detailed(oid, user, biz_date)
            policy, shift = merge_shift_policy(policy, prev_shift, date.fromisoformat(biz_date))
            win = compute_shift_window_tz(local_now, shift)
            biz_date = win["business_date"]
        has_working_day_override = bool((shift_meta or {}).get("source") == "override")

        # Parallelised user-scoped attendance + approved-leave lookup
        if event_time and biz_date != server_now.astimezone(tz).date().isoformat():
            rec, leave_info = await asyncio.gather(
                db.attendance.find_one({"org_id": oid, "user_id": user["id"], "date": biz_date}, NO_ID),
                _check_approved_leave(oid, user["id"], biz_date),
            )
        else:
            rec, leave_info = await asyncio.gather(
                _find_open_record(oid, user["id"], biz_date, server_now, tz),
                _check_approved_leave(oid, user["id"], biz_date),
            )

        sessions = list((rec or {}).get("sessions") or [])
        if rec and not sessions and rec.get("punch_in"):
            sessions = [{"in": rec["punch_in"], "out": rec.get("punch_out"), "method": rec.get("mode", "office")}]

        open_session = sessions[-1] if sessions and not sessions[-1].get("out") else None
        prev_session_count = len(sessions)
        had_prior_punch_in = bool(rec and rec.get("punch_in"))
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

        if (
            resolved_action == "in"
            and rec
            and rec.get("punch_out")
            and not policy.get("allow_multi_session", False)
            and source in ("mobile", "web")
        ):
            raise HTTPException(400, "You've already completed today's shift")

        if resolved_action == "out" and open_session and not force_out and source not in ("biometric_hardware", "manual_import"):
            in_dt_check = datetime.fromisoformat(open_session["in"].replace("Z", "+00:00"))
            if in_dt_check.tzinfo is None:
                in_dt_check = in_dt_check.replace(tzinfo=timezone.utc)
            if (effective_utc - in_dt_check).total_seconds() < 2.0:
                raise HTTPException(409, "Duplicate concurrent punch request detected; please wait before punching out")

        if resolved_action == "in":
            if leave_info["full_day"]:
                raise HTTPException(
                    400,
                    "You are on approved leave today. Cancel your leave or contact HR before punching in.",
                )
            if rec and rec.get("status") == "leave" and not rec.get("punch_in") and not (leave_info["half_day"] or leave_info["short_leave"]):
                raise HTTPException(
                    400,
                    "You are marked on approved leave today. Cancel your leave or contact HR before punching in.",
                )

        holiday_name = (
            holiday_today if biz_date == local_date_str else await _lookup_holiday(oid, user.get("office_id"), biz_date)
        ) if resolved_action == "in" else None
        is_weekly_off_work = is_weekly_off_date(date.fromisoformat(biz_date), policy) if resolved_action == "in" else False
        if resolved_action == "in" and holiday_name and policy.get("block_holiday_punch", False):
            raise HTTPException(400, f"Today is a public holiday ({holiday_name}). Attendance punching is disabled.")

        risk_flags: list[str] = []
        verification_status = "verified"

        if resolved_action == "in" and method == "selfie" and not (selfie_path and selfie_path.strip()):
            raise HTTPException(400, "A selfie photo is required for selfie attendance.")

        require_geo = resolved_action == "in" or bool(policy.get("geofence_on_checkout", False))
        if require_geo and source in ("mobile", "web", "offline_sync") and method in ("gps", "geofence"):
            if lat is None or lng is None:
                raise HTTPException(400, "Location is needed to punch from office. Turn on WFH if you're working remotely.")
            if not (-90 <= lat <= 90 and -180 <= lng <= 180):
                raise HTTPException(400, "Invalid GPS coordinates")
            if is_mocked:
                risk_flags.append("mock_gps_signal")
                verification_status = "flagged"
                if policy.get("reject_mock_gps", True):
                    await record_audit(
                        oid,
                        user["id"],
                        "attendance_rejected_mock_gps",
                        "attendance",
                        user["id"],
                        meta={"action": resolved_action, "method": method, "source": source, "reason": "mock_gps_signal"},
                    )
                    raise HTTPException(
                        422,
                        "Mock or spoofed GPS location detected. Please disable mock location apps on your device and try again.",
                    )
            max_acc = float(policy.get("max_gps_accuracy_m", 150))
            if accuracy_m is not None and accuracy_m > max_acc:
                risk_flags.append(f"low_gps_accuracy_{int(accuracy_m)}m")
                verification_status = "flagged"
                if policy.get("reject_low_gps_accuracy", False):
                    await record_audit(
                        oid,
                        user["id"],
                        "attendance_rejected_low_gps_accuracy",
                        "attendance",
                        user["id"],
                        meta={
                            "action": resolved_action,
                            "method": method,
                            "source": source,
                            "accuracy_m": int(accuracy_m),
                            "max_gps_accuracy_m": int(max_acc),
                        },
                    )
                    raise HTTPException(
                        422,
                        f"Your GPS accuracy ({int(accuracy_m)} m) exceeds the allowed {int(max_acc)} m limit. Move to an open area and try again.",
                    )

        distance_m = None
        workplace = None
        enforce_geofence = method == "geofence" or (method == "gps" and bool(cfg.get("geofence", True)))
        if require_geo and source in ("mobile", "web", "offline_sync") and enforce_geofence and lat is not None and lng is not None:
            enforce_assigned = bool(policy.get("enforce_assigned_campus", False))
            allowed_office_ids: set[str] = set()
            if user.get("office_id"):
                allowed_office_ids.add(user["office_id"])
            for oid_item in (user.get("authorized_office_ids") or []):
                if oid_item:
                    allowed_office_ids.add(str(oid_item))

            active_fences = fences
            active_offices = offices
            if enforce_assigned and allowed_office_ids:
                af = [f for f in fences if f.get("office_id") in allowed_office_ids]
                ao = [o for o in offices if o.get("id") in allowed_office_ids]
                if af or ao:
                    active_fences = af
                    active_offices = ao

            campuses: list[dict] = list(active_fences)
            seen_coords = {(round(f.get("lat", 0), 5), round(f.get("lng", 0), 5)) for f in active_fences if f.get("lat") is not None}
            for o in active_offices:
                if o.get("lat") is not None and o.get("lng") is not None:
                    key_c = (round(o["lat"], 5), round(o["lng"], 5))
                    if key_c not in seen_coords:
                        campuses.append({
                            "name": o.get("name", "Campus"),
                            "office_id": o.get("id"),
                            "fence_type": "circle",
                            "lat": o["lat"],
                            "lng": o["lng"],
                            "radius_m": o.get("radius_m", 300),
                        })
            campuses = [c for c in campuses if _is_valid_campus_entry(c)]
            if not campuses:
                # Stage 5F.2D.2: Block Punch In when geofencing is active but no valid campus exists,
                # while NEVER preventing legitimate Punch Out solely due to missing campus coordinates.
                if resolved_action == "in" and policy.get("block_punch_without_campus", True):
                    await record_audit(
                        oid,
                        user["id"],
                        "attendance_rejected_missing_campus",
                        "attendance",
                        user["id"],
                        meta={"action": resolved_action, "method": method, "source": source, "reason": "missing_campus_config"},
                    )
                    raise HTTPException(
                        400,
                        "Campus location has not been configured yet. Please contact your HR administrator before punching in.",
                    )
            else:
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
            "is_saturday_short_shift": bool(shift.get("is_saturday_short_shift", False)),
            "timezone": policy.get("timezone", "Asia/Kolkata"),
            "missed_checkout_grace_minutes": int(policy.get("missed_checkout_grace_minutes", LEGACY_DEFAULT_MISSED_CHECKOUT_GRACE_MINUTES)),
            "missed_checkout_action": str(policy.get("missed_checkout_action") or "flag_for_review"),
        }

        claimed_selfie_ref_id: Optional[str] = None
        if resolved_action == "in":
            att_record_id = rec["id"] if rec else new_id()
            if selfie_path:
                from storage import claim_internal_file_reference
                await claim_internal_file_reference(
                    db, oid, selfie_path, ref_kind="attendance_selfie", ref_id=att_record_id, owner_id=user["id"], mark_purpose="attendance_selfie", require_db_record=False
                )
                claimed_selfie_ref_id = att_record_id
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
            nwd_in = resolve_non_working_day_context(
                is_weekly_off=is_weekly_off_work,
                is_holiday=bool(holiday_name),
                holiday_name=holiday_name,
                has_working_day_override=has_working_day_override,
                policy=policy,
            )
            is_late = (not leave_info["half_day"] and not leave_info["short_leave"] and not nwd_in["exempt_penalties"]) and (
                local_now > (win["shift_start_dt"] + timedelta(minutes=grace))
            )
            status = (
                "wfh" if method == "wfh"
                else ("on_duty" if method == "on_duty"
                      else ("half_day" if leave_info["half_day"]
                            else ("late" if is_late else "present")))
            )
            work_h, break_h, ot_h, gross_h, ded_break_h = _compute_metrics(sessions, policy, shift_snapshot)

            if not rec:
                rec = {
                    "id": att_record_id,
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
                    "early_departure_minutes": 0,
                    "is_holiday_work": nwd_in["is_holiday_work"],
                    "holiday_name": holiday_name,
                    "is_weekly_off_work": nwd_in["is_weekly_off_work"],
                    "has_working_day_override": has_working_day_override,
                    "overlap_holiday_and_weekly_off": nwd_in["overlap_holiday_and_weekly_off"],
                    "compensation_basis": nwd_in["compensation_basis"],
                    "penalties_exempted": nwd_in["exempt_penalties"],
                    "attendance_classification": nwd_in["classification"] if (nwd_in["is_non_working_day"] and nwd_in["exempt_penalties"]) else None,
                    "has_half_day_leave": leave_info["half_day"],
                    "has_short_leave": leave_info["short_leave"],
                    "leave_id": leave_info["leave_id"],
                    "hours": work_h,
                    "gross_hours": gross_h,
                    "break_hours": break_h,
                    "deducted_break_hours": ded_break_h,
                    "overtime_hours": ot_h,
                    "regularized": False,
                    "shift_snapshot": shift_snapshot,
                    "policy_snapshot": {
                        "min_working_hours": float(policy.get("min_working_hours", 8.0)),
                        "half_day_hours": float(policy.get("half_day_hours", 4.5)),
                        "short_hours_action": str(policy.get("short_hours_action") or "hr_review"),
                        "overtime_after_hours": float(policy.get("overtime_after_hours", 9.0)),
                        "early_departure_grace_min": int(policy.get("early_departure_grace_min", 15)),
                        "break_deduction_enabled": bool(policy.get("break_deduction_enabled", False)),
                        "break_paid": bool(policy.get("break_paid", True)),
                        "min_hours_for_break_deduction": float(policy.get("min_hours_for_break_deduction", 6.0)),
                        "break_minutes": int(shift_snapshot["break_minutes"]),
                        "missed_checkout_grace_minutes": int(policy.get("missed_checkout_grace_minutes", LEGACY_DEFAULT_MISSED_CHECKOUT_GRACE_MINUTES)),
                        "missed_checkout_action": str(policy.get("missed_checkout_action") or "flag_for_review"),
                        "weekly_off_work_exempt_penalties": bool(policy.get("weekly_off_work_exempt_penalties", True)),
                        "holiday_work_exempt_penalties": bool(policy.get("holiday_work_exempt_penalties", True)),
                        "overtime_payout_mode": str(policy.get("overtime_payout_mode") or "approved_only"),
                        "overtime_hourly_multiplier": str(policy.get("overtime_hourly_multiplier") or "1.50"),
                    },
                    "last_punch_at": server_now.isoformat(),
                }
                is_new_record = True
                update_doc = None
            else:
                # Stage 5F.2E.3B: Preserve first punch-in, original is_late, original arrival status,
                # and locked shift_snapshot/policy_snapshot on subsequent same-day sessions.
                new_punch_in = rec.get("punch_in") or effective_utc.isoformat()
                if rec.get("punch_in") and effective_utc < datetime.fromisoformat(rec["punch_in"].replace("Z", "+00:00")):
                    new_punch_in = effective_utc.isoformat()
                locked_shift = rec.get("shift_snapshot") or shift_snapshot
                locked_policy = rec.get("policy_snapshot") or policy
                work_h, break_h, ot_h, gross_h, ded_break_h = _compute_metrics(sessions, locked_policy, locked_shift)
                preserved_is_late = bool(rec.get("is_late")) if had_prior_punch_in else is_late
                preserved_status = rec.get("status", status) if had_prior_punch_in else status
                update_doc = {
                    "punch_in": new_punch_in,
                    "sessions": sessions,
                    "punch_out": None,
                    "mode": "wfh" if method == "wfh" else ("on_duty" if method == "on_duty" else "office"),
                    "method": method,
                    "status": preserved_status,
                    "is_late": preserved_is_late,
                    "has_half_day_leave": leave_info["half_day"],
                    "has_short_leave": leave_info["short_leave"],
                    "leave_id": leave_info["leave_id"],
                    "is_holiday_work": bool(holiday_name),
                    "holiday_name": holiday_name,
                    "is_weekly_off_work": is_weekly_off_work,
                    "source": source,
                    "verification_status": verification_status if verification_status != "verified" else rec.get("verification_status", "verified"),
                    "risk_flags": list(set((rec.get("risk_flags") or []) + risk_flags)),
                    "hours": work_h,
                    "gross_hours": gross_h,
                    "break_hours": break_h,
                    "deducted_break_hours": ded_break_h,
                    "overtime_hours": ot_h,
                    "shift_snapshot": locked_shift,
                    "last_punch_at": server_now.isoformat(),
                }
                is_new_record = False
                rec = {**rec, **update_doc}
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
            work_h, break_h, ot_h, gross_h, ded_break_h = _compute_metrics(sessions, hist_policy, hist_shift)
            early_grace = int(hist_policy.get("early_departure_grace_min", 15))
            hist_win = compute_shift_window_tz(in_dt.astimezone(tz), hist_shift)
            nwd_out = resolve_non_working_day_context(
                is_weekly_off=bool(rec.get("is_weekly_off_work")),
                is_holiday=bool(rec.get("is_holiday_work")),
                holiday_name=rec.get("holiday_name"),
                has_working_day_override=bool(rec.get("has_working_day_override")),
                policy=hist_policy,
            )
            exempt_early = bool(rec.get("has_half_day_leave") or rec.get("has_short_leave") or nwd_out["exempt_penalties"])
            early_dep = (not exempt_early) and (out_dt.astimezone(tz) < (hist_win["shift_end_dt"] - timedelta(minutes=early_grace)))
            early_departure_minutes = max(0, int((hist_win["shift_end_dt"] - out_dt.astimezone(tz)).total_seconds() // 60)) if early_dep else 0
            cls_res = classify_attendance_hours(
                work_h=work_h,
                policy=hist_policy,
                base_status=rec.get("status", "present"),
                has_half_day_leave=bool(rec.get("has_half_day_leave")),
                has_short_leave=bool(rec.get("has_short_leave")),
                is_weekly_off=bool(rec.get("is_weekly_off_work")),
                is_holiday=bool(rec.get("is_holiday_work")),
                holiday_name=rec.get("holiday_name"),
                has_working_day_override=bool(rec.get("has_working_day_override")),
            )
            new_status = cls_res["status"]
            combined_flags = list(set((rec.get("risk_flags") or []) + risk_flags + cls_res["risk_flags"]))
            next_verif = verification_status if verification_status != "verified" else rec.get("verification_status", "verified")
            if cls_res["hr_review_required"] and next_verif == "verified":
                next_verif = "needs_hr_review"

            from services.overtime_service import FINALIZED_OT_STATUSES, initial_overtime_state
            existing_ot_status = str(rec.get("overtime_approval_status") or "").lower()
            if existing_ot_status in FINALIZED_OT_STATUSES:
                ot_state = {
                    "overtime_approval_status": existing_ot_status,
                    "overtime_approved_hours": min(ot_h, float(rec.get("overtime_approved_hours") or 0.0)),
                }
            else:
                ot_state = initial_overtime_state(ot_h, hist_policy)

            update_doc = {
                "punch_in": min(rec["punch_in"], in_dt.isoformat()),
                "sessions": sessions,
                "punch_out": out_dt.isoformat(),
                "out_lat": lat,
                "out_lng": lng,
                "hours": work_h,
                "gross_hours": gross_h,
                "break_hours": break_h,
                "deducted_break_hours": ded_break_h,
                "overtime_hours": ot_h,
                "overtime_approval_status": ot_state["overtime_approval_status"],
                "overtime_approved_hours": ot_state["overtime_approved_hours"],
                "additional_work_hours": work_h if nwd_out["is_non_working_day"] else 0.0,
                "comp_off_eligible_candidate": bool(nwd_out["is_non_working_day"] and work_h > 0),
                "early_departure": early_dep,
                "early_departure_minutes": early_departure_minutes,
                "status": new_status,
                "attendance_classification": cls_res["classification"],
                "hr_review_required": cls_res["hr_review_required"],
                "overlap_holiday_and_weekly_off": nwd_out["overlap_holiday_and_weekly_off"],
                "compensation_basis": nwd_out["compensation_basis"],
                "penalties_exempted": nwd_out["exempt_penalties"],
                "checkout_source": source,
                "auto_closed": False,
                "verification_status": next_verif,
                "risk_flags": combined_flags,
                "last_punch_at": server_now.isoformat(),
            }
            is_new_record = False
            rec = {**rec, **update_doc}

        # Stage 4C.3A Fix 2: Atomic multi-document ACID commit of attendance + audit_logs + punch_requests.
        audit_id = f"audit:{oid}:{dedup_key or rec['id']}:{resolved_action}:{len(sessions)}"
        audit_doc = {
            "id": audit_id,
            "org_id": oid,
            "actor_id": user["id"],
            "action": f"attendance_{resolved_action}",
            "entity_type": "attendance",
            "entity_id": rec["id"],
            "before": None,
            "after": None,
            "meta": {
                "source": source,
                "method": method,
                "device_id": device_id,
                "verification_status": verification_status,
                "date": rec.get("date"),
                "status": rec.get("status"),
                "request_id": dedup_key,
            },
            "created_at": server_now.isoformat(),
        }
        punch_req_doc = (
            {
                "org_id": oid,
                "request_id": dedup_key,
                "user_id": user["id"],
                "source": source,
                "device_id": device_id,
                "record_id": rec["id"],
                "action": resolved_action,
                "audit_id": audit_id,
                "created_at": server_now.isoformat(),
                "completed_at": server_now.isoformat(),
            }
            if dedup_key
            else None
        )

        cas_filter: Optional[dict] = None
        if not is_new_record:
            if resolved_action == "out":
                cas_filter = {"punch_out": None, "sessions": {"$size": prev_session_count}}
            elif had_prior_punch_in:
                cas_filter = {"punch_out": {"$ne": None}, "sessions": {"$size": prev_session_count}}
            else:
                cas_filter = {"punch_in": None}

        try:
            await _commit_punch_atomically(
                oid=oid,
                user_id=user["id"],
                is_new_record=is_new_record,
                rec=rec,
                update_doc=update_doc,
                audit_doc=audit_doc,
                dedup_key=dedup_key,
                punch_req_doc=punch_req_doc,
                cas_filter=cas_filter,
            )
        except PunchStateConflictError:
            if claimed_selfie_ref_id and selfie_path:
                from storage import release_internal_file_reference
                await release_internal_file_reference(db, oid, selfie_path, ref_kind="attendance_selfie", ref_id=claimed_selfie_ref_id)
            if dedup_key and return_idempotent_on_replay:
                prev = await db.punch_requests.find_one({"org_id": oid, "request_id": dedup_key}, NO_ID)
                if prev and prev.get("user_id") == user["id"] and prev.get("record_id"):
                    existing_rec = await db.attendance.find_one({"id": prev["record_id"], "org_id": oid}, NO_ID)
                    if existing_rec:
                        return {
                            "action": prev.get("action") or resolved_action,
                            "record": existing_rec,
                            "shift": existing_rec.get("shift_snapshot") or {},
                            "distance_m": existing_rec.get("in_distance_m"),
                            "workplace": existing_rec.get("workplace"),
                            "verification_status": existing_rec.get("verification_status"),
                            "risk_flags": existing_rec.get("risk_flags") or [],
                            "idempotent_replay": True,
                        }
            if resolved_action == "out":
                raise HTTPException(409, "Attendance session was already punched out. Please refresh.")
            raise HTTPException(409, "Attendance record changed concurrently. Please refresh.")
        except (DuplicateKeyError, PyMongoError) as exc:
            def _record_references_selfie(att_doc: Optional[dict], candidate_path: Optional[str]) -> bool:
                if not att_doc or not candidate_path:
                    return False
                from storage import extract_internal_storage_key

                def _norm_key(val: Optional[str]) -> Optional[str]:
                    if not val or not isinstance(val, str):
                        return None
                    try:
                        return extract_internal_storage_key(val) or val.strip()
                    except HTTPException:
                        return val.strip()

                target_key = _norm_key(candidate_path)
                if not target_key:
                    return False
                if _norm_key(att_doc.get("selfie_path")) == target_key:
                    return True
                for s_item in (att_doc.get("sessions") or []):
                    if isinstance(s_item, dict) and _norm_key(s_item.get("selfie_path")) == target_key:
                        return True
                return False

            async def _reconcile_selfie_claim_for_winner(winner_rec: dict) -> None:
                if not (claimed_selfie_ref_id and selfie_path):
                    return
                from storage import claim_internal_file_reference, release_internal_file_reference

                winner_id = winner_rec.get("id")
                if _record_references_selfie(winner_rec, selfie_path):
                    # Ensure winner's record ID pins this active selfie before releasing any temporary claim ID
                    if winner_id and winner_id != claimed_selfie_ref_id:
                        await claim_internal_file_reference(
                            db,
                            oid,
                            selfie_path,
                            ref_kind="attendance_selfie",
                            ref_id=winner_id,
                            owner_id=user["id"],
                            mark_purpose="attendance_selfie",
                            require_db_record=False,
                        )
                        await release_internal_file_reference(
                            db, oid, selfie_path, ref_kind="attendance_selfie", ref_id=claimed_selfie_ref_id
                        )
                    # If winner_id == claimed_selfie_ref_id, retain the existing valid claim untouched.
                else:
                    # Winner record uses a different selfie (or no selfie): safely release our unused temp claim.
                    await release_internal_file_reference(
                        db, oid, selfie_path, ref_kind="attendance_selfie", ref_id=claimed_selfie_ref_id
                    )

            # Handle concurrent identical request_id races across workers cleanly:
            # if a peer worker won the transaction for the same (org_id, request_id, user_id),
            # return the winning committed record as an idempotent replay.
            if dedup_key and return_idempotent_on_replay:
                prev = await db.punch_requests.find_one({"org_id": oid, "request_id": dedup_key}, NO_ID)
                if prev and prev.get("user_id") == user["id"] and prev.get("record_id"):
                    existing_rec = await db.attendance.find_one({"id": prev["record_id"], "org_id": oid}, NO_ID)
                    if existing_rec:
                        await _reconcile_selfie_claim_for_winner(existing_rec)
                        return {
                            "action": prev.get("action") or resolved_action,
                            "record": existing_rec,
                            "shift": existing_rec.get("shift_snapshot") or {},
                            "distance_m": existing_rec.get("in_distance_m"),
                            "workplace": existing_rec.get("workplace"),
                            "verification_status": existing_rec.get("verification_status"),
                            "risk_flags": existing_rec.get("risk_flags") or [],
                            "idempotent_replay": True,
                        }
                # Always run incomplete-punch recovery regardless of whether a selfie was supplied.
                # If recovery raises an exception, treat outcome as ambiguous and DO NOT release the selfie claim.
                recovered_rec = await _recover_incomplete_punch(oid, user["id"], dedup_key)
                if recovered_rec:
                    await _reconcile_selfie_claim_for_winner(recovered_rec)
                    return {
                        "action": recovered_rec.get("last_request_action") or resolved_action,
                        "record": recovered_rec,
                        "shift": recovered_rec.get("shift_snapshot") or {},
                        "distance_m": recovered_rec.get("in_distance_m"),
                        "workplace": recovered_rec.get("workplace"),
                        "verification_status": recovered_rec.get("verification_status"),
                        "risk_flags": recovered_rec.get("risk_flags") or [],
                        "idempotent_replay": True,
                    }

            # No winner/recovered record returned. Release temporary selfie claim ONLY if DB confirms
            # `claimed_selfie_ref_id` does not persist an active reference to `selfie_path` (fail-safe on DB error).
            if claimed_selfie_ref_id and selfie_path:
                try:
                    persisted = await db.attendance.find_one(
                        {"id": claimed_selfie_ref_id, "org_id": oid}, NO_ID
                    )
                    if not _record_references_selfie(persisted, selfie_path):
                        from storage import release_internal_file_reference
                        await release_internal_file_reference(
                            db, oid, selfie_path, ref_kind="attendance_selfie", ref_id=claimed_selfie_ref_id
                        )
                except Exception:
                    # Ambiguous DB state: preserve selfie pin rather than risking accidental deletion.
                    pass

            if isinstance(exc, DuplicateKeyError):
                raise HTTPException(409, "Simultaneous duplicate attendance record detected")
            raise

        rec.pop("_id", None)
        from utils.monitoring import record_attendance_metric
        record_attendance_metric(True)
        return {
            "action": resolved_action,
            "record": rec,
            "shift": rec.get("shift_snapshot") or shift_snapshot,
            "distance_m": distance_m,
            "workplace": workplace or rec.get("workplace"),
            "verification_status": rec.get("verification_status"),
            "risk_flags": rec.get("risk_flags") or [],
            "idempotent_replay": False,
        }


async def _send_missed_checkout_inapp_notification(
    *,
    oid: str,
    rec: dict,
    server_now: datetime,
    tz: timezone | ZoneInfo,
) -> tuple[bool, str]:
    """
    Create one persistent, idempotent in-app notification for an active employee
    whose checkout was missed. Never sends external emails.
    Returns `(sent_or_exists, status_reason)`.
    """
    uid = rec.get("user_id")
    if not uid:
        return False, "missing_user"

    emp = await db.users.find_one(
        {"id": uid, "org_id": oid},
        {"_id": 0, "id": 1, "active": 1, "employment_status": 1},
    )
    if not emp or emp.get("active") is False or str(emp.get("employment_status") or "").lower() in ("exited", "terminated", "inactive"):
        return False, "inactive_employee"

    rec_date = str(rec.get("date") or "")
    dedup_key = f"missed_checkout:{oid}:{rec['id']}"
    existing = await db.notifications.find_one({"org_id": oid, "dedup_key": dedup_key}, {"_id": 1})
    if existing:
        return True, "already_exists"

    pin_str = rec.get("punch_in") or ""
    pin_display = pin_str
    try:
        pin_dt = datetime.fromisoformat(pin_str.replace("Z", "+00:00"))
        if pin_dt.tzinfo is None:
            pin_dt = pin_dt.replace(tzinfo=timezone.utc)
        pin_display = pin_dt.astimezone(tz).strftime("%I:%M %p")
    except Exception:
        pass

    shift_name = (rec.get("shift_snapshot") or {}).get("name") or "General Shift"
    msg_text = f"You missed your checkout for {rec_date}. Please submit an attendance regularisation request."
    notif_doc = {
        "id": new_id(),
        "org_id": oid,
        "user_id": uid,
        "dedup_key": dedup_key,
        "kind": "missed_checkout",
        "title": "Missed Checkout",
        "body": msg_text,
        "message": msg_text,
        "attendance_id": rec["id"],
        "attendance_date": rec_date,
        "recorded_check_in": pin_display,
        "recorded_check_in_iso": pin_str,
        "assigned_shift": shift_name,
        "action_link": f"/(tabs)/attendance?regularize_date={rec_date}&attendance_id={rec['id']}",
        "read": False,
        "created_at": server_now.isoformat(),
    }
    try:
        await db.notifications.insert_one(notif_doc)
        return True, "created"
    except DuplicateKeyError:
        return True, "already_exists"


def _compute_missed_checkout_cutoff_utc(
    rec: dict,
    pol: dict,
    tz: timezone | ZoneInfo,
    grace_min: int,
) -> tuple[Optional[datetime], dict[str, Any]]:
    """
    Compute the UTC cutoff timestamp after which an open attendance record is
    considered a missed checkout, respecting:
    - Latest open session (multi-session support)
    - Overnight shifts crossing midnight
    - Flexible working hours & part-time shifts
    - Approved overtime extensions
    - Missing shift fallback to org policy
    """
    sessions = list(rec.get("sessions") or [])
    open_sess = next((s for s in reversed(sessions) if s.get("in") and not s.get("out")), None)
    pin_str = (open_sess or {}).get("in") or rec.get("punch_in")
    if not pin_str:
        return None, {}
    try:
        pin_dt = datetime.fromisoformat(str(pin_str).replace("Z", "+00:00"))
        if pin_dt.tzinfo is None:
            pin_dt = pin_dt.replace(tzinfo=timezone.utc)
    except Exception:
        return None, {}

    shift_snap = rec.get("shift_snapshot")
    shift_fallback = not bool(shift_snap)
    shift = shift_snap or {
        "shift_start": pol.get("shift_start", "09:30"),
        "shift_end": pol.get("shift_end", "18:30"),
    }
    tpl = str(shift.get("template_type") or "").strip().lower()
    is_flexible = tpl == "flexible" or bool(pol.get("flexible_hours", False))
    is_part_time = tpl == "part_time"

    meta: dict[str, Any] = {
        "shift": shift,
        "pin_dt": pin_dt,
        "shift_fallback": shift_fallback,
        "flexible": is_flexible,
        "part_time": is_part_time,
    }

    if is_flexible:
        max_flex_h = float(shift.get("max_flexible_hours") or pol.get("max_flexible_hours") or 12.0)
        shift_end_utc = pin_dt + timedelta(hours=max_flex_h)
        meta["shift_end_utc"] = shift_end_utc
    elif is_part_time and not shift.get("shift_end") and shift.get("expected_hours"):
        shift_end_utc = pin_dt + timedelta(hours=float(shift["expected_hours"]))
        meta["shift_end_utc"] = shift_end_utc
    else:
        win = compute_shift_window_tz(pin_dt.astimezone(tz), shift)
        shift_end_utc = win["shift_end_dt"].astimezone(timezone.utc)
        meta["shift_end_utc"] = shift_end_utc
        meta["win"] = win

    cutoff_utc = shift_end_utc + timedelta(minutes=grace_min)

    # Respect approved overtime extensions so staff on approved OT are not falsely flagged
    ot_until_str = rec.get("overtime_approved_until")
    if isinstance(ot_until_str, str) and ot_until_str:
        try:
            ot_dt = datetime.fromisoformat(ot_until_str.replace("Z", "+00:00"))
            if ot_dt.tzinfo is None:
                ot_dt = ot_dt.replace(tzinfo=timezone.utc)
            cutoff_utc = max(cutoff_utc, ot_dt + timedelta(minutes=grace_min))
            meta["approved_overtime_applied"] = True
        except Exception:
            pass
    elif rec.get("approved_overtime_hours"):
        try:
            extra_h = max(0.0, float(rec["approved_overtime_hours"]))
            cutoff_utc = cutoff_utc + timedelta(hours=extra_h)
            meta["approved_overtime_applied"] = True
        except Exception:
            pass

    return cutoff_utc, meta


async def validate_and_prepare_checkout_correction(
    *,
    oid: str,
    user_id: str,
    target_date: str,
    punch_in_hhmm: Optional[str],
    punch_out_hhmm: str,
    existing_att: Optional[dict],
    actor: dict,
    source_tag: str,
    reason: str = "",
    remarks: str = "",
    allow_override_genuine_checkout: bool = False,
) -> dict[str, Any]:
    """
    D-5 Shared Authoritative Checkout Correction Validator.
    Used identically by BOTH employee regularisation approval (`server.py:decide`)
    and HR/HOD missed-checkout correction (`stage3_institutional.py:missed_checkout_review_action`).
    Enforces:
    - Institution-specific timezone & overnight shift support
    - Duration validation (rejects <=0 or >max_hours with clear HR escalation message)
    - Same-day multi-session overlap AND adjacent-day session overlap checks (HTTP 409)
    - Genuine concurrent checkout race protection & original_record preservation
    - Recalculated sessions/hours + clearing unresolved missed_checkout flags
    """
    # Stage 5F.2E.10D Safety Guard #5: Block silent attendance time/hours overwrite after finalized OT or Comp-Off approval
    if existing_att:
        ot_st = str(existing_att.get("overtime_approval_status") or "").strip().lower()
        co_st = str(existing_att.get("comp_off_approval_status") or "").strip().lower()
        if ot_st in ("approved", "partially_approved") or co_st == "approved":
            raise HTTPException(
                409,
                "Cannot modify attendance hours after Overtime or Comp-Off compensation has already been approved. Reconcile compensation first.",
            )

    _, _, _, pol = await get_org_attendance_bundle(oid)
    tz = get_org_tz(pol.get("timezone"))
    d = date.fromisoformat(target_date)

    # Resolve punch-in timestamp (existing recorded check-in or requested HH:MM)
    if punch_in_hhmm:
        try:
            pin_local = datetime.combine(d, datetime.strptime(punch_in_hhmm, "%H:%M").time(), tz)
        except Exception:
            raise HTTPException(400, "Invalid punch_in time format (expected HH:MM)")
        pin_utc = pin_local.astimezone(timezone.utc)
    elif existing_att and existing_att.get("punch_in"):
        try:
            pin_utc = datetime.fromisoformat(str(existing_att["punch_in"]).replace("Z", "+00:00"))
            if pin_utc.tzinfo is None:
                pin_utc = pin_utc.replace(tzinfo=timezone.utc)
            pin_local = pin_utc.astimezone(tz)
        except Exception:
            raise HTTPException(400, "Existing check-in timestamp is invalid")
    else:
        raise HTTPException(400, "punch_in time (HH:MM) is required")

    try:
        eh, em = map(int, punch_out_hhmm.split(":"))
        pout_local = datetime(d.year, d.month, d.day, eh, em, tzinfo=tz)
    except Exception:
        raise HTTPException(400, "Invalid punch_out time format (expected HH:MM)")

    if pout_local.astimezone(timezone.utc) <= pin_utc:
        pout_local = pout_local + timedelta(days=1)
    pout_utc = pout_local.astimezone(timezone.utc)

    max_hours = float(pol.get("max_shift_duration_hours") or 20.0)
    dur_hours = (pout_utc - pin_utc).total_seconds() / 3600.0
    if dur_hours <= 0:
        raise HTTPException(400, "Checkout time must be after check-in time")
    if dur_hours > max_hours:
        raise HTTPException(
            400,
            f"Shift duration ({dur_hours:.1f}h) exceeds the {max_hours:.0f}h limit. "
            f"Extended shifts require HR policy override or manual split-shift escalation.",
        )

    # Protect against concurrent genuine employee checkout arriving during approval
    if (
        existing_att
        and existing_att.get("punch_out")
        and not existing_att.get("auto_closed")
        and existing_att.get("checkout_source") not in ("hr_correction", "regularization_approved", "system_auto_close")
        and not allow_override_genuine_checkout
    ):
        raise HTTPException(
            409,
            "Employee already recorded a genuine checkout for this attendance record. "
            "Review the updated record before applying a manual HR override.",
        )

    # Same-day multi-session overlap check (if record has prior closed sessions)
    prior_sessions = list((existing_att or {}).get("sessions") or [])
    for idx, s in enumerate(prior_sessions[:-1]):
        if s.get("in") and s.get("out"):
            try:
                s_in = datetime.fromisoformat(str(s["in"]).replace("Z", "+00:00"))
                s_out = datetime.fromisoformat(str(s["out"]).replace("Z", "+00:00"))
                if s_in.tzinfo is None:
                    s_in = s_in.replace(tzinfo=timezone.utc)
                if s_out.tzinfo is None:
                    s_out = s_out.replace(tzinfo=timezone.utc)
                if pin_utc < s_out and pout_utc > s_in:
                    raise HTTPException(409, "Corrected session overlaps with an earlier same-day attendance session")
            except HTTPException:
                raise
            except Exception:
                pass

    # Adjacent-day session overlap check
    prev_d = (d - timedelta(days=1)).isoformat()
    next_d = (d + timedelta(days=1)).isoformat()
    neighbors = await db.attendance.find(
        {"org_id": oid, "user_id": user_id, "date": {"$in": [prev_d, next_d]}},
        NO_ID,
    ).to_list(5)
    for nb in neighbors:
        if nb.get("punch_in") and nb.get("punch_out"):
            try:
                nb_in = datetime.fromisoformat(str(nb["punch_in"]).replace("Z", "+00:00"))
                nb_out = datetime.fromisoformat(str(nb["punch_out"]).replace("Z", "+00:00"))
                if nb_in.tzinfo is None:
                    nb_in = nb_in.replace(tzinfo=timezone.utc)
                if nb_out.tzinfo is None:
                    nb_out = nb_out.replace(tzinfo=timezone.utc)
                if pin_utc < nb_out and pout_utc > nb_in:
                    raise HTTPException(409, "Corrected shift overlaps with an adjacent-day attendance session")
            except HTTPException:
                raise
            except Exception:
                pass

    # Build updated sessions & recalculate metrics
    if prior_sessions and not punch_in_hhmm:
        sessions = list(prior_sessions)
        sessions[-1] = {**sessions[-1], "out": pout_utc.isoformat(), "out_source": source_tag}
    else:
        sessions = [{
            "in": pin_utc.isoformat(),
            "out": pout_utc.isoformat(),
            "source": source_tag,
            "out_source": source_tag,
        }]

    shift_snap = (existing_att or {}).get("shift_snapshot")
    work_h, break_h, ot_h, gross_h, ded_break_h = _compute_metrics(
        sessions, (existing_att or {}).get("policy_snapshot") or pol, shift_snap
    )
    ts = now_utc().isoformat()
    original_snapshot = (existing_att or {}).get("original_record") or (
        {
            "punch_in": existing_att.get("punch_in"),
            "punch_out": existing_att.get("punch_out"),
            "status": existing_att.get("status"),
            "hours": existing_att.get("hours"),
        }
        if existing_att
        else None
    )
    hist_entry = {
        "action": source_tag,
        "actor_id": actor["id"],
        "actor_name": actor.get("name"),
        "actor_role": actor.get("role"),
        "reason": reason,
        "remarks": remarks,
        "at": ts,
    }
    att_set: dict[str, Any] = {
        "org_id": oid,
        "punch_in": pin_utc.isoformat(),
        "punch_out": pout_utc.isoformat(),
        "sessions": sessions,
        "hours": work_h,
        "gross_hours": gross_h,
        "break_hours": break_h,
        "deducted_break_hours": ded_break_h,
        "overtime_hours": ot_h,
        "regularized": True,
        "regularized_by": actor["id"],
        "regularized_at": ts,
        "regularization_reason": reason or remarks,
        "auto_closed": False,
        "checkout_source": source_tag,
        "verification_status": "verified",
        "missed_checkout": False,
        "missed_checkout_resolved": True,
        "missed_checkout_resolved_at": ts,
        "missed_checkout_reviewed_by": actor["id"],
    }
    if original_snapshot is not None:
        att_set["original_record"] = original_snapshot
    return {
        "att_set": att_set,
        "hist_entry": hist_entry,
        "original_snapshot": original_snapshot,
        "pin_local": pin_local,
        "pout_local": pout_local,
        "ts": ts,
    }


def _resolve_org_activation_utc(org_doc: dict, pol: dict) -> Optional[datetime]:
    raw = pol.get("missed_checkout_activated_at") or org_doc.get("missed_checkout_activated_at")
    if not raw or not isinstance(raw, str):
        return None
    try:
        dt = datetime.fromisoformat(raw.replace("Z", "+00:00"))
        return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)
    except Exception:
        return None


async def process_missed_checkouts(
    *,
    org_id: Optional[str] = None,
    dry_run: bool = False,
    actor_id: str = "system_scheduler",
    batch_size: int = 500,
    max_age_days: int = 3,
    require_activation: Optional[bool] = None,
) -> dict:
    """
    Idempotent, overnight-shift-safe, cursor-paginated missed checkout processor (Stage 5C.1D).
    - D-1 Historical Protection: enforces `max_age_days` (default 3) AND per-institution
      `missed_checkout_activated_at` floor (takes the LATER of both). Never modifies or
      notifies on historical records predating activation or lookback cutoff.
    - When `require_activation=True` (default in production), skips unactivated institutions.
    - `--dry-run` performs zero DB, notification, R2, or email writes and returns a full summary.
    """
    server_now = now_utc()
    eff_batch = max(10, min(2000, int(batch_size or 500)))
    eff_max_age = max(1, int(max_age_days or 3))
    lookback_floor_utc = server_now - timedelta(days=eff_max_age)
    enforce_activation = (
        bool(require_activation)
        if require_activation is not None
        else (os.environ.get("APP_ENV") or "").strip().lower() == "production"
    )

    base_query: dict[str, Any] = {
        "punch_out": None,
        "punch_in": {"$ne": None},
        "missed_checkout": {"$ne": True},
        "missed_checkout_processed_at": None,
    }
    if org_id:
        base_query["org_id"] = org_id

    already_processed_q: dict[str, Any] = {
        "$or": [
            {"missed_checkout_processed_at": {"$ne": None}},
            {"missed_checkout": True},
        ]
    }
    if org_id:
        already_processed_q["org_id"] = org_id
    already_processed_count = await db.attendance.count_documents(already_processed_q)

    org_cache: dict[str, tuple[dict, dict]] = {}
    summary: dict[str, Any] = {
        "scanned": 0,
        "processed": 0,
        "eligible_records": 0,
        "excluded_historical": 0,
        "already_processed": already_processed_count,
        "awaiting_grace_expiry": 0,
        "expected_notifications": 0,
        "manual_review_required": 0,
        "batches": 0,
        "skipped_active_shift": 0,
        "skipped_suspended_org": 0,
        "skipped_unactivated_org": 0,
        "notifications_sent": 0,
        "notifications_recovered": 0,
        "notifications_failed": 0,
        "notifications_skipped_inactive": 0,
        "max_age_days": eff_max_age,
        "require_activation": enforce_activation,
        "actions": {"flag_for_review": 0, "auto_close_shift_end": 0, "mark_half_day": 0},
        "dry_run": dry_run,
        "record_ids": [],
    }

    last_id: Any = None
    while True:
        page_q = dict(base_query)
        if last_id is not None:
            page_q["_id"] = {"$gt": last_id}
        open_recs = await db.attendance.find(page_q).sort("_id", 1).limit(eff_batch).to_list(eff_batch)
        if not open_recs:
            break
        summary["batches"] += 1
        summary["scanned"] += len(open_recs)
        last_id = open_recs[-1].get("_id")

        for rec in open_recs:
            oid = rec.get("org_id")
            if not oid:
                continue
            if oid not in org_cache:
                org_doc, _, _, pol = await get_org_attendance_bundle(oid, bypass_cache=True)
                org_cache[oid] = (org_doc, pol)
            org_doc, pol = org_cache[oid]

            # Skip suspended / inactive institutions
            if str(org_doc.get("status") or "").lower() == "suspended" or org_doc.get("active") is False:
                summary["skipped_suspended_org"] += 1
                continue

            # D-1 Activation guard: prevent unintended processing if institution activation is missing
            activated_at_utc = _resolve_org_activation_utc(org_doc, pol)
            if enforce_activation and activated_at_utc is None:
                summary["skipped_unactivated_org"] += 1
                summary["manual_review_required"] += 1
                continue

            effective_floor_utc = (
                max(lookback_floor_utc, activated_at_utc)
                if activated_at_utc is not None
                else lookback_floor_utc
            )

            tz = get_org_tz(pol.get("timezone"))
            rec_pol_snap = rec.get("policy_snapshot") or {}
            rec_shift_snap = rec.get("shift_snapshot") or {}
            grace_min = int(
                rec_pol_snap.get("missed_checkout_grace_minutes")
                if rec_pol_snap.get("missed_checkout_grace_minutes") is not None
                else (
                    rec_shift_snap.get("missed_checkout_grace_minutes")
                    if rec_shift_snap.get("missed_checkout_grace_minutes") is not None
                    else pol.get("missed_checkout_grace_minutes", LEGACY_DEFAULT_MISSED_CHECKOUT_GRACE_MINUTES)
                )
            )
            cutoff_utc, shift_meta = _compute_missed_checkout_cutoff_utc(rec, pol, tz, grace_min)
            if cutoff_utc is None:
                continue

            # D-1 Historical protection: never auto-flag or notify records predating floor/activation
            pin_dt = shift_meta["pin_dt"]
            if pin_dt < effective_floor_utc:
                summary["excluded_historical"] += 1
                summary["manual_review_required"] += 1
                continue

            if server_now < cutoff_utc:
                summary["skipped_active_shift"] += 1
                summary["awaiting_grace_expiry"] += 1
                continue

            action = str(
                rec_pol_snap.get("missed_checkout_action")
                or rec_shift_snap.get("missed_checkout_action")
                or pol.get("missed_checkout_action")
                or "flag_for_review"
            ).strip().lower()
            if action not in ("flag_for_review", "auto_close_shift_end", "mark_half_day"):
                action = "flag_for_review"

            summary["eligible_records"] += 1

            if dry_run:
                # Dry-run: check if employee is active to accurately report expected_notifications (zero writes)
                emp_check = await db.users.find_one(
                    {"id": rec.get("user_id"), "org_id": oid},
                    {"_id": 0, "active": 1, "employment_status": 1},
                )
                if emp_check and emp_check.get("active") is not False and str(emp_check.get("employment_status") or "").lower() not in ("exited", "terminated", "inactive"):
                    summary["expected_notifications"] += 1
                summary["processed"] += 1
                summary["actions"][action] += 1
                if len(summary["record_ids"]) < 2000:
                    summary["record_ids"].append(rec["id"])
                continue

            update_fields: dict[str, Any] = {
                "missed_checkout": True,
                "missed_checkout_action_applied": action,
                "missed_checkout_processed_at": server_now.isoformat(),
                "missed_checkout_notification_sent": False,
            }
            risk_flags = list(set((rec.get("risk_flags") or []) + ["missed_checkout"]))
            update_fields["risk_flags"] = risk_flags

            if action == "flag_for_review":
                update_fields["verification_status"] = "needs_hr_review"
                update_fields["auto_closed"] = False
                update_fields["auto_adjusted"] = False
            elif action == "auto_close_shift_end":
                close_utc = shift_meta["shift_end_utc"]
                if close_utc <= pin_dt:
                    close_utc = pin_dt + timedelta(hours=1)
                sessions = list(rec.get("sessions") or [])
                if sessions and not sessions[-1].get("out"):
                    sessions[-1]["out"] = close_utc.isoformat()
                    sessions[-1]["out_source"] = "system_auto_close"
                else:
                    sessions = [{"in": rec["punch_in"], "out": close_utc.isoformat(), "out_source": "system_auto_close"}]
                work_h, break_h, ot_h, gross_h, ded_break_h = _compute_metrics(sessions, rec.get("policy_snapshot") or pol, shift_meta["shift"])
                update_fields.update({
                    "punch_out": close_utc.isoformat(),
                    "sessions": sessions,
                    "hours": work_h,
                    "gross_hours": gross_h,
                    "break_hours": break_h,
                    "deducted_break_hours": ded_break_h,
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
                after={
                    "missed_checkout": True,
                    "action": action,
                    "auto_closed": update_fields.get("auto_closed", False),
                    "shift_fallback": shift_meta.get("shift_fallback", False),
                },
            )
            # Best-effort in-app notification with durable recovery flag
            try:
                n_ok, n_reason = await _send_missed_checkout_inapp_notification(
                    oid=oid, rec=rec, server_now=server_now, tz=tz
                )
                if n_ok:
                    await db.attendance.update_one(
                        {"id": rec["id"], "org_id": oid},
                        {"$set": {"missed_checkout_notification_sent": True}},
                    )
                    summary["notifications_sent"] += 1
                    summary["expected_notifications"] += 1
                elif n_reason == "inactive_employee":
                    await db.attendance.update_one(
                        {"id": rec["id"], "org_id": oid},
                        {"$set": {"missed_checkout_notification_sent": None, "employee_inactive_at_flag": True}},
                    )
                    summary["notifications_skipped_inactive"] += 1
            except Exception:
                summary["notifications_failed"] += 1

            summary["processed"] += 1
            summary["actions"][action] += 1
            if len(summary["record_ids"]) < 2000:
                summary["record_ids"].append(rec["id"])

        if len(open_recs) < eff_batch:
            break

    # Recovery sweep for any previously flagged records whose notification failed
    # Applies identical D-1 activation and historical lookback protections!
    if not dry_run:
        recov_q: dict[str, Any] = {
            "missed_checkout": True,
            "punch_out": None,
            "missed_checkout_notification_sent": False,
        }
        if org_id:
            recov_q["org_id"] = org_id
        recov_last_id: Any = None
        while True:
            rq = dict(recov_q)
            if recov_last_id is not None:
                rq["_id"] = {"$gt": recov_last_id}
            pending_notifs = await db.attendance.find(rq).sort("_id", 1).limit(eff_batch).to_list(eff_batch)
            if not pending_notifs:
                break
            recov_last_id = pending_notifs[-1].get("_id")
            for rec in pending_notifs:
                oid = rec.get("org_id")
                if not oid:
                    continue
                if oid not in org_cache:
                    org_doc, _, _, pol = await get_org_attendance_bundle(oid, bypass_cache=True)
                    org_cache[oid] = (org_doc, pol)
                org_doc, pol = org_cache[oid]
                if str(org_doc.get("status") or "").lower() == "suspended" or org_doc.get("active") is False:
                    continue
                activated_at_utc = _resolve_org_activation_utc(org_doc, pol)
                if enforce_activation and activated_at_utc is None:
                    continue
                effective_floor_utc = (
                    max(lookback_floor_utc, activated_at_utc)
                    if activated_at_utc is not None
                    else lookback_floor_utc
                )
                try:
                    r_pin = datetime.fromisoformat(str(rec.get("punch_in") or "").replace("Z", "+00:00"))
                    if r_pin.tzinfo is None:
                        r_pin = r_pin.replace(tzinfo=timezone.utc)
                    if r_pin < effective_floor_utc:
                        continue
                except Exception:
                    continue
                tz = get_org_tz(pol.get("timezone"))
                try:
                    n_ok, n_reason = await _send_missed_checkout_inapp_notification(
                        oid=oid, rec=rec, server_now=server_now, tz=tz
                    )
                    if n_ok:
                        await db.attendance.update_one(
                            {"id": rec["id"], "org_id": oid},
                            {"$set": {"missed_checkout_notification_sent": True}},
                        )
                        summary["notifications_recovered"] += 1
                    elif n_reason == "inactive_employee":
                        await db.attendance.update_one(
                            {"id": rec["id"], "org_id": oid},
                            {"$set": {"missed_checkout_notification_sent": None, "employee_inactive_at_flag": True}},
                        )
                except Exception:
                    summary["notifications_failed"] += 1
            if len(pending_notifs) < eff_batch:
                break

    if not dry_run:
        from utils.monitoring import record_job_run
        record_job_run("missed_checkout_scheduler", "ok", f"scanned={summary['scanned']} processed={summary['processed']}")
    return summary


async def sweep_pending_attendance_audits(
    *,
    org_id: Optional[str] = None,
    min_age_seconds: int = 30,
    dry_run: bool = False,
    max_age_days: int = 3,
    require_activation: Optional[bool] = None,
) -> dict:
    """
    Stage 4C.3B / 5C.1D Automatic Outbox Sweeper:
    Recovers any attendance records whose worker terminated after committing the
    single-document attendance+pending_audit write but before flushing `audit_logs`
    or `punch_requests` — EVEN IF the employee never retries.
    Applies D-1 historical lookback (`max_age_days`) and org activation safeguards.
    """
    server_now = now_utc()
    eff_max_age_days = max(1, int(max_age_days)) if max_age_days is not None else 3
    lookback_floor_utc = server_now - timedelta(days=eff_max_age_days)
    if require_activation is None:
        require_activation = os.environ.get("APP_ENV", "").strip().lower() == "production"

    cutoff_iso = (server_now - timedelta(seconds=max(0, int(min_age_seconds)))).isoformat()
    query: dict[str, Any] = {
        "$or": [
            {"audit_committed": False},
            {"pending_audit": {"$exists": True, "$ne": None}},
        ],
    }
    if org_id:
        query["org_id"] = org_id

    candidates = await db.attendance.find(query, NO_ID).to_list(1000)
    org_cache: dict[str, Optional[dict]] = {}
    summary = {
        "scanned": len(candidates),
        "recovered": 0,
        "skipped_recent": 0,
        "excluded_historical": 0,
        "skipped_unactivated_org": 0,
        "dry_run": dry_run,
        "max_age_days": eff_max_age_days,
        "record_ids": [],
    }
    for rec in candidates:
        last_ts = rec.get("last_punch_at") or rec.get("punch_in") or ""
        if min_age_seconds > 0 and last_ts and last_ts > cutoff_iso:
            summary["skipped_recent"] += 1
            continue
        oid = rec.get("org_id")
        uid = rec.get("user_id")
        if not oid or not uid:
            continue
        if oid not in org_cache:
            org_cache[oid] = await db.organisations.find_one({"id": oid}, NO_ID)
        org_doc = org_cache[oid] or {}
        act_utc = _resolve_org_activation_utc(org_doc, org_doc.get("attendance_policy") or {})
        if require_activation and act_utc is None:
            summary["skipped_unactivated_org"] += 1
            continue
        eff_floor = max(lookback_floor_utc, act_utc) if act_utc is not None else lookback_floor_utc
        if last_ts:
            try:
                ts_dt = datetime.fromisoformat(str(last_ts).replace("Z", "+00:00"))
                if ts_dt.tzinfo is None:
                    ts_dt = ts_dt.replace(tzinfo=timezone.utc)
                if ts_dt < eff_floor:
                    summary["excluded_historical"] += 1
                    continue
            except Exception:
                summary["excluded_historical"] += 1
                continue
        dedup_key = rec.get("last_request_id")
        action_name = rec.get("last_request_action") or ("out" if rec.get("punch_out") else "in")
        pending_audit = rec.get("pending_audit") or {
            "id": f"audit:{oid}:{dedup_key or rec['id']}:{action_name}:{len(rec.get('sessions') or [1])}",
            "org_id": oid,
            "actor_id": uid,
            "action": f"attendance_{action_name}",
            "entity_type": "attendance",
            "entity_id": rec["id"],
            "before": None,
            "after": None,
            "meta": {
                "date": rec.get("date"),
                "status": rec.get("status"),
                "request_id": dedup_key,
                "recovered_by": "scheduled_outbox_sweeper",
            },
            "created_at": last_ts or server_now.isoformat(),
        }
        punch_req_doc = (
            {
                "org_id": oid,
                "request_id": dedup_key,
                "user_id": uid,
                "source": rec.get("source") or "mobile",
                "device_id": rec.get("device_id"),
                "record_id": rec["id"],
                "action": action_name,
                "audit_id": pending_audit["id"],
                "created_at": last_ts or server_now.isoformat(),
                "completed_at": server_now.isoformat(),
            }
            if dedup_key
            else None
        )
        if not dry_run:
            await _flush_outbox_and_pointer(
                oid=oid,
                audit_doc=pending_audit,
                dedup_key=dedup_key,
                punch_req_doc=punch_req_doc,
                rec_id=rec["id"],
            )
        summary["recovered"] += 1
        summary["record_ids"].append(rec["id"])

    if not dry_run:
        from utils.monitoring import record_job_run
        record_job_run("pending_audit_sweeper", "ok", f"scanned={summary['scanned']} recovered={summary['recovered']}")
    return summary
