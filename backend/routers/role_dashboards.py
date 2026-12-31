import csv
import html as html_lib
import io
from datetime import date, timedelta
from typing import List, Literal, Optional

import openpyxl
from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import Response
from pydantic import BaseModel, Field
from pymongo.errors import DuplicateKeyError

from core import (
    DEFAULT_LEAVE_WORKFLOW,
    NO_ID,
    create_notification,
    current_user,
    db,
    make_resource_token,
    make_token,
    new_id,
    now_utc,
    org_filter,
    org_id_of,
    public_user,
    record_audit,
    require_org_admin,
    require_roles,
    resolve_user_or_rt,
    today_ist,
    user_roles,
)

router = APIRouter()

# ================================================================ Multi-Role Switching


class SwitchRoleIn(BaseModel):
    role: Literal["employee", "hod", "manager", "hr_admin", "org_admin", "principal", "super_admin"]


class ResourceTokenIn(BaseModel):
    scope: Literal["photo", "file", "attendance_report", "hr_report", "bulk_template", "org_logo"]
    resource_id: str = Field(default="*", max_length=256)


@router.post("/auth/resource-token")
async def issue_resource_token(body: ResourceTokenIn, user: dict = Depends(current_user)):
    if body.scope == "org_logo" and user.get("role") != "super_admin":
        oid = org_id_of(user)
        if body.resource_id != oid:
            raise HTTPException(403, "Cannot request logo access token for another organisation")
    rt = make_resource_token(user, scope=body.scope, resource_id=body.resource_id, ttl_sec=120)
    return {"rt": rt, "expires_in_sec": 120}


@router.post("/auth/switch-role")
async def switch_role(body: SwitchRoleIn, user: dict = Depends(current_user)):
    authorized = user_roles(user)
    if body.role not in authorized:
        raise HTTPException(403, f"You are not authorized for role '{body.role}'")
    u_copy = dict(user)
    u_copy["role"] = body.role
    token = make_token(u_copy, active_role=body.role)
    return {"access_token": token, "token_type": "bearer", "user": public_user(u_copy)}


# ================================================================ Notifications


def _notif_scope(user: dict) -> dict:
    if user.get("role") == "super_admin" and not user.get("org_id"):
        return {"org_id": None, "user_id": user["id"]}
    return {"org_id": org_id_of(user), "user_id": user["id"]}


@router.get("/notifications")
async def list_notifications(limit: int = 40, user: dict = Depends(current_user)):
    items = await db.notifications.find(_notif_scope(user), NO_ID).sort("created_at", -1).to_list(min(limit, 100))
    unread = sum(1 for x in items if not x.get("read"))
    return {"unread_count": unread, "items": items}


@router.post("/notifications/{nid}/read")
async def mark_notification_read(nid: str, user: dict = Depends(current_user)):
    await db.notifications.update_one({"id": nid, **_notif_scope(user)}, {"$set": {"read": True}})
    return {"ok": True}


@router.post("/notifications/read-all")
async def mark_all_notifications_read(user: dict = Depends(current_user)):
    await db.notifications.update_many({**_notif_scope(user), "read": False}, {"$set": {"read": True}})
    return {"ok": True}


# ================================================================ Multi-Level Leave Workflow

STAGE_STATUS_MAP = {
    "hod": "pending_hod",
    "hr_admin": "pending_hr",
    "principal": "pending_principal",
}

STAGE_LABEL_MAP = {
    "pending_hod": "Pending HOD Approval",
    "pending_hr": "Pending HR Approval",
    "pending_principal": "Pending Principal Approval",
    "approved": "Approved",
    "rejected": "Rejected",
    "cancelled": "Cancelled",
    "pending": "Pending Approval",
}


async def _org_leave_workflow(oid: str) -> List[str]:
    org = await db.organisations.find_one({"id": oid}, {"_id": 0, "leave_workflow": 1})
    wf = (org or {}).get("leave_workflow")
    if isinstance(wf, list) and len(wf) > 0:
        return wf
    return list(DEFAULT_LEAVE_WORKFLOW)


async def _notify_stage_approvers(oid: str, stage: str, department: str, title: str, body: str, ref_id: str):
    if stage == "hod":
        q = {
            "org_id": oid,
            "active": True,
            "$and": [
                {"$or": [{"role": {"$in": ["hod", "manager"]}}, {"roles": {"$in": ["hod", "manager"]}}]},
                {"$or": [{"department": department}, {"authorized_departments": department}]},
            ],
        }
    elif stage == "hr_admin":
        q = {"org_id": oid, "active": True, "$or": [{"role": {"$in": ["hr_admin", "org_admin"]}}, {"roles": {"$in": ["hr_admin", "org_admin"]}}]}
    elif stage == "principal":
        q = {"org_id": oid, "active": True, "$or": [{"role": "principal"}, {"roles": "principal"}]}
    else:
        return
    approvers = await db.users.find(q, {"_id": 0, "id": 1}).to_list(20)
    for a in approvers:
        await create_notification(oid, a["id"], title, body, kind="leave_approval", ref_id=ref_id)


class LeaveWorkflowConfigIn(BaseModel):
    stages: List[Literal["hod", "hr_admin", "principal"]] = Field(..., min_length=1, max_length=3)


