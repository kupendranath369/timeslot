"""
Stage 5F.2E.10E.12J.1 — Payroll Approval & Publication Concurrency Hardening Tests.

Covers:
1. Two simultaneous approvals (1 x 200, 1 x 409, 1 audit log).
2. Two simultaneous publications (1 x 200, 1 x 409, 1 audit log, metadata preserved).
3. Ten simultaneous approval requests (1 x 200, 9 x 409, 1 audit log).
4. Ten simultaneous publication requests (1 x 200, 9 x 409, 1 audit log, original published_by/at immutable).
5. Sequential duplicate approval & sequential duplicate publication (HTTP 409, 0 extra side effects).
6. Stale payroll rejection & mid-flight salary revision consistency.
7. Cross-organisation isolation & unauthorized role rejection.
8. Existing Jan 2027 reference payroll calculation accuracy (₹1,60,000 / ₹8,000 / ₹1,52,000).
"""
import asyncio
import os
import sys
import unittest
from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path

os.environ.setdefault("MONGO_URL", "mongodb://127.0.0.1:27017")
os.environ.setdefault("DB_NAME", "clockin_s10e12j1_concurrency")
os.environ.setdefault("JWT_SECRET", "stage-12j1-local-test-secret-0123456789abcdef")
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
    SalaryStructureIn,
    StatutoryValidateIn,
    approve_payroll_run,
    generate_payroll_run,
    preview_payroll_run,
    publish_payroll_run,
    upsert_salary_structure,
    validate_statutory_config,
)


