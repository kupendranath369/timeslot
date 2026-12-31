"""
Stage 5F.2E.10A — Overtime Visibility & Non-Working-Day Attendance Classification Regression Tests.
Runs strictly against isolated local MongoDB with synthetic data only.
Covers all 23 mandatory scenarios including exact production observation (2027-01-02).
"""
from __future__ import annotations

import asyncio
from datetime import datetime, timezone, timedelta
import sys
import unittest
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parents[1]
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from core import db  # noqa: E402
from routers.stage3c_hr_payroll import PayrollRunIn, _build_payroll_preview_rows  # noqa: E402
from server import ensure_indexes  # noqa: E402
from services.attendance_service import (  # noqa: E402
    classify_attendance_hours,
    invalidate_org_cache,
    record_unified_punch,
)
from services.shift_service import preview_attendance_calculation  # noqa: E402

IST = timezone(timedelta(hours=5, minutes=30))


class Stage5F2E10AOvertimeAndNonWorkingDayTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        db.client._io_loop = asyncio.get_running_loop()
        if "prod" in db.name.lower() or "staging" in db.name.lower():
            raise RuntimeError(f"Refusing to run on non-test DB: {db.name}")
        for coll in (
            "organisations", "users", "offices", "geofences", "settings",
            "attendance", "punch_requests", "audit_logs", "holidays",
            "leaves", "shifts", "rosters", "salary_structures", "payroll_runs",
        ):
            await db[coll].delete_many({})
        await ensure_indexes()

        self.org_a = "org_10a_alpha"
        self.org_b = "org_10a_beta"
        now_iso = datetime.now(timezone.utc).isoformat()

        await db.organisations.insert_many([
            {
                "id": self.org_a,
                "name": "Alpha College",
                "joining_code": "ALPHA10A",
                "status": "active",
                "attendance_config": {"geofence": False, "mobile_punch": True, "web_punch": True},
                "attendance_policy": {
                    "timezone": "Asia/Kolkata",
                    "working_days": ["mon", "tue", "wed", "thu", "fri"],
                    "weekly_holidays": ["sat", "sun"],
                    "saturday_rule": "all_off",
                    "shift_start": "09:30",
                    "shift_end": "18:30",
                    "grace_minutes": 15,
                    "early_departure_grace_min": 15,
                    "min_working_hours": 8.0,
                    "half_day_hours": 4.5,
                    "overtime_after_hours": 9.0,
                    "allow_multi_session": True,
                    "weekly_off_work_exempt_penalties": True,
                    "holiday_work_exempt_penalties": True,
                },
                "created_at": now_iso,
            },
            {
                "id": self.org_b,
                "name": "Beta Institute",
                "joining_code": "BETA10A",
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
                    "weekly_off_work_exempt_penalties": False,
                    "holiday_work_exempt_penalties": False,
                },
                "created_at": now_iso,
            },
        ])
        invalidate_org_cache(self.org_a)
        invalidate_org_cache(self.org_b)

        await db.users.insert_many([
            {"id": "emp_a1", "org_id": self.org_a, "name": "Alice", "email": "alice@alpha.test", "employee_code": "A001", "role": "employee", "active": True},
            {"id": "emp_b1", "org_id": self.org_b, "name": "Bob", "email": "bob@beta.test", "employee_code": "B001", "role": "employee", "active": True},
        ])

        # Public holiday on Monday 2027-01-26 (Republic Day) and overlapping Saturday 2027-01-09 ONLY for Org A
        await db.holidays.insert_many([
            {"id": "hol_a_1", "org_id": self.org_a, "name": "Republic Day", "date": "2027-01-26"},
            {"id": "hol_a_2", "org_id": self.org_a, "name": "Founder's Day", "date": "2027-01-09"},
        ])

    async def test_01_exact_production_observation_weekly_off_sat_2027_01_02(self):
        """Reproduce 02/01/2027 Sat, All Saturdays Off, 09:30-18:30, Punch 09:00-13:00 (4h)."""
        prev = await preview_attendance_calculation(
            self.org_a,
            target_date="2027-01-02",
            punch_in_hhmm="09:00",
            punch_out_hhmm="13:00",
        )
        self.assertEqual(prev["net_work_hours"], 4.0)
        self.assertTrue(prev["is_weekly_off"])
        self.assertEqual(prev["attendance_classification"], "weekly_off_work")
        self.assertEqual(prev["status"], "present")
        self.assertFalse(prev["is_late"])
        self.assertEqual(prev["late_minutes"], 0)
        self.assertFalse(prev["early_departure"])
        self.assertEqual(prev["early_departure_minutes"], 0)
        self.assertFalse(prev["hr_review_required"])
        self.assertEqual(prev["risk_flags"], [])
        self.assertEqual(prev["overtime_hours"], 0.0)
        self.assertEqual(prev["compensation_basis"], "weekly_off_only")

        # Verify identical result on actual punch-in + punch-out
        user = await db.users.find_one({"id": "emp_a1"}, {"_id": 0})
        t_in = datetime(2027, 1, 2, 9, 0, tzinfo=IST)
        t_out = datetime(2027, 1, 2, 13, 0, tzinfo=IST)
        await record_unified_punch(oid=self.org_a, user=user, action="in", method="web", source="web", event_time=t_in, request_id="obs_in")
        res = await record_unified_punch(oid=self.org_a, user=user, action="out", method="web", source="web", event_time=t_out, request_id="obs_out")
        rec = res["record"]
        self.assertEqual(rec["hours"], 4.0)
        self.assertEqual(rec["attendance_classification"], "weekly_off_work")
        self.assertFalse(rec["is_late"])
        self.assertFalse(rec["early_departure"])
        self.assertEqual(rec["early_departure_minutes"], 0)
        self.assertFalse(rec["hr_review_required"])
        # No automatic comp-off leave credits created
        self.assertEqual(await db.leaves.count_documents({"org_id": self.org_a}), 0)

    async def test_02_overtime_11h_vs_9h_threshold_and_weekly_off_9h(self):
        """9h threshold with 11h worked shows 2.0h recorded overtime; weekly off 9h shows 0 OT & weekly_off_work."""
        # Normal Tuesday 2027-01-05: 08:30 to 19:30 = 11.0h
        prev_ot = await preview_attendance_calculation(
            self.org_a,
            target_date="2027-01-05",
            punch_in_hhmm="08:30",
            punch_out_hhmm="19:30",
        )
        self.assertEqual(prev_ot["net_work_hours"], 11.0)
        self.assertEqual(prev_ot["overtime_hours"], 2.0)
        self.assertEqual(prev_ot["overtime_threshold_hours"], 9.0)
        self.assertEqual(prev_ot["overtime_approval_status"], "recorded_unapproved")
        self.assertEqual(prev_ot["attendance_classification"], "full_day")

        # Weekly off with 9 hours worked (09:00-18:00)
        prev_wo9 = await preview_attendance_calculation(
            self.org_a,
            target_date="2027-01-02",
            punch_in_hhmm="09:00",
            punch_out_hhmm="18:00",
        )
        self.assertEqual(prev_wo9["net_work_hours"], 9.0)
        self.assertEqual(prev_wo9["overtime_hours"], 0.0)
        self.assertEqual(prev_wo9["attendance_classification"], "weekly_off_work")
        self.assertFalse(prev_wo9["early_departure"])

    async def test_03_normal_weekday_late_early_full_half_insufficient(self):
        """Normal working day, late arrival, early departure, full day, half day, insufficient hours."""
        # Normal full day (09:30 - 18:30)
        p_full = await preview_attendance_calculation(self.org_a, target_date="2027-01-05", punch_in_hhmm="09:30", punch_out_hhmm="18:30")
        self.assertEqual(p_full["attendance_classification"], "full_day")
        self.assertFalse(p_full["is_late"])
        self.assertFalse(p_full["early_departure"])

        # Regular late arrival (10:15 - 18:45)
        p_late = await preview_attendance_calculation(self.org_a, target_date="2027-01-05", punch_in_hhmm="10:15", punch_out_hhmm="18:45")
        self.assertTrue(p_late["is_late"])
        self.assertEqual(p_late["late_minutes"], 45)
        self.assertEqual(p_late["status"], "late")

        # Regular early departure + half-day under auto_half_day
        p_half = await preview_attendance_calculation(
            self.org_a,
            target_date="2027-01-05",
            punch_in_hhmm="09:30",
            punch_out_hhmm="14:30",
            shift_override={"name": "HalfTest", "shift_start": "09:30", "shift_end": "18:30", "short_hours_action": "auto_half_day"},
        )
        self.assertTrue(p_half["early_departure"])
        self.assertEqual(p_half["early_departure_minutes"], 240)
        self.assertEqual(p_half["attendance_classification"], "half_day")

        # Insufficient hours (09:30 - 12:30 = 3h < 4.5h)
        p_insuff = await preview_attendance_calculation(self.org_a, target_date="2027-01-05", punch_in_hhmm="09:30", punch_out_hhmm="12:30")
        self.assertEqual(p_insuff["attendance_classification"], "insufficient_hours_review")
        self.assertTrue(p_insuff["hr_review_required"])

    async def test_04_public_holiday_overlap_and_org_isolation(self):
        """Public holiday, holiday overlapping weekly off (no duplicate basis), and cross-org isolation."""
        # Org A public holiday on Tuesday 2027-01-26
        p_hol = await preview_attendance_calculation(self.org_a, target_date="2027-01-26", punch_in_hhmm="10:00", punch_out_hhmm="14:00")
        self.assertTrue(p_hol["is_holiday"])
        self.assertEqual(p_hol["holiday_name"], "Republic Day")
        self.assertEqual(p_hol["attendance_classification"], "holiday_work")
        self.assertEqual(p_hol["compensation_basis"], "holiday_only")
        self.assertFalse(p_hol["is_late"])
        self.assertFalse(p_hol["early_departure"])
        self.assertFalse(p_hol["hr_review_required"])

        # Org A holiday overlapping Saturday weekly off (2027-01-09) -> holiday_work precedence, single basis
        p_ov = await preview_attendance_calculation(self.org_a, target_date="2027-01-09", punch_in_hhmm="10:00", punch_out_hhmm="14:00")
        self.assertTrue(p_ov["is_holiday"])
        self.assertTrue(p_ov["is_weekly_off"])
        self.assertTrue(p_ov["overlap_holiday_and_weekly_off"])
        self.assertEqual(p_ov["attendance_classification"], "holiday_work")
        self.assertEqual(p_ov["compensation_basis"], "holiday_only")

        # Org B on 2027-01-26 has NO holiday (cross-org isolation) -> normal working day with penalties
        p_orgb = await preview_attendance_calculation(self.org_b, target_date="2027-01-26", punch_in_hhmm="10:00", punch_out_hhmm="14:00")
        self.assertFalse(p_orgb["is_holiday"])
        self.assertIsNone(p_orgb["holiday_name"])
        self.assertTrue(p_orgb["is_late"])
        self.assertTrue(p_orgb["early_departure"])

    async def test_05_exemption_disabled_vs_enabled_and_saturday_policies(self):
        """Exemption disabled applies normal penalties on weekly off; working/2nd-4th/custom Saturday policies."""
        # Org B has weekly_off_work_exempt_penalties=False -> Saturday 2027-01-02 applies regular penalties
        p_dis = await preview_attendance_calculation(self.org_b, target_date="2027-01-02", punch_in_hhmm="09:00", punch_out_hhmm="13:00")
        self.assertTrue(p_dis["is_weekly_off"])
        self.assertFalse(p_dis["penalties_exempted"])
        self.assertTrue(p_dis["early_departure"])
        self.assertEqual(p_dis["attendance_classification"], "insufficient_hours_review")

        # Working Saturday (all_working) on 2027-01-02 -> working day, not weekly off
        p_wsat = await preview_attendance_calculation(
            self.org_a, target_date="2027-01-02", punch_in_hhmm="09:30", punch_out_hhmm="18:30",
            shift_override={"name": "WorkSat", "shift_start": "09:30", "shift_end": "18:30", "saturday_rule": "all_working"},
        )
        self.assertFalse(p_wsat["is_weekly_off"])
        self.assertEqual(p_wsat["attendance_classification"], "full_day")

        # 2nd & 4th Saturday off (alternate_even_off): 2027-01-02 is 1st Sat (working), 2027-01-09 is 2nd Sat (off)
        p_1st = await preview_attendance_calculation(
            self.org_a, target_date="2027-01-02", punch_in_hhmm="09:30", punch_out_hhmm="18:30",
            shift_override={"name": "AltSat", "shift_start": "09:30", "shift_end": "18:30", "saturday_rule": "alternate_even_off"},
        )
        self.assertFalse(p_1st["is_weekly_off"])
        p_2nd = await preview_attendance_calculation(
            self.org_a, target_date="2027-01-16", punch_in_hhmm="09:30", punch_out_hhmm="13:30",  # 3rd Sat (working)
            shift_override={"name": "CustomSat", "shift_start": "09:30", "shift_end": "18:30", "saturday_rule": "custom", "working_saturdays": [1, 3, 5], "off_saturdays": [2, 4]},
        )
        self.assertFalse(p_2nd["is_weekly_off"])
        p_4th = await preview_attendance_calculation(
            self.org_a, target_date="2027-01-23", punch_in_hhmm="09:30", punch_out_hhmm="13:30",  # 4th Sat (off)
            shift_override={"name": "CustomSat", "shift_start": "09:30", "shift_end": "18:30", "saturday_rule": "custom", "working_saturdays": [1, 3, 5], "off_saturdays": [2, 4]},
        )
        self.assertTrue(p_4th["is_weekly_off"])
        self.assertEqual(p_4th["attendance_classification"], "weekly_off_work")

    async def test_06_multi_session_breaks_overnight_leaves_override_snapshot_and_payroll(self):
        """Multi-session, paid/unpaid breaks, overnight shift, approved leave, roster override, legacy snapshot, payroll."""
        # Multi-session + unpaid break
        p_ms = await preview_attendance_calculation(
            self.org_a,
            target_date="2027-01-05",
            punch_in_hhmm="09:00",
            punch_out_hhmm="18:00",
            sessions_hhmm=[{"in": "09:00", "out": "13:00"}, {"in": "14:00", "out": "19:00"}],
            shift_override={"name": "UnpaidBreak", "shift_start": "09:00", "shift_end": "18:00", "break_deduction_enabled": True, "break_paid": False, "break_minutes": 60},
        )
        self.assertEqual(p_ms["gross_hours"], 9.0)
        self.assertEqual(p_ms["deducted_break_hours"], 0.0)  # 1h inter-session gap already excluded -> no double deduction
        self.assertEqual(p_ms["net_work_hours"], 9.0)

        # Overnight shift (22:00 - 06:00)
        p_night = await preview_attendance_calculation(
            self.org_a,
            target_date="2027-01-05",
            punch_in_hhmm="22:00",
            punch_out_hhmm="07:00",
            shift_override={"name": "NightGuard", "shift_start": "22:00", "shift_end": "06:00", "overtime_after_hours": 8.0},
        )
        self.assertTrue(p_night["is_overnight"])
        self.assertEqual(p_night["net_work_hours"], 9.0)
        self.assertEqual(p_night["overtime_hours"], 1.0)

        # Approved half-day leave takes priority
        cls_lv = classify_attendance_hours(work_h=4.0, policy={"min_working_hours": 8.0, "half_day_hours": 4.5}, has_half_day_leave=True)
        self.assertEqual(cls_lv["classification"], "half_day_leave")
        self.assertFalse(cls_lv["hr_review_required"])

        # Explicit working-day roster override treats weekly off as working day
        cls_ovr = classify_attendance_hours(
            work_h=4.0,
            policy={"min_working_hours": 8.0, "half_day_hours": 4.5, "weekly_off_work_exempt_penalties": True},
            is_weekly_off=True,
            has_working_day_override=True,
        )
        self.assertEqual(cls_ovr["classification"], "insufficient_hours_review")
        self.assertTrue(cls_ovr["hr_review_required"])

        # Existing legacy policy_snapshot without new keys defaults safely to exempt=True
        cls_legacy = classify_attendance_hours(
            work_h=4.0,
            policy={"min_working_hours": 8.0, "half_day_hours": 4.5},
            is_weekly_off=True,
        )
        self.assertEqual(cls_legacy["classification"], "weekly_off_work")
        self.assertFalse(cls_legacy["hr_review_required"])

        # Payroll summary regression: weekly_off_work record does NOT block payroll or cause absence deduction
        user = await db.users.find_one({"id": "emp_a1"}, {"_id": 0})
        await record_unified_punch(oid=self.org_a, user=user, action="in", method="web", source="web", event_time=datetime(2027, 1, 2, 9, 0, tzinfo=IST), request_id="pay_in")
        await record_unified_punch(oid=self.org_a, user=user, action="out", method="web", source="web", event_time=datetime(2027, 1, 2, 13, 0, tzinfo=IST), request_id="pay_out")
        _, slips = await _build_payroll_preview_rows(self.org_a, PayrollRunIn(month="2027-01"))
        emp_slip = next(s for s in slips if s["user_id"] == "emp_a1")
        self.assertEqual(emp_slip["hr_review_pending_count"], 0)
        self.assertFalse(emp_slip["needs_hr_review"])


if __name__ == "__main__":
    unittest.main()
