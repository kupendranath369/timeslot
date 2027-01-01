"""
Stage 5F.2E.10E.12M.5F — Mid-Month Proration Policy Approval & Publication Enforcement Tests.

Covers Scenarios A–Q and Section 9 Financial Regression.
"""
import asyncio
import os
import sys
import unittest
from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path

os.environ.setdefault("MONGO_URL", "mongodb://127.0.0.1:27017")
os.environ.setdefault("DB_NAME", "clockin_s10e12m5f_pror_enf")
os.environ.setdefault("JWT_SECRET", "stage-12m5f-local-test-secret-0123456789abcdef")
os.environ.setdefault("APP_ENV", "development")

BACKEND_DIR = Path(__file__).resolve().parents[1]
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from fastapi import HTTPException
from pymongo import MongoClient

from core import db, hash_pw, invalidate_org_status_cache, require_roles
import routers.stage3c_hr_payroll as pay_mod
from routers.stage3c_hr_payroll import (
    PayrollRunIn,
    ProrationPolicyIn,
    SalaryStructureIn,
    StatutoryValidateIn,
    approve_payroll_run,
    generate_payroll_run,
    list_payroll_runs,
    lock_payroll_run,
    preview_payroll_run,
    publish_payroll_run,
    regenerate_payroll_run,
    update_proration_policy,
    upsert_salary_structure,
    validate_statutory_config,
)