class WorkflowLeaveIn(BaseModel):
    leave_type: Literal[
        "casual", "sick", "earned", "maternity", "paternity",
        "comp_off", "lwp", "half_day", "short_leave", "on_duty", "academic",
    ]
    from_date: str
    to_date: str
    half_day: bool = False
    short_leave: bool = False
    start_time: Optional[str] = Field(default=None, pattern=r"^\d{2}:\d{2}$")
    end_time: Optional[str] = Field(default=None, pattern=r"^\d{2}:\d{2}$")
    reason: str = Field(..., min_length=3, max_length=500)
    attachment_url: Optional[str] = None


class WorkflowDecisionIn(BaseModel):
    action: Literal["approve", "recommend", "reject"]
    remarks: str = Field(default="", max_length=400)


@router.put("/org-admin/leave-workflow")
async def update_leave_workflow(body: LeaveWorkflowConfigIn, user: dict = Depends(require_org_admin())):
    oid = org_id_of(user)
    dedup = []
    for s in body.stages:
        if s not in dedup:
            dedup.append(s)
    await db.organisations.update_one({"id": oid}, {"$set": {"leave_workflow": dedup}})
    await record_audit(oid, user["id"], "leave_workflow_updated", "organisation", oid, after={"leave_workflow": dedup})
    return {"leave_workflow": dedup}


UNLIMITED_LEAVE_TYPES = {"lwp", "on_duty", "academic"}


def _balance_bucket(leave_type: str) -> Optional[str]:
    if leave_type in UNLIMITED_LEAVE_TYPES:
        return None
    if leave_type in ("short_leave", "half_day"):
        return "casual"
    return leave_type


