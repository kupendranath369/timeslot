"""
Clock-In Stage 4B.3 — Privacy / DPDP Management & Super Admin System Health Router.
"""
from __future__ import annotations

import asyncio
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Literal, Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field
from pymongo.errors import DuplicateKeyError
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


_PURGE_LOCK_TTL_SECONDS = 120
_INPROC_PURGE_LOCKS: dict[str, asyncio.Lock] = {}
_ALLOWED_SELFIE_CATEGORIES = {"selfies", "receipts"}
_ALLOWED_IMAGE_EXTS = {".jpg", ".jpeg", ".png", ".webp", ".heic"}
_AUTH_PERM_OR_BUCKET_ERROR_CODES = {
    "AccessDenied",
    "Forbidden",
    "Unauthorized",
    "InvalidAccessKeyId",
    "SignatureDoesNotMatch",
    "ExpiredToken",
    "InvalidToken",
    "NoSuchBucket",
    "AllAccessDisabled",
    "AccountProblem",
    "MethodNotAllowed",
}
_MISSING_OBJECT_ERROR_CODES = {"NoSuchKey", "NotFound", "404"}


def _classify_storage_delete_error(exc: Exception) -> Literal["already_missing", "failed"]:
    """
    SF-1: Classify a storage deletion exception strictly from structured codes and HTTP metadata.
    - Never uses raw substring '404' matching against exception strings.
    - Explicitly prioritizes permission/auth/missing-bucket errors as 'failed'.
    - Fails closed ('failed') on any unknown, ambiguous, or network error.
    """
    if isinstance(exc, PermissionError):
        return "failed"
    if isinstance(exc, HTTPException):
        if exc.status_code in (401, 403):
            return "failed"
        return "already_missing" if exc.status_code == 404 else "failed"

    resp = getattr(exc, "response", None)
    if isinstance(resp, dict):
        err_code = str((resp.get("Error") or {}).get("Code") or "").strip()
        http_status = (resp.get("ResponseMetadata") or {}).get("HTTPStatusCode")
        # Prioritize auth/permission/missing-bucket errors over any conflicting signal
        if http_status in (401, 403) or err_code in _AUTH_PERM_OR_BUCKET_ERROR_CODES:
            return "failed"
        if err_code in _MISSING_OBJECT_ERROR_CODES and http_status in (None, 404):
            return "already_missing"
        if http_status == 404 and not err_code:
            return "already_missing"
        return "failed"

    if isinstance(exc, FileNotFoundError):
        return "already_missing"
    return "failed"


def _is_missing_storage_error(exc: Exception) -> bool:
    """Backward-compatible wrapper returning True only for unambiguous missing-object errors."""
    return _classify_storage_delete_error(exc) == "already_missing"


def _validate_org_owned_selfie_key(path: str, oid: str, expected_user_id: Optional[str] = None) -> bool:
    """
    SF-2: Strictly validate that `path` is a safe, org-owned, employee-owned attendance
    selfie image key (`{org_id}/{selfies|receipts}/{user_id}/{filename}.{image_ext}`).
    Rejects avatars, logos, documents, non-images, traversal paths, and cross-org keys.
    """
    if not isinstance(path, str) or not path.strip():
        return False
    try:
        safe = validate_safe_key(path)
    except HTTPException:
        return False
    parts = safe.split("/")
    if len(parts) != 4:
        return False
    key_org, category, key_user, filename = parts
    if key_org != oid:
        return False
    if category not in _ALLOWED_SELFIE_CATEGORIES:
        return False
    if expected_user_id and key_user != expected_user_id:
        return False
    ext = Path(filename).suffix.lower()
    if ext not in _ALLOWED_IMAGE_EXTS:
        return False
    return True


_NON_SELFIE_REF_KINDS = {
    "expense_receipt",
    "helpdesk_attachment",
    "support_attachment",
    "task_attachment",
    "leave_attachment",
    "announcement_attachment",
    "extended_request_attachment",
    "employee_document",
    "profile_photo",
    "org_logo",
}


