"""
Stage 5D.6A — Backend Regression Suite:
1. 10-character minimum password policy (activation, reset, change, existing 12-char login).
2. Pending leave visibility (employee My Leaves, Pending count, dashboard summary, HOD/HR/Principal queues).
3. Multi-level approval, rejection, cancellation, duplicate deduction guard, and persistence.
4. Short leave validation (min/max duration, end <= start, shift working hours, overlap prevention).
5. Security & permissions (org isolation, department isolation, self-approval block, duplicate submission block).
"""
from __future__ import annotations

import asyncio
import os
import sys
import unittest
from datetime import date, timedelta
from unittest.mock import patch

import mongomock
from fastapi import HTTPException
from pydantic import ValidationError
from starlette.requests import Request

BACKEND_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
if BACKEND_DIR not in sys.path:
    sys.path.insert(0, BACKEND_DIR)

os.environ.setdefault("APP_ENV", "test")
os.environ.setdefault("JWT_SECRET", "test-stage5d6a-jwt-secret-key-minimum-32-chars!!")
os.environ.setdefault("OTP_HMAC_SECRET", "test-stage5d6a-otp-hmac-secret-minimum-32-chars!!")
os.environ.setdefault("ALLOW_LEGACY_ACTIVATION", "false")

import core  # noqa: E402
import server  # noqa: E402
from routers import employee_auth, role_dashboards  # noqa: E402
from services import attendance_service  # noqa: E402


class _AsyncCursor:
    def __init__(self, docs):
        self._docs = list(docs)

    def sort(self, key, direction=1):
        self._docs.sort(key=lambda d: d.get(key) or "", reverse=(direction < 0))
        return self

    def limit(self, n):
        self._docs = self._docs[:n]
        return self

    async def to_list(self, length=None):
        return list(self._docs if length is None else self._docs[:length])


class _AsyncColl:
    def __init__(self, sync_coll):
        self._c = sync_coll

    async def find_one(self, flt=None, proj=None, **kw):
        return self._c.find_one(flt or {}, proj, **kw)

    def find(self, flt=None, proj=None, **kw):
        return _AsyncCursor(self._c.find(flt or {}, proj, **kw))

    async def insert_one(self, doc):
        return self._c.insert_one(doc)

    async def update_one(self, flt, upd, upsert=False):
        return self._c.update_one(flt, upd, upsert=upsert)

    async def update_many(self, flt, upd):
        return self._c.update_many(flt, upd)

    async def delete_one(self, flt):
        return self._c.delete_one(flt)

    async def count_documents(self, flt=None):
        return self._c.count_documents(flt or {})

    def aggregate(self, pipeline):
        return _AsyncCursor(self._c.aggregate(pipeline))


class _AsyncDB:
    def __init__(self):
        self._client = mongomock.MongoClient()
        self._db = self._client["clockin_stage5d6a_test"]

    def __getattr__(self, name):
        return _AsyncColl(self._db[name])

    def __getitem__(self, name):
        return _AsyncColl(self._db[name])


def _next_workday_iso(offset_days: int = 1) -> str:
    d = date.today() + timedelta(days=offset_days)
    while d.weekday() >= 5:
        d += timedelta(days=1)
    return d.isoformat()


def _fake_request(path: str = "/api/test") -> Request:
    scope = {
        "type": "http",
        "method": "POST",
        "path": path,
        "headers": [],
        "client": ("127.0.0.1", 12345),
    }
    return Request(scope)