@router.post("/workflow/leaves")
async def submit_workflow_leave(body: WorkflowLeaveIn, user: dict = Depends(current_user)):
    oid = org_id_of(user)
    try:
        fd = date.fromisoformat(body.from_date)
        td = date.fromisoformat(body.to_date)
    except ValueError:
        raise HTTPException(400, "Invalid date format (YYYY-MM-DD)")
    if td < fd:
        raise HTTPException(400, "End date must be on or after start date")
    if (body.half_day or body.short_leave) and fd != td:
        raise HTTPException(400, "Half-day or short leave must be for a single date")

    from services.attendance_service import get_org_attendance_bundle, is_weekly_off_date
    _, _, _, org_pol = await get_org_attendance_bundle(oid, user.get("office_id"))
    hol_docs = await db.holidays.find({"org_id": oid}, {"_id": 0, "date": 1, "name": 1, "office_ids": 1}).to_list(300)
    emp_off = user.get("office_id")
    hol_map = {
        h["date"]: (h.get("name") or "Public Holiday")
        for h in hol_docs
        if h.get("date") and (not h.get("office_ids") or emp_off in (h.get("office_ids") or []))
    }
    hol_dates = set(hol_map.keys())

    short_hours: Optional[float] = None
    if body.short_leave:
        if not body.start_time or not body.end_time:
            raise HTTPException(400, "Start time and end time (HH:MM) are required for short leave")
        sh, sm = (int(x) for x in body.start_time.split(":"))
        eh, em = (int(x) for x in body.end_time.split(":"))
        if not (0 <= sh <= 23 and 0 <= sm <= 59 and 0 <= eh <= 23 and 0 <= em <= 59):
            raise HTTPException(400, "Invalid time value (use 00:00–23:59)")
        start_min = sh * 60 + sm
        end_min = eh * 60 + em
        diff_min = end_min - start_min
        if diff_min <= 0:
            raise HTTPException(400, "End time must be after start time")
        min_short_min = int((org_pol or {}).get("short_leave_min_minutes") or 30)
        max_short_min = int((org_pol or {}).get("short_leave_max_minutes") or 240)
        if diff_min < min_short_min or diff_min > max_short_min:
            max_hrs_lbl = f"{max_short_min // 60} hours" if max_short_min % 60 == 0 else f"{max_short_min} minutes"
            raise HTTPException(400, f"Short leave duration must be between {min_short_min} minutes and {max_hrs_lbl}")
        # Validate against resolved 5-tier assigned shift / org working hours (including Saturday shorter hours)
        from services.attendance_service import merge_shift_policy, resolve_effective_shift
        raw_shift = await resolve_effective_shift(oid, user, body.from_date)
        _, org_shift = merge_shift_policy(org_pol or {}, raw_shift, date.fromisoformat(body.from_date))
        shift_start_s = str((org_shift or {}).get("shift_start") or "")
        shift_end_s = str((org_shift or {}).get("shift_end") or "")
        if len(shift_start_s) == 5 and len(shift_end_s) == 5 and ":" in shift_start_s and ":" in shift_end_s:
            try:
                wsh, wsm = (int(x) for x in shift_start_s.split(":"))
                weh, wem = (int(x) for x in shift_end_s.split(":"))
                ws_min, we_min = wsh * 60 + wsm, weh * 60 + wem
                if we_min > ws_min and (start_min < ws_min or end_min > we_min):
                    raise HTTPException(
                        400,
                        f"Short leave must be within assigned working hours ({shift_start_s}–{shift_end_s})",
                    )
            except ValueError:
                pass
        short_hours = round(diff_min / 60.0, 2)
        days = round(short_hours / 8.0, 2)
    elif body.half_day:
        days = 0.0 if (is_weekly_off_date(fd, org_pol) or fd.isoformat() in hol_dates) else 0.5
    else:
        days = 0.0
        cur = fd
        while cur <= td:
            if not is_weekly_off_date(cur, org_pol) and cur.isoformat() not in hol_dates:
                days += 1.0
            cur += timedelta(days=1)
    if days <= 0:
        if fd == td and fd.isoformat() in hol_map:
            raise HTTPException(400, f"{fd.isoformat()} is a configured public holiday ({hol_map[fd.isoformat()]}). Please choose a working day.")
        if fd == td and is_weekly_off_date(fd, org_pol):
            raise HTTPException(400, f"{fd.isoformat()} is a scheduled weekly off. Please choose a working day.")
        raise HTTPException(400, "Selected dates fall on weekly offs or public holidays. Please choose a working day.")

    # Acquire atomic per-user leave submission lock (multi-worker safe via unique _id)
    lock_id = f"leave_submit:{oid}:{user['id']}"
    lock_token = new_id()
    lock_now = now_utc()
    lock_exp = lock_now + timedelta(seconds=15)
    try:
        await db.leave_submit_locks.insert_one({
            "_id": lock_id,
            "token": lock_token,
            "org_id": oid,
            "user_id": user["id"],
            "expires_at": lock_exp,
        })
    except DuplicateKeyError:
        takeover = await db.leave_submit_locks.update_one(
            {"_id": lock_id, "expires_at": {"$lte": lock_now}},
            {"$set": {"token": lock_token, "expires_at": lock_exp}},
        )
        if takeover.modified_count == 0:
            raise HTTPException(409, "A leave request is already being submitted. Please wait a moment and try again.")

    try:
        # Prevent duplicate or overlapping leave requests
        active_statuses = ["pending", "pending_hod", "pending_hr", "pending_principal", "approved"]
        overlapping = await db.leaves.find(
            {
                "org_id": oid,
                "user_id": user["id"],
                "status": {"$in": active_statuses},
                "from_date": {"$lte": body.to_date},
                "to_date": {"$gte": body.from_date},
            },
            NO_ID,
        ).to_list(50)
        for ex in overlapping:
            if body.short_leave and ex.get("short_leave") and ex.get("start_time") and ex.get("end_time"):
                # Two short leaves on the same day are allowed only if their time windows do not overlap
                if body.start_time < ex["end_time"] and body.end_time > ex["start_time"]:
                    raise HTTPException(
                        400,
                        f"Overlapping short leave already exists for {ex['start_time']}–{ex['end_time']} on {body.from_date}",
                    )
            else:
                raise HTTPException(400, "You already have a leave request covering these dates")

        leave_id = new_id()
        comp_off_allocations: list[dict[str, Any]] = []
        if body.leave_type == "comp_off":
            if body.short_leave:
                raise HTTPException(400, "Comp-Off leave must be applied as Half Day (0.5) or Full Day (1.0), not Short Leave.")
            from services.comp_off_service import reserve_comp_off_for_leave
            comp_off_allocations = await reserve_comp_off_for_leave(
                oid,
                user["id"],
                leave_id,
                days,
                leave_end_date=body.to_date,
            )
        else:
            bucket = _balance_bucket(body.leave_type)
            if bucket is not None:
                bal = float((user.get("leave_balance") or {}).get(bucket, 0))
                match_types = [bucket, "short_leave", "half_day"] if bucket == "casual" else [bucket]
                pend_rows = await db.leaves.find(
                    {
                        "org_id": oid,
                        "user_id": user["id"],
                        "leave_type": {"$in": match_types},
                        "status": {"$in": ["pending", "pending_hod", "pending_hr", "pending_principal"]},
                    },
                    {"_id": 0, "days": 1},
                ).to_list(100)
                pending_days = sum(float(p.get("days") or 0) for p in pend_rows)
                available = round(bal - pending_days, 2)
                if days > available:
                    raise HTTPException(400, f"Only {max(0.0, available):g} {bucket.replace('_', ' ').title()} day(s) available")

        wf = await _org_leave_workflow(oid)
        first_stage = wf[0]
        init_status = STAGE_STATUS_MAP.get(first_stage, "pending_hod")
        if body.attachment_url:
            from storage import claim_internal_file_reference
            await claim_internal_file_reference(db, oid, body.attachment_url, ref_kind="leave_attachment", ref_id=leave_id, require_db_record=False)
        now_iso = now_utc().isoformat()

        doc = {
            "id": leave_id,
            "org_id": oid,
            "user_id": user["id"],
            "department": user.get("department", "General"),
            "leave_type": body.leave_type,
            "from_date": body.from_date,
            "to_date": body.to_date,
            "half_day": body.half_day,
            "short_leave": body.short_leave,
            "start_time": body.start_time if body.short_leave else None,
            "end_time": body.end_time if body.short_leave else None,
            "short_hours": short_hours,
            "days": days,
            "reason": body.reason.strip(),
            "attachment_url": body.attachment_url,
            "workflow": wf,
            "current_stage": first_stage,
            "status": init_status,
            "status_label": STAGE_LABEL_MAP.get(init_status, init_status),
            "balance_deducted": False,
            "comp_off_allocations": comp_off_allocations,
            "comp_off_settled": "reserved" if comp_off_allocations else None,
            "approval_history": [
                {
                    "stage": "submitted",
                    "action": "submitted",
                    "actor_id": user["id"],
                    "actor_name": user["name"],
                    "actor_role": user["role"],
                    "remarks": body.reason.strip(),
                    "at": now_iso,
                }
            ],
            "comment": "",
            "created_at": now_iso,
        }
        try:
            await db.leaves.insert_one(dict(doc))
        except Exception:
            if comp_off_allocations:
                from services.comp_off_service import release_comp_off_for_leave
                await release_comp_off_for_leave(oid, doc)
            if body.attachment_url:
                from storage import release_internal_file_reference
                await release_internal_file_reference(db, oid, body.attachment_url, ref_kind="leave_attachment", ref_id=leave_id)
            raise
    finally:
        await db.leave_submit_locks.delete_one({"_id": lock_id, "token": lock_token})
    await _notify_stage_approvers(
        oid,
        first_stage,
        user.get("department", "General"),
        f"New Leave Request · {user['name']}",
        f"{user['name']} requested {days}d {body.leave_type} leave ({body.from_date} to {body.to_date}).",
        doc["id"],
    )
    doc.pop("_id", None)
    return doc


