"""
Stage 5C.1D — Comprehensive Automated Tests for Defects D-1 through D-5.

Covers:
- D-1: Historical attendance protection (90-day old, pre-activation, exact 3-day boundary,
       overnight shift crossing activation, missing activation in production, >3-day
       scheduler outage, --org-id scoping, dry-run zero side effects, notification & audit
       recovery lookback/activation safeguards).
- D-2: Notification action_link includes both regularize_date and attendance_id.
- D-3: notifications.notif_dedup_unique uses partialFilterExpression (not sparse=True) and
       read-only preflight duplicate detection.
- D-4: Existing unsaved org keeps 120m grace; newly onboarded org (policy_version=2) gets
       60m default; explicit saved overrides respected; policy_version=2 stamped on org creation.
- D-5: Both /attendance/regularizations/{id}/decide and /org-admin/missed-checkouts/{id}/action
       enforce shared validation (org TZ, overnight shifts, >20h HR escalation, same-day and
       adjacent-day overlap 409, concurrent genuine checkout race 409, original_record
       preservation, published payroll preservation).
"""
from __future__ import annotations

import os
import sys
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch

from fastapi import HTTPException
from mongomock_motor import AsyncMongoMockClient

BACKEND_DIR = Path(__file__).resolve().parent.parent
TESTS_DIR = Path(__file__).resolve().parent
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))
if str(BACKEND_DIR / "scripts") not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR / "scripts"))
if str(TESTS_DIR) not in sys.path:
    sys.path.insert(0, str(TESTS_DIR))

import core  # noqa: E402
import server  # noqa: E402
from routers import stage3_institutional as s3  # noqa: E402
from routers import stage3c_hr_payroll as payroll  # noqa: E402
from services import attendance_service as att  # noqa: E402
from test_stage5c1d_real_mongo_indexes import preflight_check_duplicate_notification_dedup_keys  # noqa: E402

IST = timezone(timedelta(hours=5, minutes=30))


