"""
Stage 5F.2E.3B Comprehensive Regression & Performance Test Suite
Flexible Institutional Shift Management — Backend Engine & Attendance Calculation Fixes

Runs against an isolated local MongoDB test database with synthetic data only.
Never touches live staging/production databases or sends real emails.
"""
from __future__ import annotations

import asyncio
import os
import sys
import time
import unittest
from datetime import date, datetime, timedelta, timezone
from unittest.mock import AsyncMock, patch

from fastapi import HTTPException
from motor.motor_asyncio import AsyncIOMotorClient

BACKEND_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
if BACKEND_DIR not in sys.path:
    sys.path.insert(0, BACKEND_DIR)

# Ensure safe local test environment before importing app modules
os.environ.setdefault("APP_ENV", "development")
os.environ.setdefault("JWT_SECRET", "stage5f2e3b_local_test_jwt_secret_key_min_32_chars_001")
os.environ.setdefault("OTP_HMAC_SECRET", "stage5f2e3b_local_test_otp_hmac_secret_min_32_chars_002")

import core
from routers import organisations as org_router
from routers import stage3_institutional as s3
from routers import stage3c_hr_payroll as hr_router
from services import attendance_service as att_svc
from services import shift_service as sh_svc
import server


LOCAL_MONGO_URL = os.environ.get("TEST_MONGO_URL", "mongodb://localhost:27017")
TEST_DB_NAME = f"clockin_test_s5f2e3b_{os.getpid()}"


