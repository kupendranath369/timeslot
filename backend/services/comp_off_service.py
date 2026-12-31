"""
Stage 5F.2E.10C — Compensatory Leave (Comp-Off) & Extra-Work Ledger Service.

Canonical, organisation-isolated implementation of:
- Configurable institutional Comp-Off policy validation & resolution
- Extra-work eligibility calculation (weekly_off_work, holiday_work, overlap precedence, net hours)
- Concurrency-safe HR Comp-Off approval workflow (half-day / full-day / reject)
- Auditable half-day-unit Comp-Off credit ledger (`comp_off_credits`) + append-only `comp_off_transactions`
- FEFO (earliest-expiring-first) leave reservation, consumption, and release
- Organisation-local date expiry enforcement with 7-day in-app warning and reserved-credit grace rules
- Overtime/Comp-Off duplicate-compensation conflict guard + payroll draft staleness flagging
"""
from __future__ import annotations

from datetime import date, timedelta
from typing import Any, Optional

from fastapi import HTTPException
from pymongo import ReturnDocument
from pymongo.errors import DuplicateKeyError

from core import NO_ID, db, new_id, now_utc, org_now, record_audit

VALID_COMP_MODES = ("record_for_review", "comp_off", "overtime", "hr_decision")
FINALIZED_CO_STATUSES = ("approved", "rejected")
EXPIRY_WARNING_DAYS = 7


def validate_comp_off_policy_updates(updates: dict[str, Any], existing_policy: Optional[dict[str, Any]] = None) -> dict[str, Any]:
    """Validate Comp-Off threshold and expiry configuration values."""
    cur = existing_policy or {}
    half_h = float(updates.get("comp_off_min_hours_half_day", cur.get("comp_off_min_hours_half_day", 4.0)))
    full_h = float(updates.get("comp_off_min_hours_full_day", cur.get("comp_off_min_hours_full_day", 8.0)))
    exp_days = int(updates.get("comp_off_expiry_days", cur.get("comp_off_expiry_days", 90)))

    if not (1.0 <= half_h <= 12.0):
        raise HTTPException(400, "comp_off_min_hours_half_day must be between 1.0 and 12.0 hours")
    if not (2.0 <= full_h <= 24.0):
        raise HTTPException(400, "comp_off_min_hours_full_day must be between 2.0 and 24.0 hours")
    if half_h >= full_h:
        raise HTTPException(400, "comp_off_min_hours_half_day must be strictly less than comp_off_min_hours_full_day")
    if not (7 <= exp_days <= 365):
        raise HTTPException(400, "comp_off_expiry_days must be between 7 and 365 days")

    for k in ("weekly_off_compensation_mode", "holiday_compensation_mode"):
        if k in updates and updates[k] is not None:
            v = str(updates[k]).strip().lower()
            if v not in VALID_COMP_MODES:
                raise HTTPException(400, f"{k} must be one of: {', '.join(VALID_COMP_MODES)}")
            updates[k] = v
    return updates


def _org_today_str(org_policy: Optional[dict[str, Any]], as_of_date: Optional[str] = None) -> str:
    if as_of_date:
        return str(as_of_date)[:10]
    tz_name = str((org_policy or {}).get("timezone") or "Asia/Kolkata")
    return org_now(tz_name).date().isoformat()


