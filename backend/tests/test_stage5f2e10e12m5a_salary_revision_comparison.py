"""
Stage 5F.2E.10E.12M.5A — Effective-Date-Aware Salary Revision Comparison & Historical Integrity Tests.

Covers Scenarios A–O and Section 7 Calendar-Days Financial Verification.
"""
import asyncio
import os
import sys
import unittest
from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path

os.environ.setdefault("MONGO_URL", "mongodb://127.0.0.1:27017")
os.environ.setdefault("DB_NAME", "clockin_s10e12m5a_rev_comp")
os.environ.setdefault("JWT_SECRET", "stage-12m5a-local-test-secret-0123456789abcdef")
os.environ.setdefault("APP_ENV", "development")

BACKEND_DIR = Path(__file__).resolve().parents[1]
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from fastapi import HTTPException
from pymongo import MongoClient

from core import db, hash_pw, invalidate_org_status_cache
from routers.stage3c_hr_payroll import (
    PayrollRunIn,
    ProrationPolicyIn,
    SalaryStructureIn,
    StatutoryValidateIn,
    approve_payroll_run,
    generate_payroll_run,
    get_salary_structure,
    lock_payroll_run,
    preview_payroll_run,
    publish_payroll_run,
    update_proration_policy,
    upsert_salary_structure,
    validate_statutory_config,
)


