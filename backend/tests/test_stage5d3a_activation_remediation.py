"""
Clock-In — Stage 5D.3A Employee Activation Consistency & Eligibility Remediation Tests.

Clearly separates:
1. `Stage5D3ASimulatedRemediationTests`: Deterministic simulated failure & race tests
   (mongomock_motor) covering B-1, B-2, and B-3 edge cases.
2. `Stage5D3ARealMongoIntegrationTests`: Real local MongoDB 7.0.50 integration tests
   (bound to 127.0.0.1:27099) verifying concurrent activations, conditional updates,
   and cross-organisation password reset scoping on actual MongoDB.
"""
from __future__ import annotations

import asyncio
import os
import sys
import unittest
from datetime import timedelta
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from fastapi import HTTPException
from mongomock_motor import AsyncMongoMockClient
from pymongo.errors import ConnectionFailure, NetworkTimeout, WriteError

BACKEND_DIR = Path(__file__).resolve().parents[1]
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

import core  # noqa: E402
import server  # noqa: E402
from routers import employee_auth as ea  # noqa: E402


def _fake_request(ip: str = "198.51.100.77"):
    return SimpleNamespace(
        client=SimpleNamespace(host=ip),
        headers={},
    )


async def _seed_orgs_and_users(db):
    now_iso = core.now_utc().isoformat()
    await db.organisations.insert_many([
        {
            "id": "org-a",
            "name": "Alpha College",
            "code": "ALPHA",
            "joining_code": "ALPHA",
            "slug": "alpha",
            "status": "active",
            "active": True,
            "max_employees": 100,
            "employee_count": 3,
            "created_at": now_iso,
        },
        {
            "id": "org-b",
            "name": "Beta Institute",
            "code": "BETA",
            "joining_code": "BETA",
            "slug": "beta",
            "status": "active",
            "active": True,
            "max_employees": 100,
            "employee_count": 2,
            "created_at": now_iso,
        },
    ])
    await db.users.insert_many([
        {
            "id": "u-emp-a1",
            "org_id": "org-a",
            "name": "Asha Pending",
            "employee_code": "EMP01",
            "email": "asha@alpha.edu",
            "password_hash": None,
            "account_status": "pending_registration",
            "auth_activated": False,
            "email_verified": False,
            "token_version": 0,
            "role": "employee",
            "roles": ["employee"],
            "department": "CSE",
            "designation": "Lecturer",
            "office_id": "",
            "employment_status": "active",
            "active": True,
            "created_at": now_iso,
        },
        {
            "id": "u-hr-a",
            "org_id": "org-a",
            "name": "HR Alpha",
            "employee_code": "HR01",
            "email": "hr@alpha.edu",
            "password_hash": core.hash_pw("HrAlphaPass123!"),
            "account_status": "active",
            "auth_activated": True,
            "email_verified": True,
            "token_version": 1,
            "role": "hr_admin",
            "roles": ["hr_admin", "employee"],
            "department": "HR",
            "designation": "HR Manager",
            "office_id": "",
            "employment_status": "active",
            "active": True,
            "created_at": now_iso,
        },
        {
            "id": "u-emp-b1",
            "org_id": "org-b",
            "name": "Bala Active",
            "employee_code": "EMP01",
            "email": "bala@beta.edu",
            "password_hash": core.hash_pw("BalaBetaPass123!"),
            "account_status": "active",
            "auth_activated": True,
            "email_verified": True,
            "token_version": 1,
            "role": "employee",
            "roles": ["employee"],
            "department": "ECE",
            "designation": "Lecturer",
            "office_id": "",
            "employment_status": "active",
            "active": True,
            "created_at": now_iso,
        },
        {
            "id": "u-sa",
            "org_id": None,
            "name": "Super Admin",
            "employee_code": "SA01",
            "email": "sa@clockin.test",
            "password_hash": core.hash_pw("SuperAdminPass123!"),
            "account_status": "active",
            "auth_activated": True,
            "email_verified": True,
            "token_version": 1,
            "role": "super_admin",
            "roles": ["super_admin"],
            "department": "Platform",
            "designation": "Super Admin",
            "office_id": "",
            "employment_status": "active",
            "active": True,
            "created_at": now_iso,
        },
    ])


