import csv
import hashlib
import io
import math
from datetime import date, datetime, timedelta, timezone
from typing import List, Literal, Optional

from fastapi import APIRouter, Depends, Header, HTTPException, Query, Request
from fastapi.responses import Response
from pydantic import BaseModel, Field

from core import (
    DEFAULT_ATTENDANCE_METHODS,
    DEFAULT_ATTENDANCE_POLICY,
    IST,
    NO_ID,
    current_user,
    db,
    decrypt_biometric,
    encrypt_biometric,
    haversine_m,
    new_id,
    now_utc,
    org_filter,
    org_id_of,
    point_in_polygon,
    record_audit,
    require_org_admin,
    resolve_user_or_rt,
    sign_qr_payload,
    today_ist,
    verify_qr_payload,
)

from services.attendance_service import enforce_attendance_channel, get_org_attendance_bundle

router = APIRouter()

# ================================================================ Geofences


class GeofenceIn(BaseModel):
    name: str = Field(..., min_length=2, max_length=120)
    branch_id: Optional[str] = None
    building: str = Field(default="", max_length=100)
    fence_type: Literal["circle", "polygon"] = "circle"
    lat: Optional[float] = None
    lng: Optional[float] = None
    radius_m: int = Field(default=300, ge=20, le=50000)
    polygon: List[List[float]] = Field(default_factory=list)  # [[lat, lng], ...]
    scope: Literal["branch", "department", "employee", "temporary", "on_duty"] = "branch"
    department_ids: List[str] = Field(default_factory=list)
    employee_ids: List[str] = Field(default_factory=list)
    temporary: bool = False
    valid_from: Optional[str] = None
    valid_to: Optional[str] = None
    on_duty: bool = False
    active: bool = True


async def _active_geofences_for(user: dict) -> List[dict]:
    oid = org_id_of(user)
    today = today_ist().isoformat()
    fences = await db.geofences.find({"org_id": oid, "active": True}, NO_ID).to_list(500)
    applicable = []
    for f in fences:
        if f.get("temporary"):
            if f.get("valid_from") and today < f["valid_from"]:
                continue
            if f.get("valid_to") and today > f["valid_to"]:
                continue
        scope = f.get("scope", "branch")
        if scope == "employee" and user["id"] not in (f.get("employee_ids") or []):
            continue
        if scope == "department" and user.get("department") not in (f.get("department_ids") or []):
            continue
        if scope == "branch" and f.get("branch_id") and user.get("office_id") and f["branch_id"] != user.get("office_id"):
            # Still allow if org only has branch fences matching user's branch; skip other branches unless user is assigned
            continue
        applicable.append(f)
    if not applicable:
        # Fallback to all active org fences
        applicable = fences
    return applicable


def _evaluate_geofence(lat: float, lng: float, fences: List[dict]) -> dict:
    best_dist = None
    matched = None
    for f in fences:
        if f.get("fence_type") == "polygon" and len(f.get("polygon") or []) >= 3:
            if point_in_polygon(lat, lng, f["polygon"]):
                return {"inside": True, "fence": f, "distance_m": 0}
        elif f.get("lat") is not None and f.get("lng") is not None:
            d = round(haversine_m(lat, lng, f["lat"], f["lng"]))
            if best_dist is None or d < best_dist:
                best_dist = d
                matched = f
            if d <= f.get("radius_m", 300):
                return {"inside": True, "fence": f, "distance_m": d}
    return {"inside": False, "fence": matched, "distance_m": best_dist}


@router.get("/org-admin/geofences")
async def list_geofences(user: dict = Depends(current_user)):
    return await db.geofences.find(org_filter(user), NO_ID).sort("created_at", -1).to_list(500)


@router.get("/geofences/mine")
async def my_geofences(user: dict = Depends(current_user)):
    return await _active_geofences_for(user)


@router.post("/org-admin/geofences")
async def create_geofence(body: GeofenceIn, user: dict = Depends(require_org_admin())):
    if body.fence_type == "circle" and (body.lat is None or body.lng is None):
        raise HTTPException(400, "Circular geofence requires lat and lng")
    if body.fence_type == "polygon" and len(body.polygon) < 3:
        raise HTTPException(400, "Polygon geofence requires at least 3 [lat, lng] vertices")
    doc = {"id": new_id(), "org_id": org_id_of(user), **body.model_dump(), "created_at": now_utc().isoformat()}
    await db.geofences.insert_one(dict(doc))
    return {k: v for k, v in doc.items() if k != "_id"}


@router.put("/org-admin/geofences/{gid}")
async def update_geofence(gid: str, body: GeofenceIn, user: dict = Depends(require_org_admin())):
    res = await db.geofences.update_one(org_filter(user, {"id": gid}), {"$set": body.model_dump()})
    if not res.matched_count:
        raise HTTPException(404, "Geofence not found")
    return await db.geofences.find_one({"id": gid}, NO_ID)


