"""
Clock-In Stage 3 Router — Institutional Management, Biometric Hardware, Policies,
Shift Rosters, Optional Education Features, Approval Workflows, Privacy & Super Admin Health.
Covers Parts B, D, E, F, G, H, I, J, K.
"""
from __future__ import annotations

import hashlib
import hmac
import secrets
from datetime import date, datetime, timedelta
from typing import Any, Literal, Optional

from fastapi import APIRouter, Depends, Header, HTTPException, Query
from pydantic import BaseModel, Field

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
    get_org_attendance_bundle,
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


# ========================================================================
# PART D — BIOMETRIC HARDWARE INTEGRATION & PROTOCOL ADAPTERS
# ========================================================================

BIOMETRIC_ADAPTERS = [
    {
        "id": "generic_json",
        "vendor": "Generic HTTP/JSON Push",
        "protocol": "REST JSON over HTTPS",
        "hardware_verified": False,
        "notes": "Standard JSON push schema for gateways and middleware.",
    },
    {
        "id": "essl_adms",
        "vendor": "eSSL (ADMS / Push Protocol)",
        "protocol": "ADMS HTTP Push (translated JSON payload)",
        "hardware_verified": False,
        "notes": "Protocol adapter implemented; requires physical eSSL device testing before claiming vendor certification.",
    },
    {
        "id": "zkteco_push",
        "vendor": "ZKTeco (ICLOCK / Push SDK)",
        "protocol": "ICLOCK Push (translated JSON payload)",
        "hardware_verified": False,
        "notes": "Protocol adapter implemented; requires physical ZKTeco device testing before claiming vendor certification.",
    },
    {
        "id": "matrix_cosec",
        "vendor": "Matrix COSEC",
        "protocol": "COSEC Integration API JSON",
        "hardware_verified": False,
        "notes": "Protocol adapter implemented; requires physical Matrix COSEC testing before claiming vendor certification.",
    },
]


def _hash_secret(secret: str) -> str:
    return hashlib.sha256(secret.encode()).hexdigest()


def _adapt_biometric_payload(adapter: str, payload: dict) -> dict:
    """Normalize vendor-specific event fields into unified biometric event structure."""
    if adapter == "essl_adms":
        return {
            "event_id": str(payload.get("LogId") or payload.get("event_id") or ""),
            "device_employee_code": str(payload.get("UserId") or payload.get("EmployeeCode") or payload.get("device_employee_code") or ""),
            "action": "in" if str(payload.get("Direction", "")).lower() in ("in", "0", "checkin") else ("out" if str(payload.get("Direction", "")).lower() in ("out", "1", "checkout") else "auto"),
            "timestamp": payload.get("LogDate") or payload.get("timestamp"),
        }
    if adapter == "zkteco_push":
        return {
            "event_id": str(payload.get("sn_event_id") or payload.get("event_id") or ""),
            "device_employee_code": str(payload.get("pin") or payload.get("PIN") or payload.get("device_employee_code") or ""),
            "action": "in" if str(payload.get("status", "")).lower() in ("0", "in") else ("out" if str(payload.get("status", "")).lower() in ("1", "out") else "auto"),
            "timestamp": payload.get("checktime") or payload.get("timestamp"),
        }
    if adapter == "matrix_cosec":
        return {
            "event_id": str(payload.get("eventid") or payload.get("event_id") or ""),
            "device_employee_code": str(payload.get("userid") or payload.get("UserID") or payload.get("device_employee_code") or ""),
            "action": "in" if str(payload.get("inout", "")).lower() in ("0", "in", "entry") else ("out" if str(payload.get("inout", "")).lower() in ("1", "out", "exit") else "auto"),
            "timestamp": payload.get("eventdatetime") or payload.get("timestamp"),
        }
    return {
        "event_id": str(payload.get("event_id") or ""),
        "device_employee_code": str(payload.get("device_employee_code") or payload.get("employee_code") or ""),
        "action": payload.get("action") if payload.get("action") in ("in", "out", "auto") else "auto",
        "timestamp": payload.get("timestamp"),
    }


