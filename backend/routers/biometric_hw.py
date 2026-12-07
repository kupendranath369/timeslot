"""
Clock-In Stage 3B — Biometric Hardware Integration Router.
Covers Parts B, C, D, E, F, H, I, J, K:
- Full Device Management (register, update, activate/deactivate, rotate/revoke secret, heartbeat, logs)
- Modular Manufacturer Compatibility Matrix (eSSL, ZKTeco, Matrix COSEC, Generic/Local Gateway)
- Secure Event Ingestion (single + batch offline recovery, per-device rate limiting, timestamp validation,
  replay protection, out-of-order handling, raw fingerprint template rejection)
- Employee Mapping (single, bulk CSV/Excel, unmapped event reconciliation queue)
- Manual Attendance CSV/Excel Import Fallback (template, preview, conflict detection without overwriting
  approved attendance, admin confirm, import history, audit log)
- Biometric Dashboard Summary
"""
from __future__ import annotations

import csv
import hashlib
import hmac
import io
import secrets
from datetime import date, datetime, timedelta, timezone
from typing import Any, Literal, Optional

from fastapi import APIRouter, Depends, File, Header, HTTPException, Query, Request, Response, UploadFile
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
    resolve_user_or_rt,
)
from services.attendance_service import get_org_attendance_bundle, get_org_tz, record_unified_punch

router = APIRouter()

# Per-device in-memory rate limit (60 events / 60s)
_device_rate_buckets: dict[str, list[float]] = {}

# ========================================================================
# PART C — MANUFACTURER COMPATIBILITY ARCHITECTURE
# ========================================================================

BIOMETRIC_ADAPTERS: list[dict[str, Any]] = [
    {
        "id": "essl_adms",
        "manufacturer": "eSSL",
        "supported_models": "eSSL X990, K30 Pro, F22, MB160, iClock series (ADMS-enabled models only)",
        "protocol": "eSSL ADMS / HTTP Push (JSON-translated via gateway or middleware)",
        "required_sdk_or_api": "eSSL ADMS Push Protocol / eTimeTrackLite API (vendor-licensed)",
        "licensing": "ADMS firmware license required on device; vendor middleware license if using eTimeTrackLite",
        "network_requirements": "Outbound HTTP/HTTPS from device or private LAN + Clock-In Local Gateway",
        "testing_status": "unverified_on_physical_hardware",
        "hardware_verified": False,
        "known_limitations": "Native ADMS uses proprietary plain-text/cdata framing; requires physical device testing before claiming vendor certification.",
    },
    {
        "id": "zkteco_push",
        "manufacturer": "ZKTeco",
        "supported_models": "ZKTeco uFace, SpeedFace, K40, MB460, iClock (WDMS / Push SDK enabled models only)",
        "protocol": "ZKTeco ICLOCK / PUSH SDK (JSON-translated via gateway or middleware)",
        "required_sdk_or_api": "ZKTeco PUSH SDK / BioTime API (vendor-licensed)",
        "licensing": "PUSH SDK / BioTime license required from ZKTeco",
        "network_requirements": "Outbound HTTPS via ZKTeco BioTime or private LAN + Clock-In Local Gateway",
        "testing_status": "unverified_on_physical_hardware",
        "hardware_verified": False,
        "known_limitations": "Direct TCP/UDP 4370 polling requires local LAN gateway; unverified on physical ZKTeco hardware.",
    },
    {
        "id": "matrix_cosec",
        "manufacturer": "Matrix COSEC",
        "supported_models": "Matrix COSEC VEGA, DOOR PVR, PATH, ARGO (COSEC CENTRA / Integration API enabled)",
        "protocol": "Matrix COSEC Integration REST API (JSON push/pull)",
        "required_sdk_or_api": "Matrix COSEC Integration API (licensed add-on)",
        "licensing": "Matrix COSEC CENTRA + Integration API license required",
        "network_requirements": "HTTPS connectivity between COSEC server / Local Gateway and Clock-In API",
        "testing_status": "unverified_on_physical_hardware",
        "hardware_verified": False,
        "known_limitations": "Requires COSEC server middleware; unverified on physical Matrix hardware.",
    },
    {
        "id": "generic_json",
        "manufacturer": "Generic / Compatible Gateway",
        "supported_models": "Any biometric terminal exporting via Clock-In Local Gateway or REST JSON webhook",
        "protocol": "Clock-In Authenticated REST JSON over HTTPS",
        "required_sdk_or_api": "None (open documented Clock-In REST schema)",
        "licensing": "None",
        "network_requirements": "Outbound HTTPS (port 443) to Clock-In API",
        "testing_status": "verified_via_simulated_device_tests",
        "hardware_verified": False,
        "known_limitations": "Tested via automated simulated device events; physical terminal validation pending.",
    },
    {
        "id": "csv_import",
        "manufacturer": "Any (Offline Export Fallback)",
        "supported_models": "All biometric machines supporting CSV or Excel (.xlsx) attendance log export",
        "protocol": "Manual Admin CSV / Excel Import with Preview & Confirmation",
        "required_sdk_or_api": "None",
        "licensing": "None",
        "network_requirements": "Browser access to Clock-In Admin Portal",
        "testing_status": "verified_via_automated_tests",
        "hardware_verified": False,
        "known_limitations": "Batch/manual sync only; does not provide real-time attendance.",
    },
]