@router.delete("/org-admin/geofences/{gid}")
async def delete_geofence(gid: str, user: dict = Depends(require_org_admin())):
    res = await db.geofences.delete_one(org_filter(user, {"id": gid}))
    if not res.deleted_count:
        raise HTTPException(404, "Geofence not found")
    return {"ok": True}


# ================================================================ Dynamic QR


@router.get("/org-admin/qr-token")
async def get_dynamic_qr_token(branch_id: str = "hq", user: dict = Depends(require_org_admin())):
    oid = org_id_of(user)
    window_ts = int(now_utc().timestamp())
    token = sign_qr_payload(oid, branch_id, window_ts)
    return {"qr_token": token, "org_id": oid, "branch_id": branch_id, "issued_at": window_ts, "expires_in_sec": 60}


# ================================================================ Smart Attendance Punch


class SmartPunchIn(BaseModel):
    method: Literal[
        "gps",
        "geofence",
        "selfie",
        "face_verification",
        "dynamic_qr",
        "manual_approval",
        "on_duty",
        "wfh",
    ] = "geofence"
    action: Literal["auto", "in", "out"] = "auto"
    request_id: Optional[str] = Field(default=None, max_length=100)
    lat: Optional[float] = None
    lng: Optional[float] = None
    accuracy_m: Optional[float] = None
    is_mocked: Optional[bool] = None
    selfie_url: Optional[str] = None
    qr_token: Optional[str] = None
    face_verification_id: Optional[str] = None
    notes: str = Field(default="", max_length=300)
    request_manual_fallback: bool = False


async def _org_config(oid: str) -> tuple[dict, dict, dict]:
    org = await db.organisations.find_one({"id": oid}, NO_ID)
    methods = {**DEFAULT_ATTENDANCE_METHODS, **((org or {}).get("attendance_methods") or {})}
    policy = {**DEFAULT_ATTENDANCE_POLICY, **((org or {}).get("attendance_policy") or {})}
    return (org or {"id": oid, "name": "Clock-iN"}), methods, policy


async def _shift_for(user: dict) -> dict:
    oid = org_id_of(user)
    if user.get("shift_id"):
        s = await db.shifts.find_one({"org_id": oid, "id": user["shift_id"]}, NO_ID)
        if s:
            return s
    s = await db.shifts.find_one({"org_id": oid, "is_default": True}, NO_ID)
    if s:
        return s
    legacy = await db.settings.find_one({"id": f"shift:{oid}"}, NO_ID) or await db.settings.find_one({"id": "shift"}, NO_ID)
    return legacy or {"name": "General Shift", "shift_start": "09:30", "shift_end": "18:30", "grace_minutes": 15, "break_minutes": 60}


def _compute_sessions_metrics(sessions: list[dict], policy: dict) -> tuple[float, float, float]:
    """Returns (working_hours, break_hours, overtime_hours)."""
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
    work_h = round(work_sec / 3600, 2)
    break_h = round(break_sec / 3600, 2)
    ot_after = float(policy.get("overtime_after_hours", 9.0))
    ot_h = round(max(0.0, work_h - ot_after), 2)
    return work_h, break_h, ot_h


def _parse_hhmm(hhmm: str) -> tuple[int, int]:
    h, m = hhmm.split(":")
    return int(h), int(m)


def compute_shift_window(local_dt: datetime, shift: dict) -> dict:
    """
    Determine the scheduled shift start/end timestamps (tz-aware) and attendance business date.
    For overnight shifts (e.g. 22:00 -> 06:00), punches after midnight before shift_end (+ grace/extension)
    belong to the previous calendar day's shift start business date.
    """
    sh, sm = _parse_hhmm(shift.get("shift_start", "09:30"))
    eh, em = _parse_hhmm(shift.get("shift_end", "18:30"))
    start_min = sh * 60 + sm
    end_min = eh * 60 + em
    is_overnight = end_min <= start_min
    cur_min = local_dt.hour * 60 + local_dt.minute
    tz = local_dt.tzinfo or IST

    if is_overnight and cur_min < start_min - 120:
        # Post-midnight portion of yesterday's overnight shift
        biz_date = local_dt.date() - timedelta(days=1)
    else:
        biz_date = local_dt.date()

    shift_start_dt = datetime(biz_date.year, biz_date.month, biz_date.day, sh, sm, tzinfo=tz)
    end_date = biz_date + timedelta(days=1) if is_overnight else biz_date
    shift_end_dt = datetime(end_date.year, end_date.month, end_date.day, eh, em, tzinfo=tz)
    return {
        "business_date": biz_date.isoformat(),
        "is_overnight": is_overnight,
        "shift_start_dt": shift_start_dt,
        "shift_end_dt": shift_end_dt,
        "grace_minutes": int(shift.get("grace_minutes", 15)),
    }