class Stage5F2E10E12M5FProrationEnforcementTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        db.client._io_loop = asyncio.get_running_loop()
        if "prod" in db.name.lower() or "staging" in db.name.lower():
            raise RuntimeError(f"Refusing to run on non-test DB: {db.name}")
        client = MongoClient(os.environ["MONGO_URL"])
        client.drop_database(db.name)
        client.close()

        self.org_a = "org_12m5f_a"
        self.org_b = "org_12m5f_b"
        now_iso = datetime.now(timezone.utc).isoformat()
        await db.organisations.insert_many([
            {
                "id": self.org_a,
                "name": "Clock-In Test Institution A",
                "slug": "test-inst-a",
                "joining_code": "T12M5FA",
                "code": "T12M5FA",
                "status": "active",
                "is_demo_org": True,
                "employee_limit": 50,
                "attendance_policy": {"timezone": "Asia/Kolkata"},
                "created_at": now_iso,
            },
            {
                "id": self.org_b,
                "name": "Clock-In Test Institution B",
                "slug": "test-inst-b",
                "joining_code": "T12M5FB",
                "code": "T12M5FB",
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
        self.hr_a = {
            "id": "u_hr_5f", "org_id": self.org_a, "name": "HR Admin", "employee_code": "HR5D01",
            "email": "hr5f@t.local", "role": "hr_admin", "department": "Admin", "designation": "HR Admin",
            "active": True, "joining_date": "2026-01-01", "password_hash": pw_hash, "created_at": now_iso,
        }
        self.emp_a = {
            "id": "u_emp_5f", "org_id": self.org_a, "name": "EMP5D01", "employee_code": "EMP5D01",
            "email": "emp5f@t.local", "role": "employee", "department": "CSE", "designation": "Asst Prof",
            "active": True, "joining_date": "2026-01-01", "password_hash": pw_hash, "created_at": now_iso,
        }
        self.hod_a = {
            "id": "u_hod_5f", "org_id": self.org_a, "name": "HOD5D01", "employee_code": "HOD5D01",
            "email": "hod5f@t.local", "role": "hod", "department": "CSE", "designation": "HOD",
            "active": True, "joining_date": "2026-01-01", "password_hash": pw_hash, "created_at": now_iso,
        }
        self.hr_b = {
            "id": "u_hrb_5f", "org_id": self.org_b, "name": "HR B", "employee_code": "HRB5F",
            "email": "hrb5f@t.local", "role": "hr_admin", "department": "Admin", "designation": "HR Admin",
            "active": True, "joining_date": "2026-01-01", "password_hash": pw_hash, "created_at": now_iso,
        }
        await db.users.insert_many([self.hr_a, self.emp_a, self.hod_a, self.hr_b])

        await validate_statutory_config(
            StatutoryValidateIn(
                reviewer_name="Stage 12M.5F Auditor",
                reviewer_credential="CA-12M5F",
                reviewer_notes="Synthetic local test",
            ),
            user=self.hr_a,
        )

        # Seed HR & HOD flat salaries, and EMP5D01 chronology: Jan 30k -> Feb 35k -> Mar 16 40k
        for uid, b in [(self.hr_a["id"], "30000"), (self.hod_a["id"], "60000")]:
            await upsert_salary_structure(
                uid,
                SalaryStructureIn(effective_from="2027-01-01", basic=b, hra="0", da="0", special_allowance="0", epf_applicable=False, esi_applicable=False, pt_applicable=False),
                user=self.hr_a,
            )
        await upsert_salary_structure(
            self.emp_a["id"],
            SalaryStructureIn(effective_from="2027-01-01", basic="30000", hra="0", da="0", special_allowance="0", epf_applicable=False, esi_applicable=False, pt_applicable=False),
            user=self.hr_a,
        )
        await upsert_salary_structure(
            self.emp_a["id"],
            SalaryStructureIn(effective_from="2027-02-01", basic="35000", hra="0", da="0", special_allowance="0", epf_applicable=False, esi_applicable=False, pt_applicable=False),
            user=self.hr_a,
        )
        await upsert_salary_structure(
            self.emp_a["id"],
            SalaryStructureIn(effective_from="2027-03-16", basic="40000", hra="0", da="0", special_allowance="0", epf_applicable=False, esi_applicable=False, pt_applicable=False),
            user=self.hr_a,
        )

    async def test_01_scenarios_a_b_c_d_e_i_j_p_q_and_section9_financials(self):
        # Section 9 Financial Regression (EMP5D01: Jan 30k, Feb 35k, Mar ~37580.65, Apr 40k)
        p_jan = await preview_payroll_run(PayrollRunIn(month="2027-01"), user=self.hr_a)
        p_feb = await preview_payroll_run(PayrollRunIn(month="2027-02"), user=self.hr_a)
        p_mar = await preview_payroll_run(PayrollRunIn(month="2027-03"), user=self.hr_a)
        p_apr = await preview_payroll_run(PayrollRunIn(month="2027-04"), user=self.hr_a)
        self.assertEqual(Decimal([s for s in p_jan["slips"] if s["employee_code"] == "EMP5D01"][0]["gross_earnings"]), Decimal("30000.00"))
        self.assertEqual(Decimal([s for s in p_feb["slips"] if s["employee_code"] == "EMP5D01"][0]["gross_earnings"]), Decimal("35000.00"))
        self.assertAlmostEqual(float([s for s in p_mar["slips"] if s["employee_code"] == "EMP5D01"][0]["gross_earnings"]), 37580.65, delta=0.02)
        self.assertEqual(Decimal([s for s in p_apr["slips"] if s["employee_code"] == "EMP5D01"][0]["gross_earnings"]), Decimal("40000.00"))

        # Scenario J (Jan: no revision) & Scenario I (Feb: full-month revision on 01) NOT blocked even with unconfirmed policy!
        self.assertFalse(p_jan["mid_month_policy_block_required"])
        self.assertFalse(p_feb["mid_month_policy_block_required"])
        run_jan = await generate_payroll_run(PayrollRunIn(month="2027-01"), user=self.hr_a)
        await approve_payroll_run(run_jan["id"], user=self.hr_a)
        await publish_payroll_run(run_jan["id"], demo_mode=False, acknowledge_hr_review=False, acknowledge_reason=None, user=self.hr_a)
        await lock_payroll_run(run_jan["id"], user=self.hr_a)

        run_feb = await generate_payroll_run(PayrollRunIn(month="2027-02"), user=self.hr_a)
        await approve_payroll_run(run_feb["id"], user=self.hr_a)

        # Scenario A & B: Mar 2027 mid-month revision with unconfirmed policy -> preview flags blocker, draft generation ALLOWED
        self.assertTrue(p_mar["mid_month_policy_block_required"])
        self.assertEqual(p_mar["mid_month_revision_employees_count"], 1)
        run_mar = await generate_payroll_run(PayrollRunIn(month="2027-03"), user=self.hr_a)
        self.assertEqual(run_mar["status"], "draft")
        self.assertTrue(run_mar["mid_month_policy_block_required"])

        # Scenario C & D: Approval rejected with HTTP 409; no status change, no approval audit log
        aud_before = await db.audit_logs.count_documents({"org_id": self.org_a, "action": "payroll_approve", "entity_id": run_mar["id"]})
        with self.assertRaises(HTTPException) as ctx_app:
            await approve_payroll_run(run_mar["id"], user=self.hr_a)
        self.assertEqual(ctx_app.exception.status_code, 409)
        self.assertIn("proration policy", ctx_app.exception.detail.lower())
        persisted_mar = await db.payroll_runs.find_one({"id": run_mar["id"]}, {"_id": 0})
        self.assertEqual(persisted_mar["status"], "draft")
        self.assertEqual(
            await db.audit_logs.count_documents({"org_id": self.org_a, "action": "payroll_approve", "entity_id": run_mar["id"]}),
            aud_before,
        )

        # Scenario E: Existing already-approved-but-unpublished run (simulating current staging March run, even without new metadata fields)
        await db.payroll_runs.update_one(
            {"id": run_mar["id"]},
            {"$set": {"status": "approved"}, "$unset": {"mid_month_revision_employees_count": "", "mid_month_policy_block_required": ""}},
        )
        runs_list = await list_payroll_runs(user=self.hr_a)
        mar_item = [r for r in runs_list if r["id"] == run_mar["id"]][0]
        self.assertTrue(mar_item["mid_month_policy_block_required"])
        with self.assertRaises(HTTPException) as ctx_pub:
            await publish_payroll_run(run_mar["id"], demo_mode=False, acknowledge_hr_review=False, acknowledge_reason=None, user=self.hr_a)
        self.assertEqual(ctx_pub.exception.status_code, 409)
        # Verify payslips remain unpublished
        pub_slips = await db.payslips.count_documents({"org_id": self.org_a, "run_id": run_mar["id"], "published": True})
        self.assertEqual(pub_slips, 0)

        # Scenario P: Recovery of existing approved run -> confirm policy -> run flagged stale -> regenerate -> fresh approve -> publish -> lock!
        await update_proration_policy(ProrationPolicyIn(proration_method="calendar_days", mid_month_revision_confirmed=True), user=self.hr_a)
        stale_mar = await db.payroll_runs.find_one({"id": run_mar["id"]}, {"_id": 0})
        self.assertTrue(stale_mar["stale_draft"])
        # Even after policy confirmation, stale approved run cannot be published without regeneration
        with self.assertRaises(HTTPException) as ctx_stale:
            await publish_payroll_run(run_mar["id"], demo_mode=False, acknowledge_hr_review=False, acknowledge_reason=None, user=self.hr_a)
        self.assertEqual(ctx_stale.exception.status_code, 409)

        await regenerate_payroll_run(run_mar["id"], user=self.hr_a)
        await approve_payroll_run(run_mar["id"], user=self.hr_a)
        await publish_payroll_run(run_mar["id"], demo_mode=False, acknowledge_hr_review=False, acknowledge_reason=None, user=self.hr_a)
        await lock_payroll_run(run_mar["id"], user=self.hr_a)

        # Scenario Q: Published & locked Jan + Mar runs preserved even if policy later changed
        await update_proration_policy(ProrationPolicyIn(proration_method="working_days", mid_month_revision_confirmed=False), user=self.hr_a)
        jan_after = await db.payroll_runs.find_one({"id": run_jan["id"]}, {"_id": 0})
        mar_after = await db.payroll_runs.find_one({"id": run_mar["id"]}, {"_id": 0})
        self.assertTrue(jan_after["locked"] and jan_after["published"] and not jan_after.get("stale_draft"))
        self.assertTrue(mar_after["locked"] and mar_after["published"] and not mar_after.get("stale_draft"))

    async def test_02_scenarios_f_g_h_k_l_m_n_o_confirmed_modes_concurrency_isolation_and_rbac(self):
        # Scenario N: Org B confirming policy does NOT unblock Org A
        await update_proration_policy(ProrationPolicyIn(proration_method="calendar_days", mid_month_revision_confirmed=True), user=self.hr_b)
        run_mar = await generate_payroll_run(PayrollRunIn(month="2027-03"), user=self.hr_a)
        with self.assertRaises(HTTPException) as ctx_iso_pol:
            await approve_payroll_run(run_mar["id"], user=self.hr_a)
        self.assertEqual(ctx_iso_pol.exception.status_code, 409)
        with self.assertRaises(HTTPException) as ctx_iso_run:
            await approve_payroll_run(run_mar["id"], user=self.hr_b)
        self.assertEqual(ctx_iso_run.exception.status_code, 404)

        # Scenario O: Unauthorized role rejection (Employee & HOD -> HTTP 403)
        dep = require_roles("org_admin", "hr_admin")
        for unauth in (self.emp_a, self.hod_a):
            with self.assertRaises(HTTPException) as ctx_rbac:
                await dep(unauth)
            self.assertEqual(ctx_rbac.exception.status_code, 403)

        # Scenarios F, G, H: Confirmed Calendar Days, Working Days, and Fixed Divisor all allow approval
        for method, div in [("calendar_days", 30), ("working_days", 30), ("fixed_divisor", 30)]:
            await update_proration_policy(
                ProrationPolicyIn(proration_method=method, fixed_divisor_days=div, mid_month_revision_confirmed=True),
                user=self.hr_a,
            )
            await regenerate_payroll_run(run_mar["id"], user=self.hr_a)
            res = await approve_payroll_run(run_mar["id"], user=self.hr_a)
            self.assertEqual(res["status"], "approved")

        # Scenario K & L: Policy unconfirmed after draft generation / after approval -> blocks approval & publication
        await update_proration_policy(ProrationPolicyIn(proration_method="calendar_days", mid_month_revision_confirmed=False), user=self.hr_a)
        with self.assertRaises(HTTPException) as ctx_l:
            await publish_payroll_run(run_mar["id"], demo_mode=False, acknowledge_hr_review=False, acknowledge_reason=None, user=self.hr_a)
        self.assertEqual(ctx_l.exception.status_code, 409)

        # Scenario M: Concurrent policy unconfirmation during approval barrier -> rejected atomically with HTTP 409
        await update_proration_policy(ProrationPolicyIn(proration_method="calendar_days", mid_month_revision_confirmed=True), user=self.hr_a)
        await regenerate_payroll_run(run_mar["id"], user=self.hr_a)

        orig_verify = pay_mod._verify_live_payroll_consistency
        entered = asyncio.Event()
        proceed = asyncio.Event()

        async def barrier_verify(oid, r):
            out = await orig_verify(oid, r)
            entered.set()
            await proceed.wait()
            return out

        pay_mod._verify_live_payroll_consistency = barrier_verify
        try:
            task = asyncio.create_task(approve_payroll_run(run_mar["id"], user=self.hr_a))
            await asyncio.wait_for(entered.wait(), timeout=5)
            await update_proration_policy(
                ProrationPolicyIn(proration_method="calendar_days", mid_month_revision_confirmed=False),
                user=self.hr_a,
            )
            proceed.set()
            with self.assertRaises(HTTPException) as ctx_race:
                await task
            self.assertEqual(ctx_race.exception.status_code, 409)
        finally:
            pay_mod._verify_live_payroll_consistency = orig_verify

        persisted = await db.payroll_runs.find_one({"id": run_mar["id"]}, {"_id": 0})
        self.assertEqual(persisted["status"], "draft")
        self.assertTrue(persisted["stale_draft"])


if __name__ == "__main__":
    unittest.main()
