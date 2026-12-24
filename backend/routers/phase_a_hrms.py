"""
Clock-In Phase A — Essential HRMS Expansion Router:
1. Module 1 — Employee Asset Management (/api/assets/*) + Exit Clearance integration
2. Module 2 — HR Helpdesk (/api/helpdesk/*) with strict Confidential Grievance isolation
3. Module 3 — Task & Work Management (/api/tasks/*) (non-intrusive, academic & corporate)

Enforces strict organisation isolation, RBAC, department scoping, audit logging,
and backend module gating (403 when module is disabled for the organisation).
"""
from __future__ import annotations

import csv
import io
from datetime import date, timedelta
from typing import Any, Literal, Optional

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from pydantic import BaseModel, Field

from core import (
    NO_ID,
    create_notification,
    current_user,
    db,
    new_id,
    now_utc,
    org_id_of,
    record_audit,
    require_roles,
    resolve_user_or_rt,
)

router = APIRouter()

# ========================================================================
# BACKEND MODULE GATING HELPER
# ========================================================================

PHASE_A_DEFAULTS = {"assets": True, "helpdesk": True, "tasks": True}


async def require_phase_a_module(oid: str, module_key: Literal["assets", "helpdesk", "tasks"]) -> dict:
    """Enforce backend module gating: return 403 if the module is explicitly disabled."""
    org = await db.organisations.find_one({"id": oid}, NO_ID)
    if not org:
        raise HTTPException(404, "Organisation not found")
    mods = org.get("enabled_modules") or {}
    enabled = bool(mods.get(module_key, PHASE_A_DEFAULTS[module_key]))
    if not enabled:
        raise HTTPException(403, f"The '{module_key}' module is disabled for this organisation")
    return org


def _has_asset_admin(user: dict) -> bool:
    from core import user_roles
    active_role = user.get("role")
    if active_role not in set(user_roles(user)):
        return False
    if active_role in ("org_admin", "hr_admin", "principal"):
        return True
    perms = set(user.get("permissions") or [])
    return "asset_manager" in perms and active_role != "employee"


def _has_grievance_access(user: dict) -> bool:
    """Confidential grievances are strictly restricted to HR Admin, Org Admin, or designated grievance officers."""
    if user.get("role") in ("org_admin", "hr_admin"):
        return True
    perms = set(user.get("permissions") or [])
    return "grievance_officer" in perms


# ========================================================================
# MODULE 1 — EMPLOYEE ASSET MANAGEMENT
# ========================================================================

ASSET_CATEGORIES = (
    "laptop",
    "desktop",
    "mobile_phone",
    "tablet",
    "id_card",
    "access_card",
    "laboratory_equipment",
    "teaching_equipment",
    "office_equipment",
    "furniture",
    "vehicle",
    "other",
)


class AssetCreateIn(BaseModel):
    asset_code: str = Field(..., min_length=2, max_length=60)
    name: str = Field(..., min_length=2, max_length=140)
    category: Literal[
        "laptop", "desktop", "mobile_phone", "tablet", "id_card", "access_card",
        "laboratory_equipment", "teaching_equipment", "office_equipment",
        "furniture", "vehicle", "other",
    ]
    serial_number: str = Field(default="", max_length=100)
    purchase_date: Optional[str] = Field(default=None, pattern=r"^\d{4}-\d{2}-\d{2}$")
    purchase_value: float = Field(default=0.0, ge=0)
    warranty_expiry: Optional[str] = Field(default=None, pattern=r"^\d{4}-\d{2}-\d{2}$")
    condition: Literal["new", "good", "fair", "poor", "damaged"] = "good"
    campus: str = Field(default="Main Campus", max_length=100)
    department: str = Field(default="General", max_length=100)
    notes: str = Field(default="", max_length=500)


class AssetAssignIn(BaseModel):
    user_id: str
    notes: str = Field(default="", max_length=400)


class AssetReturnIn(BaseModel):
    condition: Literal["new", "good", "fair", "poor", "damaged"] = "good"
    notes: str = Field(default="", max_length=400)


class AssetMaintenanceIn(BaseModel):
    issue_description: str = Field(..., min_length=3, max_length=500)
    vendor: str = Field(default="", max_length=120)
    cost: float = Field(default=0.0, ge=0)
    action: Literal["request", "complete"] = "request"
    resolution_notes: str = Field(default="", max_length=400)


class AssetIncidentIn(BaseModel):
    incident_type: Literal["lost", "damaged"]
    description: str = Field(..., min_length=3, max_length=500)


class AssetDisposeIn(BaseModel):
    reason: str = Field(..., min_length=3, max_length=400)
    disposal_value: float = Field(default=0.0, ge=0)


@router.post("/assets")
async def register_asset(body: AssetCreateIn, user: dict = Depends(current_user)):
    oid = org_id_of(user)
    await require_phase_a_module(oid, "assets")
    if not _has_asset_admin(user):
        raise HTTPException(403, "Only Organisation Admin, HR, or Asset Manager can register assets")

    code_u = body.asset_code.strip().upper()
    dup = await db.assets.find_one({"org_id": oid, "asset_code": code_u}, NO_ID)
    if dup:
        raise HTTPException(409, f"Asset ID '{code_u}' already exists in this organisation")

    ts = now_utc().isoformat()
    doc = {
        "id": new_id(),
        "org_id": oid,
        "asset_code": code_u,
        "name": body.name.strip(),
        "category": body.category,
        "serial_number": body.serial_number.strip(),
        "purchase_date": body.purchase_date,
        "purchase_value": round(float(body.purchase_value), 2),
        "warranty_expiry": body.warranty_expiry,
        "condition": body.condition,
        "campus": body.campus.strip() or "Main Campus",
        "department": body.department.strip() or "General",
        "notes": body.notes.strip(),
        "status": "available",
        "assigned_to": None,
        "assigned_to_name": None,
        "assigned_at": None,
        "acknowledgement_status": None,
        "acknowledged_at": None,
        "repair_history": [],
        "created_by": user["id"],
        "created_at": ts,
    }
    await db.assets.insert_one(dict(doc))
    await db.asset_history.insert_one({
        "id": new_id(), "org_id": oid, "asset_id": doc["id"], "asset_code": code_u,
        "event": "registered", "actor_id": user["id"], "actor_name": user["name"],
        "details": f"Registered {doc['name']} ({doc['category']})", "at": ts,
    })
    await record_audit(oid, user["id"], "asset_register", "asset", doc["id"], after={"asset_code": code_u, "category": body.category})
    return doc