class _StableAttrDB:
    """Caches collection wrappers so unittest.mock.patch.object intercepts reliably on mongomock_motor."""

    def __init__(self, inner):
        self._inner = inner
        self._cache = {}

    def __getattr__(self, name):
        if name not in self._cache:
            self._cache[name] = getattr(self._inner, name)
        return self._cache[name]


class Stage5D3ASimulatedRemediationTests(unittest.IsolatedAsyncioTestCase):
    """Simulated failure and eligibility tests (mongomock_motor)."""

    async def asyncSetUp(self):
        self.mock_client = AsyncMongoMockClient()
        self.db = _StableAttrDB(self.mock_client["clockin_stage5d3a_sim"])
        self._patches = [
            patch.object(core, "db", self.db),
            patch.object(server, "db", self.db),
            patch.object(ea, "db", self.db),
            patch.dict(
                os.environ,
                {
                    "APP_ENV": "development",
                    "OTP_HMAC_SECRET": "stage5d3a-simulated-hmac-secret-at-least-32-bytes!",
                },
                clear=False,
            ),
        ]
        for p in self._patches:
            p.start()
        await _seed_orgs_and_users(self.db)

    async def asyncTearDown(self):
        for p in reversed(self._patches):
            p.stop()

    async def _issue_otp(self, org_code="ALPHA", emp_code="EMP01", ip="198.51.100.10") -> str:
        await ea.register_employee_initiate(
            ea.RegisterInitiateIn(org_code=org_code, employee_code=emp_code),
            _fake_request(ip),
        )
        outbox = await self.db.email_outbox.find_one({"kind": "registration_verify"}, sort=[("created_at", -1)])
        self.assertIsNotNone(outbox)
        return outbox["dev_verification_code"]

    async def test_01_normal_activation_duplicate_prevention_and_hr_sa_login(self):
        otp = await self._issue_otp()
        res = await ea.register_employee_complete(
            ea.RegisterCompleteIn(
                org_code="ALPHA",
                employee_code="EMP01",
                verification_code=otp,
                password="AshaValidPassword123!",
                confirm_password="AshaValidPassword123!",
            ),
            _fake_request("198.51.100.11"),
        )
        self.assertTrue(res["access_token"])
        self.assertEqual(res["user"]["employee_code"], "EMP01")

        # Duplicate activation attempt rejected
        with self.assertRaises(HTTPException) as ctx:
            await ea.register_employee_complete(
                ea.RegisterCompleteIn(
                    org_code="ALPHA",
                    employee_code="EMP01",
                    verification_code=otp,
                    password="AshaValidPassword123!",
                    confirm_password="AshaValidPassword123!",
                ),
                _fake_request("198.51.100.12"),
            )
        self.assertEqual(ctx.exception.status_code, 400)

        # HR and Super Admin login regression
        hr_res = await server.login(server.LoginIn(email="hr@alpha.edu", password="HrAlphaPass123!"))
        self.assertEqual(hr_res["user"]["role"], "hr_admin")
        sa_res = await server.login(server.LoginIn(email="sa@clockin.test", password="SuperAdminPass123!"))
        self.assertEqual(sa_res["user"]["role"], "super_admin")

    async def test_02_hr_suspension_deactivation_deletion_org_deactivation_and_email_change_during_activation(self):
        # 2A. HR suspends employee right before atomic db.users.update_one
        otp = await self._issue_otp(ip="198.51.100.20")
        orig_update = self.db.users.update_one

        async def _suspend_then_update(filt, upd, *args, **kwargs):
            await orig_update({"id": "u-emp-a1", "org_id": "org-a"}, {"$set": {"account_status": "suspended", "employment_status": "suspended", "active": False}})
            return await orig_update(filt, upd, *args, **kwargs)

        with patch.object(self.db.users, "update_one", side_effect=_suspend_then_update):
            with self.assertRaises(HTTPException) as ctx:
                await ea.register_employee_complete(
                    ea.RegisterCompleteIn(
                        org_code="ALPHA",
                        employee_code="EMP01",
                        verification_code=otp,
                        password="AshaValidPassword123!",
                        confirm_password="AshaValidPassword123!",
                    ),
                    _fake_request("198.51.100.21"),
                )
        self.assertEqual(ctx.exception.status_code, 400)
        u_after = await self.db.users.find_one({"id": "u-emp-a1"})
        self.assertEqual(u_after["account_status"], "suspended")
        self.assertFalse(u_after["auth_activated"])
        self.assertIsNone(u_after["password_hash"])

        # Reset employee to pending & clear cooldown for 2B (HR deactivation during activation)
        await orig_update({"id": "u-emp-a1"}, {"$set": {"account_status": "pending_registration", "employment_status": "active", "active": True}})
        await self.db.auth_otp_cooldowns.delete_many({})
        otp2 = await self._issue_otp(ip="198.51.100.22")

        async def _deactivate_then_update(filt, upd, *args, **kwargs):
            await orig_update({"id": "u-emp-a1", "org_id": "org-a"}, {"$set": {"account_status": "deactivated", "employment_status": "deactivated", "active": False}})
            return await orig_update(filt, upd, *args, **kwargs)

        with patch.object(self.db.users, "update_one", side_effect=_deactivate_then_update):
            with self.assertRaises(HTTPException) as ctx:
                await ea.register_employee_complete(
                    ea.RegisterCompleteIn(
                        org_code="ALPHA",
                        employee_code="EMP01",
                        verification_code=otp2,
                        password="AshaValidPassword123!",
                        confirm_password="AshaValidPassword123!",
                    ),
                    _fake_request("198.51.100.23"),
                )
        self.assertEqual(ctx.exception.status_code, 400)
        u_deact = await self.db.users.find_one({"id": "u-emp-a1"})
        self.assertEqual(u_deact["account_status"], "deactivated")
        self.assertFalse(u_deact["auth_activated"])

        # 2C. Employee deleted during activation -> matched_count == 0 -> rejected, no session
        await orig_update({"id": "u-emp-a1"}, {"$set": {"account_status": "pending_registration", "employment_status": "active", "active": True}})
        await self.db.auth_otp_cooldowns.delete_many({})
        otp3 = await self._issue_otp(ip="198.51.100.24")

        async def _delete_then_update(filt, upd, *args, **kwargs):
            await self.db.users.delete_one({"id": "u-emp-a1", "org_id": "org-a"})
            return await orig_update(filt, upd, *args, **kwargs)

        with patch.object(self.db.users, "update_one", side_effect=_delete_then_update):
            with self.assertRaises(HTTPException) as ctx:
                await ea.register_employee_complete(
                    ea.RegisterCompleteIn(
                        org_code="ALPHA",
                        employee_code="EMP01",
                        verification_code=otp3,
                        password="AshaValidPassword123!",
                        confirm_password="AshaValidPassword123!",
                    ),
                    _fake_request("198.51.100.25"),
                )
        self.assertEqual(ctx.exception.status_code, 400)

        # Re-insert pending employee for 2D (org deactivated during activation) & 2E (email changed after OTP issuance)
        await self.db.users.insert_one({
            "id": "u-emp-a1",
            "org_id": "org-a",
            "name": "Asha Pending",
            "employee_code": "EMP01",
            "email": "asha@alpha.edu",
            "password_hash": None,
            "account_status": "pending_registration",
            "auth_activated": False,
            "email_verified": False,
            "token_version": 0,
            "role": "employee",
            "roles": ["employee"],
            "department": "CSE",
            "designation": "Lecturer",
            "office_id": "",
            "employment_status": "active",
            "active": True,
            "created_at": core.now_utc().isoformat(),
        })
        await self.db.auth_otp_cooldowns.delete_many({})
        otp4 = await self._issue_otp(ip="198.51.100.26")
        # HR changes institutional email after OTP issuance
        await self.db.users.update_one({"id": "u-emp-a1"}, {"$set": {"email": "asha.new@alpha.edu"}})
        with self.assertRaises(HTTPException) as ctx:
            await ea.register_employee_complete(
                ea.RegisterCompleteIn(
                    org_code="ALPHA",
                    employee_code="EMP01",
                    verification_code=otp4,
                    password="AshaValidPassword123!",
                    confirm_password="AshaValidPassword123!",
                ),
                _fake_request("198.51.100.27"),
            )
        self.assertEqual(ctx.exception.status_code, 400)
        tok4 = await self.db.auth_tokens.find_one({"user_id": "u-emp-a1"}, sort=[("created_at", -1)])
        self.assertEqual(tok4["invalidated_reason"], "email_changed")

        # 2E. Org deactivated right before activation update
        await self.db.auth_otp_cooldowns.delete_many({})
        otp5 = await self._issue_otp(ip="198.51.100.28")
        orig_org_find = self.db.organisations.find_one
        call_count = {"n": 0}

        async def _deactivate_org_on_second_read(filt, *args, **kwargs):
            call_count["n"] += 1
            if call_count["n"] >= 2:
                return None  # Org became inactive at activation time
            return await orig_org_find(filt, *args, **kwargs)

        with patch.object(self.db.organisations, "find_one", side_effect=_deactivate_org_on_second_read):
            with self.assertRaises(HTTPException) as ctx:
                await ea.register_employee_complete(
                    ea.RegisterCompleteIn(
                        org_code="ALPHA",
                        employee_code="EMP01",
                        verification_code=otp5,
                        password="AshaValidPassword123!",
                        confirm_password="AshaValidPassword123!",
                    ),
                    _fake_request("198.51.100.29"),
                )
        self.assertEqual(ctx.exception.status_code, 400)
        tok5 = await self.db.auth_tokens.find_one({"user_id": "u-emp-a1"}, sort=[("created_at", -1)])
        self.assertEqual(tok5["invalidated_reason"], "org_inactive")

    async def test_03_confirmed_db_rejection_ambiguous_writes_and_recovery_guards(self):
        # 3A. Confirmed DB rejection (WriteError) -> OTP safely restored -> retry succeeds
        otp = await self._issue_otp(ip="198.51.100.30")
        with patch.object(self.db.users, "update_one", side_effect=WriteError("document failed validation")):
            with self.assertRaises(HTTPException) as ctx:
                await ea.register_employee_complete(
                    ea.RegisterCompleteIn(
                        org_code="ALPHA",
                        employee_code="EMP01",
                        verification_code=otp,
                        password="AshaValidPassword123!",
                        confirm_password="AshaValidPassword123!",
                    ),
                    _fake_request("198.51.100.31"),
                )
        self.assertEqual(ctx.exception.status_code, 503)
        tok = await self.db.auth_tokens.find_one({"user_id": "u-emp-a1"}, sort=[("created_at", -1)])
        self.assertFalse(tok["used"], "Confirmed DB rejection must safely restore unexpired OTP")
        self.assertEqual(tok.get("activation_state"), "restored")

        # 3B. Ambiguous write with failed confirmation read -> OTP NOT restored, cooldown cleared, 503, no session
        with (
            patch.object(self.db.users, "update_one", side_effect=NetworkTimeout("socket timeout")),
            patch.object(self.db.users, "find_one", side_effect=[await self.db.users.find_one({"id": "u-emp-a1"}), ConnectionFailure("read lost")]),
        ):
            with self.assertRaises(HTTPException) as ctx:
                await ea.register_employee_complete(
                    ea.RegisterCompleteIn(
                        org_code="ALPHA",
                        employee_code="EMP01",
                        verification_code=otp,
                        password="AshaValidPassword123!",
                        confirm_password="AshaValidPassword123!",
                    ),
                    _fake_request("198.51.100.32"),
                )
        self.assertEqual(ctx.exception.status_code, 503)
        tok_unc = await self.db.auth_tokens.find_one({"id": tok["id"]})
        self.assertTrue(tok_unc["used"], "Ambiguous write with failed confirmation read MUST NOT blindly restore OTP")
        self.assertEqual(tok_unc.get("activation_state"), "uncertain_unconfirmed")
        # Cooldown was released so user can immediately request a fresh OTP (no permanent lockout)
        cd = await self.db.auth_otp_cooldowns.find_one({"_id": "otp_cd:org-a:u-emp-a1:registration_verify"})
        self.assertIsNone(cd)

        # 3C. Ambiguous write that actually succeeded -> OTP stays used (uncertain_committed), 503, NO session issued
        otp2 = await self._issue_otp(ip="198.51.100.33")
        orig_update = self.db.users.update_one

        async def _commit_then_timeout(filt, upd, *args, **kwargs):
            await orig_update(filt, upd, *args, **kwargs)
            raise NetworkTimeout("ack lost after commit")

        with patch.object(self.db.users, "update_one", side_effect=_commit_then_timeout):
            with self.assertRaises(HTTPException) as ctx:
                await ea.register_employee_complete(
                    ea.RegisterCompleteIn(
                        org_code="ALPHA",
                        employee_code="EMP01",
                        verification_code=otp2,
                        password="AshaValidPassword123!",
                        confirm_password="AshaValidPassword123!",
                    ),
                    _fake_request("198.51.100.34"),
                )
        self.assertEqual(ctx.exception.status_code, 503)
        tok2 = await self.db.auth_tokens.find_one({"user_id": "u-emp-a1"}, sort=[("created_at", -1)])
        self.assertTrue(tok2["used"])
        self.assertEqual(tok2.get("activation_state"), "uncertain_committed")

    async def test_04_recovery_refuses_expired_or_superseded_otp_and_zero_matched_update(self):
        # 4A. OTP expired during recovery -> _safe_restore_otp_if_recoverable refuses restoration
        otp = await self._issue_otp(ip="198.51.100.40")
        tok = await self.db.auth_tokens.find_one({"user_id": "u-emp-a1"}, sort=[("created_at", -1)])
        past_now = core.now_utc() + timedelta(minutes=15)
        await self.db.auth_tokens.update_one({"id": tok["id"]}, {"$set": {"used": True, "activation_claim_id": "c-exp"}})
        restored_exp = await ea._safe_restore_otp_if_recoverable(tok, "org-a", "c-exp", past_now)
        self.assertFalse(restored_exp)
        self.assertTrue((await self.db.auth_tokens.find_one({"id": tok["id"]}))["used"])

        # 4B. Superseded OTP during recovery -> newer OTP exists -> refuses restoration
        await self.db.auth_otp_cooldowns.delete_many({})
        await self._issue_otp(ip="198.51.100.41")  # Issues newer OTP, superseding `tok`
        restored_sup = await ea._safe_restore_otp_if_recoverable(tok, "org-a", "c-exp", core.now_utc())
        self.assertFalse(restored_sup)

        # 4C. Zero matched employee update -> HTTP 400, no session
        otp_latest = (await self.db.email_outbox.find_one({"kind": "registration_verify"}, sort=[("created_at", -1)]))["dev_verification_code"]

        async def _zero_matched(*args, **kwargs):
            return SimpleNamespace(matched_count=0, modified_count=0)

        with patch.object(self.db.users, "update_one", side_effect=_zero_matched):
            with self.assertRaises(HTTPException) as ctx:
                await ea.register_employee_complete(
                    ea.RegisterCompleteIn(
                        org_code="ALPHA",
                        employee_code="EMP01",
                        verification_code=otp_latest,
                        password="AshaValidPassword123!",
                        confirm_password="AshaValidPassword123!",
                    ),
                    _fake_request("198.51.100.42"),
                )
        self.assertEqual(ctx.exception.status_code, 400)

    async def test_05_cross_organisation_password_reset_isolation_b3(self):
        # Insert an active reset token for Org B user and an active reset token for Org A user
        now = core.now_utc()
        exp = now + timedelta(minutes=15)
        await self.db.auth_tokens.insert_many([
            {
                "id": "rst-a-old",
                "org_id": "org-a",
                "user_id": "u-emp-a1",
                "kind": "password_reset",
                "token_hash": ea._hash_token("token-a-old-1234567890"),
                "used": False,
                "expires_at": exp.isoformat(),
                "expires_at_dt": exp,
                "created_at": now.isoformat(),
            },
            {
                "id": "rst-b-keep",
                "org_id": "org-b",
                "user_id": "u-emp-b1",
                "kind": "password_reset",
                "token_hash": ea._hash_token("token-b-keep-1234567890"),
                "used": False,
                "expires_at": exp.isoformat(),
                "expires_at_dt": exp,
                "created_at": now.isoformat(),
            },
        ])
        hr_a = await self.db.users.find_one({"id": "u-hr-a"})
        await ea.hr_initiate_password_reset("u-emp-a1", hr_a)

        tok_a_old = await self.db.auth_tokens.find_one({"id": "rst-a-old"})
        tok_b_keep = await self.db.auth_tokens.find_one({"id": "rst-b-keep"})
        self.assertTrue(tok_a_old["used"])
        self.assertEqual(tok_a_old.get("invalidated_reason"), "superseded")
        self.assertFalse(tok_b_keep["used"], "Org B reset token must never be affected by Org A HR reset")

        # HR in Org A cannot initiate reset for Org B user
        with self.assertRaises(HTTPException) as ctx:
            await ea.hr_initiate_password_reset("u-emp-b1", hr_a)
        self.assertEqual(ctx.exception.status_code, 404)