async def _find_open_attendance_record(oid: str, user_id: str, business_date: str) -> Optional[dict]:
    """Find an open attendance record (punch_out is None) for business_date or the most recent open session."""
    rec = await db.attendance.find_one({"org_id": oid, "user_id": user_id, "punch_out": None}, NO_ID, sort=[("date", -1)])
    if rec:
        return rec
    return await db.attendance.find_one({"org_id": oid, "user_id": user_id, "date": business_date}, NO_ID)


@router.post("/attendance/smart-punch")
async def smart_punch(body: SmartPunchIn, user: dict = Depends(current_user)):
    """Unified onto authoritative attendance_service.record_unified_punch (Stage 4B.2)."""
    from services.attendance_service import record_unified_punch
    oid = org_id_of(user)
    if body.method == "dynamic_qr":
        if not body.qr_token:
            raise HTTPException(400, "QR token is required for QR attendance")
        if not verify_qr_payload(body.qr_token, oid):
            raise HTTPException(400, "Invalid or expired QR attendance token")
    return await record_unified_punch(
        oid=oid,
        user=user,
        action=body.action,
        source="mobile",
        method=body.method,
        request_id=body.request_id,
        device_id=getattr(body, "device_id", None),
        lat=body.lat,
        lng=body.lng,
        accuracy_m=body.accuracy_m,
        is_mocked=bool(body.is_mocked),
        selfie_path=body.selfie_url,
        notes=getattr(body, "notes", None),
    )


