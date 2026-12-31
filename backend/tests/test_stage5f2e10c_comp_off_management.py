"""
Stage 5F.2E.10C — Compensatory Leave (Comp-Off), Extra-Work Governance & Stage 10B Safety Remediation Tests.
Runs strictly against isolated disposable localhost MongoDB with synthetic data only.
Covers all 31 mandatory scenarios + Part 1 Stage 10B remediations + synthetic incremental journal recovery.
"""
from __future__ import annotations

import asyncio
from datetime import datetime, timedelta, timezone
import os
import sys
import tempfile
import unittest
from pathlib import Path
from cryptography.fernet import Fernet

BACKEND_DIR = Path(__file__).resolve().parents[1]
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from fastapi import HTTPException  # noqa: E402
from pydantic import ValidationError  # noqa: E402
from core import db  # noqa: E402
from routers.role_dashboards import WorkflowDecisionIn, decide_workflow_leave  # noqa: E402
from routers.stage3_institutional import OrgPolicyIn, update_org_attendance_policy  # noqa: E402
from routers.stage3c_hr_payroll import (  # noqa: E402
    CompOffDecisionIn,
    LeaveApplyV2In,
    OvertimeDecisionIn,
    PayrollRunIn,
    apply_leave_v2,
    approve_payroll_run,
    cancel_pending_leave,
    generate_payroll_run,
    get_comp_off_hr_dashboard,
    get_my_comp_off_summary,
    lock_payroll_run,
    post_comp_off_decision,
    post_overtime_approval_decision,
    preview_payroll_run,
    publish_payroll_run,
    regenerate_payroll_run,
)
from scripts.export_incremental_journal import export_journal, replay_journal  # noqa: E402
from server import cancel_request, ensure_indexes  # noqa: E402
from services.attendance_service import invalidate_org_cache, record_unified_punch  # noqa: E402
from services.comp_off_service import (  # noqa: E402
    decide_comp_off_approval,
    evaluate_comp_off_eligibility,
    get_employee_comp_off_summary,
    refresh_expired_comp_off_credits,
    release_comp_off_for_leave,
)
from services.overtime_service import resolve_overtime_payout_mode  # noqa: E402

IST = timezone(timedelta(hours=5, minutes=30))


