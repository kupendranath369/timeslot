"""
Stage 5F.2E.1 — Multi-Worker Atomic HR Policy Concurrency, GPS Input Validation & Pre-Rollout Audit Tests.
Runs strictly against an isolated local MongoDB test database.
"""

import asyncio
from datetime import datetime, timezone
import os
import sys
import unittest
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parents[1]
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from fastapi import HTTPException  # noqa: E402
from pymongo import MongoClient  # noqa: E402
from core import db  # noqa: E402
from routers.smart_attendance import SmartPunchIn, smart_punch  # noqa: E402
from routers.stage3_institutional import (  # noqa: E402
    OrgPolicyIn,
    get_attendance_policy_history,
    get_org_attendance_policy,
    update_org_attendance_policy,
)
from scripts.audit_stage5f_prerollout import audit_stage5f_prerollout  # noqa: E402
from server import PunchIn, ensure_indexes, punch  # noqa: E402
from services.attendance_service import invalidate_org_cache  # noqa: E402


class Stage5F2E1PreflightTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        db.client._io_loop = asyncio.get_running_loop()
        if "prod" in db.name.lower() or "staging" in db.name.lower():
            raise RuntimeError(f"Refusing to run on non-test DB: {db.name}")
        for coll in ("organisations", "users", "geofences", "offices", "attendance", "regularizations", "policy_history", "audit_logs", "punch_requests"):
            await db[coll].delete_many({})
        await ensure_indexes()

        now_iso = datetime.now(timezone.utc).isoformat()
        self.org_1 = "org_pre_1"
        self.org_2 = "org_pre_2"
        await db.organisations.insert_many([
            {
                "id": self.org_1, "name": "College One", "joining_code": "PRE1", "status": "active",
                "attendance_config": {"geofence": True, "mobile_punch": True, "web_punch": True},
                "attendance_methods": {"geofence": True, "gps": True, "selfie": True, "dynamic_qr": True},
                "attendance_policy": {"timezone": "Asia/Kolkata"},
                "created_at": now_iso,
            },
            {
                "id": self.org_2, "name": "College Two", "joining_code": "PRE2", "status": "active",
                "attendance_config": {"geofence": True, "mobile_punch": True, "web_punch": True},
                "attendance_policy": {"timezone": "Asia/Kolkata", "reject_mock_gps": False, "max_gps_accuracy_m": 200},
                "created_at": now_iso,
            },
        ])
        await db.geofences.insert_one({
            "id": "gf_pre_1", "org_id": self.org_1, "name": "Main", "fence_type": "circle",
            "lat": 17.3850, "lng": 78.4867, "radius_m": 300, "active": True,
        })
        self.hr_1 = {"id": "u_hr_1", "org_id": self.org_1, "employee_code": "HR1", "name": "HR 1", "email": "hr1@p.test", "role": "hr_admin", "active": True}
        self.emp_1 = {"id": "u_emp_1", "org_id": self.org_1, "employee_code": "E1", "name": "Emp 1", "email": "e1@p.test", "role": "employee", "active": True}
        await db.users.insert_many([self.hr_1, self.emp_1])
        invalidate_org_cache(self.org_1)
        invalidate_org_cache(self.org_2)

    async def test_1_atomic_multi_worker_hr_policy_updates_zero_lost_updates_and_linearizable_audit(self):
        """4 concurrent HR policy updates (DB-level find_one_and_update) lose 0 fields and produce exact linearizable history."""
        await asyncio.gather(
            update_org_attendance_policy(OrgPolicyIn(max_gps_accuracy_m=110), user=self.hr_1),
            update_org_attendance_policy(OrgPolicyIn(reject_low_gps_accuracy=True), user=self.hr_1),
            update_org_attendance_policy(OrgPolicyIn(block_punch_without_campus=False), user=self.hr_1),
            update_org_attendance_policy(OrgPolicyIn(reject_mock_gps=False), user=self.hr_1),
        )
        final_pol = await get_org_attendance_policy(user=self.hr_1)
        self.assertEqual(final_pol["max_gps_accuracy_m"], 110)
        self.assertTrue(final_pol["reject_low_gps_accuracy"])
        self.assertFalse(final_pol["block_punch_without_campus"])
        self.assertFalse(final_pol["reject_mock_gps"])

        hist = await get_attendance_policy_history(limit=10, user=self.hr_1)
        self.assertEqual(len(hist), 4)
        # Exactly one of the 4 history entries must capture the final state with all 4 changes applied
        all_four = [
            h for h in hist
            if h["after"].get("max_gps_accuracy_m") == 110
            and h["after"].get("reject_low_gps_accuracy") is True
            and h["after"].get("block_punch_without_campus") is False
            and h["after"].get("reject_mock_gps") is False
        ]
        self.assertEqual(len(all_four), 1, "DB-level atomic find_one_and_update must yield linearizable audit snapshots")

    async def test_2_missing_and_invalid_gps_rejected_on_both_punch_and_smart_punch(self):
        """Missing lat/lng and out-of-range coordinates rejected with HTTP 400 on both endpoints."""
        for bad_lat, bad_lng in [(None, None), (95.0, 78.0), (17.0, -190.0)]:
            with self.assertRaises(HTTPException) as ctx1:
                await punch(PunchIn(action="in", lat=bad_lat, lng=bad_lng, request_id=f"p_{bad_lat}_{bad_lng}"), user=self.emp_1)
            self.assertEqual(ctx1.exception.status_code, 400)
            with self.assertRaises(HTTPException) as ctx2:
                await smart_punch(SmartPunchIn(action="in", method="geofence", lat=bad_lat, lng=bad_lng, request_id=f"sp_{bad_lat}_{bad_lng}"), user=self.emp_1)
            self.assertEqual(ctx2.exception.status_code, 400)

    async def test_3_prerollout_audit_script_reports_affected_orgs_overrides_and_duplicates_read_only(self):
        """Validate audit_stage5f_prerollout.py on synthetic data without mutating any records."""
        try:
            await db.regularizations.drop_index("reg_pending_org_user_date_unique")
        except Exception:
            pass
        await db.regularizations.insert_many([
            {"id": "d1", "org_id": self.org_1, "user_id": "u_emp_1", "date": "2026-12-20", "status": "pending", "created_at": "2026-12-21T00:00:00Z"},
            {"id": "d2", "org_id": self.org_1, "user_id": "u_emp_1", "date": "2026-12-20", "status": "pending", "created_at": "2026-12-21T00:01:00Z"},
        ])
        sync_c = MongoClient(os.environ["MONGO_URL"])
        try:
            rep = audit_stage5f_prerollout(sync_c[os.environ["DB_NAME"]])
            self.assertEqual(rep["active_institution_count"], 2)
            self.assertEqual(rep["affected_missing_campus_count"], 1)
            self.assertEqual(rep["affected_missing_campus_org_ids"], [self.org_2])
            self.assertFalse(rep["ready_for_rollout_without_manual_action"])
            org2_row = next(r for r in rep["institutions"] if r["org_id"] == self.org_2)
            self.assertEqual(org2_row["explicit_gps_overrides"], {"reject_mock_gps": False, "max_gps_accuracy_m": 200})
            self.assertEqual(rep["pending_regularizations_audit"]["duplicate_group_count"], 1)
            # Confirm strictly read-only
            self.assertEqual(await db.regularizations.count_documents({}), 2)
        finally:
            sync_c.close()


if __name__ == "__main__":
    unittest.main(verbosity=2)