def evaluate_comp_off_eligibility(rec: dict[str, Any], org_policy: Optional[dict[str, Any]]) -> dict[str, Any]:
    """
    Determine Comp-Off eligibility in half-day units (0, 1=0.5d, 2=1.0d) from verified net hours.
    - Respects `comp_off_enabled`, `weekly_off_compensation_mode`, `holiday_compensation_mode`.
    - Excludes incomplete, missed-checkout, or unresolved HR-review attendance.
    - Respects explicit working-day roster overrides (`has_working_day_override=True` -> not eligible).
    - Uses deterministic holiday precedence when `overlap_holiday_and_weekly_off=True` (no duplicate credits).
    """
    pol = org_policy or {}
    if not bool(pol.get("comp_off_enabled", False)):
        return {"eligible": False, "eligible_units": 0, "eligible_days": 0.0, "reason": "comp_off_disabled"}

    if not rec.get("punch_in") or not rec.get("punch_out") or rec.get("missed_checkout") is True:
        return {"eligible": False, "eligible_units": 0, "eligible_days": 0.0, "reason": "incomplete_attendance"}
    if rec.get("hr_review_required") is True or rec.get("verification_status") == "pending_approval":
        return {"eligible": False, "eligible_units": 0, "eligible_days": 0.0, "reason": "unresolved_attendance_review"}
    if rec.get("has_working_day_override") is True:
        return {"eligible": False, "eligible_units": 0, "eligible_days": 0.0, "reason": "working_day_roster_override"}

    is_hol = bool(rec.get("is_holiday_work"))
    is_wo = bool(rec.get("is_weekly_off_work"))
    if not (is_hol or is_wo):
        return {"eligible": False, "eligible_units": 0, "eligible_days": 0.0, "reason": "normal_working_day"}

    # Deterministic precedence on overlap: public holiday mode governs (prevents duplicate compensation)
    if is_hol:
        comp_mode = str(pol.get("holiday_compensation_mode") or "record_for_review").lower()
        basis = "holiday_only"
    else:
        comp_mode = str(pol.get("weekly_off_compensation_mode") or "record_for_review").lower()
        basis = "weekly_off_only"

    if comp_mode == "overtime":
        return {"eligible": False, "eligible_units": 0, "eligible_days": 0.0, "reason": "overtime_only_policy", "compensation_basis": basis}

    worked_h = round(max(0.0, float(rec.get("hours") or 0.0)), 2)
    min_half = float(pol.get("comp_off_min_hours_half_day", 4.0))
    min_full = float(pol.get("comp_off_min_hours_full_day", 8.0))

    if worked_h >= min_full:
        units = 2
    elif worked_h >= min_half:
        units = 1
    else:
        return {"eligible": False, "eligible_units": 0, "eligible_days": 0.0, "reason": "below_minimum_hours", "compensation_basis": basis}

    return {
        "eligible": True,
        "eligible_units": units,
        "eligible_days": units * 0.5,
        "reason": "eligible",
        "compensation_basis": basis,
        "compensation_mode": comp_mode,
    }


async def refresh_expired_comp_off_credits(
    oid: str,
    user_id: Optional[str] = None,
    *,
    as_of_date: Optional[str] = None,
) -> int:
    """
    Expire unreserved available Comp-Off units whose `expiry_date < org_today`.
    Reserved units stay protected while a pending leave application is under review;
    if that leave is later rejected/cancelled past expiry, `release_comp_off_for_leave`
    immediately expires the released units.
    """
    org = await db.organisations.find_one({"id": oid}, NO_ID) or {}
    today_str = _org_today_str(org.get("attendance_policy"), as_of_date=as_of_date)
    q: dict[str, Any] = {"org_id": oid, "available_units": {"$gt": 0}, "expiry_date": {"$lt": today_str}}
    if user_id:
        q["user_id"] = user_id

    expired_credits = await db.comp_off_credits.find(q, NO_ID).to_list(1000)
    ts = now_utc().isoformat()
    count = 0
    for c in expired_credits:
        avail = int(c.get("available_units") or 0)
        if avail <= 0:
            continue
        upd = await db.comp_off_credits.find_one_and_update(
            {"id": c["id"], "org_id": oid, "available_units": avail},
            {
                "$set": {
                    "available_units": 0,
                    "available_balance": 0.0,
                    "expired_units": int(c.get("expired_units") or 0) + avail,
                    "expired_balance": round((int(c.get("expired_units") or 0) + avail) * 0.5, 1),
                    "status": "expired" if int(c.get("reserved_units") or 0) == 0 else "partially_expired",
                    "updated_at": ts,
                }
            },
            projection=NO_ID,
            return_document=ReturnDocument.AFTER,
        )
        if upd:
            count += 1
            tx_id = f"co_tx:expire:{oid}:{c['id']}:{today_str}"
            await db.comp_off_transactions.update_one(
                {"id": tx_id},
                {
                    "$setOnInsert": {
                        "id": tx_id,
                        "org_id": oid,
                        "user_id": c["user_id"],
                        "credit_id": c["id"],
                        "source_attendance_id": c.get("source_attendance_id"),
                        "type": "expire",
                        "units": avail,
                        "days": avail * 0.5,
                        "as_of_date": today_str,
                        "created_at": ts,
                    }
                },
                upsert=True,
            )
    return count


