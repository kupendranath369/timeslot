"""
Stage 5F.2D.2 — Institutional GPS Attendance Policy Management Regression Tests.
Runs strictly against an isolated local MongoDB test database.
"""

import asyncio
from datetime import datetime, timezone
import sys
import unittest
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parents[1]
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from fastapi import HTTPException  # noqa: E402
from pydantic import ValidationError  # noqa: E402
from core import db, require_roles  # noqa: E402
from routers.smart_attendance import SmartPunchIn, smart_punch  # noqa: E402
from routers.stage3_institutional import (  # noqa: E402
    OrgPolicyIn,
    get_attendance_policy_history,
    get_org_attendance_policy,
    restore_gps_policy_defaults,
    update_org_attendance_policy,
)
from server import PunchIn, ensure_indexes, punch  # noqa: E402
from services.attendance_service import invalidate_org_cache  # noqa: E402


class Stage5F2D2GpsPolicyTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        db.client._io_loop = asyncio.get_running_loop()
        if "prod" in db.name.lower() or "staging" in db.name.lower():
            raise RuntimeError(f"Refusing to run on non-test DB: {db.name}")
        for coll in (
            "organisations", "users", "offices", "geofences", "settings",
            "attendance", "punch_requests", "audit_logs", "policy_history",
            "leaves", "holidays", "rosters",
        ):
            await db[coll].delete_many({})
        await ensure_indexes()

        now_iso = datetime.now(timezone.utc).isoformat()
        self.org_a = "org_gps_a"
        self.org_b = "org_gps_b"
        self.org_nocampus = "org_gps_nocampus"

        await db.organisations.insert_many([
            {
                "id": self.org_a, "name": "College A", "joining_code": "GPSA", "status": "active",
                "attendance_config": {"geofence": True, "mobile_punch": True, "web_punch": True},
                "attendance_methods": {"geofence": True, "gps": True, "selfie": True, "dynamic_qr": True},
                "attendance_policy": {"timezone": "Asia/Kolkata"},
                "created_at": now_iso,
            },
            {
                "id": self.org_b, "name": "College B", "joining_code": "GPSB", "status": "active",
                "attendance_config": {"geofence": True, "mobile_punch": True, "web_punch": True},
                "attendance_policy": {"timezone": "Asia/Kolkata", "reject_mock_gps": False, "max_gps_accuracy_m": 250},
                "created_at": now_iso,
            },
            {
                "id": self.org_nocampus, "name": "No Campus College", "joining_code": "GPSC", "status": "active",
                "attendance_config": {"geofence": True, "mobile_punch": True, "web_punch": True},
                "attendance_policy": {"timezone": "Asia/Kolkata"},
                "created_at": now_iso,
            },
        ])
        await db.geofences.insert_many([
            {"id": "gf_a", "org_id": self.org_a, "name": "Campus A", "fence_type": "circle", "lat": 17.3850, "lng": 78.4867, "radius_m": 300, "active": True},
            {"id": "gf_b", "org_id": self.org_b, "name": "Campus B", "fence_type": "circle", "lat": 12.9716, "lng": 77.5946, "radius_m": 300, "active": True},
        ])

        self.emp_a = {"id": "u_emp_a", "org_id": self.org_a, "employee_code": "EA01", "name": "Emp A", "email": "ea@a.test", "role": "employee", "office_id": "off_a", "active": True}
        self.hod_a = {"id": "u_hod_a", "org_id": self.org_a, "employee_code": "HA01", "name": "HOD A", "email": "ha@a.test", "role": "hod", "office_id": "off_a", "active": True}
        self.hr_a = {"id": "u_hr_a", "org_id": self.org_a, "employee_code": "HRA01", "name": "HR A", "email": "hra@a.test", "role": "hr_admin", "office_id": "off_a", "active": True}
        self.hr_b = {"id": "u_hr_b", "org_id": self.org_b, "employee_code": "HRB01", "name": "HR B", "email": "hrb@b.test", "role": "hr_admin", "office_id": "off_b", "active": True}
        self.emp_nc = {"id": "u_emp_nc", "org_id": self.org_nocampus, "employee_code": "ENC01", "name": "Emp NC", "email": "enc@c.test", "role": "employee", "office_id": "off_c", "active": True}
        self.hr_nc = {"id": "u_hr_nc", "org_id": self.org_nocampus, "employee_code": "HRNC01", "name": "HR NC", "email": "hrnc@c.test", "role": "hr_admin", "office_id": "off_c", "active": True}
        await db.users.insert_many([self.emp_a, self.hod_a, self.hr_a, self.hr_b, self.emp_nc, self.hr_nc])
        for o in (self.org_a, self.org_b, self.org_nocampus):
            invalidate_org_cache(o)

    async def test_1_mock_gps_rejected_by_default_audited_and_hr_override_allowed(self):
        # Default: reject_mock_gps = True -> HTTP 422, no attendance record, audit entry recorded
        with self.assertRaises(HTTPException) as ctx:
            await punch(PunchIn(action="in", lat=17.3850, lng=78.4867, accuracy_m=15, is_mocked=True, request_id="m1"), user=self.emp_a)
        self.assertEqual(ctx.exception.status_code, 422)
        self.assertEqual(await db.attendance.count_documents({"org_id": self.org_a, "user_id": self.emp_a["id"]}), 0)
        aud = await db.audit_logs.find_one({"org_id": self.org_a, "action": "attendance_rejected_mock_gps"})
        self.assertIsNotNone(aud)

        # Smart punch also enforces reject_mock_gps
        with self.assertRaises(HTTPException) as ctx_sp:
            await smart_punch(SmartPunchIn(action="in", method="geofence", lat=17.3850, lng=78.4867, accuracy_m=15, is_mocked=True, request_id="m2"), user=self.emp_a)
        self.assertEqual(ctx_sp.exception.status_code, 422)

        # HR override reject_mock_gps = False -> allowed with flagged status
        await update_org_attendance_policy(OrgPolicyIn(reject_mock_gps=False), user=self.hr_a)
        r = await punch(PunchIn(action="in", lat=17.3850, lng=78.4867, accuracy_m=15, is_mocked=True, request_id="m3"), user=self.emp_a)
        self.assertEqual(r["record"]["verification_status"], "flagged")
        self.assertIn("mock_gps_signal", r["record"]["risk_flags"])

    async def test_2_low_accuracy_flagging_strict_rejection_and_boundaries(self):
        # Boundary: accuracy == 150m is verified (not flagged)
        r_ok = await punch(PunchIn(action="in", lat=17.3850, lng=78.4867, accuracy_m=150, request_id="acc_150"), user=self.emp_a)
        self.assertEqual(r_ok["record"]["verification_status"], "verified")
        await db.attendance.delete_many({"org_id": self.org_a})

        # Default: accuracy 151m (> 150m) is allowed and flagged for HR review
        r_flag = await punch(PunchIn(action="in", lat=17.3850, lng=78.4867, accuracy_m=151, request_id="acc_151"), user=self.emp_a)
        self.assertEqual(r_flag["record"]["verification_status"], "flagged")
        self.assertIn("low_gps_accuracy_151m", r_flag["record"]["risk_flags"])
        await db.attendance.delete_many({"org_id": self.org_a})

        # Strict mode + custom threshold (80m) -> 81m rejected with 422 & audited, 80m allowed
        await update_org_attendance_policy(OrgPolicyIn(reject_low_gps_accuracy=True, max_gps_accuracy_m=80), user=self.hr_a)
        with self.assertRaises(HTTPException) as ctx:
            await punch(PunchIn(action="in", lat=17.3850, lng=78.4867, accuracy_m=81, request_id="acc_81"), user=self.emp_a)
        self.assertEqual(ctx.exception.status_code, 422)
        self.assertIsNotNone(await db.audit_logs.find_one({"org_id": self.org_a, "action": "attendance_rejected_low_gps_accuracy"}))

        r_80 = await punch(PunchIn(action="in", lat=17.3850, lng=78.4867, accuracy_m=80, request_id="acc_80"), user=self.emp_a)
        self.assertEqual(r_80["record"]["verification_status"], "verified")

        # Validation bounds: < 20 or > 1000 rejected by Pydantic
        with self.assertRaises(ValidationError):
            OrgPolicyIn(max_gps_accuracy_m=10)
        with self.assertRaises(ValidationError):
            OrgPolicyIn(max_gps_accuracy_m=1500)

    async def test_3_missing_campus_blocks_punch_in_but_never_blocks_punch_out(self):
        # Missing campus -> GET policy reports campus_configured=False
        pol = await get_org_attendance_policy(user=self.hr_nc)
        self.assertFalse(pol["campus_configured"])
        self.assertEqual(pol["campus_count"], 0)

        # Default block_punch_without_campus=True -> Punch In blocked with 400 + HR contact guidance + audit
        with self.assertRaises(HTTPException) as ctx:
            await punch(PunchIn(action="in", lat=17.3850, lng=78.4867, accuracy_m=15, request_id="nc_in1"), user=self.emp_nc)
        self.assertEqual(ctx.exception.status_code, 400)
        self.assertIn("HR administrator", ctx.exception.detail)
        self.assertEqual(await db.attendance.count_documents({"org_id": self.org_nocampus}), 0)
        self.assertIsNotNone(await db.audit_logs.find_one({"org_id": self.org_nocampus, "action": "attendance_rejected_missing_campus"}))

        # Legitimate Punch Out MUST succeed even when campus config is missing AND geofence_on_checkout=True
        await update_org_attendance_policy(OrgPolicyIn(block_punch_without_campus=False), user=self.hr_nc)
        r_in = await punch(PunchIn(action="in", lat=17.3850, lng=78.4867, accuracy_m=15, request_id="nc_in2"), user=self.emp_nc)
        self.assertEqual(r_in["action"], "in")
        await update_org_attendance_policy(OrgPolicyIn(block_punch_without_campus=True, geofence_on_checkout=True), user=self.hr_nc)
        r_out = await punch(PunchIn(action="out", lat=17.3850, lng=78.4867, accuracy_m=15, force_out=True, request_id="nc_out2"), user=self.emp_nc)
        self.assertEqual(r_out["action"], "out")
        self.assertIsNotNone(r_out["record"]["punch_out"])

    async def test_4_valid_and_invalid_campus_locations_and_existing_org_preservation(self):
        # Invalid campus entry (out-of-range lat=999) is ignored -> counts as 0 valid campuses
        await db.geofences.insert_one({"id": "gf_bad", "org_id": self.org_nocampus, "name": "Bad", "fence_type": "circle", "lat": 999, "lng": 78.4, "radius_m": 300, "active": True})
        invalidate_org_cache(self.org_nocampus)
        pol_bad = await get_org_attendance_policy(user=self.hr_nc)
        self.assertFalse(pol_bad["campus_configured"])

        # Existing institution (org_b) explicitly configured reject_mock_gps=False & max_gps_accuracy_m=250 -> preserved!
        pol_b = await get_org_attendance_policy(user=self.hr_b)
        self.assertFalse(pol_b["reject_mock_gps"])
        self.assertEqual(pol_b["max_gps_accuracy_m"], 250)
        self.assertTrue(pol_b["block_punch_without_campus"])  # unset field inherits new default

    async def test_5_hr_policy_update_restore_audit_isolation_rbac_and_concurrency(self):
        # RBAC: employee and HOD must be denied PUT policy (require_roles("org_admin", "hr_admin"))
        guard = require_roles("org_admin", "hr_admin")
        for unauthorized in (self.emp_a, self.hod_a):
            with self.assertRaises(HTTPException) as ctx:
                await guard(unauthorized)
            self.assertEqual(ctx.exception.status_code, 403)

        # Concurrent policy updates on different fields in org_a must NOT clobber each other
        await asyncio.gather(
            update_org_attendance_policy(OrgPolicyIn(max_gps_accuracy_m=120), user=self.hr_a),
            update_org_attendance_policy(OrgPolicyIn(reject_low_gps_accuracy=True), user=self.hr_a),
        )
        pol_a = await get_org_attendance_policy(user=self.hr_a)
        self.assertEqual(pol_a["max_gps_accuracy_m"], 120)
        self.assertTrue(pol_a["reject_low_gps_accuracy"])

        # Cross-institution isolation: org_b remains untouched
        pol_b = await get_org_attendance_policy(user=self.hr_b)
        self.assertEqual(pol_b["max_gps_accuracy_m"], 250)
        self.assertFalse(pol_b["reject_low_gps_accuracy"])

        # Restore defaults resets GPS settings & records audit history without unnecessary PII
        await restore_gps_policy_defaults(user=self.hr_a)
        pol_restored = await get_org_attendance_policy(user=self.hr_a)
        self.assertTrue(pol_restored["geofence"])
        self.assertTrue(pol_restored["reject_mock_gps"])
        self.assertFalse(pol_restored["reject_low_gps_accuracy"])
        self.assertEqual(pol_restored["max_gps_accuracy_m"], 150)
        self.assertTrue(pol_restored["block_punch_without_campus"])

        hist = await get_attendance_policy_history(limit=10, user=self.hr_a)
        self.assertGreaterEqual(len(hist), 3)
        latest = hist[0]
        self.assertEqual(latest["org_id"], self.org_a)
        self.assertEqual(latest["actor_id"], self.hr_a["id"])
        self.assertNotIn("actor_name", latest)  # No unnecessary PII
        self.assertIn("before", latest)
        self.assertIn("after", latest)
        self.assertIn("at", latest)


if __name__ == "__main__":
    unittest.main(verbosity=2)
