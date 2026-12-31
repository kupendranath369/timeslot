"""
Stage 5F.2E.10B — Canonical Overtime Approval & Payroll Governance Service.

Single source of truth for:
- Organisation-scoped overtime payout mode resolution (`disabled` | `approved_only` | `auto`)
- Validated decimal overtime multiplier resolution
- Shared payroll overtime eligibility calculation (eliminates raw overtime_hours bypasses)
- Concurrency-safe CAS HR approval decisions (approve / partial / reject) with self-approval & duplicate guards
- Automatic stale payroll draft flagging (while strictly preserving locked/published payroll runs)
- Immutable append-only `overtime_approvals` & `audit_logs` recording
"""
from __future__ import annotations

from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from typing import Any, Optional

from fastapi import HTTPException
from pymongo import ReturnDocument

from core import NO_ID, db, new_id, now_utc, record_audit

VALID_OVERTIME_PAYOUT_MODES = ("disabled", "approved_only", "auto")
FINALIZED_OT_STATUSES = ("approved", "partially_approved", "rejected")


def resolve_overtime_payout_mode(
    org_policy: Optional[dict[str, Any]],
    *,
    target_date: Optional[str] = None,
) -> str:
    """
    Resolve canonical overtime payout mode with effective-dated migration safeguard:
    - If `overtime_policy_effective_from` is set and `target_date` is strictly before it,
      honors `legacy_overtime_payout_mode` (when valid) so existing organisations do not
      silently lose established overtime arrangements retroactively.
    - Defaults safely to `approved_only`.
    """
    pol = org_policy or {}
    eff_from = str(pol.get("overtime_policy_effective_from") or "").strip()
    legacy_mode = str(pol.get("legacy_overtime_payout_mode") or "").strip().lower()
    if target_date and eff_from and target_date < eff_from and legacy_mode in VALID_OVERTIME_PAYOUT_MODES:
        return legacy_mode
    raw = str(pol.get("overtime_payout_mode") or "").strip().lower()
    if raw in VALID_OVERTIME_PAYOUT_MODES:
        return raw
    return "approved_only"


def validate_overtime_multiplier(raw: Any, default: str = "1.50") -> str:
    """Validate and normalize overtime hourly multiplier as a 2-decimal string (0.50 .. 5.00)."""
    val = default if raw is None or str(raw).strip() == "" else str(raw).strip()
    try:
        dec = Decimal(val)
    except (InvalidOperation, ValueError):
        raise HTTPException(400, "overtime_hourly_multiplier must be a valid decimal number")
    if dec < Decimal("0.50") or dec > Decimal("5.00"):
        raise HTTPException(400, "overtime_hourly_multiplier must be between 0.50 and 5.00")
    return str(dec.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP))


def initial_overtime_state(recorded_ot_hours: float, org_policy: Optional[dict[str, Any]]) -> dict[str, Any]:
    """Determine initial overtime approval fields when an attendance record is closed."""
    rec_h = round(max(0.0, float(recorded_ot_hours or 0.0)), 2)
    if rec_h <= 0.0:
        return {
            "overtime_approval_status": "none",
            "overtime_approved_hours": 0.0,
        }
    mode = resolve_overtime_payout_mode(org_policy)
    if mode == "disabled":
        return {
            "overtime_approval_status": "track_only",
            "overtime_approved_hours": 0.0,
        }
    if mode == "auto":
        return {
            "overtime_approval_status": "auto_approved",
            "overtime_approved_hours": rec_h,
        }
    return {
        "overtime_approval_status": "pending",
        "overtime_approved_hours": 0.0,
    }


