"""
Clock-In — Stage 5D.5C.2 Staging Email Isolation Regression Tests (Mocked Delivery Only).

Verifies STAGING_EMAIL_RESTRICTION_ENABLED + AUTH_EMAIL_ALLOWLIST across:
- Startup fail-closed guard (missing, empty, malformed, wildcard allowlist)
- Approved vs unapproved recipients
- Multi-recipient injection rejection
- HR employee invitation restriction
- Password recovery & password-changed notice restriction
- SMTP fallback restriction (zero bypass)
- Production-mode preservation when staging restriction is disabled
"""
from __future__ import annotations

import os
import smtplib
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import requests
from fastapi import HTTPException
from mongomock_motor import AsyncMongoMockClient

BACKEND_DIR = Path(__file__).resolve().parents[1]
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

import core  # noqa: E402
import server  # noqa: E402
from routers import employee_auth as ea  # noqa: E402


def _fake_request(ip: str = "198.51.100.88"):
    return SimpleNamespace(client=SimpleNamespace(host=ip), headers={})


class Stage5D5C2StagingEmailIsolationTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.mock_client = AsyncMongoMockClient()
        self.db = self.mock_client["clockin_stage5d5c2_staging_iso"]
        self._patches = [
            patch.object(core, "db", self.db),
            patch.object(server, "db", self.db),
            patch.object(ea, "db", self.db),
            patch.dict(
                os.environ,
                {
                    "APP_ENV": "production",
                    "EMAIL_PROVIDER": "resend",
                    "RESEND_API_KEY": "re_synthetic_mock_key_never_sent",
                    "EMAIL_FROM": "Clock-In <noreply@mail.example.com>",
                    "OTP_HMAC_SECRET": "stage5d5c2-staging-isolation-hmac-secret-32bytes!",
                    "STAGING_EMAIL_RESTRICTION_ENABLED": "true",
                    "AUTH_EMAIL_ALLOWLIST": "owner.test@example.com",
                },
                clear=False,
            ),
        ]
        for p in self._patches:
            p.start()

        now_iso = core.now_utc().isoformat()
        await self.db.organisations.insert_one({
            "id": "org-stg",
            "name": "Staging Academy",
            "code": "STAGE5D",
            "joining_code": "STAGE5D",
            "slug": "stage5d",
            "status": "active",
            "active": True,
            "max_employees": 50,
            "employee_count": 3,
            "created_at": now_iso,
        })
        await self.db.users.insert_many([
            {
                "id": "u-approved",
                "org_id": "org-stg",
                "name": "Approved User",
                "employee_code": "EMP01",
                "email": "owner.test@example.com",
                "password_hash": core.hash_pw("ApprovedPass123!"),
                "account_status": "active",
                "auth_activated": True,
                "email_verified": True,
                "token_version": 1,
                "role": "employee",
                "roles": ["employee"],
                "department": "QA",
                "designation": "Tester",
                "office_id": "",
                "employment_status": "active",
                "active": True,
                "created_at": now_iso,
            },
            {
                "id": "u-unapproved",
                "org_id": "org-stg",
                "name": "Unapproved User",
                "employee_code": "EMP02",
                "email": "outside.user@example.org",
                "password_hash": core.hash_pw("OutsidePass123!"),
                "account_status": "active",
                "auth_activated": True,
                "email_verified": True,
                "token_version": 1,
                "role": "employee",
                "roles": ["employee"],
                "department": "QA",
                "designation": "Tester",
                "office_id": "",
                "employment_status": "active",
                "active": True,
                "created_at": now_iso,
            },
            {
                "id": "u-hr-stg",
                "org_id": "org-stg",
                "name": "Staging HR",
                "employee_code": "HR01",
                "email": "hr.staging@example.com",
                "password_hash": core.hash_pw("HrStagingPass123!"),
                "account_status": "active",
                "auth_activated": True,
                "email_verified": True,
                "token_version": 1,
                "role": "hr_admin",
                "roles": ["hr_admin", "employee"],
                "department": "HR",
                "designation": "HR Admin",
                "office_id": "",
                "employment_status": "active",
                "active": True,
                "created_at": now_iso,
            },
        ])

    async def asyncTearDown(self):
        for p in reversed(self._patches):
            p.stop()

    async def test_01_approved_recipient_accepted_and_unapproved_blocked(self):
        mock_post = MagicMock(return_value=SimpleNamespace(status_code=200, headers={}))
        with patch.object(requests, "post", mock_post):
            # Approved recipient succeeds
            await ea._dispatch_institutional_email(
                oid="org-stg",
                user_id="u-approved",
                to_email="owner.test@example.com",
                subject="Test",
                body_text="Hello",
                kind="registration_verify",
                token_id="t-1",
            )
            self.assertEqual(mock_post.call_count, 1)

            # Unapproved recipient blocked BEFORE Resend is called
            with self.assertRaises(HTTPException) as ctx:
                await ea._dispatch_institutional_email(
                    oid="org-stg",
                    user_id="u-unapproved",
                    to_email="outside.user@example.org",
                    subject="Test",
                    body_text="Hello",
                    kind="registration_verify",
                    token_id="t-2",
                )
            self.assertEqual(ctx.exception.status_code, 403)
            self.assertEqual(mock_post.call_count, 1, "Provider must NOT be called for unapproved recipient")

    async def test_02_missing_empty_malformed_wildcard_allowlist_fail_closed_at_startup_and_dispatch(self):
        mock_post = MagicMock(return_value=SimpleNamespace(status_code=200, headers={}))
        for bad_val in ("", "   ", "*@example.com", "not-an-email", "Name <owner.test@example.com>"):
            with patch.dict(os.environ, {"AUTH_EMAIL_ALLOWLIST": bad_val}, clear=False):
                with self.assertRaises(RuntimeError):
                    ea.validate_staging_email_restriction_config()
                with patch.object(requests, "post", mock_post):
                    with self.assertRaises(HTTPException) as ctx:
                        await ea._dispatch_institutional_email(
                            oid="org-stg",
                            user_id="u-approved",
                            to_email="owner.test@example.com",
                            subject="Test",
                            body_text="Hello",
                            kind="registration_verify",
                            token_id="t-bad",
                        )
                    self.assertEqual(ctx.exception.status_code, 503)
        self.assertEqual(mock_post.call_count, 0)

        # Missing env var entirely
        with patch.dict(os.environ, {}, clear=False):
            os.environ.pop("AUTH_EMAIL_ALLOWLIST", None)
            with self.assertRaises(RuntimeError):
                ea.validate_staging_email_restriction_config()

        # Valid config passes startup validation cleanly
        ea.validate_staging_email_restriction_config()

    async def test_03_multiple_unintended_recipients_blocked(self):
        mock_post = MagicMock(return_value=SimpleNamespace(status_code=200, headers={}))
        with patch.object(requests, "post", mock_post):
            for injected in (
                "owner.test@example.com, attacker@example.org",
                "owner.test@example.com;attacker@example.org",
            ):
                with self.assertRaises(HTTPException) as ctx:
                    await ea._dispatch_institutional_email(
                        oid="org-stg",
                        user_id="u-approved",
                        to_email=injected,
                        subject="Test",
                        body_text="Hello",
                        kind="registration_verify",
                        token_id="t-multi",
                    )
                self.assertEqual(ctx.exception.status_code, 403)
        self.assertEqual(mock_post.call_count, 0)

    async def test_04_hr_created_unapproved_employee_and_password_recovery_restricted(self):
        mock_post = MagicMock(return_value=SimpleNamespace(status_code=200, headers={}))
        hr_user = await self.db.users.find_one({"id": "u-hr-stg"})

        with patch.object(requests, "post", mock_post):
            # HR creates unapproved employee with send_invite=True -> invite dispatch blocked (403), 0 emails sent
            with self.assertRaises(HTTPException) as ctx:
                await ea.hr_create_employee_master(
                    ea.HrEmployeeMasterIn(
                        name="New Unapproved",
                        employee_code="EMP99",
                        email="blocked.new@example.org",
                        joining_date="2026-12-01",
                        send_invite=True,
                    ),
                    _fake_request("198.51.100.89"),
                    hr_user,
                )
            self.assertEqual(ctx.exception.status_code, 403)
            self.assertEqual(mock_post.call_count, 0)

            # Password recovery for unapproved employee returns uniform 200 but sends 0 emails
            res_unapp = await ea.forgot_password(
                ea.ForgotPasswordIn(email="outside.user@example.org"),
                _fake_request("198.51.100.90"),
            )
            self.assertTrue(res_unapp["ok"])
            self.assertEqual(mock_post.call_count, 0)

            # Password recovery for approved employee succeeds (1 email sent)
            res_app = await ea.forgot_password(
                ea.ForgotPasswordIn(email="owner.test@example.com"),
                _fake_request("198.51.100.91"),
            )
            self.assertTrue(res_app["ok"])
            self.assertEqual(mock_post.call_count, 1)

    async def test_05_smtp_fallback_blocked_and_production_mode_preserved(self):
        mock_smtp = MagicMock()
        mock_post = MagicMock(return_value=SimpleNamespace(status_code=200, headers={}))

        # SMTP fallback cannot bypass staging restriction
        with patch.dict(
            os.environ,
            {"EMAIL_PROVIDER": "smtp", "SMTP_HOST": "smtp.example.com", "SMTP_PORT": "587"},
            clear=False,
        ):
            with patch.object(smtplib, "SMTP", mock_smtp):
                with self.assertRaises(HTTPException) as ctx:
                    await ea._dispatch_institutional_email(
                        oid="org-stg",
                        user_id="u-unapproved",
                        to_email="outside.user@example.org",
                        subject="Test",
                        body_text="Hello",
                        kind="registration_verify",
                        token_id="t-smtp",
                    )
                self.assertEqual(ctx.exception.status_code, 403)
                self.assertEqual(mock_smtp.call_count, 0)

        # Production mode (STAGING_EMAIL_RESTRICTION_ENABLED=false, APP_ENV=production) preserves normal dispatch
        with patch.dict(
            os.environ,
            {"STAGING_EMAIL_RESTRICTION_ENABLED": "false", "APP_ENV": "production", "EMAIL_PROVIDER": "resend"},
            clear=False,
        ):
            os.environ.pop("AUTH_EMAIL_ALLOWLIST", None)
            ea.validate_staging_email_restriction_config()  # Must not fail in production
            with patch.object(requests, "post", mock_post):
                await ea._dispatch_institutional_email(
                    oid="org-stg",
                    user_id="u-unapproved",
                    to_email="outside.user@example.org",
                    subject="Prod Test",
                    body_text="Hello",
                    kind="registration_verify",
                    token_id="t-prod",
                )
                self.assertEqual(mock_post.call_count, 1)


if __name__ == "__main__":
    unittest.main()
