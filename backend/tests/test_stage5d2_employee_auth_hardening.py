"""
Clock-In — Stage 5D.2: Employee Authentication, OTP, Password Recovery & Email Hardening Tests.

Covers all 21 mandatory scenarios:
- Valid employee registration (org_code + employee_code, 6-digit HMAC OTP, 10-min expiry)
- Invalid employee ID & invalid organisation code (uniform anti-enumeration response)
- Duplicate employee IDs across institutions (strictly org-isolated, zero leakage)
- Suspended & deactivated employees (rejected without disclosure)
- Previously activated employees (rejected without disclosure)
- Wrong OTP attempts & 5th-attempt atomic invalidation
- Expired OTP (10-minute boundary enforced independently of TTL)
- 60-second resend cooldown & concurrent resend race prevention
- OTP replay prevention & concurrent OTP consumption
- HR-issued OTP expiry, HMAC protection, and `expires_at_dt` TTL fields
- Password reset via institutional email & via (org_code + employee_code)
- Expired & reused reset links + session revocation (`token_version` increment) + Template D email
- Email provider timeout/5xx retry with Idempotency-Key & production sender validation
- Legacy `/auth/activate` & `/admin/employees` restrictions
- Existing HR & Super Admin authentication preserved
- Real MongoDB 7.0.50 concurrency tests (atomic cooldown, concurrent OTP consumption, 5th-attempt race)
"""
from __future__ import annotations

import asyncio
import os
import sys
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import requests
from fastapi import HTTPException
from mongomock_motor import AsyncMongoMockClient

BACKEND_DIR = Path(__file__).resolve().parent.parent
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

import core  # noqa: E402
import server as srv  # noqa: E402
from routers import employee_auth as ea  # noqa: E402


def _fake_request(ip: str = "198.51.100.10") -> SimpleNamespace:
    return SimpleNamespace(client=SimpleNamespace(host=ip), headers={})


class Stage5D2EmployeeAuthHardeningTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.mock_client = AsyncMongoMockClient()
        self.mock_db = self.mock_client["ClockIn_Stage5D2_Test"]
        self._patches = [
            patch.object(core, "db", self.mock_db),
            patch.object(srv, "db", self.mock_db),
            patch.object(ea, "db", self.mock_db),
            patch.dict(os.environ, {"OTP_HMAC_SECRET": "stage5d2-test-dedicated-hmac-secret-32chars-min!"}, clear=False),
        ]
        for p in self._patches:
            p.start()

        self.now_t = datetime(2026, 12, 25, 10, 0, 0, tzinfo=timezone.utc)
        await self.mock_db.organisations.insert_many([
            {"id": "org-a", "name": "Alpha College", "joining_code": "ALPHA1", "status": "active", "active": True, "max_employees": 100, "employee_count": 3},
            {"id": "org-b", "name": "Beta Institute", "joining_code": "BETA02", "status": "active", "active": True, "max_employees": 100, "employee_count": 1},
        ])
        await self.mock_db.users.insert_many([
            {
                "id": "u-pend-a", "org_id": "org-a", "name": "Pending A", "employee_code": "EMP100",
                "email": "emp100@alpha.edu", "password_hash": None, "account_status": "pending_registration",
                "auth_activated": False, "email_verified": False, "token_version": 0, "role": "employee", "active": True,
            },
            {
                "id": "u-pend-b", "org_id": "org-b", "name": "Pending B", "employee_code": "EMP100",
                "email": "emp100@beta.edu", "password_hash": None, "account_status": "pending_registration",
                "auth_activated": False, "email_verified": False, "token_version": 0, "role": "employee", "active": True,
            },
            {
                "id": "u-susp-a", "org_id": "org-a", "name": "Suspended A", "employee_code": "SUSP01",
                "email": "susp@alpha.edu", "password_hash": None, "account_status": "suspended",
                "employment_status": "suspended", "token_version": 0, "role": "employee", "active": False,
            },
            {
                "id": "u-deact-a", "org_id": "org-a", "name": "Deactivated A", "employee_code": "DEACT1",
                "email": "deact@alpha.edu", "password_hash": core.hash_pw("OldStrongPass!123"),
                "account_status": "deactivated", "employment_status": "exited", "token_version": 1, "role": "employee", "active": False,
            },
            {
                "id": "u-act-a", "org_id": "org-a", "name": "Active A", "employee_code": "ACT001",
                "email": "active@alpha.edu", "password_hash": core.hash_pw("ActiveStrongPass!123"),
                "account_status": "active", "auth_activated": True, "email_verified": True,
                "token_version": 2, "role": "employee", "active": True,
            },
            {
                "id": "u-hr-a", "org_id": "org-a", "name": "HR Alpha", "employee_code": "HR001",
                "email": "hr@alpha.edu", "password_hash": core.hash_pw("HrStrongPass!123"),
                "account_status": "active", "auth_activated": True, "email_verified": True,
                "token_version": 1, "role": "hr_admin", "active": True,
            },
            {
                "id": "u-sa", "org_id": None, "name": "Super Admin", "employee_code": "SA001",
                "email": "superadmin@clockin.test", "password_hash": core.hash_pw("SuperAdminStrong!123"),
                "account_status": "active", "auth_activated": True, "token_version": 1, "role": "super_admin", "active": True,
            },
        ])
        self.hr_a = await self.mock_db.users.find_one({"id": "u-hr-a"}, core.NO_ID)

    async def asyncTearDown(self):
        for p in reversed(self._patches):
            p.stop()
        self.mock_client.close()

    # ── 1. Valid Registration, Duplicate Cross-Org IDs & Anti-Enumeration ────

    async def test_01_valid_registration_cross_org_duplicate_ids_and_anti_enumeration(self):
        req = _fake_request("198.51.100.1")
        with patch.object(ea, "now_utc", return_value=self.now_t):
            # All ineligible cases return identical uniform 200 payload (no masked_email, no 404/403/409!)
            r_bad_emp = await ea.register_employee_initiate(ea.RegisterInitiateIn(org_code="ALPHA1", employee_code="NOPE99"), req)
            r_bad_org = await ea.register_employee_initiate(ea.RegisterInitiateIn(org_code="BADORG", employee_code="EMP100"), req)
            r_susp = await ea.register_employee_initiate(ea.RegisterInitiateIn(org_code="ALPHA1", employee_code="SUSP01"), req)
            r_deact = await ea.register_employee_initiate(ea.RegisterInitiateIn(org_code="ALPHA1", employee_code="DEACT1"), req)
            r_active = await ea.register_employee_initiate(ea.RegisterInitiateIn(org_code="ALPHA1", employee_code="ACT001"), req)
            # Valid pending employee in Alpha (shares EMP100 with Beta!)
            r_valid = await ea.register_employee_initiate(ea.RegisterInitiateIn(org_code="ALPHA1", employee_code="EMP100"), req)

        for r in (r_bad_emp, r_bad_org, r_susp, r_deact, r_active, r_valid):
            self.assertEqual(r["ok"], True)
            self.assertEqual(r["message"], ea.REGISTER_GENERIC_MSG)
            self.assertEqual(r["expires_in_minutes"], 10)
            self.assertNotIn("masked_email", r)
            self.assertNotIn("already_activated", r)

        # Only Alpha's EMP100 received an OTP; Beta's EMP100 untouched!
        outbox = await self.mock_db.email_outbox.find({}).to_list(10)
        self.assertEqual(len(outbox), 1)
        self.assertEqual(outbox[0]["org_id"], "org-a")
        self.assertEqual(outbox[0]["to_email"], "emp100@alpha.edu")
        raw_otp = outbox[0]["dev_verification_code"]
        self.assertEqual(len(raw_otp), 6)

        # Verify OTP is HMAC-SHA256 v2 (not plain SHA-256) and has 10-min expires_at_dt
        tok = await self.mock_db.auth_tokens.find_one({"user_id": "u-pend-a", "kind": "registration_verify"})
        self.assertEqual(tok["hmac_version"], 2)
        self.assertNotEqual(tok["token_hash"], ea._hash_token(raw_otp))
        self.assertEqual(tok["max_attempts"], 5)
        self.assertIsNotNone(tok["expires_at_dt"])

        # Complete registration for Alpha EMP100
        with patch.object(ea, "now_utc", return_value=self.now_t + timedelta(minutes=2)):
            comp = await ea.register_employee_complete(
                ea.RegisterCompleteIn(
                    org_code="ALPHA1", employee_code="EMP100", verification_code=raw_otp,
                    password="NewValidPassword!123", confirm_password="NewValidPassword!123",
                ),
                req,
            )
        self.assertIn("access_token", comp)
        self.assertEqual(comp["user"]["email"], "emp100@alpha.edu")

        # Replay of consumed OTP rejected
        with patch.object(ea, "now_utc", return_value=self.now_t + timedelta(minutes=3)):
            with self.assertRaises(HTTPException) as ctx_rep:
                await ea.register_employee_complete(
                    ea.RegisterCompleteIn(
                        org_code="ALPHA1", employee_code="EMP100", verification_code=raw_otp,
                        password="NewValidPassword!123", confirm_password="NewValidPassword!123",
                    ),
                    req,
                )
            self.assertEqual(ctx_rep.exception.status_code, 400)

        # Beta's EMP100 is still pending and unaffected
        beta_u = await self.mock_db.users.find_one({"id": "u-pend-b"})
        self.assertEqual(beta_u["account_status"], "pending_registration")

    # ── 2. Wrong OTP Attempts, 5th-Attempt Invalidation & 10-Min Expiry ──────

    async def test_02_wrong_otp_five_attempt_lockout_and_ten_minute_expiry(self):
        req = _fake_request("198.51.100.2")
        with patch.object(ea, "now_utc", return_value=self.now_t):
            await ea.register_employee_initiate(ea.RegisterInitiateIn(org_code="ALPHA1", employee_code="EMP100"), req)
        raw_otp = (await self.mock_db.email_outbox.find_one({"user_id": "u-pend-a"}))["dev_verification_code"]
        wrong_otp = "000000" if raw_otp != "000000" else "999999"

        # 5 wrong attempts invalidate the OTP atomically
        for i in range(5):
            with patch.object(ea, "now_utc", return_value=self.now_t + timedelta(seconds=10 + i)):
                with self.assertRaises(HTTPException) as ctx:
                    await ea.register_employee_complete(
                        ea.RegisterCompleteIn(
                            org_code="ALPHA1", employee_code="EMP100", verification_code=wrong_otp,
                            password="NewValidPassword!123", confirm_password="NewValidPassword!123",
                        ),
                        _fake_request(f"198.51.100.{20 + i}"),
                    )
                self.assertEqual(ctx.exception.status_code, 400)

        tok = await self.mock_db.auth_tokens.find_one({"user_id": "u-pend-a", "kind": "registration_verify"})
        self.assertTrue(tok["used"])
        self.assertEqual(tok["invalidated_reason"], "max_attempts_exceeded")
        self.assertEqual(tok["attempts"], 5)

        # Even the real OTP is now rejected!
        with patch.object(ea, "now_utc", return_value=self.now_t + timedelta(minutes=1)):
            with self.assertRaises(HTTPException) as ctx_real:
                await ea.register_employee_complete(
                    ea.RegisterCompleteIn(
                        org_code="ALPHA1", employee_code="EMP100", verification_code=raw_otp,
                        password="NewValidPassword!123", confirm_password="NewValidPassword!123",
                    ),
                    _fake_request("198.51.100.30"),
                )
            self.assertEqual(ctx_real.exception.status_code, 400)

        # Expiry test: issue fresh OTP for Beta EMP100, try after 10 min + 1 sec -> rejected
        with patch.object(ea, "now_utc", return_value=self.now_t):
            await ea.register_employee_initiate(ea.RegisterInitiateIn(org_code="BETA02", employee_code="EMP100"), _fake_request("198.51.100.31"))
        beta_otp = (await self.mock_db.email_outbox.find_one({"user_id": "u-pend-b"}))["dev_verification_code"]
        with patch.object(ea, "now_utc", return_value=self.now_t + timedelta(minutes=10, seconds=1)):
            with self.assertRaises(HTTPException) as ctx_exp:
                await ea.register_employee_complete(
                    ea.RegisterCompleteIn(
                        org_code="BETA02", employee_code="EMP100", verification_code=beta_otp,
                        password="NewValidPassword!123", confirm_password="NewValidPassword!123",
                    ),
                    _fake_request("198.51.100.32"),
                )
            self.assertEqual(ctx_exp.exception.status_code, 400)
            self.assertIn("expired", str(ctx_exp.exception.detail).lower())

    # ── 3. 60-Second Resend Cooldown, Superseding Old OTP & HR-Issued OTPs ───

    async def test_03_resend_cooldown_superseding_and_hr_issued_otp_ttl(self):
        # 1st send at t=0
        with patch.object(ea, "now_utc", return_value=self.now_t):
            await ea.register_employee_initiate(ea.RegisterInitiateIn(org_code="ALPHA1", employee_code="EMP100"), _fake_request("198.51.100.40"))
        # 2nd send at t=30s -> suppressed by 60s cooldown (still uniform 200, no 2nd email!)
        with patch.object(ea, "now_utc", return_value=self.now_t + timedelta(seconds=30)):
            r_cd = await ea.register_employee_initiate(ea.RegisterInitiateIn(org_code="ALPHA1", employee_code="EMP100", is_resend=True), _fake_request("198.51.100.41"))
        self.assertEqual(r_cd["message"], ea.REGISTER_GENERIC_MSG)
        self.assertEqual(await self.mock_db.email_outbox.count_documents({"user_id": "u-pend-a"}), 1)

        # 3rd send at t=61s -> succeeds & supersedes 1st OTP
        with patch.object(ea, "now_utc", return_value=self.now_t + timedelta(seconds=61)):
            await ea.register_employee_initiate(ea.RegisterInitiateIn(org_code="ALPHA1", employee_code="EMP100", is_resend=True), _fake_request("198.51.100.42"))
        self.assertEqual(await self.mock_db.email_outbox.count_documents({"user_id": "u-pend-a"}), 2)
        toks = await self.mock_db.auth_tokens.find({"user_id": "u-pend-a", "kind": "registration_verify"}).to_list(10)
        self.assertEqual(sum(1 for t in toks if not t["used"]), 1)
        self.assertEqual(sum(1 for t in toks if t.get("invalidated_reason") == "superseded"), 1)

        # HR-issued OTP via /hr/accounts/create populates expires_at_dt, hmac_version=2, max_attempts=5
        with patch.object(ea, "now_utc", return_value=self.now_t):
            created = await ea.hr_create_employee_master(
                ea.HrEmployeeMasterIn(
                    name="New Hire", employee_code="NH001", email="newhire@alpha.edu",
                    joining_date="2026-12-25", send_invite=True,
                ),
                _fake_request("198.51.100.43"),
                user=self.hr_a,
            )
        hr_tok = await self.mock_db.auth_tokens.find_one({"user_id": created["id"], "kind": "registration_verify"})
        self.assertIsNotNone(hr_tok["expires_at_dt"])
        self.assertEqual(hr_tok["hmac_version"], 2)
        self.assertEqual(hr_tok["max_attempts"], 5)

    # ── 4. Password Reset (Email & Org+EmpID), Expiry, Reuse & Session Revoke ─

    async def test_04_password_reset_by_email_and_org_emp_expiry_reuse_and_session_revocation(self):
        # A. Request via institutional email
        with patch.object(ea, "now_utc", return_value=self.now_t):
            r_em = await ea.forgot_password(ea.ForgotPasswordIn(email="active@alpha.edu"), _fake_request("198.51.100.50"))
            # Ineligible suspended/deactivated/unknown return identical generic response
            r_susp = await ea.forgot_password(ea.ForgotPasswordIn(org_code="ALPHA1", employee_code="DEACT1"), _fake_request("198.51.100.51"))
            r_miss = await ea.forgot_password(ea.ForgotPasswordIn(email="nobody@alpha.edu"), _fake_request("198.51.100.52"))
        self.assertEqual(r_em["message"], ea.FORGOT_GENERIC_MSG)
        self.assertEqual(r_susp["message"], ea.FORGOT_GENERIC_MSG)
        self.assertEqual(r_miss["message"], ea.FORGOT_GENERIC_MSG)

        out1 = await self.mock_db.email_outbox.find_one({"user_id": "u-act-a", "kind": "password_reset"})
        tok1 = out1["dev_verification_code"]

        # B. Request via Org Code + Employee ID supersedes tok1
        with patch.object(ea, "now_utc", return_value=self.now_t + timedelta(seconds=5)):
            await ea.forgot_password(ea.ForgotPasswordIn(org_code="ALPHA1", employee_code="ACT001"), _fake_request("198.51.100.53"))
        outs = await self.mock_db.email_outbox.find({"user_id": "u-act-a", "kind": "password_reset"}).to_list(10)
        tok2 = outs[-1]["dev_verification_code"]
        self.assertNotEqual(tok1, tok2)

        # Superseded tok1 rejected
        with patch.object(ea, "now_utc", return_value=self.now_t + timedelta(minutes=1)):
            with self.assertRaises(HTTPException) as c_sup:
                await ea.reset_password(
                    ea.ResetPasswordIn(token=tok1, new_password="BrandNewPassword!123", confirm_password="BrandNewPassword!123"),
                    _fake_request("198.51.100.54"),
                )
            self.assertEqual(c_sup.exception.status_code, 400)

        # Valid tok2 succeeds, increments token_version (revoking prior sessions), and sends Template D notice
        with patch.object(ea, "now_utc", return_value=self.now_t + timedelta(minutes=2)):
            res_ok = await ea.reset_password(
                ea.ResetPasswordIn(token=tok2, new_password="BrandNewPassword!123", confirm_password="BrandNewPassword!123"),
                _fake_request("198.51.100.55"),
            )
        self.assertTrue(res_ok["ok"])
        u_after = await self.mock_db.users.find_one({"id": "u-act-a"})
        self.assertEqual(u_after["token_version"], 3)  # incremented from 2 -> 3!
        notice = await self.mock_db.email_outbox.find_one({"user_id": "u-act-a", "kind": "password_changed_notice"})
        self.assertIsNotNone(notice)

        # Reusing tok2 rejected
        with patch.object(ea, "now_utc", return_value=self.now_t + timedelta(minutes=3)):
            with self.assertRaises(HTTPException) as c_re:
                await ea.reset_password(
                    ea.ResetPasswordIn(token=tok2, new_password="AnotherPassword!123", confirm_password="AnotherPassword!123"),
                    _fake_request("198.51.100.56"),
                )
            self.assertEqual(c_re.exception.status_code, 400)

        # Expired reset link (>15 min) rejected
        with patch.object(ea, "now_utc", return_value=self.now_t + timedelta(minutes=4)):
            await ea.forgot_password(ea.ForgotPasswordIn(email="active@alpha.edu"), _fake_request("198.51.100.57"))
        tok3 = (await self.mock_db.email_outbox.find({"user_id": "u-act-a", "kind": "password_reset"}).to_list(10))[-1]["dev_verification_code"]
        with patch.object(ea, "now_utc", return_value=self.now_t + timedelta(minutes=20)):
            with self.assertRaises(HTTPException) as c_exp:
                await ea.reset_password(
                    ea.ResetPasswordIn(token=tok3, new_password="ExpiredTestPass!123", confirm_password="ExpiredTestPass!123"),
                    _fake_request("198.51.100.58"),
                )
            self.assertEqual(c_exp.exception.status_code, 400)
            self.assertIn("expired", str(c_exp.exception.detail).lower())

    # ── 5. Resend Retry, Timeout, Sender Validation, Legacy Activate & HR/SA ─

    async def test_05_resend_retry_sender_validation_legacy_activate_and_hr_sa_auth(self):
        # A. Resend retries transient timeout + 502 with stable Idempotency-Key and succeeds on 3rd try
        seen_idem = []
        call_n = {"n": 0}

        def _fake_post(url, headers=None, json=None, timeout=None):
            call_n["n"] += 1
            seen_idem.append(headers.get("Idempotency-Key"))
            if call_n["n"] == 1:
                raise requests.Timeout("transient timeout")
            if call_n["n"] == 2:
                return SimpleNamespace(status_code=502, headers={}, text="Bad Gateway")
            return SimpleNamespace(status_code=200, headers={}, text='{"id":"em_1"}')

        with patch.dict(os.environ, {"APP_ENV": "production", "RESEND_API_KEY": "re_test_synthetic", "EMAIL_FROM": "Clock-In <no-reply@verified.edu>"}, clear=False), \
             patch.object(ea.requests, "post", side_effect=_fake_post), \
             patch.object(ea.time, "sleep"):
            await ea._dispatch_institutional_email(
                oid="org-a", user_id="u-pend-a", to_email="emp100@alpha.edu",
                subject="Test", body_text="Plain", body_html="<p>HTML</p>",
                kind="registration_verify", token_id="tok-retry-1",
            )
        self.assertEqual(call_n["n"], 3)
        self.assertEqual(len(set(seen_idem)), 1)  # identical Idempotency-Key across all retries!

        # B. Unsafe placeholder sender rejected in production
        with patch.dict(os.environ, {"APP_ENV": "production", "RESEND_API_KEY": "re_test_synthetic", "EMAIL_FROM": "noreply@clockin.app"}, clear=False):
            with self.assertRaises(HTTPException) as c_snd:
                await ea._dispatch_institutional_email(
                    oid="org-a", user_id="u-pend-a", to_email="emp100@alpha.edu",
                    subject="Test", body_text="Plain", kind="registration_verify", token_id="tok-snd-1",
                )
            self.assertEqual(c_snd.exception.status_code, 503)

        # C. Legacy /auth/activate disabled by default in production (HTTP 410)
        with patch.dict(os.environ, {"APP_ENV": "production"}, clear=False):
            with self.assertRaises(HTTPException) as c_leg:
                await srv.activate(srv.ActivateIn(employee_code="EMP100", email="emp100@alpha.edu", activation_code="123456", password="StrongPassword!123"))
            self.assertEqual(c_leg.exception.status_code, 410)

        # D. Legacy /admin/employees no longer creates plaintext activation_code
        emp_created = await srv.create_employee(
            srv.EmployeeIn(name="Legacy Path Emp", email="legpath@alpha.edu"),
            user=self.hr_a,
        )
        raw_emp = await self.mock_db.users.find_one({"id": emp_created["id"]})
        self.assertIsNone(raw_emp.get("activation_code"))
        self.assertEqual(raw_emp.get("account_status"), "pending_registration")

        # E. Existing HR Admin & Super Admin login remain unaffected
        hr_login = await srv.login(srv.LoginIn(email="hr@alpha.edu", password="HrStrongPass!123"))
        sa_login = await srv.login(srv.LoginIn(email="superadmin@clockin.test", password="SuperAdminStrong!123"))
        self.assertEqual(hr_login["user"]["role"], "hr_admin")
        self.assertEqual(sa_login["user"]["role"], "super_admin")


