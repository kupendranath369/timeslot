"""
Stage 5F.2E.4 — Shift Summary Dashboard, Paginated Employee Overview & 10,000-Employee Scale Tests.
Runs strictly against an isolated local MongoDB database with synthetic data only.
"""
from __future__ import annotations

import os
import sys
import time
import unittest

from fastapi import HTTPException
from motor.motor_asyncio import AsyncIOMotorClient

BACKEND_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
if BACKEND_DIR not in sys.path:
    sys.path.insert(0, BACKEND_DIR)

os.environ.setdefault("APP_ENV", "development")
os.environ.setdefault("JWT_SECRET", "stage5f2e4_local_test_jwt_secret_key_min_32_chars_001")
os.environ.setdefault("OTP_HMAC_SECRET", "stage5f2e4_local_test_otp_hmac_secret_min_32_chars_002")

import core
from routers import stage3_institutional as s3
from services import attendance_service as att_svc
from services import shift_service as sh_svc

LOCAL_MONGO_URL = os.environ.get("TEST_MONGO_URL", "mongodb://127.0.0.1:27017")
TEST_DB_NAME = f"clockin_test_s5f2e4_{os.getpid()}"


class TestStage5F2E4ShiftSummaryAndScale(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.client = AsyncIOMotorClient(LOCAL_MONGO_URL, serverSelectionTimeoutMS=3000)
        try:
            await self.client.admin.command("ping")
        except Exception as exc:
            self.client.close()
            self.skipTest(f"Local MongoDB unavailable: {exc}")

        self.tdb = self.client[TEST_DB_NAME]
        await self.client.drop_database(TEST_DB_NAME)

        self._orig_dbs = []
        for mod in (core, att_svc, sh_svc, s3):
            if hasattr(mod, "db"):
                self._orig_dbs.append((mod, mod.db))
                mod.db = self.tdb
        att_svc.invalidate_org_cache()

        self.oid_a = "org-s5f2e4-a"
        self.oid_b = "org-s5f2e4-b"
        await self.tdb.organisations.insert_many([
            {"id": self.oid_a, "name": "Apex College", "timezone": "Asia/Kolkata", "active": True},
            {"id": self.oid_b, "name": "Other College", "timezone": "Asia/Kolkata", "active": True},
        ])
        self.hr_a = {"id": "hr-a", "org_id": self.oid_a, "role": "hr_admin", "name": "HR A"}
        self.emp_role = {"id": "e-role", "org_id": self.oid_a, "role": "employee", "name": "Emp"}
        self.hod_role = {"id": "h-role", "org_id": self.oid_a, "role": "hod", "name": "HOD"}

    async def asyncTearDown(self):
        for mod, orig in self._orig_dbs:
            mod.db = orig
        att_svc.invalidate_org_cache()
        if hasattr(self, "client"):
            await self.client.drop_database(TEST_DB_NAME)
            self.client.close()

    async def test_01_accurate_summary_counts_default_shift_future_expired_and_overrides(self):
        s_def = await sh_svc.create_shift(self.oid_a, self.hr_a["id"], {"name": "General Default", "shift_start": "09:00", "shift_end": "17:00", "is_default": True})
        s_teach = await sh_svc.create_shift(self.oid_a, self.hr_a["id"], {"name": "Teaching Shift", "shift_start": "08:30", "shift_end": "16:30"})
        s_ovr = await sh_svc.create_shift(self.oid_a, self.hr_a["id"], {"name": "Exam Override", "shift_start": "07:30", "shift_end": "15:30"})
        s_inact = await sh_svc.create_shift(self.oid_a, self.hr_a["id"], {"name": "Archived Shift", "shift_start": "11:00", "shift_end": "19:00", "active": False})
        self.assertFalse(s_inact["active"])

        await self.tdb.users.insert_many([
            {"id": "u1", "org_id": self.oid_a, "name": "Alice Override", "employee_code": "E001", "role": "employee", "department": "CSE", "designation": "Lecturer", "active": True},
            {"id": "u2", "org_id": self.oid_a, "name": "Bob Individual", "employee_code": "E002", "role": "employee", "department": "ECE", "designation": "Lab Tech", "active": True},
            {"id": "u3", "org_id": self.oid_a, "name": "Cara Designation", "employee_code": "E003", "role": "employee", "department": "MECH", "designation": "Professor", "active": True},
            {"id": "u4", "org_id": self.oid_a, "name": "Dan Department", "employee_code": "E004", "role": "employee", "department": "Library", "designation": "Clerk", "active": True},
            {"id": "u5", "org_id": self.oid_a, "name": "Eve Default Only", "employee_code": "E005", "role": "employee", "department": "Admin", "designation": "Assistant", "active": True},
            {"id": "u6", "org_id": self.oid_a, "name": "Frank Future Expired", "employee_code": "E006", "role": "employee", "department": "Admin", "designation": "Assistant", "active": True},
            {"id": "u_inactive", "org_id": self.oid_a, "name": "Exited Staff", "employee_code": "E999", "role": "employee", "active": False},
            {"id": "u_org_b", "org_id": self.oid_b, "name": "Org B Staff", "employee_code": "B001", "role": "employee", "active": True},
        ])

        today = "2026-12-29"
        # Explicit assignments: u1 (override + employee = must NOT double count!), u2 (employee), u3 (designation), u4 (department)
        await sh_svc.assign_roster(self.oid_a, self.hr_a["id"], scope="employee", user_id="u1", shift_id=s_teach["id"], effective_from="2026-12-01")
        await sh_svc.assign_roster(self.oid_a, self.hr_a["id"], scope="override", user_id="u1", shift_id=s_ovr["id"], effective_from=today, effective_to=today)
        await sh_svc.assign_roster(self.oid_a, self.hr_a["id"], scope="employee", user_id="u2", shift_id=s_teach["id"], effective_from="2026-12-01")
        await sh_svc.assign_roster(self.oid_a, self.hr_a["id"], scope="designation", designation="Professor", shift_id=s_teach["id"], effective_from="2026-12-01")
        await sh_svc.assign_roster(self.oid_a, self.hr_a["id"], scope="department", department="Library", shift_id=s_teach["id"], effective_from="2026-12-01")

        # Expired + future rosters for u6 -> must remain unassigned/default_shift on 2026-12-29
        await sh_svc.assign_roster(self.oid_a, self.hr_a["id"], scope="employee", user_id="u6", shift_id=s_teach["id"], effective_from="2026-11-01", effective_to="2026-12-15")
        await sh_svc.assign_roster(self.oid_a, self.hr_a["id"], scope="employee", user_id="u6", shift_id=s_teach["id"], effective_from="2027-01-10")

        summ_a = await sh_svc.get_shift_summary_dashboard(self.oid_a, as_of_date=today)
        self.assertEqual(summ_a["total_employees"], 6)
        self.assertEqual(summ_a["assigned_employees"], 4)
        self.assertEqual(summ_a["unassigned_employees"], 2)
        self.assertEqual(summ_a["default_shift_employees"], 2)
        self.assertEqual(summ_a["active_shifts"], 3)
        self.assertEqual(summ_a["inactive_shifts"], 1)

        # Cross-institution isolation
        summ_b = await sh_svc.get_shift_summary_dashboard(self.oid_b, as_of_date=today)
        self.assertEqual(summ_b["total_employees"], 1)
        self.assertEqual(summ_b["assigned_employees"], 0)
        self.assertEqual(summ_b["unassigned_employees"], 1)

        # Overview filters & bulk replacement refresh
        ov_unassigned = await sh_svc.list_employees_shift_overview(self.oid_a, status="unassigned", as_of_date=today)
        self.assertEqual(ov_unassigned["total"], 2)
        self.assertEqual({x["user_id"] for x in ov_unassigned["items"]}, {"u5", "u6"})
        self.assertTrue(all(x["assignment_source"] == "Default Shift" for x in ov_unassigned["items"]))

        ov_search = await sh_svc.list_employees_shift_overview(self.oid_a, search="Alice", as_of_date=today)
        self.assertEqual(ov_search["total"], 1)
        self.assertEqual(ov_search["items"][0]["assignment_source"], "Temporary Shift")
        self.assertEqual(ov_search["items"][0]["current_shift_id"], s_ovr["id"])

        # Bulk assign u5 & u6 -> dashboard refreshes immediately to 6 assigned, 0 unassigned
        await sh_svc.assign_rosters_bulk(
            self.oid_a, self.hr_a["id"],
            user_ids=["u5", "u6"], shift_id=s_teach["id"], effective_from="2026-12-20", effective_to="2026-12-31",
            auto_close_previous=True,
        )
        summ_after = await sh_svc.get_shift_summary_dashboard(self.oid_a, as_of_date=today)
        self.assertEqual(summ_after["assigned_employees"], 6)
        self.assertEqual(summ_after["unassigned_employees"], 0)

        # Unauthorized access blocked (employee & HOD cannot access HR summary/overview)
        guard = core.require_roles("org_admin", "hr_admin", "principal")
        for unauth in (self.emp_role, self.hod_role):
            with self.assertRaises(HTTPException) as ctx:
                await guard(user=unauth)
            self.assertEqual(ctx.exception.status_code, 403)

        # Suppress unused s_def warning
        self.assertIsNotNone(s_def["id"])

    async def test_02_scale_10000_synthetic_employees_summary_and_pagination(self):
        s_def = await sh_svc.create_shift(self.oid_a, self.hr_a["id"], {"name": "Scale Default", "shift_start": "09:00", "shift_end": "17:30", "is_default": True})
        s_lab = await sh_svc.create_shift(self.oid_a, self.hr_a["id"], {"name": "Scale Lab Shift", "shift_start": "08:00", "shift_end": "16:00"})

        # Insert 10,000 synthetic employees in batches
        depts = ["CSE", "ECE", "MECH", "CIVIL", "MBA"]
        desigs = ["Professor", "Assistant Professor", "Lab Instructor", "Admin Staff"]
        docs = [
            {
                "id": f"scale-u-{i:05d}",
                "org_id": self.oid_a,
                "name": f"Staff Member {i:05d}",
                "employee_code": f"EMP{i:05d}",
                "role": "employee",
                "department": depts[i % len(depts)],
                "designation": desigs[i % len(desigs)],
                "active": True,
            }
            for i in range(10000)
        ]
        await self.tdb.users.insert_many(docs)

        # Assign department roster for CSE (2,000 employees) + 200 individual rosters
        await sh_svc.assign_roster(self.oid_a, self.hr_a["id"], scope="department", department="CSE", shift_id=s_lab["id"], effective_from="2026-12-01")
        extra_rosters = [
            {
                "id": f"r-scale-{i}",
                "org_id": self.oid_a,
                "scope": "employee",
                "priority_tier": 2,
                "user_id": f"scale-u-{i:05d}",
                "shift_id": s_lab["id"],
                "shift_name": s_lab["name"],
                "effective_from": "2026-12-01",
                "effective_to": None,
                "status": "active",
            }
            for i in range(1, 250)
            if i % 5 != 0  # 200 non-CSE employees
        ]
        await self.tdb.rosters.insert_many(extra_rosters)

        t0 = time.perf_counter()
        summ = await sh_svc.get_shift_summary_dashboard(self.oid_a, as_of_date="2026-12-29")
        summ_ms = (time.perf_counter() - t0) * 1000.0

        t1 = time.perf_counter()
        page1 = await sh_svc.list_employees_shift_overview(
            self.oid_a, status="assigned", page=1, page_size=25, as_of_date="2026-12-29"
        )
        ov_ms = (time.perf_counter() - t1) * 1000.0

        self.assertEqual(summ["total_employees"], 10000)
        self.assertEqual(summ["assigned_employees"], 2000 + len(extra_rosters))
        self.assertEqual(summ["unassigned_employees"], 10000 - (2000 + len(extra_rosters)))
        self.assertEqual(len(page1["items"]), 25)
        self.assertEqual(page1["total"], summ["assigned_employees"])
        print(f"\n[SCALE-10K] summary(10,000 emps): {summ_ms:.1f} ms | paginated overview(page 1/25): {ov_ms:.1f} ms")
        self.assertLess(summ_ms, 5000.0)
        self.assertLess(ov_ms, 5000.0)
        self.assertIsNotNone(s_def["id"])


if __name__ == "__main__":
    unittest.main()