class BiometricDeviceIn(BaseModel):
    name: str = Field(..., min_length=2, max_length=120)
    serial_number: str = Field(..., min_length=2, max_length=100)
    adapter: Literal["generic_json", "essl_adms", "zkteco_push", "matrix_cosec"] = "generic_json"
    office_id: Optional[str] = None
    location_label: Optional[str] = None


class BiometricMappingIn(BaseModel):
    device_id: str
    device_employee_code: str = Field(..., min_length=1, max_length=64)
    user_id: str


@router.get("/biometric/adapters")
async def list_biometric_adapters(user: dict = Depends(require_roles("org_admin", "hr_admin", "principal"))):
    return BIOMETRIC_ADAPTERS


@router.get("/biometric/devices")
async def list_biometric_devices(user: dict = Depends(require_roles("org_admin", "hr_admin", "principal"))):
    devices = await db.biometric_devices.find(org_filter(user), {"_id": 0, "secret_hash": 0}).sort("created_at", -1).to_list(200)
    return devices


@router.post("/biometric/devices")
async def register_biometric_device(
    body: BiometricDeviceIn,
    user: dict = Depends(require_roles("org_admin", "hr_admin")),
):
    oid = org_id_of(user)
    raw_secret = f"devsec_{secrets.token_urlsafe(24)}"
    doc = {
        "id": new_id(),
        "org_id": oid,
        "name": body.name.strip(),
        "serial_number": body.serial_number.strip(),
        "adapter": body.adapter,
        "office_id": body.office_id,
        "location_label": body.location_label,
        "secret_hash": _hash_secret(raw_secret),
        "secret_version": 1,
        "status": "active",
        "last_seen_at": None,
        "failed_sync_count": 0,
        "created_by": user["id"],
        "created_at": now_utc().isoformat(),
    }
    await db.biometric_devices.insert_one(dict(doc))
    await record_audit(oid, user["id"], "register_biometric_device", "biometric_device", doc["id"], meta={"adapter": body.adapter})
    out = {k: v for k, v in doc.items() if k not in ("_id", "secret_hash")}
    # Secret is returned ONCE upon creation
    out["device_secret"] = raw_secret
    return out


@router.post("/biometric/devices/{device_id}/rotate-secret")
async def rotate_biometric_device_secret(
    device_id: str,
    user: dict = Depends(require_roles("org_admin", "hr_admin")),
):
    oid = org_id_of(user)
    dev = await db.biometric_devices.find_one({"id": device_id, "org_id": oid}, NO_ID)
    if not dev:
        raise HTTPException(404, "Biometric device not found")
    raw_secret = f"devsec_{secrets.token_urlsafe(24)}"
    new_ver = int(dev.get("secret_version", 1)) + 1
    await db.biometric_devices.update_one(
        {"id": device_id, "org_id": oid},
        {"$set": {"secret_hash": _hash_secret(raw_secret), "secret_version": new_ver, "rotated_at": now_utc().isoformat()}},
    )
    await record_audit(oid, user["id"], "rotate_biometric_secret", "biometric_device", device_id, meta={"secret_version": new_ver})
    return {"ok": True, "device_id": device_id, "secret_version": new_ver, "device_secret": raw_secret}


@router.delete("/biometric/devices/{device_id}")
async def delete_biometric_device(
    device_id: str,
    user: dict = Depends(require_roles("org_admin", "hr_admin")),
):
    oid = org_id_of(user)
    res = await db.biometric_devices.delete_one({"id": device_id, "org_id": oid})
    if res.deleted_count == 0:
        raise HTTPException(404, "Biometric device not found")
    await db.biometric_mappings.delete_many({"org_id": oid, "device_id": device_id})
    await record_audit(oid, user["id"], "delete_biometric_device", "biometric_device", device_id)
    return {"ok": True}


@router.get("/biometric/mappings")
async def list_biometric_mappings(
    device_id: Optional[str] = None,
    user: dict = Depends(require_roles("org_admin", "hr_admin")),
):
    extra = {"device_id": device_id} if device_id else None
    return await db.biometric_mappings.find(org_filter(user, extra), NO_ID).to_list(500)


