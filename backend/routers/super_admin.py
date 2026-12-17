import os
from pathlib import Path
from typing import Literal, Optional

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from core import NO_ID, current_user, db, new_id, now_utc, org_id_of, record_audit, require_roles, today_ist

router = APIRouter()

PLAN_MRR = {"starter": 49, "growth": 149, "campus": 249, "enterprise": 499}


class OrgAdminActionIn(BaseModel):
    status: Optional[Literal["pending", "active", "suspended", "rejected"]] = None
    plan: Optional[Literal["starter", "growth", "enterprise", "campus"]] = None
    max_employees: Optional[int] = Field(default=None, ge=5, le=1000000)
    subscription_status: Optional[Literal["trial", "active", "past_due", "cancelled"]] = None
    notes: Optional[str] = Field(default=None, max_length=500)


@router.get("/super-admin/overview")
async def platform_overview(user: dict = Depends(require_roles("super_admin"))):
    orgs = await db.organisations.find({}, NO_ID).to_list(1000)
    total_users = await db.users.count_documents({"role": {"$ne": "super_admin"}})
    active_users = await db.users.count_documents({"role": {"$ne": "super_admin"}, "active": True})
    today = today_ist().isoformat()
    punches_today = await db.attendance.count_documents({"date": today})
    pending_offline = await db.offline_attendance.count_documents({"status": "pending_verification"})
    pending_face = await db.face_verifications.count_documents({"status": "pending_review"})
    open_tickets = await db.support_tickets.count_documents({"status": {"$in": ["open", "in_progress"]}})

    by_status = {"active": 0, "pending": 0, "suspended": 0, "rejected": 0}
    by_category: dict[str, int] = {}
    by_plan: dict[str, int] = {}
    mrr_usd = 0
    trials = 0
    for o in orgs:
        st = o.get("status", "active")
        by_status[st] = by_status.get(st, 0) + 1
        cat = o.get("category", "Other")
        by_category[cat] = by_category.get(cat, 0) + 1
        sub = o.get("subscription") or {}
        pl = sub.get("plan", "starter")
        by_plan[pl] = by_plan.get(pl, 0) + 1
        if sub.get("status") == "trial":
            trials += 1
        elif st == "active" and sub.get("status") == "active":
            mrr_usd += PLAN_MRR.get(pl, 49)

    return {
        "total_organisations": len(orgs),
        "organisations_by_status": by_status,
        "organisations_by_category": by_category,
        "subscriptions_by_plan": by_plan,
        "estimated_mrr_usd": mrr_usd,
        "active_trials": trials,
        "total_employees": total_users,
        "active_employees": active_users,
        "punches_today": punches_today,
        "pending_offline_reviews": pending_offline,
        "pending_face_reviews": pending_face,
        "open_support_tickets": open_tickets,
        "server_time_utc": now_utc().isoformat(),
    }


@router.get("/super-admin/health")
async def platform_health(user: dict = Depends(require_roles("super_admin"))):
    db_stats = await db.command("dbStats")
    meta_backup = await db.meta.find_one({"id": "latest_backup"}, NO_ID)
    latest_backup = None
    backup_status = "not_run"
    backup_bucket = None
    last_backup_error = None
    if meta_backup:
        if meta_backup.get("status") == "failed":
            backup_status = "failed"
            last_backup_error = meta_backup.get("last_error")
        elif meta_backup.get("backup_id"):
            latest_backup = f"{meta_backup['backup_id']} ({meta_backup.get('created_at', '')})"
            backup_bucket = meta_backup.get("backup_bucket")
            backup_status = "ok"
            try:
                from datetime import datetime, timedelta
                created_dt = datetime.fromisoformat(meta_backup["created_at"])
                if now_utc() - created_dt > timedelta(hours=36):
                    backup_status = "stale"
            except Exception:
                pass
    else:
        backup_dir = os.environ.get("BACKUP_DIR")
        if backup_dir and Path(backup_dir).exists():
            files = sorted([p.name for p in Path(backup_dir).glob("*.bson.gz.enc")], reverse=True)
            if files:
                latest_backup = files[0]
                backup_status = "ok"
    return {
        "api_status": "healthy",
        "database_status": "connected",
        "collections": db_stats.get("collections", 0),
        "objects": db_stats.get("objects", 0),
        "data_size_kb": round(db_stats.get("dataSize", 0) / 1024, 1),
        "storage_size_kb": round(db_stats.get("storageSize", 0) / 1024, 1),
        "backup_status": backup_status,
        "latest_backup": latest_backup or "Not run yet",
        "backup_bucket": backup_bucket,
        "last_backup_error": last_backup_error,
        "checked_at": now_utc().isoformat(),
    }


class SupportTicketIn(BaseModel):
    subject: str = Field(..., min_length=3, max_length=160)
    message: str = Field(..., min_length=5, max_length=1500)
    priority: Literal["low", "medium", "high"] = "medium"