def compute_record_overtime_breakdown(rec: dict[str, Any], payout_mode: str) -> dict[str, Any]:
    """
    Compute non-overlapping overtime categories for a single attendance document:
    - recorded_hours
    - pending_hours
    - approved_hours
    - rejected_hours
    - payable_hours (strictly governed by `payout_mode`)
    """
    recorded = Decimal(str(round(max(0.0, float(rec.get("overtime_hours") or 0.0)), 2)))
    if recorded <= Decimal("0.00"):
        return {
            "recorded_hours": Decimal("0.00"),
            "pending_hours": Decimal("0.00"),
            "approved_hours": Decimal("0.00"),
            "rejected_hours": Decimal("0.00"),
            "payable_hours": Decimal("0.00"),
            "effective_status": "none",
        }

    raw_status = str(rec.get("overtime_approval_status") or "").strip().lower()
    raw_approved = Decimal(str(round(max(0.0, float(rec.get("overtime_approved_hours") or 0.0)), 2)))
    if raw_approved > recorded:
        raw_approved = recorded

    if raw_status == "compensated_via_comp_off" or str(rec.get("comp_off_approval_status") or "").strip().lower() == "approved":
        return {
            "recorded_hours": recorded,
            "pending_hours": Decimal("0.00"),
            "approved_hours": Decimal("0.00"),
            "rejected_hours": Decimal("0.00"),
            "payable_hours": Decimal("0.00"),
            "effective_status": "compensated_via_comp_off",
        }
    elif raw_status == "approved":
        approved = raw_approved if raw_approved > Decimal("0.00") else recorded
        pending = Decimal("0.00")
        rejected = Decimal("0.00")
        eff_status = "approved"
    elif raw_status == "partially_approved":
        approved = raw_approved
        pending = Decimal("0.00")
        rejected = max(Decimal("0.00"), recorded - approved)
        eff_status = "partially_approved"
    elif raw_status == "rejected":
        approved = Decimal("0.00")
        pending = Decimal("0.00")
        rejected = recorded
        eff_status = "rejected"
    elif payout_mode == "disabled":
        approved = Decimal("0.00")
        pending = Decimal("0.00")
        rejected = Decimal("0.00")
        eff_status = "track_only"
    elif payout_mode == "auto":
        approved = recorded
        pending = Decimal("0.00")
        rejected = Decimal("0.00")
        eff_status = "auto_approved"
    else:
        # approved_only and not yet decided -> pending
        approved = Decimal("0.00")
        pending = recorded
        rejected = Decimal("0.00")
        eff_status = "pending"

    if payout_mode == "disabled":
        payable = Decimal("0.00")
    elif payout_mode == "approved_only":
        payable = approved if eff_status in ("approved", "partially_approved") else Decimal("0.00")
    else:
        # auto: all recorded hours except explicitly rejected or partial-capped hours
        payable = approved

    return {
        "recorded_hours": recorded,
        "pending_hours": pending,
        "approved_hours": approved,
        "rejected_hours": rejected,
        "payable_hours": payable,
        "effective_status": eff_status,
    }


def compute_overtime_eligibility(
    attendance_rows: list[dict[str, Any]],
    org_policy: Optional[dict[str, Any]],
) -> dict[str, Any]:
    """
    Shared canonical overtime eligibility aggregator across payroll preview, generate,
    regenerate, publish, and HR reporting. Never double-counts across categories.
    """
    mode = resolve_overtime_payout_mode(org_policy)
    by_user: dict[str, dict[str, Any]] = {}
    totals = {
        "recorded_hours": Decimal("0.00"),
        "pending_hours": Decimal("0.00"),
        "approved_hours": Decimal("0.00"),
        "rejected_hours": Decimal("0.00"),
        "payable_hours": Decimal("0.00"),
        "pending_count": 0,
    }

    for rec in attendance_rows:
        uid = rec.get("user_id")
        if not uid:
            continue
        rec_mode = resolve_overtime_payout_mode(org_policy, target_date=rec.get("date"))
        bd = compute_record_overtime_breakdown(rec, rec_mode)
        if bd["recorded_hours"] <= Decimal("0.00"):
            continue
        u = by_user.setdefault(
            uid,
            {
                "recorded_hours": Decimal("0.00"),
                "pending_hours": Decimal("0.00"),
                "approved_hours": Decimal("0.00"),
                "rejected_hours": Decimal("0.00"),
                "payable_hours": Decimal("0.00"),
                "pending_count": 0,
                "pending_dates": [],
            },
        )
        for k in ("recorded_hours", "pending_hours", "approved_hours", "rejected_hours", "payable_hours"):
            u[k] += bd[k]
            totals[k] += bd[k]
        if bd["effective_status"] == "pending":
            u["pending_count"] += 1
            totals["pending_count"] += 1
            if rec.get("date"):
                u["pending_dates"].append(str(rec["date"]))

    return {
        "payout_mode": mode,
        "by_user": by_user,
        "totals": totals,
    }