@router.get("/assets")
async def list_assets(
    status: Optional[str] = None,
    category: Optional[str] = None,
    department: Optional[str] = None,
    user: dict = Depends(current_user),
):
    oid = org_id_of(user)
    await require_phase_a_module(oid, "assets")
    q: dict[str, Any] = {"org_id": oid}
    if not _has_asset_admin(user):
        if user.get("role") == "hod":
            q["$or"] = [{"department": user.get("department")}, {"assigned_to": user["id"]}]
        else:
            q["assigned_to"] = user["id"]
    if status:
        q["status"] = status
    if category:
        q["category"] = category
    if department and _has_asset_admin(user):
        q["department"] = department
    return await db.assets.find(q, NO_ID).sort("created_at", -1).to_list(1000)


@router.post("/assets/{asset_id}/assign")
async def assign_asset(asset_id: str, body: AssetAssignIn, user: dict = Depends(current_user)):
    oid = org_id_of(user)
    await require_phase_a_module(oid, "assets")
    if not _has_asset_admin(user):
        raise HTTPException(403, "Only authorised Asset Manager / HR / Admin can assign assets")
    asset = await db.assets.find_one({"id": asset_id, "org_id": oid}, NO_ID)
    if not asset:
        raise HTTPException(404, "Asset not found")
    if asset["status"] in ("disposed", "lost"):
        raise HTTPException(400, f"Cannot assign asset in '{asset['status']}' status")
    if asset["status"] == "assigned":
        raise HTTPException(409, "Asset is already assigned; use transfer or return first")

    emp = await db.users.find_one({"id": body.user_id, "org_id": oid, "active": True}, NO_ID)
    if not emp:
        raise HTTPException(404, "Employee not found in your organisation")

    ts = now_utc().isoformat()
    upd = {
        "status": "assigned",
        "assigned_to": emp["id"],
        "assigned_to_name": emp["name"],
        "assigned_to_code": emp.get("employee_code", ""),
        "department": emp.get("department") or asset.get("department"),
        "assigned_at": ts,
        "acknowledgement_status": "pending",
        "acknowledged_at": None,
    }
    await db.assets.update_one({"id": asset_id, "org_id": oid}, {"$set": upd})
    await db.asset_history.insert_one({
        "id": new_id(), "org_id": oid, "asset_id": asset_id, "asset_code": asset["asset_code"],
        "event": "assigned", "to_user_id": emp["id"], "to_user_name": emp["name"],
        "actor_id": user["id"], "actor_name": user["name"], "details": body.notes.strip(), "at": ts,
    })
    await create_notification(
        oid, emp["id"], f"Asset Assigned: {asset['name']} ({asset['asset_code']})",
        "Please acknowledge receipt of this asset in Workplace → Assets.", kind="asset_assigned", ref_id=asset_id,
    )
    await record_audit(oid, user["id"], "asset_assign", "asset", asset_id, after={"assigned_to": emp["id"]})
    return {**asset, **upd}


@router.post("/assets/{asset_id}/acknowledge")
async def acknowledge_asset(asset_id: str, user: dict = Depends(current_user)):
    oid = org_id_of(user)
    await require_phase_a_module(oid, "assets")
    asset = await db.assets.find_one({"id": asset_id, "org_id": oid}, NO_ID)
    if not asset:
        raise HTTPException(404, "Asset not found")
    if asset.get("assigned_to") != user["id"]:
        raise HTTPException(403, "Only the assigned employee can acknowledge receipt of this asset")
    ts = now_utc().isoformat()
    await db.assets.update_one(
        {"id": asset_id, "org_id": oid},
        {"$set": {"acknowledgement_status": "acknowledged", "acknowledged_at": ts}},
    )
    await db.asset_history.insert_one({
        "id": new_id(), "org_id": oid, "asset_id": asset_id, "asset_code": asset["asset_code"],
        "event": "acknowledged", "actor_id": user["id"], "actor_name": user["name"], "details": "Employee confirmed receipt", "at": ts,
    })
    return {"ok": True, "asset_id": asset_id, "acknowledgement_status": "acknowledged", "acknowledged_at": ts}