def _hash_secret(secret: str) -> str:
    return hashlib.sha256(secret.encode()).hexdigest()


def _check_device_rate_limit(device_id: str) -> None:
    now_ts = now_utc().timestamp()
    bucket = [t for t in _device_rate_buckets.get(device_id, []) if now_ts - t < 60.0]
    if len(bucket) >= 60:
        raise HTTPException(429, "Biometric device rate limit exceeded (60 events/min)")
    bucket.append(now_ts)
    _device_rate_buckets[device_id] = bucket


def _parse_event_timestamp(raw_ts: Optional[str], org_tz) -> Optional[datetime]:
    """Validate and parse device event timestamp. Rejects future (>5m) or overly stale (>90d) events."""
    if not raw_ts:
        return None
    s = str(raw_ts).strip()
    if not s:
        return None
    dt: Optional[datetime] = None
    for fmt in (None, "%Y-%m-%d %H:%M:%S", "%Y-%m-%dT%H:%M:%S", "%d-%m-%Y %H:%M:%S"):
        try:
            dt = datetime.fromisoformat(s.replace("Z", "+00:00")) if fmt is None else datetime.strptime(s, fmt)
            break
        except ValueError:
            continue
    if dt is None:
        raise HTTPException(400, f"Invalid event timestamp format: {raw_ts}")
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=org_tz)
    dt_utc = dt.astimezone(timezone.utc)
    now_u = now_utc()
    if dt_utc > now_u + timedelta(minutes=5):
        raise HTTPException(400, "Event timestamp cannot be in the future")
    if dt_utc < now_u - timedelta(days=90):
        raise HTTPException(400, "Event timestamp exceeds 90-day historical window")
    return dt_utc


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
        "timestamp": payload.get("timestamp") or payload.get("event_timestamp"),
    }


