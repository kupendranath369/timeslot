"""
Stage 5F.2E.10B — Overtime Approval & Payroll Governance Comprehensive Regression Tests.
Runs strictly against isolated disposable localhost MongoDB with synthetic data only.
"""
from __future__ import annotations

import asyncio
from datetime import datetime, timedelta, timezone
from decimal import Decimal
import sys
import unittest
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parents[1]
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from fastapi import HTTPException  # noqa: E402
from core import db  # noqa: E402
from routers.stage3_institutional import OrgPolicyIn, update_org_attendance_policy  # noqa: E402
from routers.stage3c_hr_payroll import (  # noqa: E402
    OvertimeDecisionIn,
    PayrollRunIn,
    approve_payroll_run,
    generate_payroll_run,
    lock_payroll_run,
    post_overtime_approval_decision,
    preview_payroll_run,
    publish_payroll_run,
    regenerate_payroll_run,
)
from server import ensure_indexes  # noqa: E402
from services.attendance_service import invalidate_org_cache, record_unified_punch  # noqa: E402
from services.overtime_service import decide_overtime_approval, list_overtime_approvals  # noqa: E402

IST = timezone(timedelta(hours=5, minutes=30))


class Stage5F2E10BOvertimePayrollGovernanceTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        db.client._io_loop = asyncio.get_running_loop()
        if "prod" in db.name.lower() or "staging" in db.name.lower():
            raise RuntimeError(f"Refusing to run on non-test DB: {db.name}")
        for coll in (
            "organisations", "users", "offices", "geofences", "settings",
            "attendance", "punch_requests", "audit_logs", "holidays",
            "leaves", "shifts", "rosters", "salary_structures", "payroll_runs",
            "payslips", "overtime_approvals", "policy_history",
        ):
            await db[coll].delete_many({})
        await ensure_indexes()

        self.org_a = "org_10b_alpha"
        self.org_b = "org_10b_beta"
        now_iso = datetime.now(timezone.utc).isoformat()
        await db.organisations.insert_many([
            {
                "id": self.org_a,
                "name": "Alpha College",
                "slug": "demo-alpha-10b",
                "is_demo_org": True,
                "joining_code": "ALP10B",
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
                },
                "created_at": now_iso,
            },
            {
                "id": self.org_b,
                "name": "Beta College",
                "slug": "demo-beta-10b",
                "is_demo_org": True,
                "joining_code": "BET10B",
                "status": "active",
                "attendance_config": {"geofence": False, "mobile_punch": True, "web_punch": True},
                "attendance_policy": {
                    "timezone": "Asia/Kolkata",
                    "overtime_after_hours": 9.0,
                    "overtime_payout_mode": "disabled",
                },
                "created_at": now_iso,
            },
        ])
        invalidate_org_cache(self.org_a)
        invalidate_org_cache(self.org_b)

        self.emp_a = {"id": "emp_a1", "org_id": self.org_a, "name": "Alice", "email": "alice@a.test", "employee_code": "EA01", "department": "CSE", "role": "employee", "active": True}
        self.hr_a = {"id": "hr_a1", "org_id": self.org_a, "name": "HR Alpha", "email": "hr@a.test", "employee_code": "HRA1", "department": "Admin", "role": "hr_admin", "active": True}
        self.hr_b = {"id": "hr_b1", "org_id": self.org_b, "name": "HR Beta", "email": "hr@b.test", "employee_code": "HRB1", "department": "Admin", "role": "hr_admin", "active": True}
        await db.users.insert_many([self.emp_a, self.hr_a, self.hr_b])

        await db.salary_structures.insert_many([
            {
                "id": "sal_a1", "org_id": self.org_a, "user_id": "emp_a1", "effective_from": "2027-01-01",
                "basic": "24000.00", "hra": "12000.00", "da": "0.00", "special_allowance": "12000.00",
                "other_earnings": "0.00", "epf_applicable": False, "esi_applicable": False, "pt_applicable": False,
            },
            {
                "id": "sal_hr_a1", "org_id": self.org_a, "user_id": "hr_a1", "effective_from": "2027-01-01",
                "basic": "25000.00", "hra": "12500.00", "da": "0.00", "special_allowance": "12500.00",
                "other_earnings": "0.00", "epf_applicable": False, "esi_applicable": False, "pt_applicable": False,
            },
        ])
        await db.holidays.insert_many([
            {"id": "h_rep", "org_id": self.org_a, "name": "Republic Day", "date": "2027-01-26"},
            {"id": "h_sat", "org_id": self.org_a, "name": "Founder's Day", "date": "2027-01-09"},
        ])

    async def _punch_day(self, user: dict, day: int, in_h: int, out_h: int, req_prefix: str, next_day_out: bool = False):
        t_in = datetime(2027, 1, day, in_h, 0, tzinfo=IST)
        t_out = datetime(2027, 1, day + (1 if next_day_out else 0), out_h, 0, tzinfo=IST)
        await record_unified_punch(oid=user["org_id"], user=user, action="in", method="web", source="web", event_time=t_in, request_id=f"{req_prefix}_in")
        res = await record_unified_punch(oid=user["org_id"], user=user, action="out", method="web", source="web", event_time=t_out, request_id=f"{req_prefix}_out")
        return res["record"]

    async def test_01_11h_work_pending_excluded_then_full_partial_reject_and_multiplier(self):
        """11h worked vs 9h threshold = 2h recorded; pending excluded from approved_only pay; full/partial/reject & multiplier."""
        rec1 = await self._punch_day(self.emp_a, 5, 8, 19, "d5")  # 11h -> 2h recorded OT
        self.assertEqual(rec1["overtime_hours"], 2.0)
        self.assertEqual(rec1["overtime_approval_status"], "pending")

        # Payroll preview excludes pending overtime in approved_only mode & warns HR
        prev_pending = await preview_payroll_run(PayrollRunIn(month="2027-01"), self.hr_a)
        slip_p = next(s for s in prev_pending["slips"] if s["user_id"] == "emp_a1")
        self.assertEqual(slip_p["recorded_overtime_hours"], 2.0)
        self.assertEqual(slip_p["pending_overtime_hours"], 2.0)
        self.assertEqual(slip_p["payable_overtime_hours"], 0.0)
        self.assertEqual(Decimal(slip_p["earnings"]["overtime_pay"]), Decimal("0.00"))
        self.assertEqual(prev_pending["pending_overtime_total"], 1)

        # Manual override above approved hours is BLOCKED under approved_only!
        with self.assertRaises(HTTPException) as ctx_ov:
            await preview_payroll_run(PayrollRunIn(month="2027-01", overtime_overrides={"emp_a1": 2.0}), self.hr_a)
        self.assertEqual(ctx_ov.exception.status_code, 400)

        # Partial approval (1.25h of 2.0h)
        dec_part = await post_overtime_approval_decision(
            rec1["id"],
            OvertimeDecisionIn(action="partial", approved_hours=1.25, remarks="Approved 1.25h lab prep"),
            self.hr_a,
        )
        self.assertEqual(dec_part["approval_status"], "partially_approved")
        self.assertEqual(dec_part["approved_hours"], 1.25)

        # Second day 11h -> Full approval (2.0h)
        rec2 = await self._punch_day(self.emp_a, 6, 8, 19, "d6")
        dec_full = await post_overtime_approval_decision(rec2["id"], OvertimeDecisionIn(action="approve", remarks="Exam duty"), self.hr_a)
        self.assertEqual(dec_full["approval_status"], "approved")
        self.assertEqual(dec_full["approved_hours"], 2.0)

        # Third day 11h -> Rejected with reason
        rec3 = await self._punch_day(self.emp_a, 7, 8, 19, "d7")
        dec_rej = await post_overtime_approval_decision(rec3["id"], OvertimeDecisionIn(action="reject", remarks="Unscheduled stay"), self.hr_a)
        self.assertEqual(dec_rej["approval_status"], "rejected")
        self.assertEqual(dec_rej["approved_hours"], 0.0)

        # Configurable multiplier 2.00x
        await update_org_attendance_policy(OrgPolicyIn(overtime_hourly_multiplier="2.00"), self.hr_a)
        prev_after = await preview_payroll_run(PayrollRunIn(month="2027-01"), self.hr_a)
        slip_a = next(s for s in prev_after["slips"] if s["user_id"] == "emp_a1")
        self.assertEqual(slip_a["recorded_overtime_hours"], 6.0)
        self.assertEqual(slip_a["approved_overtime_hours"], 3.25)
        self.assertEqual(slip_a["rejected_overtime_hours"], 2.75)
        self.assertEqual(slip_a["payable_overtime_hours"], 3.25)
        # Monthly gross 48000 / 30 / 8 = 200/hr * 2.00x * 3.25h = 1300.00
        self.assertEqual(Decimal(slip_a["earnings"]["overtime_pay"]), Decimal("1300.00"))

    async def test_02_track_only_and_auto_modes(self):
        """Track Only mode yields 0 payable & blocks non-zero override; Automatic Payment mode pays eligible recorded OT."""
        await self._punch_day(self.emp_a, 5, 8, 19, "m5")  # 2h OT

        # Switch to disabled (Track Only)
        await update_org_attendance_policy(OrgPolicyIn(overtime_payout_mode="disabled"), self.hr_a)
        prev_dis = await preview_payroll_run(PayrollRunIn(month="2027-01"), self.hr_a)
        slip_dis = next(s for s in prev_dis["slips"] if s["user_id"] == "emp_a1")
        self.assertEqual(slip_dis["recorded_overtime_hours"], 2.0)
        self.assertEqual(slip_dis["payable_overtime_hours"], 0.0)
        self.assertEqual(Decimal(slip_dis["earnings"]["overtime_pay"]), Decimal("0.00"))
        with self.assertRaises(HTTPException) as ctx_dis:
            await preview_payroll_run(PayrollRunIn(month="2027-01", overtime_overrides={"emp_a1": 1.0}), self.hr_a)
        self.assertEqual(ctx_dis.exception.status_code, 400)

        # Switch to auto (Automatic Payment)
        await update_org_attendance_policy(OrgPolicyIn(overtime_payout_mode="auto"), self.hr_a)
        prev_auto = await preview_payroll_run(PayrollRunIn(month="2027-01"), self.hr_a)
        slip_auto = next(s for s in prev_auto["slips"] if s["user_id"] == "emp_a1")
        self.assertEqual(slip_auto["payable_overtime_hours"], 2.0)
        self.assertGreater(Decimal(slip_auto["earnings"]["overtime_pay"]), Decimal("0.00"))

    async def test_03_duplicate_concurrent_self_approval_and_cross_org_security(self):
        """Prevent duplicate approval, concurrent race, self-approval, exceeding recorded hours, and cross-org access."""
        rec = await self._punch_day(self.emp_a, 5, 8, 19, "sec5")

        # Cross-org HR B cannot see or decide Org A's overtime
        q_b = await list_overtime_approvals(self.org_b)
        self.assertEqual(len(q_b["items"]), 0)
        with self.assertRaises(HTTPException) as ctx_xorg:
            await decide_overtime_approval(self.org_b, rec["id"], action="approve", approved_hours=None, remarks="cross", actor=self.hr_b)
        self.assertEqual(ctx_xorg.exception.status_code, 404)

        # Self-approval blocked (HR A punches own overtime)
        hr_rec = await self._punch_day(self.hr_a, 5, 8, 19, "hrself")
        with self.assertRaises(HTTPException) as ctx_self:
            await decide_overtime_approval(self.org_a, hr_rec["id"], action="approve", approved_hours=None, remarks="self", actor=self.hr_a)
        self.assertEqual(ctx_self.exception.status_code, 403)

        # Exceeding recorded hours blocked
        with self.assertRaises(HTTPException) as ctx_over:
            await decide_overtime_approval(self.org_a, rec["id"], action="approve", approved_hours=5.0, remarks="too much", actor=self.hr_a)
        self.assertEqual(ctx_over.exception.status_code, 400)

        # Concurrent approval race: exactly 1 succeeds, 1 gets HTTP 409
        r_a, r_b = await asyncio.gather(
            decide_overtime_approval(self.org_a, rec["id"], action="approve", approved_hours=None, remarks="ok1", actor=self.hr_a),
            decide_overtime_approval(self.org_a, rec["id"], action="approve", approved_hours=None, remarks="ok2", actor=self.hr_a),
            return_exceptions=True,
        )
        successes = [x for x in (r_a, r_b) if isinstance(x, dict)]
        conflicts = [x for x in (r_a, r_b) if isinstance(x, HTTPException) and x.status_code == 409]
        self.assertEqual(len(successes), 1)
        self.assertEqual(len(conflicts), 1)

    async def test_04_stale_draft_detection_regeneration_and_published_immutability(self):
        """Approving OT flags draft payroll as stale, blocks publish until regenerated, and preserves published/locked payroll."""
        rec = await self._punch_day(self.emp_a, 5, 8, 19, "st5")
        run = await generate_payroll_run(PayrollRunIn(month="2027-01"), self.hr_a)
        await approve_payroll_run(run["id"], self.hr_a)

        # Approve overtime AFTER draft payroll generation -> flags stale_draft=True
        dec = await post_overtime_approval_decision(rec["id"], OvertimeDecisionIn(action="approve", remarks="Approved"), self.hr_a)
        self.assertEqual(dec["stale_payroll_drafts_flagged"], 1)

        # Publishing stale draft is BLOCKED (HTTP 409)
        with self.assertRaises(HTTPException) as ctx_stale:
            await publish_payroll_run(run["id"], demo_mode=True, acknowledge_hr_review=False, acknowledge_reason=None, user=self.hr_a)
        self.assertEqual(ctx_stale.exception.status_code, 409)

        # Regenerate refreshes payable OT, clears stale_draft -> approve & publish succeeds
        regen = await regenerate_payroll_run(run["id"], None, self.hr_a)
        self.assertFalse(regen["stale_draft"])
        await approve_payroll_run(run["id"], self.hr_a)
        pub = await publish_payroll_run(run["id"], demo_mode=True, acknowledge_hr_review=False, acknowledge_reason=None, user=self.hr_a)
        self.assertEqual(pub["status"], "published")
        await lock_payroll_run(run["id"], self.hr_a)

        # Published/locked payroll is IMMUTABLE: cannot regenerate & subsequent OT approval does NOT mutate it
        with self.assertRaises(HTTPException) as ctx_imm:
            await regenerate_payroll_run(run["id"], None, self.hr_a)
        self.assertEqual(ctx_imm.exception.status_code, 409)
        rec_late = await self._punch_day(self.emp_a, 8, 8, 19, "st8")
        dec_late = await post_overtime_approval_decision(rec_late["id"], OvertimeDecisionIn(action="approve", remarks="Late"), self.hr_a)
        self.assertEqual(dec_late["stale_payroll_drafts_flagged"], 0)
        locked_run = await db.payroll_runs.find_one({"id": run["id"]}, {"_id": 0})
        self.assertFalse(locked_run.get("stale_draft", False))

    async def test_05_weekly_off_holiday_overlap_multi_session_and_overnight(self):
        """Weekly-off, public holiday, overlapping holiday, multi-session & overnight shifts preserve comp_off hooks without auto credits."""
        # Weekly-off 4h work (Sat 2027-01-02) -> additional_work_hours=4.0, OT=0.0, no auto comp-off leave
        r_wo = await self._punch_day(self.emp_a, 2, 9, 13, "wo2")
        self.assertEqual(r_wo["attendance_classification"], "weekly_off_work")
        self.assertEqual(r_wo["additional_work_hours"], 4.0)
        self.assertEqual(r_wo["overtime_hours"], 0.0)
        self.assertTrue(r_wo["comp_off_eligible_candidate"])

        # Public holiday (2027-01-26) 4h -> holiday_work, OT=0.0 (not every holiday hour treated as payable OT)
        r_hol = await self._punch_day(self.emp_a, 26, 10, 14, "hol26")
        self.assertEqual(r_hol["attendance_classification"], "holiday_work")
        self.assertEqual(r_hol["overtime_hours"], 0.0)
        self.assertEqual(r_hol["compensation_basis"], "holiday_only")

        # Holiday overlapping Saturday weekly off (2027-01-09) -> holiday_only single basis
        r_ov = await self._punch_day(self.emp_a, 9, 10, 14, "ov9")
        self.assertTrue(r_ov["overlap_holiday_and_weekly_off"])
        self.assertEqual(r_ov["compensation_basis"], "holiday_only")

        # Multi-session day totaling 10h (5h + 5h) -> 1h pending OT
        await record_unified_punch(oid=self.org_a, user=self.emp_a, action="in", method="web", source="web", event_time=datetime(2027, 1, 12, 8, 0, tzinfo=IST), request_id="ms1_in")
        await record_unified_punch(oid=self.org_a, user=self.emp_a, action="out", method="web", source="web", event_time=datetime(2027, 1, 12, 13, 0, tzinfo=IST), request_id="ms1_out")
        await record_unified_punch(oid=self.org_a, user=self.emp_a, action="in", method="web", source="web", event_time=datetime(2027, 1, 12, 14, 0, tzinfo=IST), request_id="ms2_in")
        ms_res = await record_unified_punch(oid=self.org_a, user=self.emp_a, action="out", method="web", source="web", event_time=datetime(2027, 1, 12, 19, 0, tzinfo=IST), request_id="ms2_out")
        self.assertEqual(ms_res["record"]["hours"], 10.0)
        self.assertEqual(ms_res["record"]["overtime_hours"], 1.0)
        self.assertEqual(ms_res["record"]["overtime_approval_status"], "pending")

        # Overnight shift 22:00 -> 08:00 (10h) -> 1h pending OT using canonical create_shift + assign_roster
        from services.shift_service import assign_roster, create_shift
        sh_night = await create_shift(self.org_a, self.hr_a["id"], {
            "name": "Night Shift",
            "shift_start": "22:00",
            "shift_end": "06:00",
            "overtime_after_hours": 9.0,
        })
        await assign_roster(
            self.org_a, self.hr_a["id"],
            scope="employee", user_id=self.emp_a["id"], shift_id=sh_night["id"],
            effective_from="2027-01-14", effective_to="2027-01-16",
        )
        r_night = await self._punch_day(self.emp_a, 14, 22, 8, "night14", next_day_out=True)
        self.assertEqual(r_night["hours"], 10.0)
        self.assertEqual(r_night["overtime_hours"], 1.0)

        # Zero automatic Comp-Off leave records created
        self.assertEqual(await db.leaves.count_documents({"org_id": self.org_a}), 0)


if __name__ == "__main__":
    unittest.main()