@router.post("/assets/{asset_id}/transfer")
async def transfer_asset(asset_id: str, body: AssetAssignIn, user: dict = Depends(current_user)):
    oid = org_id_of(user)
    await require_phase_a_module(oid, "assets")
    if not _has_asset_admin(user):
        raise HTTPException(403, "Only authorised Asset Manager / HR / Admin can transfer assets")
    asset = await db.assets.find_one({"id": asset_id, "org_id": oid}, NO_ID)
    if not asset:
        raise HTTPException(404, "Asset not found")
    if asset["status"] == "disposed":
        raise HTTPException(400, "Cannot transfer a disposed asset")
    new_emp = await db.users.find_one({"id": body.user_id, "org_id": oid, "active": True}, NO_ID)
    if not new_emp:
        raise HTTPException(404, "Target employee not found in your organisation")
    prev_uid = asset.get("assigned_to")
    if prev_uid == new_emp["id"]:
        raise HTTPException(400, "Asset is already assigned to this employee")

    ts = now_utc().isoformat()
    upd = {
        "status": "assigned",
        "assigned_to": new_emp["id"],
        "assigned_to_name": new_emp["name"],
        "assigned_to_code": new_emp.get("employee_code", ""),
        "department": new_emp.get("department") or asset.get("department"),
        "assigned_at": ts,
        "acknowledgement_status": "pending",
        "acknowledged_at": None,
    }
    await db.assets.update_one({"id": asset_id, "org_id": oid}, {"$set": upd})
    await db.asset_history.insert_one({
        "id": new_id(), "org_id": oid, "asset_id": asset_id, "asset_code": asset["asset_code"],
        "event": "transferred", "from_user_id": prev_uid, "to_user_id": new_emp["id"],
        "to_user_name": new_emp["name"], "actor_id": user["id"], "actor_name": user["name"],
        "details": body.notes.strip(), "at": ts,
    })
    await create_notification(oid, new_emp["id"], f"Asset Transferred: {asset['name']}", f"Asset {asset['asset_code']} has been transferred to you.", kind="asset_transferred", ref_id=asset_id)
    await record_audit(oid, user["id"], "asset_transfer", "asset", asset_id, before={"assigned_to": prev_uid}, after={"assigned_to": new_emp["id"]})
    return {**asset, **upd}


@router.post("/assets/{asset_id}/return")
async def return_asset(asset_id: str, body: AssetReturnIn, user: dict = Depends(current_user)):
    oid = org_id_of(user)
    await require_phase_a_module(oid, "assets")
    if not _has_asset_admin(user):
        raise HTTPException(403, "Only authorised Asset Manager / HR / Admin can record asset returns")
    asset = await db.assets.find_one({"id": asset_id, "org_id": oid}, NO_ID)
    if not asset:
        raise HTTPException(404, "Asset not found")
    ts = now_utc().isoformat()
    prev_uid = asset.get("assigned_to")
    upd = {
        "status": "available",
        "condition": body.condition,
        "assigned_to": None,
        "assigned_to_name": None,
        "assigned_to_code": None,
        "acknowledgement_status": None,
        "acknowledged_at": None,
        "last_returned_at": ts,
    }
    await db.assets.update_one({"id": asset_id, "org_id": oid}, {"$set": upd})
    await db.asset_history.insert_one({
        "id": new_id(), "org_id": oid, "asset_id": asset_id, "asset_code": asset["asset_code"],
        "event": "returned", "from_user_id": prev_uid, "actor_id": user["id"], "actor_name": user["name"],
        "details": f"Condition: {body.condition}. {body.notes.strip()}", "at": ts,
    })
    await record_audit(oid, user["id"], "asset_return", "asset", asset_id, before={"assigned_to": prev_uid}, after={"status": "available", "condition": body.condition})
    return {**asset, **upd}


@router.post("/assets/{asset_id}/maintenance")
async def asset_maintenance(asset_id: str, body: AssetMaintenanceIn, user: dict = Depends(current_user)):
    oid = org_id_of(user)
    await require_phase_a_module(oid, "assets")
    asset = await db.assets.find_one({"id": asset_id, "org_id": oid}, NO_ID)
    if not asset:
        raise HTTPException(404, "Asset not found")
    if not _has_asset_admin(user) and asset.get("assigned_to") != user["id"]:
        raise HTTPException(403, "Not authorised to log maintenance for this asset")
    ts = now_utc().isoformat()
    entry = {
        "id": new_id(),
        "action": body.action,
        "issue_description": body.issue_description.strip(),
        "vendor": body.vendor.strip(),
        "cost": round(float(body.cost), 2),
        "resolution_notes": body.resolution_notes.strip(),
        "recorded_by": user["id"],
        "recorded_by_name": user["name"],
        "at": ts,
    }
    new_status = "under_maintenance" if body.action == "request" else ("assigned" if asset.get("assigned_to") else "available")
    await db.assets.update_one(
        {"id": asset_id, "org_id": oid},
        {"$set": {"status": new_status}, "$push": {"repair_history": entry}},
    )
    await record_audit(oid, user["id"], f"asset_maintenance_{body.action}", "asset", asset_id, after=entry)
    return {"ok": True, "asset_id": asset_id, "status": new_status, "entry": entry}


@router.post("/assets/{asset_id}/incident")
async def report_asset_incident(asset_id: str, body: AssetIncidentIn, user: dict = Depends(current_user)):
    oid = org_id_of(user)
    await require_phase_a_module(oid, "assets")
    asset = await db.assets.find_one({"id": asset_id, "org_id": oid}, NO_ID)
    if not asset:
        raise HTTPException(404, "Asset not found")
    if not _has_asset_admin(user) and asset.get("assigned_to") != user["id"]:
        raise HTTPException(403, "Not authorised to report an incident for this asset")
    ts = now_utc().isoformat()
    upd = {"status": body.incident_type, "condition": "damaged" if body.incident_type == "damaged" else asset.get("condition")}
    await db.assets.update_one({"id": asset_id, "org_id": oid}, {"$set": upd})
    await db.asset_history.insert_one({
        "id": new_id(), "org_id": oid, "asset_id": asset_id, "asset_code": asset["asset_code"],
        "event": f"incident_{body.incident_type}", "actor_id": user["id"], "actor_name": user["name"],
        "details": body.description.strip(), "at": ts,
    })
    await record_audit(oid, user["id"], f"asset_{body.incident_type}", "asset", asset_id, after={"description": body.description.strip()})
    return {"ok": True, "asset_id": asset_id, "status": body.incident_type}