class Stage5F2E10E12M5ASalaryRevisionComparisonTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        db.client._io_loop = asyncio.get_running_loop()
        if "prod" in db.name.lower() or "staging" in db.name.lower():
            raise RuntimeError(f"Refusing to run on non-test DB: {db.name}")
        client = MongoClient(os.environ["MONGO_URL"])
        client.drop_database(db.name)
        client.close()

        self.org_a = "org_12m5a_a"
        self.org_b = "org_12m5a_b"
        now_iso = datetime.now(timezone.utc).isoformat()
        await db.organisations.insert_many([
            {
                "id": self.org_a,
                "name": "Stage 12M.5A College A",
                "slug": "stage-12m5a-a",
                "joining_code": "S12M5AA",
                "code": "S12M5AA",
                "status": "active",
                "is_demo_org": True,
                "employee_limit": 50,
                "attendance_policy": {"timezone": "Asia/Kolkata"},
                "created_at": now_iso,
            },
            {
                "id": self.org_b,
                "name": "Stage 12M.5A College B",
                "slug": "stage-12m5a-b",
                "joining_code": "S12M5AB",
                "code": "S12M5AB",
                "status": "active",
                "is_demo_org": True,
                "employee_limit": 50,
                "attendance_policy": {"timezone": "Asia/Kolkata"},
                "created_at": now_iso,
            },
        ])
        invalidate_org_status_cache(self.org_a)
        invalidate_org_status_cache(self.org_b)

        pw_hash = hash_pw("TestPass@123")
        self.hr = {
            "id": "u_hr_12m5a", "org_id": self.org_a, "name": "HR Admin", "employee_code": "HR5A",
            "email": "hr5a@t.local", "role": "hr_admin", "department": "Admin", "designation": "HR Admin",
            "active": True, "joining_date": "2026-01-01", "password_hash": pw_hash, "created_at": now_iso,
        }
        self.emp = {
            "id": "u_emp_12m5a", "org_id": self.org_a, "name": "EMP5D01 Test", "employee_code": "EMP5D01",
            "email": "emp5a@t.local", "role": "employee", "department": "CSE", "designation": "Asst Prof",
            "active": True, "joining_date": "2026-01-01", "password_hash": pw_hash, "created_at": now_iso,
        }
        self.emp_zero = {
            "id": "u_emp0_12m5a", "org_id": self.org_a, "name": "Zero Base Emp", "employee_code": "EMP0",
            "email": "emp0@t.local", "role": "employee", "department": "CSE", "designation": "Intern",
            "active": True, "joining_date": "2026-01-01", "password_hash": pw_hash, "created_at": now_iso,
        }
        self.hr_b = {
            "id": "u_hrb_12m5a", "org_id": self.org_b, "name": "HR Org B", "employee_code": "HRB5A",
            "email": "hrb5a@t.local", "role": "hr_admin", "department": "Admin", "designation": "HR Admin",
            "active": True, "joining_date": "2026-01-01", "password_hash": pw_hash, "created_at": now_iso,
        }
        await db.users.insert_many([self.hr, self.emp, self.emp_zero, self.hr_b])

        await validate_statutory_config(
            StatutoryValidateIn(
                reviewer_name="Stage 12M.5A Auditor",
                reviewer_credential="CA-12M5A",
                reviewer_notes="Synthetic local test",
            ),
            user=self.hr,
        )

    async def test_01_scenarios_a_b_c_d_e_f_g_h_i_effective_date_chronology(self):
        # Scenario I: First salary assignment (Jan 2027 = ₹30,000)
        r_jan = await upsert_salary_structure(
            self.emp["id"],
            SalaryStructureIn(
                effective_from="2027-01-01", basic="30000", hra="0", da="0", special_allowance="0",
                epf_applicable=False, esi_applicable=False, pt_applicable=False, revision_reason="Initial Jan",
            ),
            user=self.hr,
        )
        self.assertEqual(r_jan["change_type"], "initial")
        self.assertIsNone(r_jan["previous_gross"])
        self.assertIsNone(r_jan["previous_effective_from"])

        # Scenario A: Jan ₹30,000 -> Feb ₹35,000 (+₹5,000 / 16.67%)
        r_feb = await upsert_salary_structure(
            self.emp["id"],
            SalaryStructureIn(
                effective_from="2027-02-01", basic="35000", hra="0", da="0", special_allowance="0",
                epf_applicable=False, esi_applicable=False, pt_applicable=False, revision_reason="Feb raise",
            ),
            user=self.hr,
        )
        self.assertEqual(r_feb["previous_gross"], "30000.00")
        self.assertEqual(r_feb["previous_effective_from"], "2027-01-01")
        self.assertEqual(r_feb["increment_amount"], "5000.00")
        self.assertEqual(r_feb["increment_pct"], "16.67")
        self.assertEqual(r_feb["change_type"], "increment")
        self.assertTrue(r_feb["future_scheduled"])

        # Scenario B (Owner-reported staging defect): Feb ₹35,000 -> Mar 16 ₹40,000 (+₹5,000 / 14.29%, NOT ₹30k / 33.33%!)
        r_mar16 = await upsert_salary_structure(
            self.emp["id"],
            SalaryStructureIn(
                effective_from="2027-03-16", basic="40000", hra="0", da="0", special_allowance="0",
                epf_applicable=False, esi_applicable=False, pt_applicable=False, revision_reason="Performance increment",
            ),
            user=self.hr,
        )
        self.assertEqual(r_mar16["previous_gross"], "35000.00")
        self.assertEqual(r_mar16["previous_effective_from"], "2027-02-01")
        self.assertEqual(r_mar16["increment_amount"], "5000.00")
        self.assertEqual(r_mar16["increment_pct"], "14.29")
        self.assertEqual(r_mar16["change_type"], "increment")

        # Verify persisted salary_revisions doc AND audit_logs metadata match Scenario B!
        rev_mar16 = await db.salary_revisions.find_one({"id": r_mar16["revision_id"]}, {"_id": 0})
        self.assertEqual(rev_mar16["previous_gross"], "35000.00")
        self.assertEqual(rev_mar16["previous_effective_from"], "2027-02-01")
        self.assertEqual(rev_mar16["increment_amount"], "5000.00")
        self.assertEqual(rev_mar16["increment_pct"], "14.29")

        aud_mar16 = await db.audit_logs.find_one(
            {"org_id": self.org_a, "action": "upsert_salary_structure", "after.effective_from": "2027-03-16"},
            {"_id": 0},
        )
        self.assertEqual(aud_mar16["before"]["fixed_monthly_gross"], "35000.00")
        self.assertEqual(aud_mar16["before"]["effective_from"], "2027-02-01")
        self.assertEqual(aud_mar16["after"]["increment_pct"], "14.29")

        # Scenario C: Mar 16 ₹40,000 -> Apr ₹45,000 (+₹5,000 / 12.50%)
        r_apr = await upsert_salary_structure(
            self.emp["id"],
            SalaryStructureIn(
                effective_from="2027-04-01", basic="45000", hra="0", da="0", special_allowance="0",
                epf_applicable=False, esi_applicable=False, pt_applicable=False, revision_reason="Apr raise",
            ),
            user=self.hr,
        )
        self.assertEqual(r_apr["previous_gross"], "40000.00")
        self.assertEqual(r_apr["previous_effective_from"], "2027-03-16")
        self.assertEqual(r_apr["increment_amount"], "5000.00")
        self.assertEqual(r_apr["increment_pct"], "12.50")

        # Scenario D: Future scheduled salary decrease (Apr ₹45,000 -> May ₹42,000 = -₹3,000 / -6.67%, decrement)
        r_may = await upsert_salary_structure(
            self.emp["id"],
            SalaryStructureIn(
                effective_from="2027-05-01", basic="42000", hra="0", da="0", special_allowance="0",
                epf_applicable=False, esi_applicable=False, pt_applicable=False, revision_reason="Allowance sunset",
            ),
            user=self.hr,
        )
        self.assertEqual(r_may["previous_gross"], "45000.00")
        self.assertEqual(r_may["previous_effective_from"], "2027-04-01")
        self.assertEqual(r_may["increment_amount"], "-3000.00")
        self.assertEqual(r_may["increment_pct"], "-6.67")
        self.assertEqual(r_may["change_type"], "decrement")

        # Scenario E: Multiple scheduled future revisions keep earliest upcoming in salary_structures
        st = await db.salary_structures.find_one({"org_id": self.org_a, "user_id": self.emp["id"]}, {"_id": 0})
        self.assertEqual(st["effective_from"], "2027-01-01")
        self.assertEqual(st["next_revision_effective_from"], "2027-02-01")

        # Scenario F: Inserting a revision BETWEEN existing scheduled revisions (2027-03-01 ₹38,000 between Feb ₹35k and Mar 16 ₹40k)
        r_mid = await upsert_salary_structure(
            self.emp["id"],
            SalaryStructureIn(
                effective_from="2027-03-01", basic="38000", hra="0", da="0", special_allowance="0",
                epf_applicable=False, esi_applicable=False, pt_applicable=False, revision_reason="Intermediate revision",
            ),
            user=self.hr,
        )
        self.assertEqual(r_mid["previous_gross"], "35000.00")
        self.assertEqual(r_mid["previous_effective_from"], "2027-02-01")
        self.assertEqual(r_mid["increment_amount"], "3000.00")
        self.assertEqual(r_mid["increment_pct"], "8.57")

        # Scenario G: Identical salary duplicate prevention on existing scheduled date (2027-03-16 ₹40k) -> HTTP 409
        with self.assertRaises(HTTPException) as ctx_dup:
            await upsert_salary_structure(
                self.emp["id"],
                SalaryStructureIn(
                    effective_from="2027-03-16", basic="40000.00", hra="0", da="0", special_allowance="0",
                    epf_applicable=False, esi_applicable=False, pt_applicable=False, revision_reason="Duplicate note",
                ),
                user=self.hr,
            )
        self.assertEqual(ctx_dup.exception.status_code, 409)

        # Scenario H: Same effective date replacement (2027-02-01 revised from ₹35k -> ₹36k)
        r_same = await upsert_salary_structure(
            self.emp["id"],
            SalaryStructureIn(
                effective_from="2027-02-01", basic="36000", hra="0", da="0", special_allowance="0",
                epf_applicable=False, esi_applicable=False, pt_applicable=False, revision_reason="Correction on Feb 1",
            ),
            user=self.hr,
        )
        self.assertEqual(r_same["previous_gross"], "35000.00")
        self.assertEqual(r_same["previous_effective_from"], "2027-02-01")
        self.assertEqual(r_same["increment_amount"], "1000.00")
        self.assertEqual(r_same["increment_pct"], "2.86")

    async def test_02_scenarios_j_k_l_m_n_o_and_section7_financial_verification(self):
        # Configure HR & emp_zero so payroll runs have 0 unconfigured employees
        await upsert_salary_structure(
            self.hr["id"],
            SalaryStructureIn(effective_from="2027-01-01", basic="30000", hra="0", da="0", special_allowance="0", epf_applicable=False, esi_applicable=False, pt_applicable=False),
            user=self.hr,
        )
        # Scenario O: Zero predecessor gross handling (₹0 -> ₹25,000)
        await upsert_salary_structure(
            self.emp_zero["id"],
            SalaryStructureIn(effective_from="2027-01-01", basic="0", hra="0", da="0", special_allowance="0", epf_applicable=False, esi_applicable=False, pt_applicable=False),
            user=self.hr,
        )
        r_from_zero = await upsert_salary_structure(
            self.emp_zero["id"],
            SalaryStructureIn(effective_from="2027-02-01", basic="25000", hra="0", da="0", special_allowance="0", epf_applicable=False, esi_applicable=False, pt_applicable=False),
            user=self.hr,
        )
        self.assertEqual(r_from_zero["previous_gross"], "0.00")
        self.assertEqual(r_from_zero["increment_amount"], "25000.00")
        self.assertIsNone(r_from_zero["increment_pct"])
        self.assertEqual(r_from_zero["change_type"], "increment")

        # Seed EMP5D01 for Section 7 financial verification:
        # Jan 2027: ₹30,000 | Feb 2027: ₹35,000 | Mar 16 2027: ₹40,000
        await upsert_salary_structure(
            self.emp["id"],
            SalaryStructureIn(effective_from="2027-01-01", basic="30000", hra="0", da="0", special_allowance="0", epf_applicable=False, esi_applicable=False, pt_applicable=False),
            user=self.hr,
        )
        # Scenario J: Insert unsorted revision directly in DB (2027-06-01 future) and verify 2027-03-16 still picks 2027-02-01
        await upsert_salary_structure(
            self.emp["id"],
            SalaryStructureIn(effective_from="2027-06-01", basic="50000", hra="0", da="0", special_allowance="0", epf_applicable=False, esi_applicable=False, pt_applicable=False),
            user=self.hr,
        )
        await upsert_salary_structure(
            self.emp["id"],
            SalaryStructureIn(effective_from="2027-02-01", basic="35000", hra="0", da="0", special_allowance="0", epf_applicable=False, esi_applicable=False, pt_applicable=False),
            user=self.hr,
        )
        r_mar16 = await upsert_salary_structure(
            self.emp["id"],
            SalaryStructureIn(effective_from="2027-03-16", basic="40000", hra="0", da="0", special_allowance="0", epf_applicable=False, esi_applicable=False, pt_applicable=False),
            user=self.hr,
        )
        self.assertEqual(r_mar16["previous_gross"], "35000.00")
        self.assertEqual(r_mar16["previous_effective_from"], "2027-02-01")
        self.assertEqual(r_mar16["increment_pct"], "14.29")

        # Scenario K: Concurrent revision change (stale expected_version -> HTTP 409)
        with self.assertRaises(HTTPException) as ctx_ver:
            await upsert_salary_structure(
                self.emp["id"],
                SalaryStructureIn(effective_from="2027-07-01", basic="55000", hra="0", da="0", special_allowance="0", expected_version=1),
                user=self.hr,
            )
        self.assertEqual(ctx_ver.exception.status_code, 409)

        # Scenario M: Unconfirmed mid-month proration policy surfaced via get_salary_structure and payroll preview
        struct_resp = await get_salary_structure(self.emp["id"], user=self.hr)
        self.assertFalse(struct_resp["proration_policy"]["mid_month_revision_confirmed"])
        prev_mar_unconf = await preview_payroll_run(PayrollRunIn(month="2027-03"), user=self.hr)
        emp_mar_unconf = [s for s in prev_mar_unconf["slips"] if s["employee_code"] == "EMP5D01"][0]
        self.assertTrue(emp_mar_unconf.get("mid_month_revision"))
        warns = emp_mar_unconf.get("calculation_warnings") or []
        self.assertTrue(any("confirm proration policy" in str(w).lower() for w in warns), f"Expected mid-month proration warning, got {emp_mar_unconf}")

        # Confirm calendar-days proration policy explicitly for Section 7 verification
        await update_proration_policy(
            ProrationPolicyIn(proration_method="calendar_days", mid_month_revision_confirmed=True),
            user=self.hr,
        )

        # Section 7 Financial Verification:
        # Jan 2027 = ₹30,000.00
        p_jan = await preview_payroll_run(PayrollRunIn(month="2027-01"), user=self.hr)
        emp_jan = [s for s in p_jan["slips"] if s["employee_code"] == "EMP5D01"][0]
        self.assertEqual(Decimal(emp_jan["gross_earnings"]), Decimal("30000.00"))

        # Feb 2027 = ₹35,000.00
        p_feb = await preview_payroll_run(PayrollRunIn(month="2027-02"), user=self.hr)
        emp_feb = [s for s in p_feb["slips"] if s["employee_code"] == "EMP5D01"][0]
        self.assertEqual(Decimal(emp_feb["gross_earnings"]), Decimal("35000.00"))

        # Mar 2027: 15/31 * 35000 (16935.48) + 16/31 * 40000 (20645.16) = 37580.64 (≈ ₹37,580.65 within ₹0.01 rounding)
        p_mar = await preview_payroll_run(PayrollRunIn(month="2027-03"), user=self.hr)
        emp_mar = [s for s in p_mar["slips"] if s["employee_code"] == "EMP5D01"][0]
        mar_gross = Decimal(emp_mar["gross_earnings"])
        self.assertAlmostEqual(float(mar_gross), 37580.65, delta=0.02)

        # Apr 2027 = ₹40,000.00
        p_apr = await preview_payroll_run(PayrollRunIn(month="2027-04"), user=self.hr)
        emp_apr = [s for s in p_apr["slips"] if s["employee_code"] == "EMP5D01"][0]
        self.assertEqual(Decimal(emp_apr["gross_earnings"]), Decimal("40000.00"))

        # Scenario L: Historical payroll preservation (publish & lock Jan 2027 -> retroactive Jan edit blocked)
        run_jan = await generate_payroll_run(PayrollRunIn(month="2027-01"), user=self.hr)
        await approve_payroll_run(run_jan["id"], user=self.hr)
        await publish_payroll_run(run_jan["id"], demo_mode=False, acknowledge_hr_review=False, acknowledge_reason=None, user=self.hr)
        await lock_payroll_run(run_jan["id"], user=self.hr)
        with self.assertRaises(HTTPException) as ctx_retro:
            await upsert_salary_structure(
                self.emp["id"],
                SalaryStructureIn(effective_from="2027-01-15", basic="31000", hra="0", da="0", special_allowance="0"),
                user=self.hr,
            )
        self.assertEqual(ctx_retro.exception.status_code, 409)

        # Scenario N: Cross-organisation isolation
        with self.assertRaises(HTTPException) as ctx_iso:
            await get_salary_structure(self.emp["id"], user=self.hr_b)
        self.assertEqual(ctx_iso.exception.status_code, 404)


if __name__ == "__main__":
    unittest.main()
