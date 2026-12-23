"""
Tests for Clock-In Privacy-Strict Sentry Error Monitoring Integration.

Uses an in-memory MockTransport (zero external network calls) to inspect the
exact final event payload after Sentry SDK serialization and `before_send` scrubbing.
"""
from __future__ import annotations

import json
import os
import sys
import unittest
from pathlib import Path
from typing import Any

from cryptography.fernet import Fernet
import sentry_sdk
from sentry_sdk.transport import Transport

BACKEND_DIR = Path(__file__).resolve().parent.parent
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

SYNTHETIC_DSN = "https://00000000000000000000000000000000@o0.ingest.sentry.invalid/0"


class MockTransport(Transport):
    """Local in-memory Sentry transport; never makes any network connection."""

    def __init__(self, options=None):
        super().__init__(options)
        self.envelopes: list[Any] = []
        self.events: list[dict[str, Any]] = []

    def capture_envelope(self, envelope):
        self.envelopes.append(envelope)
        for item in envelope.items:
            if item.headers.get("type") == "event":
                payload = item.get_bytes().decode("utf-8")
                self.events.append(json.loads(payload))

    def flush(self, timeout, callback=None):
        pass


class FailingTransport(Transport):
    """Simulates a broken/unavailable Sentry transport."""

    def capture_envelope(self, envelope):
        raise ConnectionError("Simulated Sentry transport outage")