@router.post("/assets/{asset_id}/dispose")
async def dispose_asset(asset_id: str, body: AssetDisposeIn, user: dict = Depends(current_user)):
    oid = org_id_of(user)
    await require_phase_a_module(oid, "assets")
    if not _has_asset_admin(user):
        raise HTTPException(403, "Only authorised Asset Manager / HR / Admin can dispose assets")
    asset = await db.assets.find_one({"id": asset_id, "org_id": oid}, NO_ID)
    if not asset:
        raise HTTPException(404, "Asset not found")
    ts = now_utc().isoformat()
    upd = {
        "status": "disposed",
        "assigned_to": None,
        "assigned_to_name": None,
        "disposal": {"reason": body.reason.strip(), "disposal_value": round(float(body.disposal_value), 2), "disposed_by": user["id"], "disposed_at": ts},
    }
    await db.assets.update_one({"id": asset_id, "org_id": oid}, {"$set": upd})
    await record_audit(oid, user["id"], "asset_dispose", "asset", asset_id, after=upd["disposal"])
    return {"ok": True, "asset_id": asset_id, "status": "disposed"}


@router.get("/assets/alerts/warranty")
async def warranty_expiry_alerts(days: int = Query(default=30, ge=1, le=365), user: dict = Depends(current_user)):
    oid = org_id_of(user)
    await require_phase_a_module(oid, "assets")
    if not _has_asset_admin(user):
        raise HTTPException(403, "Only authorised Asset Manager / HR / Admin can view warranty alerts")
    cutoff = (date.today() + timedelta(days=days)).isoformat()
    items = await db.assets.find(
        {"org_id": oid, "status": {"$ne": "disposed"}, "warranty_expiry": {"$ne": None, "$lte": cutoff}},
        NO_ID,
    ).sort("warranty_expiry", 1).to_list(200)
    return {"window_days": days, "cutoff_date": cutoff, "count": len(items), "items": items}


@router.get("/assets/employee/{emp_id}/pending")
async def pending_employee_assets(emp_id: str, user: dict = Depends(current_user)):
    """Returns unreturned assigned assets for an employee (used by exit clearance)."""
    oid = org_id_of(user)
    await require_phase_a_module(oid, "assets")
    if user["id"] != emp_id and not _has_asset_admin(user):
        raise HTTPException(403, "Not authorised to view another employee's assigned assets")
    items = await db.assets.find({"org_id": oid, "assigned_to": emp_id, "status": "assigned"}, NO_ID).to_list(100)
    return {"employee_id": emp_id, "pending_count": len(items), "assets": items}


@router.get("/assets/reports/summary")
async def asset_inventory_summary(user: dict = Depends(current_user)):
    oid = org_id_of(user)
    await require_phase_a_module(oid, "assets")
    if not _has_asset_admin(user):
        raise HTTPException(403, "Only authorised Asset Manager / HR / Admin can view asset inventory reports")
    items = await db.assets.find({"org_id": oid}, NO_ID).to_list(2000)
    by_status: dict[str, int] = {}
    by_category: dict[str, int] = {}
    total_val = 0.0
    for a in items:
        st = a.get("status", "available")
        cat = a.get("category", "other")
        by_status[st] = by_status.get(st, 0) + 1
        by_category[cat] = by_category.get(cat, 0) + 1
        total_val += float(a.get("purchase_value") or 0)
    return {"total_assets": len(items), "total_purchase_value": round(total_val, 2), "by_status": by_status, "by_category": by_category}


@router.get("/assets/reports/export")
async def export_assets_csv(request: Request):
    user = await resolve_user_or_rt(request, scope="hr_report")
    oid = org_id_of(user)
    await require_phase_a_module(oid, "assets")
    if not _has_asset_admin(user):
        raise HTTPException(403, "Only authorised Asset Manager / HR / Admin can export asset inventory")
    items = await db.assets.find({"org_id": oid}, NO_ID).sort("asset_code", 1).to_list(2000)
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(["Asset ID", "Name", "Category", "Serial Number", "Status", "Condition", "Campus", "Department", "Assigned To", "Purchase Value", "Warranty Expiry"])
    for a in items:
        w.writerow([
            a.get("asset_code"), a.get("name"), a.get("category"), a.get("serial_number", ""),
            a.get("status"), a.get("condition"), a.get("campus"), a.get("department"),
            a.get("assigned_to_name") or "", a.get("purchase_value", 0), a.get("warranty_expiry") or "",
        ])
    return Response(
        content=buf.getvalue(),
        media_type="text/csv",
        headers={"Content-Disposition": 'attachment; filename="clockin_assets_inventory.csv"'},
    )


# ========================================================================
# MODULE 2 — HR HELPDESK (WITH CONFIDENTIAL GRIEVANCE ISOLATION)
# ========================================================================

SLA_HOURS_BY_PRIORITY = {"low": 72, "medium": 48, "high": 24, "urgent": 8}


class TicketCreateIn(BaseModel):
    category: Literal[
        "salary_query", "attendance_issue", "leave_issue", "it_support",
        "document_request", "workplace_facilities", "asset_issue",
        "general_hr", "confidential_grievance",
    ]
    priority: Literal["low", "medium", "high", "urgent"] = "medium"
    subject: str = Field(..., min_length=3, max_length=160)
    description: str = Field(..., min_length=5, max_length=2000)
    attachment_url: Optional[str] = Field(default=None, max_length=400)