@router.post("/biometric/mappings")
async def upsert_biometric_mapping(
    body: BiometricMappingIn,
    user: dict = Depends(require_roles("org_admin", "hr_admin")),
):
    oid = org_id_of(user)
    dev = await db.biometric_devices.find_one({"id": body.device_id, "org_id": oid}, NO_ID)
    if not dev:
        raise HTTPException(404, "Biometric device not found in your organisation")
    emp = await db.users.find_one({"id": body.user_id, "org_id": oid}, NO_ID)
    if not emp:
        raise HTTPException(404, "Employee not found in your organisation")
    doc = {
        "id": new_id(),
        "org_id": oid,
        "device_id": body.device_id,
        "device_employee_code": body.device_employee_code.strip(),
        "user_id": body.user_id,
        "employee_name": emp.get("name"),
        "employee_code": emp.get("employee_code"),
        "updated_at": now_utc().isoformat(),
    }
    await db.biometric_mappings.update_one(
        {"org_id": oid, "device_id": body.device_id, "device_employee_code": doc["device_employee_code"]},
        {"$set": doc},
        upsert=True,
    )
    await record_audit(oid, user["id"], "upsert_biometric_mapping", "biometric_mapping", body.device_id, meta={"user_id": body.user_id})
    return doc


@router.post("/biometric/ingest")
async def ingest_biometric_event(
    payload: dict[str, Any],
    x_device_id: Optional[str] = Header(default=None, alias="X-Device-ID"),
    x_device_secret: Optional[str] = Header(default=None, alias="X-Device-Secret"),
):
    """
    Authenticated hardware biometric punch ingestion endpoint.
    Verifies per-device credentials, org status, replay protection, employee mapping,
    and routes through the unified attendance service. Never stores raw fingerprint templates.
    """
    if not x_device_id or not x_device_secret:
        raise HTTPException(401, "Missing X-Device-ID or X-Device-Secret headers")

    # Reject raw biometric template fields explicitly
    forbidden_fields = {"fingerprint_template", "raw_template", "biometric_template", "fp_data"}
    if any(k.lower() in forbidden_fields for k in payload.keys()):
        raise HTTPException(400, "Raw fingerprint templates are not accepted")

    dev = await db.biometric_devices.find_one({"id": x_device_id}, NO_ID)
    if not dev or dev.get("status") != "active":
        raise HTTPException(401, "Unknown or inactive biometric device")

    expected_hash = dev.get("secret_hash", "")
    if not hmac.compare_digest(_hash_secret(x_device_secret), expected_hash):
        await db.biometric_devices.update_one({"id": x_device_id}, {"$inc": {"failed_sync_count": 1}})
        await db.biometric_alerts.insert_one({
            "id": new_id(),
            "org_id": dev["org_id"],
            "device_id": x_device_id,
            "severity": "high",
            "reason": "invalid_device_credentials",
            "created_at": now_utc().isoformat(),
            "resolved": False,
        })
        raise HTTPException(401, "Invalid biometric device credentials")

    oid = dev["org_id"]
    org = await db.organisations.find_one({"id": oid}, NO_ID)
    if not org or org.get("status") in ("suspended", "inactive"):
        raise HTTPException(403, "Organisation is inactive or suspended")

    norm = _adapt_biometric_payload(dev.get("adapter", "generic_json"), payload)
    event_id = norm["event_id"]
    dev_emp_code = norm["device_employee_code"]
    if not event_id or not dev_emp_code:
        raise HTTPException(400, "event_id and device_employee_code are required")

    # Resolve employee strictly inside the device's organisation
    mapping = await db.biometric_mappings.find_one(
        {"org_id": oid, "device_id": x_device_id, "device_employee_code": dev_emp_code},
        NO_ID,
    )
    emp = None
    if mapping:
        emp = await db.users.find_one({"id": mapping["user_id"], "org_id": oid, "active": {"$ne": False}}, NO_ID)
    else:
        emp = await db.users.find_one({"org_id": oid, "employee_code": dev_emp_code, "active": {"$ne": False}}, NO_ID)

    if not emp:
        await db.biometric_devices.update_one({"id": x_device_id}, {"$inc": {"failed_sync_count": 1}})
        await db.biometric_sync_logs.insert_one({
            "id": new_id(),
            "org_id": oid,
            "device_id": x_device_id,
            "event_id": event_id,
            "device_employee_code": dev_emp_code,
            "status": "failed",
            "error": "Unmapped employee code",
            "created_at": now_utc().isoformat(),
        })
        await db.biometric_alerts.insert_one({
            "id": new_id(),
            "org_id": oid,
            "device_id": x_device_id,
            "severity": "medium",
            "reason": f"unmapped_employee_code:{dev_emp_code}",
            "created_at": now_utc().isoformat(),
            "resolved": False,
        })
        raise HTTPException(404, "Employee mapping not found in device organisation")

    try:
        result = await record_unified_punch(
            oid=oid,
            user=emp,
            action=norm["action"],
            source="biometric_hardware",
            method="biometric_api",
            request_id=f"bio:{x_device_id}:{event_id}",
            event_id=event_id,
            device_id=x_device_id,
        )
    except HTTPException as exc:
        await db.biometric_sync_logs.insert_one({
            "id": new_id(),
            "org_id": oid,
            "device_id": x_device_id,
            "event_id": event_id,
            "user_id": emp["id"],
            "status": "rejected",
            "error": exc.detail,
            "created_at": now_utc().isoformat(),
        })
        raise

    await db.biometric_devices.update_one(
        {"id": x_device_id},
        {"$set": {"last_seen_at": now_utc().isoformat()}},
    )
    await db.biometric_sync_logs.insert_one({
        "id": new_id(),
        "org_id": oid,
        "device_id": x_device_id,
        "event_id": event_id,
        "user_id": emp["id"],
        "action": result["action"],
        "status": "synced",
        "created_at": now_utc().isoformat(),
    })
    return {"ok": True, "device_id": x_device_id, "event_id": event_id, **result}