async def _legacy_smart_punch_unused(body: SmartPunchIn, user: dict):
    oid = org_id_of(user)
    org, cfg, methods, policy = await get_org_attendance_bundle(oid, user.get("office_id"))
    enforce_attendance_channel(cfg, methods, "mobile", body.method)

    # Anti-replay check using unique request_id
    if body.request_id:
        existing_req = await db.punch_requests.find_one({"org_id": oid, "request_id": body.request_id})
        if existing_req:
            raise HTTPException(409, "Duplicate or replayed attendance request detected")

    if not methods.get(body.method, False):
        raise HTTPException(403, f"Attendance method '{body.method}' is disabled by your organisation")

    server_now = now_utc()
    local_now = server_now.astimezone(IST)
    shift = await _shift_for(user)
    win = compute_shift_window(local_now, shift)
    today_key = win["business_date"]

    rec = await _find_open_attendance_record(oid, user["id"], today_key)
    sessions = list((rec or {}).get("sessions") or [])
    if rec and not sessions and rec.get("punch_in"):
        sessions = [{"in": rec["punch_in"], "out": rec.get("punch_out"), "method": rec.get("mode", "office")}]

    open_session = sessions[-1] if sessions and not sessions[-1].get("out") else None
    action = body.action
    if action == "auto":
        action = "out" if open_session else "in"
    if action == "in" and open_session:
        raise HTTPException(409, "You already have an active check-in. Check out first.")
    if action == "out" and not open_session:
        raise HTTPException(400, "No active check-in found to check out from.")
    if action == "in" and rec and rec.get("date") == today_key and sessions and not policy.get("allow_multiple_punches", True):
        raise HTTPException(400, "Multiple check-ins per day are disabled by your organisation.")
    if action == "in" and rec and rec.get("date") != today_key:
        # Previous day's record is closed; start a fresh record for today's business_date
        rec = None
        sessions = []

    # Risk & location verification signals
    risk_flags: list[str] = []
    if body.is_mocked:
        risk_flags.append("mock_gps_signal")
    max_acc = float(policy.get("max_gps_accuracy_m", 150))
    low_accuracy = body.accuracy_m is not None and body.accuracy_m > max_acc
    if low_accuracy:
        risk_flags.append(f"low_gps_accuracy_{round(body.accuracy_m)}m")

    # Velocity / impossible travel check against last punch today
    if rec and body.lat is not None and body.lng is not None and rec.get("last_lat") is not None and rec.get("last_punch_at"):
        dt_sec = max(1.0, (now_utc() - datetime.fromisoformat(rec["last_punch_at"])).total_seconds())
        dist_m = haversine_m(body.lat, body.lng, rec["last_lat"], rec["last_lng"])
        if dist_m > 5000 and (dist_m / dt_sec) > 85:  # > ~306 km/h
            risk_flags.append("suspicious_location_jump")

    verification_status = "verified"
    distance_m = None
    matched_fence_name = None

    if body.method == "geofence" and action == "in":
        if body.lat is None or body.lng is None:
            raise HTTPException(400, "Location coordinates are required for geo-fence attendance")
        if low_accuracy and not body.request_manual_fallback:
            raise HTTPException(422, f"GPS accuracy ({round(body.accuracy_m)}m) is weaker than {int(max_acc)}m. Please retry or submit for manual verification.")
        fences = await _active_geofences_for(user)
        ev = _evaluate_geofence(body.lat, body.lng, fences)
        distance_m = ev["distance_m"]
        matched_fence_name = ev["fence"]["name"] if ev["fence"] else None
        if not ev["inside"]:
            if body.request_manual_fallback:
                verification_status = "pending_verification"
                risk_flags.append("outside_geofence_manual_fallback")
            else:
                raise HTTPException(400, f"You are outside authorised workplace boundaries ({distance_m}m away). Retry or request manual verification.")
        elif low_accuracy:
            verification_status = "pending_verification"
    elif body.method == "gps":
        if body.lat is None or body.lng is None:
            raise HTTPException(400, "GPS coordinates are required")
        if low_accuracy:
            verification_status = "pending_verification"
    elif body.method == "dynamic_qr":
        if not body.qr_token:
            raise HTTPException(400, "Dynamic QR token is required")
        qr_info = verify_qr_payload(body.qr_token, oid)
        if not qr_info:
            raise HTTPException(400, "QR code is invalid or expired. Scan the latest QR displayed at your workplace.")
        matched_fence_name = f"QR · {qr_info['branch_id']}"
    elif body.method == "selfie":
        if not body.selfie_url:
            raise HTTPException(400, "Selfie photo is required for selfie attendance")
        from storage import claim_internal_file_reference
        await claim_internal_file_reference(
            db, oid, body.selfie_url, ref_kind="attendance_selfie", owner_id=user["id"], mark_purpose="attendance_selfie", require_db_record=False
        )
    elif body.method == "face_verification":
        if not body.face_verification_id:
            raise HTTPException(400, "Complete face verification first or use an alternative method")
        fv = await db.face_verifications.find_one({"id": body.face_verification_id, "user_id": user["id"], "org_id": oid}, NO_ID)
        if not fv or fv.get("status") not in ("verified", "pending_review"):
            raise HTTPException(400, "Face verification record not found or rejected")
        if fv["status"] == "pending_review":
            verification_status = "pending_verification"
    elif body.method == "manual_approval":
        verification_status = "pending_verification"

    if "mock_gps_signal" in risk_flags or "suspicious_location_jump" in risk_flags:
        verification_status = "pending_verification"

    is_late = local_now > (win["shift_start_dt"] + timedelta(minutes=win["grace_minutes"]))

    if action == "in":
        sessions.append({
            "in": server_now.isoformat(),
            "out": None,
            "method": body.method,
            "lat": body.lat,
            "lng": body.lng,
            "accuracy_m": body.accuracy_m,
            "distance_m": distance_m,
            "fence": matched_fence_name,
            "selfie_url": body.selfie_url,
            "notes": body.notes,
        })
        if verification_status == "pending_verification":
            status = "pending_verification"
        elif body.method == "on_duty":
            status = "on_duty"
        elif body.method == "wfh":
            status = "wfh"
        elif len(sessions) == 1 and is_late:
            status = "late"
        else:
            status = (rec or {}).get("status") or "present"

        work_h, break_h, ot_h = _compute_sessions_metrics(sessions, policy)
        mode = "wfh" if body.method == "wfh" else ("on_duty" if body.method == "on_duty" else "office")
        if not rec:
            rec = {
                "id": new_id(),
                "org_id": oid,
                "user_id": user["id"],
                "date": today_key,
                "punch_in": server_now.isoformat(),
                "punch_out": None,
                "mode": mode,
                "method": body.method,
                "in_lat": body.lat,
                "in_lng": body.lng,
                "in_distance_m": distance_m,
                "workplace": matched_fence_name,
                "verification_status": verification_status,
                "risk_flags": risk_flags,
                "sessions": sessions,
                "status": status,
                "hours": work_h,
                "break_hours": break_h,
                "overtime_hours": ot_h,
                "early_departure": False,
                "regularized": False,
                "last_lat": body.lat,
                "last_lng": body.lng,
                "last_punch_at": server_now.isoformat(),
            }
            await db.attendance.insert_one(dict(rec))
            rec.pop("_id", None)
        else:
            all_flags = list(set((rec.get("risk_flags") or []) + risk_flags))
            await db.attendance.update_one(
                {"id": rec["id"]},
                {"$set": {
                    "sessions": sessions,
                    "punch_out": None,
                    "verification_status": verification_status if verification_status != "verified" else rec.get("verification_status", "verified"),
                    "risk_flags": all_flags,
                    "hours": work_h,
                    "break_hours": break_h,
                    "overtime_hours": ot_h,
                    "last_lat": body.lat,
                    "last_lng": body.lng,
                    "last_punch_at": server_now.isoformat(),
                }},
            )
            rec = await db.attendance.find_one({"id": rec["id"]}, NO_ID)
    else:
        sessions[-1]["out"] = server_now.isoformat()
        sessions[-1]["out_lat"] = body.lat
        sessions[-1]["out_lng"] = body.lng
        work_h, break_h, ot_h = _compute_sessions_metrics(sessions, policy)
        early_grace = int(policy.get("early_departure_grace_min", 15))
        early_dep = local_now < (win["shift_end_dt"] - timedelta(minutes=early_grace))
        half_day_h = float(policy.get("half_day_hours", 4.5))
        new_status = rec.get("status", "present")
        if new_status not in ("pending_verification", "on_duty", "wfh") and work_h < half_day_h:
            new_status = "half_day"
        all_flags = list(set((rec.get("risk_flags") or []) + risk_flags))
        await db.attendance.update_one(
            {"id": rec["id"]},
            {"$set": {
                "punch_out": server_now.isoformat(),
                "out_lat": body.lat,
                "out_lng": body.lng,
                "sessions": sessions,
                "hours": work_h,
                "break_hours": break_h,
                "overtime_hours": ot_h,
                "early_departure": early_dep,
                "status": new_status,
                "risk_flags": all_flags,
                "last_lat": body.lat,
                "last_lng": body.lng,
                "last_punch_at": server_now.isoformat(),
            }},
        )
        rec = await db.attendance.find_one({"id": rec["id"]}, NO_ID)

    if body.request_id:
        await db.punch_requests.insert_one({"org_id": oid, "request_id": body.request_id, "user_id": user["id"], "created_at": server_now.isoformat()})

    return {"action": action, "record": rec, "risk_flags": risk_flags, "verification_status": verification_status}


