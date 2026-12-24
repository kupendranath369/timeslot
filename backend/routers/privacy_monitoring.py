"""
Clock-In Stage 4B.3 — Privacy / DPDP Management & Super Admin System Health Router.
"""
from __future__ import annotations

import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Literal, Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field
from starlette.concurrency import run_in_threadpool

from core import (
    NO_ID,
    current_user,
    db,
    new_id,
    now_utc,
    org_id_of,
    record_audit,
    require_roles,
)
from services.attendance_service import DEFAULT_PRIVACY_POLICY, get_org_attendance_bundle
from storage import get_storage, validate_safe_key
from utils.backup_monitoring import evaluate_backup_health, get_cached_backup_monitoring_snapshot
from utils.monitoring import get_runtime_telemetry
from utils.pii_crypto import decrypt_pii_dict, decrypt_pii_str, mask_bank_details, mask_pan, mask_uan

router = APIRouter()

CURRENT_PRIVACY_NOTICE_VERSION = "2026.12-draft-v1"

PRIVACY_NOTICE_BODY = {
    "version": CURRENT_PRIVACY_NOTICE_VERSION,
    "status": "Draft pending professional legal review",
    "purpose": (
        "Clock-In collects attendance timestamps, work-location verification (GPS only at check-in/check-out), "
        "leave records, and HR/payroll details strictly for employment administration under Section 7(i) of the "
        "Indian Digital Personal Data Protection (DPDP) Act, 2023."
    ),
    "location_disclosure": (
        "GPS coordinates are captured solely during authorised check-in/check-out actions. "
        "Continuous background tracking is disabled."
    ),
    "biometric_disclosure": (
        "Facial recognition is disabled by default. Hardware biometric sync uses opaque device IDs only."
    ),
    "statutory_retention_notice": (
        "Payroll, tax (TDS/EPF/ESI), and statutory attendance registers may be retained for up to 8 years "
        "where required by Indian labour and tax laws even after an account deletion request."
    ),
    "grievance_contact": {
        "role": "Data Protection & Grievance Officer",
        "email": "privacy@redether.tech",
        "response_sla_days": 7,
    },
}


# ========================================================================
# EMPLOYEE PRIVACY & DPDP RIGHTS ENDPOINTS
# ========================================================================


@router.get("/privacy/notice")
async def get_employee_privacy_notice(user: dict = Depends(current_user)):
    oid = org_id_of(user) if user.get("role") != "super_admin" else None
    org_priv = DEFAULT_PRIVACY_POLICY
    if oid:
        org = await db.organisations.find_one({"id": oid}, {"_id": 0, "privacy_policy": 1, "name": 1}) or {}
        org_priv = {**DEFAULT_PRIVACY_POLICY, **(org.get("privacy_policy") or {})}
    ack = await db.privacy_consents.find_one(
        {"user_id": user["id"], "notice_version": CURRENT_PRIVACY_NOTICE_VERSION},
        NO_ID,
        sort=[("at", -1)],
    )
    return {
        "notice": PRIVACY_NOTICE_BODY,
        "organisation_privacy_policy": org_priv,
        "acknowledged": bool(ack and ack.get("acknowledged")),
        "acknowledged_at": ack.get("at") if ack else None,
        "optional_consents": (ack or {}).get("optional_consents") or {},
    }


class PrivacyAckIn(BaseModel):
    notice_version: str = Field(default=CURRENT_PRIVACY_NOTICE_VERSION, max_length=40)
    acknowledged: bool = True
    optional_consents: dict[str, bool] = Field(default_factory=dict)


@router.post("/privacy/acknowledge")
async def acknowledge_privacy_notice(body: PrivacyAckIn, user: dict = Depends(current_user)):
    oid = org_id_of(user) if user.get("role") != "super_admin" else "platform"
    doc = {
        "id": new_id(),
        "org_id": oid,
        "user_id": user["id"],
        "notice_version": body.notice_version,
        "acknowledged": body.acknowledged,
        "optional_consents": body.optional_consents,
        "withdrawn": False,
        "at": now_utc().isoformat(),
    }
    await db.privacy_consents.insert_one(dict(doc))
    await record_audit(oid, user["id"], "privacy_notice_acknowledged", "privacy_consent", doc["id"], after={"version": body.notice_version})
    return {"ok": True, "consent": doc}


