"""
Stage 5F.2E.10E.12H — Backend Payroll Integrity & Salary Revision Safeguards Tests.
Runs strictly against disposable localhost MongoDB with synthetic data only.
"""
from __future__ import annotations

import asyncio
from datetime import datetime, timezone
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
    EmployeeExitIn,
    EmployeeOnboardIn,
    PayrollRunIn,
    SalaryStructureIn,
    approve_payroll_run,
    exit_employee,
    generate_payroll_run,
    get_salary_structure,
    lock_payroll_run,
    onboard_employee,
    publish_payroll_run,
    regenerate_payroll_run,
    upsert_salary_structure,
)
from server import ensure_indexes  # noqa: E402
from services.attendance_service import invalidate_org_cache  # noqa: E402


class Stage5F2E10E12HPayrollIntegrityTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        db.client._io_loop = asyncio.get_running_loop()
        if "prod" in db.name.lower() or "staging" in db.name.lower():
            raise RuntimeError(f"Refusing to run on non-test DB: {db.name}")
        for coll in (
            "organisations", "users", "salary_structures", "salary_revisions",
            "payroll_runs", "payslips", "attendance", "leaves", "holidays", "audit_logs", "assets",
        ):
            await db[coll].delete_many({})
        await ensure_indexes()

        now_iso = datetime.now(timezone.utc).isoformat()
        self.org_a = "org_12h_a"
        self.org_b = "org_12h_b"
        await db.organisations.insert_many([
            {
                "id": self.org_a,
                "name": "Stage 12H College A",
                "slug": "test-12h-a",
                "joining_code": "S12HA",
                "code": "TEST",
                "is_demo_org": True,
                "status": "active",
                "employee_limit": 50,
                "attendance_policy": {"timezone": "Asia/Kolkata"},
                "created_at": now_iso,
            },
            {
                "id": self.org_b,
                "name": "Stage 12H College B",
                "slug": "test-12h-b",
                "joining_code": "S12HB",
                "code": "TEST",
                "is_demo_org": True,
                "status": "active",
                "employee_limit": 50,
                "attendance_policy": {"timezone": "Asia/Kolkata"},
                "created_at": now_iso,
            },
        ])
        invalidate_org_cache(self.org_a)
        invalidate_org_cache(self.org_b)

        self.hr = {
            "id": "u_hr_12h", "org_id": self.org_a, "name": "HR Admin",
            "employee_code": "HR12H", "email": "hr12h@test.edu",
            "department": "HR", "designation": "HR Admin",
            "role": "hr_admin", "active": True, "joining_date": "2025-01-01",
        }
        self.emp1 = {
            "id": "u_emp1_12h", "org_id": self.org_a, "name": "Emp One",
            "employee_code": "E12H1", "email": "e1@test.edu",
            "department": "CSE", "designation": "Faculty",
            "role": "employee", "active": True, "joining_date": "2025-01-01",
        }
        self.other_hr = {
            "id": "u_ohr_12h", "org_id": self.org_b, "name": "Other HR",
            "employee_code": "OHR12H", "email": "ohr12h@other.edu",
            "department": "HR", "designation": "HR Admin",
            "role": "hr_admin", "active": True, "joining_date": "2025-01-01",
        }
        await db.users.insert_many([self.hr, self.emp1, self.other_hr])

    async def test_01_exact_duplicate_reordered_allowances_future_duplicate_and_concurrent_race(self):
        base_payload = SalaryStructureIn(
            effective_from="2026-01-01",
            basic="25000.00", hra="12000.00", da="3000.00", special_allowance="5000.00",
            additional_allowances=[
                AdditionalAllowanceIn(name="Academic", amount="3000.00", taxable=True),
                AdditionalAllowanceIn(name="Travel", amount="2000.00", taxable=False),
            ],
            revision_reason="Initial structure",
        )
        r0 = await upsert_salary_structure(self.emp1["id"], base_payload, self.hr)
        self.assertEqual(r0["change_type"], "initial")
        await upsert_salary_structure(
            self.hr["id"],
            SalaryStructureIn(effective_from="2026-01-01", basic="30000.00", hra="15000.00", special_allowance="5000.00"),
            self.hr,
        )

        # Generate a valid payroll draft — rejected duplicates MUST NOT invalidate it
        run = await generate_payroll_run(PayrollRunIn(month="2026-04"), self.hr)
        rev_cnt_before = await db.salary_revisions.count_documents({"org_id": self.org_a, "user_id": self.emp1["id"]})
        audit_cnt_before = await db.audit_logs.count_documents({"org_id": self.org_a, "action": "upsert_salary_structure", "entity_id": self.emp1["id"]})

        # 1. Exact duplicate rejected (409)
        with self.assertRaises(HTTPException) as ctx1:
            await upsert_salary_structure(self.emp1["id"], base_payload, self.hr)
        self.assertEqual(ctx1.exception.status_code, 409)
        self.assertIn("No salary structure changes detected", ctx1.exception.detail)

        # 2. Reordered equivalent allowances & "25000" vs "25000.00" rejected as duplicate (409)
        reordered = SalaryStructureIn(
            effective_from="2026-01-01",
            basic="25000", hra="12000", da="3000", special_allowance="5000",
            additional_allowances=[
                AdditionalAllowanceIn(name="Travel", amount="2000", taxable=False),
                AdditionalAllowanceIn(name="Academic", amount="3000.0", taxable=True),
            ],
            revision_reason="Different reason only",
        )
        with self.assertRaises(HTTPException) as ctx2:
            await upsert_salary_structure(self.emp1["id"], reordered, self.hr)
        self.assertEqual(ctx2.exception.status_code, 409)

        # Confirm zero revision churn, zero audit churn, and draft still valid (not stale)
        self.assertEqual(await db.salary_revisions.count_documents({"org_id": self.org_a, "user_id": self.emp1["id"]}), rev_cnt_before)
        self.assertEqual(await db.audit_logs.count_documents({"org_id": self.org_a, "action": "upsert_salary_structure", "entity_id": self.emp1["id"]}), audit_cnt_before)
        run_after = await db.payroll_runs.find_one({"id": run["id"]})
        self.assertFalse(bool(run_after.get("stale_draft")))

        # 3. Future-dated revision & duplicate of scheduled future revision rejected (409)
        fut = SalaryStructureIn(effective_from="2027-06-01", basic="30000.00", hra="15000.00", da="5000.00", special_allowance="10000.00")
        rf = await upsert_salary_structure(self.emp1["id"], fut, self.hr)
        self.assertTrue(rf["future_scheduled"])
        with self.assertRaises(HTTPException) as ctx3:
            await upsert_salary_structure(self.emp1["id"], fut, self.hr)
        self.assertEqual(ctx3.exception.status_code, 409)

        # 4. Concurrent identical submissions: exactly 1 succeeds, remaining fail with 409
        upd_payload = SalaryStructureIn(effective_from="2026-04-01", basic="28000.00", hra="14000.00", da="3000.00", special_allowance="10000.00")
        results = await asyncio.gather(
            *[upsert_salary_structure(self.emp1["id"], upd_payload, self.hr) for _ in range(5)],
            return_exceptions=True,
        )
        ok_count = sum(1 for r in results if isinstance(r, dict))
        conflict_count = sum(1 for r in results if isinstance(r, HTTPException) and r.status_code == 409)
        self.assertEqual(ok_count, 1)
        self.assertEqual(conflict_count, 4)

    async def test_02_legitimate_structural_revisions_increment_and_decrement(self):
        await upsert_salary_structure(
            self.emp1["id"],
            SalaryStructureIn(
                effective_from="2026-01-01", basic="25000.00", hra="15000.00", da="5000.00", special_allowance="5000.00",
                additional_allowances=[AdditionalAllowanceIn(name="Academic", amount="5000.00", taxable=True)],
                epf_applicable=True,
            ),
            self.hr,
        )
        # Zero-increment Basic/HRA redistribution (still 55,000)
        s1 = await upsert_salary_structure(
            self.emp1["id"],
            SalaryStructureIn(
                effective_from="2026-01-01", basic="20000.00", hra="20000.00", da="5000.00", special_allowance="5000.00",
                additional_allowances=[AdditionalAllowanceIn(name="Academic", amount="5000.00", taxable=True)],
                epf_applicable=True,
            ),
            self.hr,
        )
        self.assertEqual(s1["change_type"], "structural_revision")
        self.assertEqual(s1["changed_fields"], ["basic", "hra"])

        # Allowance taxability toggle (same gross)
        s2 = await upsert_salary_structure(
            self.emp1["id"],
            SalaryStructureIn(
                effective_from="2026-01-01", basic="20000.00", hra="20000.00", da="5000.00", special_allowance="5000.00",
                additional_allowances=[AdditionalAllowanceIn(name="Academic", amount="5000.00", taxable=False)],
                epf_applicable=True,
            ),
            self.hr,
        )
        self.assertEqual(s2["change_type"], "structural_revision")
        self.assertEqual(s2["changed_fields"], ["additional_allowances"])

        # Statutory applicability toggle (same gross)
        s3 = await upsert_salary_structure(
            self.emp1["id"],
            SalaryStructureIn(
                effective_from="2026-01-01", basic="20000.00", hra="20000.00", da="5000.00", special_allowance="5000.00",
                additional_allowances=[AdditionalAllowanceIn(name="Academic", amount="5000.00", taxable=False)],
                epf_applicable=False,
            ),
            self.hr,
        )
        self.assertEqual(s3["change_type"], "structural_revision")
        self.assertEqual(s3["changed_fields"], ["epf_applicable"])

        # Increment & decrement
        inc = await upsert_salary_structure(
            self.emp1["id"],
            SalaryStructureIn(effective_from="2026-04-01", basic="35000.00", hra="15000.00", da="5000.00", special_allowance="10000.00"),
            self.hr,
        )
        self.assertEqual(inc["change_type"], "increment")
        dec = await upsert_salary_structure(
            self.emp1["id"],
            SalaryStructureIn(effective_from="2026-05-01", basic="30000.00", hra="15000.00", da="5000.00", special_allowance="10000.00"),
            self.hr,
        )
        self.assertEqual(dec["change_type"], "decrement")

    async def test_03_employment_draft_invalidation_same_count_substitution_and_lock_safety(self):
        for uid in (self.hr["id"], self.emp1["id"]):
            await upsert_salary_structure(
                uid,
                SalaryStructureIn(effective_from="2026-01-01", basic="25000.00", hra="12500.00", da="5000.00", special_allowance="7500.00"),
                self.hr,
            )

        run_apr = await generate_payroll_run(PayrollRunIn(month="2026-04"), self.hr)
        run_jun = await generate_payroll_run(PayrollRunIn(month="2026-06"), self.hr)

        # 1. Locking unpublished draft is strictly rejected (400)
        with self.assertRaises(HTTPException) as ctx_lock_draft:
            await lock_payroll_run(run_apr["id"], self.hr)
        self.assertEqual(ctx_lock_draft.exception.status_code, 400)

        # 2. Onboard employee joining in 2026-06 -> invalidates 2026-06 draft ONLY; 2026-04 stays valid!
        new_jun = await onboard_employee(
            EmployeeOnboardIn(
                name="June Joiner", email="jun@test.edu", employee_code="EJUN1",
                password="StrongPassword@2026!", department="CSE", designation="Faculty",
                joining_date="2026-06-01", monthly_gross=0.0,
            ),
            self.hr,
        )
        r_apr = await db.payroll_runs.find_one({"id": run_apr["id"]})
        r_jun = await db.payroll_runs.find_one({"id": run_jun["id"]})
        self.assertFalse(bool(r_apr.get("stale_draft")))
        self.assertTrue(bool(r_jun.get("stale_draft")))
        self.assertEqual(r_jun.get("stale_reason"), "employee_onboarded")

        # Cross-org onboarding does NOT affect Org A's 2026-04 draft
        await onboard_employee(
            EmployeeOnboardIn(
                name="Org B Emp", email="ob@other.edu", employee_code="EOB1",
                password="StrongPassword@2026!", department="CSE", designation="Faculty",
                joining_date="2026-01-01", monthly_gross=0.0,
            ),
            self.other_hr,
        )
        r_apr_b = await db.payroll_runs.find_one({"id": run_apr["id"]})
        self.assertFalse(bool(r_apr_b.get("stale_draft")))

        # 3. Same-count employee substitution (swap emp1 out, swap emp2 in — same count=2, stale_draft artificially False)
        await db.users.update_one({"id": self.emp1["id"]}, {"$set": {"active": False, "last_working_day": "2026-03-31"}})
        await db.users.insert_one({
            "id": "u_sub_12h", "org_id": self.org_a, "name": "Sub Emp",
            "employee_code": "ESUB1", "email": "sub@test.edu", "department": "CSE",
            "designation": "Faculty", "role": "employee", "active": True, "joining_date": "2026-01-01",
        })
        await db.salary_structures.insert_one({
            "id": "st_sub", "org_id": self.org_a, "user_id": "u_sub_12h", "effective_from": "2026-01-01",
            "basic": "25000.00", "hra": "12500.00", "da": "5000.00", "special_allowance": "7500.00",
            "other_earnings": "0.00", "epf_applicable": True, "esi_applicable": True, "pt_applicable": True,
            "fixed_monthly_gross": "50000.00", "version": 1,
        })
        with self.assertRaises(HTTPException) as ctx_sub:
            await approve_payroll_run(run_apr["id"], self.hr)
        self.assertEqual(ctx_sub.exception.status_code, 409)
        self.assertIn("out of sync", ctx_sub.exception.detail)

        # 4. Regenerate -> Approve -> Lock BEFORE Publish rejected (400) -> Publish -> Lock succeeds!
        await regenerate_payroll_run(run_apr["id"], PayrollRunIn(month="2026-04"), self.hr)
        await approve_payroll_run(run_apr["id"], self.hr)
        with self.assertRaises(HTTPException) as ctx_lock_unpub:
            await lock_payroll_run(run_apr["id"], self.hr)
        self.assertEqual(ctx_lock_unpub.exception.status_code, 400)

        await publish_payroll_run(run_apr["id"], demo_mode=True, acknowledge_hr_review=False, acknowledge_reason=None, user=self.hr)
        lk = await lock_payroll_run(run_apr["id"], self.hr)
        self.assertTrue(lk["locked"])

        # 5. Exit employee in 2026-06 invalidates 2026-06 draft, NEVER modifies locked 2026-04 run!
        await exit_employee(
            new_jun["id"],
            EmployeeExitIn(exit_type="resignation", last_working_day="2026-06-15", exit_reason="Relocation"),
            self.hr,
        )
        r_apr_locked = await db.payroll_runs.find_one({"id": run_apr["id"]})
        self.assertTrue(r_apr_locked["locked"])
        self.assertTrue(r_apr_locked["published"])
        self.assertFalse(bool(r_apr_locked.get("stale_draft")))


if __name__ == "__main__":
    unittest.main()