# ================================================================ Biometric API Integration


class BiometricPunchIn(BaseModel):
    employee_code: str
    device_id: str = Field(..., min_length=2, max_length=80)
    action: Literal["in", "out"] = "in"
    timestamp_utc: Optional[str] = None


@router.post("/integrations/biometric/punch")
async def biometric_device_punch(body: BiometricPunchIn, x_biometric_key: str = Header(default="")):
    if not x_biometric_key:
        raise HTTPException(401, "Missing X-Biometric-Key header")
    org = await db.organisations.find_one({"biometric_api_key": x_biometric_key, "status": "active"}, NO_ID)
    if not org:
        raise HTTPException(401, "Invalid biometric API key or inactive organisation")
    methods = {**DEFAULT_ATTENDANCE_METHODS, **(org.get("attendance_methods") or {})}
    if not methods.get("biometric_api"):
        raise HTTPException(403, "Biometric API integration is disabled for this organisation")
    emp = await db.users.find_one({"org_id": org["id"], "employee_code": body.employee_code.upper(), "active": True}, NO_ID)
    if not emp:
        raise HTTPException(404, f"Employee {body.employee_code} not found in organisation")

    ts = now_utc()
    today_key = ts.astimezone(IST).date().isoformat()
    rec = await db.attendance.find_one({"org_id": org["id"], "user_id": emp["id"], "date": today_key}, NO_ID)
    if body.action == "in" and not rec:
        doc = {
            "id": new_id(),
            "org_id": org["id"],
            "user_id": emp["id"],
            "date": today_key,
            "punch_in": ts.isoformat(),
            "punch_out": None,
            "mode": "office",
            "method": "biometric_api",
            "biometric_device_id": body.device_id,
            "verification_status": "verified",
            "sessions": [{"in": ts.isoformat(), "out": None, "method": "biometric_api", "device_id": body.device_id}],
            "status": "present",
            "hours": 0,
            "break_hours": 0,
            "overtime_hours": 0,
            "regularized": False,
        }
        await db.attendance.insert_one(dict(doc))
        return {"ok": True, "action": "in", "record_id": doc["id"]}
    if body.action == "out" and rec:
        hours = round((ts - datetime.fromisoformat(rec["punch_in"])).total_seconds() / 3600, 2)
        await db.attendance.update_one({"id": rec["id"]}, {"$set": {"punch_out": ts.isoformat(), "hours": hours}})
        return {"ok": True, "action": "out", "record_id": rec["id"], "hours": hours}
    return {"ok": True, "action": "noop", "message": "Record already in target state"}


# ================================================================ Face Verification


class FaceEnrolIn(BaseModel):
    descriptor: List[float] = Field(..., min_length=8, max_length=512)
    liveness_passed: bool = True
    sample_hash: str = Field(..., min_length=8, max_length=128)
    consent_given: bool = True


class FaceVerifyIn(BaseModel):
    descriptor: List[float] = Field(..., min_length=8, max_length=512)
    liveness_passed: bool = False
    liveness_challenge: str = Field(default="blink_and_turn", max_length=80)
    sample_hash: str = Field(..., min_length=8, max_length=128)
    photo_url: Optional[str] = None