def _is_device_online(dev: dict) -> bool:
    ts = dev.get("last_heartbeat_at") or dev.get("last_seen_at")
    if not ts:
        return False
    try:
        dt = datetime.fromisoformat(ts.replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return (now_utc() - dt) <= timedelta(minutes=15)
    except Exception:
        return False


async def _authenticate_device(x_device_id: Optional[str], x_device_secret: Optional[str]) -> dict:
    if not x_device_id or not x_device_secret:
        raise HTTPException(401, "Missing X-Device-ID or X-Device-Secret headers")
    dev = await db.biometric_devices.find_one({"id": x_device_id}, NO_ID)
    if not dev:
        raise HTTPException(401, "Unknown biometric device")
    if dev.get("status") != "active":
        raise HTTPException(401, f"Biometric device is {dev.get('status', 'inactive')}")
    expected_hash = dev.get("secret_hash", "")
    if not expected_hash or not hmac.compare_digest(_hash_secret(x_device_secret), expected_hash):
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
    _check_device_rate_limit(x_device_id)
    org = await db.organisations.find_one({"id": dev["org_id"]}, NO_ID)
    if not org or org.get("status") in ("suspended", "inactive"):
        raise HTTPException(403, "Organisation is inactive or suspended")
    return dev


# ========================================================================
# PART B — BIOMETRIC DEVICE MANAGEMENT
# ========================================================================


class BiometricDeviceIn(BaseModel):
    name: str = Field(..., min_length=2, max_length=120)
    manufacturer: Literal["eSSL", "ZKTeco", "Matrix COSEC", "Generic"] = "Generic"
    model_number: Optional[str] = Field(default=None, max_length=80)
    serial_number: str = Field(..., min_length=2, max_length=100)
    adapter: Literal["generic_json", "essl_adms", "zkteco_push", "matrix_cosec", "csv_import"] = "generic_json"
    office_id: Optional[str] = None
    department: Optional[str] = None
    location_label: Optional[str] = None


class BiometricDevicePatchIn(BaseModel):
    name: Optional[str] = None
    manufacturer: Optional[Literal["eSSL", "ZKTeco", "Matrix COSEC", "Generic"]] = None
    model_number: Optional[str] = None
    office_id: Optional[str] = None
    department: Optional[str] = None
    location_label: Optional[str] = None
    status: Optional[Literal["active", "inactive"]] = None


class BiometricMappingIn(BaseModel):
    device_id: str
    device_employee_code: str = Field(..., min_length=1, max_length=64)
    user_id: str
    office_id: Optional[str] = None
    device_group: Optional[str] = None


@router.get("/biometric/adapters")
async def list_biometric_adapters(user: dict = Depends(require_roles("org_admin", "hr_admin", "principal"))):
    return BIOMETRIC_ADAPTERS


@router.get("/biometric/devices")
async def list_biometric_devices(user: dict = Depends(require_roles("org_admin", "hr_admin", "principal"))):
    devices = await db.biometric_devices.find(org_filter(user), {"_id": 0, "secret_hash": 0}).sort("created_at", -1).to_list(200)
    for d in devices:
        d["online"] = _is_device_online(d) and d.get("status") == "active"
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
        "manufacturer": body.manufacturer,
        "model_number": (body.model_number or "").strip() or None,
        "serial_number": body.serial_number.strip(),
        "adapter": body.adapter,
        "office_id": body.office_id,
        "department": body.department,
        "location_label": body.location_label,
        "secret_hash": _hash_secret(raw_secret),
        "secret_version": 1,
        "status": "active",
        "last_seen_at": None,
        "last_heartbeat_at": None,
        "failed_sync_count": 0,
        "created_by": user["id"],
        "created_at": now_utc().isoformat(),
    }
    await db.biometric_devices.insert_one(dict(doc))
    await record_audit(
        oid, user["id"], "register_biometric_device", "biometric_device", doc["id"],
        meta={"manufacturer": body.manufacturer, "adapter": body.adapter},
    )
    out = {k: v for k, v in doc.items() if k not in ("_id", "secret_hash")}
    out["device_secret"] = raw_secret
    return out


@router.patch("/biometric/devices/{device_id}")
async def update_biometric_device(
    device_id: str,
    body: BiometricDevicePatchIn,
    user: dict = Depends(require_roles("org_admin", "hr_admin")),
):
    oid = org_id_of(user)
    existing = await db.biometric_devices.find_one({"id": device_id, "org_id": oid}, {"_id": 0, "secret_hash": 0})
    if not existing:
        raise HTTPException(404, "Biometric device not found")
    updates = {k: v for k, v in body.model_dump().items() if v is not None}
    if updates:
        updates["updated_at"] = now_utc().isoformat()
        await db.biometric_devices.update_one({"id": device_id, "org_id": oid}, {"$set": updates})
        await record_audit(oid, user["id"], "update_biometric_device", "biometric_device", device_id, before=existing, after=updates)
    return {**existing, **updates}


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
        {"$set": {"secret_hash": _hash_secret(raw_secret), "secret_version": new_ver, "status": "active", "rotated_at": now_utc().isoformat()}},
    )
    await record_audit(oid, user["id"], "rotate_biometric_secret", "biometric_device", device_id, meta={"secret_version": new_ver})
    return {"ok": True, "device_id": device_id, "secret_version": new_ver, "device_secret": raw_secret}