class TicketAssignIn(BaseModel):
    assigned_to: str


class TicketCommentIn(BaseModel):
    message: str = Field(..., min_length=1, max_length=1500)
    attachment_url: Optional[str] = Field(default=None, max_length=400)


class TicketStatusIn(BaseModel):
    status: Optional[Literal["open", "assigned", "in_progress", "resolved", "closed"]] = None
    escalated: Optional[bool] = None
    resolution_notes: Optional[str] = Field(default=None, max_length=800)


class TicketFeedbackIn(BaseModel):
    rating: int = Field(..., ge=1, le=5)
    feedback: str = Field(default="", max_length=600)


def _can_view_ticket(user: dict, ticket: dict) -> bool:
    if ticket["created_by"] == user["id"]:
        return True
    is_conf = ticket.get("is_confidential") or ticket.get("category") == "confidential_grievance"
    if is_conf:
        # Strict confidential grievance isolation: NEVER visible to reporting managers/HODs automatically
        return _has_grievance_access(user)
    if user.get("role") in ("org_admin", "hr_admin", "principal"):
        return True
    if ticket.get("assigned_to") == user["id"]:
        return True
    if user.get("role") == "hod" and ticket.get("department") == user.get("department"):
        return True
    return False


@router.post("/helpdesk/tickets")
async def create_helpdesk_ticket(body: TicketCreateIn, user: dict = Depends(current_user)):
    oid = org_id_of(user)
    await require_phase_a_module(oid, "helpdesk")
    now = now_utc()
    sla_hrs = SLA_HOURS_BY_PRIORITY[body.priority]
    due = (now + timedelta(hours=sla_hrs)).isoformat()
    cnt = await db.helpdesk_tickets.count_documents({"org_id": oid})
    tkt_no = f"TKT-{now.strftime('%Y%m')}-{cnt + 1:04d}"
    is_conf = body.category == "confidential_grievance"

    tkt_id = new_id()
    if body.attachment_url:
        from storage import claim_internal_file_reference
        await claim_internal_file_reference(db, oid, body.attachment_url, ref_kind="helpdesk_attachment", ref_id=tkt_id, require_db_record=False)
    doc = {
        "id": tkt_id,
        "org_id": oid,
        "ticket_number": tkt_no,
        "category": body.category,
        "is_confidential": is_conf,
        "priority": body.priority,
        "subject": body.subject.strip(),
        "description": body.description.strip(),
        "attachment_url": body.attachment_url,
        "status": "open",
        "escalated": False,
        "response_due_at": due,
        "created_by": user["id"],
        "created_by_name": user.get("name"),
        "department": user.get("department", "General"),
        "assigned_to": None,
        "assigned_to_name": None,
        "comments": [],
        "resolution_notes": "",
        "feedback": None,
        "created_at": now.isoformat(),
        "updated_at": now.isoformat(),
    }
    try:
        await db.helpdesk_tickets.insert_one(dict(doc))
    except Exception:
        if body.attachment_url:
            from storage import release_internal_file_reference
            await release_internal_file_reference(db, oid, body.attachment_url, ref_kind="helpdesk_attachment", ref_id=tkt_id)
        raise
    await record_audit(oid, user["id"], "helpdesk_ticket_create", "helpdesk_ticket", doc["id"], after={"ticket_number": tkt_no, "category": body.category, "is_confidential": is_conf})
    return doc


@router.get("/helpdesk/tickets")
async def list_helpdesk_tickets(
    status: Optional[str] = None,
    category: Optional[str] = None,
    user: dict = Depends(current_user),
):
    oid = org_id_of(user)
    await require_phase_a_module(oid, "helpdesk")
    q: dict[str, Any] = {"org_id": oid}
    role = user.get("role")
    if _has_grievance_access(user):
        pass  # HR Admin / Org Admin sees all org tickets
    elif role == "principal":
        q["is_confidential"] = {"$ne": True}
    elif role == "hod":
        q["$or"] = [
            {"created_by": user["id"]},
            {"department": user.get("department"), "is_confidential": {"$ne": True}},
            {"assigned_to": user["id"], "is_confidential": {"$ne": True}},
        ]
    else:
        q["$or"] = [{"created_by": user["id"]}, {"assigned_to": user["id"], "is_confidential": {"$ne": True}}]

    if status:
        q["status"] = status
    if category:
        q["category"] = category
    return await db.helpdesk_tickets.find(q, NO_ID).sort("created_at", -1).to_list(300)


@router.get("/helpdesk/tickets/{ticket_id}")
async def get_helpdesk_ticket(ticket_id: str, user: dict = Depends(current_user)):
    oid = org_id_of(user)
    await require_phase_a_module(oid, "helpdesk")
    tkt = await db.helpdesk_tickets.find_one({"id": ticket_id, "org_id": oid}, NO_ID)
    if not tkt:
        raise HTTPException(404, "Ticket not found")
    if not _can_view_ticket(user, tkt):
        raise HTTPException(403, "You are not authorised to view this support ticket")
    return tkt