async def list_overtime_approvals(
    oid: str,
    *,
    status_filter: Optional[str] = None,
    from_date: Optional[str] = None,
    to_date: Optional[str] = None,
    department: Optional[str] = None,
    search: Optional[str] = None,
) -> dict[str, Any]:
    """Organisation-isolated HR Overtime Approval queue with filters and summary counts."""
    org = await db.organisations.find_one({"id": oid}, NO_ID) or {}
    org_pol = org.get("attendance_policy") or {}
    mode = resolve_overtime_payout_mode(org_pol)

    q: dict[str, Any] = {"org_id": oid, "overtime_hours": {"$gt": 0}}
    if from_date and to_date:
        q["date"] = {"$gte": from_date, "$lte": to_date}
    elif from_date:
        q["date"] = {"$gte": from_date}
    elif to_date:
        q["date"] = {"$lte": to_date}

    recs = await db.attendance.find(q, NO_ID).sort("date", -1).to_list(2000)
    uids = list({r["user_id"] for r in recs if r.get("user_id")})
    users_map = (
        {
            u["id"]: u
            for u in await db.users.find(
                {"org_id": oid, "id": {"$in": uids}},
                {"_id": 0, "id": 1, "name": 1, "employee_code": 1, "department": 1, "designation": 1},
            ).to_list(2000)
        }
        if uids
        else {}
    )

    summary = {
        "payout_mode": mode,
        "pending_count": 0,
        "approved_count": 0,
        "partially_approved_count": 0,
        "rejected_count": 0,
        "track_only_count": 0,
        "total_recorded_hours": 0.0,
        "total_approved_hours": 0.0,
        "total_payable_hours": 0.0,
    }
    items: list[dict[str, Any]] = []
    dept_norm = (department or "").strip().lower()
    search_norm = (search or "").strip().lower()
    st_norm = (status_filter or "all").strip().lower()

    for r in recs:
        u = users_map.get(r["user_id"], {})
        emp_dept = str(u.get("department") or "")
        emp_name = str(u.get("name") or "")
        emp_code = str(u.get("employee_code") or "")
        if dept_norm and emp_dept.lower() != dept_norm:
            continue
        if search_norm and search_norm not in emp_name.lower() and search_norm not in emp_code.lower():
            continue

        bd = compute_record_overtime_breakdown(r, mode)
        eff_st = bd["effective_status"]
        if eff_st == "pending":
            summary["pending_count"] += 1
        elif eff_st in ("approved", "auto_approved"):
            summary["approved_count"] += 1
        elif eff_st == "partially_approved":
            summary["partially_approved_count"] += 1
        elif eff_st == "rejected":
            summary["rejected_count"] += 1
        elif eff_st == "track_only":
            summary["track_only_count"] += 1

        summary["total_recorded_hours"] = round(summary["total_recorded_hours"] + float(bd["recorded_hours"]), 2)
        summary["total_approved_hours"] = round(summary["total_approved_hours"] + float(bd["approved_hours"]), 2)
        summary["total_payable_hours"] = round(summary["total_payable_hours"] + float(bd["payable_hours"]), 2)

        if st_norm and st_norm != "all" and eff_st != st_norm:
            continue

        shift_snap = r.get("shift_snapshot") or {}
        items.append({
            "attendance_id": r["id"],
            "user_id": r["user_id"],
            "employee_name": emp_name,
            "employee_code": emp_code,
            "department": emp_dept,
            "date": r.get("date"),
            "shift_name": shift_snap.get("name") or "General Shift",
            "actual_working_hours": float(r.get("hours") or 0.0),
            "recorded_overtime_hours": float(bd["recorded_hours"]),
            "approved_hours": float(bd["approved_hours"]),
            "payable_hours": float(bd["payable_hours"]),
            "work_classification": r.get("attendance_classification") or r.get("status") or "full_day",
            "is_weekly_off_work": bool(r.get("is_weekly_off_work")),
            "is_holiday_work": bool(r.get("is_holiday_work")),
            "holiday_name": r.get("holiday_name"),
            "approval_status": eff_st,
            "hr_remarks": r.get("overtime_remarks"),
            "decided_at": r.get("overtime_decided_at"),
            "decided_by": r.get("overtime_decided_by"),
            "decided_by_name": r.get("overtime_decided_by_name"),
        })

    return {"summary": summary, "items": items}