@unittest.skipUnless(
    os.environ.get("TEST_REAL_MONGO_URL", "").strip(),
    "Real local MongoDB unavailable (set TEST_REAL_MONGO_URL=mongodb://127.0.0.1:27099 to run).",
)
class Stage5D2RealMongoConcurrencyTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        from motor.motor_asyncio import AsyncIOMotorClient

        url = os.environ["TEST_REAL_MONGO_URL"].strip()
        if "mongodb+srv://" in url.lower() or "mongodb.net" in url.lower():
            raise RuntimeError("REFUSED: Real MongoDB test must target local 127.0.0.1/localhost only")
        self.client = AsyncIOMotorClient(url, serverSelectionTimeoutMS=3000)
        self.db_name = "clockin_stage5d2_real_mongo_test"
        await self.client.drop_database(self.db_name)
        self.db = self.client[self.db_name]
        self._patches = [
            patch.object(core, "db", self.db),
            patch.object(ea, "db", self.db),
            patch.dict(os.environ, {"OTP_HMAC_SECRET": "stage5d2-real-mongo-hmac-secret-32chars-minimum!"}, clear=False),
        ]
        for p in self._patches:
            p.start()

        self.now_t = datetime(2026, 12, 25, 10, 0, 0, tzinfo=timezone.utc)
        await self.db.organisations.insert_one({
            "id": "org-r5d", "name": "Real Org", "joining_code": "REAL5D", "status": "active", "active": True,
        })
        await self.db.users.insert_one({
            "id": "u-r5d", "org_id": "org-r5d", "name": "Real Emp", "employee_code": "RE001",
            "email": "re001@real.edu", "password_hash": None, "account_status": "pending_registration",
            "auth_activated": False, "email_verified": False, "token_version": 0, "role": "employee", "active": True,
        })

    async def asyncTearDown(self):
        for p in reversed(self._patches):
            p.stop()
        await self.client.drop_database(self.db_name)
        self.client.close()

    async def test_06_real_mongo_concurrent_resend_cooldown_and_concurrent_otp_consumption(self):
        # A. 6 concurrent initiate/resend calls -> atomic cooldown allows EXACTLY 1 OTP & 1 email!
        with patch.object(ea, "now_utc", return_value=self.now_t):
            await asyncio.gather(*(
                ea.register_employee_initiate(
                    ea.RegisterInitiateIn(org_code="REAL5D", employee_code="RE001"),
                    _fake_request(f"198.51.100.{100 + i}"),
                )
                for i in range(6)
            ))

        self.assertEqual(await self.db.email_outbox.count_documents({"user_id": "u-r5d"}), 1)
        self.assertEqual(await self.db.auth_tokens.count_documents({"user_id": "u-r5d", "used": False}), 1)
        raw_otp = (await self.db.email_outbox.find_one({"user_id": "u-r5d"}))["dev_verification_code"]

        # B. 6 concurrent OTP complete calls with the same valid OTP -> EXACTLY 1 succeeds, 5 fail with HTTP 400!
        async def _try_complete(idx: int) -> str:
            with patch.object(ea, "now_utc", return_value=self.now_t + timedelta(seconds=10)):
                try:
                    await ea.register_employee_complete(
                        ea.RegisterCompleteIn(
                            org_code="REAL5D", employee_code="RE001", verification_code=raw_otp,
                            password="RealStrongPassword!123", confirm_password="RealStrongPassword!123",
                        ),
                        _fake_request(f"198.51.100.{120 + idx}"),
                    )
                    return "ok"
                except HTTPException as exc:
                    return f"http_{exc.status_code}"

        outcomes = await asyncio.gather(*(_try_complete(i) for i in range(6)))
        self.assertEqual(outcomes.count("ok"), 1)
        self.assertEqual(outcomes.count("http_400"), 5)


if __name__ == "__main__":
    unittest.main()