@router.get("/workflow/leaves/pending")
async def list_pending_workflow_leaves(
    user: dict = Depends(require_roles("hod", "manager", "hr_admin", "org_admin", "principal")),
):
    oid = org_id_of(user)
    role = user["role"]
    q: dict = {"org_id": oid, "user_id": {"$ne": user["id"]}}
    if role in ("hod", "manager"):
        depts = user.get("authorized_departments") or [user.get("department", "General")]
        q["department"] = {"$in": depts}
        q["status"] = {"$in": ["pending_hod", "pending"]}
    elif role in ("hr_admin", "org_admin"):
        q["status"] = {"$in": ["pending_hr", "pending_hod", "pending"]}
    elif role == "principal":
        q["status"] = {"$in": ["pending_principal", "pending_hr", "pending_hod", "pending"]}

    items = await db.leaves.find(q, NO_ID).sort("created_at", -1).to_list(200)
    uids = list({x["user_id"] for x in items})
    users = {
        u["id"]: u
        for u in await db.users.find(
            {"id": {"$in": uids}},
            {"_id": 0, "id": 1, "name": 1, "designation": 1, "department": 1, "employee_code": 1, "leave_balance": 1},
        ).to_list(200)
    }
    return [{**x, "employee": users.get(x["user_id"], {})} for x in items]