class ReviewDecisionIn(BaseModel):
    action: Literal["approve", "reject"]
    comment: str = Field(default="", max_length=300)


def _cosine_similarity(a: List[float], b: List[float]) -> float:
    n = min(len(a), len(b))
    if n == 0:
        return 0.0
    dot = sum(a[i] * b[i] for i in range(n))
    na = math.sqrt(sum(a[i] * a[i] for i in range(n)))
    nb = math.sqrt(sum(b[i] * b[i] for i in range(n)))
    return round(dot / (na * nb), 4) if na and nb else 0.0


@router.get("/face/status")
async def face_enrolment_status(user: dict = Depends(current_user)):
    prof = await db.face_profiles.find_one(
        org_filter(user, {"user_id": user["id"]}),
        {"_id": 0, "id": 1, "enrolled_at": 1, "liveness_verified": 1, "duplicate_flagged": 1, "status": 1},
    )
    return {"enrolled": bool(prof), "profile": prof}


@router.post("/face/enrol")
async def enrol_face(body: FaceEnrolIn, user: dict = Depends(current_user)):
    if not body.consent_given:
        raise HTTPException(400, "Explicit employee consent is required for biometric enrolment")
    oid = org_id_of(user)
    # Check for potential duplicate identity across the organisation
    duplicate_with = None
    existing = await db.face_profiles.find({"org_id": oid, "user_id": {"$ne": user["id"]}}, NO_ID).to_list(1000)
    for other in existing:
        try:
            other_desc = decrypt_biometric(other["encrypted_template"]).get("descriptor", [])
            if _cosine_similarity(body.descriptor, other_desc) >= 0.90:
                duplicate_with = other["user_id"]
                break
        except Exception:
            continue

    encrypted = encrypt_biometric({"descriptor": body.descriptor, "sample_hash": body.sample_hash})
    doc = {
        "id": new_id(),
        "org_id": oid,
        "user_id": user["id"],
        "encrypted_template": encrypted,
        "liveness_verified": body.liveness_passed,
        "duplicate_flagged": bool(duplicate_with),
        "duplicate_user_id": duplicate_with,
        "status": "pending_review" if duplicate_with else "active",
        "enrolled_at": now_utc().isoformat(),
    }
    await db.face_profiles.replace_one({"org_id": oid, "user_id": user["id"]}, doc, upsert=True)
    await record_audit(oid, user["id"], "face_enrolled", "face_profile", doc["id"], after={"duplicate_flagged": bool(duplicate_with)})
    return {"ok": True, "status": doc["status"], "duplicate_flagged": bool(duplicate_with)}


@router.post("/face/verify")
async def verify_face(body: FaceVerifyIn, user: dict = Depends(current_user)):
    oid = org_id_of(user)
    _, _, policy = await _org_config(oid)
    prof = await db.face_profiles.find_one({"org_id": oid, "user_id": user["id"]}, NO_ID)
    if not prof:
        raise HTTPException(400, "Face profile is not enrolled yet. Please enrol or use a non-biometric attendance method.")

    # Photo replay check: reject identical sample_hash reused from previous verification
    replay = await db.face_verifications.find_one({"org_id": oid, "user_id": user["id"], "sample_hash": body.sample_hash})
    flags = []
    if replay:
        flags.append("possible_photo_replay")
    if policy.get("require_liveness", True) and not body.liveness_passed:
        flags.append("liveness_failed")

    stored = decrypt_biometric(prof["encrypted_template"])
    score = _cosine_similarity(body.descriptor, stored.get("descriptor", []))
    threshold = float(policy.get("face_match_threshold", 0.78))
    matched = score >= threshold and not flags
    status = "verified" if matched else "pending_review"

    vdoc = {
        "id": new_id(),
        "org_id": oid,
        "user_id": user["id"],
        "similarity_score": score,
        "threshold": threshold,
        "liveness_passed": body.liveness_passed,
        "liveness_challenge": body.liveness_challenge,
        "sample_hash": body.sample_hash,
        "photo_url": body.photo_url,
        "flags": flags,
        "status": status,
        "created_at": now_utc().isoformat(),
    }
    await db.face_verifications.insert_one(dict(vdoc))
    return {"verification_id": vdoc["id"], "status": status, "similarity_score": score, "threshold": threshold, "flags": flags}


@router.get("/org-admin/face-reviews")
async def list_face_reviews(user: dict = Depends(require_org_admin())):
    items = await db.face_verifications.find(org_filter(user, {"status": "pending_review"}), NO_ID).sort("created_at", -1).to_list(100)
    uids = list({x["user_id"] for x in items})
    users = {u["id"]: u for u in await db.users.find({"id": {"$in": uids}}, {"_id": 0, "id": 1, "name": 1, "employee_code": 1}).to_list(200)}
    return [{**x, "employee": users.get(x["user_id"], {})} for x in items]