@router.get("/biometric/sync-logs")
async def list_biometric_sync_logs(
    limit: int = Query(default=50, le=200),
    user: dict = Depends(require_roles("org_admin", "hr_admin", "principal")),
):
    return await db.biometric_sync_logs.find(org_filter(user), NO_ID).sort("created_at", -1).to_list(limit)


@router.get("/biometric/alerts")
async def list_biometric_alerts(
    user: dict = Depends(require_roles("org_admin", "hr_admin", "principal")),
):
    return await db.biometric_alerts.find(org_filter(user), NO_ID).sort("created_at", -1).to_list(100)


# ========================================================================
# PART E — ORGANISATION ATTENDANCE POLICIES
# ========================================================================


class OrgPolicyIn(BaseModel):
    timezone: Optional[str] = None
    working_days: Optional[list[str]] = None
    weekly_holidays: Optional[list[str]] = None
    shift_start: Optional[str] = None
    shift_end: Optional[str] = None
    grace_minutes: Optional[int] = Field(default=None, ge=0, le=180)
    late_after_minutes: Optional[int] = Field(default=None, ge=0, le=180)
    early_departure_grace_min: Optional[int] = Field(default=None, ge=0, le=180)
    half_day_hours: Optional[float] = Field(default=None, ge=1.0, le=12.0)
    min_working_hours: Optional[float] = Field(default=None, ge=1.0, le=16.0)
    break_minutes: Optional[int] = Field(default=None, ge=0, le=240)
    overtime_after_hours: Optional[float] = Field(default=None, ge=1.0, le=20.0)
    allow_overnight_shifts: Optional[bool] = None
    missed_checkout_action: Optional[Literal["flag_for_review", "auto_close_shift_end", "mark_half_day"]] = None
    correction_window_days: Optional[int] = Field(default=None, ge=1, le=90)
    require_offline_approval: Optional[bool] = None
    allow_self_approval: Optional[bool] = None
    campus_policies: Optional[dict[str, dict[str, Any]]] = None


@router.get("/org-admin/attendance-policy")
async def get_org_attendance_policy(user: dict = Depends(require_roles("org_admin", "hr_admin", "principal", "hod"))):
    oid = org_id_of(user)
    _, _, _, policy = await get_org_attendance_bundle(oid)
    return policy