@router.post("/workflow/leaves/{leave_id}/decide")
async def decide_workflow_leave(
    leave_id: str,
    body: WorkflowDecisionIn,
    user: dict = Depends(require_roles("hod", "manager", "hr_admin", "org_admin", "principal")),
):
    oid = org_id_of(user)
    item = await db.leaves.find_one({"id": leave_id, "org_id": oid}, NO_ID)
    if not item:
        raise HTTPException(404, "Leave request not found")
    if item["status"] in ("approved", "rejected", "cancelled"):
        raise HTTPException(400, f"Leave request is already {item['status']}")
    if item["user_id"] == user["id"]:
        raise HTTPException(403, "You cannot approve your own leave request")

    role = user["role"]
    wf = item.get("workflow") or await _org_leave_workflow(oid)
    cur_stage = item.get("current_stage") or wf[0]

    # Strict stage & department authorization
    if cur_stage == "hod":
        if role not in ("hod", "manager", "hr_admin", "org_admin", "principal"):
            raise HTTPException(403, "Not authorized for HOD stage")
        if role in ("hod", "manager"):
            depts = user.get("authorized_departments") or [user.get("department")]
            if item.get("department") not in depts:
                raise HTTPException(403, "You can only review leave requests for your authorized department")
    elif cur_stage == "hr_admin":
        if role not in ("hr_admin", "org_admin", "principal"):
            raise HTTPException(403, "Only HR / Organization Admin can verify this stage")
    elif cur_stage == "principal":
        if role != "principal":
            raise HTTPException(403, "Only Principal / Director can provide final approval for this stage")

    now_iso = now_utc().isoformat()
    hist_entry = {
        "stage": cur_stage,
        "action": body.action,
        "actor_id": user["id"],
        "actor_name": user["name"],
        "actor_role": role,
        "remarks": body.remarks.strip(),
        "at": now_iso,
    }

    if body.action == "reject":
        await db.leaves.update_one(
            {"id": leave_id, "org_id": oid},
            {
                "$set": {
                    "status": "rejected",
                    "status_label": "Rejected",
                    "comment": body.remarks.strip(),
                    "decided_by": user["id"],
                    "decided_at": now_iso,
                    "updated_at": now_iso,
                },
                "$push": {"approval_history": hist_entry},
            },
        )
        if item.get("leave_type") == "comp_off":
            from services.comp_off_service import release_comp_off_for_leave
            await release_comp_off_for_leave(oid, item)
        await create_notification(
            oid,
            item["user_id"],
            "Leave Request Rejected",
            f"Your {item['leave_type']} leave ({item['from_date']} to {item['to_date']}) was rejected by {user['name']}. {body.remarks}",
            kind="leave_rejected",
            ref_id=leave_id,
        )
        await record_audit(oid, user["id"], "leave_rejected", "leave", leave_id, after=hist_entry)
        return {"ok": True, "status": "rejected", "status_label": "Rejected"}

    # Advance to next stage or finalize approval
    idx = wf.index(cur_stage) if cur_stage in wf else len(wf) - 1
    if idx + 1 < len(wf):
        next_stage = wf[idx + 1]
        next_status = STAGE_STATUS_MAP[next_stage]
        next_label = STAGE_LABEL_MAP[next_status]
        await db.leaves.update_one(
            {"id": leave_id, "org_id": oid},
            {
                "$set": {
                    "current_stage": next_stage,
                    "status": next_status,
                    "status_label": next_label,
                    "comment": body.remarks.strip(),
                },
                "$push": {"approval_history": hist_entry},
            },
        )
        await _notify_stage_approvers(
            oid,
            next_stage,
            item.get("department", "General"),
            f"Leave Awaiting {next_label}",
            f"Recommended/verified by {user['name']} for {item['from_date']} to {item['to_date']}.",
            leave_id,
        )
        await create_notification(
            oid,
            item["user_id"],
            f"Leave Progressed: {next_label}",
            f"{user['name']} ({role}) reviewed your leave. Now {next_label}.",
            kind="leave_update",
            ref_id=leave_id,
        )
        await record_audit(oid, user["id"], "leave_stage_approved", "leave", leave_id, after={"next_stage": next_stage, **hist_entry})
        return {"ok": True, "status": next_status, "status_label": next_label, "next_stage": next_stage}

    # Final Approval — atomic duplicate-deduction guard
    res = await db.leaves.update_one(
        {"id": leave_id, "org_id": oid, "balance_deducted": {"$ne": True}},
        {
            "$set": {
                "status": "approved",
                "status_label": "Approved",
                "balance_deducted": True,
                "comment": body.remarks.strip(),
                "decided_by": user["id"],
                "decided_at": now_iso,
            },
            "$push": {"approval_history": hist_entry},
        },
    )
    if res.matched_count == 0:
        raise HTTPException(409, "Leave request already finalized")

    if item.get("leave_type") == "comp_off":
        from services.comp_off_service import consume_comp_off_for_leave
        await consume_comp_off_for_leave(oid, item)

    emp = await db.users.find_one({"id": item["user_id"], "org_id": oid}, NO_ID)
    if item.get("leave_type") != "comp_off":
        bucket = _balance_bucket(str(item.get("leave_type") or ""))
        if emp and bucket is not None:
            bal = float((emp.get("leave_balance") or {}).get(bucket, 0))
            new_bal = max(0.0, round(bal - float(item.get("days") or 0), 2))
            await db.users.update_one({"id": item["user_id"], "org_id": oid}, {"$set": {f"leave_balance.{bucket}": new_bal}})

    # Sync approved full/half-day leave dates into attendance collection (preserve punch records on short leave days)
    if not item.get("short_leave"):
        from services.attendance_service import get_org_attendance_bundle, is_weekly_off_date
        emp_office = (emp or {}).get("office_id")
        _, _, _, org_pol = await get_org_attendance_bundle(oid, emp_office)
        hol_docs = await db.holidays.find({"org_id": oid}, {"_id": 0, "date": 1, "office_ids": 1}).to_list(300)
        hol_dates = {
            h["date"]
            for h in hol_docs
            if h.get("date") and (not h.get("office_ids") or emp_office in (h.get("office_ids") or []))
        }
        cur_d = date.fromisoformat(item["from_date"])
        end_d = date.fromisoformat(item["to_date"])
        while cur_d <= end_d:
            if not is_weekly_off_date(cur_d, org_pol) and cur_d.isoformat() not in hol_dates:
                await db.attendance.update_one(
                    {"org_id": oid, "user_id": item["user_id"], "date": cur_d.isoformat()},
                    {
                        "$set": {"org_id": oid, "status": "leave", "mode": "leave", "leave_id": leave_id},
                        "$setOnInsert": {"id": new_id(), "hours": 0, "regularized": False},
                    },
                    upsert=True,
                )
            cur_d += timedelta(days=1)

    await create_notification(
        oid,
        item["user_id"],
        "Leave Request Approved!",
        f"Your {item['leave_type']} leave ({item['from_date']} to {item['to_date']}) received final approval from {user['name']}.",
        kind="leave_approved",
        ref_id=leave_id,
    )
    await record_audit(oid, user["id"], "leave_final_approved", "leave", leave_id, after=hist_entry)
    return {"ok": True, "status": "approved", "status_label": "Approved"}


# ================================================================ HOD Dashboard


