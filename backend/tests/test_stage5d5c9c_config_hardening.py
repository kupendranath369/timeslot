"""
Clock-In — Stage 5D.5C.9C Final Authentication Configuration Hardening Tests (SEC-1 & SEC-2).

Verifies startup & runtime validation for OTP_HMAC_SECRET and JWT_SECRET across
production, staging, and development environments, confirming zero secret leakage in logs.
"""
from __future__ import annotations

import logging
import os
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

from fastapi import HTTPException

BACKEND_DIR = Path(__file__).resolve().parents[1]
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

import core  # noqa: E402
from routers import employee_auth as ea  # noqa: E402


class Stage5D5C9CConfigHardeningTests(unittest.TestCase):
    def test_01_otp_hmac_secret_startup_validation_prod_and_staging(self):
        valid_jwt = "jwt-secret-strong-at-least-thirty-two-characters-long!"
        short_otp = "too-short-otp-secret-12345"

        for env_name in ("production", "staging"):
            # Missing / blank / whitespace-only
            for bad_val in (None, "", "     "):
                env_patch = {"APP_ENV": env_name, "JWT_SECRET": valid_jwt}
                with patch.dict(os.environ, env_patch, clear=False):
                    if bad_val is None:
                        os.environ.pop("OTP_HMAC_SECRET", None)
                    else:
                        os.environ["OTP_HMAC_SECRET"] = bad_val
                    with self.assertLogs("clockin.auth", level="ERROR") as cm:
                        with self.assertRaises(RuntimeError):
                            ea.validate_otp_hmac_config()
                    joined = "\n".join(cm.output)
                    self.assertIn("OtpHmacSecretMissing", joined)

            # Shorter than 32 characters (never logs secret value)
            with patch.dict(
                os.environ,
                {"APP_ENV": env_name, "JWT_SECRET": valid_jwt, "OTP_HMAC_SECRET": short_otp},
                clear=False,
            ):
                with self.assertLogs("clockin.auth", level="ERROR") as cm:
                    with self.assertRaises(RuntimeError):
                        ea.validate_otp_hmac_config()
                joined = "\n".join(cm.output)
                self.assertIn("OtpHmacSecretTooShort", joined)
                self.assertNotIn(short_otp, joined)

            # Identical to JWT_SECRET (never logs secret value)
            with patch.dict(
                os.environ,
                {"APP_ENV": env_name, "JWT_SECRET": valid_jwt, "OTP_HMAC_SECRET": valid_jwt},
                clear=False,
            ):
                with self.assertLogs("clockin.auth", level="ERROR") as cm:
                    with self.assertRaises(RuntimeError):
                        ea.validate_otp_hmac_config()
                joined = "\n".join(cm.output)
                self.assertIn("OtpHmacSecretMatchesJwtSecret", joined)
                self.assertNotIn(valid_jwt, joined)

    def test_02_otp_hmac_secret_runtime_safeguards_preserved(self):
        valid_jwt = "jwt-secret-strong-at-least-thirty-two-characters-long!"
        short_otp = "short-runtime-otp-secret"

        for env_name in ("production", "staging"):
            with patch.dict(
                os.environ,
                {"APP_ENV": env_name, "JWT_SECRET": valid_jwt, "OTP_HMAC_SECRET": short_otp},
                clear=False,
            ):
                with self.assertRaises(HTTPException) as ctx:
                    ea._get_otp_hmac_secret()
                self.assertEqual(ctx.exception.status_code, 503)

            with patch.dict(
                os.environ,
                {"APP_ENV": env_name, "JWT_SECRET": valid_jwt, "OTP_HMAC_SECRET": valid_jwt},
                clear=False,
            ):
                with self.assertRaises(HTTPException) as ctx:
                    ea._get_otp_hmac_secret()
                self.assertEqual(ctx.exception.status_code, 503)

    def test_03_jwt_secret_startup_validation_prod_and_staging(self):
        short_jwt = "weak-short-jwt-secret"

        for env_name in ("production", "staging"):
            for bad_val in ("", "   "):
                with patch.dict(os.environ, {"APP_ENV": env_name, "JWT_SECRET": bad_val}, clear=False):
                    with self.assertLogs("clockin", level="ERROR") as cm:
                        with self.assertRaises(RuntimeError):
                            core.validate_jwt_secret_config()
                    self.assertIn("JwtSecretMissing", "\n".join(cm.output))

            with patch.dict(os.environ, {"APP_ENV": env_name, "JWT_SECRET": short_jwt}, clear=False):
                with self.assertLogs("clockin", level="ERROR") as cm:
                    with self.assertRaises(RuntimeError):
                        core.validate_jwt_secret_config()
                joined = "\n".join(cm.output)
                self.assertIn("JwtSecretTooShort", joined)
                self.assertNotIn(short_jwt, joined)

    def test_04_valid_prod_staging_and_dev_configurations_start_cleanly(self):
        valid_jwt = "jwt-secret-strong-at-least-thirty-two-characters-long!"
        valid_otp = "otp-hmac-secret-distinct-and-at-least-32-chars-long!!"

        # Production valid
        with patch.dict(
            os.environ,
            {
                "APP_ENV": "production",
                "JWT_SECRET": valid_jwt,
                "OTP_HMAC_SECRET": valid_otp,
                "STAGING_EMAIL_RESTRICTION_ENABLED": "false",
            },
            clear=False,
        ):
            core.validate_jwt_secret_config()
            ea.validate_otp_hmac_config()
            ea.validate_staging_email_restriction_config()
            self.assertEqual(ea._get_otp_hmac_secret(), valid_otp.encode("utf-8"))

        # Staging valid (preserves staging email restrictions)
        with patch.dict(
            os.environ,
            {
                "APP_ENV": "staging",
                "JWT_SECRET": valid_jwt,
                "OTP_HMAC_SECRET": valid_otp,
                "STAGING_EMAIL_RESTRICTION_ENABLED": "true",
                "AUTH_EMAIL_ALLOWLIST": "owner.test@example.com",
            },
            clear=False,
        ):
            core.validate_jwt_secret_config()
            ea.validate_otp_hmac_config()
            ea.validate_staging_email_restriction_config()

        # Development non-blocking
        with patch.dict(os.environ, {"APP_ENV": "development", "JWT_SECRET": "dev-short"}, clear=False):
            os.environ.pop("OTP_HMAC_SECRET", None)
            core.validate_jwt_secret_config()
            ea.validate_otp_hmac_config()
            self.assertEqual(len(ea._get_otp_hmac_secret()), 32)


if __name__ == "__main__":
    unittest.main()
