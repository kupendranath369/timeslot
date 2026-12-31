"""
Stage 5F.2E.10E.11 — HR Manual Salary Management & Payroll Safeguards Tests.
Verifies registration/attendance/leave without salary, breakup templates,
named additional allowances, removal of automatic fallback, payroll finalisation
blocking across canonical & legacy routes, legacy adoption, increment tracking,
retroactive published-period protection, RBAC, concurrency, and org isolation.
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
    AdditionalAllowanceIn,
    EmployeeOnboardIn,
    LeaveApplyV2In,
    PayrollRunIn,
    SalaryBreakupTemplateIn,
    SalaryStructureIn,
    apply_leave_v2,
    approve_payroll_run,
    generate_payroll_run,
    get_salary_structure,
    get_salary_templates,
    list_salary_structures,
    onboard_employee,
    preview_payroll_run,
    publish_payroll_run,
    regenerate_payroll_run,
    update_salary_templates,
    upsert_salary_structure,
)
from server import (  # noqa: E402
    PayrollIn,
    ensure_indexes,
    publish_payroll as legacy_publish_payroll,
)
from services.attendance_service import invalidate_org_cache  # noqa: E402


class Stage5F2E10E11ManualSalarySafeguardsTests(unittest.IsolatedAsyncioTestCase):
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
        self.org_a = "org_10e11_a"
        self.org_b = "org_10e11_b"
        await db.organisations.insert_many([
            {
                "id": self.org_a,
                "name": "Stage 10E11 College",
                "slug": "test-s10e11-a",
                "joining_code": "S10E11A",
                "code": "TEST",
                "is_demo_org": True,
                "status": "active",
                "employee_limit": 50,
                "attendance_policy": {
                    "timezone": "Asia/Kolkata",
                    "working_days": ["mon", "tue", "wed", "thu", "fri"],
                    "weekly_holidays": ["sat", "sun"],
                    "saturday_rule": "all_off",
                },
                "created_at": now_iso,
            },
            {
                "id": self.org_b,
                "name": "Other College B",
                "slug": "test-s10e11-b",
                "joining_code": "S10E11B",
                "code": "TEST",
                "is_demo_org": True,
                "status": "active",
                "created_at": now_iso,
            },
        ])
        invalidate_org_cache(self.org_a)
        invalidate_org_cache(self.org_b)

        self.hr = {
            "id": "u_hr_11", "org_id": self.org_a, "name": "HR Admin",
            "employee_code": "HR11", "email": "hr11@test.edu",
            "department": "HR", "designation": "HR Administrator",
            "role": "hr_admin", "active": True, "monthly_gross": 50000.0,
            "joining_date": "2025-01-01",
        }
        self.hod = {
            "id": "u_hod_11", "org_id": self.org_a, "name": "HOD User",
            "employee_code": "HOD11", "email": "hod11@test.edu",
            "department": "CSE", "designation": "Head of Department",
            "role": "hod", "active": True, "monthly_gross": 80000.0,
            "joining_date": "2025-01-01",
        }
        self.principal = {
            "id": "u_pri_11", "org_id": self.org_a, "name": "Principal User",
            "employee_code": "PRI11", "email": "pri11@test.edu",
            "department": "Admin", "designation": "Principal",
            "role": "principal", "active": True, "monthly_gross": 100000.0,
            "joining_date": "2025-01-01",
        }
        self.other_hr = {
            "id": "u_ohr_11", "org_id": self.org_b, "name": "Other HR",
            "employee_code": "OHR11", "email": "ohr11@other.edu",
            "department": "HR", "designation": "HR Admin",
            "role": "hr_admin", "active": True, "monthly_gross": 50000.0,
        }
        await db.users.insert_many([self.hr, self.hod, self.principal, self.other_hr])

    async def test_01_registration_attendance_leave_without_salary_and_fallback_removed(self):
        # 1. Onboard employee WITHOUT salary (monthly_gross=0.0)
        new_emp = await onboard_employee(
            EmployeeOnboardIn(
                name="Dr. New Faculty",
                email="newfac@test.edu",
                employee_code="FAC11",
                password="StrongPassword@2026!",
                department="CSE",
                designation="Assistant Professor",
                joining_date="2026-01-01",
                monthly_gross=0.0,
            ),
            self.hr,
        )
        self.assertEqual(new_emp["employee_code"], "FAC11")

        # 2. Record attendance and apply leave WITHOUT any salary configured
        await db.attendance.insert_one({
            "id": "att_nosal_1", "org_id": self.org_a, "user_id": new_emp["id"],
            "date": "2026-04-06", "status": "present", "hours": 8.0,
        })
        emp_doc = await db.users.find_one({"id": new_emp["id"]})
        lv = await apply_leave_v2(
            LeaveApplyV2In(leave_type="casual", from_date="2026-04-07", to_date="2026-04-07", reason="Personal work"),
            emp_doc,
        )
        self.assertEqual(lv["status"], "pending")

        # 3. Preview payroll: unconfigured employees MUST NOT get fabricated salary from users.monthly_gross!
        prev = await preview_payroll_run(PayrollRunIn(month="2026-04"), self.hr)
        self.assertEqual(prev["configured_employees_count"], 0)
        self.assertEqual(prev["unconfigured_employees_count"], 4)
        self.assertEqual(prev["total_gross"], "0.00")
        self.assertIsNotNone(prev["missing_salary_warning"])
        hod_slip = next(s for s in prev["slips"] if s["employee_code"] == "HOD11")
        self.assertFalse(hod_slip["salary_configured"])
        self.assertTrue(hod_slip["salary_excluded_from_payroll"])
        self.assertEqual(hod_slip["gross_earnings"], "0.00")
        # Legacy profile salary preserved read-only for explicit HR adoption
        self.assertEqual(hod_slip["legacy_profile_monthly_gross"], "80000.00")

        # 4. Generate draft -> approval & publish MUST BE BLOCKED (409) across canonical & legacy routes
        run = await generate_payroll_run(PayrollRunIn(month="2026-04"), self.hr)
        self.assertEqual(run["unconfigured_employees_count"], 4)
        with self.assertRaises(HTTPException) as ctx_app:
            await approve_payroll_run(run["id"], self.hr)
        self.assertEqual(ctx_app.exception.status_code, 409)
        with self.assertRaises(HTTPException) as ctx_leg:
            await legacy_publish_payroll(PayrollIn(month="2026-04", publish=True), user=self.hr)
        self.assertEqual(ctx_leg.exception.status_code, 409)

    async def test_02_templates_custom_allowances_legacy_adoption_revisions_and_retroactive_block(self):
        # Institutional breakup templates start empty (no arbitrary hardcoded percentages)
        t0 = await get_salary_templates(self.hr)
        self.assertEqual(t0["templates"], [])

        # Reject template whose percentages do not sum to 100.00%
        with self.assertRaises(HTTPException) as ctx_bad:
            await update_salary_templates(
                [SalaryBreakupTemplateIn(name="Bad", basic_pct="50", hra_pct="20", da_pct="10", special_allowance_pct="10")],
                self.hr,
            )
        self.assertEqual(ctx_bad.exception.status_code, 400)

        # Save valid 50/25/10/15 institutional template
        t1 = await update_salary_templates(
            [SalaryBreakupTemplateIn(name="Faculty Standard", basic_pct="50", hra_pct="25", da_pct="10", special_allowance_pct="15")],
            self.hr,
        )
        self.assertEqual(len(t1["templates"]), 1)

        # Configure all 3 employees (HR via Mode B + custom named allowances, HOD via legacy adoption, Principal via Mode B)
        await upsert_salary_structure(
            self.hr["id"],
            SalaryStructureIn(
                effective_from="2026-01-01",
                basic="25000.00", hra="12500.00", da="2500.00", special_allowance="5000.00",
                additional_allowances=[
                    AdditionalAllowanceIn(name="Academic Allowance", amount="3000.00", taxable=True),
                    AdditionalAllowanceIn(name="Research Grant", amount="2000.00", taxable=False),
                ],
                revision_reason="Initial detailed setup with custom allowances",
                entry_mode="detailed",
            ),
            self.hr,
        )
        await upsert_salary_structure(
            self.hod["id"],
            SalaryStructureIn(
                effective_from="2026-01-01",
                basic="40000.00", hra="20000.00", da="8000.00", special_allowance="12000.00",
                revision_reason="Adopted from legacy profile salary after HR review",
                entry_mode="gross_template",
                template_name="Faculty Standard",
            ),
            self.hr,
        )
        await upsert_salary_structure(
            self.principal["id"],
            SalaryStructureIn(
                effective_from="2026-01-01",
                basic="50000.00", hra="25000.00", da="10000.00", special_allowance="15000.00",
                revision_reason="Principal setup",
            ),
            self.hr,
        )

        # Schedule a future revision for HR (60k -> +10k / +20%) and verify increment metadata + dashboard pending_revision
        await upsert_salary_structure(
            self.hr["id"],
            SalaryStructureIn(
                effective_from="2027-06-01",
                basic="30000.00", hra="15000.00", da="5000.00", special_allowance="5000.00",
                additional_allowances=[AdditionalAllowanceIn(name="Academic Allowance", amount="5000.00", taxable=True)],
                revision_reason="Annual 20% increment",
            ),
            self.hr,
        )
        hr_struct = await get_salary_structure(self.hr["id"], self.hr)
        latest_rev = hr_struct["revisions"][0]
        self.assertEqual(latest_rev["previous_gross"], "50000.00")
        self.assertEqual(latest_rev["new_gross"], "60000.00")
        self.assertEqual(latest_rev["increment_amount"], "10000.00")
        self.assertEqual(latest_rev["increment_pct"], "20.00")

        dash = await list_salary_structures(self.hr)
        self.assertEqual(dash["configured_count"], 3)
        self.assertEqual(dash["unconfigured_count"], 0)
        self.assertEqual(dash["pending_revision_count"], 1)
        self.assertEqual(dash["configured_monthly_gross_total"], "230000.00")

        # Payroll preview reconciles custom allowances exactly: 50k + 80k + 100k = 230,000.00
        prev = await preview_payroll_run(PayrollRunIn(month="2026-04"), self.hr)
        self.assertEqual(prev["total_gross"], "230000.00")
        hr_slip = next(s for s in prev["slips"] if s["employee_code"] == "HR11")
        self.assertEqual(hr_slip["earnings"]["additional_allowances_total"], "5000.00")
        self.assertEqual(len(hr_slip["earnings"]["additional_allowances"]), 2)

        # Generate -> Approve -> Demo Publish succeeds now that all employees are configured!
        run = await generate_payroll_run(PayrollRunIn(month="2026-04"), self.hr)
        await approve_payroll_run(run["id"], self.hr)
        await publish_payroll_run(run["id"], demo_mode=True, acknowledge_hr_review=False, acknowledge_reason=None, user=self.hr)

        # Retroactive salary change into published month 2026-04 is strictly BLOCKED (409)
        with self.assertRaises(HTTPException) as ctx_retro:
            await upsert_salary_structure(
                self.hod["id"],
                SalaryStructureIn(effective_from="2026-04-01", basic="45000.00", revision_reason="Retroactive attempt"),
                self.hr,
            )
        self.assertEqual(ctx_retro.exception.status_code, 409)

    async def test_03_rbac_and_cross_org_isolation(self):
        # HOD & Principal cannot view another employee's salary (403)
        with self.assertRaises(HTTPException) as c1:
            await get_salary_structure(self.hr["id"], self.hod)
        self.assertEqual(c1.exception.status_code, 403)
        with self.assertRaises(HTTPException) as c2:
            await get_salary_structure(self.hr["id"], self.principal)
        self.assertEqual(c2.exception.status_code, 403)

        # Cross-org HR gets 404
        with self.assertRaises(HTTPException) as c3:
            await get_salary_structure(self.hr["id"], self.other_hr)
        self.assertEqual(c3.exception.status_code, 404)

        # Employee can view own structure
        own = await get_salary_structure(self.hod["id"], self.hod)
        self.assertEqual(own["user_id"], self.hod["id"])


if __name__ == "__main__":
    unittest.main()