async def get_employee_comp_off_summary(
    oid: str,
    user_id: str,
    *,
    as_of_date: Optional[str] = None,
) -> dict[str, Any]:
    """Return full employee Comp-Off balance breakdown, expiring-soon warnings (7d), and ledger history."""
    org = await db.organisations.find_one({"id": oid}, NO_ID) or {}
    pol = org.get("attendance_policy") or {}
    today_str = _org_today_str(pol, as_of_date=as_of_date)
    await refresh_expired_comp_off_credits(oid, user_id, as_of_date=today_str)

    credits = await db.comp_off_credits.find({"org_id": oid, "user_id": user_id}, NO_ID).sort("expiry_date", 1).to_list(500)
    txns = await db.comp_off_transactions.find({"org_id": oid, "user_id": user_id}, NO_ID).sort("created_at", -1).limit(100).to_list(100)

    today_d = date.fromisoformat(today_str)
    warn_cutoff = (today_d + timedelta(days=EXPIRY_WARNING_DAYS)).isoformat()

    avail_u = 0
    res_u = 0
    used_u = 0
    exp_u = 0
    expiring_soon_u = 0
    expiring_soon_items: list[dict[str, Any]] = []

    for c in credits:
        au = int(c.get("available_units") or 0)
        ru = int(c.get("reserved_units") or 0)
        uu = int(c.get("used_units") or 0)
        eu = int(c.get("expired_units") or 0)
        avail_u += au
        res_u += ru
        used_u += uu
        exp_u += eu
        exp_d = str(c.get("expiry_date") or "")
        if au > 0 and today_str <= exp_d <= warn_cutoff:
            expiring_soon_u += au
            expiring_soon_items.append({
                "credit_id": c["id"],
                "source_work_date": c.get("source_work_date"),
                "expiry_date": exp_d,
                "days_remaining": (date.fromisoformat(exp_d) - today_d).days,
                "available_days": au * 0.5,
            })

    # Count pending Comp-Off approval attendance candidates
    pending_att = await db.attendance.find(
        {
            "org_id": oid,
            "user_id": user_id,
            "$or": [{"is_weekly_off_work": True}, {"is_holiday_work": True}],
            "comp_off_approval_status": {"$nin": list(FINALIZED_CO_STATUSES)},
            "punch_out": {"$ne": None},
        },
        NO_ID,
    ).to_list(200)
    pending_days = 0.0
    pending_count = 0
    for a in pending_att:
        el = evaluate_comp_off_eligibility(a, pol)
        if el["eligible"]:
            pending_count += 1
            pending_days = round(pending_days + el["eligible_days"], 1)

    return {
        "comp_off_enabled": bool(pol.get("comp_off_enabled", False)),
        "as_of_date": today_str,
        "available_days": avail_u * 0.5,
        "reserved_days": res_u * 0.5,
        "used_days": used_u * 0.5,
        "expired_days": exp_u * 0.5,
        "pending_approval_days": pending_days,
        "pending_approval_count": pending_count,
        "expiring_soon_days": expiring_soon_u * 0.5,
        "expiring_soon_items": expiring_soon_items,
        "credits": credits,
        "transactions": txns,
    }