class WithdrawConsentIn(BaseModel):
    consent_key: str = Field(..., min_length=2, max_length=60)
    reason: str = Field(default="", max_length=300)


@router.post("/privacy/withdraw-consent")
async def withdraw_optional_consent(body: WithdrawConsentIn, user: dict = Depends(current_user)):
    oid = org_id_of(user) if user.get("role") != "super_admin" else "platform"
    ts = now_utc().isoformat()
    doc = {
        "id": new_id(),
        "org_id": oid,
        "user_id": user["id"],
        "consent_key": body.consent_key,
        "withdrawn": True,
        "reason": body.reason.strip(),
        "at": ts,
    }
    await db.privacy_consents.insert_one(dict(doc))
    await record_audit(oid, user["id"], "privacy_consent_withdrawn", "privacy_consent", doc["id"], after={"consent_key": body.consent_key})
    return {"ok": True, "withdrawn": True, "consent_key": body.consent_key}


@router.get("/privacy/my-data-export")
async def export_my_personal_data(user: dict = Depends(current_user)):
    """DPDP Right to Access: export the authenticated employee's own personal records."""
    oid = org_id_of(user)
    uid = user["id"]
    u_doc = await db.users.find_one({"id": uid, "org_id": oid}, NO_ID) or {}
    safe_profile = {
        "id": u_doc.get("id"),
        "employee_code": u_doc.get("employee_code"),
        "name": u_doc.get("name"),
        "email": u_doc.get("email"),
        "phone": u_doc.get("phone"),
        "department": u_doc.get("department"),
        "designation": u_doc.get("designation"),
        "date_of_birth": u_doc.get("date_of_birth"),
        "address": u_doc.get("address"),
        "emergency_contact": u_doc.get("emergency_contact"),
        "pan_masked": mask_pan(u_doc.get("pan")),
        "uan_masked": mask_uan(u_doc.get("uan")),
        "bank_details_masked": mask_bank_details(u_doc.get("bank_details")),
        "joining_date": u_doc.get("joining_date"),
        "employment_status": u_doc.get("employment_status"),
    }
    att = await db.attendance.find({"org_id": oid, "user_id": uid}, {"_id": 0, "date": 1, "punch_in": 1, "punch_out": 1, "status": 1, "hours": 1, "mode": 1, "workplace": 1}).sort("date", -1).limit(365).to_list(365)
    leaves = await db.leaves.find({"org_id": oid, "user_id": uid}, NO_ID).sort("created_at", -1).limit(200).to_list(200)
    consents = await db.privacy_consents.find({"org_id": oid, "user_id": uid}, NO_ID).sort("at", -1).limit(50).to_list(50)
    docs_meta = await db.employee_documents.find({"org_id": oid, "user_id": uid}, {"_id": 0, "id": 1, "doc_type": 1, "title": 1, "verified": 1, "uploaded_at": 1}).to_list(100)

    await record_audit(oid, uid, "employee_data_exported", "user", uid, meta={"attendance_count": len(att), "leaves_count": len(leaves)})
    return {
        "exported_at": now_utc().isoformat(),
        "notice_version": CURRENT_PRIVACY_NOTICE_VERSION,
        "profile": safe_profile,
        "attendance_records": att,
        "leave_records": leaves,
        "documents": docs_meta,
        "privacy_consents": consents,
    }


class DataRequestIn(BaseModel):
    request_type: Literal["account_deletion", "data_correction", "data_access"] = "account_deletion"
    reason: str = Field(..., min_length=5, max_length=500)