async def _verify_selfie_purpose_and_ownership(
    oid: str,
    expected_user_id: Optional[str],
    path: str,
) -> Literal["verified", "invalid", "ambiguous"]:
    """
    SF-2 / Stage 5C.2C.2 Step 3: Conclusive selfie purpose verification.
    - Dedicated `{oid}/selfies/{uid}/...` prefix is unambiguous selfie storage unless
      `db.files` contradicts ownership, MIME, or records a non-selfie ref_kind.
    - Shared `{oid}/receipts/{uid}/...` prefix REQUIRES explicit `attendance_selfie`
      purpose/ref_kind in `db.files` with ZERO non-selfie ref_kinds; otherwise returns
      'ambiguous' so physical R2 deletion is skipped safely.
    """
    parts = path.split("/")
    category = parts[1] if len(parts) == 4 else ""
    fdoc = await db.files.find_one({"storage_path": path}, NO_ID)
    if fdoc:
        if fdoc.get("org_id") != oid:
            return "invalid"
        if expected_user_id and fdoc.get("owner_id") and fdoc.get("owner_id") != expected_user_id:
            return "invalid"
        ct = str(fdoc.get("content_type") or "").lower()
        if ct and not ct.startswith("image/"):
            return "invalid"
        ref_kinds = set(fdoc.get("ref_kinds") or [])
        if ref_kinds & _NON_SELFIE_REF_KINDS:
            return "ambiguous"
        purpose = str(fdoc.get("purpose") or "").strip().lower()
        if purpose and purpose != "attendance_selfie":
            return "ambiguous"
        if category == "selfies":
            return "verified"
        if purpose == "attendance_selfie" or "attendance_selfie" in ref_kinds:
            return "verified"
        return "ambiguous"

    # No db.files metadata: dedicated selfies/ prefix is unambiguous; shared receipts/ is ambiguous!
    return "verified" if category == "selfies" else "ambiguous"


async def _is_object_referenced_elsewhere(
    oid: str,
    path: str,
    expiring_att_ids: set[str],
) -> bool:
    """
    SF-3: Protect active attendance selfies, offline attendance, cross-org records,
    profile photos, logos, employee documents, expense claims, helpdesk tickets,
    support tickets, announcements, and extended requests from accidental deletion.
    """
    # 1. Any non-expiring attendance record (active in this org OR any record in another org)
    if await db.attendance.find_one(
        {
            "id": {"$nin": list(expiring_att_ids)},
            "$or": [{"selfie_path": path}, {"sessions.selfie_path": path}],
        },
        {"_id": 0, "id": 1},
    ):
        return True

    # 2. Pending/synced offline attendance records (selfie_url or evidence_url)
    if await db.offline_attendance.find_one(
        {"$or": [{"selfie_url": path}, {"evidence_url": path}]},
        {"_id": 0, "id": 1},
    ):
        return True

    # 3. User profile photos & org logos
    if await db.users.find_one(
        {"$or": [{"profile_photo_key": path}, {"profile_photo_url": path}]},
        {"_id": 0, "id": 1},
    ):
        return True
    if await db.organisations.find_one(
        {"$or": [{"logo_key": path}, {"logo_url": path}]},
        {"_id": 0, "id": 1},
    ):
        return True

    # 4. Employee documents & expense claims
    if await db.employee_documents.find_one(
        {"$or": [{"file_path": path}, {"storage_path": path}, {"url": path}]},
        {"_id": 0, "id": 1},
    ):
        return True
    if await db.claims.find_one({"receipt_path": path}, {"_id": 0, "id": 1}):
        return True

    # 5. Helpdesk tickets, support tickets, tasks, leaves, announcements, and extended requests
    if await db.helpdesk_tickets.find_one(
        {"$or": [{"attachment_url": path}, {"comments.attachment_url": path}]},
        {"_id": 0, "id": 1},
    ):
        return True
    if await db.support_tickets.find_one({"attachment_url": path}, {"_id": 0, "id": 1}):
        return True
    if await db.tasks.find_one({"attachment_url": path}, {"_id": 0, "id": 1}):
        return True
    if await db.leaves.find_one({"attachment_url": path}, {"_id": 0, "id": 1}):
        return True
    if await db.announcements.find_one({"attachment_url": path}, {"_id": 0, "id": 1}):
        return True
    if await db.extended_requests.find_one(
        {"$or": [{"attachment_url": path}, {"document_url": path}]},
        {"_id": 0, "id": 1},
    ):
        return True

    return False


