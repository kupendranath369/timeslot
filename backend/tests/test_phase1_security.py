"""
Phase 1 Critical Production Security Remediation — Automated Verification Suite.
Compatible with both `python -m unittest` and `pytest`.
Strictly isolated: never mutates production MongoDB or external services.
"""
from __future__ import annotations

import asyncio
import json
import os
import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

import jwt
from bson import ObjectId
from cryptography.fernet import Fernet, InvalidToken
from fastapi import HTTPException

BACKEND_DIR = Path(__file__).resolve().parent.parent
REPO_ROOT = BACKEND_DIR.parent
sys.path.insert(0, str(BACKEND_DIR))

os.environ.setdefault("MONGO_URL", "mongodb://127.0.0.1:27017")
os.environ.setdefault("DB_NAME", "timeslot_test_isolated")
os.environ.setdefault("JWT_SECRET", "test-only-jwt-secret-key-at-least-32-bytes-long")

import core  # noqa: E402
import server  # noqa: E402
import storage  # noqa: E402
from routers import employee_auth, role_dashboards  # noqa: E402
from scripts import backup_db, restore_db  # noqa: E402


class TestPhase1Security(unittest.TestCase):
    # ------------------------------------------------------------------
    # P0-1: Seeding gate, Super Admin bootstrap, session invalidation
    # ------------------------------------------------------------------

    def test_p0_1_bootstrap_rejects_default_or_short_password(self):
        fake_users = MagicMock()
        fake_users.find_one = AsyncMock(return_value=None)
        fake_users.insert_one = AsyncMock()
        with patch.object(server, "db", MagicMock(users=fake_users)):
            with patch.dict(os.environ, {"SUPERADMIN_EMAIL": "sa@example.com", "SUPERADMIN_INITIAL_PASSWORD": "SuperAdmin@123"}):
                asyncio.run(server.bootstrap_superadmin_from_env())
                fake_users.insert_one.assert_not_called()

            with patch.dict(os.environ, {"SUPERADMIN_EMAIL": "sa@example.com", "SUPERADMIN_INITIAL_PASSWORD": "short"}):
                asyncio.run(server.bootstrap_superadmin_from_env())
                fake_users.insert_one.assert_not_called()

            with patch.dict(os.environ, {"SUPERADMIN_EMAIL": "sa@example.com", "SUPERADMIN_INITIAL_PASSWORD": "Str0ng!Prod#Bootstrap99"}):
                asyncio.run(server.bootstrap_superadmin_from_env())
                fake_users.insert_one.assert_called_once()
                inserted = fake_users.insert_one.call_args[0][0]
                self.assertEqual(inserted["role"], "super_admin")
                self.assertTrue(inserted["must_change_password"])
                self.assertEqual(inserted["token_version"], 1)
                self.assertNotEqual(inserted["password_hash"], "Str0ng!Prod#Bootstrap99")

    def test_p0_1_resource_token_bound_to_token_version_and_expiry(self):
        user = {"id": "u-1", "org_id": "org-1", "role": "employee", "token_version": 2}
        rt = core.make_resource_token(user, scope="photo", resource_id="u-1", ttl_sec=120)
        claims = core.verify_resource_token(rt, expected_scope="photo", expected_resource_id="u-1")
        self.assertIsNotNone(claims)
        self.assertEqual(claims["tv"], 2)
        self.assertIsNone(core.verify_resource_token(rt, expected_scope="file", expected_resource_id="u-1"))

        expired_rt = core.make_resource_token(user, scope="photo", resource_id="u-1", ttl_sec=-5)
        self.assertIsNone(core.verify_resource_token(expired_rt, expected_scope="photo", expected_resource_id="u-1"))

    def test_p0_1_revoked_and_expired_jwt_rejected(self):
        user = {"id": "u-1", "org_id": "org-1", "role": "employee", "roles": ["employee"], "token_version": 1, "active": True}
        tok = core.make_token(user)

        rotated_user = {**user, "token_version": 2}
        fake_db = MagicMock()
        fake_db.users.find_one = AsyncMock(return_value=rotated_user)
        req = MagicMock()
        req.headers = {"authorization": f"Bearer {tok}"}

        with patch.object(core, "db", fake_db):
            with self.assertRaises(HTTPException) as ctx:
                asyncio.run(core.current_user(req))
            self.assertEqual(ctx.exception.status_code, 401)

        expired_tok = jwt.encode(
            {"sub": "u-1", "role": "employee", "tv": 1, "exp": datetime.now(timezone.utc) - timedelta(minutes=5)},
            core.JWT_SECRET,
            algorithm=core.JWT_ALG,
        )
        req.headers = {"authorization": f"Bearer {expired_tok}"}
        with patch.object(core, "db", fake_db):
            with self.assertRaises(HTTPException) as ctx2:
                asyncio.run(core.current_user(req))
            self.assertEqual(ctx2.exception.status_code, 401)

    # ------------------------------------------------------------------
    # P0-2: SMTP fail-closed in prod, TTL indexes, hashed tokens
    # ------------------------------------------------------------------

    def test_p0_2_smtp_fails_closed_in_production_without_plaintext_outbox(self):
        fake_outbox = MagicMock()
        fake_outbox.insert_one = AsyncMock()
        with patch.object(employee_auth, "db", MagicMock(email_outbox=fake_outbox)):
            with patch.dict(os.environ, {"APP_ENV": "production", "SMTP_HOST": ""}, clear=False):
                with self.assertRaises(HTTPException) as ctx:
                    asyncio.run(
                        employee_auth._dispatch_institutional_email(
                            oid="org-1",
                            user_id="u-1",
                            to_email="alice@org.edu",
                            subject="Reset",
                            body_text="Body",
                            kind="password_reset",
                            token_id="t-1",
                            raw_secret_for_dev_outbox="SECRET-TOKEN-123",
                        )
                    )
                self.assertEqual(ctx.exception.status_code, 503)
                fake_outbox.insert_one.assert_not_called()

    def test_p0_2_ttl_indexes_registered(self):
        for coll, idx_name in [
            ("auth_tokens", "auth_tokens_ttl"),
            ("auth_rate_limits", "auth_rate_limits_ttl"),
            ("email_outbox", "email_outbox_ttl"),
            ("auth_attempts", "auth_attempts_ttl"),
        ]:
            models = server.INDEXES.get(coll, [])
            ttl_models = [m for m in models if m.document.get("name") == idx_name]
            self.assertTrue(ttl_models, f"Missing TTL index {idx_name} on {coll}")
            self.assertIn("expireAfterSeconds", ttl_models[0].document)

    def test_p0_2_token_hashing_is_sha256(self):
        raw = "my-secret-reset-token"
        h = employee_auth._hash_token(raw)
        self.assertEqual(len(h), 64)
        self.assertNotEqual(h, raw)

    # ------------------------------------------------------------------
    # P0-3: R2 storage enforcement, magic-byte validation, traversal guard
    # ------------------------------------------------------------------

    def test_p0_3_magic_byte_signature_validation(self):
        self.assertEqual(storage.validate_file_signature(b"\xff\xd8\xff\xe0" + b"0" * 16, "image/jpeg"), "image/jpeg")
        self.assertEqual(storage.validate_file_signature(b"\x89PNG\r\n\x1a\n" + b"0" * 16, "image/png"), "image/png")
        self.assertEqual(storage.validate_file_signature(b"RIFF1234WEBP" + b"0" * 16, "image/webp"), "image/webp")
        self.assertEqual(storage.validate_file_signature(b"%PDF-1.7\n...", "application/pdf"), "application/pdf")

        with self.assertRaises(HTTPException) as ctx:
            storage.validate_file_signature(b"<html><script>alert(1)</script></html>", "image/jpeg")
        self.assertEqual(ctx.exception.status_code, 400)

        for bad_key in ("../etc/passwd", "/abs/path", "org\\file.jpg", "org/a\x00b.jpg"):
            with self.assertRaises(HTTPException):
                storage.validate_safe_key(bad_key)

    def test_p0_3_production_blocks_ephemeral_local_storage(self):
        storage.reset_storage_cache()
        try:
            with patch.dict(os.environ, {"APP_ENV": "production", "STORAGE_BACKEND": "local", "ALLOW_LOCAL_STORAGE_IN_PROD": "false"}):
                with self.assertRaises(RuntimeError):
                    storage.get_storage()
        finally:
            storage.reset_storage_cache()

    # ------------------------------------------------------------------
    # P0-4: Stored XSS mitigation in HTML report export
    # ------------------------------------------------------------------

    def test_p0_4_html_report_escapes_xss_and_sets_csp(self):
        xss_payload = '<script>alert("xss")</script><img src=x onerror=alert(1)>'
        fake_users = [{"id": "u-1", "employee_code": "E1", "name": xss_payload, "department": 'Eng"><script>'}]
        fake_att = [{"user_id": "u-1", "date": "2026-12-17", "status": "present", "mode": "office", "punch_in": "09:30", "punch_out": "18:00", "hours": 8.5, "overtime_hours": 0}]

        class _Cursor:
            def __init__(self, items):
                self._items = items
            def sort(self, *a, **kw):
                return self
            async def to_list(self, n):
                return self._items

        fake_db = MagicMock()
        fake_db.users.find = MagicMock(return_value=_Cursor(fake_users))
        fake_db.attendance.find = MagicMock(return_value=_Cursor(fake_att))

        hr_user = {"id": "hr-1", "org_id": "org-1", "role": "hr_admin", "roles": ["hr_admin"]}
        fake_req = MagicMock()
        with patch.object(role_dashboards, "db", fake_db), patch.object(
            role_dashboards, "resolve_user_or_rt", AsyncMock(return_value=hr_user)
        ):
            resp = asyncio.run(role_dashboards.export_org_report(fake_req, period="daily", fmt="html"))

        body = resp.body.decode("utf-8")
        self.assertNotIn("<script>", body)
        self.assertNotIn("<img ", body)
        self.assertIn("&lt;script&gt;alert(&quot;xss&quot;)&lt;/script&gt;", body)
        self.assertEqual(resp.headers.get("Content-Security-Policy"), "default-src 'none'; style-src 'unsafe-inline'")
        self.assertEqual(resp.headers.get("X-Content-Type-Options"), "nosniff")
        self.assertEqual(resp.headers.get("X-Frame-Options"), "DENY")

    # ------------------------------------------------------------------
    # P0-5: Encrypted database backup & verified isolated restore
    # ------------------------------------------------------------------

    def test_p0_5_encrypted_backup_and_verified_restore_roundtrip(self):
        key = Fernet.generate_key().decode("utf-8")
        sample = {
            "users": [{"_id": ObjectId(), "id": "u-1", "name": "Alice", "created_at_dt": datetime(2026, 12, 17, 12, 0, tzinfo=timezone.utc)}],
            "organisations": [{"_id": ObjectId(), "id": "org-1", "name": "Acme"}],
        }
        ciphertext, sha = backup_db.encrypt_snapshot(sample, key_str=key)
        self.assertNotIn(b"Alice", ciphertext)

        restored = restore_db.decrypt_and_verify_snapshot(ciphertext, expected_sha256=sha, key_str=key)
        self.assertEqual(len(restored["users"]), 1)
        self.assertEqual(restored["users"][0]["name"], "Alice")
        self.assertIsInstance(restored["users"][0]["_id"], ObjectId)
        self.assertIsInstance(restored["users"][0]["created_at_dt"], datetime)

        with self.assertRaises(ValueError):
            restore_db.decrypt_and_verify_snapshot(ciphertext + b"x", expected_sha256=sha, key_str=key)

        wrong_key = Fernet.generate_key().decode("utf-8")
        with self.assertRaises(InvalidToken):
            restore_db.decrypt_and_verify_snapshot(ciphertext, expected_sha256=sha, key_str=wrong_key)

    def test_p0_5_restore_refuses_to_overwrite_primary_db(self):
        with tempfile.TemporaryDirectory() as td:
            dummy = Path(td) / "test.bson.gz.enc"
            dummy.write_bytes(b"abc")
            with patch.dict(os.environ, {"DB_NAME": "prod_db"}):
                with self.assertRaisesRegex(RuntimeError, "Refusing to overwrite primary database"):
                    restore_db.run_restore("mongodb://127.0.0.1:27017", dummy, target_db="prod_db", allow_overwrite_primary=False)

    # ------------------------------------------------------------------
    # P0-6: Firebase security headers & CSP preserving GPS/camera
    # ------------------------------------------------------------------

    def test_p0_6_firebase_security_headers(self):
        cfg = json.loads((REPO_ROOT / "frontend" / "firebase.json").read_text(encoding="utf-8"))
        root_rule = next(h for h in cfg["hosting"]["headers"] if h["source"] == "**")
        hdr_map = {h["key"]: h["value"] for h in root_rule["headers"]}
        self.assertIn("Content-Security-Policy", hdr_map)
        self.assertIn("https://clockin-api-sg.onrender.com", hdr_map["Content-Security-Policy"])
        self.assertIn("frame-ancestors 'none'", hdr_map["Content-Security-Policy"])
        self.assertEqual(hdr_map["X-Frame-Options"], "DENY")
        self.assertEqual(hdr_map["X-Content-Type-Options"], "nosniff")
        self.assertEqual(hdr_map["Referrer-Policy"], "strict-origin-when-cross-origin")
        self.assertIn("geolocation=(self)", hdr_map["Permissions-Policy"])
        self.assertIn("camera=(self)", hdr_map["Permissions-Policy"])

    # ------------------------------------------------------------------
    # Additional Critical Checks: Unscoped payslips & legacy activate 409
    # ------------------------------------------------------------------

    def test_additional_documents_scopes_payslips_by_org(self):
        captured_query = {}

        class _Cursor:
            async def to_list(self, n):
                return []

        def fake_find(q, proj=None):
            captured_query.update(q)
            return _Cursor()

        fake_db = MagicMock()
        fake_db.organisations.find_one = AsyncMock(return_value={"name": "Sunrise Institute"})
        fake_db.payslips.find = MagicMock(side_effect=fake_find)

        u = {"id": "u-1", "org_id": "org_sunrise", "role": "employee", "name": "Ananya", "monthly_gross": 90000}
        with patch.object(server, "db", fake_db):
            docs = asyncio.run(server.documents(user=u))

        self.assertEqual(captured_query.get("org_id"), "org_sunrise")
        self.assertEqual(captured_query.get("user_id"), "u-1")
        self.assertIn("Sunrise Institute", docs[0]["body"])
        self.assertNotIn("Clock-iN Technologies Pvt. Ltd.", docs[0]["body"])

    def test_additional_legacy_activate_returns_409_on_cross_org_collision(self):
        class _Cursor:
            async def to_list(self, n):
                return [
                    {"id": "u-1", "org_id": "org_a", "employee_code": "EMP001"},
                    {"id": "u-2", "org_id": "org_b", "employee_code": "EMP001"},
                ]

        fake_db = MagicMock()
        fake_db.auth_attempts.find_one = AsyncMock(return_value=None)
        fake_db.users.find = MagicMock(return_value=_Cursor())

        body = server.ActivateIn(
            employee_code="EMP001",
            email="alice@org-a.com",
            activation_code="123456",
            password="StrongPassword123!",
        )
        with patch.object(server, "db", fake_db):
            with self.assertRaises(HTTPException) as ctx:
                asyncio.run(server.activate(body))
        self.assertEqual(ctx.exception.status_code, 409)
        self.assertTrue(ctx.exception.detail["require_org_code"])

    def test_proxy_header_spoofing_cannot_bypass_rate_limit_ip(self):
        # Attacker sends forged leftmost IP in X-Forwarded-For; proxy appends real IP on the right
        req_forged = MagicMock()
        req_forged.headers = {"x-forwarded-for": "1.2.3.4, 203.0.113.99"}
        req_forged.client = MagicMock(host="10.0.0.1")
        self.assertEqual(core.get_client_ip(req_forged), "203.0.113.99")

        # Cloudflare edge header overrides forged X-Forwarded-For completely
        req_cf = MagicMock()
        req_cf.headers = {"cf-connecting-ip": "198.51.100.77", "x-forwarded-for": "9.9.9.9, 8.8.8.8"}
        req_cf.client = MagicMock(host="10.0.0.1")
        self.assertEqual(core.get_client_ip(req_cf), "198.51.100.77")


if __name__ == "__main__":
    unittest.main()