@router.post("/privacy/deletion-request")
async def submit_data_or_deletion_request(body: DataRequestIn, user: dict = Depends(current_user)):
    """
    Tracked DPDP data / account deletion request workflow.
    Never automatically deletes legally required employment/payroll records;
    routes to HR Admin / DPO with full audit trail.
    """
    oid = org_id_of(user)
    doc = {
        "id": new_id(),
        "org_id": oid,
        "user_id": user["id"],
        "user_name": user.get("name"),
        "employee_code": user.get("employee_code"),
        "request_type": body.request_type,
        "reason": body.reason.strip(),
        "status": "pending_hr_review",
        "statutory_retention_note": PRIVACY_NOTICE_BODY["statutory_retention_notice"],
        "created_at": now_utc().isoformat(),
    }
    await db.data_requests.insert_one(dict(doc))
    await record_audit(oid, user["id"], f"privacy_{body.request_type}_requested", "data_request", doc["id"], after={"request_type": body.request_type})
    return {"ok": True, "request": doc}


@router.get("/org-admin/privacy/requests")
async def list_org_privacy_requests(user: dict = Depends(require_roles("org_admin", "hr_admin", "principal"))):
    oid = org_id_of(user)
    return await db.data_requests.find({"org_id": oid}, NO_ID).sort("created_at", -1).limit(200).to_list(200)


class DataRequestDecisionIn(BaseModel):
    status: Literal["approved_for_erasure", "retained_statutory", "completed", "rejected"]
    remarks: str = Field(default="", max_length=500)


@router.post("/org-admin/privacy/requests/{req_id}/decide")
async def decide_org_privacy_request(
    req_id: str,
    body: DataRequestDecisionIn,
    user: dict = Depends(require_roles("org_admin", "hr_admin")),
):
    oid = org_id_of(user)
    req = await db.data_requests.find_one({"id": req_id, "org_id": oid}, NO_ID)
    if not req:
        raise HTTPException(404, "Privacy request not found")
    if req["user_id"] == user["id"]:
        raise HTTPException(403, "Self-approval of privacy requests is not permitted")
    ts = now_utc().isoformat()
    await db.data_requests.update_one(
        {"id": req_id, "org_id": oid},
        {"$set": {"status": body.status, "remarks": body.remarks.strip(), "decided_by": user["id"], "decided_at": ts}},
    )
    await record_audit(oid, user["id"], f"privacy_request_{body.status}", "data_request", req_id, after={"status": body.status})
    return {"ok": True, "status": body.status}


def _is_missing_storage_error(exc: Exception) -> bool:
    """Return True when storage reports the object is already absent (idempotent delete)."""
    if isinstance(exc, FileNotFoundError):
        return True
    if isinstance(exc, HTTPException) and exc.status_code == 404:
        return True
    code = str(getattr(exc, "response", {}).get("Error", {}).get("Code", ""))
    if code in ("404", "NoSuchKey", "NotFound"):
        return True
    msg = str(exc)
    return "NoSuchKey" in msg or "NotFound" in msg or "404" in msg


def _validate_org_owned_selfie_key(path: str, oid: str) -> bool:
    """Validate safe key format AND strict organisation prefix ownership (`{oid}/...`)."""
    if not isinstance(path, str) or not path.strip():
        return False
    try:
        safe = validate_safe_key(path)
    except HTTPException:
        return False
    return safe.startswith(f"{oid}/")


async def _is_object_referenced_elsewhere(
    oid: str,
    path: str,
    expiring_att_ids: set[str],
) -> bool:
    """
    Protect active attendance selfies, cross-org records, profile photos, logos,
    employee documents, and expense receipts from accidental deletion if an object
    path is shared.
    """
    # 1. Any non-expiring attendance record (active in this org OR any record in another org)
    other_att = await db.attendance.find_one(
        {
            "id": {"$nin": list(expiring_att_ids)},
            "$or": [{"selfie_path": path}, {"sessions.selfie_path": path}],
        },
        {"_id": 0, "id": 1},
    )
    if other_att:
        return True

    # 2. User profile photos, org logos, employee documents, or expense claims
    if await db.users.find_one({"profile_photo_key": path}, {"_id": 0, "id": 1}):
        return True
    if await db.organisations.find_one({"logo_key": path}, {"_id": 0, "id": 1}):
        return True
    if await db.employee_documents.find_one(
        {"$or": [{"file_path": path}, {"storage_path": path}, {"url": path}]},
        {"_id": 0, "id": 1},
    ):
        return True
    if await db.claims.find_one({"receipt_path": path}, {"_id": 0, "id": 1}):
        return True

    return False