@router.post("/helpdesk/tickets/{ticket_id}/assign")
async def assign_helpdesk_ticket(ticket_id: str, body: TicketAssignIn, user: dict = Depends(require_roles("org_admin", "hr_admin"))):
    oid = org_id_of(user)
    await require_phase_a_module(oid, "helpdesk")
    tkt = await db.helpdesk_tickets.find_one({"id": ticket_id, "org_id": oid}, NO_ID)
    if not tkt:
        raise HTTPException(404, "Ticket not found")
    staff = await db.users.find_one({"id": body.assigned_to, "org_id": oid, "active": True}, NO_ID)
    if not staff:
        raise HTTPException(404, "Assignee not found in your organisation")
    if tkt.get("is_confidential") and not _has_grievance_access(staff):
        raise HTTPException(403, "Confidential grievances can only be assigned to HR Admin, Org Admin, or designated Grievance Officers")
    ts = now_utc().isoformat()
    upd = {"assigned_to": staff["id"], "assigned_to_name": staff["name"], "status": "assigned" if tkt["status"] == "open" else tkt["status"], "updated_at": ts}
    await db.helpdesk_tickets.update_one({"id": ticket_id, "org_id": oid}, {"$set": upd})
    await create_notification(oid, staff["id"], f"Ticket Assigned: {tkt['ticket_number']}", tkt["subject"], kind="helpdesk_assigned", ref_id=ticket_id)
    await record_audit(oid, user["id"], "helpdesk_assign", "helpdesk_ticket", ticket_id, after={"assigned_to": staff["id"]})
    return {**tkt, **upd}


@router.post("/helpdesk/tickets/{ticket_id}/comments")
async def comment_helpdesk_ticket(ticket_id: str, body: TicketCommentIn, user: dict = Depends(current_user)):
    oid = org_id_of(user)
    await require_phase_a_module(oid, "helpdesk")
    tkt = await db.helpdesk_tickets.find_one({"id": ticket_id, "org_id": oid}, NO_ID)
    if not tkt:
        raise HTTPException(404, "Ticket not found")
    if not _can_view_ticket(user, tkt):
        raise HTTPException(403, "You are not authorised to reply to this ticket")
    msg_id = new_id()
    if body.attachment_url:
        from storage import claim_internal_file_reference
        await claim_internal_file_reference(db, oid, body.attachment_url, ref_kind="helpdesk_attachment", ref_id=msg_id, require_db_record=False)
    ts = now_utc().isoformat()
    msg = {
        "id": msg_id, "author_id": user["id"], "author_name": user["name"], "author_role": user["role"],
        "message": body.message.strip(), "attachment_url": body.attachment_url, "at": ts,
    }
    try:
        await db.helpdesk_tickets.update_one({"id": ticket_id, "org_id": oid}, {"$push": {"comments": msg}, "$set": {"updated_at": ts}})
    except Exception:
        if body.attachment_url:
            from storage import release_internal_file_reference
            await release_internal_file_reference(db, oid, body.attachment_url, ref_kind="helpdesk_attachment", ref_id=msg_id)
        raise
    return {"ok": True, "comment": msg}


@router.patch("/helpdesk/tickets/{ticket_id}/status")
async def update_helpdesk_status(ticket_id: str, body: TicketStatusIn, user: dict = Depends(current_user)):
    oid = org_id_of(user)
    await require_phase_a_module(oid, "helpdesk")
    tkt = await db.helpdesk_tickets.find_one({"id": ticket_id, "org_id": oid}, NO_ID)
    if not tkt:
        raise HTTPException(404, "Ticket not found")
    if not _can_view_ticket(user, tkt):
        raise HTTPException(403, "Not authorised to update this ticket")
    if tkt["created_by"] == user["id"] and user["role"] not in ("org_admin", "hr_admin") and body.status not in (None, "closed"):
        raise HTTPException(403, "Employees can only close their own resolved tickets")

    ts = now_utc().isoformat()
    upd: dict[str, Any] = {"updated_at": ts}
    if body.status is not None:
        upd["status"] = body.status
        if body.status == "resolved":
            upd["resolved_at"] = ts
            upd["resolved_by"] = user["id"]
    if body.escalated is not None:
        upd["escalated"] = body.escalated
    if body.resolution_notes is not None:
        upd["resolution_notes"] = body.resolution_notes.strip()
    await db.helpdesk_tickets.update_one({"id": ticket_id, "org_id": oid}, {"$set": upd})
    if body.status == "resolved" and tkt["created_by"] != user["id"]:
        await create_notification(oid, tkt["created_by"], f"Ticket Resolved: {tkt['ticket_number']}", f"Your ticket '{tkt['subject']}' has been marked resolved.", kind="helpdesk_resolved", ref_id=ticket_id)
    await record_audit(oid, user["id"], "helpdesk_status_update", "helpdesk_ticket", ticket_id, after=upd)
    return {**tkt, **upd}


@router.post("/helpdesk/tickets/{ticket_id}/feedback")
async def submit_ticket_feedback(ticket_id: str, body: TicketFeedbackIn, user: dict = Depends(current_user)):
    oid = org_id_of(user)
    await require_phase_a_module(oid, "helpdesk")
    tkt = await db.helpdesk_tickets.find_one({"id": ticket_id, "org_id": oid}, NO_ID)
    if not tkt:
        raise HTTPException(404, "Ticket not found")
    if tkt["created_by"] != user["id"]:
        raise HTTPException(403, "Only the ticket requester can submit resolution feedback")
    if tkt["status"] not in ("resolved", "closed"):
        raise HTTPException(400, "Feedback can only be submitted after the ticket is resolved or closed")
    fb = {"rating": body.rating, "feedback": body.feedback.strip(), "submitted_at": now_utc().isoformat()}
    await db.helpdesk_tickets.update_one({"id": ticket_id, "org_id": oid}, {"$set": {"feedback": fb}})
    return {"ok": True, "feedback": fb}


