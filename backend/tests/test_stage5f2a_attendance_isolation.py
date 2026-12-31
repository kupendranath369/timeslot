"""
Stage 5F.2A.1 — Attendance Reliability & Institutional Data Isolation Regression Tests.
Runs against an isolated local MongoDB test database (never production or staging).
"""

import asyncio
from contextlib import asynccontextmanager
from datetime import datetime, timedelta, timezone
import os
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

BACKEND_DIR = Path(__file__).resolve().parents[1]
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from fastapi import HTTPException  # noqa: E402
from core import db, sign_qr_payload  # noqa: E402
from routers.role_dashboards import (  # noqa: E402
    list_notifications,
    mark_all_notifications_read,
    mark_notification_read,
    principal_dashboard,
)
from routers.smart_attendance import SmartPunchIn, smart_punch  # noqa: E402
from server import PunchIn, dashboard_summary, ensure_indexes, punch  # noqa: E402
from services.attendance_service import (  # noqa: E402
    PunchStateConflictError,
    _commit_punch_atomically,
    invalidate_org_cache,
    record_unified_punch,
)
from storage import is_file_referenced_in_collections  # noqa: E402


class Stage5F2AAttendanceAndIsolationTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        # Rebind Motor client's cached event loop for each IsolatedAsyncioTestCase loop
        db.client._io_loop = asyncio.get_running_loop()

        # Guard: refuse to run unless pointed at an isolated local/test database
        db_name = db.name
        if "prod" in db_name.lower() or "staging" in db_name.lower():
            raise RuntimeError(f"Refusing to run destructive test setup on non-test DB: {db_name}")

        for coll in (
            "organisations",
            "users",
            "offices",
            "geofences",
            "settings",
            "attendance",
            "punch_requests",
            "audit_logs",
            "notifications",
            "payslips",
            "leaves",
            "regularizations",
            "claims",
            "announcements",
            "rosters",
            "holidays",
            "offline_attendance",
            "employee_documents",
            "helpdesk_tickets",
            "support_tickets",
            "tasks",
            "extended_requests",
            "files",
        ):
            await db[coll].delete_many({})

        await ensure_indexes()

        now_iso = datetime.now(timezone.utc).isoformat()
        self.org_a = "org_test_5f2a_a"
        self.org_b = "org_test_5f2a_b"

        await db.organisations.insert_many([
            {
                "id": self.org_a,
                "name": "Test College A",
                "joining_code": "TSTA",
                "status": "active",
                "attendance_config": {"geofence": True, "wfh_enabled": False, "mobile_punch": True, "web_punch": True},
                "attendance_methods": {"geofence": True, "gps": True, "selfie": True, "dynamic_qr": True, "wfh": False},
                "attendance_policy": {"timezone": "Asia/Kolkata", "max_gps_accuracy_m": 150, "allow_multi_session": False},
                "created_at": now_iso,
            },
            {
                "id": self.org_b,
                "name": "Test College B",
                "joining_code": "TSTB",
                "status": "active",
                "attendance_config": {"geofence": True, "wfh_enabled": False, "mobile_punch": True, "web_punch": True},
                "attendance_methods": {"geofence": True, "gps": True, "selfie": True, "dynamic_qr": True, "wfh": False},
                "attendance_policy": {"timezone": "Asia/Kolkata", "max_gps_accuracy_m": 150, "allow_multi_session": False},
                "created_at": now_iso,
            },
        ])

        await db.geofences.insert_many([
            {
                "id": "gf_a",
                "org_id": self.org_a,
                "name": "Campus A",
                "fence_type": "circle",
                "lat": 17.3850,
                "lng": 78.4867,
                "radius_m": 300,
                "active": True,
            },
            {
                "id": "gf_b",
                "org_id": self.org_b,
                "name": "Campus B",
                "fence_type": "circle",
                "lat": 12.9716,
                "lng": 77.5946,
                "radius_m": 300,
                "active": True,
            },
        ])

        self.user_a = {
            "id": "u_a_1",
            "org_id": self.org_a,
            "employee_code": "EMPA01",
            "name": "Alice A",
            "email": "alice@orga.test",
            "role": "employee",
            "department": "CSE",
            "designation": "Lecturer",
            "office_id": "off_a",
            "active": True,
            "leave_balance": {"casual": 12, "sick": 10, "earned": 15},
        }
        self.user_a2 = {
            "id": "u_a_2",
            "org_id": self.org_a,
            "employee_code": "EMPA02",
            "name": "Bob A",
            "email": "bob@orga.test",
            "role": "employee",
            "department": "CSE",
            "designation": "Lecturer",
            "office_id": "off_a",
            "active": True,
        }
        self.principal_a = {
            "id": "u_prin_a",
            "org_id": self.org_a,
            "employee_code": "PRINA01",
            "name": "Principal A",
            "email": "principal@orga.test",
            "role": "principal",
            "department": "Admin",
            "designation": "Principal",
            "office_id": "off_a",
            "active": True,
        }
        self.user_b = {
            "id": "u_b_1",
            "org_id": self.org_b,
            "employee_code": "EMPB01",
            "name": "Charlie B",
            "email": "charlie@orgb.test",
            "role": "employee",
            "department": "ECE",
            "designation": "Lecturer",
            "office_id": "off_b",
            "active": True,
        }
        await db.users.insert_many([self.user_a, self.user_a2, self.principal_a, self.user_b])
        invalidate_org_cache(self.org_a)
        invalidate_org_cache(self.org_b)

    async def test_1_timeout_after_successful_punch_in_replays_idempotently(self):
        """Timeout after successful Punch In: retrying with same request_id + action='in' must NOT punch out."""
        req_id = "req_timeout_001"
        r1 = await punch(
            PunchIn(action="in", lat=17.3850, lng=78.4867, accuracy_m=15, request_id=req_id, source="web"),
            user=self.user_a,
        )
        self.assertEqual(r1["action"], "in")
        self.assertIsNone(r1["record"]["punch_out"])

        # Simulate client HTTP 408 retry preserving original request_id and explicit action="in"
        r2 = await punch(
            PunchIn(action="in", lat=17.3850, lng=78.4867, accuracy_m=15, request_id=req_id, source="web"),
            user=self.user_a,
        )
        self.assertTrue(r2.get("idempotent_replay"))
        self.assertEqual(r2["action"], "in")
        self.assertEqual(r2["record"]["id"], r1["record"]["id"])
        self.assertIsNone(r2["record"]["punch_out"])

    async def test_2_multiple_device_simultaneous_or_stale_punch_in_never_reverses_to_punch_out(self):
        """Device B with stale UI tapping Punch In (different request_id) must get 409, never Punch Out."""
        r1 = await punch(
            PunchIn(action="in", lat=17.3850, lng=78.4867, accuracy_m=12, request_id="dev_a_req", source="mobile"),
            user=self.user_a,
        )
        self.assertEqual(r1["action"], "in")

        # Device B sends explicit action="in" with a different request_id
        with self.assertRaises(HTTPException) as ctx:
            await punch(
                PunchIn(action="in", lat=17.3850, lng=78.4867, accuracy_m=12, request_id="dev_b_req", source="web"),
                user=self.user_a,
            )
        self.assertEqual(ctx.exception.status_code, 409)

        # Verify DB record is still open (punch_out is None)
        rec = await db.attendance.find_one({"org_id": self.org_a, "user_id": self.user_a["id"]})
        self.assertIsNotNone(rec)
        self.assertIsNone(rec["punch_out"])

    async def test_3_concurrent_punch_out_atomic_cas_prevents_overwrite(self):
        """Simulate two workers racing on Punch Out (bypassing in-process lock) — CAS must allow only one."""
        r_in = await punch(
            PunchIn(action="in", lat=17.3850, lng=78.4867, accuracy_m=10, request_id="in_cas_1", source="web"),
            user=self.user_a,
        )
        rec_id = r_in["record"]["id"]

        # Backdate punch_in by 10s so 2s rapid-tap guard doesn't mask the CAS test
        t_earlier = (datetime.now(timezone.utc) - timedelta(seconds=10)).isoformat()
        await db.attendance.update_one(
            {"id": rec_id},
            {"$set": {"punch_in": t_earlier, "sessions.0.in": t_earlier}},
        )

        # Bypass in-process _punch_lock to simulate 2 separate Uvicorn workers hitting MongoDB concurrently
        @asynccontextmanager
        async def noop_lock(_uid):
            yield

        # Synchronize both workers right before _commit_punch_atomically
        barrier = asyncio.Event()
        arrived = 0
        orig_commit = _commit_punch_atomically

        async def synced_commit(**kwargs):
            nonlocal arrived
            arrived += 1
            if arrived == 2:
                barrier.set()
            await asyncio.wait_for(barrier.wait(), timeout=5.0)
            return await orig_commit(**kwargs)

        with patch("services.attendance_service._punch_lock", side_effect=noop_lock), patch(
            "services.attendance_service._commit_punch_atomically", side_effect=synced_commit
        ):
            results = await asyncio.gather(
                punch(PunchIn(action="out", lat=17.3850, lng=78.4867, request_id="out_w1", source="web"), user=self.user_a),
                punch(PunchIn(action="out", lat=17.3850, lng=78.4867, request_id="out_w2", source="web"), user=self.user_a),
                return_exceptions=True,
            )

        successes = [r for r in results if isinstance(r, dict)]
        conflicts = [r for r in results if isinstance(r, HTTPException) and r.status_code == 409]
        self.assertEqual(len(successes), 1, f"Expected exactly 1 success, got {results}")
        self.assertEqual(len(conflicts), 1, f"Expected exactly 1 HTTP 409 CAS conflict, got {results}")

        # Verify only 1 attendance_out audit entry was created
        out_audits = await db.audit_logs.count_documents({"org_id": self.org_a, "entity_id": rec_id, "action": "attendance_out"})
        self.assertEqual(out_audits, 1)

    async def test_4_duplicate_request_id_cross_user_rejected(self):
        """Different user reusing an existing request_id in same org must receive HTTP 409."""
        await punch(
            PunchIn(action="in", lat=17.3850, lng=78.4867, accuracy_m=10, request_id="shared_req_id", source="web"),
            user=self.user_a,
        )
        with self.assertRaises(HTTPException) as ctx:
            await punch(
                PunchIn(action="in", lat=17.3850, lng=78.4867, accuracy_m=10, request_id="shared_req_id", source="web"),
                user=self.user_a2,
            )
        self.assertEqual(ctx.exception.status_code, 409)

    async def test_5_cross_institution_data_isolation(self):
        """Verify strict org_id isolation across storage, notifications, payslips, and principal queries."""
        # 5a. Storage reference check must NOT see org_b's file when querying for org_a
        secret_path = "org_test_5f2a_b/selfies/b_selfie.jpg"
        await db.attendance.insert_one({
            "id": "att_b_1",
            "org_id": self.org_b,
            "user_id": self.user_b["id"],
            "date": "2026-12-28",
            "selfie_path": secret_path,
        })
        self.assertFalse(await is_file_referenced_in_collections(db, self.org_a, secret_path))
        self.assertTrue(await is_file_referenced_in_collections(db, self.org_b, secret_path))

        # 5b. Notifications isolation: forged cross-org doc sharing user_id must not leak or mutate
        await db.notifications.insert_many([
            {"id": "n_a", "org_id": self.org_a, "user_id": self.user_a["id"], "title": "Org A Notice", "body": "A", "read": False, "created_at": "2026-12-28T10:00:00Z"},
            {"id": "n_b_cross", "org_id": self.org_b, "user_id": self.user_a["id"], "title": "Org B Leak", "body": "B", "read": False, "created_at": "2026-12-28T10:01:00Z"},
        ])
        res_n = await list_notifications(limit=20, user=self.user_a)
        self.assertEqual([x["id"] for x in res_n["items"]], ["n_a"])

        await mark_notification_read("n_b_cross", user=self.user_a)
        still_unread = await db.notifications.find_one({"id": "n_b_cross"})
        self.assertFalse(still_unread["read"])

        await mark_all_notifications_read(user=self.user_a)
        still_unread2 = await db.notifications.find_one({"id": "n_b_cross"})
        self.assertFalse(still_unread2["read"])

        # 5c. Dashboard payslips isolation
        await db.payslips.insert_many([
            {"id": "pay_b", "org_id": self.org_b, "user_id": self.user_a["id"], "month": "2026-12", "month_label": "Dec 2026", "net_pay": 99999, "published": True},
        ])
        dash = await dashboard_summary(user=self.user_a)
        self.assertIsNone(dash["latest_payslip"])

        # 5d. Principal dashboard late-arrival user lookup isolation
        ym = datetime.now(timezone.utc).strftime("%Y-%m")
        await db.attendance.insert_one({
            "id": "att_late_a",
            "org_id": self.org_a,
            "user_id": self.user_b["id"],  # Even if an attendance row referenced a user ID belonging to org_b
            "date": f"{ym}-01",
            "status": "late",
        })
        p_dash = await principal_dashboard(user=self.principal_a)
        leaders = p_dash["late_arrival_leaders"]
        self.assertEqual(len(leaders), 1)
        self.assertNotIn("name", leaders[0], "Org B user name must not leak into Org A principal dashboard")

    async def test_6_attendance_verification_enforcement(self):
        """Verify selfie requirement, smart-punch geofence enforcement, QR verification, and policy-driven mock/accuracy rejection."""
        # 6a. Selfie method without selfie_path rejected
        with self.assertRaises(HTTPException) as ctx_selfie:
            await smart_punch(
                SmartPunchIn(action="in", method="selfie", lat=17.3850, lng=78.4867, request_id="selfie_missing"),
                user=self.user_a,
            )
        self.assertEqual(ctx_selfie.exception.status_code, 400)

        # 6b. smart-punch method="gps" cannot bypass active org geofence
        with self.assertRaises(HTTPException) as ctx_geo:
            await smart_punch(
                SmartPunchIn(action="in", method="gps", lat=18.5000, lng=79.5000, accuracy_m=15, request_id="geo_bypass"),
                user=self.user_a,
            )
        self.assertEqual(ctx_geo.exception.status_code, 400)

        # 6c. dynamic_qr calls verify_qr_payload cleanly (no NameError), rejects cross-org QR, accepts valid org QR
        bad_qr = sign_qr_payload(self.org_b, "b1", int(datetime.now(timezone.utc).timestamp()))
        with self.assertRaises(HTTPException) as ctx_qr:
            await smart_punch(
                SmartPunchIn(action="in", method="dynamic_qr", qr_token=bad_qr, request_id="qr_bad"),
                user=self.user_a,
            )
        self.assertEqual(ctx_qr.exception.status_code, 400)

        good_qr = sign_qr_payload(self.org_a, "b1", int(datetime.now(timezone.utc).timestamp()))
        r_qr = await smart_punch(
            SmartPunchIn(action="in", method="dynamic_qr", qr_token=good_qr, request_id="qr_good"),
            user=self.user_a,
        )
        self.assertEqual(r_qr["action"], "in")

        # 6d. Policy-driven strict rejection of mock GPS & low accuracy
        await db.organisations.update_one(
            {"id": self.org_a},
            {"$set": {
                "attendance_policy.reject_mock_gps": True,
                "attendance_policy.reject_low_gps_accuracy": True,
                "policy_updated_at": datetime.now(timezone.utc).isoformat(),
            }},
        )
        invalidate_org_cache(self.org_a)
        with self.assertRaises(HTTPException) as ctx_mock:
            await punch(
                PunchIn(action="in", lat=17.3850, lng=78.4867, accuracy_m=15, is_mocked=True, request_id="mock_1"),
                user=self.user_a2,
            )
        self.assertEqual(ctx_mock.exception.status_code, 422)

        with self.assertRaises(HTTPException) as ctx_acc:
            await punch(
                PunchIn(action="in", lat=17.3850, lng=78.4867, accuracy_m=300, is_mocked=False, request_id="acc_1"),
                user=self.user_a2,
            )
        self.assertEqual(ctx_acc.exception.status_code, 422)

    async def test_7_existing_client_compatibility_auto_action(self):
        """Legacy clients omitting `action` default to 'auto' and can still Punch In then Punch Out."""
        r_in = await punch(
            PunchIn(lat=17.3850, lng=78.4867, accuracy_m=12, request_id="legacy_in_1"),
            user=self.user_a,
        )
        self.assertEqual(r_in["action"], "in")
        self.assertIsNone(r_in["record"]["punch_out"])

        r_out = await punch(
            PunchIn(lat=17.3850, lng=78.4867, accuracy_m=12, force_out=True, request_id="legacy_out_1"),
            user=self.user_a,
        )
        self.assertEqual(r_out["action"], "out")
        self.assertIsNotNone(r_out["record"]["punch_out"])

    async def test_8_subsequent_session_atomic_cas_prevents_duplicate_session(self):
        """Multi-session concurrent second Punch In across simulated workers: CAS allows only 1."""
        await db.organisations.update_one(
            {"id": self.org_a},
            {"$set": {
                "attendance_policy.allow_multi_session": True,
                "policy_updated_at": datetime.now(timezone.utc).isoformat(),
            }},
        )
        invalidate_org_cache(self.org_a)
        r_in1 = await punch(
            PunchIn(action="in", lat=17.3850, lng=78.4867, accuracy_m=10, request_id="ms_in1", source="web"),
            user=self.user_a,
        )
        await punch(
            PunchIn(action="out", lat=17.3850, lng=78.4867, force_out=True, request_id="ms_out1", source="web"),
            user=self.user_a,
        )

        @asynccontextmanager
        async def noop_lock(_uid):
            yield

        barrier = asyncio.Event()
        arrived = 0
        orig_commit = _commit_punch_atomically

        async def synced_commit(**kwargs):
            nonlocal arrived
            arrived += 1
            if arrived == 2:
                barrier.set()
            await asyncio.wait_for(barrier.wait(), timeout=5.0)
            return await orig_commit(**kwargs)

        with patch("services.attendance_service._punch_lock", side_effect=noop_lock), patch(
            "services.attendance_service._commit_punch_atomically", side_effect=synced_commit
        ):
            results = await asyncio.gather(
                punch(PunchIn(action="in", lat=17.3850, lng=78.4867, accuracy_m=10, request_id="ms_in2_w1", source="web"), user=self.user_a),
                punch(PunchIn(action="in", lat=17.3850, lng=78.4867, accuracy_m=10, request_id="ms_in2_w2", source="web"), user=self.user_a),
                return_exceptions=True,
            )

        successes = [r for r in results if isinstance(r, dict)]
        conflicts = [r for r in results if isinstance(r, HTTPException) and r.status_code == 409]
        self.assertEqual(len(successes), 1, f"Expected 1 success, got {results}")
        self.assertEqual(len(conflicts), 1, f"Expected 1 HTTP 409 CAS conflict, got {results}")
        rec = await db.attendance.find_one({"id": r_in1["record"]["id"]})
        self.assertEqual(len(rec["sessions"]), 2)


if __name__ == "__main__":
    unittest.main(verbosity=2)