@router.get("/hod/dashboard")
async def hod_dashboard(
    search: str = Query(default=""),
    status_filter: str = Query(default="all"),
    user: dict = Depends(require_roles("hod", "manager", "hr_admin", "org_admin", "principal")),
):
    oid = org_id_of(user)
    depts = user.get("authorized_departments") or [user.get("department", "General")]
    today = today_ist().isoformat()

    q_emp: dict = {"org_id": oid, "active": True, "role": {"$ne": "super_admin"}, "department": {"$in": depts}}
    members = await db.users.find(q_emp, {"_id": 0, "password_hash": 0}).sort("name", 1).to_list(500)
    ids = [m["id"] for m in members]
    recs = {r["user_id"]: r for r in await db.attendance.find({"org_id": oid, "user_id": {"$in": ids}, "date": today}, NO_ID).to_list(500)}
    leaves = {
        lv["user_id"]: lv
        for lv in await db.leaves.find(
            {"org_id": oid, "user_id": {"$in": ids}, "status": "approved", "from_date": {"$lte": today}, "to_date": {"$gte": today}},
            NO_ID,
        ).to_list(500)
    }

    present = absent = on_leave = on_duty = late = early_dep = 0
    rows = []
    for m in members:
        r = recs.get(m["id"])
        lv = leaves.get(m["id"])
        if r and r.get("status") != "leave":
            st = r.get("status", "present")
            if st == "on_duty" or r.get("mode") == "on_duty":
                st = "on_duty"
                on_duty += 1
            present += 1
            if st == "late":
                late += 1
            if r.get("early_departure"):
                early_dep += 1
        elif lv or (r and r.get("status") == "leave"):
            st = "on_leave"
            on_leave += 1
        else:
            st = "absent"
            absent += 1
        rows.append({
            "id": m["id"],
            "name": m["name"],
            "email": m["email"],
            "employee_code": m.get("employee_code", ""),
            "designation": m.get("designation", ""),
            "department": m.get("department", ""),
            "status": st,
            "punch_in": r.get("punch_in") if r else None,
            "punch_out": r.get("punch_out") if r else None,
            "hours": r.get("hours", 0) if r else 0,
            "mode": r.get("mode") if r else None,
        })

    if search.strip():
        s = search.strip().lower()
        rows = [x for x in rows if s in x["name"].lower() or s in x["employee_code"].lower() or s in x["email"].lower()]
    if status_filter != "all":
        rows = [x for x in rows if x["status"] == status_filter]

    total = len(members)
    pct = round((present / total) * 100, 1) if total else 0.0
    pending_leaves = await db.leaves.count_documents({"org_id": oid, "department": {"$in": depts}, "status": {"$in": ["pending_hod", "pending"]}, "user_id": {"$ne": user["id"]}})
    pending_regs = await db.regularizations.count_documents({"org_id": oid, "user_id": {"$in": ids, "$ne": user["id"]}, "status": "pending"})
    anns = await db.announcements.find({"org_id": oid, "$or": [{"department": None}, {"department": {"$exists": False}}, {"department": {"$in": depts}}]}, NO_ID).sort("created_at", -1).limit(5).to_list(5)

    return {
        "department": ", ".join(depts),
        "authorized_departments": depts,
        "date": today,
        "total_employees": total,
        "present": present,
        "absent": absent,
        "on_leave": on_leave,
        "on_duty": on_duty,
        "late_arrivals": late,
        "early_departures": early_dep,
        "attendance_percentage": pct,
        "pending_leaves": pending_leaves,
        "pending_regularizations": pending_regs,
        "employees": rows,
        "announcements": anns,
    }


class DeptAnnouncementIn(BaseModel):
    title: str = Field(..., min_length=2, max_length=140)
    body: str = Field(..., min_length=3, max_length=1000)
    attachment_url: Optional[str] = Field(default=None, max_length=500)


@router.post("/hod/announcements")
async def post_dept_announcement(body: DeptAnnouncementIn, user: dict = Depends(require_roles("hod", "manager", "hr_admin", "org_admin", "principal"))):
    oid = org_id_of(user)
    dept = user.get("department", "General")
    ann_id = new_id()
    if body.attachment_url:
        from storage import claim_internal_file_reference, release_internal_file_reference
        await claim_internal_file_reference(db, oid, body.attachment_url, ref_kind="announcement_attachment", ref_id=ann_id, require_db_record=False)
    doc = {
        "id": ann_id,
        "org_id": oid,
        "department": dept,
        "title": body.title.strip(),
        "body": body.body.strip(),
        "attachment_url": body.attachment_url,
        "tag": dept,
        "posted_by": user["name"],
        "created_at": now_utc().isoformat(),
    }
    try:
        await db.announcements.insert_one(dict(doc))
    except Exception:
        if body.attachment_url:
            if not await db.announcements.find_one({"id": ann_id, "org_id": oid}, {"_id": 0, "id": 1}):
                await release_internal_file_reference(db, oid, body.attachment_url, ref_kind="announcement_attachment", ref_id=ann_id)
        raise
    emps = await db.users.find({"org_id": oid, "department": dept, "active": True, "id": {"$ne": user["id"]}}, {"_id": 0, "id": 1}).to_list(200)
    for e in emps:
        await create_notification(oid, e["id"], f"{dept} Notice: {doc['title']}", doc["body"], kind="announcement", ref_id=doc["id"])
    doc.pop("_id", None)
    return doc