async def decide_comp_off_approval(
    oid: str,
    attendance_id: str,
    *,
    action: str,
    remarks: Optional[str],
    actor: dict[str, Any],
) -> dict[str, Any]:
    """
    Concurrency-safe HR Comp-Off approval decision (`approve_half` | `approve_full` | `reject`):
    - Enforces org isolation, self-approval block, Comp-Off policy enabled check,
      Overtime duplicate-compensation conflict guard, and atomic CAS uniqueness.
    - Creates idempotent `comp_off_credits` ledger entry + append-only `comp_off_transactions` + `audit_logs`.
    - Flags unlocked/unpublished payroll drafts for that month as `stale_draft=True` (never touches published/locked payroll).
    """
    act = (action or "").strip().lower()
    if act not in ("approve_half", "approve_full", "reject"):
        raise HTTPException(400, "action must be one of: approve_half, approve_full, reject")

    org = await db.organisations.find_one({"id": oid}, NO_ID) or {}
    pol = org.get("attendance_policy") or {}

    rec = await db.attendance.find_one({"id": attendance_id, "org_id": oid}, NO_ID)
    if not rec:
        raise HTTPException(404, "Attendance record not found in your organisation")

    if rec.get("user_id") == actor.get("id") and not bool(pol.get("allow_self_approval", False)):
        raise HTTPException(403, "Self-approval of Comp-Off is not permitted by organisation policy")

    if str(rec.get("comp_off_approval_status") or "").lower() in FINALIZED_CO_STATUSES:
        raise HTTPException(409, "Comp-Off decision has already been finalized for this attendance record")

    clean_remarks = (remarks or "").strip()
    if act == "reject":
        if len(clean_remarks) < 3:
            raise HTTPException(400, "A rejection reason (at least 3 characters) is required")
        next_status = "rejected"
        grant_units = 0
    else:
        elig = evaluate_comp_off_eligibility(rec, pol)
        if not elig["eligible"]:
            raise HTTPException(400, f"Attendance record is not eligible for Comp-Off ({elig['reason']})")
        # Stage 10B/10C Conflict Guard: NEVER silently remove previously approved payable overtime!
        if (
            str(rec.get("overtime_approval_status") or "").lower() in ("approved", "partially_approved", "auto_approved")
            and float(rec.get("overtime_approved_hours") or 0.0) > 0
        ):
            raise HTTPException(
                409,
                "Overtime has already been approved/payable for this attendance record; duplicate Comp-Off compensation is not permitted.",
            )
        req_units = 1 if act == "approve_half" else 2
        if req_units > elig["eligible_units"]:
            raise HTTPException(
                400,
                f"Cannot grant {req_units * 0.5} day(s): worked hours ({rec.get('hours')}h) qualify for at most {elig['eligible_days']} day(s).",
            )
        next_status = "approved"
        grant_units = req_units

    ts = now_utc().isoformat()
    actor_name = str(actor.get("name") or actor.get("employee_code") or actor.get("id"))

    # Atomic CAS on attendance prevents concurrent duplicate approvals (including simultaneous OT + Comp-Off)
    set_fields: dict[str, Any] = {
        "comp_off_approval_status": next_status,
        "comp_off_granted_days": grant_units * 0.5,
        "comp_off_remarks": clean_remarks or None,
        "comp_off_decided_by": actor["id"],
        "comp_off_decided_by_name": actor_name,
        "comp_off_decided_at": ts,
        "updated_at": ts,
    }
    cas_filter: dict[str, Any] = {
        "id": attendance_id,
        "org_id": oid,
        "comp_off_approval_status": {"$nin": list(FINALIZED_CO_STATUSES)},
    }
    if next_status == "approved":
        cas_filter["overtime_approval_status"] = {"$nin": ["approved", "partially_approved", "auto_approved"]}
        cas_filter["compensation_claim"] = {"$ne": "overtime"}
        set_fields["compensation_claim"] = "comp_off"
        if float(rec.get("overtime_hours") or 0.0) > 0 and rec.get("overtime_approval_status") in (None, "pending"):
            set_fields["overtime_approval_status"] = "compensated_via_comp_off"
            set_fields["overtime_approved_hours"] = 0.0
    updated = await db.attendance.find_one_and_update(
        cas_filter,
        {"$set": set_fields},
        projection=NO_ID,
        return_document=ReturnDocument.AFTER,
    )
    if not updated:
        raise HTTPException(409, "Concurrent compensation decision detected; Comp-Off or overtime already finalized")

    credit_doc = None
    if next_status == "approved" and grant_units > 0:
        work_date_str = str(rec.get("date") or _org_today_str(pol))[:10]
        exp_days = int(pol.get("comp_off_expiry_days", 90))
        expiry_date_str = (date.fromisoformat(work_date_str) + timedelta(days=exp_days)).isoformat()
        credit_id = f"co_cred:{oid}:{attendance_id}"
        credit_doc = {
            "id": credit_id,
            "org_id": oid,
            "user_id": rec["user_id"],
            "source_attendance_id": attendance_id,
            "source_work_date": work_date_str,
            "work_classification": rec.get("attendance_classification") or ("holiday_work" if rec.get("is_holiday_work") else "weekly_off_work"),
            "compensation_basis": rec.get("compensation_basis") or ("holiday_only" if rec.get("is_holiday_work") else "weekly_off_only"),
            "worked_hours": float(rec.get("hours") or 0.0),
            "credit_units": grant_units,
            "credit_amount": grant_units * 0.5,
            "available_units": grant_units,
            "available_balance": grant_units * 0.5,
            "reserved_units": 0,
            "reserved_balance": 0.0,
            "used_units": 0,
            "used_balance": 0.0,
            "expired_units": 0,
            "expired_balance": 0.0,
            "status": "active",
            "effective_date": work_date_str,
            "expiry_date": expiry_date_str,
            "approved_by": actor["id"],
            "approved_by_name": actor_name,
            "approved_at": ts,
            "remarks": clean_remarks or None,
            "policy_snapshot": {
                "comp_off_min_hours_half_day": float(pol.get("comp_off_min_hours_half_day", 4.0)),
                "comp_off_min_hours_full_day": float(pol.get("comp_off_min_hours_full_day", 8.0)),
                "comp_off_expiry_days": exp_days,
            },
            "created_at": ts,
            "updated_at": ts,
        }
        try:
            await db.comp_off_credits.insert_one(dict(credit_doc))
        except DuplicateKeyError:
            raise HTTPException(409, "Comp-Off credit already exists for this attendance record")

        tx_id = f"co_tx:grant:{oid}:{attendance_id}"
        await db.comp_off_transactions.update_one(
            {"id": tx_id},
            {
                "$setOnInsert": {
                    "id": tx_id,
                    "org_id": oid,
                    "user_id": rec["user_id"],
                    "credit_id": credit_id,
                    "source_attendance_id": attendance_id,
                    "type": "grant",
                    "units": grant_units,
                    "days": grant_units * 0.5,
                    "actor_id": actor["id"],
                    "remarks": clean_remarks or None,
                    "created_at": ts,
                }
            },
            upsert=True,
        )

    await record_audit(
        oid,
        actor["id"],
        "comp_off_decision",
        "attendance",
        attendance_id,
        after={"status": next_status, "granted_days": grant_units * 0.5, "remarks": clean_remarks or None},
        meta={"date": rec.get("date"), "user_id": rec["user_id"]},
    )

    # Flag unlocked/unpublished payroll draft for this month for review (never touch locked/published payroll!)
    month_key = str(rec.get("date") or "")[:7]
    stale_flagged = 0
    if len(month_key) == 7:
        rs = await db.payroll_runs.update_many(
            {"org_id": oid, "month": month_key, "locked": {"$ne": True}, "published": {"$ne": True}},
            {"$set": {"stale_draft": True, "stale_reason": "comp_off_decision_changed", "stale_marked_at": ts}},
        )
        stale_flagged = int(rs.modified_count)

    return {
        "ok": True,
        "attendance_id": attendance_id,
        "approval_status": next_status,
        "granted_days": grant_units * 0.5,
        "credit": credit_doc,
        "stale_payroll_drafts_flagged": stale_flagged,
    }