class Stage5F2E10CCompOffTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        db.client._io_loop = asyncio.get_running_loop()
        if "prod" in db.name.lower() or "staging" in db.name.lower():
            raise RuntimeError(f"Refusing to run on non-test DB: {db.name}")
        for coll in (
            "organisations", "users", "offices", "geofences", "settings",
            "attendance", "punch_requests", "audit_logs", "holidays",
            "leaves", "shifts", "rosters", "salary_structures", "payroll_runs",
            "payslips", "overtime_approvals", "policy_history",
            "comp_off_credits", "comp_off_transactions",
        ):
            await db[coll].delete_many({})
        await ensure_indexes()

        self.org_a = "org_10c_alpha"
        self.org_b = "org_10c_beta"
        now_iso = datetime.now(timezone.utc).isoformat()
        await db.organisations.insert_many([
            {
                "id": self.org_a,
                "name": "Alpha College",
                "slug": "demo-alpha-10c",
                "is_demo_org": True,
                "joining_code": "ALP10C",
                "status": "active",
                "attendance_config": {"geofence": False, "mobile_punch": True, "web_punch": True},
                "attendance_policy": {
                    "timezone": "Asia/Kolkata",
                    "working_days": ["mon", "tue", "wed", "thu", "fri"],
                    "weekly_holidays": ["sat", "sun"],
                    "saturday_rule": "all_off",
                    "shift_start": "09:30",
                    "shift_end": "18:30",
                    "min_working_hours": 8.0,
                    "half_day_hours": 4.5,
                    "overtime_after_hours": 9.0,
                    "overtime_payout_mode": "approved_only",
                    "overtime_hourly_multiplier": "1.50",
                    "allow_overtime_self_approval": False,
                    "allow_multi_session": True,
                    "weekly_off_work_exempt_penalties": True,
                    "holiday_work_exempt_penalties": True,
                    "comp_off_enabled": True,
                    "comp_off_min_hours_half_day": 4.0,
                    "comp_off_min_hours_full_day": 8.0,
                    "comp_off_expiry_days": 90,
                    "comp_off_requires_hr_approval": True,
                    "weekly_off_compensation_mode": "hr_decision",
                    "holiday_compensation_mode": "hr_decision",
                },
                "created_at": now_iso,
            },
            {
                "id": self.org_b,
                "name": "Beta College",
                "slug": "demo-beta-10c",
                "is_demo_org": True,
                "joining_code": "BET10C",
                "status": "active",
                "attendance_config": {"geofence": False, "mobile_punch": True, "web_punch": True},
                "attendance_policy": {
                    "timezone": "Asia/Kolkata",
                    "working_days": ["mon", "tue", "wed", "thu", "fri"],
                    "weekly_holidays": ["sat", "sun"],
                    "saturday_rule": "all_off",
                    "overtime_after_hours": 9.0,
                    "overtime_payout_mode": "approved_only",
                    "comp_off_enabled": False,
                },
                "created_at": now_iso,
            },
        ])
        invalidate_org_cache(self.org_a)
        invalidate_org_cache(self.org_b)

        self.emp_a = {"id": "emp_a1", "org_id": self.org_a, "name": "Alice", "email": "alice@a.test", "employee_code": "EA01", "department": "CSE", "role": "employee", "active": True}
        self.emp_a2 = {"id": "emp_a2", "org_id": self.org_a, "name": "Bob", "email": "bob@a.test", "employee_code": "EA02", "department": "ECE", "role": "employee", "active": True}
        self.hr_a = {"id": "hr_a1", "org_id": self.org_a, "name": "HR Alpha", "email": "hr@a.test", "employee_code": "HRA1", "department": "Admin", "role": "hr_admin", "active": True}
        self.pri_a = {"id": "pri_a1", "org_id": self.org_a, "name": "Principal Alpha", "email": "pri@a.test", "employee_code": "PRA1", "department": "Admin", "role": "principal", "active": True}
        self.hr_b = {"id": "hr_b1", "org_id": self.org_b, "name": "HR Beta", "email": "hr@b.test", "employee_code": "HRB1", "department": "Admin", "role": "hr_admin", "active": True}
        await db.users.insert_many([self.emp_a, self.emp_a2, self.hr_a, self.pri_a, self.hr_b])

        await db.salary_structures.insert_one({
            "id": "sal_a1",
            "org_id": self.org_a,
            "user_id": "emp_a1",
            "effective_from": "2027-01-01",
            "basic": "24000.00",
            "hra": "12000.00",
            "da": "0.00",
            "special_allowance": "12000.00",
            "other_earnings": "0.00",
            "epf_applicable": False,
            "esi_applicable": False,
            "pt_applicable": False,
            "created_at": now_iso,
        })

    async def _punch_span(self, user: dict, year: int, month: int, day: int, in_hm: tuple[int, int], out_hm: tuple[int, int], key: str) -> dict:
        t_in = datetime(year, month, day, in_hm[0], in_hm[1], tzinfo=IST)
        t_out = datetime(year, month, day, out_hm[0], out_hm[1], tzinfo=IST)
        await record_unified_punch(oid=user["org_id"], user=user, action="in", method="web", source="web", event_time=t_in, request_id=f"in-{key}")
        res = await record_unified_punch(oid=user["org_id"], user=user, action="out", method="web", source="web", event_time=t_out, request_id=f"out-{key}")
        return res["record"]

    # ------------------------------------------------------------------
    # PART 1: Stage 10B Safety Remediations
    # ------------------------------------------------------------------

    async def test_01_effective_dated_overtime_migration_and_auto_override_cap(self):
        # Configure effective-dated overtime mode: legacy auto before 2027-01-10, approved_only from 2027-01-10
        await update_org_attendance_policy(
            OrgPolicyIn(
                overtime_payout_mode="approved_only",
                overtime_policy_effective_from="2027-01-10",
                legacy_overtime_payout_mode="auto",
                confirm_overtime_policy_change=True,
            ),
            user=self.hr_a,
        )
        org = await db.organisations.find_one({"id": self.org_a}, {"_id": 0})
        pol = org["attendance_policy"]
        self.assertEqual(resolve_overtime_payout_mode(pol, target_date="2027-01-05"), "auto")
        self.assertEqual(resolve_overtime_payout_mode(pol, target_date="2027-01-10"), "approved_only")
        self.assertIsNotNone(pol.get("overtime_policy_confirmed_at"))

        # Switch to auto mode and verify manual override cannot exceed eligible recorded OT
        await update_org_attendance_policy(OrgPolicyIn(overtime_payout_mode="auto"), user=self.hr_a)
        # 11h worked -> 2h OT (threshold 9h)
        await self._punch_span(self.emp_a, 2027, 1, 4, (9, 0), (20, 0), "ot-auto-cap")
        with self.assertRaises(HTTPException) as ctx:
            await generate_payroll_run(
                PayrollRunIn(month="2027-01", overtime_overrides={"emp_a1": 5.0}),
                user=self.hr_a,
            )
        self.assertEqual(ctx.exception.status_code, 400)
        self.assertIn("exceed", str(ctx.exception.detail).lower())

        # Override <= 2.0h succeeds
        gen = await generate_payroll_run(
            PayrollRunIn(month="2027-01", overtime_overrides={"emp_a1": 1.5}),
            user=self.hr_a,
        )
        self.assertEqual(gen["status"], "draft")
        slip = await db.payslips.find_one({"run_id": gen["id"], "user_id": "emp_a1"}, {"_id": 0})
        self.assertIsNotNone(slip)
        self.assertEqual(slip["payable_overtime_hours"], 1.5)

    # ------------------------------------------------------------------
    # PART 2 & 3: Policy defaults, validation, and extra-work eligibility
    # ------------------------------------------------------------------

    async def test_02_comp_off_policy_disabled_by_default_and_validation(self):
        # Org B has comp_off_enabled=False
        rec_b = await self._punch_span(self.hr_b, 2027, 1, 2, (9, 0), (18, 0), "orgb-sat")
        org_b = await db.organisations.find_one({"id": self.org_b}, {"_id": 0})
        elig = evaluate_comp_off_eligibility(rec_b, org_b["attendance_policy"])
        self.assertFalse(elig["eligible"])
        self.assertEqual(elig["reason"], "comp_off_disabled")

        # Invalid thresholds rejected
        with self.assertRaises(HTTPException) as ctx:
            await update_org_attendance_policy(
                OrgPolicyIn(comp_off_min_hours_half_day=8.0, comp_off_min_hours_full_day=6.0),
                user=self.hr_a,
            )
        self.assertEqual(ctx.exception.status_code, 400)

        with self.assertRaises((HTTPException, ValidationError)):
            await update_org_attendance_policy(OrgPolicyIn(comp_off_expiry_days=3), user=self.hr_a)

    async def test_03_weekly_off_holiday_overlap_and_exclusions(self):
        # 2027-01-02 is Saturday (weekly off). 3h -> below minimum (<4h)
        r_short = await self._punch_span(self.emp_a, 2027, 1, 2, (9, 0), (12, 0), "sat-3h")
        pol = (await db.organisations.find_one({"id": self.org_a}, {"_id": 0}))["attendance_policy"]
        e_short = evaluate_comp_off_eligibility(r_short, pol)
        self.assertFalse(e_short["eligible"])
        self.assertEqual(e_short["reason"], "below_minimum_hours")

        # 2027-01-03 is Sunday (weekly off). 5h -> half day (0.5d)
        r_half = await self._punch_span(self.emp_a, 2027, 1, 3, (9, 0), (14, 0), "sun-5h")
        e_half = evaluate_comp_off_eligibility(r_half, pol)
        self.assertTrue(e_half["eligible"])
        self.assertEqual(e_half["eligible_days"], 0.5)

        # 2027-01-09 is Saturday (weekly off) AND a Public Holiday -> deterministic holiday precedence, max 1.0d (no double credit)
        await db.holidays.insert_one({
            "id": "hol_jan9",
            "org_id": self.org_a,
            "date": "2027-01-09",
            "name": "Founders Day",
        })
        invalidate_org_cache(self.org_a)
        r_ov = await self._punch_span(self.emp_a, 2027, 1, 9, (9, 0), (18, 0), "ov-9h")
        e_ov = evaluate_comp_off_eligibility(r_ov, pol)
        self.assertTrue(e_ov["eligible"])
        self.assertEqual(e_ov["eligible_days"], 1.0)
        self.assertEqual(e_ov["compensation_basis"], "holiday_only")

        # Incomplete punch (no punch_out) -> excluded
        await record_unified_punch(oid=self.emp_a["org_id"], user=self.emp_a, action="in", method="web", source="web", event_time=datetime(2027, 1, 10, 9, 0, tzinfo=IST), request_id="in-inc")
        r_inc = await db.attendance.find_one({"org_id": self.org_a, "user_id": "emp_a1", "date": "2027-01-10"}, {"_id": 0})
        e_inc = evaluate_comp_off_eligibility(r_inc, pol)
        self.assertFalse(e_inc["eligible"])
        self.assertEqual(e_inc["reason"], "incomplete_attendance")

        # Unresolved HR review flag -> excluded
        r_flag = dict(r_ov, hr_review_required=True)
        e_flag = evaluate_comp_off_eligibility(r_flag, pol)
        self.assertFalse(e_flag["eligible"])
        self.assertEqual(e_flag["reason"], "unresolved_attendance_review")

        # Explicit working-day roster override -> excluded
        r_wdo = dict(r_ov, has_working_day_override=True)
        e_wdo = evaluate_comp_off_eligibility(r_wdo, pol)
        self.assertFalse(e_wdo["eligible"])
        self.assertEqual(e_wdo["reason"], "working_day_roster_override")

    # ------------------------------------------------------------------
    # PART 4 & 5: HR Approvals, Concurrency, Self-Approval, Org Isolation
    # ------------------------------------------------------------------

    async def test_04_hr_approvals_concurrency_rbac_and_isolation(self):
        # Saturday 9h -> eligible for 1.0d
        rec = await self._punch_span(self.emp_a, 2027, 1, 2, (9, 0), (18, 0), "sat-full")
        # HR self-work -> self-approval blocked
        hr_rec = await self._punch_span(self.hr_a, 2027, 1, 2, (9, 0), (18, 0), "hr-sat-self")

        with self.assertRaises(HTTPException) as ctx_self:
            await post_comp_off_decision(
                hr_rec["id"],
                CompOffDecisionIn(action="approve_full", remarks="self"),
                user=self.hr_a,
            )
        self.assertEqual(ctx_self.exception.status_code, 403)

        # Cross-org HR B cannot approve Org A attendance
        with self.assertRaises(HTTPException) as ctx_org:
            await post_comp_off_decision(
                rec["id"],
                CompOffDecisionIn(action="approve_full", remarks="cross org"),
                user=self.hr_b,
            )
        self.assertEqual(ctx_org.exception.status_code, 404)

        # Reject requires remarks >= 3 chars
        with self.assertRaises(HTTPException) as ctx_rem:
            await post_comp_off_decision(
                rec["id"],
                CompOffDecisionIn(action="reject", remarks="no"),
                user=self.hr_a,
            )
        self.assertEqual(ctx_rem.exception.status_code, 400)

        # Concurrent duplicate approvals: exactly 1 succeeds, second returns 409, only 1 credit exists
        results = await asyncio.gather(
            decide_comp_off_approval(self.org_a, rec["id"], action="approve_full", remarks="OK1", actor=self.hr_a),
            decide_comp_off_approval(self.org_a, rec["id"], action="approve_full", remarks="OK2", actor=self.hr_a),
            return_exceptions=True,
        )
        successes = [r for r in results if isinstance(r, dict)]
        errors = [r for r in results if isinstance(r, HTTPException)]
        self.assertEqual(len(successes), 1)
        self.assertEqual(len(errors), 1)
        self.assertEqual(errors[0].status_code, 409)

        creds = await db.comp_off_credits.find({"org_id": self.org_a, "source_attendance_id": rec["id"]}, {"_id": 0}).to_list(10)
        self.assertEqual(len(creds), 1)
        self.assertEqual(creds[0]["credit_amount"], 1.0)
        self.assertEqual(creds[0]["available_balance"], 1.0)

        # Half-day work (5h) cannot be approved for full day
        rec_half = await self._punch_span(self.emp_a, 2027, 1, 3, (9, 0), (14, 0), "sun-half-cap")
        with self.assertRaises(HTTPException) as ctx_cap:
            await post_comp_off_decision(
                rec_half["id"],
                CompOffDecisionIn(action="approve_full", remarks="too much"),
                user=self.hr_a,
            )
        self.assertEqual(ctx_cap.exception.status_code, 400)

        # Approve half day succeeds
        res_half = await post_comp_off_decision(
            rec_half["id"],
            CompOffDecisionIn(action="approve_half", remarks="Approved half"),
            user=self.hr_a,
        )
        self.assertEqual(res_half["granted_days"], 0.5)

        # Reject a third record cleanly -> zero credit
        rec_rej = await self._punch_span(self.emp_a, 2027, 1, 9, (9, 0), (18, 0), "sat-rej")
        res_rej = await post_comp_off_decision(
            rec_rej["id"],
            CompOffDecisionIn(action="reject", remarks="Unscheduled visit"),
            user=self.hr_a,
        )
        self.assertEqual(res_rej["approval_status"], "rejected")
        self.assertEqual(await db.comp_off_credits.count_documents({"source_attendance_id": rec_rej["id"]}), 0)

        # Dashboard returns accurate summary
        dash = await get_comp_off_hr_dashboard(status="all", user=self.hr_a)
        self.assertEqual(dash["summary"]["approved_credits"], 2)
        self.assertEqual(dash["summary"]["rejected_requests"], 1)
        self.assertEqual(dash["summary"]["available_days"], 1.5)

    # ------------------------------------------------------------------
    # PART 6 & 7: FEFO Reserve/Consume/Release, Concurrency & Expiry Rules
    # ------------------------------------------------------------------

    async def test_05_fefo_leave_lifecycle_concurrency_and_expiry(self):
        # Create two credits: Credit 1 (0.5d, expires earlier) and Credit 2 (1.0d, expires later)
        r1 = await self._punch_span(self.emp_a, 2027, 1, 2, (9, 0), (14, 0), "fefo-1")
        r2 = await self._punch_span(self.emp_a, 2027, 1, 9, (9, 0), (18, 0), "fefo-2")
        c1_res = await post_comp_off_decision(r1["id"], CompOffDecisionIn(action="approve_half", remarks="ok"), user=self.hr_a)
        c2_res = await post_comp_off_decision(r2["id"], CompOffDecisionIn(action="approve_full", remarks="ok"), user=self.hr_a)
        c1_id = c1_res["credit"]["id"]
        c2_id = c2_res["credit"]["id"]

        # Apply for 1.0 day Comp-Off leave (2027-01-12 Tuesday) -> should reserve 0.5d from C1 + 0.5d from C2 (FEFO)
        lv1 = await apply_leave_v2(
            LeaveApplyV2In(leave_type="comp_off", from_date="2027-01-12", to_date="2027-01-12", reason="Rest day"),
            user=self.emp_a,
        )
        lv1_doc = await db.leaves.find_one({"id": lv1["id"]}, {"_id": 0})
        alloc_ids = [a["credit_id"] for a in lv1_doc["comp_off_allocations"]]
        self.assertEqual(alloc_ids, [c1_id, c2_id])

        # Remaining available is now 0.5d; trying to apply for 1.0d full day fails
        with self.assertRaises(HTTPException) as ctx_ins:
            await apply_leave_v2(
                LeaveApplyV2In(leave_type="comp_off", from_date="2027-01-13", to_date="2027-01-13", reason="Too much"),
                user=self.emp_a,
            )
        self.assertEqual(ctx_ins.exception.status_code, 400)

        # Concurrent competing 0.5d requests on the last 0.5d -> only 1 succeeds
        conc = await asyncio.gather(
            apply_leave_v2(
                LeaveApplyV2In(leave_type="comp_off", from_date="2027-01-14", to_date="2027-01-14", half_day=True, reason="Half A"),
                user=self.emp_a,
            ),
            apply_leave_v2(
                LeaveApplyV2In(leave_type="comp_off", from_date="2027-01-15", to_date="2027-01-15", half_day=True, reason="Half B"),
                user=self.emp_a,
            ),
            return_exceptions=True,
        )
        ok_lv = [x for x in conc if isinstance(x, dict)]
        err_lv = [x for x in conc if isinstance(x, HTTPException)]
        self.assertEqual(len(ok_lv), 1)
        self.assertEqual(len(err_lv), 1)

        # Cancel the 0.5d leave via /requests/leave/{id}/cancel -> releases 0.5d back to available
        await cancel_request("leave", ok_lv[0]["id"], user=self.emp_a)
        sum_after_cancel = await get_my_comp_off_summary(user=self.emp_a)
        self.assertEqual(sum_after_cancel["available_days"], 0.5)
        self.assertEqual(sum_after_cancel["reserved_days"], 1.0)

        # Approve lv1 through workflow stages -> final approval consumes the 1.0d reserved
        for _ in range(4):
            cur_lv = await db.leaves.find_one({"id": lv1["id"]}, {"_id": 0})
            if cur_lv["status"] == "approved":
                break
            approver = self.pri_a if cur_lv.get("current_stage") == "principal" else self.hr_a
            await decide_workflow_leave(lv1["id"], WorkflowDecisionIn(action="approve", remarks="Enjoy"), user=approver)
        sum_after_appr = await get_my_comp_off_summary(user=self.emp_a)
        self.assertEqual(sum_after_appr["used_days"], 1.0)
        self.assertEqual(sum_after_appr["reserved_days"], 0.0)
        self.assertEqual(sum_after_appr["available_days"], 0.5)

        # Test 7-day expiring warning & reserved-credit expiry during pending leave
        # Set C2 expiry_date to 2027-02-05
        await db.comp_off_credits.update_one({"id": c2_id}, {"$set": {"expiry_date": "2027-02-05"}})
        sum_warn = await get_employee_comp_off_summary(self.org_a, "emp_a1", as_of_date="2027-02-01")
        self.assertEqual(sum_warn["expiring_soon_days"], 0.5)

        # Reserve the remaining 0.5d for a date before expiry (2027-02-04 <= 2027-02-05), then pass expiry date while pending
        lv_pend = await apply_leave_v2(
            LeaveApplyV2In(leave_type="comp_off", from_date="2027-02-04", to_date="2027-02-04", half_day=True, reason="Before exp"),
            user=self.emp_a,
        )
        # Running expiry sweep on 2027-02-06 does NOT expire reserved units while leave is still pending
        await refresh_expired_comp_off_credits(self.org_a, "emp_a1", as_of_date="2027-02-06")
        c2_mid = await db.comp_off_credits.find_one({"id": c2_id}, {"_id": 0})
        self.assertEqual(c2_mid["reserved_units"], 1)
        self.assertEqual(c2_mid["expired_units"], 0)

        # Rejecting/releasing the pending leave AFTER expiry transitions the released unit directly to expired
        lv_pend_doc = await db.leaves.find_one({"id": lv_pend["id"]}, {"_id": 0})
        await release_comp_off_for_leave(self.org_a, lv_pend_doc, as_of_date="2027-02-06")
        c2_end = await db.comp_off_credits.find_one({"id": c2_id}, {"_id": 0})
        self.assertEqual(c2_end["available_units"], 0)
        self.assertEqual(c2_end["reserved_units"], 0)
        self.assertEqual(c2_end["expired_units"], 1)

        # Also test cancel_pending_leave endpoint on a fresh credit
        r3 = await self._punch_span(self.emp_a, 2027, 1, 16, (9, 0), (14, 0), "cancel-v2")
        await post_comp_off_decision(r3["id"], CompOffDecisionIn(action="approve_half", remarks="ok"), user=self.hr_a)
        lv_c = await apply_leave_v2(
            LeaveApplyV2In(leave_type="comp_off", from_date="2027-01-20", to_date="2027-01-20", half_day=True, reason="Cancel me"),
            user=self.emp_a,
        )
        await cancel_pending_leave(lv_c["id"], user=self.emp_a)
        sum_c = await get_my_comp_off_summary(user=self.emp_a)
        self.assertEqual(sum_c["available_days"], 0.5)

    # ------------------------------------------------------------------
    # PART 8: Overtime vs Comp-Off Conflict Guard & Payroll Immutability
    # ------------------------------------------------------------------

    async def test_06_overtime_comp_off_conflict_and_payroll_protection(self):
        # Record 11h on Saturday 2027-01-02 (2h OT + eligible for 1.0d Comp-Off)
        rec1 = await self._punch_span(self.emp_a, 2027, 1, 2, (9, 0), (20, 0), "conflict-1")
        # Approve Comp-Off first -> Overtime approval must be blocked (409)
        await post_comp_off_decision(rec1["id"], CompOffDecisionIn(action="approve_full", remarks="Comp off granted"), user=self.hr_a)
        with self.assertRaises(HTTPException) as ctx_ot:
            await post_overtime_approval_decision(
                rec1["id"],
                OvertimeDecisionIn(action="approve", remarks="Double pay?"),
                user=self.hr_a,
            )
        self.assertEqual(ctx_ot.exception.status_code, 409)

        # Record 11h on Sunday 2027-01-03 -> Approve Overtime first -> Comp-Off approval must be blocked (409)
        rec2 = await self._punch_span(self.emp_a, 2027, 1, 3, (9, 0), (20, 0), "conflict-2")
        await post_overtime_approval_decision(
            rec2["id"],
            OvertimeDecisionIn(action="approve", remarks="OT paid"),
            user=self.hr_a,
        )
        with self.assertRaises(HTTPException) as ctx_co:
            await post_comp_off_decision(
                rec2["id"],
                CompOffDecisionIn(action="approve_full", remarks="Double comp?"),
                user=self.hr_a,
            )
        self.assertEqual(ctx_co.exception.status_code, 409)

        # Generate draft payroll for 2027-01, then approve a new Comp-Off -> draft marked stale_draft=True
        rec3 = await self._punch_span(self.emp_a, 2027, 1, 9, (9, 0), (18, 0), "stale-draft")
        gen = await generate_payroll_run(PayrollRunIn(month="2027-01"), user=self.hr_a)
        self.assertFalse(gen.get("stale_draft", False))
        await post_comp_off_decision(rec3["id"], CompOffDecisionIn(action="approve_full", remarks="Triggers stale"), user=self.hr_a)
        run_after = await db.payroll_runs.find_one({"id": gen["id"]}, {"_id": 0})
        self.assertTrue(run_after.get("stale_draft"))

        # Regenerating the stale draft clears stale_draft; then approve, lock, and publish payroll
        await regenerate_payroll_run(gen["id"], user=self.hr_a)
        run_regen = await db.payroll_runs.find_one({"id": gen["id"]}, {"_id": 0})
        self.assertFalse(run_regen.get("stale_draft", False))
        await approve_payroll_run(gen["id"], user=self.hr_a)
        await lock_payroll_run(gen["id"], user=self.hr_a)
        await publish_payroll_run(
            gen["id"],
            demo_mode=True,
            acknowledge_hr_review=False,
            acknowledge_reason=None,
            user=self.hr_a,
        )
        pub_before = await db.payroll_runs.find_one({"id": gen["id"]}, {"_id": 0})

        rec4 = await self._punch_span(self.emp_a, 2027, 1, 10, (9, 0), (18, 0), "after-pub")
        await post_comp_off_decision(rec4["id"], CompOffDecisionIn(action="approve_full", remarks="Post pub"), user=self.hr_a)
        pub_after = await db.payroll_runs.find_one({"id": gen["id"]}, {"_id": 0})
        self.assertEqual(pub_before["status"], "published")
        self.assertEqual(pub_before["total_net"], pub_after["total_net"])
        self.assertEqual(pub_before["published_at"], pub_after["published_at"])

        # Preview payroll still works cleanly
        prev = await preview_payroll_run(PayrollRunIn(month="2027-01"), user=self.hr_a)
        self.assertEqual(prev["month"], "2027-01")

    # ------------------------------------------------------------------
    # PART 9: Incremental Journal Export & Idempotent Replay Verification
    # ------------------------------------------------------------------

    async def test_07_incremental_journal_recovery_for_comp_off_ot_and_payroll(self):
        # Create rich state: approved credit, consumed leave, pending reserved leave, rejected Comp-Off, OT approval, payroll run
        r_ok = await self._punch_span(self.emp_a, 2027, 1, 2, (9, 0), (18, 0), "j-ok")
        r_rej = await self._punch_span(self.emp_a, 2027, 1, 3, (9, 0), (18, 0), "j-rej")
        r_ot = await self._punch_span(self.emp_a, 2027, 1, 4, (9, 0), (20, 0), "j-ot")

        await post_comp_off_decision(r_ok["id"], CompOffDecisionIn(action="approve_full", remarks="Journal credit"), user=self.hr_a)
        await post_comp_off_decision(r_rej["id"], CompOffDecisionIn(action="reject", remarks="Journal reject"), user=self.hr_a)
        await post_overtime_approval_decision(r_ot["id"], OvertimeDecisionIn(action="approve", remarks="Journal OT"), user=self.hr_a)
        lv = await apply_leave_v2(
            LeaveApplyV2In(leave_type="comp_off", from_date="2027-01-12", to_date="2027-01-12", half_day=True, reason="Journal reserve"),
            user=self.emp_a,
        )
        await generate_payroll_run(PayrollRunIn(month="2027-01"), user=self.hr_a)

        with tempfile.TemporaryDirectory() as tmpdir:
            tmp_path = Path(tmpdir)
            prev_key = os.environ.get("BACKUP_ENCRYPTION_KEY")
            os.environ["BACKUP_ENCRYPTION_KEY"] = Fernet.generate_key().decode("ascii")
            try:
                mongo_url = os.environ.get("MONGO_URL", "mongodb://127.0.0.1:27017")
                db_name = db.name
                since = (datetime.now(timezone.utc) - timedelta(hours=1)).isoformat()
                until = (datetime.now(timezone.utc) + timedelta(minutes=5)).isoformat()
                res_exp = export_journal(mongo_url, db_name, since, tmp_path, until_iso=until)
                manifest = res_exp["manifest"] if "manifest" in res_exp else res_exp
                counts = manifest["counts"]
                self.assertGreaterEqual(counts["overtime_approvals"], 1)
                self.assertGreaterEqual(counts["comp_off_credits"], 1)
                self.assertGreaterEqual(counts["comp_off_transactions"], 2)
                self.assertGreaterEqual(counts["leaves"], 1)
                self.assertGreaterEqual(counts["payroll_runs"], 1)

                # Replay into an isolated recovery DB TWICE to verify clean DR recovery & idempotency
                rec_db_name = f"{db_name}_recovery"
                rec_db = db.client[rec_db_name]
                for coll in ("overtime_approvals", "comp_off_credits", "comp_off_transactions", "leaves", "payroll_runs"):
                    await rec_db[coll].delete_many({})

                journal_file = Path(res_exp.get("journal_path") or (tmp_path / manifest["journal_filename"]))
                manifest_file = Path(res_exp.get("manifest_path") or (tmp_path / (manifest["journal_filename"].replace(".enc", ".manifest.json"))))
                rep1 = replay_journal(mongo_url, rec_db_name, journal_file, manifest_path=manifest_file if manifest_file.exists() else None)
                rep2 = replay_journal(mongo_url, rec_db_name, journal_file, manifest_path=manifest_file if manifest_file.exists() else None)

                app1 = rep1.get("applied", rep1)
                app2 = rep2.get("applied", rep2)
                self.assertGreaterEqual(app1.get("comp_off_credits_upserted", 0), 1)
                self.assertEqual(await rec_db.comp_off_credits.count_documents({"org_id": self.org_a}), 1)
                self.assertEqual(await rec_db.overtime_approvals.count_documents({"org_id": self.org_a}), 1)
                self.assertEqual(await rec_db.leaves.count_documents({"id": lv["id"]}), 1)
                self.assertEqual(await rec_db.payroll_runs.count_documents({"org_id": self.org_a, "month": "2027-01"}), 1)
                self.assertEqual(app2.get("comp_off_credits_upserted", 0), app1.get("comp_off_credits_upserted", 0))
                await db.client.drop_database(rec_db_name)
            finally:
                if prev_key is None:
                    os.environ.pop("BACKUP_ENCRYPTION_KEY", None)
                else:
                    os.environ["BACKUP_ENCRYPTION_KEY"] = prev_key


if __name__ == "__main__":
    unittest.main()