@router.post("/org-admin/privacy/purge-expired-full")
async def purge_expired_location_and_photos(
    dry_run: bool = False,
    user: dict = Depends(require_roles("org_admin", "hr_admin")),
):
    """
    Purges expired GPS coordinates (including out_lat/out_lng & sessions[]) AND expired
    attendance selfies (both R2/storage objects and MongoDB references) per the
    organisation's location_retention_days and photo_retention_days.
    Preserves DB references on storage deletion failures so cleanup can safely retry.
    """
    oid = org_id_of(user)
    org = await db.organisations.find_one({"id": oid}, NO_ID) or {}
    priv = {**DEFAULT_PRIVACY_POLICY, **(org.get("privacy_policy") or {})}
    loc_days = int(priv.get("location_retention_days", 180))
    photo_days = int(priv.get("photo_retention_days", 90))

    loc_cutoff = (now_utc().date() - timedelta(days=loc_days)).isoformat()
    photo_cutoff = (now_utc().date() - timedelta(days=photo_days)).isoformat()

    loc_q = {
        "org_id": oid,
        "date": {"$lt": loc_cutoff},
        "$or": [{"in_lat": {"$ne": None}}, {"out_lat": {"$ne": None}}, {"sessions.in_lat": {"$ne": None}}],
    }
    photo_q = {
        "org_id": oid,
        "date": {"$lt": photo_cutoff},
        "$or": [{"selfie_path": {"$ne": None}}, {"sessions.selfie_path": {"$ne": None}}],
    }

    loc_recs = await db.attendance.find(loc_q, NO_ID).to_list(2000)
    photo_recs = await db.attendance.find(photo_q, NO_ID).to_list(2000)

    r2_deleted = 0
    r2_already_missing = 0
    r2_failed = 0
    r2_skipped_shared = 0
    r2_skipped_invalid = 0
    photos_purged_records = 0

    if not dry_run:
        for r in loc_recs:
            new_sess = []
            for s in (r.get("sessions") or []):
                s2 = dict(s)
                for k in ("in_lat", "in_lng", "out_lat", "out_lng"):
                    s2[k] = None
                new_sess.append(s2)
            await db.attendance.update_one(
                {"id": r["id"], "org_id": oid},
                {"$set": {"in_lat": None, "in_lng": None, "out_lat": None, "out_lng": None, "last_lat": None, "last_lng": None, "sessions": new_sess}},
            )

        if photo_recs:
            store = get_storage()
            expiring_ids = {r["id"] for r in photo_recs if r.get("id")}
            path_outcomes: dict[str, str] = {}

            async def _process_selfie_path(path: str) -> str:
                if path in path_outcomes:
                    return path_outcomes[path]
                if not _validate_org_owned_selfie_key(path, oid):
                    path_outcomes[path] = "skipped_invalid"
                    return "skipped_invalid"
                if await _is_object_referenced_elsewhere(oid, path, expiring_ids):
                    path_outcomes[path] = "skipped_shared"
                    return "skipped_shared"
                try:
                    deleted = await run_in_threadpool(store.delete, path)
                    outcome = "deleted" if deleted is not False else "already_missing"
                except Exception as exc:
                    if _is_missing_storage_error(exc):
                        outcome = "already_missing"
                    else:
                        outcome = "failed"
                if outcome in ("deleted", "already_missing"):
                    await db.files.update_many(
                        {"org_id": oid, "storage_path": path, "is_deleted": {"$ne": True}},
                        {"$set": {"is_deleted": True, "deleted_at": now_utc().isoformat(), "deleted_reason": "privacy_retention_purge"}},
                    )
                path_outcomes[path] = outcome
                return outcome

            clearable = {"deleted", "already_missing", "skipped_shared"}
            for r in photo_recs:
                changed = False
                top_path = r.get("selfie_path")
                new_top = top_path
                if top_path:
                    oc = await _process_selfie_path(top_path)
                    if oc in clearable:
                        new_top = None
                        changed = True

                new_sess = []
                for s in (r.get("sessions") or []):
                    s2 = dict(s)
                    sp = s2.get("selfie_path")
                    if sp:
                        oc = await _process_selfie_path(sp)
                        if oc in clearable:
                            s2["selfie_path"] = None
                            changed = True
                    new_sess.append(s2)

                if changed:
                    await db.attendance.update_one(
                        {"id": r["id"], "org_id": oid},
                        {"$set": {"selfie_path": new_top, "sessions": new_sess}},
                    )
                    photos_purged_records += 1

            for oc in path_outcomes.values():
                if oc == "deleted":
                    r2_deleted += 1
                elif oc == "already_missing":
                    r2_already_missing += 1
                elif oc == "failed":
                    r2_failed += 1
                elif oc == "skipped_shared":
                    r2_skipped_shared += 1
                elif oc == "skipped_invalid":
                    r2_skipped_invalid += 1

        await record_audit(
            oid,
            user["id"],
            "privacy_retention_purge",
            "organisation",
            oid,
            after={
                "locations_purged": len(loc_recs),
                "photos_purged": photos_purged_records,
                "r2_deleted": r2_deleted,
                "r2_already_missing": r2_already_missing,
                "r2_failed": r2_failed,
                "r2_skipped_shared": r2_skipped_shared,
                "r2_skipped_invalid": r2_skipped_invalid,
            },
        )

    return {
        "ok": True,
        "dry_run": dry_run,
        "location_retention_days": loc_days,
        "photo_retention_days": photo_days,
        "locations_purged": len(loc_recs),
        "photos_purged": len(photo_recs) if dry_run else photos_purged_records,
        "r2_deleted": r2_deleted,
        "r2_already_missing": r2_already_missing,
        "r2_failed": r2_failed,
        "r2_skipped_shared": r2_skipped_shared,
        "r2_skipped_invalid": r2_skipped_invalid,
        "face_recognition_enabled": False,
    }