async def reserve_comp_off_for_leave(
    oid: str,
    user_id: str,
    leave_id: str,
    days_requested: float,
    *,
    as_of_date: Optional[str] = None,
    leave_end_date: Optional[str] = None,
) -> list[dict[str, Any]]:
    """
    Reserve Comp-Off credits in exact half-day units using FEFO (earliest-expiring-first).
    Validates credit expiry against both organisation-local today AND requested leave date
    (preserving valid unexpired credits across calendar-year boundaries).
    Prevents negative balances via atomic conditional updates and rolls back cleanly if insufficient.
    """
    units_needed = int(round(float(days_requested) * 2))
    if units_needed <= 0 or abs(units_needed * 0.5 - float(days_requested)) > 1e-6:
        raise HTTPException(400, "Comp-Off leave must be requested in half-day (0.5) increments")

    org = await db.organisations.find_one({"id": oid}, NO_ID) or {}
    today_str = _org_today_str(org.get("attendance_policy"), as_of_date=as_of_date)
    await refresh_expired_comp_off_credits(oid, user_id, as_of_date=today_str)

    min_expiry_date = max(today_str, str(leave_end_date)[:10]) if leave_end_date else today_str
    credits = await db.comp_off_credits.find(
        {"org_id": oid, "user_id": user_id, "available_units": {"$gt": 0}, "expiry_date": {"$gte": min_expiry_date}},
        NO_ID,
    ).sort([("expiry_date", 1), ("source_work_date", 1)]).to_list(500)

    total_avail = sum(int(c.get("available_units") or 0) for c in credits)
    if total_avail < units_needed:
        raise HTTPException(
            400,
            f"Insufficient Comp-Off balance ({total_avail * 0.5:g} day(s) available for the requested date, {units_needed * 0.5:g} day(s) requested)",
        )

    remaining = units_needed
    allocations: list[dict[str, Any]] = []
    ts = now_utc().isoformat()

    for c in credits:
        if remaining <= 0:
            break
        take = min(remaining, int(c.get("available_units") or 0))
        if take <= 0:
            continue
        upd = await db.comp_off_credits.find_one_and_update(
            {"id": c["id"], "org_id": oid, "available_units": {"$gte": take}},
            {
                "$inc": {"available_units": -take, "reserved_units": take},
                "$set": {"updated_at": ts},
            },
            projection=NO_ID,
            return_document=ReturnDocument.AFTER,
        )
        if not upd:
            # Rollback prior partial reservations on contention
            for prev in allocations:
                await db.comp_off_credits.update_one(
                    {"id": prev["credit_id"], "org_id": oid},
                    {"$inc": {"available_units": prev["units"], "reserved_units": -prev["units"]}},
                )
            raise HTTPException(409, "Comp-Off balance changed concurrently; please retry")

        await db.comp_off_credits.update_one(
            {"id": c["id"], "org_id": oid},
            {"$set": {"available_balance": upd["available_units"] * 0.5, "reserved_balance": upd["reserved_units"] * 0.5}},
        )
        allocations.append({"credit_id": c["id"], "units": take, "days": take * 0.5, "expiry_date": c["expiry_date"]})
        tx_id = f"co_tx:reserve:{oid}:{leave_id}:{c['id']}"
        await db.comp_off_transactions.update_one(
            {"id": tx_id},
            {
                "$setOnInsert": {
                    "id": tx_id,
                    "org_id": oid,
                    "user_id": user_id,
                    "credit_id": c["id"],
                    "leave_id": leave_id,
                    "type": "reserve",
                    "units": take,
                    "days": take * 0.5,
                    "created_at": ts,
                }
            },
            upsert=True,
        )
        remaining -= take

    return allocations