async def _acquire_purge_lease(oid: str, actor_id: str, ttl_seconds: int = _PURGE_LOCK_TTL_SECONDS) -> str:
    """
    SF-3 / Stage 5C.2C.2 Step 1: Atomically acquire a per-organisation purge lease keyed by
    MongoDB's native unique `_id` (`purge:{oid}`) so simultaneous multi-worker first-inserts
    are guaranteed mutually exclusive without requiring custom indexes or TTL thread timing.
    Raises HTTP 409 if an unexpired lease is already held for the same organisation.
    """
    lock_id = f"purge:{oid}"
    token = new_id()
    now_dt = now_utc()
    now_iso = now_dt.isoformat()
    exp_iso = (now_dt + timedelta(seconds=max(10, int(ttl_seconds)))).isoformat()

    # 1. Atomic takeover of an expired lease
    res = await db.privacy_purge_locks.update_one(
        {"_id": lock_id, "expires_at": {"$lte": now_iso}},
        {"$set": {"id": lock_id, "token": token, "org_id": oid, "actor_id": actor_id, "acquired_at": now_iso, "expires_at": exp_iso}},
    )
    if res.matched_count == 1:
        return token

    # 2. Check for active unexpired lease
    existing = await db.privacy_purge_locks.find_one({"_id": lock_id})
    if existing and str(existing.get("expires_at") or "") > now_iso:
        raise HTTPException(409, "A privacy retention purge is already in progress for this organisation")

    # 3. Atomic first-insert using MongoDB's unique `_id` constraint
    try:
        await db.privacy_purge_locks.insert_one({
            "_id": lock_id,
            "id": lock_id,
            "org_id": oid,
            "token": token,
            "actor_id": actor_id,
            "acquired_at": now_iso,
            "expires_at": exp_iso,
        })
        return token
    except DuplicateKeyError:
        raise HTTPException(409, "A privacy retention purge is already in progress for this organisation")


async def _renew_purge_lease(oid: str, token: str, ttl_seconds: int = _PURGE_LOCK_TTL_SECONDS) -> bool:
    """Renew lease ONLY if still owned by `token` and unexpired. Returns False if lost."""
    lock_id = f"purge:{oid}"
    now_dt = now_utc()
    now_iso = now_dt.isoformat()
    exp_iso = (now_dt + timedelta(seconds=max(10, int(ttl_seconds)))).isoformat()
    res = await db.privacy_purge_locks.update_one(
        {"_id": lock_id, "token": token, "expires_at": {"$gt": now_iso}},
        {"$set": {"expires_at": exp_iso, "renewed_at": now_iso}},
    )
    return res.matched_count == 1


async def _release_purge_lease(oid: str, token: str) -> bool:
    """Release lease ONLY if owned by `token` (never deletes another worker's lease)."""
    lock_id = f"purge:{oid}"
    res = await db.privacy_purge_locks.delete_one({"_id": lock_id, "token": token})
    return res.deleted_count == 1


