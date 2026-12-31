"""
Stage 5F.2E.10E.4B — Designation-Based Shift Assignment, Override Removal & Priority Resolution Tests.
Runs strictly against isolated disposable localhost MongoDB with synthetic data only.
"""
from __future__ import annotations

import asyncio
from datetime import datetime, timedelta, timezone
import sys
import unittest
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parents[1]
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from core import db  # noqa: E402
from server import ensure_indexes  # noqa: E402
from services.attendance_service import invalidate_org_cache, record_unified_punch  # noqa: E402
from services.shift_service import (  # noqa: E402
    assign_roster,
    create_shift,
    list_employees_shift_overview,
    remove_individual_shift_override,
    resolve_effective_shift_detailed,
)

IST = timezone(timedelta(hours=5, minutes=30))


class Stage5F2E10E4BDesignationShiftTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        db.client._io_loop = asyncio.get_running_loop()
        if "prod" in db.name.lower() or "staging" in db.name.lower():
            raise RuntimeError(f"Refusing to run on non-test DB: {db.name}")
        for coll in (
            "organisations", "users", "shifts", "rosters", "departments",
            "attendance", "punch_requests", "audit_logs", "notifications", "holidays", "settings",
        ):
            await db[coll].delete_many({})
        await ensure_indexes()

        now_iso = datetime.now(timezone.utc).isoformat()
        self.org_a = "org_10e4b_a"
        self.org_b = "org_10e4b_b"
        await db.organisations.insert_many([
            {
                "id": self.org_a,
                "name": "Aurora Engineering College",
                "slug": "aurora-10e4b",
                "joining_code": "AUR10E",
                "status": "active",
                "attendance_config": {"geofence": False, "mobile_punch": True, "web_punch": True},
                "attendance_policy": {"timezone": "Asia/Kolkata", "working_days": ["mon", "tue", "wed", "thu", "fri"], "saturday_rule": "all_off"},
                "created_at": now_iso,
            },
            {
                "id": self.org_b,
                "name": "Boreal College",
                "slug": "boreal-10e4b",
                "joining_code": "BOR10E",
                "status": "active",
                "attendance_config": {"geofence": False, "mobile_punch": True, "web_punch": True},
                "attendance_policy": {"timezone": "Asia/Kolkata"},
                "created_at": now_iso,
            },
        ])
        invalidate_org_cache(self.org_a)
        invalidate_org_cache(self.org_b)

        await db.departments.insert_one({"id": "dept_cse", "org_id": self.org_a, "name": "Computer Science"})

        # Synthetic shifts (exact test examples from Stage 10E.4B specification)
        self.sh_default = await create_shift(self.org_a, "hr1", {"name": "Institution Default", "shift_start": "09:30", "shift_end": "18:30", "is_default": True})
        self.sh_teach = await create_shift(self.org_a, "hr1", {"name": "Teaching Shift", "shift_start": "08:45", "shift_end": "17:30"})
        self.sh_ap = await create_shift(self.org_a, "hr1", {"name": "Assistant Professor Shift", "shift_start": "09:00", "shift_end": "16:00"})
        self.sh_hod = await create_shift(self.org_a, "hr1", {"name": "HOD Shift", "shift_start": "08:30", "shift_end": "16:30"})
        self.sh_hr = await create_shift(self.org_a, "hr1", {"name": "HR Admin Shift", "shift_start": "09:30", "shift_end": "18:00"})
        self.sh_pri = await create_shift(self.org_a, "hr1", {"name": "Principal Shift", "shift_start": "09:00", "shift_end": "17:00"})
        self.sh_dept = await create_shift(self.org_a, "hr1", {"name": "CSE Dept Shift", "shift_start": "10:00", "shift_end": "17:00"})
        self.sh_night = await create_shift(self.org_a, "hr1", {"name": "Night Security", "shift_start": "22:00", "shift_end": "06:00", "is_overnight": True})

        self.emp1 = {"id": "u_emp1", "org_id": self.org_a, "name": "Asha AP", "email": "asha@a.test", "employee_code": "EMP01", "department": "Computer Science", "department_id": "dept_cse", "designation": "Assistant Professor", "role": "employee", "active": True}
        self.emp2 = {"id": "u_emp2", "org_id": self.org_a, "name": "Bala AP", "email": "bala@a.test", "employee_code": "EMP02", "department": "Computer Science", "department_id": "dept_cse", "designation": "Assistant Professor", "role": "employee", "active": True}
        self.hod = {"id": "u_hod", "org_id": self.org_a, "name": "Dr. Chitra", "email": "chitra@a.test", "employee_code": "HOD01", "department": "Computer Science", "department_id": "dept_cse", "designation": "Head of Department", "role": "hod", "active": True}
        self.hr = {"id": "u_hr", "org_id": self.org_a, "name": "Deepak HR", "email": "deepak@a.test", "employee_code": "HR01", "department": "Administration", "designation": "HR Administrator", "role": "hr_admin", "active": True}
        self.pri = {"id": "u_pri", "org_id": self.org_a, "name": "Dr. Esha", "email": "esha@a.test", "employee_code": "PRI01", "department": "Administration", "designation": "Principal", "role": "principal", "active": True}
        self.staff_dept = {"id": "u_lab", "org_id": self.org_a, "name": "Farhan Lab", "email": "farhan@a.test", "employee_code": "LAB01", "department": "Computer Science", "department_id": "dept_cse", "designation": "Lab Assistant", "role": "employee", "active": True}
        self.staff_def = {"id": "u_gen", "org_id": self.org_a, "name": "Gita Clerk", "email": "gita@a.test", "employee_code": "CLK01", "department": "Library", "designation": "Clerk", "role": "employee", "active": True}
        self.emp_b = {"id": "u_b1", "org_id": self.org_b, "name": "Beta AP", "email": "beta@b.test", "employee_code": "B01", "department": "CSE", "designation": "Assistant Professor", "role": "employee", "active": True}
        await db.users.insert_many([self.emp1, self.emp2, self.hod, self.hr, self.pri, self.staff_dept, self.staff_def, self.emp_b])

    async def test_01_individual_override_shadowing_then_removal_inherits_designation(self):
        # Assign 4 designation shifts (Tier 3)
        await assign_roster(self.org_a, "u_hr", scope="designation", designation="Assistant Professor", shift_id=self.sh_ap["id"], effective_from="2026-01-01")
        await assign_roster(self.org_a, "u_hr", scope="designation", designation="Head of Department", shift_id=self.sh_hod["id"], effective_from="2026-01-01")
        await assign_roster(self.org_a, "u_hr", scope="designation", designation="HR Administrator", shift_id=self.sh_hr["id"], effective_from="2026-01-01")
        await assign_roster(self.org_a, "u_hr", scope="designation", designation="Principal", shift_id=self.sh_pri["id"], effective_from="2026-01-01")

        # Reproduce exact staging state: EMP01, HOD01, HR01, PRI01 have Individual Teaching Shift (08:45-17:30)
        for u in (self.emp1, self.hod, self.hr, self.pri):
            await assign_roster(self.org_a, "u_hr", scope="employee", user_id=u["id"], shift_id=self.sh_teach["id"], effective_from="2026-01-01")

        # Verify Tier 2 Individual overrides shadow Tier 3 Designation (while EMP02 without override already gets AP shift!)
        s_e1, m_e1 = await resolve_effective_shift_detailed(self.org_a, self.emp1, "2027-01-04")
        s_e2, m_e2 = await resolve_effective_shift_detailed(self.org_a, self.emp2, "2027-01-04")
        self.assertEqual(s_e1["name"], "Teaching Shift")
        self.assertEqual(m_e1["tier"], 2)
        self.assertEqual(s_e2["name"], "Assistant Professor Shift")
        self.assertEqual(m_e2["tier"], 3)

        # Record historical attendance for EMP01 under Teaching Shift BEFORE removing override
        t_in = datetime(2027, 1, 4, 8, 45, tzinfo=IST)
        t_out = datetime(2027, 1, 4, 17, 30, tzinfo=IST)
        await record_unified_punch(oid=self.org_a, user=self.emp1, action="in", method="web", source="web", event_time=t_in, request_id="hist-in")
        await record_unified_punch(oid=self.org_a, user=self.emp1, action="out", method="web", source="web", event_time=t_out, request_id="hist-out")

        # Remove Individual overrides for all 4 employees -> each immediately inherits its Designation shift!
        expected = [
            (self.emp1, "Assistant Professor Shift", "09:00", "16:00"),
            (self.hod, "HOD Shift", "08:30", "16:30"),
            (self.hr, "HR Admin Shift", "09:30", "18:00"),
            (self.pri, "Principal Shift", "09:00", "17:00"),
        ]
        for u, exp_name, exp_start, exp_end in expected:
            rem = await remove_individual_shift_override(self.org_a, u["id"], "u_hr")
            self.assertEqual(rem["resolved_shift"]["name"], exp_name)
            self.assertEqual(rem["resolved_shift"]["shift_start"], exp_start)
            self.assertEqual(rem["resolved_shift"]["shift_end"], exp_end)
            self.assertEqual(rem["resolved_shift"]["tier"], 3)

        # Verify Employee Overview shows accurate Designation source & resolved timings
        ov = await list_employees_shift_overview(self.org_a, as_of_date="2027-01-05")
        by_id = {r["user_id"]: r for r in ov["items"]}
        self.assertEqual(by_id["u_emp1"]["assignment_source"], "By Designation")
        self.assertEqual(by_id["u_emp1"]["current_shift_name"], "Assistant Professor Shift")
        self.assertEqual(by_id["u_hod"]["current_shift_name"], "HOD Shift")
        self.assertEqual(by_id["u_hr"]["current_shift_name"], "HR Admin Shift")
        self.assertEqual(by_id["u_pri"]["current_shift_name"], "Principal Shift")

        # Historical attendance snapshot for 2027-01-04 remains preserved under Teaching Shift
        hist_att = await db.attendance.find_one({"org_id": self.org_a, "user_id": "u_emp1", "date": "2027-01-04"}, {"_id": 0})
        self.assertEqual(hist_att["shift_snapshot"]["name"], "Teaching Shift")

    async def test_02_full_five_tier_fallback_expiry_future_new_emp_designation_change_overnight_and_isolation(self):
        await assign_roster(self.org_a, "u_hr", scope="department", department_id="dept_cse", shift_id=self.sh_dept["id"], effective_from="2026-01-01")
        await assign_roster(self.org_a, "u_hr", scope="designation", designation="Assistant Professor", shift_id=self.sh_ap["id"], effective_from="2026-01-01")
        # Future-dated designation shift for Security Guard (overnight) starting 2027-02-01
        await assign_roster(self.org_a, "u_hr", scope="designation", designation="Security Guard", shift_id=self.sh_night["id"], effective_from="2027-02-01")
        # Temporary override for EMP01 from 2027-01-10 to 2027-01-12
        await assign_roster(self.org_a, "u_hr", scope="override", user_id="u_emp1", shift_id=self.sh_hod["id"], effective_from="2027-01-10", effective_to="2027-01-12")

        # Tier 1 temporary override active on 2027-01-11, expired on 2027-01-13 -> falls back to Tier 3 Designation
        s_ov, m_ov = await resolve_effective_shift_detailed(self.org_a, self.emp1, "2027-01-11")
        s_post, m_post = await resolve_effective_shift_detailed(self.org_a, self.emp1, "2027-01-13")
        self.assertEqual(s_ov["name"], "HOD Shift")
        self.assertEqual(m_ov["tier"], 1)
        self.assertEqual(s_post["name"], "Assistant Professor Shift")
        self.assertEqual(m_post["tier"], 3)

        # Tier 4 Department fallback for Lab Assistant (no designation roster)
        s_dept, m_dept = await resolve_effective_shift_detailed(self.org_a, self.staff_dept, "2027-01-11")
        self.assertEqual(s_dept["name"], "CSE Dept Shift")
        self.assertEqual(m_dept["tier"], 4)

        # Tier 5 Institution Default fallback for Clerk (no designation or dept roster)
        s_def, m_def = await resolve_effective_shift_detailed(self.org_a, self.staff_def, "2027-01-11")
        self.assertEqual(s_def["name"], "Institution Default")
        self.assertEqual(m_def["tier"], 5)

        # New employee automatically inherits Assistant Professor shift
        new_emp = {"id": "u_new", "org_id": self.org_a, "name": "New AP", "email": "new@a.test", "designation": "Assistant Professor", "department": "CSE", "role": "employee", "active": True}
        s_new, m_new = await resolve_effective_shift_detailed(self.org_a, new_emp, "2027-01-15")
        self.assertEqual(s_new["name"], "Assistant Professor Shift")
        self.assertEqual(m_new["tier"], 3)

        # Designation change to Security Guard respects future effective date (default before 2027-02-01, overnight on 2027-02-01)
        sec_emp = {**new_emp, "designation": "Security Guard", "department": "Security"}
        s_pre, _ = await resolve_effective_shift_detailed(self.org_a, sec_emp, "2027-01-25")
        s_fut, _ = await resolve_effective_shift_detailed(self.org_a, sec_emp, "2027-02-01")
        self.assertEqual(s_pre["name"], "Institution Default")
        self.assertEqual(s_fut["name"], "Night Security")
        self.assertTrue(s_fut["is_overnight"])

        # Cross-org isolation: Org B's Assistant Professor does NOT inherit Org A's shift
        s_b, _ = await resolve_effective_shift_detailed(self.org_b, self.emp_b, "2027-01-15")
        self.assertNotEqual(s_b.get("name"), "Assistant Professor Shift")


if __name__ == "__main__":
    unittest.main()