async def consume_comp_off_for_leave(oid: str, leave_doc: dict[str, Any]) -> None:
    """Consume reserved Comp-Off credits when a Comp-Off leave reaches final approval (idempotent)."""
    if leave_doc.get("leave_type") != "comp_off" or leave_doc.get("comp_off_settled") == "consumed":
        return
    allocs = leave_doc.get("comp_off_allocations") or []
    ts = now_utc().isoformat()
    for a in allocs:
        take = int(a.get("units") or 0)
        if take <= 0:
            continue
        upd = await db.comp_off_credits.find_one_and_update(
            {"id": a["credit_id"], "org_id": oid, "reserved_units": {"$gte": take}},
            {"$inc": {"reserved_units": -take, "used_units": take}, "$set": {"updated_at": ts}},
            projection=NO_ID,
            return_document=ReturnDocument.AFTER,
        )
        if upd:
            await db.comp_off_credits.update_one(
                {"id": a["credit_id"], "org_id": oid},
                {"$set": {"reserved_balance": upd["reserved_units"] * 0.5, "used_balance": upd["used_units"] * 0.5}},
            )
            tx_id = f"co_tx:consume:{oid}:{leave_doc['id']}:{a['credit_id']}"
            await db.comp_off_transactions.update_one(
                {"id": tx_id},
                {
                    "$setOnInsert": {
                        "id": tx_id,
                        "org_id": oid,
                        "user_id": leave_doc["user_id"],
                        "credit_id": a["credit_id"],
                        "leave_id": leave_doc["id"],
                        "type": "consume",
                        "units": take,
                        "days": take * 0.5,
                        "created_at": ts,
                    }
                },
                upsert=True,
            )
    await db.leaves.update_one({"id": leave_doc["id"], "org_id": oid}, {"$set": {"comp_off_settled": "consumed", "updated_at": ts}})