# ================================================================ HR / Org Admin Dashboard & Reports


async def _org_dept_stats(oid: str, today: str):
    members = await db.users.find({"org_id": oid, "active": True, "role": {"$ne": "super_admin"}}, {"_id": 0, "password_hash": 0}).to_list(2000)
    ids = [m["id"] for m in members]
    recs = {r["user_id"]: r for r in await db.attendance.find({"org_id": oid, "user_id": {"$in": ids}, "date": today}, NO_ID).to_list(2000)}
    leaves = {
        lv["user_id"]: lv
        for lv in await db.leaves.find(
            {"org_id": oid, "user_id": {"$in": ids}, "status": "approved", "from_date": {"$lte": today}, "to_date": {"$gte": today}},
            NO_ID,
        ).to_list(2000)
    }
    by_dept: dict[str, dict] = {}
    present = absent = on_leave = on_duty = late = 0
    for m in members:
        dept = m.get("department") or "General"
        d_stat = by_dept.setdefault(dept, {"department": dept, "total": 0, "present": 0, "absent": 0, "late": 0, "on_leave": 0, "on_duty": 0})
        d_stat["total"] += 1
        r = recs.get(m["id"])
        lv = leaves.get(m["id"])
        if r and r.get("status") != "leave":
            present += 1
            d_stat["present"] += 1
            if r.get("status") == "late":
                late += 1
                d_stat["late"] += 1
            if r.get("status") == "on_duty" or r.get("mode") == "on_duty":
                on_duty += 1
                d_stat["on_duty"] += 1
        elif lv or (r and r.get("status") == "leave"):
            on_leave += 1
            d_stat["on_leave"] += 1
        else:
            absent += 1
            d_stat["absent"] += 1
    dept_list = []
    for ds in sorted(by_dept.values(), key=lambda x: x["department"]):
        ds["attendance_percentage"] = round((ds["present"] / ds["total"]) * 100, 1) if ds["total"] else 0.0
        dept_list.append(ds)
    total = len(members)
    pct = round((present / total) * 100, 1) if total else 0.0
    return total, present, absent, late, on_leave, on_duty, pct, dept_list


@router.get("/hr/dashboard")
async def hr_dashboard(user: dict = Depends(require_roles("hr_admin", "org_admin", "principal"))):
    oid = org_id_of(user)
    today = today_ist().isoformat()
    org = await db.organisations.find_one({"id": oid}, {"_id": 0, "biometric_api_key": 0})
    total, present, absent, late, on_leave, on_duty, pct, dept_list = await _org_dept_stats(oid, today)
    dept_count = await db.departments.count_documents({"org_id": oid}) or len(dept_list)
    pending_leaves = await db.leaves.count_documents({"org_id": oid, "status": {"$in": ["pending_hr", "pending_hod", "pending"]}})
    pending_regs = await db.regularizations.count_documents({"org_id": oid, "status": "pending"})
    wf = await _org_leave_workflow(oid)
    return {
        "organisation": org,
        "date": today,
        "total_employees": total,
        "total_departments": dept_count,
        "today": {"present": present, "absent": absent, "late": late, "on_leave": on_leave, "on_duty": on_duty, "attendance_percentage": pct},
        "department_comparison": dept_list,
        "pending_leaves": pending_leaves,
        "pending_regularizations": pending_regs,
        "leave_workflow": wf,
    }