# ========================================================================
# SUPER ADMIN SYSTEM HEALTH DASHBOARD (REAL METRICS ONLY)
# ========================================================================


@router.get("/super-admin/system-health")
async def super_admin_system_health(user: dict = Depends(require_roles("super_admin"))):
    """
    Returns real measured backend, database, backup, storage, job, and error telemetry.
    Displays 'Not configured' where external monitoring is unset; never fabricates metrics.
    """
    t0 = time.perf_counter()
    db_ok = False
    db_ping_ms = None
    storage_stats: dict[str, Any] = {"status": "Not configured"}
    try:
        await db.command("ping")
        db_ok = True
        db_ping_ms = round((time.perf_counter() - t0) * 1000, 1)
        st = await db.command("dbStats")
        storage_stats = {
            "data_size_mb": round((st.get("dataSize") or 0) / (1024 * 1024), 2),
            "storage_size_mb": round((st.get("storageSize") or 0) / (1024 * 1024), 2),
            "collections": st.get("collections", 0),
            "objects": st.get("objects", 0),
        }
    except Exception:
        db_ok = False

    active_orgs = await db.organisations.count_documents({"status": "active"}) if db_ok else None
    total_orgs = await db.organisations.count_documents({}) if db_ok else None
    total_emps = await db.users.count_documents({"role": {"$ne": "super_admin"}}) if db_ok else None

    # Primary: isolated sanitized R2 backup monitoring store (60s TTL cache, bounded timeouts)
    monitor_snap = await run_in_threadpool(get_cached_backup_monitoring_snapshot)
    backup_info = dict(monitor_snap["database"])

    # Backward-compatible fallback: check BOTH `latest_backup` and `last_backup` in db.meta
    # (preserves compatibility with read-only --no-record-meta as well as legacy db.meta writes)
    if backup_info.get("status") == "Not configured" and db_ok:
        meta_docs = await db.meta.find(
            {"id": {"$in": ["latest_backup", "last_backup"]}}, NO_ID
        ).to_list(2)
        meta_by_id = {m.get("id"): m for m in meta_docs if isinstance(m, dict)}
        backup_meta = meta_by_id.get("latest_backup") or meta_by_id.get("last_backup")
        if backup_meta:
            ts = backup_meta.get("at") or backup_meta.get("created_at")
            colls = backup_meta.get("collection_counts")
            coll_count = len(colls) if isinstance(colls, dict) else backup_meta.get("collection_count")
            synth_doc = {
                "last_attempt": {"at": ts, "status": "ok"},
                "last_successful_backup": {
                    "at": ts,
                    "size_bytes": backup_meta.get("encrypted_size_bytes") or backup_meta.get("size_bytes"),
                    "collection_count": coll_count,
                    "total_documents": backup_meta.get("total_documents"),
                    "encrypted": True,
                    "uploaded_to_r2": bool(backup_meta.get("uploaded_to_r2", True)),
                    "verified_in_r2": bool(backup_meta.get("verified_in_r2", backup_meta.get("uploaded_to_r2", True))),
                },
            }
            backup_info = evaluate_backup_health(synth_doc, "ok", include_next_schedule=True)
            backup_info["source"] = f"db.meta:{backup_meta.get('id')}"
            if backup_meta.get("filename"):
                backup_info["file"] = backup_meta.get("filename")
        else:
            backups_dir = Path(__file__).resolve().parent.parent / "backups"
            local_enc = sorted(backups_dir.glob("*.bson.gz.enc"), key=lambda p: p.stat().st_mtime, reverse=True) if backups_dir.exists() else []
            if local_enc:
                latest = local_enc[0]
                ts = datetime.fromtimestamp(latest.stat().st_mtime, tz=timezone.utc).isoformat()
                synth_doc = {
                    "last_attempt": {"at": ts, "status": "ok"},
                    "last_successful_backup": {
                        "at": ts,
                        "size_bytes": latest.stat().st_size,
                        "encrypted": True,
                        "uploaded_to_r2": False,
                        "verified_in_r2": False,
                    },
                }
                backup_info = evaluate_backup_health(synth_doc, "ok", include_next_schedule=True)
                backup_info["source"] = "local_snapshot"
                backup_info["file"] = latest.name

    telemetry = get_runtime_telemetry()
    scheduler_health = monitor_snap["missed_checkout_scheduler"]
    alert_health = monitor_snap["alert_submission"]
    bg_jobs = dict(telemetry["background_jobs"])
    bg_jobs["missed_checkout_scheduler"] = {
        "status": scheduler_health.get("status", "Not configured"),
        "last_successful_execution": scheduler_health.get("last_successful_execution"),
        "last_attempted_execution": scheduler_health.get("last_attempted_execution"),
        "error_code": scheduler_health.get("error_code"),
        "source": scheduler_health.get("source", "none"),
    }
    return {
        "backend_health": "ok" if db_ok else "degraded",
        "database_connectivity": "connected" if db_ok else "disconnected",
        "database_ping_ms": db_ping_ms,
        "api_response_time_avg_ms": telemetry["api_response_time_avg_ms"],
        "api_response_time_p95_ms": telemetry["api_response_time_p95_ms"],
        "backup": backup_info,
        "private_storage_backup": monitor_snap["storage"],
        "incremental_journal": monitor_snap["journal"],
        "missed_checkout_scheduler": scheduler_health,
        "alert_submission": alert_health,
        "monitoring_checked_at": monitor_snap.get("checked_at"),
        "monitoring_freshness": monitor_snap.get("monitoring_freshness"),
        "background_jobs": bg_jobs,
        "attendance_metrics": {
            "success_count": telemetry["counters"]["attendance_success"],
            "failure_count": telemetry["counters"]["attendance_failure"],
        },
        "email_failures": telemetry["counters"]["email_failures"],
        "http_500_count": telemetry["counters"]["http_500_total"],
        "storage": storage_stats,
        "recent_errors": telemetry["recent_errors"],
        "external_monitoring": telemetry["external_monitoring"],
        "active_organisations": active_orgs,
        "total_organisations": total_orgs,
        "registered_employees": total_emps,
        "checked_at": now_utc().isoformat(),
    }
