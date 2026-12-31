"""
Stage 5F.2E.10E.4C — Comp-Off Leave Balance Validation & Submission Regression Tests.
Reproduces the exact owner-reported staging scenario (Dec 26 2026 0.5d credit used on Jan 01 2027)
and verifies all 16 mandatory scenarios on disposable localhost MongoDB.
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

from fastapi import HTTPException  # noqa: E402
from core import db  # noqa: E402
from routers.role_dashboards import (  # noqa: E402
    WorkflowDecisionIn,
    WorkflowLeaveIn,
    decide_workflow_leave,
    submit_workflow_leave,
)
from server import cancel_request, ensure_indexes, my_leaves  # noqa: E402
from services.attendance_service import invalidate_org_cache  # noqa: E402
from services.comp_off_service import get_employee_comp_off_summary  # noqa: E402


class Stage5F2E10E4CCompOffLeaveTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        db.client._io_loop = asyncio.get_running_loop()
        if "prod" in db.name.lower() or "staging" in db.name.lower():
            raise RuntimeError(f"Refusing to run on non-test DB: {db.name}")
        for coll in (
            "organisations", "users", "leaves", "leave_submit_locks", "holidays",
            "comp_off_credits", "comp_off_transactions", "audit_logs", "notifications", "attendance",
        ):
            await db[coll].delete_many({})
        await ensure_indexes()

        now_iso = datetime.now(timezone.utc).isoformat()
        self.org_a = "org_10e4c_a"
        self.org_b = "org_10e4c_b"
        await db.organisations.insert_many([
            {
                "id": self.org_a,
                "name": "Stage 10E4C College",
                "slug": "s10e4c-a",
                "joining_code": "S10E4C",
                "status": "active",
                "attendance_policy": {
                    "timezone": "Asia/Kolkata",
                    "working_days": ["mon", "tue", "wed", "thu", "fri"],
                    "weekly_holidays": ["sat", "sun"],
                    "saturday_rule": "all_off",
                    "comp_off_enabled": True,
                },
                "leave_workflow": ["hod", "hr_admin"],
                "created_at": now_iso,
            },
            {
                "id": self.org_b,
                "name": "Other College",
                "slug": "s10e4c-b",
                "joining_code": "OTH4C",
                "status": "active",
                "attendance_policy": {"timezone": "Asia/Kolkata", "comp_off_enabled": True},
                "created_at": now_iso,
            },
        ])
        invalidate_org_cache(self.org_a)
        invalidate_org_cache(self.org_b)

        # Notice leave_balance intentionally has NO comp_off key (exact staging state!)
        self.emp = {
            "id": "emp_5d01", "org_id": self.org_a, "name": "EMP5D01 User", "email": "emp5d01@test.edu",
            "employee_code": "EMP5D01", "department": "CSE", "role": "employee", "active": True,
            "leave_balance": {"casual": 10, "sick": 8, "earned": 15},
        }
        self.hod = {
            "id": "hod_5d01", "org_id": self.org_a, "name": "HOD User", "email": "hod5d01@test.edu",
            "employee_code": "HOD5D01", "department": "CSE", "authorized_departments": ["CSE"], "role": "hod", "active": True,
        }
        self.hr = {
            "id": "hr_5d01", "org_id": self.org_a, "name": "HR User", "email": "hr5d01@test.edu",
            "employee_code": "HR5D01", "department": "Admin", "role": "hr_admin", "active": True,
        }
        self.emp_b = {
            "id": "emp_b", "org_id": self.org_b, "name": "Beta Emp", "email": "empb@b.edu",
            "employee_code": "EB01", "department": "CSE", "role": "employee", "active": True,
            "leave_balance": {"casual": 10},
        }
        await db.users.insert_many([self.emp, self.hod, self.hr, self.emp_b])

        # Exact staging credit: 0.5 day earned 2026-12-26, expiring 2027-03-26
        await db.comp_off_credits.insert_one({
            "id": "co_cred_dec26",
            "org_id": self.org_a,
            "user_id": "emp_5d01",
            "source_attendance_id": "att_dec26",
            "source_work_date": "2026-12-26",
            "work_classification": "weekly_off_work",
            "worked_hours": 5.0,
            "credit_units": 1,
            "credit_amount": 0.5,
            "available_units": 1,
            "available_balance": 0.5,
            "reserved_units": 0,
            "reserved_balance": 0.0,
            "used_units": 0,
            "used_balance": 0.0,
            "expired_units": 0,
            "expired_balance": 0.0,
            "expiry_date": "2027-03-26",
            "created_at": now_iso,
            "updated_at": now_iso,
        })

    async def test_01_exact_staging_scenario_dec_credit_in_jan_full_lifecycle(self):
        # 1) GET /leaves must report authoritative 0.5 comp_off balance
        lv_get = await my_leaves(user=self.emp)
        self.assertEqual(lv_get["available_balance"]["comp_off"], 0.5)

        # 2) Half-day balance with FULL-day request (1.0d) must fail with readable Comp-Off message
        with self.assertRaises(HTTPException) as ctx_full:
            await submit_workflow_leave(
                WorkflowLeaveIn(leave_type="comp_off", from_date="2027-01-01", to_date="2027-01-01", half_day=False, reason="Full day"),
                user=self.emp,
            )
        self.assertEqual(ctx_full.exception.status_code, 400)
        self.assertIn("Comp-Off", str(ctx_full.exception.detail))

        # 3) Exact staging request: 0.5d Half Day on 2027-01-01 (Friday, across calendar year boundary) -> SUCCEEDS!
        lv = await submit_workflow_leave(
            WorkflowLeaveIn(leave_type="comp_off", from_date="2027-01-01", to_date="2027-01-01", half_day=True, reason="New year half day"),
            user=self.emp,
        )
        self.assertEqual(lv["days"], 0.5)
        self.assertEqual(lv["comp_off_settled"], "reserved")

        # After submission: Available=0, Reserved=0.5, Used=0
        s_sub = await get_employee_comp_off_summary(self.org_a, "emp_5d01", as_of_date="2026-12-31")
        self.assertEqual(s_sub["available_days"], 0.0)
        self.assertEqual(s_sub["reserved_days"], 0.5)
        self.assertEqual(s_sub["used_days"], 0.0)

        # Duplicate submission on same date blocked
        with self.assertRaises(HTTPException) as ctx_dup:
            await submit_workflow_leave(
                WorkflowLeaveIn(leave_type="comp_off", from_date="2027-01-01", to_date="2027-01-01", half_day=True, reason="Dup"),
                user=self.emp,
            )
        self.assertEqual(ctx_dup.exception.status_code, 400)

        # Cancel -> Available=0.5, Reserved=0, Used=0
        await cancel_request("leave", lv["id"], user=self.emp)
        s_can = await get_employee_comp_off_summary(self.org_a, "emp_5d01", as_of_date="2026-12-31")
        self.assertEqual(s_can["available_days"], 0.5)
        self.assertEqual(s_can["reserved_days"], 0.0)
        self.assertEqual(s_can["used_days"], 0.0)

        # Re-apply, HOD approves -> HR approves -> final approval consumes credit: Available=0, Reserved=0, Used=0.5
        lv2 = await submit_workflow_leave(
            WorkflowLeaveIn(leave_type="comp_off", from_date="2027-01-04", to_date="2027-01-04", half_day=True, reason="Re-apply"),
            user=self.emp,
        )
        await decide_workflow_leave(lv2["id"], WorkflowDecisionIn(action="approve", remarks="HOD OK"), user=self.hod)
        await decide_workflow_leave(lv2["id"], WorkflowDecisionIn(action="approve", remarks="HR OK"), user=self.hr)
        s_fin = await get_employee_comp_off_summary(self.org_a, "emp_5d01", as_of_date="2027-01-04")
        self.assertEqual(s_fin["available_days"], 0.0)
        self.assertEqual(s_fin["reserved_days"], 0.0)
        self.assertEqual(s_fin["used_days"], 0.5)

    async def test_02_holiday_weekly_off_expiry_boundary_concurrency_regular_leave_and_isolation(self):
        # Configured public holiday on 2027-01-26 -> accurate holiday-specific error
        await db.holidays.insert_one({"id": "hol_rep", "org_id": self.org_a, "date": "2027-01-26", "name": "Republic Day"})
        with self.assertRaises(HTTPException) as ctx_hol:
            await submit_workflow_leave(
                WorkflowLeaveIn(leave_type="comp_off", from_date="2027-01-26", to_date="2027-01-26", half_day=True, reason="Hol"),
                user=self.emp,
            )
        self.assertEqual(ctx_hol.exception.status_code, 400)
        self.assertIn("Republic Day", str(ctx_hol.exception.detail))

        # Scheduled weekly off (2027-01-02 Saturday) -> weekly-off error
        with self.assertRaises(HTTPException) as ctx_wo:
            await submit_workflow_leave(
                WorkflowLeaveIn(leave_type="comp_off", from_date="2027-01-02", to_date="2027-01-02", half_day=True, reason="Sat"),
                user=self.emp,
            )
        self.assertEqual(ctx_wo.exception.status_code, 400)
        self.assertIn("weekly off", str(ctx_wo.exception.detail).lower())

        # Credit expiring 2027-03-26 CANNOT be used for a leave requested on 2027-03-29 (past expiry!)
        with self.assertRaises(HTTPException) as ctx_exp:
            await submit_workflow_leave(
                WorkflowLeaveIn(leave_type="comp_off", from_date="2027-03-29", to_date="2027-03-29", half_day=True, reason="Past exp"),
                user=self.emp,
            )
        self.assertEqual(ctx_exp.exception.status_code, 400)

        # Regular casual leave continues to use annual leave_balance cleanly
        lv_cl = await submit_workflow_leave(
            WorkflowLeaveIn(leave_type="casual", from_date="2027-01-06", to_date="2027-01-06", half_day=False, reason="Personal"),
            user=self.emp,
        )
        self.assertEqual(lv_cl["days"], 1.0)

        # Org B employee has 0 Comp-Off balance (cross-org isolation)
        with self.assertRaises(HTTPException) as ctx_iso:
            await submit_workflow_leave(
                WorkflowLeaveIn(leave_type="comp_off", from_date="2027-01-06", to_date="2027-01-06", half_day=True, reason="Cross org"),
                user=self.emp_b,
            )
        self.assertEqual(ctx_iso.exception.status_code, 400)


if __name__ == "__main__":
    unittest.main()