class Stage5D6APasswordAndLeaveTests(unittest.TestCase):
    def setUp(self):
        self.adb = _AsyncDB()
        self._patches = [
            patch.object(core, "db", self.adb),
            patch.object(server, "db", self.adb),
            patch.object(employee_auth, "db", self.adb),
            patch.object(role_dashboards, "db", self.adb),
            patch.object(attendance_service, "db", self.adb),
        ]
        for p in self._patches:
            p.start()

        self.org_id = "org-stage5d"
        self.other_org_id = "org-other"
        now_iso = core.now_utc().isoformat()

        self.adb._db.organisations.insert_one({
            "id": self.org_id,
            "name": "Clock-In Test Institution",
            "code": "STAGE5D",
            "joining_code": "STAGE5D",
            "status": "active",
            "active": True,
            "timezone": "Asia/Kolkata",
            "leave_workflow": ["hod", "principal"],
            "attendance_policy": {"weekly_offs": [5, 6]},
            "created_at": now_iso,
        })
        self.adb._db.organisations.insert_one({
            "id": self.other_org_id,
            "name": "Other Institution",
            "code": "OTHER1",
            "joining_code": "OTHER1",
            "status": "active",
            "active": True,
            "created_at": now_iso,
        })
        self.adb._db.shifts.insert_one({
            "id": "shift-1",
            "org_id": self.org_id,
            "name": "Academic Day Shift",
            "shift_start": "09:00",
            "shift_end": "17:00",
            "grace_minutes": 15,
            "is_default": True,
        })

        def _mk_user(uid, org_id, code, email, role, dept, auth_depts=None, pw="Existing1234!"):
            doc = {
                "id": uid,
                "org_id": org_id,
                "name": f"User {code}",
                "employee_code": code,
                "email": email,
                "role": role,
                "roles": [role] if role == "employee" else [role, "employee"],
                "department": dept,
                "authorized_departments": auth_depts if auth_depts is not None else [],
                "password_hash": core.hash_pw(pw) if pw else None,
                "account_status": "active" if pw else "pending_registration",
                "auth_activated": bool(pw),
                "email_verified": bool(pw),
                "token_version": 0,
                "leave_balance": {"casual": 12.0, "sick": 10.0, "earned": 15.0, "short_leave": 12.0},
                "employment_status": "active",
                "active": True,
                "created_at": now_iso,
            }
            self.adb._db.users.insert_one(doc)
            return doc

        self.emp = _mk_user("u-emp", self.org_id, "EMP5D01", "emp@stage5d.test", "employee", "Computer Science")
        self.hod = _mk_user("u-hod", self.org_id, "HOD5D01", "hod@stage5d.test", "hod", "Computer Science", ["Computer Science"])
        self.hod_other_dept = _mk_user("u-hod2", self.org_id, "HOD5D02", "hod2@stage5d.test", "hod", "Physics", ["Physics"])
        self.hr = _mk_user("u-hr", self.org_id, "HR5D01", "hr@stage5d.test", "hr_admin", "Administration", ["Computer Science", "Administration"])
        self.pri = _mk_user("u-pri", self.org_id, "PRI5D01", "pri@stage5d.test", "principal", "Administration", ["Computer Science", "Administration"])
        self.other_org_pri = _mk_user("u-other-pri", self.other_org_id, "PRI99", "pri@other.test", "principal", "Administration")

    def tearDown(self):
        for p in self._patches:
            p.stop()

    def _fresh_user(self, uid: str) -> dict:
        return self.adb._db.users.find_one({"id": uid}, {"_id": 0})

    # -------------------------------------------------------- 1. PASSWORD POLICY

    def test_01_password_policy_min_10_chars(self):
        self.assertEqual(core.MIN_PASSWORD_LEN, 10)
        self.assertEqual(employee_auth.MIN_PASSWORD_LEN, 10)

        # 9-char rejected
        with self.assertRaises(HTTPException) as ctx9:
            core.validate_new_password("Abcdef123")
        self.assertEqual(ctx9.exception.status_code, 400)
        self.assertIn("10", str(ctx9.exception.detail))

        # 10-char compliant accepted
        core.validate_new_password("Abcdef1234")
        # Longer compliant accepted without truncation
        core.validate_new_password("LongerCompliantPassword2026!")

        # Pydantic schemas reject 9-char and accept 10-char consistently
        with self.assertRaises(ValidationError):
            server.ChangePasswordIn(current_password="Existing1234!", new_password="Short1234", confirm_password="Short1234")
        with self.assertRaises(ValidationError):
            employee_auth.RegisterCompleteIn(org_code="STAGE5D", employee_code="EMP5D01", verification_code="123456", password="Short1234", confirm_password="Short1234")
        with self.assertRaises(ValidationError):
            employee_auth.ResetPasswordIn(token="tok_12345678901234567890", new_password="Short1234", confirm_password="Short1234")

        # 10-char accepted by all schemas
        chg_in = server.ChangePasswordIn(current_password="Existing1234!", new_password="NewPass10!", confirm_password="NewPass10!")
        employee_auth.RegisterCompleteIn(org_code="STAGE5D", employee_code="EMP5D01", verification_code="123456", password="NewPass10!", confirm_password="NewPass10!")
        employee_auth.ResetPasswordIn(token="tok_12345678901234567890", new_password="NewPass10!", confirm_password="NewPass10!")

        # Existing 12+ char password still logs in cleanly
        login_res = asyncio.run(server.login(
            server.LoginIn(email="EMP5D01", password="Existing1234!", org_code="STAGE5D"),
        ))
        self.assertTrue(login_res.get("access_token") or login_res.get("token"))

        # Change password succeeds with 10-char compliant password
        chg_res = asyncio.run(server.change_password(chg_in, self._fresh_user("u-emp")))
        self.assertTrue(chg_res.get("access_token") or chg_res.get("ok") or chg_res.get("message"))

        # Login with new 10-char password succeeds
        login_res2 = asyncio.run(server.login(
            server.LoginIn(email="EMP5D01", password="NewPass10!", org_code="STAGE5D"),
        ))
        self.assertTrue(login_res2.get("access_token") or login_res2.get("token"))

    # -------------------------------------------------------- 2. PENDING LEAVE VISIBILITY & WORKFLOW

    def test_02_regular_leave_pending_visibility_approval_and_balance(self):
        async def _run():
            d1 = _next_workday_iso(2)
            lv = await role_dashboards.submit_workflow_leave(
                role_dashboards.WorkflowLeaveIn(
                    leave_type="casual", from_date=d1, to_date=d1, half_day=False, short_leave=False, reason="Family event",
                ),
                self._fresh_user("u-emp"),
            )
            self.assertEqual(lv["status"], "pending_hod")

            # Duplicate submission on same date rejected
            with self.assertRaises(HTTPException) as dup_ctx:
                await role_dashboards.submit_workflow_leave(
                    role_dashboards.WorkflowLeaveIn(
                        leave_type="casual", from_date=d1, to_date=d1, half_day=False, short_leave=False, reason="Duplicate",
                    ),
                    self._fresh_user("u-emp"),
                )
            self.assertEqual(dup_ctx.exception.status_code, 400)

            # Employee My Leaves returns pending_count=1, is_pending=True, and HOD approver name
            my_lv = await server.my_leaves(self._fresh_user("u-emp"))
            self.assertEqual(my_lv["pending_count"], 1)
            self.assertEqual(len(my_lv["items"]), 1)
            self.assertTrue(my_lv["items"][0]["is_pending"])
            self.assertEqual(my_lv["items"][0]["current_approver_name"], "User HOD5D01")

            # Employee dashboard summary counts workflow pending leave
            dash_emp = await server.dashboard_summary(self._fresh_user("u-emp"))
            self.assertEqual(dash_emp["my_pending"], 1)

            # HOD sees pending leave in /workflow/leaves/pending, /approvals, and dashboard summary
            hod_wf = await role_dashboards.list_pending_workflow_leaves(self._fresh_user("u-hod"))
            hod_ap = await server.approvals(self._fresh_user("u-hod"))
            hod_dash = await server.dashboard_summary(self._fresh_user("u-hod"))
            self.assertEqual(len(hod_wf), 1)
            self.assertEqual(len(hod_ap["leaves"]), 1)
            self.assertEqual(hod_dash["approvals_pending"], 1)

            # Other-department HOD cannot see or decide
            self.assertEqual(len(await role_dashboards.list_pending_workflow_leaves(self._fresh_user("u-hod2"))), 0)
            with self.assertRaises(HTTPException) as c_dept:
                await role_dashboards.decide_workflow_leave(
                    lv["id"], role_dashboards.WorkflowDecisionIn(action="recommend", remarks="Cross dept"), self._fresh_user("u-hod2"),
                )
            self.assertEqual(c_dept.exception.status_code, 403)

            # Other-org Principal cannot see or decide
            self.assertEqual(len(await role_dashboards.list_pending_workflow_leaves(self._fresh_user("u-other-pri"))), 0)
            with self.assertRaises(HTTPException) as c_org:
                await role_dashboards.decide_workflow_leave(
                    lv["id"], role_dashboards.WorkflowDecisionIn(action="approve", remarks="Cross org"), self._fresh_user("u-other-pri"),
                )
            self.assertEqual(c_org.exception.status_code, 404)

            # HOD recommends -> advances to pending_principal
            r_hod = await role_dashboards.decide_workflow_leave(
                lv["id"], role_dashboards.WorkflowDecisionIn(action="recommend", remarks="Recommended"), self._fresh_user("u-hod"),
            )
            self.assertEqual(r_hod["status"], "pending_principal")

            # Principal approves via /approvals delegation -> final approved & balance deducted once (12 -> 11)
            r_pri = await server.decide(
                "leave", lv["id"], server.DecisionIn(action="approve", comment="Approved"), self._fresh_user("u-pri"),
            )
            self.assertEqual(r_pri["status"], "approved")

            # Re-approval blocked (prevents duplicate deduction)
            with self.assertRaises(HTTPException) as c_dup:
                await role_dashboards.decide_workflow_leave(
                    lv["id"], role_dashboards.WorkflowDecisionIn(action="approve", remarks="Again"), self._fresh_user("u-pri"),
                )
            self.assertEqual(c_dup.exception.status_code, 400)

            my_after = await server.my_leaves(self._fresh_user("u-emp"))
            self.assertEqual(my_after["pending_count"], 0)
            self.assertEqual(my_after["balance"]["casual"], 11.0)
            self.assertEqual(my_after["items"][0]["status"], "approved")

        asyncio.run(_run())

    def test_03_cancel_and_reject_pending_workflow_leave(self):
        async def _run():
            d1 = _next_workday_iso(5)
            lv = await role_dashboards.submit_workflow_leave(
                role_dashboards.WorkflowLeaveIn(leave_type="casual", from_date=d1, to_date=d1, reason="Cancel test"),
                self._fresh_user("u-emp"),
            )
            r_can = await server.cancel_request("leave", lv["id"], self._fresh_user("u-emp"))
            self.assertEqual(r_can["status"], "cancelled")
            my1 = await server.my_leaves(self._fresh_user("u-emp"))
            self.assertEqual(my1["pending_count"], 0)
            self.assertEqual(my1["items"][0]["status_label"], "Cancelled")

            # Reject flow preserves balance and stores remarks
            d2 = _next_workday_iso(7)
            lv2 = await role_dashboards.submit_workflow_leave(
                role_dashboards.WorkflowLeaveIn(leave_type="sick", from_date=d2, to_date=d2, reason="Reject test"),
                self._fresh_user("u-emp"),
            )
            r_rej = await role_dashboards.decide_workflow_leave(
                lv2["id"], role_dashboards.WorkflowDecisionIn(action="reject", remarks="Exam duty"), self._fresh_user("u-hod"),
            )
            self.assertEqual(r_rej["status"], "rejected")
            my2 = await server.my_leaves(self._fresh_user("u-emp"))
            rec2 = next(x for x in my2["items"] if x["id"] == lv2["id"])
            self.assertEqual(rec2["status"], "rejected")
            self.assertEqual(rec2["comment"], "Exam duty")
            self.assertEqual(my2["balance"]["sick"], 10.0)

        asyncio.run(_run())

    def test_04_short_leave_validation_overlap_and_self_approval_block(self):
        async def _run():
            d1 = _next_workday_iso(10)
            # End <= start rejected
            with self.assertRaises(HTTPException) as c1:
                await role_dashboards.submit_workflow_leave(
                    role_dashboards.WorkflowLeaveIn(
                        leave_type="casual", from_date=d1, to_date=d1, short_leave=True, start_time="11:00", end_time="10:00", reason="Invalid",
                    ),
                    self._fresh_user("u-emp"),
                )
            self.assertEqual(c1.exception.status_code, 400)

            # Outside working hours (09:00-17:00) rejected
            with self.assertRaises(HTTPException) as c2:
                await role_dashboards.submit_workflow_leave(
                    role_dashboards.WorkflowLeaveIn(
                        leave_type="casual", from_date=d1, to_date=d1, short_leave=True, start_time="16:30", end_time="17:30", reason="After shift",
                    ),
                    self._fresh_user("u-emp"),
                )
            self.assertEqual(c2.exception.status_code, 400)
            self.assertIn("working hours", str(c2.exception.detail).lower())

            # Valid 1-hour short leave accepted
            sl = await role_dashboards.submit_workflow_leave(
                role_dashboards.WorkflowLeaveIn(
                    leave_type="casual", from_date=d1, to_date=d1, short_leave=True, start_time="10:00", end_time="11:00", reason="Bank visit",
                ),
                self._fresh_user("u-emp"),
            )
            self.assertTrue(sl["short_leave"])
            self.assertEqual(sl["short_hours"], 1.0)
            self.assertEqual(sl["status"], "pending_hod")

            # Overlapping short leave rejected
            with self.assertRaises(HTTPException) as c3:
                await role_dashboards.submit_workflow_leave(
                    role_dashboards.WorkflowLeaveIn(
                        leave_type="casual", from_date=d1, to_date=d1, short_leave=True, start_time="10:30", end_time="11:30", reason="Overlap",
                    ),
                    self._fresh_user("u-emp"),
                )
            self.assertEqual(c3.exception.status_code, 400)

            # Non-overlapping short leave on same day accepted
            sl2 = await role_dashboards.submit_workflow_leave(
                role_dashboards.WorkflowLeaveIn(
                    leave_type="casual", from_date=d1, to_date=d1, short_leave=True, start_time="14:00", end_time="15:00", reason="Doctor visit",
                ),
                self._fresh_user("u-emp"),
            )
            self.assertEqual(sl2["short_hours"], 1.0)

            # Self-approval prevented: HOD submits own leave, cannot approve it
            d2 = _next_workday_iso(12)
            hod_lv = await role_dashboards.submit_workflow_leave(
                role_dashboards.WorkflowLeaveIn(leave_type="casual", from_date=d2, to_date=d2, reason="HOD own leave"),
                self._fresh_user("u-hod"),
            )
            with self.assertRaises(HTTPException) as c_self:
                await role_dashboards.decide_workflow_leave(
                    hod_lv["id"], role_dashboards.WorkflowDecisionIn(action="approve", remarks="Self"), self._fresh_user("u-hod"),
                )
            self.assertEqual(c_self.exception.status_code, 403)

        asyncio.run(_run())

    def test_05_stage5e8_short_leave_bucket_holidays_available_balance_and_calendar_sync(self):
        async def _run():
            # 1. Legacy leave_type="short_leave" resolves against casual bucket instead of failing with 0 balance
            d1 = _next_workday_iso(15)
            sl = await role_dashboards.submit_workflow_leave(
                role_dashboards.WorkflowLeaveIn(
                    leave_type="short_leave", from_date=d1, to_date=d1, short_leave=True, start_time="10:00", end_time="12:00", reason="Personal errand",
                ),
                self._fresh_user("u-emp"),
            )
            self.assertEqual(sl["status"], "pending_hod")
            self.assertEqual(sl["days"], 0.25)

            # 2. GET /leaves exposes net available_balance subtracting pending casual/short_leave days
            my_lv = await server.my_leaves(self._fresh_user("u-emp"))
            self.assertEqual(my_lv["balance"]["casual"], 12)
            self.assertEqual(my_lv["pending_days_by_type"]["casual"], 0.25)
            self.assertEqual(my_lv["available_balance"]["casual"], 11.75)

            # 3. Approving short leave deducts casual balance (12 -> 11.75) and does NOT clobber attendance punch
            await role_dashboards.decide_workflow_leave(
                sl["id"], role_dashboards.WorkflowDecisionIn(action="recommend", remarks="OK"), self._fresh_user("u-hod"),
            )
            await role_dashboards.decide_workflow_leave(
                sl["id"], role_dashboards.WorkflowDecisionIn(action="approve", remarks="Approved"), self._fresh_user("u-pri"),
            )
            emp_after = self._fresh_user("u-emp")
            self.assertEqual(emp_after["leave_balance"]["casual"], 11.75)
            oid_emp = emp_after["org_id"]
            att_row = await self.adb.attendance.find_one({"org_id": oid_emp, "user_id": "u-emp", "date": d1})
            self.assertIsNone(att_row)

            # 4. Holiday date matches preview (0 days) and is rejected on submit
            d_hol = _next_workday_iso(20)
            await self.adb.holidays.insert_one({"id": "hol-test", "org_id": oid_emp, "office_ids": [], "date": d_hol, "name": "Founders Day"})
            prev = await server.leave_preview(from_date=d_hol, to_date=d_hol, half_day=False, user=self._fresh_user("u-emp"))
            self.assertEqual(prev["days"], 0)
            with self.assertRaises(HTTPException) as c_hol:
                await role_dashboards.submit_workflow_leave(
                    role_dashboards.WorkflowLeaveIn(leave_type="casual", from_date=d_hol, to_date=d_hol, reason="Holiday test"),
                    self._fresh_user("u-emp"),
                )
            self.assertEqual(c_hol.exception.status_code, 400)

        asyncio.run(_run())


if __name__ == "__main__":
    unittest.main()
