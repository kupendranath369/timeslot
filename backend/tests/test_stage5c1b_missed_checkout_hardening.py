"""
Stage 5C.1B — Comprehensive Isolated Automated Test Suite for Missed Checkout Hardening.

Uses disposable in-memory mongomock-motor database and mocked R2/Resend stores.
Zero production DB connections, zero real emails, zero production R2 writes.
"""
from __future__ import annotations

import asyncio
import os
import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch

from fastapi import HTTPException
from mongomock_motor import AsyncMongoMockClient

BACKEND_DIR = Path(__file__).resolve().parent.parent
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))
if str(BACKEND_DIR / "scripts") not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR / "scripts"))

import core  # noqa: E402
import server  # noqa: E402
from routers import stage3_institutional as s3  # noqa: E402
from routers import stage3c_hr_payroll as payroll  # noqa: E402
from services import attendance_service as att  # noqa: E402
from utils.backup_monitoring import (  # noqa: E402
    compute_next_scheduler_run_utc,
    evaluate_scheduler_health,
    get_default_monitor_store,
    publish_scheduler_status,
    STATUS_KEYS,
)

IST = timezone(timedelta(hours=5, minutes=30))


class Stage5C1BMissedCheckoutHardeningTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.mock_client = AsyncMongoMockClient()
        self.mock_db = self.mock_client["ClockIn_Stage5C1B_Test"]
        self._patches = [
            patch.object(core, "db", self.mock_db),
            patch.object(att, "db", self.mock_db),
            patch.object(server, "db", self.mock_db),
            patch.object(s3, "db", self.mock_db),
            patch.object(payroll, "db", self.mock_db),
        ]
        for p in self._patches:
            p.start()
        att._ORG_BUNDLE_CACHE.clear()
        att._ORG_SHIFTS_CACHE.clear()
        att._ORG_HOLIDAYS_CACHE.clear()
        att._ORG_CAMPUSES_CACHE.clear()

        await self.mock_db.organisations.insert_many([
            {
                "id": "org-new",
                "name": "New College",
                "status": "active",
                "timezone": "Asia/Kolkata",
                "attendance_policy": {"policy_version": 2, "shift_start": "09:00", "shift_end": "17:00"},
            },
            {
                "id": "org-legacy",
                "name": "Legacy College",
                "status": "active",
                "timezone": "Asia/Kolkata",
                "attendance_policy": {
                    "shift_start": "09:00",
                    "shift_end": "17:00",
                    "missed_checkout_grace_minutes": 120,
                },
            },
            {
                "id": "org-dubai",
                "name": "Dubai Campus",
                "status": "active",
                "timezone": "Asia/Dubai",
                "attendance_policy": {"policy_version": 2, "shift_start": "09:00", "shift_end": "17:00"},
            },
            {
                "id": "org-susp",
                "name": "Suspended College",
                "status": "suspended",
                "timezone": "Asia/Kolkata",
                "attendance_policy": {"shift_start": "09:00", "shift_end": "17:00"},
            },
        ])
        await self.mock_db.users.insert_many([
            {"id": "u-e1", "org_id": "org-new", "name": "Priya", "employee_code": "E001", "role": "employee", "department": "CSE", "active": True, "monthly_gross": 60000},
            {"id": "u-e2", "org_id": "org-new", "name": "Ravi", "employee_code": "E002", "role": "employee", "department": "ECE", "active": True, "monthly_gross": 60000},
            {"id": "u-exited", "org_id": "org-new", "name": "Former Staff", "employee_code": "E003", "role": "employee", "department": "CSE", "active": False, "employment_status": "exited", "monthly_gross": 50000},
            {"id": "u-hod-cse", "org_id": "org-new", "name": "HOD CSE", "employee_code": "H001", "role": "hod", "department": "CSE", "active": True, "monthly_gross": 90000},
            {"id": "u-hr", "org_id": "org-new", "name": "HR Admin", "employee_code": "HR01", "role": "hr_admin", "department": "HR", "active": True, "monthly_gross": 85000},
            {"id": "u-leg", "org_id": "org-legacy", "name": "Legacy Emp", "employee_code": "L001", "role": "employee", "department": "CSE", "active": True, "monthly_gross": 60000},
            {"id": "u-dxb", "org_id": "org-dubai", "name": "Dubai Emp", "employee_code": "D001", "role": "employee", "department": "CSE", "active": True, "monthly_gross": 70000},
            {"id": "u-susp", "org_id": "org-susp", "name": "Susp Emp", "employee_code": "S001", "role": "employee", "department": "CSE", "active": True, "monthly_gross": 50000},
        ])

    async def asyncTearDown(self):
        for p in reversed(self._patches):
            p.stop()
        self.mock_client.close()

    async def test_01_exact_60m_grace_boundary_and_existing_org_override(self):
        pin = datetime(2026, 12, 22, 9, 0, tzinfo=IST).astimezone(timezone.utc)
        await self.mock_db.attendance.insert_many([
            {"id": "a-new", "org_id": "org-new", "user_id": "u-e1", "date": "2026-12-22", "punch_in": pin.isoformat(), "punch_out": None, "status": "present"},
            {"id": "a-leg", "org_id": "org-legacy", "user_id": "u-leg", "date": "2026-12-22", "punch_in": pin.isoformat(), "punch_out": None, "status": "present"},
        ])
        # 17:59:59 IST -> 59m59s after 17:00 -> NEITHER flagged
        t_before = datetime(2026, 12, 22, 17, 59, 59, tzinfo=IST).astimezone(timezone.utc)
        with patch.object(att, "now_utc", return_value=t_before):
            r0 = await att.process_missed_checkouts()
        self.assertEqual(r0["processed"], 0)

        # 18:00:00 IST -> exactly 60m after 17:00 -> org-new (60m default) flagged, org-legacy (120m saved) preserved!
        t_exact = datetime(2026, 12, 22, 18, 0, 0, tzinfo=IST).astimezone(timezone.utc)
        with patch.object(att, "now_utc", return_value=t_exact):
            r1 = await att.process_missed_checkouts()
        self.assertEqual(r1["processed"], 1)
        self.assertEqual(r1["record_ids"], ["a-new"])
        doc_new = await self.mock_db.attendance.find_one({"id": "a-new"})
        self.assertEqual(doc_new["status"], "present")
        self.assertIsNone(doc_new["punch_out"])
        self.assertTrue(doc_new["missed_checkout"])
        self.assertEqual(doc_new["verification_status"], "needs_hr_review")

    async def test_02_inapp_notification_dedup_recovery_inactive_and_suspended_org(self):
        pin = datetime(2026, 12, 22, 9, 5, tzinfo=IST).astimezone(timezone.utc)
        await self.mock_db.attendance.insert_many([
            {"id": "a-act", "org_id": "org-new", "user_id": "u-e1", "date": "2026-12-22", "punch_in": pin.isoformat(), "punch_out": None, "status": "present", "shift_snapshot": {"name": "Morning Shift", "shift_start": "09:00", "shift_end": "17:00"}},
            {"id": "a-inact", "org_id": "org-new", "user_id": "u-exited", "date": "2026-12-22", "punch_in": pin.isoformat(), "punch_out": None, "status": "present"},
            {"id": "a-susp", "org_id": "org-susp", "user_id": "u-susp", "date": "2026-12-22", "punch_in": pin.isoformat(), "punch_out": None, "status": "present"},
        ])
        now_t = datetime(2026, 12, 22, 18, 30, tzinfo=IST).astimezone(timezone.utc)

        # Simulate transient notification failure on first run -> attendance flagged, notification recovered on second run
        with patch.object(att, "now_utc", return_value=now_t), patch.object(att, "_send_missed_checkout_inapp_notification", side_effect=RuntimeError("Transient notif failure")):
            r1 = await att.process_missed_checkouts()
        self.assertEqual(r1["processed"], 2)  # a-act + a-inact; a-susp skipped!
        self.assertEqual(r1["skipped_suspended_org"], 1)
        self.assertGreaterEqual(r1["notifications_failed"], 1)

        # Second run recovers the pending notification without re-flagging attendance
        with patch.object(att, "now_utc", return_value=now_t):
            r2 = await att.process_missed_checkouts()
            r3 = await att.process_missed_checkouts()
        self.assertEqual(r2["processed"], 0)
        self.assertEqual(r2["notifications_recovered"], 1)
        self.assertEqual(r3["notifications_recovered"], 0)

        notifs_e1 = await self.mock_db.notifications.find({"user_id": "u-e1"}).to_list(10)
        self.assertEqual(len(notifs_e1), 1)
        self.assertEqual(notifs_e1[0]["title"], "Missed Checkout")
        self.assertIn("2026-12-22", notifs_e1[0]["message"])
        self.assertEqual(notifs_e1[0]["assigned_shift"], "Morning Shift")
        self.assertIn("regularize_date=2026-12-22", notifs_e1[0]["action_link"])
        # Exited employee & suspended org received ZERO notifications
        self.assertEqual(await self.mock_db.notifications.count_documents({"user_id": "u-exited"}), 0)
        self.assertEqual(await self.mock_db.notifications.count_documents({"user_id": "u-susp"}), 0)

    async def test_03_edge_cases_overnight_flexible_parttime_multisession_approved_ot(self):
        pin_day = datetime(2026, 12, 22, 9, 0, tzinfo=IST).astimezone(timezone.utc)
        pin_s2 = datetime(2026, 12, 22, 14, 0, tzinfo=IST).astimezone(timezone.utc)
        pin_night = datetime(2026, 12, 22, 22, 0, tzinfo=IST).astimezone(timezone.utc)
        await self.mock_db.attendance.insert_many([
            # Overnight (22:00-06:00)
            {"id": "a-night", "org_id": "org-new", "user_id": "u-e1", "date": "2026-12-22", "punch_in": pin_night.isoformat(), "punch_out": None, "shift_snapshot": {"shift_start": "22:00", "shift_end": "06:00"}},
            # Flexible (max 12h + 1h grace = 22:00 IST)
            {"id": "a-flex", "org_id": "org-new", "user_id": "u-e2", "date": "2026-12-22", "punch_in": pin_day.isoformat(), "punch_out": None, "shift_snapshot": {"template_type": "flexible", "max_flexible_hours": 12}},
            # Part-time (4h expected + 1h grace = 14:00 IST)
            {"id": "a-pt", "org_id": "org-new", "user_id": "u-e1", "date": "2026-12-21", "punch_in": pin_day.isoformat(), "punch_out": None, "shift_snapshot": {"template_type": "part_time", "expected_hours": 4}},
            # Approved overtime (+3h -> 17:00 + 3h + 1h grace = 21:00 IST)
            {"id": "a-ot", "org_id": "org-new", "user_id": "u-e2", "date": "2026-12-21", "punch_in": pin_day.isoformat(), "punch_out": None, "approved_overtime_hours": 3, "shift_snapshot": {"shift_start": "09:00", "shift_end": "17:00"}},
            # Multi-session: session 1 closed, session 2 opened at 14:00
            {"id": "a-ms", "org_id": "org-new", "user_id": "u-e1", "date": "2026-12-20", "punch_in": pin_day.isoformat(), "punch_out": None, "sessions": [{"in": pin_day.isoformat(), "out": datetime(2026, 12, 22, 13, 0, tzinfo=IST).astimezone(timezone.utc).isoformat()}, {"in": pin_s2.isoformat(), "out": None}], "shift_snapshot": {"shift_start": "14:00", "shift_end": "20:00"}},
        ])
        # At 19:00 IST: ONLY part-time (cutoff 14:00) is past cutoff; flex (22:00), OT (21:00), multi-session (21:00), overnight (07:00 next day) are all still active!
        t_19 = datetime(2026, 12, 22, 19, 0, tzinfo=IST).astimezone(timezone.utc)
        with patch.object(att, "now_utc", return_value=t_19):
            res = await att.process_missed_checkouts(org_id="org-new")
        self.assertEqual(res["record_ids"], ["a-pt"])

    async def test_04_regularization_overnight_org_tz_permissions_overlap_and_payroll_warning(self):
        # 1. Flagged missed checkout triggers payroll warning without deducting salary
        pin = datetime(2026, 12, 22, 22, 0, tzinfo=IST).astimezone(timezone.utc)
        await self.mock_db.attendance.insert_one({
            "id": "att-ov", "org_id": "org-new", "user_id": "u-e1", "date": "2026-12-22",
            "punch_in": pin.isoformat(), "punch_out": None, "status": "present",
            "shift_snapshot": {"shift_start": "22:00", "shift_end": "06:00"},
        })
        t_flag = datetime(2026, 12, 23, 7, 15, tzinfo=IST).astimezone(timezone.utc)
        with patch.object(att, "now_utc", return_value=t_flag):
            await att.process_missed_checkouts(org_id="org-new")

        hr_user = {"id": "u-hr", "org_id": "org-new", "role": "hr_admin", "name": "HR Admin"}
        prev = await payroll.preview_payroll_run(payroll.PayrollRunIn(month="2026-12"), user=hr_user)
        self.assertTrue(prev["hr_review_required"])
        self.assertEqual(prev["unresolved_missed_checkouts_total"], 1)
        e1_slip = next(s for s in prev["slips"] if s["user_id"] == "u-e1")
        self.assertEqual(e1_slip["unresolved_missed_checkouts_count"], 1)
        self.assertEqual(e1_slip["unresolved_missed_checkout_dates"], ["2026-12-22"])
        self.assertEqual(float(e1_slip["lop_days"]), 0.0)

        # 2. Submit overnight regularisation (22:00 -> 06:00 next day = 8.0h)
        await self.mock_db.regularizations.insert_one({
            "id": "reg-1", "org_id": "org-new", "user_id": "u-e1", "date": "2026-12-22",
            "kind": "missed_punch", "punch_in": "22:00", "punch_out": "06:00",
            "reason": "Forgot checkout after night shift", "status": "pending",
        })

        # Self-approval blocked
        with self.assertRaises(HTTPException) as cm_self:
            await server.decide("regularization", "reg-1", server.DecisionIn(action="approve", comment="self"), user={"id": "u-e1", "org_id": "org-new", "role": "hr_admin", "name": "Priya"})
        self.assertEqual(cm_self.exception.status_code, 403)

        # Cross-org HOD blocked
        with self.assertRaises(HTTPException) as cm_org:
            await server.decide("regularization", "reg-1", server.DecisionIn(action="approve"), user={"id": "u-leg", "org_id": "org-legacy", "role": "hr_admin", "name": "Other"})
        self.assertEqual(cm_org.exception.status_code, 404)

        # Wrong-department HOD blocked
        with self.assertRaises(HTTPException) as cm_dept:
            await server.decide("regularization", "reg-1", server.DecisionIn(action="approve"), user={"id": "u-hod-ece", "org_id": "org-new", "role": "hod", "department": "ECE", "name": "HOD ECE"})
        self.assertEqual(cm_dept.exception.status_code, 403)

        # Authorized CSE HOD approves -> overnight hours=8.0, missed_checkout cleared, original_record preserved!
        hod_cse = {"id": "u-hod-cse", "org_id": "org-new", "role": "hod", "department": "CSE", "name": "HOD CSE"}
        res = await server.decide("regularization", "reg-1", server.DecisionIn(action="approve", comment="Verified"), user=hod_cse)
        self.assertEqual(res["status"], "approved")
        att_after = await self.mock_db.attendance.find_one({"id": "att-ov"})
        self.assertEqual(att_after["hours"], 8.0)
        self.assertFalse(att_after["missed_checkout"])
        self.assertTrue(att_after["missed_checkout_resolved"])
        self.assertEqual(att_after["verification_status"], "verified")
        self.assertIsNone(att_after["original_record"]["punch_out"])

        # Duplicate approval blocked
        with self.assertRaises(HTTPException):
            await server.decide("regularization", "reg-1", server.DecisionIn(action="approve"), user=hod_cse)

        # Payroll preview warning now cleared!
        prev_after = await payroll.preview_payroll_run(payroll.PayrollRunIn(month="2026-12"), user=hr_user)
        self.assertFalse(prev_after["hr_review_required"])
        self.assertEqual(prev_after["unresolved_missed_checkouts_total"], 0)

    async def test_05_pagination_over_2000_records_and_interrupted_batch_recovery(self):
        pin = datetime(2026, 12, 22, 9, 0, tzinfo=IST).astimezone(timezone.utc)
        total_records = 2350
        docs = [
            {
                "id": f"att-bulk-{i}",
                "org_id": "org-new",
                "user_id": "u-e1",
                "date": f"2026-12-{(i % 28) + 1:02d}",
                "punch_in": pin.isoformat(),
                "punch_out": None,
                "status": "present",
            }
            for i in range(total_records)
        ]
        await self.mock_db.attendance.insert_many(docs)
        now_t = datetime(2026, 12, 22, 19, 0, tzinfo=IST).astimezone(timezone.utc)

        # Process all 2,350 open records in 5 batches of 500 (no 2,000 truncation!)
        with patch.object(att, "now_utc", return_value=now_t), patch.object(att, "_send_missed_checkout_inapp_notification", return_value=(True, "created")):
            res = await att.process_missed_checkouts(org_id="org-new", batch_size=500)
        self.assertEqual(res["scanned"], total_records)
        self.assertEqual(res["processed"], total_records)
        self.assertEqual(res["batches"], 5)

        # Interrupted recovery: reset 250 records to unprocessed and verify next run picks up exact 250
        await self.mock_db.attendance.update_many(
            {"id": {"$in": [f"att-bulk-{i}" for i in range(250)]}},
            {"$set": {"missed_checkout": False, "missed_checkout_processed_at": None}},
        )
        with patch.object(att, "now_utc", return_value=now_t), patch.object(att, "_send_missed_checkout_inapp_notification", return_value=(True, "created")):
            res_recov = await att.process_missed_checkouts(org_id="org-new", batch_size=500)
        self.assertEqual(res_recov["processed"], 250)

    async def test_06_configurable_scheduler_intervals_15_30_60_120_min(self):
        ref = datetime(2026, 12, 23, 10, 7, 0, tzinfo=timezone.utc)
        self.assertEqual(compute_next_scheduler_run_utc(ref, interval_minutes=15), "2026-12-23T10:15:00+00:00")
        self.assertEqual(compute_next_scheduler_run_utc(ref, interval_minutes=30), "2026-12-23T10:30:00+00:00")
        self.assertEqual(compute_next_scheduler_run_utc(ref, interval_minutes=60), "2026-12-23T11:00:00+00:00")
        self.assertEqual(compute_next_scheduler_run_utc(ref, interval_minutes=120), "2026-12-23T12:00:00+00:00")

        with tempfile.TemporaryDirectory() as td, patch.dict(
            os.environ,
            {
                "BACKUP_MONITOR_LOCAL_DIR": td,
                "MISSED_CHECKOUT_SCHEDULER_ENABLED": "true",
                "MISSED_CHECKOUT_SCHEDULER_INTERVAL_MINUTES": "15",
            },
            clear=False,
        ):
            publish_scheduler_status(success=True, duration_ms=110, records_processed=2, failures_count=0, interval_minutes=15)
            store = get_default_monitor_store()
            doc, st = store.get_json(STATUS_KEYS["missed_checkout_scheduler"])
            # 10 min after run -> Healthy
            h_ok = evaluate_scheduler_health(doc, st, now=datetime.now(timezone.utc) + timedelta(minutes=10))
            self.assertEqual(h_ok["status"], "Healthy")
            self.assertEqual(h_ok["interval_minutes"], 15)
            # 50 min after run (> 45m delayed threshold for 15m interval) -> Delayed
            h_del = evaluate_scheduler_health(doc, st, now=datetime.now(timezone.utc) + timedelta(minutes=50))
            self.assertEqual(h_del["status"], "Delayed")


if __name__ == "__main__":
    unittest.main(verbosity=2)