async def _recover_stale_quarantines(oid: str, store: Any = None) -> dict[str, int]:
    """
    CR-1 (Stage 5C.2C.4): Durable crash recovery for stale quarantined / delete_attempted /
    uncertain_r2_state `db.files` records.
    - `quarantined` (crash BEFORE physical delete): safe to restore `is_deleted: False`.
    - `delete_attempted` or `uncertain_r2_state` (crash AFTER delete attempt or timeout):
      NEVER restores availability automatically without verifying physical existence via
      `store.exists(path)`. Finalizes `deleted_confirmed` only if absence is confirmed;
      keeps `uncertain_r2_state` (quarantined) if storage cannot confirm existence.
    """
    now_dt = now_utc()
    now_iso = now_dt.isoformat()
    next_exp = (now_dt + timedelta(seconds=_PURGE_LOCK_TTL_SECONDS)).isoformat()
    stale = await db.files.find(
        {
            "org_id": oid,
            "$or": [
                {
                    "purge_quarantine_token": {"$exists": True, "$ne": None},
                    "$or": [
                        {"purge_quarantine_expires_at": {"$lte": now_iso}},
                        {"purge_quarantine_expires_at": {"$exists": False}},
                    ],
                },
                {"purge_state": "uncertain_r2_state"},
            ],
        },
        NO_ID,
    ).to_list(500)

    counts = {"recovered_restored": 0, "recovered_confirmed_deleted": 0, "kept_uncertain": 0}
    if not stale:
        return counts

    storage_backend = store or get_storage()
    for fdoc in stale:
        sp = fdoc.get("storage_path")
        if not sp:
            continue
        p_state = fdoc.get("purge_state")
        q_tok = fdoc.get("purge_quarantine_token")
        match_q: dict[str, Any] = {"org_id": oid, "storage_path": sp}
        if q_tok is not None:
            match_q["purge_quarantine_token"] = q_tok

        if fdoc.get("r2_deleted_confirmed") or p_state == "deleted_confirmed":
            await db.files.update_one(
                match_q,
                {"$set": {"purge_state": "deleted_confirmed", "r2_deleted_confirmed": True, "is_deleted": True}, "$unset": {"purge_quarantine_token": "", "purge_quarantine_expires_at": ""}},
            )
            counts["recovered_confirmed_deleted"] += 1
            continue

        if p_state == "quarantined":
            # Crashed BEFORE any physical deletion attempt -> safe to restore availability
            await db.files.update_one(
                {**match_q, "purge_state": "quarantined"},
                {
                    "$set": {"is_deleted": False},
                    "$unset": {"deleted_at": "", "deleted_reason": "", "purge_quarantine_token": "", "purge_quarantined_at": "", "purge_quarantine_expires_at": "", "purge_state": ""},
                },
            )
            counts["recovered_restored"] += 1
            continue

        # `delete_attempted`, `uncertain_r2_state`, or legacy quarantined record without state:
        # MUST verify physical existence in storage before deciding!
        exists_fn = getattr(storage_backend, "exists", None)
        if not callable(exists_fn):
            await db.files.update_one(
                match_q,
                {"$set": {"is_deleted": True, "purge_state": "uncertain_r2_state", "purge_quarantine_expires_at": next_exp}},
            )
            counts["kept_uncertain"] += 1
            continue

        try:
            still_exists = await run_in_threadpool(exists_fn, sp)
        except Exception:
            # Permission error, network failure, or ambiguous storage error -> keep quarantined!
            await db.files.update_one(
                match_q,
                {"$set": {"is_deleted": True, "purge_state": "uncertain_r2_state", "purge_quarantine_expires_at": next_exp}},
            )
            counts["kept_uncertain"] += 1
            continue

        if not still_exists:
            # Confirmed physically absent -> finalize deleted_confirmed
            await db.files.update_one(
                match_q,
                {
                    "$set": {"is_deleted": True, "purge_state": "deleted_confirmed", "r2_deleted_confirmed": True},
                    "$unset": {"purge_quarantine_token": "", "purge_quarantine_expires_at": ""},
                },
            )
            counts["recovered_confirmed_deleted"] += 1
        else:
            # Confirmed still physically present -> safe to restore availability for retry/read
            await db.files.update_one(
                match_q,
                {
                    "$set": {"is_deleted": False},
                    "$unset": {"deleted_at": "", "deleted_reason": "", "purge_quarantine_token": "", "purge_quarantined_at": "", "purge_quarantine_expires_at": "", "purge_state": ""},
                },
            )
            counts["recovered_restored"] += 1

    return counts