async def decide_overtime_approval(
    oid: str,
    attendance_id: str,
    *,
    action: str,
    approved_hours: Optional[float],
    remarks: Optional[str],
    actor: dict[str, Any],
) -> dict[str, Any]:
    """
    Concurrency-safe CAS overtime approval decision:
    - Enforces org isolation, self-approval prevention, recorded-hours upper bound, and reject reason.
    - Prevents duplicate/concurrent approvals via atomic `find_one_and_update` CAS filter.
    - Appends immutable `overtime_approvals` & `audit_logs` records.
    - Flags unlocked/unpublished payroll drafts for that month as `stale_draft=True` without touching locked/published runs.
    """
    act = (action or "").strip().lower()
    if act not in ("approve", "partial", "reject"):
        raise HTTPException(400, "action must be one of: approve, partial, reject")

    org = await db.organisations.find_one({"id": oid}, NO_ID) or {}
    org_pol = org.get("attendance_policy") or {}

    rec = await db.attendance.find_one({"id": attendance_id, "org_id": oid}, NO_ID)
    if not rec:
        raise HTTPException(404, "Attendance record not found in your organisation")

    if rec.get("user_id") == actor.get("id") and not bool(org_pol.get("allow_overtime_self_approval", False)):
        raise HTTPException(403, "Self-approval of overtime is not permitted by organisation policy")

    recorded_h = round(max(0.0, float(rec.get("overtime_hours") or 0.0)), 2)
    if recorded_h <= 0.0:
        raise HTTPException(400, "Attendance record has no recorded overtime hours to decide")

    if str(rec.get("overtime_approval_status") or "").lower() in FINALIZED_OT_STATUSES:
        raise HTTPException(409, "Overtime decision has already been finalized for this record")

    # Stage 5F.2E.10C Conflict Guard: prevent duplicate compensation when Comp-Off was already approved
    if act in ("approve", "partial") and str(rec.get("comp_off_approval_status") or "").lower() == "approved":
        raise HTTPException(
            409,
            "Compensatory leave has already been approved for this attendance record; duplicate overtime compensation is not permitted.",
        )

    clean_remarks = (remarks or "").strip()
    if act == "reject":
        if len(clean_remarks) < 3:
            raise HTTPException(400, "A rejection reason (at least 3 characters) is required")
        next_status = "rejected"
        final_approved = 0.0
    elif act == "partial":
        if approved_hours is None:
            raise HTTPException(400, "approved_hours is required for partial approval")
        final_approved = round(float(approved_hours), 2)
        if final_approved <= 0.0 or final_approved >= recorded_h:
            raise HTTPException(400, f"Partial approved_hours must be > 0 and < recorded overtime ({recorded_h}h)")
        next_status = "partially_approved"
    else:
        if approved_hours is not None and round(float(approved_hours), 2) > recorded_h:
            raise HTTPException(400, f"Approved hours cannot exceed recorded overtime ({recorded_h}h)")
        next_status = "approved"
        final_approved = recorded_h

    ts = now_utc().isoformat()
    actor_name = str(actor.get("name") or actor.get("employee_code") or actor.get("id"))

    # Atomic CAS prevents duplicate/concurrent approval race conditions (including simultaneous OT + Comp-Off)
    cas_filter: dict[str, Any] = {
        "id": attendance_id,
        "org_id": oid,
        "overtime_approval_status": {"$nin": list(FINALIZED_OT_STATUSES)},
    }
    set_doc: dict[str, Any] = {
        "overtime_approval_status": next_status,
        "overtime_approved_hours": final_approved,
        "overtime_remarks": clean_remarks or None,
        "overtime_decided_by": actor["id"],
        "overtime_decided_by_name": actor_name,
        "overtime_decided_at": ts,
        "updated_at": ts,
    }
    if act in ("approve", "partial"):
        cas_filter["comp_off_approval_status"] = {"$ne": "approved"}
        cas_filter["compensation_claim"] = {"$ne": "comp_off"}
        set_doc["compensation_claim"] = "overtime"
    updated = await db.attendance.find_one_and_update(
        cas_filter,
        {"$set": set_doc},
        projection=NO_ID,
        return_document=ReturnDocument.AFTER,
    )
    if not updated:
        raise HTTPException(409, "Concurrent compensation decision detected; overtime or Comp-Off already finalized")

    approval_doc = {
        "id": f"ot_appr:{oid}:{attendance_id}",
        "org_id": oid,
        "attendance_id": attendance_id,
        "user_id": rec["user_id"],
        "date": rec.get("date"),
        "action": act,
        "status": next_status,
        "recorded_overtime_hours": recorded_h,
        "approved_hours": final_approved,
        "remarks": clean_remarks or None,
        "decided_by": actor["id"],
        "decided_by_name": actor_name,
        "decided_at": ts,
    }
    # Idempotent replace by deterministic (org_id, attendance_id) prevents duplicate approval history on partial failures
    await db.overtime_approvals.replace_one(
        {"org_id": oid, "attendance_id": attendance_id},
        approval_doc,
        upsert=True,
    )

    await record_audit(
        oid,
        actor["id"],
        "overtime_decision",
        "attendance",
        attendance_id,
        before={"overtime_approval_status": rec.get("overtime_approval_status"), "overtime_approved_hours": rec.get("overtime_approved_hours", 0.0)},
        after={"overtime_approval_status": next_status, "overtime_approved_hours": final_approved, "remarks": clean_remarks or None},
        meta={"date": rec.get("date"), "user_id": rec["user_id"], "recorded_hours": recorded_h},
    )

    # Mark any unlocked, unpublished payroll draft for this month as stale (NEVER touch locked/published runs!)
    month_key = str(rec.get("date") or "")[:7]
    stale_flagged = 0
    if len(month_key) == 7:
        res_stale = await db.payroll_runs.update_many(
            {"org_id": oid, "month": month_key, "locked": {"$ne": True}, "published": {"$ne": True}},
            {
                "$set": {
                    "stale_draft": True,
                    "stale_reason": "overtime_approval_changed",
                    "stale_marked_at": ts,
                }
            },
        )
        stale_flagged = int(res_stale.modified_count)

    return {
        "ok": True,
        "attendance_id": attendance_id,
        "approval_status": next_status,
        "recorded_overtime_hours": recorded_h,
        "approved_hours": final_approved,
        "remarks": clean_remarks or None,
        "decided_by": actor["id"],
        "decided_by_name": actor_name,
        "decided_at": ts,
        "stale_payroll_drafts_flagged": stale_flagged,
    }