@router.put("/org-admin/attendance-policy")
async def update_org_attendance_policy(
    body: OrgPolicyIn,
    user: dict = Depends(require_roles("org_admin", "hr_admin")),
):
    oid = org_id_of(user)
    org = await db.organisations.find_one({"id": oid}, NO_ID)
    if not org:
        raise HTTPException(404, "Organisation not found")
    before = {**DEFAULT_EXTENDED_POLICY, **(org.get("attendance_policy") or {})}
    updates = {k: v for k, v in body.model_dump().items() if v is not None}
    after = {**before, **updates}
    set_doc: dict[str, Any] = {"attendance_policy": after}
    if "timezone" in updates:
        set_doc["timezone"] = updates["timezone"]
    await db.organisations.update_one({"id": oid}, {"$set": set_doc})
    await record_audit(oid, user["id"], "update_attendance_policy", "organisation", oid, before=before, after=after)
    return {"ok": True, "attendance_policy": after}


# ========================================================================
# PART F — SHIFT TEMPLATES & ROSTER MANAGEMENT
# ========================================================================


class ShiftTemplateIn(BaseModel):
    name: str = Field(..., min_length=2, max_length=100)
    template_type: Literal["general", "morning", "evening", "night", "rotational", "custom"] = "general"
    shift_start: str = Field(..., pattern=r"^\d{2}:\d{2}$")
    shift_end: str = Field(..., pattern=r"^\d{2}:\d{2}$")
    grace_minutes: int = Field(default=15, ge=0, le=180)
    break_minutes: int = Field(default=60, ge=0, le=240)
    is_default: bool = False


class RosterAssignIn(BaseModel):
    scope: Literal["employee", "department"]
    user_id: Optional[str] = None
    department: Optional[str] = None
    shift_id: str
    effective_from: str = Field(..., pattern=r"^\d{4}-\d{2}-\d{2}$")
    effective_to: Optional[str] = Field(default=None, pattern=r"^\d{4}-\d{2}-\d{2}$")


@router.get("/shifts/templates")
async def list_shift_templates(user: dict = Depends(current_user)):
    return await db.shifts.find(org_filter(user), NO_ID).sort("name", 1).to_list(100)


@router.post("/shifts/templates")
async def create_shift_template(
    body: ShiftTemplateIn,
    user: dict = Depends(require_roles("org_admin", "hr_admin")),
):
    oid = org_id_of(user)
    if body.shift_start == body.shift_end:
        raise HTTPException(400, "Shift start and shift end cannot be identical")
    sh, sm = (int(x) for x in body.shift_start.split(":"))
    eh, em = (int(x) for x in body.shift_end.split(":"))
    is_overnight = (eh * 60 + em) < (sh * 60 + sm)
    if body.is_default:
        await db.shifts.update_many({"org_id": oid}, {"$set": {"is_default": False}})
    doc = {
        "id": new_id(),
        "org_id": oid,
        **body.model_dump(),
        "is_overnight": is_overnight,
        "created_at": now_utc().isoformat(),
    }
    await db.shifts.insert_one(dict(doc))
    await record_audit(oid, user["id"], "create_shift_template", "shift", doc["id"], after=doc)
    return doc


@router.put("/shifts/templates/{shift_id}")
async def update_shift_template(
    shift_id: str,
    body: ShiftTemplateIn,
    user: dict = Depends(require_roles("org_admin", "hr_admin")),
):
    oid = org_id_of(user)
    existing = await db.shifts.find_one({"id": shift_id, "org_id": oid}, NO_ID)
    if not existing:
        raise HTTPException(404, "Shift template not found")
    if body.shift_start == body.shift_end:
        raise HTTPException(400, "Shift start and shift end cannot be identical")
    sh, sm = (int(x) for x in body.shift_start.split(":"))
    eh, em = (int(x) for x in body.shift_end.split(":"))
    is_overnight = (eh * 60 + em) < (sh * 60 + sm)
    if body.is_default:
        await db.shifts.update_many({"org_id": oid, "id": {"$ne": shift_id}}, {"$set": {"is_default": False}})
    upd = {**body.model_dump(), "is_overnight": is_overnight, "updated_at": now_utc().isoformat()}
    await db.shifts.update_one({"id": shift_id, "org_id": oid}, {"$set": upd})
    await record_audit(oid, user["id"], "update_shift_template", "shift", shift_id, before=existing, after=upd)
    return {**existing, **upd}