async def release_comp_off_for_leave(oid: str, leave_doc: dict[str, Any], *, as_of_date: Optional[str] = None) -> None:
    """
    Release reserved Comp-Off credits when a pending leave is rejected or cancelled (idempotent).
    If a credit's expiry_date has already passed while pending, the released units transition
    directly to `expired_units` instead of resurrecting expired balance.
    """
    if leave_doc.get("leave_type") != "comp_off" or leave_doc.get("comp_off_settled") in ("released", "consumed"):
        return
    org = await db.organisations.find_one({"id": oid}, NO_ID) or {}
    today_str = _org_today_str(org.get("attendance_policy"), as_of_date=as_of_date)
    allocs = leave_doc.get("comp_off_allocations") or []
    ts = now_utc().isoformat()

    for a in allocs:
        take = int(a.get("units") or 0)
        if take <= 0:
            continue
        cred = await db.comp_off_credits.find_one({"id": a["credit_id"], "org_id": oid}, NO_ID)
        if not cred:
            continue
        is_past_expiry = str(cred.get("expiry_date") or "") < today_str
        inc_doc = {"reserved_units": -take, "expired_units": take} if is_past_expiry else {"reserved_units": -take, "available_units": take}
        upd = await db.comp_off_credits.find_one_and_update(
            {"id": a["credit_id"], "org_id": oid, "reserved_units": {"$gte": take}},
            {"$inc": inc_doc, "$set": {"updated_at": ts}},
            projection=NO_ID,
            return_document=ReturnDocument.AFTER,
        )
        if upd:
            await db.comp_off_credits.update_one(
                {"id": a["credit_id"], "org_id": oid},
                {
                    "$set": {
                        "reserved_balance": upd["reserved_units"] * 0.5,
                        "available_balance": upd["available_units"] * 0.5,
                        "expired_balance": upd.get("expired_units", 0) * 0.5,
                    }
                },
            )
            tx_type = "release_expired" if is_past_expiry else "release"
            tx_id = f"co_tx:{tx_type}:{oid}:{leave_doc['id']}:{a['credit_id']}"
            await db.comp_off_transactions.update_one(
                {"id": tx_id},
                {
                    "$setOnInsert": {
                        "id": tx_id,
                        "org_id": oid,
                        "user_id": leave_doc["user_id"],
                        "credit_id": a["credit_id"],
                        "leave_id": leave_doc["id"],
                        "type": tx_type,
                        "units": take,
                        "days": take * 0.5,
                        "created_at": ts,
                    }
                },
                upsert=True,
            )
    await db.leaves.update_one({"id": leave_doc["id"], "org_id": oid}, {"$set": {"comp_off_settled": "released", "updated_at": ts}})


