"""
Stage 5F.2E.10E.7 — Employee Salary Structure & Payroll Reconciliation Regression Tests.
Uses synthetic disposable test data (Assistant Professor 40k, HOD 80k, HR Admin 50k, Principal 100k = 270k)
on isolated localhost MongoDB.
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
    SalaryStructureIn,
    approve_payroll_run,
    generate_payroll_run,
    get_salary_structure,
    list_salary_structures,
    preview_payroll_run,
    publish_payroll_run,
    regenerate_payroll_run,
    upsert_salary_structure,
)
from server import ensure_indexes  # noqa: E402


class Stage5F2E10E7SalaryPayrollTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        db.client._io_loop = asyncio.get_running_loop()
        if "prod" in db.name.lower() or "staging" in db.name.lower():
            raise RuntimeError(f"Refusing to run on non-test DB: {db.name}")
        for coll in (
            "organisations", "users", "salary_structures", "salary_revisions",
            "payroll_runs", "payslips", "attendance", "leaves", "audit_logs",
        ):
            await db[coll].delete_many({})
        await ensure_indexes()

        now_iso = datetime.now(timezone.utc).isoformat()
        self.org_a = "org_10e7_a"
        self.org_b = "org_10e7_b"
        await db.organisations.insert_many([
            {
                "id": self.org_a,
                "name": "Stage 10E7 Synthetic College",
                "slug": "test-s10e7-a",
                "joining_code": "S10E7A",
                "code": "TEST",
                "is_demo_org": True,
                "status": "active",
                "attendance_policy": {
                    "timezone": "Asia/Kolkata",
                    "overtime_payout_mode": "approved_only",
                    "overtime_hourly_multiplier": "1.50",
                    "comp_off_enabled": True,
                },
                "created_at": now_iso,
            },
            {
                "id": self.org_b,
                "name": "Other Synthetic College",
                "slug": "test-s10e7-b",
                "joining_code": "S10E7B",
                "code": "TEST",
                "is_demo_org": True,
                "status": "active",
                "created_at": now_iso,
            },
        ])

        self.emp_ap = {
            "id": "u_emp5d01", "org_id": self.org_a, "name": "Anita Sharma",
            "employee_code": "EMP5D01", "email": "emp5d01@test.edu",
            "department": "CSE", "designation": "Assistant Professor",
            "role": "employee", "active": True, "monthly_gross": 40000.0,
        }
        self.emp_hod = {
            "id": "u_hod5d01", "org_id": self.org_a, "name": "Dr. Rajesh Rao",
            "employee_code": "HOD5D01", "email": "hod5d01@test.edu",
            "department": "CSE", "designation": "Head of Department",
            "role": "hod", "active": True, "monthly_gross": 80000.0,
        }
        self.emp_hr = {
            "id": "u_hr5d01", "org_id": self.org_a, "name": "Meera Nair",
            "employee_code": "HR5D01", "email": "hr5d01@test.edu",
            "department": "HR", "designation": "HR Administrator",
            "role": "hr_admin", "active": True, "monthly_gross": 50000.0,
        }
        self.emp_pri = {
            "id": "u_pri5d01", "org_id": self.org_a, "name": "Dr. Suresh Iyer",
            "employee_code": "PRI5D01", "email": "pri5d01@test.edu",
            "department": "Administration", "designation": "Principal",
            "role": "principal", "active": True, "monthly_gross": 100000.0,
        }
        self.other_hr = {
            "id": "u_other_hr", "org_id": self.org_b, "name": "Other HR",
            "employee_code": "OHR01", "email": "ohr@other.edu",
            "department": "HR", "designation": "HR Admin",
            "role": "hr_admin", "active": True, "monthly_gross": 60000.0,
        }
        await db.users.insert_many([
            self.emp_ap, self.emp_hod, self.emp_hr, self.emp_pri, self.other_hr,
        ])

    async def _seed_four_synthetic_salaries(self, eff: str = "2026-04-01"):
        specs = [
            (self.emp_ap["id"], "20000.00", "10000.00", "4000.00", "6000.00", "AP initial setup"),     # 40,000
            (self.emp_hod["id"], "40000.00", "20000.00", "10000.00", "10000.00", "HOD initial setup"),  # 80,000
            (self.emp_hr["id"], "25000.00", "12500.00", "5000.00", "7500.00", "HR initial setup"),      # 50,000
            (self.emp_pri["id"], "50000.00", "25000.00", "10000.00", "15000.00", "Principal setup"),    # 100,000
        ]
        for uid, b, h, d, s, rsn in specs:
            await upsert_salary_structure(
                uid,
                SalaryStructureIn(
                    effective_from=eff,
                    basic=b,
                    hra=h,
                    da=d,
                    special_allowance=s,
                    revision_reason=rsn,
                ),
                self.emp_hr,
            )

    async def test_01_unconfigured_salary_returns_not_configured_without_fabricated_values(self):
        res = await get_salary_structure(self.emp_ap["id"], self.emp_hr)
        self.assertFalse(res["configured"])
        self.assertIsNone(res["structure"])
        self.assertEqual(res["version"], 0)
        self.assertEqual(res["revisions"], [])
        self.assertEqual(res["user_id"], self.emp_ap["id"])

    async def test_02_four_synthetic_employees_distinct_salaries_and_270k_reconciliation(self):
        await self._seed_four_synthetic_salaries("2026-04-01")

        # Verify each employee returns distinct saved structure
        ap = await get_salary_structure(self.emp_ap["id"], self.emp_hr)
        hod = await get_salary_structure(self.emp_hod["id"], self.emp_hr)
        hr = await get_salary_structure(self.emp_hr["id"], self.emp_hr)
        pri = await get_salary_structure(self.emp_pri["id"], self.emp_hr)

        self.assertEqual(ap["structure"]["fixed_monthly_gross"], "40000.00")
        self.assertEqual(hod["structure"]["fixed_monthly_gross"], "80000.00")
        self.assertEqual(hr["structure"]["fixed_monthly_gross"], "50000.00")
        self.assertEqual(pri["structure"]["fixed_monthly_gross"], "100000.00")

        # Org summary combined configured monthly gross == 270,000.00
        summary = await list_salary_structures(self.emp_hr)
        self.assertEqual(summary["configured_count"], 4)
        self.assertEqual(summary["unconfigured_count"], 0)
        self.assertEqual(summary["configured_monthly_gross_total"], "270000.00")

        # Payroll preview reconciles exactly to 270,000.00 gross and sum of employee rows
        preview = await preview_payroll_run(PayrollRunIn(month="2026-12"), self.emp_hr)
        self.assertEqual(preview["configured_monthly_gross_total"], "270000.00")
        self.assertEqual(preview["total_gross"], "270000.00")
        row_gross = sum((Decimal(s["gross_earnings"]) for s in preview["slips"]), Decimal("0.00"))
        row_ded = sum((Decimal(s["total_deductions"]) for s in preview["slips"]), Decimal("0.00"))
        row_net = sum((Decimal(s["net_pay_str"]) for s in preview["slips"]), Decimal("0.00"))
        self.assertEqual(str(row_gross), preview["total_gross"])
        self.assertEqual(str(row_ded), preview["total_deductions"])
        self.assertEqual(str(row_net), preview["total_net"])
        self.assertEqual(row_gross - row_ded, row_net)

    async def test_03_future_historical_and_mid_month_effective_dates(self):
        await self._seed_four_synthetic_salaries("2026-04-01")
        # Mid-month revision for EMP5D01 effective 2026-12-16 -> 45,000
        await upsert_salary_structure(
            self.emp_ap["id"],
            SalaryStructureIn(
                effective_from="2026-12-16",
                basic="22500.00", hra="11250.00", da="4500.00", special_allowance="6750.00",
                revision_reason="Mid-month promotion",
            ),
            self.emp_hr,
        )
        # Future revision for HOD5D01 effective 2027-03-01 -> 90,000 (must NOT overwrite 2026-12!)
        fut_res = await upsert_salary_structure(
            self.emp_hod["id"],
            SalaryStructureIn(
                effective_from="2027-03-01",
                basic="45000.00", hra="22500.00", da="11250.00", special_allowance="11250.00",
                revision_reason="FY27 increment",
            ),
            self.emp_hr,
        )
        self.assertTrue(fut_res["future_scheduled"])

        # Historical month 2026-10 uses 2026-04-01 (AP=40k, HOD=80k -> total 270k)
        hist = await preview_payroll_run(PayrollRunIn(month="2026-10"), self.emp_hr)
        self.assertEqual(hist["total_gross"], "270000.00")

        # Dec 2026 (31 days): AP prorated 15/31 of 40k + 16/31 of 45k = 42,580.64; others 230k -> 272,580.64
        dec = await preview_payroll_run(PayrollRunIn(month="2026-12"), self.emp_hr)
        self.assertEqual(dec["total_gross"], "272580.64")
        ap_slip = next(s for s in dec["slips"] if s["user_id"] == self.emp_ap["id"])
        self.assertTrue(ap_slip["mid_month_revision"])
        self.assertEqual(ap_slip["applicable_effective_from"], "2026-12-16")
        self.assertEqual(len(ap_slip["salary_periods"]), 2)

        # March 2027 picks up HOD future revision (90k) + AP (45k) -> total 285k
        mar = await preview_payroll_run(PayrollRunIn(month="2027-03"), self.emp_hr)
        self.assertEqual(mar["total_gross"], "285000.00")

    async def test_04_salary_change_invalidates_draft_and_protects_published_payroll(self):
        await self._seed_four_synthetic_salaries("2026-04-01")
        run = await generate_payroll_run(PayrollRunIn(month="2026-12"), self.emp_hr)
        self.assertEqual(run["total_gross"], "270000.00")

        # Update AP salary from 40k to 46k -> draft must become stale
        upd = await upsert_salary_structure(
            self.emp_ap["id"],
            SalaryStructureIn(
                effective_from="2026-12-01",
                basic="23000.00", hra="11500.00", da="4500.00", special_allowance="7000.00",
                revision_reason="Correction before approval",
            ),
            self.emp_hr,
        )
        self.assertEqual(upd["stale_drafts_flagged"], 1)

        # Preview highlights draft diff (-6000) and stale status
        prev = await preview_payroll_run(PayrollRunIn(month="2026-12"), self.emp_hr)
        self.assertEqual(prev["total_gross"], "276000.00")
        self.assertTrue(prev["existing_run"]["stale_draft"])
        self.assertEqual(prev["draft_diff_gross"], "-6000.00")

        # Approving stale draft is blocked (409)
        with self.assertRaises(HTTPException) as ctx:
            await approve_payroll_run(run["id"], self.emp_hr)
        self.assertEqual(ctx.exception.status_code, 409)

        # Regenerate brings draft back in sync
        regen = await regenerate_payroll_run(run["id"], PayrollRunIn(month="2026-12"), self.emp_hr)
        self.assertEqual(regen["total_gross"], "276000.00")
        self.assertFalse(regen["stale_draft"])

        # Approve & demo-publish; subsequent salary edit must NOT mutate published run/payslips
        await approve_payroll_run(run["id"], self.emp_hr)
        await publish_payroll_run(run["id"], demo_mode=True, acknowledge_hr_review=False, acknowledge_reason=None, user=self.emp_hr)

        # Retroactive salary edit into published month 2026-12 is strictly blocked (409)
        with self.assertRaises(HTTPException) as ctx_retro:
            await upsert_salary_structure(
                self.emp_ap["id"],
                SalaryStructureIn(
                    effective_from="2026-12-01",
                    basic="30000.00", hra="15000.00", da="5000.00", special_allowance="5000.00",
                    revision_reason="Post-publish attempt",
                ),
                self.emp_hr,
            )
        self.assertEqual(ctx_retro.exception.status_code, 409)
        pub_run = await db.payroll_runs.find_one({"id": run["id"]})
        self.assertEqual(pub_run["total_gross"], "276000.00")
        with self.assertRaises(HTTPException) as ctx2:
            await regenerate_payroll_run(run["id"], PayrollRunIn(month="2026-12"), self.emp_hr)
        self.assertEqual(ctx2.exception.status_code, 409)

    async def test_05_overtime_and_comp_off_reconciliation(self):
        await self._seed_four_synthetic_salaries("2026-04-01")
        # Add 2h approved OT and 2h pending OT for EMP5D01, plus 1 approved Comp-Off day
        await db.attendance.insert_many([
            {
                "id": "att_ot_1", "org_id": self.org_a, "user_id": self.emp_ap["id"],
                "date": "2026-12-10", "overtime_hours": 2.0,
                "overtime_approval_status": "approved", "approved_overtime_hours": 2.0,
            },
            {
                "id": "att_ot_2", "org_id": self.org_a, "user_id": self.emp_ap["id"],
                "date": "2026-12-11", "overtime_hours": 2.0,
                "overtime_approval_status": "pending",
            },
        ])
        await db.leaves.insert_one({
            "id": "lv_co_1", "org_id": self.org_a, "user_id": self.emp_ap["id"],
            "leave_type": "comp_off", "status": "approved", "from_date": "2026-12-15", "to_date": "2026-12-15", "days": 1.0,
        })
        prev = await preview_payroll_run(PayrollRunIn(month="2026-12"), self.emp_hr)
        ap_slip = next(s for s in prev["slips"] if s["user_id"] == self.emp_ap["id"])
        self.assertEqual(ap_slip["payable_overtime_hours"], 2.0)
        self.assertEqual(ap_slip["pending_overtime_hours"], 2.0)
        self.assertEqual(ap_slip["comp_off_days_used"], 1.0)
        self.assertEqual(ap_slip["lop_days"], 0.0)
        self.assertGreater(Decimal(ap_slip["earnings"]["overtime_pay"]), Decimal("0.00"))
        self.assertEqual(prev["total_overtime_pay"], ap_slip["earnings"]["overtime_pay"])

    async def test_06_security_validation_and_optimistic_concurrency(self):
        await self._seed_four_synthetic_salaries("2026-04-01")

        # Ordinary employee cannot view another employee's salary (403)
        with self.assertRaises(HTTPException) as ctx:
            await get_salary_structure(self.emp_hod["id"], self.emp_ap)
        self.assertEqual(ctx.exception.status_code, 403)

        # Cross-org HR cannot view or update another org's employee (404)
        with self.assertRaises(HTTPException) as ctx2:
            await get_salary_structure(self.emp_ap["id"], self.other_hr)
        self.assertEqual(ctx2.exception.status_code, 404)

        # Negative / non-numeric monetary values rejected (400)
        with self.assertRaises(HTTPException) as ctx3:
            await upsert_salary_structure(
                self.emp_ap["id"],
                SalaryStructureIn(effective_from="2026-12-01", basic="-500.00"),
                self.emp_hr,
            )
        self.assertEqual(ctx3.exception.status_code, 400)
        with self.assertRaises(HTTPException) as ctx4:
            await upsert_salary_structure(
                self.emp_ap["id"],
                SalaryStructureIn(effective_from="2026-12-01", basic="abc"),
                self.emp_hr,
            )
        self.assertEqual(ctx4.exception.status_code, 400)

        # Optimistic concurrency rejects stale expected_version (409)
        cur = await get_salary_structure(self.emp_ap["id"], self.emp_hr)
        ver = cur["version"]
        await upsert_salary_structure(
            self.emp_ap["id"],
            SalaryStructureIn(effective_from="2026-12-01", basic="21000.00", expected_version=ver),
            self.emp_hr,
        )
        with self.assertRaises(HTTPException) as ctx5:
            await upsert_salary_structure(
                self.emp_ap["id"],
                SalaryStructureIn(effective_from="2026-12-01", basic="22000.00", expected_version=ver),
                self.emp_hr,
            )
        self.assertEqual(ctx5.exception.status_code, 409)


if __name__ == "__main__":
    unittest.main()