@router.get("/helpdesk/dashboard")
async def helpdesk_dashboard(user: dict = Depends(require_roles("org_admin", "hr_admin", "principal"))):
    oid = org_id_of(user)
    await require_phase_a_module(oid, "helpdesk")
    q: dict[str, Any] = {"org_id": oid}
    if not _has_grievance_access(user):
        q["is_confidential"] = {"$ne": True}
    tickets = await db.helpdesk_tickets.find(q, NO_ID).to_list(1000)
    now_iso = now_utc().isoformat()
    by_status: dict[str, int] = {}
    by_cat: dict[str, int] = {}
    overdue = 0
    escalated = 0
    ratings = []
    for t in tickets:
        st = t.get("status", "open")
        by_status[st] = by_status.get(st, 0) + 1
        cat = t.get("category", "general_hr")
        by_cat[cat] = by_cat.get(cat, 0) + 1
        if st not in ("resolved", "closed") and (t.get("response_due_at") or "") < now_iso:
            overdue += 1
        if t.get("escalated"):
            escalated += 1
        if isinstance(t.get("feedback"), dict) and t["feedback"].get("rating"):
            ratings.append(t["feedback"]["rating"])
    return {
        "total_tickets": len(tickets),
        "open_count": by_status.get("open", 0) + by_status.get("assigned", 0) + by_status.get("in_progress", 0),
        "overdue_sla_count": overdue,
        "escalated_count": escalated,
        "avg_rating": round(sum(ratings) / len(ratings), 2) if ratings else None,
        "by_status": by_status,
        "by_category": by_cat,
    }


# ========================================================================
# MODULE 3 — TASK & WORK MANAGEMENT (NON-INTRUSIVE)
# ========================================================================


class SubtaskIn(BaseModel):
    title: str = Field(..., min_length=1, max_length=200)
    done: bool = False


class TaskCreateIn(BaseModel):
    title: str = Field(..., min_length=2, max_length=160)
    description: str = Field(default="", max_length=2000)
    assignment_type: Literal["individual", "team"] = "individual"
    assignee_ids: list[str] = Field(default_factory=list)
    department: str = Field(default="General", max_length=100)
    start_date: str = Field(..., pattern=r"^\d{4}-\d{2}-\d{2}$")
    deadline: str = Field(..., pattern=r"^\d{4}-\d{2}-\d{2}$")
    priority: Literal["low", "medium", "high", "urgent"] = "medium"
    recurrence: Literal["none", "daily", "weekly", "monthly"] = "none"
    subtasks: list[SubtaskIn] = Field(default_factory=list)
    attachment_url: Optional[str] = Field(default=None, max_length=400)


class TaskPatchIn(BaseModel):
    status: Optional[Literal["pending", "in_progress", "completed", "confirmed"]] = None
    progress_pct: Optional[int] = Field(default=None, ge=0, le=100)
    subtasks: Optional[list[dict[str, Any]]] = None


class TaskCommentIn(BaseModel):
    message: str = Field(..., min_length=1, max_length=1200)


@router.post("/tasks")
async def create_task(body: TaskCreateIn, user: dict = Depends(current_user)):
    oid = org_id_of(user)
    await require_phase_a_module(oid, "tasks")
    if body.deadline < body.start_date:
        raise HTTPException(400, "Task deadline cannot precede start_date")

    assignee_ids = body.assignee_ids or [user["id"]]
    # Employees can create personal tasks for themselves; managers/HOD/HR/Admin/Principal can assign to others
    if any(aid != user["id"] for aid in assignee_ids) and user.get("role") not in ("hod", "manager", "hr_admin", "org_admin", "principal"):
        raise HTTPException(403, "Only managers, HODs, HR, Principal, or Organisation Admin can assign tasks to other employees")

    emps = await db.users.find({"org_id": oid, "id": {"$in": assignee_ids}, "active": True}, {"_id": 0, "id": 1, "name": 1, "department": 1}).to_list(100)
    if len(emps) != len(set(assignee_ids)):
        raise HTTPException(404, "One or more assignees were not found in your organisation")

    task_id = new_id()
    if body.attachment_url:
        from storage import claim_internal_file_reference
        await claim_internal_file_reference(db, oid, body.attachment_url, ref_kind="task_attachment", ref_id=task_id, require_db_record=False)
    ts = now_utc().isoformat()
    subtasks = [{"id": new_id()[:8], "title": s.title.strip(), "done": bool(s.done)} for s in body.subtasks]
    doc = {
        "id": task_id,
        "org_id": oid,
        "title": body.title.strip(),
        "description": body.description.strip(),
        "assignment_type": body.assignment_type,
        "assignee_ids": [e["id"] for e in emps],
        "assignee_names": [e["name"] for e in emps],
        "department": body.department.strip() or user.get("department", "General"),
        "start_date": body.start_date,
        "deadline": body.deadline,
        "priority": body.priority,
        "recurrence": body.recurrence,
        "subtasks": subtasks,
        "attachment_url": body.attachment_url,
        "status": "pending",
        "progress_pct": 0,
        "comments": [],
        "created_by": user["id"],
        "created_by_name": user["name"],
        "confirmed_by": None,
        "confirmed_at": None,
        "created_at": ts,
        "updated_at": ts,
    }
    try:
        await db.tasks.insert_one(dict(doc))
    except Exception:
        if body.attachment_url:
            from storage import release_internal_file_reference
            await release_internal_file_reference(db, oid, body.attachment_url, ref_kind="task_attachment", ref_id=task_id)
        raise
    for e in emps:
        if e["id"] != user["id"]:
            await create_notification(oid, e["id"], f"New Task Assigned: {doc['title']}", f"Due {doc['deadline']} · Priority: {doc['priority']}", kind="task_assigned", ref_id=doc["id"])
    await record_audit(oid, user["id"], "task_create", "task", doc["id"], after={"title": doc["title"], "assignees": doc["assignee_ids"]})
    return doc