async def list_hr_comp_off_dashboard(oid: str, *, status_filter: Optional[str] = "all") -> dict[str, Any]:
    """Organisation-isolated HR Comp-Off dashboard with pending requests, credits, and summary counts."""
    org = await db.organisations.find_one({"id": oid}, NO_ID) or {}
    pol = org.get("attendance_policy") or {}
    today_str = _org_today_str(pol)
    await refresh_expired_comp_off_credits(oid, as_of_date=today_str)

    # Attendance candidates on weekly offs or holidays
    att_rows = await db.attendance.find(
        {"org_id": oid, "$or": [{"is_weekly_off_work": True}, {"is_holiday_work": True}], "punch_out": {"$ne": None}},
        NO_ID,
    ).sort("date", -1).to_list(1000)
    credits = await db.comp_off_credits.find({"org_id": oid}, NO_ID).sort("expiry_date", 1).to_list(1000)
    uids = list({r["user_id"] for r in att_rows} | {c["user_id"] for c in credits})
    users_map = (
        {
            u["id"]: u
            for u in await db.users.find(
                {"org_id": oid, "id": {"$in": uids}},
                {"_id": 0, "id": 1, "name": 1, "employee_code": 1, "department": 1},
            ).to_list(2000)
        }
        if uids
        else {}
    )
    cred_by_att = {c.get("source_attendance_id"): c for c in credits}

    today_d = date.fromisoformat(today_str)
    warn_cutoff = (today_d + timedelta(days=EXPIRY_WARNING_DAYS)).isoformat()

    summary = {
        "comp_off_enabled": bool(pol.get("comp_off_enabled", False)),
        "pending_requests": 0,
        "approved_credits": len(credits),
        "rejected_requests": 0,
        "available_days": round(sum(float(c.get("available_balance") or 0.0) for c in credits), 1),
        "reserved_days": round(sum(float(c.get("reserved_balance") or 0.0) for c in credits), 1),
        "used_days": round(sum(float(c.get("used_balance") or 0.0) for c in credits), 1),
        "expiring_soon_days": round(
            sum(float(c.get("available_balance") or 0.0) for c in credits if float(c.get("available_balance") or 0.0) > 0 and today_str <= str(c.get("expiry_date") or "") <= warn_cutoff),
            1,
        ),
        "expired_days": round(sum(float(c.get("expired_balance") or 0.0) for c in credits), 1),
    }

    items: list[dict[str, Any]] = []
    st_norm = (status_filter or "all").strip().lower()
    for r in att_rows:
        co_st = str(r.get("comp_off_approval_status") or "pending").lower()
        elig = evaluate_comp_off_eligibility(r, pol)
        if co_st == "pending" and not elig["eligible"]:
            continue
        if co_st == "pending":
            summary["pending_requests"] += 1
        elif co_st == "rejected":
            summary["rejected_requests"] += 1

        if st_norm != "all" and co_st != st_norm:
            continue
        u = users_map.get(r["user_id"], {})
        c = cred_by_att.get(r["id"])
        items.append({
            "attendance_id": r["id"],
            "user_id": r["user_id"],
            "employee_name": u.get("name", ""),
            "employee_code": u.get("employee_code", ""),
            "department": u.get("department", ""),
            "date": r.get("date"),
            "work_classification": r.get("attendance_classification") or ("holiday_work" if r.get("is_holiday_work") else "weekly_off_work"),
            "worked_hours": float(r.get("hours") or 0.0),
            "eligible_days": elig["eligible_days"],
            "granted_days": float(r.get("comp_off_granted_days") or 0.0),
            "approval_status": co_st,
            "overtime_approval_status": r.get("overtime_approval_status"),
            "holiday_name": r.get("holiday_name"),
            "hr_remarks": r.get("comp_off_remarks"),
            "expiry_date": c.get("expiry_date") if c else None,
            "decided_by_name": r.get("comp_off_decided_by_name"),
            "decided_at": r.get("comp_off_decided_at"),
        })

    return {"summary": summary, "items": items, "credits": credits}