class Stage5F2E10E12J1PayrollConcurrencyTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        db.client._io_loop = asyncio.get_running_loop()
        if "prod" in db.name.lower() or "staging" in db.name.lower():
            raise RuntimeError(f"Refusing to run on non-test DB: {db.name}")
        client = MongoClient(os.environ["MONGO_URL"])
        client.drop_database(db.name)
        client.close()

        self.org_a = "org_12j1_a"
        self.org_b = "org_12j1_b"
        now_iso = datetime.now(timezone.utc).isoformat()
        await db.organisations.insert_many([
            {
                "id": self.org_a,
                "name": "Stage 12J.1 College A",
                "slug": "stage-12j1-a",
                "joining_code": "S12J1A",
                "code": "S12J1A",
                "status": "active",
                "is_demo_org": True,
                "employee_limit": 50,
                "attendance_policy": {"timezone": "Asia/Kolkata"},
                "created_at": now_iso,
            },
            {
                "id": self.org_b,
                "name": "Stage 12J.1 College B",
                "slug": "stage-12j1-b",
                "joining_code": "S12J1B",
                "code": "S12J1B",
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
        self.hr1 = {
            "id": "u_hr1_12j1", "org_id": self.org_a, "name": "HR One", "employee_code": "HR1",
            "email": "hr1@t.local", "role": "hr_admin", "department": "Admin", "designation": "HR Admin",
            "active": True, "joining_date": "2025-01-01", "password_hash": pw_hash, "created_at": now_iso,
        }
        self.hr2 = {
            "id": "u_hr2_12j1", "org_id": self.org_a, "name": "HR Two", "employee_code": "HR2",
            "email": "hr2@t.local", "role": "org_admin", "department": "Admin", "designation": "Org Admin",
            "active": True, "joining_date": "2025-01-01", "password_hash": pw_hash, "created_at": now_iso,
        }
        self.emp1 = {
            "id": "u_emp1_12j1", "org_id": self.org_a, "name": "Employee One", "employee_code": "EMP1",
            "email": "emp1@t.local", "role": "employee", "department": "CSE", "designation": "Asst Prof",
            "active": True, "joining_date": "2025-01-01", "password_hash": pw_hash, "created_at": now_iso,
        }
        self.hod1 = {
            "id": "u_hod1_12j1", "org_id": self.org_a, "name": "HOD One", "employee_code": "HOD1",
            "email": "hod1@t.local", "role": "hod", "department": "CSE", "designation": "HOD",
            "active": True, "joining_date": "2025-01-01", "password_hash": pw_hash, "created_at": now_iso,
        }
        self.hr_b = {
            "id": "u_hrb_12j1", "org_id": self.org_b, "name": "HR Org B", "employee_code": "HRB1",
            "email": "hrb@t.local", "role": "hr_admin", "department": "Admin", "designation": "HR Admin",
            "active": True, "joining_date": "2025-01-01", "password_hash": pw_hash, "created_at": now_iso,
        }
        await db.users.insert_many([self.hr1, self.hr2, self.emp1, self.hod1, self.hr_b])

        await validate_statutory_config(
            StatutoryValidateIn(
                reviewer_name="Stage 12J.1 Auditor",
                reviewer_credential="CA-12J1",
                reviewer_notes="Synthetic local validation",
            ),
            user=self.hr1,
        )

        # Configure Jan 2027 reference salaries: 30k + 60k + 30k + 40k = ₹1,60,000 gross, ₹8,000 ded, ₹1,52,000 net
        for uid, b, h, d, s in [
            (self.emp1["id"], "20000", "6000", "2000", "2000"),  # 30,000
            (self.hod1["id"], "40000", "12000", "4000", "4000"), # 60,000
            (self.hr1["id"], "20000", "6000", "2000", "2000"),   # 30,000
            (self.hr2["id"], "25000", "9000", "3000", "3000"),   # 40,000
        ]:
            await upsert_salary_structure(
                uid,
                SalaryStructureIn(
                    effective_from="2026-01-01", basic=b, hra=h, da=d, special_allowance=s,
                    epf_applicable=True, esi_applicable=True, pt_applicable=True, revision_reason="Ref setup",
                ),
                user=self.hr1,
            )

    async def test_01_two_and_ten_simultaneous_approvals_single_winner_and_unique_audit(self):
        # 2 simultaneous approvals (different authorized actors)
        run2 = await generate_payroll_run(PayrollRunIn(month="2027-01"), user=self.hr1)
        res2 = await asyncio.gather(
            approve_payroll_run(run2["id"], user=self.hr1),
            approve_payroll_run(run2["id"], user=self.hr2),
            return_exceptions=True,
        )
        ok2 = [r for r in res2 if not isinstance(r, Exception)]
        err409_2 = [r for r in res2 if isinstance(r, HTTPException) and r.status_code == 409]
        self.assertEqual(len(ok2), 1, f"Expected 1 winner in 2x approve, got {res2}")
        self.assertEqual(len(err409_2), 1, f"Expected 1 HTTP 409 in 2x approve, got {res2}")
        aud2 = await db.audit_logs.count_documents({"org_id": self.org_a, "action": "payroll_approve", "entity_id": run2["id"]})
        self.assertEqual(aud2, 1)

        # Sequential duplicate approval -> HTTP 409, no extra audit
        with self.assertRaises(HTTPException) as ctx:
            await approve_payroll_run(run2["id"], user=self.hr2)
        self.assertEqual(ctx.exception.status_code, 409)
        self.assertEqual(
            await db.audit_logs.count_documents({"org_id": self.org_a, "action": "payroll_approve", "entity_id": run2["id"]}),
            1,
        )

        # 10 simultaneous approval requests
        run10 = await generate_payroll_run(PayrollRunIn(month="2027-02"), user=self.hr1)
        actors = [self.hr1 if i % 2 == 0 else self.hr2 for i in range(10)]
        res10 = await asyncio.gather(
            *(approve_payroll_run(run10["id"], user=actor) for actor in actors),
            return_exceptions=True,
        )
        ok10 = [r for r in res10 if not isinstance(r, Exception)]
        err409_10 = [r for r in res10 if isinstance(r, HTTPException) and r.status_code == 409]
        self.assertEqual(len(ok10), 1, f"Expected 1 winner in 10x approve, got {res10}")
        self.assertEqual(len(err409_10), 9, f"Expected 9 HTTP 409 in 10x approve, got {res10}")
        aud10 = await db.audit_logs.count_documents({"org_id": self.org_a, "action": "payroll_approve", "entity_id": run10["id"]})
        self.assertEqual(aud10, 1)

    async def test_02_two_and_ten_simultaneous_publications_single_winner_immutable_metadata_and_unique_audit(self):
        # 2 simultaneous publications
        run2 = await generate_payroll_run(PayrollRunIn(month="2027-01"), user=self.hr1)
        await approve_payroll_run(run2["id"], user=self.hr1)

        res2 = await asyncio.gather(
            publish_payroll_run(run2["id"], demo_mode=False, acknowledge_hr_review=False, acknowledge_reason=None, user=self.hr1),
            publish_payroll_run(run2["id"], demo_mode=False, acknowledge_hr_review=False, acknowledge_reason=None, user=self.hr2),
            return_exceptions=True,
        )
        ok2 = [r for r in res2 if not isinstance(r, Exception)]
        err409_2 = [r for r in res2 if isinstance(r, HTTPException) and r.status_code == 409]
        self.assertEqual(len(ok2), 1, f"Expected 1 winner in 2x publish, got {res2}")
        self.assertEqual(len(err409_2), 1, f"Expected 1 HTTP 409 in 2x publish, got {res2}")
        aud2 = await db.audit_logs.count_documents({"org_id": self.org_a, "action": "payroll_publish", "entity_id": run2["id"]})
        self.assertEqual(aud2, 1)

        doc_after_2 = await db.payroll_runs.find_one({"id": run2["id"]}, {"_id": 0})
        orig_pub_by = doc_after_2["published_by"]
        orig_pub_at = doc_after_2["published_at"]
        self.assertTrue(doc_after_2["published"])

        # Sequential duplicate publication -> HTTP 409, metadata immutable, 0 extra audit
        other_hr = self.hr2 if orig_pub_by == self.hr1["id"] else self.hr1
        with self.assertRaises(HTTPException) as ctx:
            await publish_payroll_run(run2["id"], demo_mode=False, acknowledge_hr_review=False, acknowledge_reason=None, user=other_hr)
        self.assertEqual(ctx.exception.status_code, 409)
        doc_seq = await db.payroll_runs.find_one({"id": run2["id"]}, {"_id": 0})
        self.assertEqual(doc_seq["published_by"], orig_pub_by)
        self.assertEqual(doc_seq["published_at"], orig_pub_at)
        self.assertEqual(
            await db.audit_logs.count_documents({"org_id": self.org_a, "action": "payroll_publish", "entity_id": run2["id"]}),
            1,
        )

        # 10 simultaneous publication requests
        run10 = await generate_payroll_run(PayrollRunIn(month="2027-02"), user=self.hr1)
        await approve_payroll_run(run10["id"], user=self.hr1)
        actors = [self.hr1 if i % 2 == 0 else self.hr2 for i in range(10)]
        res10 = await asyncio.gather(
            *(
                publish_payroll_run(run10["id"], demo_mode=False, acknowledge_hr_review=False, acknowledge_reason=None, user=actor)
                for actor in actors
            ),
            return_exceptions=True,
        )
        ok10 = [r for r in res10 if not isinstance(r, Exception)]
        err409_10 = [r for r in res10 if isinstance(r, HTTPException) and r.status_code == 409]
        self.assertEqual(len(ok10), 1, f"Expected 1 winner in 10x publish, got {res10}")
        self.assertEqual(len(err409_10), 9, f"Expected 9 HTTP 409 in 10x publish, got {res10}")
        aud10 = await db.audit_logs.count_documents({"org_id": self.org_a, "action": "payroll_publish", "entity_id": run10["id"]})
        self.assertEqual(aud10, 1)

    async def test_03_stale_rejection_mid_flight_salary_revision_isolation_rbac_and_accuracy(self):
        # Reference payroll accuracy: ₹1,60,000 gross / ₹8,000 deductions / ₹1,52,000 net
        prev = await preview_payroll_run(PayrollRunIn(month="2027-01"), user=self.hr1)
        gross = Decimal(str(prev["total_gross"]))
        net = Decimal(str(prev["total_net"]))
        ded = sum(Decimal(str(s["total_deductions"])) for s in prev["slips"])
        self.assertEqual(gross, Decimal("160000.00"))
        self.assertEqual(ded, Decimal("8000.00"))
        self.assertEqual(net, Decimal("152000.00"))

        run = await generate_payroll_run(PayrollRunIn(month="2027-01"), user=self.hr1)

        # Cross-org isolation: Org B HR cannot approve or publish Org A run
        for coro in (
            approve_payroll_run(run["id"], user=self.hr_b),
            publish_payroll_run(run["id"], demo_mode=False, acknowledge_hr_review=False, acknowledge_reason=None, user=self.hr_b),
        ):
            with self.assertRaises(HTTPException) as ctx:
                await coro
            self.assertEqual(ctx.exception.status_code, 404)

        # Unauthorized role rejection: Employee & HOD blocked by require_roles("org_admin", "hr_admin")
        dep = require_roles("org_admin", "hr_admin")
        for unauthorized in (self.emp1, self.hod1):
            with self.assertRaises(HTTPException) as ctx:
                await dep(unauthorized)
            self.assertEqual(ctx.exception.status_code, 403)

        # Mid-flight salary revision barrier during approval -> HTTP 409 and draft remains stale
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
            t = asyncio.create_task(approve_payroll_run(run["id"], user=self.hr1))
            await asyncio.wait_for(entered.wait(), timeout=5)
            await upsert_salary_structure(
                self.emp1["id"],
                SalaryStructureIn(
                    effective_from="2027-01-01", basic="22000", hra="6000", da="2000", special_allowance="2000",
                    epf_applicable=True, esi_applicable=True, pt_applicable=True, revision_reason="Mid-flight edit",
                ),
                user=self.hr2,
            )
            proceed.set()
            with self.assertRaises(HTTPException) as ctx:
                await t
            self.assertEqual(ctx.exception.status_code, 409)
        finally:
            pay_mod._verify_live_payroll_consistency = orig_verify

        persisted = await db.payroll_runs.find_one({"id": run["id"]}, {"_id": 0})
        self.assertEqual(persisted["status"], "draft")
        self.assertTrue(persisted["stale_draft"])

        # Subsequent approval attempt on stale draft also rejected with HTTP 409
        with self.assertRaises(HTTPException) as ctx:
            await approve_payroll_run(run["id"], user=self.hr1)
        self.assertEqual(ctx.exception.status_code, 409)


if __name__ == "__main__":
    unittest.main()