@router.post("/org-admin/privacy/purge-expired-full")
async def purge_expired_location_and_photos(
    dry_run: bool = False,
    user: dict = Depends(require_roles("org_admin", "hr_admin")),
):
    """
    Purges expired GPS coordinates (including out_lat/out_lng & sessions[]) AND expired
    attendance selfies (both R2/storage objects and MongoDB references) per the
    organisation's location_retention_days and photo_retention_days.
    Enforces atomic per-org purge lease, strict selfie ownership, two-phase quarantine
    reference re-checks, and conditional DB updates.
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

    if dry_run:
        loc_recs = await db.attendance.find(loc_q, NO_ID).to_list(2000)
        photo_recs = await db.attendance.find(photo_q, NO_ID).to_list(2000)
        return {
            "ok": True,
            "dry_run": True,
            "location_retention_days": loc_days,
            "photo_retention_days": photo_days,
            "locations_purged": len(loc_recs),
            "photos_purged": len(photo_recs),
            "r2_deleted": 0,
            "r2_already_missing": 0,
            "r2_failed": 0,
            "r2_skipped_shared": 0,
            "r2_skipped_invalid": 0,
            "conditional_update_skipped": 0,
            "face_recognition_enabled": False,
        }

    # Acquire in-process guard (for same-worker async concurrency) + MongoDB atomic lease (multi-worker)
    inproc = _INPROC_PURGE_LOCKS.setdefault(oid, asyncio.Lock())
    if inproc.locked():
        raise HTTPException(409, "A privacy retention purge is already in progress for this organisation")

    async with inproc:
        lease_token = await _acquire_purge_lease(oid, user["id"])
        r2_deleted = 0
        r2_already_missing = 0
        r2_failed = 0
        r2_skipped_shared = 0
        r2_skipped_invalid = 0
        r2_skipped_ambiguous = 0
        recovery_summary: dict[str, int] = {"recovered_restored": 0, "recovered_confirmed_deleted": 0, "kept_uncertain": 0}
        conditional_update_skipped = 0
        photos_purged_records = 0
        loc_recs: list[dict] = []

        try:
            store = get_storage()
            recovery_summary = await _recover_stale_quarantines(oid, store=store)
            loc_recs = await db.attendance.find(loc_q, NO_ID).to_list(2000)
            photo_recs = await db.attendance.find(photo_q, NO_ID).to_list(2000)

            for r in loc_recs:
                new_sess = []
                for s in (r.get("sessions") or []):
                    s2 = dict(s)
                    for k in ("in_lat", "in_lng", "out_lat", "out_lng"):
                        s2[k] = None
                    new_sess.append(s2)
                await db.attendance.update_one(
                    {"id": r["id"], "org_id": oid, "date": {"$lt": loc_cutoff}},
                    {"$set": {"in_lat": None, "in_lng": None, "out_lat": None, "out_lng": None, "last_lat": None, "last_lng": None, "sessions": new_sess}},
                )

            if photo_recs:
                expiring_ids = {r["id"] for r in photo_recs if r.get("id")}
                path_outcomes: dict[str, str] = {}

                async def _process_selfie_path(path: str, rec_user_id: Optional[str]) -> str:
                    if path in path_outcomes:
                        return path_outcomes[path]
                    if not await _renew_purge_lease(oid, lease_token):
                        path_outcomes[path] = "failed"
                        return "failed"
                    if not _validate_org_owned_selfie_key(path, oid, rec_user_id):
                        path_outcomes[path] = "skipped_invalid"
                        return "skipped_invalid"
                    purpose_state = await _verify_selfie_purpose_and_ownership(oid, rec_user_id, path)
                    if purpose_state == "invalid":
                        path_outcomes[path] = "skipped_invalid"
                        return "skipped_invalid"
                    if purpose_state == "ambiguous":
                        path_outcomes[path] = "skipped_ambiguous"
                        return "skipped_ambiguous"
                    if await _is_object_referenced_elsewhere(oid, path, expiring_ids):
                        path_outcomes[path] = "skipped_shared"
                        return "skipped_shared"

                    # CR-1 State 1: Atomic single-document `quarantined` mark on `db.files`
                    q_now = now_utc()
                    q_ts = q_now.isoformat()
                    q_exp = (q_now + timedelta(seconds=_PURGE_LOCK_TTL_SECONDS)).isoformat()
                    has_file_doc = await db.files.find_one({"org_id": oid, "storage_path": path}, {"_id": 0, "is_deleted": 1, "purge_state": 1, "active_refs": 1})
                    quarantined = False
                    if has_file_doc is not None:
                        # Protect if any non-selfie active_ref is pinned
                        non_selfie_active = [
                            ref for ref in (has_file_doc.get("active_refs") or [])
                            if not str(ref).startswith("attendance_selfie:")
                        ]
                        if non_selfie_active:
                            path_outcomes[path] = "skipped_shared"
                            return "skipped_shared"
                        if has_file_doc.get("purge_state") == "deleted_confirmed":
                            path_outcomes[path] = "already_missing"
                            return "already_missing"
                        if has_file_doc.get("purge_state") == "uncertain_r2_state":
                            path_outcomes[path] = "failed"
                            return "failed"

                        q_doc = await db.files.find_one_and_update(
                            {
                                "org_id": oid,
                                "storage_path": path,
                                "is_deleted": False,
                                "$and": [
                                    {"$or": [{"purge_quarantine_token": {"$exists": False}}, {"purge_quarantine_token": None}]},
                                    {"$or": [{"purge_state": {"$exists": False}}, {"purge_state": None}]},
                                ],
                                "ref_kinds": {"$nin": list(_NON_SELFIE_REF_KINDS)},
                            },
                            {
                                "$set": {
                                    "is_deleted": True,
                                    "deleted_at": q_ts,
                                    "deleted_reason": "privacy_retention_purge",
                                    "purge_state": "quarantined",
                                    "purge_quarantine_token": lease_token,
                                    "purge_quarantined_at": q_ts,
                                    "purge_quarantine_expires_at": q_exp,
                                }
                            },
                        )
                        if q_doc is None:
                            if not has_file_doc.get("is_deleted"):
                                path_outcomes[path] = "skipped_shared"
                                return "skipped_shared"
                        else:
                            quarantined = True

                    # Post-quarantine re-check across all 12 collections + lease verification
                    still_ref = await _is_object_referenced_elsewhere(oid, path, expiring_ids)
                    lease_ok = await _renew_purge_lease(oid, lease_token)
                    if still_ref or not lease_ok:
                        if quarantined:
                            # Safe to restore because physical delete has NOT been attempted yet
                            await db.files.update_one(
                                {"org_id": oid, "storage_path": path, "purge_quarantine_token": lease_token, "purge_state": "quarantined"},
                                {"$set": {"is_deleted": False}, "$unset": {"deleted_at": "", "deleted_reason": "", "purge_quarantine_token": "", "purge_quarantined_at": "", "purge_quarantine_expires_at": "", "purge_state": ""}},
                            )
                        outcome_abort = "skipped_shared" if still_ref else "failed"
                        path_outcomes[path] = outcome_abort
                        return outcome_abort

                    # CR-1 State 2: Persist `delete_attempted` BEFORE calling physical storage delete
                    if quarantined:
                        da_res = await db.files.update_one(
                            {"org_id": oid, "storage_path": path, "purge_quarantine_token": lease_token, "purge_state": "quarantined"},
                            {"$set": {"purge_state": "delete_attempted", "delete_attempted_at": now_utc().isoformat()}},
                        )
                        if da_res.matched_count != 1:
                            path_outcomes[path] = "failed"
                            return "failed"

                    # Physical storage deletion with strict SF-1 error classification
                    try:
                        deleted = await run_in_threadpool(store.delete, path)
                        outcome = "deleted" if deleted is not False else "already_missing"
                    except Exception as exc:
                        outcome = _classify_storage_delete_error(exc)

                    if outcome == "failed":
                        if quarantined:
                            # CR-1 State 4: NEVER restore availability after an uncertain/failed delete attempt!
                            await db.files.update_one(
                                {"org_id": oid, "storage_path": path, "purge_quarantine_token": lease_token},
                                {"$set": {"is_deleted": True, "purge_state": "uncertain_r2_state", "purge_quarantine_expires_at": q_exp}},
                            )
                    elif quarantined:
                        # CR-1 State 3: Finalize `deleted_confirmed` and clear quarantine token
                        await db.files.update_one(
                            {"org_id": oid, "storage_path": path, "purge_quarantine_token": lease_token},
                            {"$set": {"purge_state": "deleted_confirmed", "r2_deleted_confirmed": True}, "$unset": {"purge_quarantine_token": "", "purge_quarantine_expires_at": ""}},
                        )

                    path_outcomes[path] = outcome
                    return outcome

                clearable = {"deleted", "already_missing", "skipped_shared"}
                for r in photo_recs:
                    if not await _renew_purge_lease(oid, lease_token):
                        r2_failed += 1
                        break
                    # Re-read live attendance record right before deletion to detect concurrent selfie_path changes
                    live_rec = await db.attendance.find_one(
                        {"id": r["id"], "org_id": oid, "date": {"$lt": photo_cutoff}},
                        NO_ID,
                    )
                    if not live_rec or live_rec.get("selfie_path") != r.get("selfie_path"):
                        conditional_update_skipped += 1
                        continue

                    rec_uid = live_rec.get("user_id")
                    changed = False
                    top_path = live_rec.get("selfie_path")
                    new_top = top_path
                    if top_path:
                        oc = await _process_selfie_path(top_path, rec_uid)
                        if oc in clearable:
                            new_top = None
                            changed = True

                    new_sess = []
                    for s in (live_rec.get("sessions") or []):
                        s2 = dict(s)
                        sp = s2.get("selfie_path")
                        if sp:
                            oc = await _process_selfie_path(sp, rec_uid)
                            if oc in clearable:
                                s2["selfie_path"] = None
                                changed = True
                        new_sess.append(s2)

                    if changed:
                        upd_res = await db.attendance.update_one(
                            {
                                "id": live_rec["id"],
                                "org_id": oid,
                                "date": {"$lt": photo_cutoff},
                                "selfie_path": top_path,
                            },
                            {"$set": {"selfie_path": new_top, "sessions": new_sess}},
                        )
                        if upd_res.matched_count == 1:
                            photos_purged_records += 1
                        else:
                            conditional_update_skipped += 1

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
                    elif oc == "skipped_ambiguous":
                        r2_skipped_ambiguous += 1

            stale_quarantines_recovered = (
                recovery_summary["recovered_restored"] + recovery_summary["recovered_confirmed_deleted"]
            )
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
                    "r2_skipped_ambiguous": r2_skipped_ambiguous,
                    "stale_quarantines_recovered": stale_quarantines_recovered,
                    "recovery_summary": recovery_summary,
                    "conditional_update_skipped": conditional_update_skipped,
                },
            )
        finally:
            await _release_purge_lease(oid, lease_token)

    return {
        "ok": True,
        "dry_run": False,
        "location_retention_days": loc_days,
        "photo_retention_days": photo_days,
        "locations_purged": len(loc_recs),
        "photos_purged": photos_purged_records,
        "r2_deleted": r2_deleted,
        "r2_already_missing": r2_already_missing,
        "r2_failed": r2_failed,
        "r2_skipped_shared": r2_skipped_shared,
        "r2_skipped_invalid": r2_skipped_invalid,
        "r2_skipped_ambiguous": r2_skipped_ambiguous,
        "stale_quarantines_recovered": stale_quarantines_recovered,
        "recovery_summary": recovery_summary,
        "conditional_update_skipped": conditional_update_skipped,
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