class TestSentrySecureMonitoring(unittest.TestCase):
    def setUp(self):
        self._saved_env = {
            k: os.environ.get(k)
            for k in ("SENTRY_ENABLED", "SENTRY_DSN", "SENTRY_ENVIRONMENT", "APP_ENV")
        }
        sentry_sdk.init()  # reset client

    def tearDown(self):
        sentry_sdk.init()  # disable client
        from utils import sentry_config
        sentry_config._SENTRY_ACTIVE = False
        sentry_config._SENTRY_LAST_ERROR = None
        for k, v in self._saved_env.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v

    def test_disabled_by_default_and_when_flag_false(self):
        from utils.monitoring import get_runtime_telemetry
        from utils.sentry_config import init_sentry

        os.environ.pop("SENTRY_ENABLED", None)
        os.environ["SENTRY_DSN"] = SYNTHETIC_DSN
        self.assertFalse(init_sentry(transport=MockTransport()))
        self.assertEqual(get_runtime_telemetry()["external_monitoring"]["sentry"], "Disabled")

        os.environ["SENTRY_ENABLED"] = "false"
        self.assertFalse(init_sentry(transport=MockTransport()))

        os.environ.pop("SENTRY_DSN", None)
        self.assertEqual(get_runtime_telemetry()["external_monitoring"]["sentry"], "Not configured")

    def test_error_only_configuration_disables_tracing_profiling_logs_metrics_pii(self):
        from utils.monitoring import get_runtime_telemetry
        from utils.sentry_config import init_sentry

        mock = MockTransport()
        os.environ["SENTRY_ENABLED"] = "true"
        os.environ["SENTRY_DSN"] = SYNTHETIC_DSN
        os.environ["SENTRY_ENVIRONMENT"] = "staging"

        self.assertTrue(init_sentry(transport=mock))
        self.assertEqual(get_runtime_telemetry()["external_monitoring"]["sentry"], "Configured")

        opts = sentry_sdk.get_client().options
        self.assertEqual(opts["traces_sample_rate"], 0.0)
        self.assertEqual(opts["profile_session_sample_rate"], 0.0)
        self.assertIsNone(opts["profiler_mode"])
        self.assertFalse(opts["auto_session_tracking"])
        self.assertEqual(opts["max_request_body_size"], "never")
        self.assertFalse(opts["enable_db_query_source"])
        self.assertFalse(opts["enable_http_request_source"])

        dc = opts["data_collection"]
        self.assertFalse(dc["user_info"])
        self.assertEqual(dc["http_bodies"], [])
        self.assertEqual(dc["cookies"]["mode"], "off")
        self.assertEqual(dc["url_query_params"]["mode"], "off")
        self.assertFalse(dc["database_query_data"])
        self.assertFalse(dc["stack_frame_variables"])

        # Hard drop callbacks for logs, metrics, and spans
        self.assertIsNone(opts["before_send_log"]({"body": "log"}, {}))
        self.assertIsNone(opts["before_send_metric"]({"name": "m"}, {}))
        self.assertIsNone(opts["before_send_span"]({"op": "http"}, {}))

    def test_before_send_removes_all_prohibited_sensitive_data(self):
        from utils.sentry_config import capture_exception_safe, init_sentry

        mock = MockTransport()
        os.environ["SENTRY_ENABLED"] = "true"
        os.environ["SENTRY_DSN"] = SYNTHETIC_DSN
        os.environ["SENTRY_ENVIRONMENT"] = "staging"
        self.assertTrue(init_sentry(transport=mock))

        synthetic_fernet_key = Fernet.generate_key().decode()
        synthetic_jwt = "eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9.eyJzdWIiOiJ1X2VtcF85OTQyIn0.SflKxwRJSMeKKF2QT4fwpMeJf36POk6yJV_adQssw5c"
        synthetic_mongo = "mongodb+srv://clockin_user:SecretDbPass99@cluster0.example.mongodb.net/Clock-In"
        synthetic_enc = "enc:v1:gAAAAABnSyntheticCiphertextValue1234567890=="
        synthetic_b64_img = "data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwC"

        # Inject sensitive data into scope, request, user, extra, tags, breadcrumbs, stack locals, and exception message
        with sentry_sdk.new_scope() as scope:
            scope.set_user({"id": "u_emp_9942", "email": "priya.sharma@college.edu", "username": "Priya Sharma"})
            scope.set_extra("password", "SuperSecretPass#99!")
            scope.set_extra("pan", "ABCDE1234F")
            scope.set_extra("uan", "100900112233")
            scope.set_extra("bank_details", {"account_number": "00112233445566", "ifsc": "SBIN0001234"})
            scope.set_extra("salary", {"gross": 52000, "net_pay": 48000})
            scope.set_extra("location", {"lat": 12.9716, "lng": 77.5946})
            scope.set_extra("employee_name", "Priya Sharma")
            scope.set_extra("phone", "+919876543210")
            scope.set_extra("profile_photo", synthetic_b64_img)
            scope.set_extra("mongo_url", synthetic_mongo)
            scope.set_extra("pii_encryption_key", synthetic_fernet_key)

            def _attach_fake_request(event, hint):
                event["request"] = {
                    "method": "POST",
                    "url": "https://clockin-api-sg.onrender.com/api/me/photo/u_emp_9942?token=secret_qs_tok",
                    "query_string": "token=secret_qs_tok&pan=ABCDE1234F",
                    "cookies": {"session": "cookie_secret_xyz"},
                    "data": {"password": "SuperSecretPass#99!", "pan": "ABCDE1234F"},
                    "headers": {
                        "Authorization": f"Bearer {synthetic_jwt}",
                        "Cookie": "session=cookie_secret_xyz",
                        "X-Forwarded-For": "203.0.113.55",
                        "Content-Type": "application/json",
                        "X-Request-Id": "req-safe-123",
                    },
                }
                return event

            scope.add_event_processor(_attach_fake_request)

            # Raise synthetic exception with PII/secrets in BOTH local variables and exception message
            try:
                local_password = "LocalVarPassword#77!"
                local_pan = "FGHIJ5678K"
                raise RuntimeError(
                    f"Synthetic failure for employee_name=Priya emp_id=EMP9942 email=priya.sharma@college.edu "
                    f"phone=+919876543210 PAN=ABCDE1234F UAN=100900112233 IFSC=SBIN0001234 acct=00112233445566 "
                    f"salary=₹52,000 coords=12.9716, 77.5946 Bearer {synthetic_jwt} "
                    f"db={synthetic_mongo} key={synthetic_fernet_key} enc={synthetic_enc} "
                    f"doc=/files/org1/receipts/u_emp_9942/id.pdf img={synthetic_b64_img}"
                )
            except RuntimeError as exc:
                _ = (local_password, local_pan)
                capture_exception_safe(exc, request_id="req-safe-123")

        self.assertEqual(len(mock.events), 1, "Expected exactly 1 captured error event")
        ev = mock.events[0]
        serialized = json.dumps(ev)

        # Verify prohibited data is completely absent from the final serialized event payload
        forbidden_tokens = [
            "SuperSecretPass#99!",
            "LocalVarPassword#77!",
            "FGHIJ5678K",
            "Priya Sharma",
            "EMP9942",
            "u_emp_9942",
            "priya.sharma@college.edu",
            "9876543210",
            "ABCDE1234F",
            "100900112233",
            "00112233445566",
            "SBIN0001234",
            "52,000",
            "48000",
            "12.9716",
            "77.5946",
            synthetic_jwt,
            "cookie_secret_xyz",
            "secret_qs_tok",
            "203.0.113.55",
            "SecretDbPass99",
            "mongodb+srv://",
            synthetic_fernet_key,
            "gAAAAABnSyntheticCiphertextValue",
            "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwC",
            "/files/org1/receipts/u_emp_9942/id.pdf",
        ]
        for secret in forbidden_tokens:
            self.assertNotIn(secret, serialized, f"Sensitive data leaked into Sentry payload: {secret!r}")

        # Verify user, request.data, request.cookies, query_string, and stack frame vars are absent
        self.assertNotIn("user", ev)
        req = ev.get("request") or {}
        self.assertNotIn("data", req)
        self.assertNotIn("cookies", req)
        self.assertNotIn("query_string", req)
        headers = req.get("headers") or {}
        self.assertNotIn("Authorization", headers)
        self.assertNotIn("Cookie", headers)
        self.assertNotIn("X-Forwarded-For", headers)
        self.assertEqual(headers.get("Content-Type"), "application/json")
        self.assertEqual(headers.get("X-Request-Id"), "req-safe-123")

        for exc_val in (ev.get("exception") or {}).get("values", []):
            for frame in (exc_val.get("stacktrace") or {}).get("frames", []):
                self.assertNotIn("vars", frame, "Stack frame local variables must never be sent")

    def test_app_operates_normally_when_sentry_unavailable_or_invalid_dsn(self):
        from utils.sentry_config import capture_exception_safe, init_sentry

        # Invalid DSN fails open cleanly
        os.environ["SENTRY_ENABLED"] = "true"
        os.environ["SENTRY_DSN"] = "not-a-valid-dsn"
        self.assertFalse(init_sentry())
        capture_exception_safe(RuntimeError("No-op when init failed"))

        # Transport raising exception during capture never crashes caller
        os.environ["SENTRY_DSN"] = SYNTHETIC_DSN
        self.assertTrue(init_sentry(transport=FailingTransport()))
        capture_exception_safe(RuntimeError("Transport failure should be swallowed safely"))

    def test_stage5b2a_dsn_validation_quotes_prefixes_and_accurate_status_labels(self):
        from unittest.mock import patch
        from utils.monitoring import get_runtime_telemetry
        from utils.sentry_config import get_sentry_last_error, get_sentry_status_label, init_sentry

        # 1. Missing and empty DSN -> "Not configured"
        os.environ["SENTRY_ENABLED"] = "true"
        os.environ.pop("SENTRY_DSN", None)
        self.assertFalse(init_sentry(transport=MockTransport()))
        self.assertEqual(get_sentry_status_label(), "Not configured")
        self.assertIsNone(get_sentry_last_error())

        os.environ["SENTRY_DSN"] = "   "
        self.assertFalse(init_sentry(transport=MockTransport()))
        self.assertEqual(get_sentry_status_label(), "Not configured")

        # 2. Matching surrounding quotes (double & single) -> safely normalized -> "Configured"
        for wrapped in (f'"{SYNTHETIC_DSN}"', f"'{SYNTHETIC_DSN}'", f'  "{SYNTHETIC_DSN}"  '):
            os.environ["SENTRY_DSN"] = wrapped
            self.assertTrue(init_sentry(transport=MockTransport()))
            self.assertEqual(get_sentry_status_label(), "Configured")
            self.assertEqual(get_runtime_telemetry()["external_monitoring"]["sentry"], "Configured")
            self.assertIsNone(get_sentry_last_error())

        # 3. Incorrect env-var prefix -> "Invalid DSN"
        os.environ["SENTRY_DSN"] = f"SENTRY_DSN={SYNTHETIC_DSN}"
        self.assertFalse(init_sentry(transport=MockTransport()))
        self.assertEqual(get_sentry_status_label(), "Invalid DSN")
        self.assertEqual(get_sentry_last_error(), "InvalidDsn")

        # 4. Dashboard URL instead of ingest DSN -> "Invalid DSN"
        os.environ["SENTRY_DSN"] = "https://sentry.io/organizations/redether/projects/clockin/"
        self.assertFalse(init_sentry(transport=MockTransport()))
        self.assertEqual(get_sentry_status_label(), "Invalid DSN")
        self.assertEqual(get_sentry_last_error(), "InvalidDsn")

        # 5. Disabled tracking clears stale error and returns "Disabled"
        os.environ["SENTRY_ENABLED"] = "false"
        os.environ["SENTRY_DSN"] = SYNTHETIC_DSN
        self.assertFalse(init_sentry(transport=MockTransport()))
        self.assertEqual(get_sentry_status_label(), "Disabled")
        self.assertIsNone(get_sentry_last_error())

        # 6. SDK import failure -> "Initialization failed" (SdkImportError)
        os.environ["SENTRY_ENABLED"] = "true"
        os.environ["SENTRY_DSN"] = SYNTHETIC_DSN
        real_import = __import__

        def _fail_sentry_import(name, *args, **kwargs):
            if name == "sentry_sdk" or str(name).startswith("sentry_sdk."):
                raise ImportError("Simulated missing sentry_sdk")
            return real_import(name, *args, **kwargs)

        with patch("builtins.__import__", side_effect=_fail_sentry_import):
            self.assertFalse(init_sentry(transport=MockTransport()))
            self.assertEqual(get_sentry_status_label(), "Initialization failed")
            self.assertEqual(get_sentry_last_error(), "SdkImportError")

        # 7. SDK initialization failure -> "Initialization failed" (SdkInitError), zero DSN/raw exception in logs
        with (
            patch("sentry_sdk.init", side_effect=RuntimeError(f"Secret crash with {SYNTHETIC_DSN}")),
            self.assertLogs("clockin.sentry", level="WARNING") as log_cm,
        ):
            self.assertFalse(init_sentry(transport=MockTransport()))
            self.assertEqual(get_sentry_status_label(), "Initialization failed")
            self.assertEqual(get_sentry_last_error(), "SdkInitError")
        log_text = "\n".join(log_cm.output)
        self.assertIn("SdkInitError", log_text)
        self.assertNotIn(SYNTHETIC_DSN, log_text)
        self.assertNotIn("Secret crash", log_text)

        # 8. Successful recovery after configuration correction clears stale error -> "Configured"
        os.environ["SENTRY_DSN"] = SYNTHETIC_DSN
        self.assertTrue(init_sentry(transport=MockTransport()))
        self.assertEqual(get_sentry_status_label(), "Configured")
        self.assertEqual(get_runtime_telemetry()["external_monitoring"]["sentry"], "Configured")
        self.assertIsNone(get_sentry_last_error())


if __name__ == "__main__":
    unittest.main()