@router.post("/org-admin/face-reviews/{vid}")
async def review_face_verification(vid: str, body: ReviewDecisionIn, user: dict = Depends(require_org_admin())):
    item = await db.face_verifications.find_one(org_filter(user, {"id": vid}), NO_ID)
    if not item:
        raise HTTPException(404, "Face verification record not found")
    new_st = "verified" if body.action == "approve" else "rejected"
    await db.face_verifications.update_one({"id": vid}, {"$set": {"status": new_st, "reviewed_by": user["id"], "review_comment": body.comment, "reviewed_at": now_utc().isoformat()}})
    return {"ok": True, "status": new_st}


# ================================================================ Offline Attendance Sync


class OfflineAttendanceItemIn(BaseModel):
    request_id: str = Field(..., min_length=4, max_length=100)
    action: Literal["in", "out"] = "in"
    method: str = "geofence"
    device_timestamp: str  # ISO UTC string from device
    lat: Optional[float] = None
    lng: Optional[float] = None
    accuracy_m: Optional[float] = None
    evidence_url: Optional[str] = None
    notes: str = Field(default="", max_length=300)


class OfflineSyncBatchIn(BaseModel):
    records: List[OfflineAttendanceItemIn] = Field(..., min_length=1, max_length=50)


@router.post("/attendance/offline-sync")
async def sync_offline_attendance(body: OfflineSyncBatchIn, user: dict = Depends(current_user)):
    oid = org_id_of(user)
    _, _, policy = await _org_config(oid)
    max_delay_h = float(policy.get("offline_max_sync_delay_hours", 12))
    server_now = now_utc()
    results = []

    for item in body.records:
        existing = await db.offline_attendance.find_one({"org_id": oid, "request_id": item.request_id}, NO_ID)
        if existing:
            results.append({"request_id": item.request_id, "status": "duplicate", "flags": ["duplicate_request_id"]})
            continue
        flags = []
        try:
            dev_dt = datetime.fromisoformat(item.device_timestamp.replace("Z", "+00:00"))
            if dev_dt.tzinfo is None:
                dev_dt = dev_dt.replace(tzinfo=timezone.utc)
        except Exception:
            dev_dt = server_now
            flags.append("invalid_device_timestamp")

        diff_h = (server_now - dev_dt).total_seconds() / 3600.0
        if diff_h < -0.15:  # Device clock > 9 mins in the future
            flags.append("future_timestamp_anomaly")
        if diff_h > max_delay_h:
            flags.append(f"excessive_sync_delay_{round(diff_h, 1)}h")
        if item.accuracy_m is not None and item.accuracy_m > float(policy.get("max_gps_accuracy_m", 150)):
            flags.append("low_gps_accuracy")

        off_id = new_id()
        if item.evidence_url:
            from storage import claim_internal_file_reference, release_internal_file_reference
            await claim_internal_file_reference(
                db, oid, item.evidence_url, ref_kind="attendance_selfie", ref_id=off_id, owner_id=user["id"], mark_purpose="attendance_selfie", require_db_record=False
            )
        doc = {
            "id": off_id,
            "org_id": oid,
            "user_id": user["id"],
            "request_id": item.request_id,
            "action": item.action,
            "method": item.method,
            "device_timestamp": dev_dt.isoformat(),
            "server_received_at": server_now.isoformat(),
            "lat": item.lat,
            "lng": item.lng,
            "accuracy_m": item.accuracy_m,
            "evidence_url": item.evidence_url,
            "notes": item.notes,
            "flags": flags,
            "status": "pending_verification",
            "date": dev_dt.astimezone(IST).date().isoformat(),
        }
        try:
            await db.offline_attendance.insert_one(dict(doc))
        except Exception:
            if item.evidence_url:
                if not await db.offline_attendance.find_one({"id": off_id, "org_id": oid}, {"_id": 0, "id": 1}):
                    await release_internal_file_reference(db, oid, item.evidence_url, ref_kind="attendance_selfie", ref_id=off_id)
            raise
        results.append({"request_id": item.request_id, "id": doc["id"], "status": "pending_verification", "flags": flags})

    return {"synced": len(results), "results": results}


@router.get("/attendance/offline-pending")
async def my_offline_pending(user: dict = Depends(current_user)):
    return await db.offline_attendance.find(org_filter(user, {"user_id": user["id"]}), NO_ID).sort("server_received_at", -1).to_list(50)