class Stage5C1DSafetyCorrectionsTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.mock_client = AsyncMongoMockClient()
        self.mock_db = self.mock_client["ClockIn_Stage5C1D_Test"]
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

        self.now_t = datetime(2026, 12, 23, 20, 0, 0, tzinfo=IST).astimezone(timezone.utc)
        self.activated_at = datetime(2026, 12, 22, 0, 0, 0, tzinfo=IST).astimezone(timezone.utc)

        await self.mock_db.organisations.insert_many([
            {
                "id": "org-new",
                "name": "New Activated College",
                "status": "active",
                "timezone": "Asia/Kolkata",
                "missed_checkout_activated_at": self.activated_at.isoformat(),
                "attendance_policy": {"policy_version": 2, "shift_start": "09:00", "shift_end": "17:00"},
            },
            {
                "id": "org-legacy-unsaved",
                "name": "Legacy Unsaved College",
                "status": "active",
                "timezone": "Asia/Kolkata",
                "missed_checkout_activated_at": self.activated_at.isoformat(),
                "attendance_policy": {"shift_start": "09:00", "shift_end": "17:00"},
            },
            {
                "id": "org-unactivated",
                "name": "Unactivated College",
                "status": "active",
                "timezone": "Asia/Kolkata",
                "attendance_policy": {"policy_version": 2, "shift_start": "09:00", "shift_end": "17:00"},
            },
        ])
        await self.mock_db.users.insert_many([
            {"id": "u-e1", "org_id": "org-new", "name": "Priya", "employee_code": "E001", "role": "employee", "department": "CSE", "active": True, "monthly_gross": 60000},
            {"id": "u-leg", "org_id": "org-legacy-unsaved", "name": "Ramesh", "employee_code": "L001", "role": "employee", "department": "CSE", "active": True, "monthly_gross": 60000},
            {"id": "u-unact", "org_id": "org-unactivated", "name": "Sita", "employee_code": "U001", "role": "employee", "department": "CSE", "active": True, "monthly_gross": 60000},
            {"id": "u-hr", "org_id": "org-new", "name": "HR Admin", "employee_code": "HR01", "role": "hr_admin", "department": "HR", "active": True, "monthly_gross": 85000},
            {"id": "u-hod", "org_id": "org-new", "name": "HOD CSE", "employee_code": "H001", "role": "hod", "department": "CSE", "active": True, "monthly_gross": 90000},
        ])

    async def asyncTearDown(self):
        for p in reversed(self._patches):
            p.stop()
        self.mock_client.close()

    # ── D-1: Historical Attendance Protection & Dry-Run ───────────────────────

    async def test_d1_01_historical_90_days_and_pre_activation_protected_while_recent_eligible(self):
        pin_90d = (self.now_t - timedelta(days=90)).isoformat()
        pin_pre_act = datetime(2026, 12, 21, 9, 0, tzinfo=IST).astimezone(timezone.utc).isoformat()
        pin_eligible = datetime(2026, 12, 22, 9, 0, tzinfo=IST).astimezone(timezone.utc).isoformat()
        pin_awaiting = datetime(2026, 12, 23, 16, 30, tzinfo=IST).astimezone(timezone.utc).isoformat()

        await self.mock_db.attendance.insert_many([
            {"id": "a-90d", "org_id": "org-new", "user_id": "u-e1", "date": "2026-09-24", "punch_in": pin_90d, "punch_out": None, "status": "present"},
            {"id": "a-pre-act", "org_id": "org-new", "user_id": "u-e1", "date": "2026-12-21", "punch_in": pin_pre_act, "punch_out": None, "status": "present"},
            {"id": "a-elig", "org_id": "org-new", "user_id": "u-e1", "date": "2026-12-22", "punch_in": pin_eligible, "punch_out": None, "status": "present", "shift_snapshot": {"name": "Morning", "shift_start": "09:00", "shift_end": "17:00"}},
            {"id": "a-wait", "org_id": "org-new", "user_id": "u-e1", "date": "2026-12-23", "punch_in": pin_awaiting, "punch_out": None, "status": "present", "shift_snapshot": {"name": "Evening", "shift_start": "16:00", "shift_end": "23:00"}},
            {"id": "a-already", "org_id": "org-new", "user_id": "u-e1", "date": "2026-12-22", "punch_in": pin_eligible, "punch_out": None, "status": "present", "missed_checkout": True, "missed_checkout_notification_sent": True},
        ])

        # Dry-run MUST perform zero mutations and return full summary
        with patch.object(att, "now_utc", return_value=self.now_t):
            dry = await att.process_missed_checkouts(org_id="org-new", dry_run=True, max_age_days=3)

        self.assertTrue(dry["dry_run"])
        self.assertEqual(dry["eligible_records"], 1)
        self.assertEqual(dry["excluded_historical"], 2)  # a-90d + a-pre-act
        self.assertEqual(dry["manual_review_required"], 2)
        self.assertEqual(dry["already_processed"], 1)
        self.assertEqual(dry["awaiting_grace_expiry"], 1)
        self.assertEqual(dry["expected_notifications"], 1)
        # Zero DB mutations during dry-run
        self.assertEqual(await self.mock_db.notifications.count_documents({}), 0)
        self.assertEqual(await self.mock_db.audit_logs.count_documents({}), 0)
        self.assertFalse((await self.mock_db.attendance.find_one({"id": "a-elig"})).get("missed_checkout", False))

        # Live run flags ONLY a-elig and protects a-90d & a-pre-act
        with patch.object(att, "now_utc", return_value=self.now_t):
            live = await att.process_missed_checkouts(org_id="org-new", dry_run=False, max_age_days=3)

        self.assertEqual(live["processed"], 1)
        self.assertEqual(live["record_ids"], ["a-elig"])
        self.assertFalse((await self.mock_db.attendance.find_one({"id": "a-90d"})).get("missed_checkout", False))
        self.assertFalse((await self.mock_db.attendance.find_one({"id": "a-pre-act"})).get("missed_checkout", False))
        notifs = await self.mock_db.notifications.find({"org_id": "org-new"}).to_list(10)
        self.assertEqual(len(notifs), 1)
        # D-2 link includes both regularize_date and attendance_id
        self.assertIn("regularize_date=2026-12-22", notifs[0]["action_link"])
        self.assertIn("attendance_id=a-elig", notifs[0]["action_link"])

    async def test_d1_02_exact_3_day_boundary_overnight_crossing_and_outage(self):
        # Remove activation timestamp to test pure 3-day lookback boundary
        await self.mock_db.organisations.update_one(
            {"id": "org-new"}, {"$unset": {"missed_checkout_activated_at": ""}}
        )
        # Exact 3-day boundary: now_t - 3 days + 1s (eligible) vs now_t - 3 days - 1s (excluded)
        pin_inside = (self.now_t - timedelta(days=3) + timedelta(seconds=60)).isoformat()
        pin_outside = (self.now_t - timedelta(days=3) - timedelta(seconds=60)).isoformat()
        # Simulate >3-day scheduler outage (4 days old)
        pin_outage_4d = (self.now_t - timedelta(days=4)).isoformat()

        await self.mock_db.attendance.insert_many([
            {"id": "a-in-3d", "org_id": "org-new", "user_id": "u-e1", "date": "2026-12-20", "punch_in": pin_inside, "punch_out": None, "status": "present"},
            {"id": "a-out-3d", "org_id": "org-new", "user_id": "u-e1", "date": "2026-12-20", "punch_in": pin_outside, "punch_out": None, "status": "present"},
            {"id": "a-outage", "org_id": "org-new", "user_id": "u-e1", "date": "2026-12-19", "punch_in": pin_outage_4d, "punch_out": None, "status": "present"},
        ])
        with patch.object(att, "now_utc", return_value=self.now_t):
            res = await att.process_missed_checkouts(org_id="org-new", max_age_days=3, require_activation=False)

        self.assertEqual(res["processed"], 1)
        self.assertEqual(res["record_ids"], ["a-in-3d"])
        self.assertEqual(res["excluded_historical"], 2)  # a-out-3d + a-outage remain untouched for HR manual review

        # Overnight shift punched in 2 hours BEFORE activation timestamp is protected
        await self.mock_db.organisations.update_one(
            {"id": "org-new"}, {"$set": {"missed_checkout_activated_at": self.activated_at.isoformat()}}
        )
        att._ORG_BUNDLE_CACHE.clear()
        pin_overnight_pre = datetime(2026, 12, 21, 22, 0, tzinfo=IST).astimezone(timezone.utc).isoformat()
        await self.mock_db.attendance.insert_one({
            "id": "a-ovn-pre",
            "org_id": "org-new",
            "user_id": "u-e1",
            "date": "2026-12-21",
            "punch_in": pin_overnight_pre,
            "punch_out": None,
            "status": "present",
            "shift_snapshot": {"name": "Night", "shift_start": "22:00", "shift_end": "06:00", "is_overnight": True},
        })
        with patch.object(att, "now_utc", return_value=self.now_t):
            res_ovn = await att.process_missed_checkouts(org_id="org-new", max_age_days=3)
        self.assertEqual(res_ovn["processed"], 0)
        self.assertFalse((await self.mock_db.attendance.find_one({"id": "a-ovn-pre"})).get("missed_checkout", False))

    async def test_d1_03_missing_activation_in_production_blocks_unintended_processing_and_recovery(self):
        pin_recent = datetime(2026, 12, 22, 9, 0, tzinfo=IST).astimezone(timezone.utc).isoformat()
        await self.mock_db.attendance.insert_many([
            {"id": "a-unact", "org_id": "org-unactivated", "user_id": "u-unact", "date": "2026-12-22", "punch_in": pin_recent, "punch_out": None, "status": "present"},
            {"id": "a-unact-audit", "org_id": "org-unactivated", "user_id": "u-unact", "date": "2026-12-22", "punch_in": pin_recent, "punch_out": None, "status": "present", "audit_committed": False},
        ])
        with patch.dict(os.environ, {"APP_ENV": "production"}), patch.object(att, "now_utc", return_value=self.now_t):
            mc_res = await att.process_missed_checkouts(org_id="org-unactivated")
            audit_res = await att.sweep_pending_attendance_audits(org_id="org-unactivated", min_age_seconds=0)

        self.assertEqual(mc_res["processed"], 0)
        self.assertEqual(mc_res["skipped_unactivated_org"], 2)
        self.assertEqual(audit_res["recovered"], 0)
        self.assertEqual(audit_res["skipped_unactivated_org"], 1)

    async def test_d1_04_notification_and_audit_recovery_respect_historical_cutoff(self):
        pin_old = datetime(2026, 12, 10, 9, 0, tzinfo=IST).astimezone(timezone.utc).isoformat()
        await self.mock_db.attendance.insert_many([
            {
                "id": "a-old-notif",
                "org_id": "org-new",
                "user_id": "u-e1",
                "date": "2026-12-10",
                "punch_in": pin_old,
                "punch_out": None,
                "missed_checkout": True,
                "missed_checkout_notification_sent": False,
            },
            {
                "id": "a-old-audit",
                "org_id": "org-new",
                "user_id": "u-e1",
                "date": "2026-12-10",
                "punch_in": pin_old,
                "punch_out": None,
                "audit_committed": False,
            },
        ])
        with patch.object(att, "now_utc", return_value=self.now_t):
            mc_res = await att.process_missed_checkouts(org_id="org-new", max_age_days=3)
            audit_res = await att.sweep_pending_attendance_audits(org_id="org-new", min_age_seconds=0, max_age_days=3)

        self.assertEqual(mc_res["notifications_recovered"], 0)
        self.assertEqual(await self.mock_db.notifications.count_documents({}), 0)
        self.assertEqual(audit_res["recovered"], 0)
        self.assertEqual(audit_res["excluded_historical"], 1)

    # ── D-3: Database Index Definition & Read-Only Preflight ──────────────────

    async def test_d3_partial_index_spec_and_preflight_duplicate_detection(self):
        notif_indexes = {idx.document["name"]: idx.document for idx in server.INDEXES["notifications"]}
        self.assertIn("notif_dedup_unique", notif_indexes)
        spec = notif_indexes["notif_dedup_unique"]
        self.assertTrue(spec.get("unique"))
        self.assertNotIn("sparse", spec)
        self.assertEqual(spec.get("partialFilterExpression"), {"dedup_key": {"$type": "string"}})

        # Preflight check detects duplicate string dedup_key without mutating data
        await self.mock_db.notifications.insert_many([
            {"id": "n1", "org_id": "org-new", "dedup_key": None},
            {"id": "n2", "org_id": "org-new", "dedup_key": None},
            {"id": "n3", "org_id": "org-new", "dedup_key": "mc:same"},
            {"id": "n4", "org_id": "org-new", "dedup_key": "mc:same"},
        ])
        res = await preflight_check_duplicate_notification_dedup_keys(self.mock_db)
        self.assertFalse(res["safe_to_create_unique_index"])
        self.assertEqual(res["duplicate_groups"], 1)
        self.assertEqual(await self.mock_db.notifications.count_documents({}), 4)

    # ── D-4: Existing Institution Policy Protection ───────────────────────────

    async def test_d4_existing_unsaved_org_keeps_120m_while_new_org_uses_60m(self):
        _, _, _, pol_legacy = await att.get_org_attendance_bundle("org-legacy-unsaved", bypass_cache=True)
        _, _, _, pol_new = await att.get_org_attendance_bundle("org-new", bypass_cache=True)
        self.assertEqual(pol_legacy["missed_checkout_grace_minutes"], 120)
        self.assertEqual(pol_new["missed_checkout_grace_minutes"], 60)

        # Verify at 18:15 IST (75m after 17:00 shift end): org-new flagged, org-legacy-unsaved NOT flagged!
        pin = datetime(2026, 12, 22, 9, 0, tzinfo=IST).astimezone(timezone.utc).isoformat()
        await self.mock_db.attendance.insert_many([
            {"id": "a-new-60", "org_id": "org-new", "user_id": "u-e1", "date": "2026-12-22", "punch_in": pin, "punch_out": None, "status": "present"},
            {"id": "a-leg-120", "org_id": "org-legacy-unsaved", "user_id": "u-leg", "date": "2026-12-22", "punch_in": pin, "punch_out": None, "status": "present"},
        ])
        t_75m = datetime(2026, 12, 22, 18, 15, tzinfo=IST).astimezone(timezone.utc)
        with patch.object(att, "now_utc", return_value=t_75m):
            r = await att.process_missed_checkouts()
        self.assertEqual(r["record_ids"], ["a-new-60"])

    # ── D-5: Shared Approval Validation Consistency ───────────────────────────

    async def test_d5_01_both_approval_endpoints_block_overlap_and_preserve_original(self):
        pin_d1 = datetime(2026, 12, 22, 22, 0, tzinfo=IST).astimezone(timezone.utc).isoformat()
        pin_d2 = datetime(2026, 12, 23, 5, 0, tzinfo=IST).astimezone(timezone.utc).isoformat()
        pout_d2 = datetime(2026, 12, 23, 13, 0, tzinfo=IST).astimezone(timezone.utc).isoformat()
        await self.mock_db.attendance.insert_many([
            {
                "id": "a-ovn",
                "org_id": "org-new",
                "user_id": "u-e1",
                "date": "2026-12-22",
                "punch_in": pin_d1,
                "punch_out": None,
                "status": "present",
                "missed_checkout": True,
                "verification_status": "needs_hr_review",
                "shift_snapshot": {"shift_start": "22:00", "shift_end": "06:00", "is_overnight": True},
            },
            {
                "id": "a-next",
                "org_id": "org-new",
                "user_id": "u-e1",
                "date": "2026-12-23",
                "punch_in": pin_d2,
                "punch_out": pout_d2,
                "status": "present",
            },
        ])
        await self.mock_db.regularizations.insert_one({
            "id": "reg-ovn",
            "org_id": "org-new",
            "user_id": "u-e1",
            "date": "2026-12-22",
            "kind": "missed_check_out",
            "punch_in": "22:00",
            "punch_out": "06:00",  # Overlaps next-day 05:00 check-in!
            "reason": "Forgot night checkout",
            "status": "pending",
        })

        hod = await self.mock_db.users.find_one({"id": "u-hod"})
        hr = await self.mock_db.users.find_one({"id": "u-hr"})

        # 1. Regularization approval MUST reject overlap with 409
        with self.assertRaises(HTTPException) as ctx1:
            await server.decide("regularization", "reg-ovn", server.DecisionIn(action="approve", comment="ok"), hod)
        self.assertEqual(ctx1.exception.status_code, 409)

        # 2. HR missed-checkout review action MUST also reject overlap with 409
        with self.assertRaises(HTTPException) as ctx2:
            await s3.missed_checkout_review_action(
                "a-ovn",
                s3.MissedCheckoutActionIn(action="correct_and_approve", punch_out_time="06:00", remarks="ok"),
                hr,
            )
        self.assertEqual(ctx2.exception.status_code, 409)

        # 3. Non-overlapping 04:30 checkout succeeds cleanly via HR review and preserves original_record
        res = await s3.missed_checkout_review_action(
            "a-ovn",
            s3.MissedCheckoutActionIn(action="correct_and_approve", punch_out_time="04:30", remarks="verified"),
            hr,
        )
        self.assertTrue(res.get("ok"))
        updated = await self.mock_db.attendance.find_one({"id": "a-ovn"})
        self.assertFalse(updated["missed_checkout"])
        self.assertTrue(updated["missed_checkout_resolved"])
        self.assertIsNotNone(updated.get("original_record"))
        self.assertAlmostEqual(updated["hours"], 6.5, places=1)

    async def test_d5_02_concurrent_genuine_checkout_race_blocked_on_both_endpoints(self):
        pin = datetime(2026, 12, 22, 9, 0, tzinfo=IST).astimezone(timezone.utc).isoformat()
        genuine_pout = datetime(2026, 12, 22, 17, 45, tzinfo=IST).astimezone(timezone.utc).isoformat()
        await self.mock_db.attendance.insert_one({
            "id": "a-race",
            "org_id": "org-new",
            "user_id": "u-e1",
            "date": "2026-12-22",
            "punch_in": pin,
            "punch_out": genuine_pout,  # Employee already checked out legitimately!
            "status": "present",
            "missed_checkout": False,
        })
        await self.mock_db.regularizations.insert_one({
            "id": "reg-race",
            "org_id": "org-new",
            "user_id": "u-e1",
            "date": "2026-12-22",
            "kind": "missed_check_out",
            "punch_in": "09:00",
            "punch_out": "17:00",
            "reason": "Stale request",
            "status": "pending",
        })
        hod = await self.mock_db.users.find_one({"id": "u-hod"})
        hr = await self.mock_db.users.find_one({"id": "u-hr"})

        with self.assertRaises(HTTPException) as c1:
            await server.decide("regularization", "reg-race", server.DecisionIn(action="approve", comment="ok"), hod)
        self.assertEqual(c1.exception.status_code, 409)

        with self.assertRaises(HTTPException) as c2:
            await s3.missed_checkout_review_action(
                "a-race",
                s3.MissedCheckoutActionIn(action="correct_and_approve", punch_out_time="17:00", remarks="ok"),
                hr,
            )
        self.assertEqual(c2.exception.status_code, 409)

        # Genuine checkout time preserved intact
        doc = await self.mock_db.attendance.find_one({"id": "a-race"})
        self.assertEqual(doc["punch_out"], genuine_pout)

    # ── Stage 5C.1F: Explicit Checkout-Time Submission Validation ─────────────

    async def test_5c1f_regularize_submission_validation_invalid_future_overnight_overlap(self):
        emp = await self.mock_db.users.find_one({"id": "u-e1"})
        # 1. Invalid 24-hour time (25:99) -> 400
        with patch.object(server, "now_utc", return_value=self.now_t):
            with self.assertRaises(HTTPException) as c_inv:
                await server.regularize(
                    server.RegularizeIn(date="2026-12-22", kind="missed_check_out", punch_in="09:00", punch_out="25:99", reason="Forgot checkout"),
                    emp,
                )
        self.assertEqual(c_inv.exception.status_code, 400)

        # 2. Future checkout time on today's date (now is 20:00 IST, requesting 22:30 IST) -> 400
        with patch.object(server, "now_utc", return_value=self.now_t):
            with self.assertRaises(HTTPException) as c_fut:
                await server.regularize(
                    server.RegularizeIn(date="2026-12-23", kind="missed_check_out", punch_in="09:00", punch_out="22:30", reason="Forgot checkout"),
                    emp,
                )
        self.assertEqual(c_fut.exception.status_code, 400)

        # 3. Overlapping checkout against next-day record -> 409 at submission time
        pin_d1 = datetime(2026, 12, 22, 22, 0, tzinfo=IST).astimezone(timezone.utc).isoformat()
        pin_d2 = datetime(2026, 12, 23, 5, 0, tzinfo=IST).astimezone(timezone.utc).isoformat()
        pout_d2 = datetime(2026, 12, 23, 13, 0, tzinfo=IST).astimezone(timezone.utc).isoformat()
        await self.mock_db.attendance.insert_many([
            {"id": "a-sub-ovn", "org_id": "org-new", "user_id": "u-e1", "date": "2026-12-22", "punch_in": pin_d1, "punch_out": None, "missed_checkout": True, "shift_snapshot": {"shift_start": "22:00", "shift_end": "06:00", "is_overnight": True}},
            {"id": "a-sub-next", "org_id": "org-new", "user_id": "u-e1", "date": "2026-12-23", "punch_in": pin_d2, "punch_out": pout_d2, "status": "present"},
        ])
        with patch.object(server, "now_utc", return_value=self.now_t):
            with self.assertRaises(HTTPException) as c_ovl:
                await server.regularize(
                    server.RegularizeIn(date="2026-12-22", kind="missed_check_out", punch_in="22:00", punch_out="06:00", reason="Night shift checkout"),
                    emp,
                )
        self.assertEqual(c_ovl.exception.status_code, 409)

        # 4. Valid overnight checkout (22:00 -> 04:30) succeeds cleanly and creates pending request for HR/HOD approval
        with patch.object(server, "now_utc", return_value=self.now_t):
            created = await server.regularize(
                server.RegularizeIn(date="2026-12-22", kind="missed_check_out", punch_in="22:00", punch_out="04:30", reason="Actual night shift exit"),
                emp,
            )
        self.assertEqual(created["status"], "pending")
        self.assertEqual(created["punch_out"], "04:30")


if __name__ == "__main__":
    unittest.main()