@router.delete("/shifts/templates/{shift_id}")
async def delete_shift_template(
    shift_id: str,
    user: dict = Depends(require_roles("org_admin", "hr_admin")),
):
    oid = org_id_of(user)
    res = await db.shifts.delete_one({"id": shift_id, "org_id": oid})
    if res.deleted_count == 0:
        raise HTTPException(404, "Shift template not found")
    await record_audit(oid, user["id"], "delete_shift_template", "shift", shift_id)
    return {"ok": True}


@router.get("/rosters")
async def list_rosters(user: dict = Depends(require_roles("org_admin", "hr_admin", "hod", "principal"))):
    q = org_filter(user)
    if user.get("role") == "hod":
        q["department"] = user.get("department")
    return await db.rosters.find(q, NO_ID).sort("effective_from", -1).to_list(300)


@router.post("/rosters")
async def assign_roster(
    body: RosterAssignIn,
    user: dict = Depends(require_roles("org_admin", "hr_admin")),
):
    oid = org_id_of(user)
    shift = await db.shifts.find_one({"id": body.shift_id, "org_id": oid}, NO_ID)
    if not shift:
        raise HTTPException(404, "Shift template not found in your organisation")
    if body.scope == "employee":
        if not body.user_id:
            raise HTTPException(400, "user_id is required for employee roster assignment")
        emp = await db.users.find_one({"id": body.user_id, "org_id": oid}, NO_ID)
        if not emp:
            raise HTTPException(404, "Employee not found in your organisation")
        dept = emp.get("department")
    else:
        if not body.department:
            raise HTTPException(400, "department is required for department roster assignment")
        dept = body.department
    doc = {
        "id": new_id(),
        "org_id": oid,
        "scope": body.scope,
        "user_id": body.user_id if body.scope == "employee" else None,
        "department": dept,
        "shift_id": body.shift_id,
        "shift_name": shift["name"],
        "effective_from": body.effective_from,
        "effective_to": body.effective_to,
        "created_by": user["id"],
        "created_at": now_utc().isoformat(),
    }
    await db.rosters.insert_one(dict(doc))
    await record_audit(oid, user["id"], "assign_roster", "roster", doc["id"], after=doc)
    return doc


@router.get("/rosters/schedule")
async def get_roster_schedule(
    period: Literal["weekly", "monthly"] = "weekly",
    start_date: Optional[str] = None,
    user: dict = Depends(current_user),
):
    oid = org_id_of(user)
    start = date.fromisoformat(start_date) if start_date else date.today()
    days = 7 if period == "weekly" else 30
    schedule = []
    for i in range(days):
        d = (start + timedelta(days=i)).isoformat()
        shift = await resolve_effective_shift(oid, user, d)
        schedule.append({
            "date": d,
            "shift_id": shift.get("id"),
            "shift_name": shift.get("name"),
            "shift_start": shift.get("shift_start"),
            "shift_end": shift.get("shift_end"),
            "template_type": shift.get("template_type", "general"),
        })
    return {"period": period, "user_id": user["id"], "days": schedule}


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
    doc = {
        "id": new_id(),
        "org_id": oid,
        "request_type": body.request_type,
        "user_id": user["id"],
        "user_name": user.get("name"),
        "department": user.get("department"),
        "target_date": body.target_date,
        "details": body.details,
        "reason": body.reason,
        "status": "pending",
        "created_at": now_utc().isoformat(),
    }
    await db.extended_requests.insert_one(dict(doc))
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
    await db.extended_requests.update_one(
        {"id": req_id, "org_id": oid},
        {
            "$set": {
                "status": new_status,
                "acted_by": user["id"],
                "acted_at": now_utc().isoformat(),
                "comment": body.comment or "",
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
        after={"status": new_status, "comment": body.comment or ""},
    )
    return {"ok": True, "id": req_id, "status": new_status}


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