class TestStage5F2E3BShiftManagement(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.client = AsyncIOMotorClient(LOCAL_MONGO_URL, serverSelectionTimeoutMS=3000)
        try:
            await self.client.admin.command("ping")
        except Exception as exc:
            self.client.close()
            self.skipTest(f"Local MongoDB unavailable at {LOCAL_MONGO_URL}: {exc}")

        self.tdb = self.client[TEST_DB_NAME]
        await self.client.drop_database(TEST_DB_NAME)

        # Bind all module db references to isolated test DB
        self._orig_dbs = []
        for mod in (core, att_svc, sh_svc, s3, org_router, hr_router, server):
            if hasattr(mod, "db"):
                self._orig_dbs.append((mod, mod.db))
                mod.db = self.tdb

        att_svc.invalidate_org_cache()

        # Create required indexes in isolated test DB
        await self.tdb.notifications.create_index(
            [("org_id", 1), ("dedup_key", 1)],
            unique=True,
            partialFilterExpression={"dedup_key": {"$type": "string"}},
        )
        await self.tdb.attendance.create_index([("org_id", 1), ("user_id", 1), ("date", 1)], unique=True)
        await self.tdb.shifts.create_index([("org_id", 1), ("id", 1)], unique=True)
        await self.tdb.rosters.create_index([("org_id", 1), ("id", 1)], unique=True)

        # Seed two independent synthetic institutions
        self.oid_a = "org-inst-a"
        self.oid_b = "org-inst-b"
        await self.tdb.organisations.insert_many([
            {
                "id": self.oid_a,
                "name": "Apex Engineering College",
                "timezone": "Asia/Kolkata",
                "active": True,
                "attendance_config": {"mobile_gps": True, "geofence": True, "web": True, "hybrid": True, "selfie": False, "biometric_hardware": True, "hardware_only": False},
                "attendance_policy": {
                    "timezone": "Asia/Kolkata",
                    "working_days": ["mon", "tue", "wed", "thu", "fri", "sat"],
                    "saturday_rule": "alternate_even_off",
                    "min_working_hours": 8.0,
                    "half_day_hours": 4.5,
                    "short_hours_action": "hr_review",
                    "allow_multi_session": True,
                    "reject_mock_gps": True,
                    "block_punch_without_campus": True,
                },
            },
            {
                "id": self.oid_b,
                "name": "Beacon Medical Institute",
                "timezone": "Asia/Kolkata",
                "active": True,
                "attendance_config": {"mobile_gps": True, "geofence": False, "web": True, "hybrid": True, "selfie": False},
                "attendance_policy": {"timezone": "Asia/Kolkata", "saturday_rule": "all_off"},
            },
        ])

        await self.tdb.offices.insert_many([
            {"id": "campus-a1", "org_id": self.oid_a, "name": "Main Campus A", "lat": 17.4400, "lng": 78.3489, "radius_m": 500, "active": True},
            {"id": "campus-a2", "org_id": self.oid_a, "name": "North Campus A", "lat": 17.5000, "lng": 78.4000, "radius_m": 500, "active": True},
        ])
        await self.tdb.departments.insert_many([
            {"id": "dept-cse", "org_id": self.oid_a, "name": "Computer Science"},
            {"id": "dept-admin", "org_id": self.oid_a, "name": "Administration"},
        ])

        self.hr_a = {"id": "hr-a", "org_id": self.oid_a, "role": "hr_admin", "name": "HR A", "email": "hr.a@example.test"}
        self.hod_a = {"id": "hod-a", "org_id": self.oid_a, "role": "hod", "name": "HOD CSE", "department": "Computer Science", "department_id": "dept-cse"}
        self.hr_b = {"id": "hr-b", "org_id": self.oid_b, "role": "hr_admin", "name": "HR B", "email": "hr.b@example.test"}
        self.emp_a1 = {
            "id": "emp-a1",
            "org_id": self.oid_a,
            "role": "employee",
            "name": "Prof. Rao",
            "employee_code": "FAC001",
            "email": "rao@example.test",
            "department": "Computer Science",
            "department_id": "dept-cse",
            "designation": "Assistant Professor",
            "office_id": "campus-a1",
            "active": True,
            "leave_balance": {"casual": 12.0, "sick": 10.0, "earned": 15.0},
        }
        self.emp_b1 = {
            "id": "emp-b1",
            "org_id": self.oid_b,
            "role": "employee",
            "name": "Dr. Sen",
            "employee_code": "MED001",
            "email": "sen@example.test",
            "department": "Pathology",
            "designation": "Resident",
            "active": True,
        }
        await self.tdb.users.insert_many([self.hr_a, self.hod_a, self.hr_b, self.emp_a1, self.emp_b1])

    async def asyncTearDown(self):
        for mod, orig in self._orig_dbs:
            mod.db = orig
        att_svc.invalidate_org_cache()
        if hasattr(self, "client"):
            await self.client.drop_database(TEST_DB_NAME)
            self.client.close()

    async def test_01_shift_crud_validation_duplicate_deactivate_safe_delete_and_history(self):
        # Contradictory break policy rejected
        with self.assertRaises(HTTPException) as ctx:
            await sh_svc.create_shift(self.oid_a, self.hr_a["id"], {
                "name": "Bad Break Shift",
                "shift_start": "09:00",
                "shift_end": "17:00",
                "break_minutes": 60,
                "break_paid": True,
                "break_deduction_enabled": True,
            })
        self.assertEqual(ctx.exception.status_code, 400)

        # Contradictory half_day_hours >= min_working_hours rejected
        with self.assertRaises(HTTPException) as ctx:
            await sh_svc.create_shift(self.oid_a, self.hr_a["id"], {
                "name": "Bad Threshold Shift",
                "shift_start": "09:00",
                "shift_end": "17:00",
                "min_working_hours": 6.0,
                "half_day_hours": 6.0,
            })
        self.assertEqual(ctx.exception.status_code, 400)

        # Saturday hours with saturday_rule=all_off rejected
        with self.assertRaises(HTTPException) as ctx:
            await sh_svc.create_shift(self.oid_a, self.hr_a["id"], {
                "name": "Bad Sat Shift",
                "shift_start": "09:00",
                "shift_end": "17:00",
                "saturday_rule": "all_off",
                "saturday_shift_start": "09:00",
                "saturday_shift_end": "13:00",
            })
        self.assertEqual(ctx.exception.status_code, 400)

        # Create teaching (default) & non-teaching shifts
        s_teach = await sh_svc.create_shift(self.oid_a, self.hr_a["id"], {
            "name": "Teaching Shift",
            "template_type": "teaching",
            "shift_start": "08:30",
            "shift_end": "16:30",
            "grace_minutes": 10,
            "break_minutes": 45,
            "min_working_hours": 7.5,
            "half_day_hours": 4.0,
            "is_default": True,
        })
        s_nonteach = await sh_svc.create_shift(self.oid_a, self.hr_a["id"], {
            "name": "Non-Teaching Admin Shift",
            "template_type": "non_teaching",
            "shift_start": "09:30",
            "shift_end": "18:30",
            "grace_minutes": 15,
            "break_minutes": 60,
        })
        self.assertEqual(s_teach["version"], 1)

        # Duplicate shift
        s_dup = await sh_svc.duplicate_shift(self.oid_a, s_nonteach["id"], self.hr_a["id"])
        self.assertEqual(s_dup["name"], "Non-Teaching Admin Shift (Copy)")
        self.assertFalse(s_dup["is_default"])

        # Edit shift increments version and logs shift_history
        s_updated = await sh_svc.update_shift(self.oid_a, s_nonteach["id"], self.hr_a["id"], {
            "name": "Non-Teaching Admin Shift",
            "template_type": "non_teaching",
            "shift_start": "09:00",
            "shift_end": "18:00",
            "grace_minutes": 20,
            "break_minutes": 60,
        })
        self.assertEqual(s_updated["version"], 2)
        hist = await sh_svc.get_shift_history(self.oid_a, s_nonteach["id"])
        self.assertGreaterEqual(len(hist), 2)

        # Cannot deactivate or delete default shift
        with self.assertRaises(HTTPException) as ctx:
            await sh_svc.set_shift_status(self.oid_a, s_teach["id"], False, self.hr_a["id"])
        self.assertEqual(ctx.exception.status_code, 409)
        with self.assertRaises(HTTPException) as ctx:
            await sh_svc.delete_shift_safe(self.oid_a, s_teach["id"], self.hr_a["id"])
        self.assertEqual(ctx.exception.status_code, 409)

        # Assign s_nonteach to roster -> cannot deactivate or delete while referenced
        await sh_svc.assign_roster(
            self.oid_a, self.hr_a["id"],
            scope="employee", user_id=self.emp_a1["id"], shift_id=s_nonteach["id"], effective_from="2026-12-01",
        )
        with self.assertRaises(HTTPException) as ctx:
            await sh_svc.set_shift_status(self.oid_a, s_nonteach["id"], False, self.hr_a["id"])
        self.assertEqual(ctx.exception.status_code, 409)
        with self.assertRaises(HTTPException) as ctx:
            await sh_svc.delete_shift_safe(self.oid_a, s_nonteach["id"], self.hr_a["id"])
        self.assertEqual(ctx.exception.status_code, 409)

        # Unused duplicate shift CAN be deactivated, reactivated, and deleted safely
        deact = await sh_svc.set_shift_status(self.oid_a, s_dup["id"], False, self.hr_a["id"])
        self.assertFalse(deact["active"])
        react = await sh_svc.set_shift_status(self.oid_a, s_dup["id"], True, self.hr_a["id"])
        self.assertTrue(react["active"])
        deleted = await sh_svc.delete_shift_safe(self.oid_a, s_dup["id"], self.hr_a["id"])
        self.assertTrue(deleted["deleted"])

    async def test_02_strict_five_tier_priority_and_no_10_record_truncation(self):
        s_def = await sh_svc.create_shift(self.oid_a, self.hr_a["id"], {"name": "S5 Default", "shift_start": "09:30", "shift_end": "18:30", "is_default": True})
        s_dept = await sh_svc.create_shift(self.oid_a, self.hr_a["id"], {"name": "S4 Dept", "shift_start": "09:00", "shift_end": "17:30"})
        s_desig = await sh_svc.create_shift(self.oid_a, self.hr_a["id"], {"name": "S3 Desig", "shift_start": "08:30", "shift_end": "16:30"})
        s_emp_direct = await sh_svc.create_shift(self.oid_a, self.hr_a["id"], {"name": "S2 Direct", "shift_start": "08:00", "shift_end": "16:00"})
        s_emp_roster = await sh_svc.create_shift(self.oid_a, self.hr_a["id"], {"name": "S2 Roster", "shift_start": "10:00", "shift_end": "18:00"})
        s_override = await sh_svc.create_shift(self.oid_a, self.hr_a["id"], {"name": "S1 Override", "shift_start": "07:00", "shift_end": "15:00"})

        target = "2026-12-29"

        # Tier 5: Default
        sh, meta = await sh_svc.resolve_effective_shift_detailed(self.oid_a, self.emp_a1, target)
        self.assertEqual(sh["id"], s_def["id"])
        self.assertEqual(meta["tier"], 5)

        # Tier 4: Department (by canonical department_id)
        await sh_svc.assign_roster(self.oid_a, self.hr_a["id"], scope="department", department_id="dept-cse", shift_id=s_dept["id"], effective_from="2026-12-01")
        sh, meta = await sh_svc.resolve_effective_shift_detailed(self.oid_a, self.emp_a1, target)
        self.assertEqual(sh["id"], s_dept["id"])
        self.assertEqual(meta["tier"], 4)

        # Tier 3: Designation overrides Department
        await sh_svc.assign_roster(self.oid_a, self.hr_a["id"], scope="designation", designation="Assistant Professor", shift_id=s_desig["id"], effective_from="2026-12-01")
        sh, meta = await sh_svc.resolve_effective_shift_detailed(self.oid_a, self.emp_a1, target)
        self.assertEqual(sh["id"], s_desig["id"])
        self.assertEqual(meta["tier"], 3)

        # Tier 2 (direct user.shift_id) overrides Designation & Department
        emp_with_direct = {**self.emp_a1, "shift_id": s_emp_direct["id"]}
        sh, meta = await sh_svc.resolve_effective_shift_detailed(self.oid_a, emp_with_direct, target)
        self.assertEqual(sh["id"], s_emp_direct["id"])
        self.assertEqual(meta["tier"], 2)

        # Tier 2 (employee roster) overrides direct user.shift_id — EVEN WITH 15 NEWER DEPARTMENT ROSTERS!
        await sh_svc.assign_roster(self.oid_a, self.hr_a["id"], scope="employee", user_id=self.emp_a1["id"], shift_id=s_emp_roster["id"], effective_from="2026-11-01")
        # Insert 15 newer non-overlapping department rosters for other dates/depts to verify no .to_list(10) truncation
        extra_rosters = [
            {
                "id": f"r-noise-{i}",
                "org_id": self.oid_a,
                "scope": "department",
                "department_id": "dept-cse",
                "department": "Computer Science",
                "shift_id": s_dept["id"],
                "effective_from": f"2026-12-{10 + (i % 15):02d}",
                "effective_to": f"2026-12-{10 + (i % 15):02d}",
                "status": "active",
            }
            for i in range(15)
        ]
        await self.tdb.rosters.insert_many(extra_rosters)
        sh, meta = await sh_svc.resolve_effective_shift_detailed(self.oid_a, emp_with_direct, target)
        self.assertEqual(sh["id"], s_emp_roster["id"])
        self.assertEqual(meta["tier"], 2)

        # Tier 1: Approved Temporary Override beats everything
        await sh_svc.assign_roster(
            self.oid_a, self.hr_a["id"],
            scope="override", user_id=self.emp_a1["id"], shift_id=s_override["id"],
            effective_from=target, effective_to=target,
        )
        sh, meta = await sh_svc.resolve_effective_shift_detailed(self.oid_a, emp_with_direct, target)
        self.assertEqual(sh["id"], s_override["id"])
        self.assertEqual(meta["tier"], 1)

        # Next day reverts cleanly to Tier 2 employee roster
        sh_next, meta_next = await sh_svc.resolve_effective_shift_detailed(self.oid_a, emp_with_direct, "2026-12-30")
        self.assertEqual(sh_next["id"], s_emp_roster["id"])
        self.assertEqual(meta_next["tier"], 2)

    async def test_03_overlap_rejection_bulk_over_10_and_concurrent_hr_assignments(self):
        s1 = await sh_svc.create_shift(self.oid_a, self.hr_a["id"], {"name": "Shift A", "shift_start": "09:00", "shift_end": "17:00"})
        s2 = await sh_svc.create_shift(self.oid_a, self.hr_a["id"], {"name": "Shift B", "shift_start": "10:00", "shift_end": "18:00"})

        # Invalid date range rejected
        with self.assertRaises(HTTPException) as ctx:
            await sh_svc.assign_roster(
                self.oid_a, self.hr_a["id"],
                scope="employee", user_id=self.emp_a1["id"], shift_id=s1["id"],
                effective_from="2026-12-20", effective_to="2026-12-10",
            )
        self.assertEqual(ctx.exception.status_code, 400)

        # Create initial roster, then verify overlap is rejected (409)
        await sh_svc.assign_roster(
            self.oid_a, self.hr_a["id"],
            scope="employee", user_id=self.emp_a1["id"], shift_id=s1["id"],
            effective_from="2026-12-01",
        )
        with self.assertRaises(HTTPException) as ctx:
            await sh_svc.assign_roster(
                self.oid_a, self.hr_a["id"],
                scope="employee", user_id=self.emp_a1["id"], shift_id=s2["id"],
                effective_from="2026-12-15",
            )
        self.assertEqual(ctx.exception.status_code, 409)

        # auto_close_previous closes prior open-ended roster at Dec 14
        r2 = await sh_svc.assign_roster(
            self.oid_a, self.hr_a["id"],
            scope="employee", user_id=self.emp_a1["id"], shift_id=s2["id"],
            effective_from="2026-12-15", auto_close_previous=True,
        )
        self.assertEqual(r2["shift_id"], s2["id"])

        # Bulk assignment exceeding 10 employees (15 valid + 1 cross-org invalid)
        bulk_users = [
            {"id": f"bulk-emp-{i}", "org_id": self.oid_a, "role": "employee", "name": f"Staff {i}", "active": True}
            for i in range(15)
        ]
        await self.tdb.users.insert_many(bulk_users)
        res = await sh_svc.assign_rosters_bulk(
            self.oid_a, self.hr_a["id"],
            user_ids=[u["id"] for u in bulk_users] + [self.emp_b1["id"]],
            shift_id=s1["id"],
            effective_from="2027-01-01",
        )
        self.assertEqual(res["assigned_count"], 15)
        self.assertEqual(res["failed_count"], 1)
        self.assertEqual(res["failed"][0]["user_id"], self.emp_b1["id"])

        # Concurrent HR assignments racing on same employee: exactly 1 succeeds, rest get 409
        race_emp = bulk_users[0]["id"]
        results = await asyncio.gather(
            sh_svc.assign_roster(self.oid_a, self.hr_a["id"], scope="employee", user_id=race_emp, shift_id=s2["id"], effective_from="2027-02-01", effective_to="2027-02-28"),
            sh_svc.assign_roster(self.oid_a, self.hr_a["id"], scope="employee", user_id=race_emp, shift_id=s2["id"], effective_from="2027-02-01", effective_to="2027-02-28"),
            sh_svc.assign_roster(self.oid_a, self.hr_a["id"], scope="employee", user_id=race_emp, shift_id=s2["id"], effective_from="2027-02-01", effective_to="2027-02-28"),
            return_exceptions=True,
        )
        # Note: bulk-emp-0 already has open-ended roster from 2027-01-01 so all 3 fail; test on a fresh employee!
        fresh_emp = {"id": "race-emp-fresh", "org_id": self.oid_a, "role": "employee", "name": "Race Staff", "active": True}
        await self.tdb.users.insert_one(fresh_emp)
        race_res = await asyncio.gather(
            sh_svc.assign_roster(self.oid_a, self.hr_a["id"], scope="employee", user_id=fresh_emp["id"], shift_id=s1["id"], effective_from="2027-03-01", effective_to="2027-03-31"),
            sh_svc.assign_roster(self.oid_a, self.hr_a["id"], scope="employee", user_id=fresh_emp["id"], shift_id=s2["id"], effective_from="2027-03-01", effective_to="2027-03-31"),
            sh_svc.assign_roster(self.oid_a, self.hr_a["id"], scope="employee", user_id=fresh_emp["id"], shift_id=s1["id"], effective_from="2027-03-01", effective_to="2027-03-31"),
            return_exceptions=True,
        )
        successes = [r for r in race_res if isinstance(r, dict)]
        conflicts = [r for r in race_res if isinstance(r, HTTPException) and r.status_code == 409]
        self.assertEqual(len(successes), 1)
        self.assertEqual(len(conflicts), 2)

    async def test_04_attendance_classification_breaks_multisession_and_snapshot_preservation(self):
        # Shift with unpaid 60m break, automatic deduction enabled, min 8.0h, half_day 4.5h, default hr_review
        s_unpaid = await sh_svc.create_shift(self.oid_a, self.hr_a["id"], {
            "name": "Unpaid Break Shift",
            "shift_start": "09:00",
            "shift_end": "18:00",
            "grace_minutes": 15,
            "break_minutes": 60,
            "break_paid": False,
            "break_deduction_enabled": True,
            "min_hours_for_break_deduction": 6.0,
            "min_working_hours": 8.0,
            "half_day_hours": 4.5,
            "short_hours_action": "hr_review",
            "is_default": True,
        })
        tz = att_svc.get_org_tz("Asia/Kolkata")

        # Multi-session day: 09:00-13:00 (4h), 1h lunch gap, 14:00-18:00 (4h) -> gross=8.0h, break_h=1.0h -> deducted_break=0.0h (NO DOUBLE DEDUCTION!)
        t1 = datetime(2026, 12, 21, 9, 0, tzinfo=tz)
        t2 = datetime(2026, 12, 21, 13, 0, tzinfo=tz)
        t3 = datetime(2026, 12, 21, 14, 0, tzinfo=tz)
        t4 = datetime(2026, 12, 21, 18, 0, tzinfo=tz)

        r1 = await att_svc.record_unified_punch(oid=self.oid_a, user=self.emp_a1, action="in", source="web", method="wfh", event_time=t1, request_id="ms-1")
        self.assertFalse(r1["record"]["is_late"])
        await att_svc.record_unified_punch(oid=self.oid_a, user=self.emp_a1, action="out", source="web", method="wfh", event_time=t2, request_id="ms-2")

        # Edit shift mid-day -> 2nd punch-in MUST preserve original shift_snapshot & original is_late=False!
        await sh_svc.update_shift(self.oid_a, s_unpaid["id"], self.hr_a["id"], {
            "name": "Unpaid Break Shift",
            "shift_start": "07:00",
            "shift_end": "16:00",
            "grace_minutes": 5,
            "break_minutes": 60,
            "break_paid": False,
            "break_deduction_enabled": True,
            "min_hours_for_break_deduction": 6.0,
            "min_working_hours": 8.0,
            "half_day_hours": 4.5,
            "short_hours_action": "hr_review",
            "is_default": True,
        })
        r3 = await att_svc.record_unified_punch(oid=self.oid_a, user=self.emp_a1, action="in", source="web", method="wfh", event_time=t3, request_id="ms-3")
        self.assertFalse(r3["record"]["is_late"])  # Original morning on-time preserved!
        self.assertEqual(r3["record"]["shift_snapshot"]["shift_start"], "09:00")  # Locked snapshot preserved!

        r4 = await att_svc.record_unified_punch(oid=self.oid_a, user=self.emp_a1, action="out", source="web", method="wfh", event_time=t4, request_id="ms-4")
        rec = r4["record"]
        self.assertEqual(rec["gross_hours"], 8.0)
        self.assertEqual(rec["break_hours"], 1.0)
        self.assertEqual(rec["deducted_break_hours"], 0.0)  # Zero double deduction!
        self.assertEqual(rec["hours"], 8.0)
        self.assertEqual(rec["attendance_classification"], "full_day")
        self.assertFalse(rec["hr_review_required"])

        # Short working hours (5.5h -> between 4.5h and 8.0h) -> hr_review_required=True, NOT absent
        emp2 = {k: v for k, v in self.emp_a1.items() if k != "_id"}
        emp2["id"] = "emp-short"
        await self.tdb.users.insert_one(dict(emp2))
        await att_svc.record_unified_punch(oid=self.oid_a, user=emp2, action="in", source="web", method="wfh", event_time=datetime(2026, 12, 22, 9, 0, tzinfo=tz), request_id="sh-1")
        rs = await att_svc.record_unified_punch(oid=self.oid_a, user=emp2, action="out", source="web", method="wfh", event_time=datetime(2026, 12, 22, 14, 30, tzinfo=tz), request_id="sh-2")
        self.assertEqual(rs["record"]["attendance_classification"], "short_hours_review")
        self.assertTrue(rs["record"]["hr_review_required"])
        self.assertNotEqual(rs["record"]["status"], "absent")

        # Insufficient working hours (3.0h < 4.5h) -> insufficient_hours_review, NEVER auto-absent
        emp3 = {k: v for k, v in self.emp_a1.items() if k != "_id"}
        emp3["id"] = "emp-insuff"
        await self.tdb.users.insert_one(dict(emp3))
        await att_svc.record_unified_punch(oid=self.oid_a, user=emp3, action="in", source="web", method="wfh", event_time=datetime(2026, 12, 22, 9, 0, tzinfo=tz), request_id="in-1")
        ri = await att_svc.record_unified_punch(oid=self.oid_a, user=emp3, action="out", source="web", method="wfh", event_time=datetime(2026, 12, 22, 12, 0, tzinfo=tz), request_id="in-2")
        self.assertEqual(ri["record"]["attendance_classification"], "insufficient_hours_review")
        self.assertTrue(ri["record"]["hr_review_required"])
        self.assertNotEqual(ri["record"]["status"], "absent")

        # Auto half-day mode configurable per shift
        s_auto_hd = await sh_svc.create_shift(self.oid_a, self.hr_a["id"], {
            "name": "Auto Half Day Shift",
            "shift_start": "09:00",
            "shift_end": "18:00",
            "min_working_hours": 8.0,
            "half_day_hours": 4.5,
            "short_hours_action": "auto_half_day",
        })
        prev = await sh_svc.preview_attendance_calculation(
            self.oid_a, target_date="2026-12-22", punch_in_hhmm="09:00", punch_out_hhmm="15:00", shift_id=s_auto_hd["id"]
        )
        self.assertEqual(prev["status"], "half_day")
        self.assertEqual(prev["attendance_classification"], "half_day")
        self.assertFalse(prev["hr_review_required"])

    async def test_05_overnight_early_am_saturday_shorter_5th_sat_leaves_holidays(self):
        tz = att_svc.get_org_tz("Asia/Kolkata")

        # Overnight shift 22:00 - 06:00
        s_night = await sh_svc.create_shift(self.oid_a, self.hr_a["id"], {
            "name": "Night Security",
            "template_type": "night",
            "shift_start": "22:00",
            "shift_end": "06:00",
            "min_working_hours": 8.0,
            "half_day_hours": 4.0,
        })
        self.assertTrue(s_night["is_overnight"])
        win_in = att_svc.compute_shift_window_tz(datetime(2026, 12, 21, 22, 5, tzinfo=tz), s_night)
        win_out = att_svc.compute_shift_window_tz(datetime(2026, 12, 22, 6, 5, tzinfo=tz), s_night)
        self.assertEqual(win_in["business_date"], "2026-12-21")
        self.assertEqual(win_out["business_date"], "2026-12-21")

        # Shift starting before 02:00 AM (00:30 - 08:30): NOT overnight, stays same calendar date
        s_early = await sh_svc.create_shift(self.oid_a, self.hr_a["id"], {
            "name": "Early Dispatch",
            "shift_start": "00:30",
            "shift_end": "08:30",
        })
        self.assertFalse(s_early["is_overnight"])
        win_early = att_svc.compute_shift_window_tz(datetime(2026, 12, 22, 0, 35, tzinfo=tz), s_early)
        self.assertEqual(win_early["business_date"], "2026-12-22")

        # Saturday all_off takes precedence even if "sat" is in working_days
        self.assertTrue(att_svc.is_weekly_off_date(date(2026, 12, 5), {"working_days": ["mon", "tue", "wed", "thu", "fri", "sat"], "saturday_rule": "all_off"}))

        # 5th Saturday handling (May 30, 2026 is the 5th Saturday of May 2026)
        fifth_sat = date(2026, 5, 30)
        self.assertEqual(((fifth_sat.day - 1) // 7) + 1, 5)
        self.assertFalse(att_svc.is_weekly_off_date(fifth_sat, {"saturday_rule": "alternate_even_off"}))
        self.assertTrue(att_svc.is_weekly_off_date(fifth_sat, {"saturday_rule": "alternate_odd_off"}))
        self.assertTrue(att_svc.is_weekly_off_date(fifth_sat, {"saturday_rule": "custom", "off_saturdays": [2, 4, 5]}))
        self.assertFalse(att_svc.is_weekly_off_date(fifth_sat, {"saturday_rule": "custom", "working_saturdays": [1, 3, 5]}))

        # Saturday shorter working hours (09:30 - 13:30, min 4.0h)
        s_sat = await sh_svc.create_shift(self.oid_a, self.hr_a["id"], {
            "name": "Academic Sat Short",
            "shift_start": "09:30",
            "shift_end": "17:30",
            "working_days": ["mon", "tue", "wed", "thu", "fri", "sat"],
            "saturday_rule": "alternate_even_off",
            "saturday_shift_start": "09:30",
            "saturday_shift_end": "13:30",
            "saturday_min_working_hours": 4.0,
            "saturday_half_day_hours": 2.0,
            "is_default": True,
        })
        # Dec 5, 2026 is 1st Saturday (working) -> 4h worked = full_day!
        sat_prev = await sh_svc.preview_attendance_calculation(
            self.oid_a, target_date="2026-12-05", punch_in_hhmm="09:30", punch_out_hhmm="13:30", shift_id=s_sat["id"]
        )
        self.assertTrue(sat_prev["is_saturday_short_shift"])
        self.assertEqual(sat_prev["shift_end"], "13:30")
        self.assertEqual(sat_prev["attendance_classification"], "full_day")

        # Leave integration: Mon Dec 7 -> Sat Dec 5? Let's test Fri Dec 4 to Sat Dec 5 (2 working days, NOT 1!)
        # Plus campus-specific holiday on Dec 4 for campus-a2 (should NOT exclude campus-a1 employee!)
        await self.tdb.holidays.insert_one({
            "id": "hol-c2",
            "org_id": self.oid_a,
            "date": "2026-12-04",
            "name": "North Campus Day",
            "office_ids": ["campus-a2"],
        })
        lv = await hr_router.apply_leave_v2(
            hr_router.LeaveApplyV2In(leave_type="casual", from_date="2026-12-04", to_date="2026-12-05", reason="Conference"),
            user=self.emp_a1,
        )
        self.assertEqual(lv["days"], 2.0)  # Fri + Working 1st Sat both counted!

        # Holiday lookup matches both office_ids array and office_id scalar
        hol_c2 = await att_svc._lookup_holiday(self.oid_a, "campus-a2", "2026-12-04")
        hol_c1 = await att_svc._lookup_holiday(self.oid_a, "campus-a1", "2026-12-04")
        self.assertEqual(hol_c2, "North Campus Day")
        self.assertIsNone(hol_c1)

    async def test_06_payroll_compatibility_notifications_security_gps_and_performance(self):
        # Create shift & assign -> verify notification deduplication + mocked email
        s1 = await sh_svc.create_shift(self.oid_a, self.hr_a["id"], {"name": "Morning Lab", "shift_start": "08:00", "shift_end": "16:00", "is_default": True})
        with patch("routers.employee_auth._dispatch_institutional_email", new=AsyncMock(return_value=None)) as mock_email:
            await sh_svc.assign_roster(
                self.oid_a, self.hr_a["id"],
                scope="employee", user_id=self.emp_a1["id"], shift_id=s1["id"],
                effective_from="2026-12-28", notify_email=True,
            )
            # Direct second dispatch with same key is deduplicated
            dup_res = await sh_svc._dispatch_shift_change_notification(
                oid=self.oid_a, emp=self.emp_a1, prev_shift=None, new_shift=s1,
                effective_from="2026-12-28", effective_to=None, scope="employee", notify_email=True,
            )
            self.assertFalse(dup_res["in_app_created"])
            self.assertEqual(mock_email.await_count, 1)

        notifs = await self.tdb.notifications.find({"org_id": self.oid_a, "user_id": self.emp_a1["id"], "kind": "shift_change"}).to_list(10)
        self.assertEqual(len(notifs), 1)

        # Cross-institution isolation: Org B HR cannot access or modify Org A shift
        with self.assertRaises(HTTPException) as ctx:
            await sh_svc.update_shift(self.oid_b, s1["id"], self.hr_b["id"], {"name": "Hijack", "shift_start": "09:00", "shift_end": "17:00"})
        self.assertEqual(ctx.exception.status_code, 404)

        # Unauthorized HOD shift modification blocked (403)
        role_guard = core.require_roles("org_admin", "hr_admin")
        with self.assertRaises(HTTPException) as ctx:
            await role_guard(user=self.hod_a)
        self.assertEqual(ctx.exception.status_code, 403)

        # Duplicate/invalid integrity audit passes cleanly
        integrity = await sh_svc.audit_shift_and_roster_integrity(self.oid_a)
        self.assertTrue(integrity["safe_for_unique_shift_name_index"])
        self.assertEqual(len(integrity["invalid_rosters"]), 0)

        # Extended shift_change approval creates Tier-1 override automatically
        s_ovr = await sh_svc.create_shift(self.oid_a, self.hr_a["id"], {"name": "Exam Duty Shift", "shift_start": "07:30", "shift_end": "15:30"})
        req_doc = {
            "id": "req-sc-1",
            "org_id": self.oid_a,
            "user_id": self.emp_a1["id"],
            "department": "Computer Science",
            "request_type": "shift_change",
            "status": "pending",
            "payload": {"shift_id": s_ovr["id"], "effective_from": "2026-12-30", "effective_to": "2026-12-30"},
        }
        await self.tdb.extended_requests.insert_one(req_doc)
        act_res = await s3.act_on_extended_request("req-sc-1", s3.ApprovalActionIn(action="approve"), user=self.hr_a)
        self.assertIsNotNone(act_res["roster_override_id"])
        resolved_sh, meta = await sh_svc.resolve_effective_shift_detailed(self.oid_a, self.emp_a1, "2026-12-30")
        self.assertEqual(resolved_sh["id"], s_ovr["id"])
        self.assertEqual(meta["tier"], 1)

        # Payroll compatibility: standard_monthly_days=30, HR-review-pending attendance surfaced & gated
        await self.tdb.attendance.insert_one({
            "id": "att-hr-rev-1",
            "org_id": self.oid_a,
            "user_id": self.emp_a1["id"],
            "date": "2026-12-10",
            "hours": 5.0,
            "attendance_classification": "short_hours_review",
            "hr_review_required": True,
            "verification_status": "needs_hr_review",
        })
        p_prev = await hr_router.preview_payroll_run(hr_router.PayrollRunIn(month="2026-12"), user=self.hr_a)
        self.assertTrue(p_prev["hr_review_required"])
        self.assertEqual(p_prev["hr_review_pending_attendance_total"], 1)
        emp_slip = next(x for x in p_prev["slips"] if x["user_id"] == self.emp_a1["id"])
        self.assertEqual(emp_slip["lop_days"], 0.0)  # Never auto-deducted!

        # GPS attendance policy compatibility: mock GPS still rejected (422)
        with self.assertRaises(HTTPException) as ctx:
            await att_svc.record_unified_punch(
                oid=self.oid_a, user=self.emp_a1, action="in", source="mobile", method="gps",
                lat=17.4400, lng=78.3489, accuracy_m=15.0, is_mocked=True, request_id="gps-mock-1",
            )
        self.assertEqual(ctx.exception.status_code, 422)

        # Performance benchmark: 25 concurrent punches + 30-day batched schedule
        perf_users = [
            {"id": f"perf-u-{i}", "org_id": self.oid_a, "role": "employee", "name": f"Perf {i}", "department": "Computer Science", "department_id": "dept-cse", "active": True}
            for i in range(25)
        ]
        await self.tdb.users.insert_many(perf_users)
        tz = att_svc.get_org_tz("Asia/Kolkata")
        t_punch = datetime(2026, 12, 29, 8, 5, tzinfo=tz)

        t0 = time.perf_counter()
        punch_out = await asyncio.gather(*[
            att_svc.record_unified_punch(oid=self.oid_a, user=u, action="in", source="web", method="wfh", event_time=t_punch, request_id=f"perf-{u['id']}")
            for u in perf_users
        ])
        punch_ms = (time.perf_counter() - t0) * 1000.0
        self.assertEqual(len(punch_out), 25)

        t1 = time.perf_counter()
        sched30 = await sh_svc.get_employee_schedule_batched(self.oid_a, self.emp_a1, period="monthly", start_date="2026-12-01")
        sched_ms = (time.perf_counter() - t1) * 1000.0
        self.assertEqual(len(sched30["days"]), 30)
        print(f"\n[PERF] 25 concurrent punches: {punch_ms:.1f} ms ({punch_ms/25:.1f} ms/punch) | 30-day batched schedule: {sched_ms:.1f} ms")

    async def test_07_payroll_safeguard_override_audit_and_preview_parity(self):
        # 1) Verify preview calculation matches actual attendance punch calculation identically
        s_par = await sh_svc.create_shift(self.oid_a, self.hr_a["id"], {
            "name": "Parity Check Shift",
            "shift_start": "09:00",
            "shift_end": "17:30",
            "grace_minutes": 15,
            "early_departure_grace_min": 15,
            "break_minutes": 30,
            "break_paid": True,
            "min_working_hours": 8.0,
            "half_day_hours": 4.5,
            "short_hours_action": "hr_review",
            "is_default": True,
        })
        tz = att_svc.get_org_tz("Asia/Kolkata")
        prev = await sh_svc.preview_attendance_calculation(
            self.oid_a, target_date="2026-12-23", punch_in_hhmm="09:20", punch_out_hhmm="16:20", shift_id=s_par["id"]
        )
        await att_svc.record_unified_punch(oid=self.oid_a, user=self.emp_a1, action="in", source="web", method="wfh", event_time=datetime(2026, 12, 23, 9, 20, tzinfo=tz), request_id="par-in")
        act = await att_svc.record_unified_punch(oid=self.oid_a, user=self.emp_a1, action="out", source="web", method="wfh", event_time=datetime(2026, 12, 23, 16, 20, tzinfo=tz), request_id="par-out")
        rec = act["record"]
        self.assertEqual(prev["gross_hours"], rec["gross_hours"])
        self.assertEqual(prev["net_work_hours"], rec["hours"])
        self.assertEqual(prev["deducted_break_hours"], rec["deducted_break_hours"])
        self.assertEqual(prev["is_late"], rec["is_late"])
        self.assertEqual(prev["early_departure"], rec["early_departure"])
        self.assertEqual(prev["attendance_classification"], rec["attendance_classification"])
        self.assertEqual(prev["hr_review_required"], rec["hr_review_required"])
        self.assertEqual(prev["late_minutes"], 20)
        self.assertEqual(prev["early_departure_minutes"], 70)

        # 2) Payroll publication safeguard: blocked when hr_review_required attendance exists
        stat_cfg = {}
        stat_hash = hr_router._statutory_config_hash(stat_cfg)
        await self.tdb.organisations.update_one(
            {"id": self.oid_a},
            {"$set": {"payroll_statutory_config": {"statutory_validated": True, "validated_config_version": "v1", "validated_config_version_hash": stat_hash}}},
        )
        # Seed verified salary structures for active employees so live finalisation check passes
        active_emps = await self.tdb.users.find({"org_id": self.oid_a, "active": True}, {"_id": 0, "id": 1}).to_list(100)
        for u in active_emps:
            await self.tdb.salary_structures.replace_one(
                {"org_id": self.oid_a, "user_id": u["id"]},
                {
                    "id": f"sal_{u['id']}", "org_id": self.oid_a, "user_id": u["id"],
                    "effective_from": "2026-01-01", "basic": "25000.00", "hra": "12500.00",
                    "da": "0.00", "special_allowance": "12500.00", "other_earnings": "0.00",
                    "epf_applicable": True, "esi_applicable": False, "pt_applicable": True,
                    "fixed_monthly_gross": "50000.00", "version": 1,
                },
                upsert=True,
            )
        gen_run = await hr_router.generate_payroll_run(hr_router.PayrollRunIn(month="2026-12"), user=self.hr_a)
        run_id = gen_run["id"]
        await hr_router.approve_payroll_run(run_id, user=self.hr_a)

        # Employees and HODs CANNOT publish or override payroll (403)
        pub_guard = core.require_roles("org_admin", "hr_admin")
        with self.assertRaises(HTTPException) as ctx_emp:
            await pub_guard(user=self.emp_a1)
        self.assertEqual(ctx_emp.exception.status_code, 403)
        with self.assertRaises(HTTPException) as ctx_hod:
            await pub_guard(user=self.hod_a)
        self.assertEqual(ctx_hod.exception.status_code, 403)

        # HR Admin blocked (409) without explicit acknowledgement
        with self.assertRaises(HTTPException) as ctx_409:
            await hr_router.publish_payroll_run(run_id, demo_mode=False, acknowledge_hr_review=False, acknowledge_reason=None, user=self.hr_a)
        self.assertEqual(ctx_409.exception.status_code, 409)

        # HR Admin blocked (400) if acknowledge_hr_review=True but acknowledge_reason is missing
        with self.assertRaises(HTTPException) as ctx_400:
            await hr_router.publish_payroll_run(run_id, demo_mode=False, acknowledge_hr_review=True, acknowledge_reason="", user=self.hr_a)
        self.assertEqual(ctx_400.exception.status_code, 400)

        # HR Admin with explicit acknowledgement + reason succeeds and writes full audit trail
        pub_res = await hr_router.publish_payroll_run(
            run_id, demo_mode=False, acknowledge_hr_review=True,
            acknowledge_reason="Approved short hours by Principal memo #104",
            user=self.hr_a,
        )
        self.assertTrue(pub_res["ok"])
        saved_run = await self.tdb.payroll_runs.find_one({"id": run_id, "org_id": self.oid_a})
        self.assertTrue(saved_run["hr_review_acknowledged"])
        self.assertEqual(saved_run["hr_review_acknowledged_by"], self.hr_a["id"])
        self.assertIsNotNone(saved_run["hr_review_acknowledged_at"])
        self.assertEqual(saved_run["hr_review_acknowledged_count"], 1)
        self.assertEqual(saved_run["hr_review_acknowledge_reason"], "Approved short hours by Principal memo #104")
        audit_entry = await self.tdb.audit_logs.find_one({"org_id": self.oid_a, "action": "payroll_publish", "entity_id": run_id})
        self.assertIsNotNone(audit_entry)
        self.assertEqual(audit_entry["meta"]["acknowledge_reason"], "Approved short hours by Principal memo #104")
        self.assertEqual(audit_entry["meta"]["pending_hr_review_count"], 1)


if __name__ == "__main__":
    unittest.main()