@router.get("/tasks")
async def list_tasks(
    status: Optional[str] = None,
    priority: Optional[str] = None,
    overdue_only: bool = False,
    user: dict = Depends(current_user),
):
    oid = org_id_of(user)
    await require_phase_a_module(oid, "tasks")
    q: dict[str, Any] = {"org_id": oid}
    role = user.get("role")
    if role in ("org_admin", "hr_admin", "principal"):
        pass
    elif role == "hod":
        q["$or"] = [{"department": user.get("department")}, {"assignee_ids": user["id"]}, {"created_by": user["id"]}]
    else:
        q["$or"] = [{"assignee_ids": user["id"]}, {"created_by": user["id"]}]
    if status:
        q["status"] = status
    if priority:
        q["priority"] = priority
    if overdue_only:
        q["status"] = {"$nin": ["completed", "confirmed"]}
        q["deadline"] = {"$lt": date.today().isoformat()}
    return await db.tasks.find(q, NO_ID).sort("deadline", 1).to_list(500)


@router.patch("/tasks/{task_id}")
async def update_task(task_id: str, body: TaskPatchIn, user: dict = Depends(current_user)):
    oid = org_id_of(user)
    await require_phase_a_module(oid, "tasks")
    task = await db.tasks.find_one({"id": task_id, "org_id": oid}, NO_ID)
    if not task:
        raise HTTPException(404, "Task not found")
    is_mgr = user.get("role") in ("hod", "manager", "hr_admin", "org_admin", "principal")
    if user["id"] not in (task.get("assignee_ids") or []) and task["created_by"] != user["id"] and not is_mgr:
        raise HTTPException(403, "Not authorised to update this task")
    if body.status == "confirmed" and not is_mgr and task["created_by"] != user["id"]:
        raise HTTPException(403, "Only the task creator or an authorised manager can confirm completion")

    ts = now_utc().isoformat()
    upd: dict[str, Any] = {"updated_at": ts}
    if body.subtasks is not None:
        upd["subtasks"] = body.subtasks
        if body.subtasks and body.progress_pct is None:
            done_cnt = sum(1 for s in body.subtasks if s.get("done"))
            upd["progress_pct"] = int(round((done_cnt / len(body.subtasks)) * 100))
    if body.progress_pct is not None:
        upd["progress_pct"] = body.progress_pct
    if body.status is not None:
        upd["status"] = body.status
        if body.status in ("completed", "confirmed"):
            upd["progress_pct"] = 100
        if body.status == "confirmed":
            upd["confirmed_by"] = user["id"]
            upd["confirmed_at"] = ts

    await db.tasks.update_one({"id": task_id, "org_id": oid}, {"$set": upd})
    await record_audit(oid, user["id"], "task_update", "task", task_id, after=upd)
    return {**task, **upd}


@router.post("/tasks/{task_id}/comments")
async def comment_task(task_id: str, body: TaskCommentIn, user: dict = Depends(current_user)):
    oid = org_id_of(user)
    await require_phase_a_module(oid, "tasks")
    task = await db.tasks.find_one({"id": task_id, "org_id": oid}, NO_ID)
    if not task:
        raise HTTPException(404, "Task not found")
    is_mgr = user.get("role") in ("hod", "manager", "hr_admin", "org_admin", "principal")
    if user["id"] not in (task.get("assignee_ids") or []) and task["created_by"] != user["id"] and not is_mgr:
        raise HTTPException(403, "Not authorised to comment on this task")
    ts = now_utc().isoformat()
    c = {"id": new_id(), "author_id": user["id"], "author_name": user["name"], "message": body.message.strip(), "at": ts}
    await db.tasks.update_one({"id": task_id, "org_id": oid}, {"$push": {"comments": c}, "$set": {"updated_at": ts}})
    return {"ok": True, "comment": c}


@router.get("/tasks/reports/overview")
async def tasks_report_overview(user: dict = Depends(require_roles("hod", "manager", "hr_admin", "org_admin", "principal"))):
    oid = org_id_of(user)
    await require_phase_a_module(oid, "tasks")
    q: dict[str, Any] = {"org_id": oid}
    if user.get("role") == "hod":
        q["department"] = user.get("department")
    items = await db.tasks.find(q, NO_ID).to_list(1000)
    today_s = date.today().isoformat()
    by_dept: dict[str, dict[str, int]] = {}
    by_emp: dict[str, dict[str, Any]] = {}
    overdue = 0
    for t in items:
        st = t.get("status", "pending")
        is_over = st not in ("completed", "confirmed") and (t.get("deadline") or "") < today_s
        if is_over:
            overdue += 1
        dept = t.get("department") or "General"
        d_rec = by_dept.setdefault(dept, {"total": 0, "completed": 0, "overdue": 0})
        d_rec["total"] += 1
        if st in ("completed", "confirmed"):
            d_rec["completed"] += 1
        if is_over:
            d_rec["overdue"] += 1
        for uid, uname in zip(t.get("assignee_ids") or [], t.get("assignee_names") or []):
            e_rec = by_emp.setdefault(uid, {"user_id": uid, "name": uname, "active_tasks": 0, "completed_tasks": 0})
            if st in ("completed", "confirmed"):
                e_rec["completed_tasks"] += 1
            else:
                e_rec["active_tasks"] += 1
    return {
        "total_tasks": len(items),
        "overdue_tasks": overdue,
        "by_department": by_dept,
        "employee_workload": list(by_emp.values()),
    }