@router.get("/hr/reports/export")
async def export_org_report(
    request: Request,
    period: Literal["daily", "weekly", "monthly"] = "monthly",
    fmt: Literal["csv", "xlsx", "html"] = "csv",
):
    user = await resolve_user_or_rt(request, scope="hr_report")
    if user["role"] not in ("hr_admin", "org_admin", "principal", "hod"):
        raise HTTPException(403, "You don't have access to this resource")
    oid = org_id_of(user)
    today = today_ist()
    if period == "daily":
        start = today
    elif period == "weekly":
        start = today - timedelta(days=6)
    else:
        start = today.replace(day=1)

    q_u: dict = {"org_id": oid, "role": {"$ne": "super_admin"}}
    if user["role"] == "hod":
        q_u["department"] = {"$in": user.get("authorized_departments") or [user.get("department")]}
    users = {u["id"]: u for u in await db.users.find(q_u, {"_id": 0, "id": 1, "name": 1, "employee_code": 1, "department": 1, "designation": 1}).to_list(2000)}
    recs = await db.attendance.find(
        {"org_id": oid, "user_id": {"$in": list(users.keys())}, "date": {"$gte": start.isoformat(), "$lte": today.isoformat()}},
        NO_ID,
    ).sort("date", -1).to_list(5000)

    headers = ["Date", "Employee ID", "Name", "Department", "Status", "Classification", "Mode", "Check In", "Check Out", "Hours", "Recorded Overtime (hrs)"]
    data_rows = []
    for r in recs:
        u = users.get(r["user_id"], {})
        data_rows.append([
            r.get("date", ""),
            u.get("employee_code", ""),
            u.get("name", ""),
            u.get("department", ""),
            r.get("status", ""),
            r.get("attendance_classification", r.get("status", "")),
            r.get("mode", ""),
            r.get("punch_in", ""),
            r.get("punch_out", ""),
            r.get("hours", 0),
            r.get("overtime_hours", 0),
        ])

    if fmt == "xlsx":
        wb = openpyxl.Workbook()
        ws = wb.active
        ws.title = f"{period.title()} Attendance"
        ws.append(headers)
        for row in data_rows:
            ws.append(row)
        bio = io.BytesIO()
        wb.save(bio)
        return Response(
            content=bio.getvalue(),
            media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            headers={"Content-Disposition": f'attachment; filename="clockin_{period}_report.xlsx"'},
        )
    if fmt == "html":
        esc = lambda v: html_lib.escape(str(v if v is not None else ""), quote=True)
        rows_html = "".join("<tr>" + "".join(f"<td>{esc(c)}</td>" for c in row) + "</tr>" for row in data_rows)
        header_html = "".join(f"<th>{esc(h)}</th>" for h in headers)
        title_period = esc(period.title())
        html_doc = (
            f"<!doctype html><html><head><meta charset=\"utf-8\">"
            f"<title>Clock-In {title_period} Report</title>"
            f"<style>body{{font-family:sans-serif;padding:24px}}table{{border-collapse:collapse;width:100%}}"
            f"th,td{{border:1px solid #ddd;padding:8px;font-size:12px}}th{{background:#1D8A56;color:#fff}}</style>"
            f"</head><body><h2>Clock-In {title_period} Attendance Report ({esc(start)} to {esc(today)})</h2>"
            f"<table><thead><tr>{header_html}</tr></thead><tbody>{rows_html}</tbody></table></body></html>"
        )
        return Response(
            content=html_doc,
            media_type="text/html; charset=utf-8",
            headers={
                "Content-Security-Policy": "default-src 'none'; style-src 'unsafe-inline'",
                "X-Content-Type-Options": "nosniff",
                "X-Frame-Options": "DENY",
            },
        )

    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(headers)
    w.writerows(data_rows)
    return Response(
        content=buf.getvalue(),
        media_type="text/csv",
        headers={"Content-Disposition": f'attachment; filename="clockin_{period}_report.csv"'},
    )


# ================================================================ Principal / Director Dashboard


@router.get("/principal/dashboard")
async def principal_dashboard(user: dict = Depends(require_roles("principal", "org_admin", "hr_admin"))):
    oid = org_id_of(user)
    today = today_ist()
    today_iso = today.isoformat()
    org = await db.organisations.find_one({"id": oid}, {"_id": 0, "biometric_api_key": 0})
    total, present, absent, late, on_leave, on_duty, pct, dept_list = await _org_dept_stats(oid, today_iso)
    dept_count = await db.departments.count_documents({"org_id": oid}) or len(dept_list)

    # Monthly attendance trends (last 4 months from real DB records)
    trends = []
    y, m = today.year, today.month
    for _ in range(4):
        ym = f"{y}-{m:02d}"
        m_recs = await db.attendance.find({"org_id": oid, "date": {"$regex": f"^{ym}"}}, {"_id": 0, "status": 1}).to_list(10000)
        p_cnt = sum(1 for r in m_recs if r.get("status") in ("present", "late", "wfh", "on_duty", "half_day"))
        l_cnt = sum(1 for r in m_recs if r.get("status") == "late")
        lv_cnt = sum(1 for r in m_recs if r.get("status") == "leave")
        trends.append({"month": ym, "present_records": p_cnt, "late_records": l_cnt, "leave_records": lv_cnt})
        m -= 1
        if m == 0:
            y, m = y - 1, 12
    trends.reverse()

    # Absenteeism / Late arrivals this month
    ym_now = today.strftime("%Y-%m")
    late_raw = await db.attendance.aggregate([
        {"$match": {"org_id": oid, "date": {"$regex": f"^{ym_now}"}, "status": "late"}},
        {"$group": {"_id": "$user_id", "late_count": {"$sum": 1}}},
        {"$sort": {"late_count": -1}},
        {"$limit": 10},
    ]).to_list(10)
    u_map = {u["id"]: u for u in await db.users.find({"org_id": oid, "id": {"$in": [x["_id"] for x in late_raw]}}, {"_id": 0, "id": 1, "name": 1, "department": 1, "designation": 1}).to_list(20)}
    late_leaders = [{"user_id": x["_id"], "late_count": x["late_count"], **u_map.get(x["_id"], {})} for x in late_raw]

    pending_principal = await db.leaves.count_documents({"org_id": oid, "status": "pending_principal"})
    anns = await db.announcements.find({"org_id": oid}, NO_ID).sort("created_at", -1).limit(5).to_list(5)

    return {
        "organisation": org,
        "date": today_iso,
        "total_employees": total,
        "total_departments": dept_count,
        "overall_attendance_percentage": pct,
        "today": {"present": present, "absent": absent, "late": late, "on_leave": on_leave, "on_duty": on_duty},
        "department_stats": dept_list,
        "monthly_trends": trends,
        "late_arrival_leaders": late_leaders,
        "pending_final_approvals": pending_principal,
        "announcements": anns,
    }
