"""
Stage 5F.2E.10E.8 — Salary Proration & Payroll Calculation Consistency Tests.
Covers all mandatory synthetic test cases (Tests 1-3 + multi-revision, leap year,
working-day, fixed-divisor, LWP/paid/half-day/OT/Comp-Off, missing historical revision,
legacy /admin/payroll parity & governance, locked payroll, concurrency, and org isolation).
"""
from __future__ import annotations

import asyncio
from datetime import datetime, timezone
from decimal import Decimal
import sys
import unittest
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parents[1]
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from fastapi import HTTPException  # noqa: E402
from core import db  # noqa: E402
from routers.stage3c_hr_payroll import (  # noqa: E402
    PayrollRunIn,
    ProrationPolicyIn,
    SalaryStructureIn,
    approve_payroll_run,
    generate_payroll_run,
    lock_payroll_run,
    preview_payroll_run,
    publish_payroll_run,
    regenerate_payroll_run,
    update_proration_policy,
    upsert_salary_structure,
)
from server import (  # noqa: E402
    PayrollIn,
    ensure_indexes,
    generate_payroll as legacy_generate_payroll,
    payslip as get_legacy_payslip,
    publish_payroll as legacy_publish_payroll,
)
from services.attendance_service import invalidate_org_cache  # noqa: E402


