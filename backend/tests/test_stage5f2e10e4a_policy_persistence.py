"""
Stage 5F.2E.10E.4A — Comp-Off & Institutional Policy Persistence Regression Suite.
Verifies all Comp-Off modes, explicit false booleans, custom thresholds/expiry,
partial-update preservation of unrelated policies, concurrent policy edits,
organisation isolation, and policy history consistency on disposable localhost MongoDB.
"""
from __future__ import annotations

import asyncio
from datetime import datetime, timezone
import sys
import unittest
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parents[1]
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from core import db  # noqa: E402
from routers.stage3_institutional import (  # noqa: E402
    OrgPolicyIn,
    get_attendance_policy_history,
    get_org_attendance_policy,
    update_org_attendance_policy,
)
from server import ensure_indexes  # noqa: E402
from services.attendance_service import invalidate_org_cache  # noqa: E402


class Stage5F2E10E4APolicyPersistenceTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        db.client._io_loop = asyncio.get_running_loop()
        if "prod" in db.name.lower() or "staging" in db.name.lower():
            raise RuntimeError(f"Refusing to run on non-test DB: {db.name}")
        for coll in ("organisations", "users", "policy_history", "audit_logs", "payroll_runs", "offices", "geofences"):
            await db[coll].delete_many({})
        await ensure_indexes()

        now_iso = datetime.now(timezone.utc).isoformat()
        self.org_a = "org_10e4a_a"
        self.org_b = "org_10e4a_b"
        await db.organisations.insert_many([
            {
                "id": self.org_a,
                "name": "Alpha College",
                "slug": "alpha-10e4a",
                "joining_code": "A10E4",
                "status": "active",
                "attendance_config": {"geofence": True},
                "attendance_policy": {
                    "timezone": "Asia/Kolkata",
                    "overtime_payout_mode": "approved_only",
                    "overtime_hourly_multiplier": "1.75",
                    "reject_mock_gps": True,
                    "max_gps_accuracy_m": 120,
                    "comp_off_enabled": False,
                    "comp_off_requires_hr_approval": True,
                    "comp_off_min_hours_half_day": 4.0,
                    "comp_off_min_hours_full_day": 8.0,
                    "comp_off_expiry_days": 90,
                    "weekly_off_compensation_mode": "record_for_review",
                    "holiday_compensation_mode": "record_for_review",
                },
                "created_at": now_iso,
            },
            {
                "id": self.org_b,
                "name": "Beta College",
                "slug": "beta-10e4a",
                "joining_code": "B10E4",
                "status": "active",
                "attendance_config": {"geofence": False},
                "attendance_policy": {
                    "timezone": "Asia/Kolkata",
                    "comp_off_enabled": False,
                    "weekly_off_compensation_mode": "record_for_review",
                    "holiday_compensation_mode": "record_for_review",
                },
                "created_at": now_iso,
            },
        ])
        invalidate_org_cache(self.org_a)
        invalidate_org_cache(self.org_b)
        self.hr_a = {"id": "hr_a", "org_id": self.org_a, "name": "HR A", "role": "hr_admin"}
        self.hr_b = {"id": "hr_b", "org_id": self.org_b, "name": "HR B", "role": "hr_admin"}

    async def test_01_all_comp_off_modes_booleans_and_unrelated_preservation(self):
        # Owner-reported scenario: enable Comp-Off, weekly_off=comp_off, holiday=hr_decision
        res = await update_org_attendance_policy(
            OrgPolicyIn(
                comp_off_enabled=True,
                comp_off_requires_hr_approval=True,
                comp_off_min_hours_half_day=4.5,
                comp_off_min_hours_full_day=8.5,
                comp_off_expiry_days=60,
                weekly_off_compensation_mode="comp_off",
                holiday_compensation_mode="hr_decision",
            ),
            user=self.hr_a,
        )
        pol = res["attendance_policy"]
        self.assertTrue(pol["comp_off_enabled"])
        self.assertEqual(pol["weekly_off_compensation_mode"], "comp_off")
        self.assertEqual(pol["holiday_compensation_mode"], "hr_decision")
        self.assertEqual(pol["comp_off_min_hours_half_day"], 4.5)
        self.assertEqual(pol["comp_off_min_hours_full_day"], 8.5)
        self.assertEqual(pol["comp_off_expiry_days"], 60)
        # Unrelated Overtime & GPS settings preserved untouched
        self.assertEqual(pol["overtime_hourly_multiplier"], "1.75")
        self.assertTrue(pol["reject_mock_gps"])
        self.assertEqual(pol["max_gps_accuracy_m"], 120)

        # GET returns identical persisted values
        got = await get_org_attendance_policy(user=self.hr_a)
        self.assertTrue(got["comp_off_enabled"])
        self.assertEqual(got["weekly_off_compensation_mode"], "comp_off")
        self.assertEqual(got["holiday_compensation_mode"], "hr_decision")

        # Explicit false values persist as false (never overwritten by True defaults)
        await update_org_attendance_policy(
            OrgPolicyIn(comp_off_enabled=False, comp_off_requires_hr_approval=False),
            user=self.hr_a,
        )
        got2 = await get_org_attendance_policy(user=self.hr_a)
        self.assertFalse(got2["comp_off_enabled"])
        self.assertFalse(got2["comp_off_requires_hr_approval"])

        # Cycle through all remaining valid modes
        for mode in ("record_for_review", "comp_off", "overtime", "hr_decision"):
            await update_org_attendance_policy(
                OrgPolicyIn(weekly_off_compensation_mode=mode, holiday_compensation_mode=mode),
                user=self.hr_a,
            )
            g = await get_org_attendance_policy(user=self.hr_a)
            self.assertEqual(g["weekly_off_compensation_mode"], mode)
            self.assertEqual(g["holiday_compensation_mode"], mode)

        # Org B remains completely isolated
        got_b = await get_org_attendance_policy(user=self.hr_b)
        self.assertFalse(got_b["comp_off_enabled"])
        self.assertEqual(got_b["weekly_off_compensation_mode"], "record_for_review")

    async def test_02_concurrent_section_edits_preserve_both_and_log_history(self):
        # Concurrent Overtime edit + Comp-Off edit must not lose either update
        await asyncio.gather(
            update_org_attendance_policy(OrgPolicyIn(overtime_hourly_multiplier="2.00"), user=self.hr_a),
            update_org_attendance_policy(
                OrgPolicyIn(comp_off_enabled=True, weekly_off_compensation_mode="comp_off"),
                user=self.hr_a,
            ),
        )
        got = await get_org_attendance_policy(user=self.hr_a)
        self.assertEqual(got["overtime_hourly_multiplier"], "2.00")
        self.assertTrue(got["comp_off_enabled"])
        self.assertEqual(got["weekly_off_compensation_mode"], "comp_off")

        hist = await get_attendance_policy_history(limit=10, user=self.hr_a)
        self.assertGreaterEqual(len(hist), 2)


if __name__ == "__main__":
    unittest.main()