@router.post("/biometric/devices/{device_id}/revoke")
async def revoke_biometric_device(
    device_id: str,
    user: dict = Depends(require_roles("org_admin", "hr_admin")),
):
    oid = org_id_of(user)
    dev = await db.biometric_devices.find_one({"id": device_id, "org_id": oid}, NO_ID)
    if not dev:
        raise HTTPException(404, "Biometric device not found")
    await db.biometric_devices.update_one(
        {"id": device_id, "org_id": oid},
        {"$set": {"secret_hash": "", "status": "revoked", "revoked_at": now_utc().isoformat()}},
    )
    await record_audit(oid, user["id"], "revoke_biometric_device", "biometric_device", device_id)
    return {"ok": True, "device_id": device_id, "status": "revoked"}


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


@router.get("/biometric/devices/{device_id}/logs")
async def get_device_logs(
    device_id: str,
    limit: int = Query(default=50, le=200),
    user: dict = Depends(require_roles("org_admin", "hr_admin", "principal")),
):
    oid = org_id_of(user)
    dev = await db.biometric_devices.find_one({"id": device_id, "org_id": oid}, {"_id": 0, "id": 1})
    if not dev:
        raise HTTPException(404, "Biometric device not found")
    return await db.biometric_sync_logs.find({"org_id": oid, "device_id": device_id}, NO_ID).sort("created_at", -1).to_list(limit)


@router.post("/biometric/heartbeat")
async def device_heartbeat(
    payload: Optional[dict[str, Any]] = None,
    x_device_id: Optional[str] = Header(default=None, alias="X-Device-ID"),
    x_device_secret: Optional[str] = Header(default=None, alias="X-Device-Secret"),
):
    dev = await _authenticate_device(x_device_id, x_device_secret)
    ts = now_utc().isoformat()
    await db.biometric_devices.update_one(
        {"id": dev["id"], "org_id": dev["org_id"]},
        {"$set": {"last_heartbeat_at": ts, "last_seen_at": ts}},
    )
    return {"ok": True, "device_id": dev["id"], "server_time": ts}


# ========================================================================
# PART E — EMPLOYEE MAPPING (SINGLE, BULK CSV/EXCEL & UNMAPPED QUEUE)
# ========================================================================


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
        "office_id": body.office_id or emp.get("office_id"),
        "device_group": body.device_group,
        "updated_at": now_utc().isoformat(),
    }
    await db.biometric_mappings.update_one(
        {"org_id": oid, "device_id": body.device_id, "device_employee_code": doc["device_employee_code"]},
        {"$set": doc},
        upsert=True,
    )
    await record_audit(oid, user["id"], "upsert_biometric_mapping", "biometric_mapping", body.device_id, meta={"user_id": body.user_id})
    return doc


@router.post("/biometric/mappings/bulk")
async def bulk_upload_biometric_mappings(
    file: UploadFile = File(...),
    user: dict = Depends(require_roles("org_admin", "hr_admin")),
):
    """Bulk map employee_code -> device_employee_code via CSV (strictly org-isolated)."""
    oid = org_id_of(user)
    raw = await file.read()
    text = raw.decode("utf-8-sig", errors="replace")
    reader = csv.DictReader(io.StringIO(text))
    mapped = 0
    errors = []
    for idx, row in enumerate(reader, start=2):
        dev_id = (row.get("device_id") or "").strip()
        dev_emp = (row.get("device_employee_code") or "").strip()
        emp_code = (row.get("employee_code") or "").strip()
        if not dev_id or not dev_emp or not emp_code:
            errors.append({"row": idx, "reason": "Missing device_id, device_employee_code, or employee_code"})
            continue
        dev = await db.biometric_devices.find_one({"id": dev_id, "org_id": oid}, NO_ID)
        if not dev:
            errors.append({"row": idx, "reason": f"Device '{dev_id}' not found in your organisation"})
            continue
        emp = await db.users.find_one({"org_id": oid, "employee_code": emp_code}, NO_ID)
        if not emp:
            errors.append({"row": idx, "reason": f"Employee code '{emp_code}' not found in your organisation"})
            continue
        await db.biometric_mappings.update_one(
            {"org_id": oid, "device_id": dev_id, "device_employee_code": dev_emp},
            {
                "$set": {
                    "id": new_id(),
                    "org_id": oid,
                    "device_id": dev_id,
                    "device_employee_code": dev_emp,
                    "user_id": emp["id"],
                    "employee_name": emp.get("name"),
                    "employee_code": emp.get("employee_code"),
                    "office_id": emp.get("office_id"),
                    "updated_at": now_utc().isoformat(),
                }
            },
            upsert=True,
        )
        mapped += 1
    await record_audit(oid, user["id"], "bulk_biometric_mapping", "biometric_mapping", oid, meta={"mapped": mapped, "errors": len(errors)})
    return {"ok": True, "mapped_count": mapped, "error_count": len(errors), "errors": errors[:25]}