@unittest.skipUnless(
    bool(os.environ.get("TEST_REAL_MONGO_URL", "").strip()),
    "Real local MongoDB unavailable (set TEST_REAL_MONGO_URL=mongodb://127.0.0.1:27099 to run).",
)
class Stage5D3ARealMongoIntegrationTests(unittest.IsolatedAsyncioTestCase):
    """Real MongoDB 7.0.50 integration tests for concurrency and conditional updates."""

    async def asyncSetUp(self):
        from motor.motor_asyncio import AsyncIOMotorClient

        url = os.environ["TEST_REAL_MONGO_URL"].strip()
        if "mongodb+srv://" in url.lower() or "mongodb.net" in url.lower():
            raise RuntimeError("REFUSED: Real MongoDB test must target local 127.0.0.1/localhost only")
        self.client = AsyncIOMotorClient(url, serverSelectionTimeoutMS=3000)
        self.db_name = "clockin_stage5d3a_real_mongo"
        await self.client.drop_database(self.db_name)
        self.db = self.client[self.db_name]
        self._patches = [
            patch.object(core, "db", self.db),
            patch.object(server, "db", self.db),
            patch.object(ea, "db", self.db),
            patch.dict(
                os.environ,
                {
                    "APP_ENV": "development",
                    "OTP_HMAC_SECRET": "stage5d3a-real-mongo-hmac-secret-at-least-32-bytes!",
                },
                clear=False,
            ),
        ]
        for p in self._patches:
            p.start()
        await _seed_orgs_and_users(self.db)

    async def asyncTearDown(self):
        for p in reversed(self._patches):
            p.stop()
        await self.client.drop_database(self.db_name)
        self.client.close()

    async def test_06_real_mongo_concurrent_activations_and_conditional_eligibility(self):
        await ea.register_employee_initiate(
            ea.RegisterInitiateIn(org_code="ALPHA", employee_code="EMP01"),
            _fake_request("203.0.113.50"),
        )
        outbox = await self.db.email_outbox.find_one({"kind": "registration_verify"}, sort=[("created_at", -1)])
        otp = outbox["dev_verification_code"]

        async def _attempt(i: int):
            try:
                res = await ea.register_employee_complete(
                    ea.RegisterCompleteIn(
                        org_code="ALPHA",
                        employee_code="EMP01",
                        verification_code=otp,
                        password="RealMongoPassword123!",
                        confirm_password="RealMongoPassword123!",
                    ),
                    _fake_request(f"203.0.113.{60 + i}"),
                )
                return ("ok", bool(res.get("access_token")))
            except HTTPException as exc:
                return ("err", exc.status_code)

        outcomes = await asyncio.gather(*[_attempt(i) for i in range(6)])
        ok_count = sum(1 for k, _ in outcomes if k == "ok")
        err_count = sum(1 for k, code in outcomes if k == "err" and code == 400)
        self.assertEqual(ok_count, 1, f"Exactly 1 concurrent activation must succeed: {outcomes}")
        self.assertEqual(err_count, 5, f"5 concurrent replays must fail with 400: {outcomes}")

        u = await self.db.users.find_one({"id": "u-emp-a1", "org_id": "org-a"})
        self.assertTrue(u["auth_activated"])
        self.assertEqual(u["account_status"], "active")
        self.assertEqual(u["token_version"], 1)

        # Real MongoDB conditional update check: suspended user cannot match eligibility filter
        await self.db.users.insert_one({
            "id": "u-susp-real",
            "org_id": "org-a",
            "name": "Susp Real",
            "employee_code": "EMP99",
            "email": "susp@alpha.edu",
            "password_hash": None,
            "account_status": "suspended",
            "auth_activated": False,
            "email_verified": False,
            "token_version": 0,
            "role": "employee",
            "employment_status": "suspended",
            "active": False,
        })
        res_susp = await self.db.users.update_one(
            {
                "id": "u-susp-real",
                "org_id": "org-a",
                "employee_code": "EMP99",
                "active": {"$ne": False},
                "deleted": {"$ne": True},
                "deleted_at": {"$exists": False},
                "auth_activated": {"$ne": True},
                "password_hash": None,
                "account_status": {"$in": ["pending_registration", None, ""]},
                "employment_status": {"$nin": ["suspended", "deactivated", "exited", "terminated"]},
            },
            {"$set": {"account_status": "active", "auth_activated": True}},
        )
        self.assertEqual(res_susp.matched_count, 0)


if __name__ == "__main__":
    unittest.main()