class TicketUpdateIn(BaseModel):
    status: Literal["open", "in_progress", "resolved", "closed"]
    response: str = Field(default="", max_length=1000)


@router.post("/support/tickets")
async def create_support_ticket(body: SupportTicketIn, user: dict = Depends(current_user)):
    doc = {
        "id": new_id(),
        "org_id": org_id_of(user),
        "user_id": user["id"],
        "user_name": user["name"],
        "user_email": user["email"],
        "subject": body.subject.strip(),
        "message": body.message.strip(),
        "priority": body.priority,
        "status": "open",
        "response": "",
        "created_at": now_utc().isoformat(),
    }
    await db.support_tickets.insert_one(dict(doc))
    doc.pop("_id", None)
    return doc


@router.get("/super-admin/tickets")
async def list_support_tickets(user: dict = Depends(require_roles("super_admin"))):
    return await db.support_tickets.find({}, NO_ID).sort("created_at", -1).to_list(100)


@router.patch("/super-admin/tickets/{tid}")
async def update_support_ticket(tid: str, body: TicketUpdateIn, user: dict = Depends(require_roles("super_admin"))):
    res = await db.support_tickets.update_one(
        {"id": tid},
        {"$set": {"status": body.status, "response": body.response.strip(), "updated_at": now_utc().isoformat(), "handled_by": user["id"]}},
    )
    if not res.matched_count:
        raise HTTPException(404, "Support ticket not found")
    return await db.support_tickets.find_one({"id": tid}, NO_ID)


class PlatformAnnouncementIn(BaseModel):
    title: str = Field(..., min_length=2, max_length=140)
    body: str = Field(..., min_length=3, max_length=1000)


@router.get("/super-admin/announcements")
async def list_platform_announcements(user: dict = Depends(current_user)):
    return await db.platform_announcements.find({}, NO_ID).sort("created_at", -1).to_list(20)


@router.post("/super-admin/announcements")
async def create_platform_announcement(body: PlatformAnnouncementIn, user: dict = Depends(require_roles("super_admin"))):
    doc = {"id": new_id(), "title": body.title.strip(), "body": body.body.strip(), "posted_by": user["name"], "created_at": now_utc().isoformat()}
    await db.platform_announcements.insert_one(dict(doc))
    doc.pop("_id", None)
    return doc


@router.get("/super-admin/organisations")
async def list_all_organisations(status: Optional[str] = None, user: dict = Depends(require_roles("super_admin"))):
    q = {"status": status} if status else {}
    orgs = await db.organisations.find(q, NO_ID).sort("created_at", -1).to_list(500)
    # Attach live employee counts per org
    counts_raw = await db.users.aggregate(
        [{"$match": {"role": {"$ne": "super_admin"}}}, {"$group": {"_id": "$org_id", "count": {"$sum": 1}}}]
    ).to_list(1000)
    count_map = {r["_id"]: r["count"] for r in counts_raw}
    out = []
    for o in orgs:
        item = {k: v for k, v in o.items() if k != "biometric_api_key"}
        item["employee_count"] = count_map.get(o["id"], 0)
        out.append(item)
    return out


@router.patch("/super-admin/organisations/{org_id}")
async def manage_organisation(org_id: str, body: OrgAdminActionIn, user: dict = Depends(require_roles("super_admin"))):
    org = await db.organisations.find_one({"id": org_id}, NO_ID)
    if not org:
        raise HTTPException(404, "Organisation not found")
    upd: dict = {}
    if body.status is not None:
        upd["status"] = body.status
        if body.status == "active" and not org.get("activated_at"):
            upd["activated_at"] = now_utc().isoformat()
    sub = dict(org.get("subscription") or {"plan": "starter", "max_employees": 100, "status": "trial"})
    sub_changed = False
    if body.plan is not None:
        sub["plan"] = body.plan
        sub_changed = True
    if body.max_employees is not None:
        sub["max_employees"] = body.max_employees
        sub_changed = True
    if body.subscription_status is not None:
        sub["status"] = body.subscription_status
        sub_changed = True
    if sub_changed:
        upd["subscription"] = sub
    if body.notes is not None:
        upd["super_admin_notes"] = body.notes
    if not upd:
        raise HTTPException(400, "Nothing to update")
    await db.organisations.update_one({"id": org_id}, {"$set": upd})
    after = await db.organisations.find_one({"id": org_id}, NO_ID)
    await record_audit(org_id, user["id"], "super_admin_org_updated", "organisation", org_id, before={"status": org.get("status")}, after=upd)
    after.pop("biometric_api_key", None)
    return after


@router.get("/super-admin/audit-logs")
async def platform_audit_logs(limit: int = 50, user: dict = Depends(require_roles("super_admin"))):
    return await db.audit_logs.find({}, NO_ID).sort("created_at", -1).to_list(min(limit, 200))