@router.get("/biometric/unmapped")
async def list_unmapped_events(user: dict = Depends(require_roles("org_admin", "hr_admin"))):
    return await db.biometric_unmapped_events.find(org_filter(user, {"reconciled": False}), NO_ID).sort("created_at", -1).to_list(200)


# ========================================================================
# PART D & F — SECURE EVENT INGESTION (SINGLE + BATCH OFFLINE RECOVERY)
# ========================================================================


async def _process_single_device_event(dev: dict, payload: dict[str, Any]) -> dict[str, Any]:
    forbidden_fields = {"fingerprint_template", "raw_template", "biometric_template", "fp_data", "face_template"}
    if any(k.lower() in forbidden_fields for k in payload.keys()):
        raise HTTPException(400, "Raw biometric templates are not accepted")

    oid = dev["org_id"]
    device_id = dev["id"]
    _, _, _, policy = await get_org_attendance_bundle(oid)
    org_tz = get_org_tz(policy.get("timezone"))

    norm = _adapt_biometric_payload(dev.get("adapter", "generic_json"), payload)
    event_id = norm["event_id"]
    dev_emp_code = norm["device_employee_code"]
    if not event_id or not dev_emp_code:
        raise HTTPException(400, "event_id and device_employee_code are required")

    event_time_utc = _parse_event_timestamp(norm.get("timestamp"), org_tz)

    mapping = await db.biometric_mappings.find_one(
        {"org_id": oid, "device_id": device_id, "device_employee_code": dev_emp_code},
        NO_ID,
    )
    emp = None
    if mapping:
        emp = await db.users.find_one({"id": mapping["user_id"], "org_id": oid, "active": {"$ne": False}}, NO_ID)
    else:
        emp = await db.users.find_one({"org_id": oid, "employee_code": dev_emp_code, "active": {"$ne": False}}, NO_ID)

    if not emp:
        await db.biometric_devices.update_one({"id": device_id}, {"$inc": {"failed_sync_count": 1}})
        await db.biometric_sync_logs.insert_one({
            "id": new_id(),
            "org_id": oid,
            "device_id": device_id,
            "event_id": event_id,
            "device_employee_code": dev_emp_code,
            "status": "failed",
            "error": "Unmapped employee code",
            "created_at": now_utc().isoformat(),
        })
        await db.biometric_unmapped_events.update_one(
            {"org_id": oid, "device_id": device_id, "event_id": event_id},
            {
                "$setOnInsert": {
                    "id": new_id(),
                    "org_id": oid,
                    "device_id": device_id,
                    "event_id": event_id,
                    "device_employee_code": dev_emp_code,
                    "action": norm["action"],
                    "event_timestamp": norm.get("timestamp"),
                    "reconciled": False,
                    "created_at": now_utc().isoformat(),
                }
            },
            upsert=True,
        )
        await db.biometric_alerts.insert_one({
            "id": new_id(),
            "org_id": oid,
            "device_id": device_id,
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
            request_id=f"bio:{device_id}:{event_id}",
            event_id=event_id,
            device_id=device_id,
            event_time=event_time_utc,
        )
    except HTTPException as exc:
        await db.biometric_sync_logs.insert_one({
            "id": new_id(),
            "org_id": oid,
            "device_id": device_id,
            "event_id": event_id,
            "user_id": emp["id"],
            "status": "rejected",
            "error": exc.detail,
            "created_at": now_utc().isoformat(),
        })
        raise

    now_iso = now_utc().isoformat()
    await db.biometric_devices.update_one({"id": device_id}, {"$set": {"last_seen_at": now_iso}})
    await db.biometric_sync_logs.insert_one({
        "id": new_id(),
        "org_id": oid,
        "device_id": device_id,
        "event_id": event_id,
        "user_id": emp["id"],
        "action": result["action"],
        "device_event_at": event_time_utc.isoformat() if event_time_utc else None,
        "server_received_at": now_iso,
        "status": "synced",
        "created_at": now_iso,
    })
    return {"ok": True, "device_id": device_id, "event_id": event_id, **result}


@router.post("/biometric/ingest")
async def ingest_biometric_event(
    payload: dict[str, Any],
    x_device_id: Optional[str] = Header(default=None, alias="X-Device-ID"),
    x_device_secret: Optional[str] = Header(default=None, alias="X-Device-Secret"),
):
    dev = await _authenticate_device(x_device_id, x_device_secret)
    return await _process_single_device_event(dev, payload)


@router.post("/biometric/ingest/batch")
async def ingest_biometric_batch(
    payload: dict[str, Any],
    x_device_id: Optional[str] = Header(default=None, alias="X-Device-ID"),
    x_device_secret: Optional[str] = Header(default=None, alias="X-Device-Secret"),
):
    """Scheduled sync & offline device event recovery endpoint."""
    dev = await _authenticate_device(x_device_id, x_device_secret)
    events = payload.get("events")
    if not isinstance(events, list) or len(events) == 0:
        raise HTTPException(400, "events list is required")
    if len(events) > 200:
        raise HTTPException(400, "Maximum 200 events per batch")

    synced = duplicates = unmapped = errors = 0
    details = []
    for ev in events:
        try:
            r = await _process_single_device_event(dev, ev)
            synced += 1
            details.append({"event_id": r["event_id"], "status": "synced", "action": r["action"]})
        except HTTPException as exc:
            if exc.status_code == 409:
                duplicates += 1
                details.append({"event_id": ev.get("event_id") or ev.get("LogId"), "status": "duplicate"})
            elif exc.status_code == 404:
                unmapped += 1
                details.append({"event_id": ev.get("event_id") or ev.get("LogId"), "status": "unmapped"})
            else:
                errors += 1
                details.append({"event_id": ev.get("event_id") or ev.get("LogId"), "status": "error", "detail": exc.detail})
    return {
        "ok": True,
        "device_id": dev["id"],
        "total": len(events),
        "synced": synced,
        "duplicates": duplicates,
        "unmapped": unmapped,
        "errors": errors,
        "details": details,
    }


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
# PART I — MANUAL CSV / EXCEL ATTENDANCE IMPORT FALLBACK
# ========================================================================


@router.get("/biometric/import/template")
async def download_biometric_import_template(request: Request):
    user = await resolve_user_or_rt(request, scope="bulk_template")
    if user.get("role") not in ("org_admin", "hr_admin"):
        raise HTTPException(403, "Only HR or Organisation Admin can download import templates")
    content = (
        "employee_code,date,punch_in,punch_out,device_name\n"
        "TM1001,2026-12-07,09:30:00,18:30:00,Gate-1 Terminal\n"
    )
    return Response(
        content=content,
        media_type="text/csv",
        headers={"Content-Disposition": 'attachment; filename="clockin_attendance_import_template.csv"'},
    )


def _parse_import_rows(filename: str, raw: bytes) -> list[dict[str, str]]:
    if filename.lower().endswith(".xlsx"):
        import openpyxl
        wb = openpyxl.load_workbook(io.BytesIO(raw), read_only=True, data_only=True)
        ws = wb.active
        rows_iter = list(ws.iter_rows(values_only=True))
        if not rows_iter:
            return []
        headers = [str(c or "").strip().lower() for c in rows_iter[0]]
        out = []
        for r in rows_iter[1:]:
            if not any(r):
                continue
            out.append({headers[i]: ("" if i >= len(r) or r[i] is None else str(r[i]).strip()) for i in range(len(headers))})
        return out
    text = raw.decode("utf-8-sig", errors="replace")
    reader = csv.DictReader(io.StringIO(text))
    return [{(k or "").strip().lower(): (v or "").strip() for k, v in row.items()} for row in reader]


@router.post("/biometric/import/preview")
async def preview_manual_attendance_import(
    file: UploadFile = File(...),
    user: dict = Depends(require_roles("org_admin", "hr_admin")),
):
    """Parse CSV/XLSX attendance export, validate employees, detect duplicates & approved-record conflicts."""
    oid = org_id_of(user)
    fname = file.filename or "import.csv"
    if not (fname.lower().endswith(".csv") or fname.lower().endswith(".xlsx")):
        raise HTTPException(400, "Only .csv and .xlsx files are supported")
    raw = await file.read()
    if len(raw) > 5 * 1024 * 1024:
        raise HTTPException(413, "Import file exceeds 5 MB limit")

    rows = _parse_import_rows(fname, raw)
    if not rows:
        raise HTTPException(400, "Import file contains no data rows")

    emps = await db.users.find({"org_id": oid, "active": {"$ne": False}}, {"_id": 0, "id": 1, "employee_code": 1, "name": 1}).to_list(2000)
    by_code = {e.get("employee_code", "").strip(): e for e in emps if e.get("employee_code")}

    valid_rows = []
    duplicate_rows = []
    conflict_rows = []
    invalid_rows = []
    seen_keys: set[tuple[str, str]] = set()

    for idx, r in enumerate(rows, start=2):
        emp_code = r.get("employee_code") or r.get("emp_code") or ""
        dt_str = r.get("date") or ""
        pin = r.get("punch_in") or r.get("check_in") or ""
        pout = r.get("punch_out") or r.get("check_out") or ""
        dev_name = r.get("device_name") or "CSV Import"

        if not emp_code or not dt_str or not pin:
            invalid_rows.append({"row": idx, "employee_code": emp_code, "reason": "Missing employee_code, date, or punch_in"})
            continue
        emp = by_code.get(emp_code)
        if not emp:
            invalid_rows.append({"row": idx, "employee_code": emp_code, "reason": "Employee code not found in your organisation"})
            continue
        try:
            date.fromisoformat(dt_str[:10])
        except ValueError:
            invalid_rows.append({"row": idx, "employee_code": emp_code, "reason": f"Invalid date '{dt_str}' (use YYYY-MM-DD)"})
            continue

        k = (emp["id"], dt_str[:10])
        if k in seen_keys:
            duplicate_rows.append({"row": idx, "employee_code": emp_code, "date": dt_str[:10], "reason": "Duplicate row in uploaded file"})
            continue
        seen_keys.add(k)

        # Never silently overwrite existing approved/verified attendance records
        existing = await db.attendance.find_one({"org_id": oid, "user_id": emp["id"], "date": dt_str[:10]}, NO_ID)
        if existing:
            conflict_rows.append({
                "row": idx,
                "employee_code": emp_code,
                "employee_name": emp["name"],
                "date": dt_str[:10],
                "reason": "Existing attendance record found — will NOT be silently overwritten",
            })
            continue

        valid_rows.append({
            "row": idx,
            "user_id": emp["id"],
            "employee_code": emp_code,
            "employee_name": emp["name"],
            "date": dt_str[:10],
            "punch_in": pin,
            "punch_out": pout,
            "device_name": dev_name,
        })

    batch_id = new_id()
    batch_doc = {
        "id": batch_id,
        "org_id": oid,
        "filename": fname,
        "uploaded_by": user["id"],
        "status": "preview",
        "total_rows": len(rows),
        "valid_count": len(valid_rows),
        "duplicate_count": len(duplicate_rows),
        "conflict_count": len(conflict_rows),
        "invalid_count": len(invalid_rows),
        "valid_rows": valid_rows,
        "created_at": now_utc().isoformat(),
    }
    await db.biometric_import_batches.insert_one(dict(batch_doc))
    return {
        "batch_id": batch_id,
        "filename": fname,
        "total_rows": len(rows),
        "valid_count": len(valid_rows),
        "duplicate_count": len(duplicate_rows),
        "conflict_count": len(conflict_rows),
        "invalid_count": len(invalid_rows),
        "valid_rows": valid_rows[:50],
        "duplicate_rows": duplicate_rows[:25],
        "conflict_rows": conflict_rows[:25],
        "invalid_rows": invalid_rows[:25],
    }


@router.post("/biometric/import/{batch_id}/confirm")
async def confirm_manual_attendance_import(
    batch_id: str,
    user: dict = Depends(require_roles("org_admin", "hr_admin")),
):
    oid = org_id_of(user)
    batch = await db.biometric_import_batches.find_one({"id": batch_id, "org_id": oid}, NO_ID)
    if not batch:
        raise HTTPException(404, "Import batch not found")
    if batch.get("status") == "confirmed":
        raise HTTPException(409, "Import batch already confirmed")

    _, _, _, policy = await get_org_attendance_bundle(oid)
    org_tz = get_org_tz(policy.get("timezone"))
    imported = 0
    skipped = 0

    for row in batch.get("valid_rows", []):
        emp = await db.users.find_one({"id": row["user_id"], "org_id": oid}, NO_ID)
        if not emp:
            skipped += 1
            continue
        # Re-check conflict guard before commit
        existing = await db.attendance.find_one({"org_id": oid, "user_id": emp["id"], "date": row["date"]}, NO_ID)
        if existing:
            skipped += 1
            continue
        pin_str = f"{row['date']} {row['punch_in']}" if len(row["punch_in"]) <= 8 else row["punch_in"]
        pin_dt = _parse_event_timestamp(pin_str, org_tz)
        await record_unified_punch(
            oid=oid,
            user=emp,
            action="in",
            source="manual_import",
            method="biometric_api",
            request_id=f"imp:{batch_id}:{row['row']}:in",
            event_time=pin_dt,
            notes=f"CSV/Excel import ({batch['filename']})",
        )
        if row.get("punch_out"):
            pout_str = f"{row['date']} {row['punch_out']}" if len(row["punch_out"]) <= 8 else row["punch_out"]
            pout_dt = _parse_event_timestamp(pout_str, org_tz)
            await record_unified_punch(
                oid=oid,
                user=emp,
                action="out",
                source="manual_import",
                method="biometric_api",
                request_id=f"imp:{batch_id}:{row['row']}:out",
                event_time=pout_dt,
                notes=f"CSV/Excel import ({batch['filename']})",
            )
        imported += 1

    await db.biometric_import_batches.update_one(
        {"id": batch_id, "org_id": oid},
        {"$set": {"status": "confirmed", "imported_count": imported, "skipped_count": skipped, "confirmed_by": user["id"], "confirmed_at": now_utc().isoformat()}},
    )
    await record_audit(oid, user["id"], "confirm_biometric_import", "biometric_import", batch_id, meta={"imported": imported, "skipped": skipped})
    return {"ok": True, "batch_id": batch_id, "imported_count": imported, "skipped_count": skipped}


@router.get("/biometric/import/history")
async def list_import_history(user: dict = Depends(require_roles("org_admin", "hr_admin", "principal"))):
    return await db.biometric_import_batches.find(org_filter(user), {"_id": 0, "valid_rows": 0}).sort("created_at", -1).to_list(50)


# ========================================================================
# PART J — BIOMETRIC DASHBOARD SUMMARY
# ========================================================================


@router.get("/biometric/dashboard")
async def biometric_dashboard(user: dict = Depends(require_roles("org_admin", "hr_admin", "principal"))):
    oid = org_id_of(user)
    devices = await db.biometric_devices.find({"org_id": oid}, {"_id": 0, "secret_hash": 0}).to_list(200)
    total_devices = len(devices)
    active_devices = sum(1 for d in devices if d.get("status") == "active")
    online_devices = sum(1 for d in devices if d.get("status") == "active" and _is_device_online(d))
    offline_devices = max(0, active_devices - online_devices)

    today_prefix = date.today().isoformat()
    today_events = await db.biometric_sync_logs.count_documents({"org_id": oid, "created_at": {"$regex": f"^{today_prefix}"}})
    successful_syncs = await db.biometric_sync_logs.count_documents({"org_id": oid, "status": "synced"})
    failed_syncs = await db.biometric_sync_logs.count_documents({"org_id": oid, "status": {"$in": ["failed", "rejected"]}})
    unmapped_events = await db.biometric_unmapped_events.count_documents({"org_id": oid, "reconciled": False})
    latest_log = await db.biometric_sync_logs.find({"org_id": oid, "status": "synced"}, NO_ID).sort("created_at", -1).limit(1).to_list(1)
    last_sync_at = latest_log[0]["created_at"] if latest_log else None

    for d in devices:
        d["online"] = d.get("status") == "active" and _is_device_online(d)

    return {
        "total_devices": total_devices,
        "active_devices": active_devices,
        "online_devices": online_devices,
        "offline_devices": offline_devices,
        "today_events": today_events,
        "successful_syncs": successful_syncs,
        "failed_syncs": failed_syncs,
        "unmapped_events": unmapped_events,
        "last_sync_at": last_sync_at,
        "devices": devices,
    }