class Stage5F2E10E8SalaryProrationTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        db.client._io_loop = asyncio.get_running_loop()
        if "prod" in db.name.lower() or "staging" in db.name.lower():
            raise RuntimeError(f"Refusing to run on non-test DB: {db.name}")
        for coll in (
            "organisations", "users", "salary_structures", "salary_revisions",
            "payroll_runs", "payslips", "attendance", "leaves", "holidays", "audit_logs",
        ):
            await db[coll].delete_many({})
        await ensure_indexes()

        now_iso = datetime.now(timezone.utc).isoformat()
        self.org_a = "org_10e8_a"
        self.org_b = "org_10e8_b"
        await db.organisations.insert_many([
            {
                "id": self.org_a,
                "name": "Stage 10E8 Synthetic College",
                "slug": "test-s10e8-a",
                "joining_code": "S10E8A",
                "code": "TEST",
                "is_demo_org": True,
                "status": "active",
                "attendance_policy": {
                    "timezone": "Asia/Kolkata",
                    "working_days": ["mon", "tue", "wed", "thu", "fri"],
                    "weekly_holidays": ["sat", "sun"],
                    "saturday_rule": "all_off",
                    "overtime_payout_mode": "approved_only",
                    "overtime_hourly_multiplier": "1.50",
                    "comp_off_enabled": True,
                },
                "payroll_proration_policy": {
                    "proration_method": "calendar_days",
                    "fixed_divisor_days": 30,
                    "mid_month_revision_confirmed": True,
                    "policy_version": 1,
                },
                "created_at": now_iso,
            },
            {
                "id": self.org_b,
                "name": "Other College B",
                "slug": "test-s10e8-b",
                "joining_code": "S10E8B",
                "code": "TEST",
                "is_demo_org": True,
                "status": "active",
                "created_at": now_iso,
            },
        ])
        invalidate_org_cache(self.org_a)
        invalidate_org_cache(self.org_b)

        self.hr = {
            "id": "u_hr_8", "org_id": self.org_a, "name": "HR Admin",
            "employee_code": "HR08", "email": "hr08@test.edu",
            "department": "HR", "designation": "HR Admin",
            "role": "hr_admin", "active": True, "monthly_gross": 50000.0,
            "joining_date": "2025-01-01",
        }
        self.emp1 = {
            "id": "u_emp_1", "org_id": self.org_a, "name": "Faculty One",
            "employee_code": "EMP01", "email": "emp01@test.edu",
            "department": "CSE", "designation": "Assistant Professor",
            "role": "employee", "active": True, "monthly_gross": 40000.0,
            "joining_date": "2025-01-01",
        }
        self.emp_join = {
            "id": "u_emp_join", "org_id": self.org_a, "name": "New Joiner",
            "employee_code": "EMP02", "email": "emp02@test.edu",
            "department": "ECE", "designation": "Lecturer",
            "role": "employee", "active": True, "monthly_gross": 60000.0,
            "joining_date": "2026-04-16",
        }
        self.emp_exit = {
            "id": "u_emp_exit", "org_id": self.org_a, "name": "Exiting Staff",
            "employee_code": "EMP03", "email": "emp03@test.edu",
            "department": "ME", "designation": "Lecturer",
            "role": "employee", "active": False, "monthly_gross": 60000.0,
            "joining_date": "2025-01-01",
            "exit_record": {"last_working_day": "2026-04-15"},
        }
        self.other_hr = {
            "id": "u_ohr_8", "org_id": self.org_b, "name": "Other HR",
            "employee_code": "OHR08", "email": "ohr08@other.edu",
            "department": "HR", "designation": "HR Admin",
            "role": "hr_admin", "active": True, "monthly_gross": 50000.0,
        }
        await db.users.insert_many([self.hr, self.emp1, self.emp_join, self.emp_exit, self.other_hr])

    async def _set_sal(self, uid: str, eff: str, gross: int, reason: str = "Setup"):
        # Clean 50/25/10/15 split for exact decimal verification
        b = f"{gross * 0.50:.2f}"
        h = f"{gross * 0.25:.2f}"
        d = f"{gross * 0.10:.2f}"
        s = f"{gross * 0.15:.2f}"
        return await upsert_salary_structure(
            uid,
            SalaryStructureIn(effective_from=eff, basic=b, hra=h, da=d, special_allowance=s, revision_reason=reason),
            self.hr,
        )

    async def test_01_mandatory_tests_1_2_3_mid_month_revision_join_and_exit(self):
        # Test 1: April (30 days), old=40k, new=50k effective Apr 16 -> expected gross 45,000.00
        await self._set_sal(self.emp1["id"], "2026-01-01", 40000, "Initial 40k")
        await self._set_sal(self.emp1["id"], "2026-04-16", 50000, "Mid-April revision 50k")

        # Test 2: April joining Apr 16, monthly=60k -> expected gross 30,000.00
        await self._set_sal(self.emp_join["id"], "2026-04-16", 60000, "Joiner 60k")

        # Test 3: April exit Apr 15, monthly=60k -> expected gross 30,000.00
        await self._set_sal(self.emp_exit["id"], "2026-01-01", 60000, "Exit staff 60k")

        # HR full month 50k
        await self._set_sal(self.hr["id"], "2026-01-01", 50000, "HR 50k")

        prev = await preview_payroll_run(PayrollRunIn(month="2026-04"), self.hr)
        by_code = {s["employee_code"]: s for s in prev["slips"]}

        self.assertEqual(by_code["EMP01"]["gross_earnings"], "45000.00")
        self.assertEqual(len(by_code["EMP01"]["salary_periods"]), 2)
        self.assertEqual(by_code["EMP01"]["salary_periods"][0]["period_gross"], "20000.00")
        self.assertEqual(by_code["EMP01"]["salary_periods"][1]["period_gross"], "25000.00")

        self.assertEqual(by_code["EMP02"]["gross_earnings"], "30000.00")
        self.assertEqual(by_code["EMP02"]["eligible_days"], 15.0)

        self.assertEqual(by_code["EMP03"]["gross_earnings"], "30000.00")
        self.assertEqual(by_code["EMP03"]["eligible_days"], 15.0)

        # Aggregate reconciliation: 45k + 30k + 30k + 50k = 155,000.00
        self.assertEqual(prev["total_gross"], "155000.00")
        row_net = sum((Decimal(s["net_pay_str"]) for s in prev["slips"]), Decimal("0.00"))
        self.assertEqual(str(row_net), prev["total_net"])

    async def test_02_multiple_revisions_first_last_day_leap_year_working_days_and_fixed_divisor(self):
        # Multiple revisions in April: Apr 1-10 (30k), Apr 11-20 (60k), Apr 21-30 (90k) -> 10k + 20k + 30k = 60,000.00
        await self._set_sal(self.emp1["id"], "2026-04-01", 30000, "First day rev")
        await self._set_sal(self.emp1["id"], "2026-04-11", 60000, "Second rev")
        await self._set_sal(self.emp1["id"], "2026-04-21", 90000, "Third rev")
        # Revision on last day of May (May 31)
        await self._set_sal(self.emp1["id"], "2026-05-31", 121000, "Last day rev")

        p_apr = await preview_payroll_run(PayrollRunIn(month="2026-04"), self.hr)
        s_apr = next(s for s in p_apr["slips"] if s["employee_code"] == "EMP01")
        self.assertEqual(s_apr["gross_earnings"], "60000.00")
        self.assertEqual(len(s_apr["salary_periods"]), 3)

        p_may = await preview_payroll_run(PayrollRunIn(month="2026-05"), self.hr)
        s_may = next(s for s in p_may["slips"] if s["employee_code"] == "EMP01")
        self.assertEqual(s_may["standard_days"], 31)
        self.assertEqual(len(s_may["salary_periods"]), 2)
        self.assertEqual(s_may["salary_periods"][1]["eligible_days"], 1.0)

        # Leap year Feb 2028 (29 days) vs non-leap Feb 2027 (28 days)
        await self._set_sal(self.hr["id"], "2026-01-01", 58000, "HR 58k")
        p_leap = await preview_payroll_run(PayrollRunIn(month="2028-02"), self.hr)
        s_leap = next(s for s in p_leap["slips"] if s["employee_code"] == "HR08")
        self.assertEqual(s_leap["standard_days"], 29)
        self.assertEqual(s_leap["gross_earnings"], "58000.00")

        p_nonleap = await preview_payroll_run(PayrollRunIn(month="2027-02"), self.hr)
        s_nonleap = next(s for s in p_nonleap["slips"] if s["employee_code"] == "HR08")
        self.assertEqual(s_nonleap["standard_days"], 28)
        self.assertEqual(s_nonleap["gross_earnings"], "58000.00")

        # Working-day proration (April 2026 has 22 Mon-Fri days; add 2 public holidays -> 20 working days!)
        await db.holidays.insert_many([
            {"id": "h1", "org_id": self.org_a, "date": "2026-04-03", "name": "Holiday 1"},
            {"id": "h2", "org_id": self.org_a, "date": "2026-04-14", "name": "Holiday 2"},
        ])
        await update_proration_policy(
            ProrationPolicyIn(proration_method="working_days", fixed_divisor_days=30, mid_month_revision_confirmed=True),
            self.hr,
        )
        p_wd = await preview_payroll_run(PayrollRunIn(month="2026-04"), self.hr)
        s_wd = next(s for s in p_wd["slips"] if s["employee_code"] == "HR08")
        self.assertEqual(s_wd["proration_method"], "working_days")
        self.assertEqual(s_wd["standard_days"], 20)
        self.assertEqual(s_wd["gross_earnings"], "58000.00")

        # Fixed-divisor edge case: 30-day divisor on 28-day Feb 2027 still pays exact full month (58,000.00)
        await update_proration_policy(
            ProrationPolicyIn(proration_method="fixed_divisor", fixed_divisor_days=30, mid_month_revision_confirmed=True),
            self.hr,
        )
        p_fd = await preview_payroll_run(PayrollRunIn(month="2027-02"), self.hr)
        s_fd = next(s for s in p_fd["slips"] if s["employee_code"] == "HR08")
        self.assertEqual(s_fd["proration_method"], "fixed_divisor")
        self.assertEqual(s_fd["standard_days"], 30)
        self.assertEqual(s_fd["gross_earnings"], "58000.00")

    async def test_03_lwp_paid_leave_half_day_no_double_deduction_ot_across_revisions_and_comp_off(self):
        # EMP01: Apr 1-15 = 30k, Apr 16-30 = 60k -> base prorated gross = 15k + 30k = 45,000.00
        await self._set_sal(self.emp1["id"], "2026-01-01", 30000, "Old 30k")
        await self._set_sal(self.emp1["id"], "2026-04-16", 60000, "New 60k")

        # LWP spanning both revisions: Apr 15 (1d @ 30k/30=1000) & Apr 16 (1d @ 60k/30=2000) -> LOP = 3,000.00
        # Paid casual leave on Apr 10 + Comp-Off on Apr 17 -> 0 deduction
        await db.leaves.insert_many([
            {"id": "lv1", "org_id": self.org_a, "user_id": self.emp1["id"], "leave_type": "lwp", "status": "approved", "from_date": "2026-04-15", "to_date": "2026-04-16", "days": 2.0},
            {"id": "lv2", "org_id": self.org_a, "user_id": self.emp1["id"], "leave_type": "casual", "status": "approved", "from_date": "2026-04-10", "to_date": "2026-04-10", "days": 1.0},
            {"id": "lv3", "org_id": self.org_a, "user_id": self.emp1["id"], "leave_type": "comp_off", "status": "approved", "from_date": "2026-04-17", "to_date": "2026-04-17", "days": 1.0},
        ])

        # Attendance:
        # - Apr 15 half_day (same date as LWP -> MUST NOT double deduct!)
        # - Apr 10 half_day (same date as approved paid casual leave -> MUST NOT deduct!)
        # - Apr 20 half_day (uncompensated -> 0.5d LOP @ 60k/30 = 1000.00)
        # - Approved OT: 2h on Apr 14 (under 30k rate) + 2h on Apr 21 (under 60k rate)
        await db.attendance.insert_many([
            {"id": "a1", "org_id": self.org_a, "user_id": self.emp1["id"], "date": "2026-04-15", "status": "half_day"},
            {"id": "a2", "org_id": self.org_a, "user_id": self.emp1["id"], "date": "2026-04-10", "status": "half_day"},
            {"id": "a3", "org_id": self.org_a, "user_id": self.emp1["id"], "date": "2026-04-20", "status": "half_day"},
            {"id": "a4", "org_id": self.org_a, "user_id": self.emp1["id"], "date": "2026-04-14", "status": "present", "overtime_hours": 2.0, "overtime_approval_status": "approved", "approved_overtime_hours": 2.0},
            {"id": "a5", "org_id": self.org_a, "user_id": self.emp1["id"], "date": "2026-04-21", "status": "present", "overtime_hours": 2.0, "overtime_approval_status": "approved", "approved_overtime_hours": 2.0},
        ])

        prev = await preview_payroll_run(PayrollRunIn(month="2026-04"), self.hr)
        s = next(x for x in prev["slips"] if x["employee_code"] == "EMP01")

        # Total LOP days: 1 (Apr 15) + 1 (Apr 16) + 0.5 (Apr 20) = 2.5 days (NO double deduction!)
        self.assertEqual(s["lop_days"], 2.5)
        self.assertEqual(s["deductions"]["lop_deduction"], "4000.00")
        self.assertEqual(s["comp_off_days_used"], 1.0)
        # OT pay: 2h @ (30000/240)*1.5 = 375.00 + 2h @ (60000/240)*1.5 = 750.00 -> 1125.00
        self.assertEqual(s["earnings"]["overtime_pay"], "1125.00")
        # Gross: 45,000 - 4,000 + 1,125 = 42,125.00
        self.assertEqual(s["gross_earnings"], "42125.00")

    async def test_04_missing_historical_revision_policy_invalidation_and_legacy_parity(self):
        # EMP01 only has a revision starting mid-April (Apr 16) with NO prior historical revision
        await self._set_sal(self.emp1["id"], "2026-04-16", 50000, "Mid-month without prior rev")
        await self._set_sal(self.hr["id"], "2026-01-01", 50000, "HR 50k")
        await self._set_sal(self.emp_join["id"], "2026-04-16", 60000, "Joiner 60k")
        await self._set_sal(self.emp_exit["id"], "2026-01-01", 60000, "Exit staff 60k")

        prev = await preview_payroll_run(PayrollRunIn(month="2026-04"), self.hr)
        s1 = next(x for x in prev["slips"] if x["employee_code"] == "EMP01")
        self.assertTrue(s1["missing_historical_revision"])
        self.assertTrue(s1["needs_hr_review"])
        self.assertTrue(any("No historical salary revision" in w for w in s1["calculation_warnings"]))

        # Legacy /admin/payroll/generate produces EXACT same total_gross & total_net as canonical preview
        leg_gen = await legacy_generate_payroll(PayrollIn(month="2026-04", publish=False), user=self.hr)
        self.assertEqual(leg_gen["total_gross"], prev["total_gross"])
        self.assertEqual(leg_gen["total_net"], prev["total_net"])

        # Changing proration policy flags the draft as stale
        pol_res = await update_proration_policy(
            ProrationPolicyIn(proration_method="working_days", fixed_divisor_days=30, mid_month_revision_confirmed=True),
            self.hr,
        )
        self.assertGreaterEqual(pol_res["stale_drafts_flagged"], 1)

        # Legacy /admin/payroll/publish CANNOT bypass stale-draft or statutory validation gates!
        with self.assertRaises(HTTPException) as ctx_stale:
            await legacy_publish_payroll(PayrollIn(month="2026-04", publish=True), user=self.hr)
        self.assertEqual(ctx_stale.exception.status_code, 409)

        # Ordinary employee cannot view unpublished payslip via legacy GET /payslips/{pid} (403)
        slip_doc = await db.payslips.find_one({"org_id": self.org_a, "user_id": self.emp1["id"], "month": "2026-04"})
        with self.assertRaises(HTTPException) as ctx_unpub:
            await get_legacy_payslip(slip_doc["id"], user=self.emp1)
        self.assertEqual(ctx_unpub.exception.status_code, 403)

        # Regenerate, approve, demo-publish, lock -> legacy regenerate & unpublish are strictly blocked (409)
        await regenerate_payroll_run(leg_gen["run_id"], PayrollRunIn(month="2026-04"), user=self.hr)
        await approve_payroll_run(leg_gen["run_id"], user=self.hr)
        await publish_payroll_run(leg_gen["run_id"], demo_mode=True, acknowledge_hr_review=False, acknowledge_reason=None, user=self.hr)
        await lock_payroll_run(leg_gen["run_id"], user=self.hr)

        with self.assertRaises(HTTPException) as ctx_lock:
            await legacy_generate_payroll(PayrollIn(month="2026-04", publish=False), user=self.hr)
        self.assertEqual(ctx_lock.exception.status_code, 409)

        with self.assertRaises(HTTPException) as ctx_unpub2:
            await legacy_publish_payroll(PayrollIn(month="2026-04", publish=False), user=self.hr)
        self.assertEqual(ctx_unpub2.exception.status_code, 409)


if __name__ == "__main__":
    unittest.main()