@router.get("/org-admin/offline-reviews")
async def list_offline_reviews(user: dict = Depends(require_org_admin())):
    items = await db.offline_attendance.find(org_filter(user, {"status": "pending_verification"}), NO_ID).sort("server_received_at", -1).to_list(200)
    uids = list({x["user_id"] for x in items})
    users = {u["id"]: u for u in await db.users.find({"id": {"$in": uids}}, {"_id": 0, "id": 1, "name": 1, "employee_code": 1}).to_list(200)}
    return [{**x, "employee": users.get(x["user_id"], {})} for x in items]


@router.post("/org-admin/offline-reviews/{rid}")
async def review_offline_attendance(rid: str, body: ReviewDecisionIn, user: dict = Depends(require_org_admin())):
    item = await db.offline_attendance.find_one(org_filter(user, {"id": rid}), NO_ID)
    if not item or item["status"] != "pending_verification":
        raise HTTPException(404, "Offline record not found or already reviewed")
    new_st = "approved" if body.action == "approve" else "rejected"
    if new_st == "approved":
        d_key = item["date"]
        existing = await db.attendance.find_one({"org_id": item["org_id"], "user_id": item["user_id"], "date": d_key}, NO_ID)
        if item["action"] == "in" and not existing:
            await db.attendance.insert_one({
                "id": new_id(),
                "org_id": item["org_id"],
                "user_id": item["user_id"],
                "date": d_key,
                "punch_in": item["device_timestamp"],
                "punch_out": None,
                "mode": "office",
                "method": f"offline:{item['method']}",
                "in_lat": item.get("lat"),
                "in_lng": item.get("lng"),
                "verification_status": "verified",
                "status": "present",
                "hours": 0,
                "break_hours": 0,
                "overtime_hours": 0,
                "regularized": False,
            })
        elif item["action"] == "out" and existing:
            pin = datetime.fromisoformat(existing["punch_in"])
            pout = datetime.fromisoformat(item["device_timestamp"])
            hours = round(max(0.0, (pout - pin).total_seconds() / 3600), 2)
            await db.attendance.update_one({"id": existing["id"]}, {"$set": {"punch_out": item["device_timestamp"], "hours": hours}})
    await db.offline_attendance.update_one({"id": rid}, {"$set": {"status": new_st, "reviewed_by": user["id"], "review_comment": body.comment, "reviewed_at": now_utc().isoformat()}})
    return {"ok": True, "status": new_st}


# ================================================================ Attendance Report Export & Audit History


@router.get("/attendance/report")
async def download_attendance_report(request: Request, month: str = Query(..., pattern=r"^\d{4}-\d{2}$")):
    user = await resolve_user_or_rt(request, scope="attendance_report")
    y, m = map(int, month.split("-"))
    first = date(y, m, 1)
    last = date(y + (m // 12), (m % 12) + 1, 1) - timedelta(days=1)
    recs = await db.attendance.find(
        org_filter(user, {"user_id": user["id"], "date": {"$gte": first.isoformat(), "$lte": last.isoformat()}}),
        NO_ID,
    ).sort("date", 1).to_list(40)
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(["Date", "Status", "Method", "Mode", "Check-in (UTC)", "Check-out (UTC)", "Working Hours", "Break Hours", "Overtime Hours", "Verification", "Regularized"])
    for r in recs:
        w.writerow([
            r.get("date", ""),
            r.get("status", ""),
            r.get("method", r.get("mode", "")),
            r.get("mode", ""),
            r.get("punch_in", ""),
            r.get("punch_out", ""),
            r.get("hours", 0),
            r.get("break_hours", 0),
            r.get("overtime_hours", 0),
            r.get("verification_status", "verified"),
            "Yes" if r.get("regularized") else "No",
        ])
    return Response(
        content=buf.getvalue(),
        media_type="text/csv",
        headers={"Content-Disposition": f'attachment; filename="clockin_attendance_{month}.csv"'},
    )


@router.get("/attendance/regularizations/{rid}/audit")
async def regularization_audit_history(rid: str, user: dict = Depends(current_user)):
    reg = await db.regularizations.find_one(org_filter(user, {"id": rid}), NO_ID)
    if not reg:
        raise HTTPException(404, "Regularisation request not found")
    if user["role"] == "employee" and reg["user_id"] != user["id"]:
        raise HTTPException(403, "Access denied")
    if user["role"] == "hod" and reg["user_id"] != user["id"]:
        emp_doc = await db.users.find_one(org_filter(user, {"id": reg["user_id"]}), {"_id": 0, "department": 1})
        if not emp_doc or emp_doc.get("department") != user.get("department"):
            raise HTTPException(403, "Access denied: employee is outside your department")
    logs = await db.audit_logs.find(org_filter(user, {"entity_type": "regularization", "entity_id": rid}), NO_ID).sort("created_at", -1).to_list(50)
    return {"regularization": reg, "audit_history": reg.get("audit_history") or [], "audit_logs": logs}
