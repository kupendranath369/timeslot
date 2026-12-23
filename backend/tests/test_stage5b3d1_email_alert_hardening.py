"""
Stage 5B.3D.1 — Automated Tests for Email Alert Reliability & Privacy Hardening.

Uses mocked Resend HTTP responses and isolated local/in-memory monitoring stores.
Zero real emails, zero production database or R2 writes.
"""
from __future__ import annotations

import asyncio
import os
import sys
import tempfile
import threading
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

BACKEND_DIR = Path(__file__).resolve().parent.parent
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))
if str(BACKEND_DIR / "scripts") not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR / "scripts"))

import backup_db  # noqa: E402
from utils import monitoring  # noqa: E402
from utils.backup_monitoring import (  # noqa: E402
    STATUS_KEYS,
    evaluate_alert_submission_health,
    get_default_monitor_store,
    publish_backup_status_detailed,
    publish_scheduler_status,
)


class _FailingMonitorStore:
    def get_json(self, key: str):
        raise ConnectionError("Simulated R2 outage on read")

    def put_json(self, key: str, payload: dict):
        raise ConnectionError("Simulated R2 outage on write")


class Stage5B3D1EmailAlertHardeningTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.mon_dir = Path(self.tmp.name)
        self.base_env = {
            "BACKUP_MONITOR_LOCAL_DIR": str(self.mon_dir),
            "RESEND_API_KEY": "re_test_stage5b3d1_mock",
            "BACKUP_ALERT_EMAIL": "ops-test@example.invalid",
            "BACKUP_ALERT_FROM": "alerts@mail.redether.tech",
            "ALERT_COOLDOWN_MINUTES": "60",
        }
        self.before_failures = monitoring._COUNTERS["email_failures"]

    def tearDown(self):
        self.tmp.cleanup()

    def test_01_successful_submission_idempotency_and_monitoring(self):
        mock_resp = MagicMock(status_code=200, headers={})
        t0 = datetime(2026, 12, 23, 12, 0, 0, tzinfo=timezone.utc)
        with patch.dict(os.environ, self.base_env, clear=False), patch("backup_db.requests.post", return_value=mock_resp) as mp:
            ok = backup_db.send_failure_alert(
                "[Clock-In] Automated Backup FAILED",
                "Error code: TimeoutError",
                alert_type="database_backup",
                error_code="TimeoutError",
                sleep_fn=lambda _: None,
                now_fn=lambda: t0,
            )
            store = get_default_monitor_store()
            doc, st = store.get_json(STATUS_KEYS["alert_submission"])
        self.assertTrue(ok)
        self.assertEqual(mp.call_count, 1)
        sent_headers = mp.call_args[1]["headers"]
        self.assertIn("Idempotency-Key", sent_headers)
        self.assertTrue(sent_headers["Idempotency-Key"].startswith("clockin-alert-database_backup-TimeoutError-"))
        self.assertEqual(monitoring._COUNTERS["email_failures"], self.before_failures)
        health = evaluate_alert_submission_health(doc, st)
        self.assertEqual(health["last_submission_status"], "Submitted")
        self.assertFalse(health["delivery_confirmed"])

    def test_02_permanent_4xx_rejection_no_retry_counts_once_no_cooldown(self):
        for status_code in (400, 403, 422):
            before = monitoring._COUNTERS["email_failures"]
            mock_resp = MagicMock(status_code=status_code, headers={})
            sleeps: list[float] = []
            with patch.dict(os.environ, self.base_env, clear=False), patch("backup_db.requests.post", return_value=mock_resp) as mp:
                ok = backup_db.send_failure_alert(
                    "[Clock-In] Automated Backup FAILED",
                    "Error code: ClientError",
                    alert_type="database_backup",
                    error_code="ClientError",
                    sleep_fn=sleeps.append,
                )
                store = get_default_monitor_store()
                doc, _ = store.get_json(STATUS_KEYS["alert_submission"])
            self.assertFalse(ok)
            self.assertEqual(mp.call_count, 1, f"HTTP {status_code} must not retry")
            self.assertEqual(sleeps, [])
            self.assertEqual(monitoring._COUNTERS["email_failures"], before + 1)
            # Failed submission must NOT activate cooldown
            dedup_entry = (doc.get("dedup_state") or {}).get("database_backup:ClientError") or {}
            self.assertNotIn("last_submitted_at", dedup_entry)
            self.assertNotIn("inflight_until", dedup_entry)

    def test_03_network_timeout_retries_with_stable_idempotency_key_and_recovers(self):
        sleeps: list[float] = []
        mock_ok = MagicMock(status_code=200, headers={})
        t0 = datetime(2026, 12, 23, 12, 0, 0, tzinfo=timezone.utc)
        with patch.dict(os.environ, self.base_env, clear=False), patch(
            "backup_db.requests.post",
            side_effect=[TimeoutError("read timed out"), mock_ok],
        ) as mp:
            ok = backup_db.send_failure_alert(
                "[Clock-In] Incremental Journal Export FAILED",
                "Error code: NetworkTimeout",
                alert_type="incremental_journal",
                error_code="NetworkTimeout",
                sleep_fn=sleeps.append,
                now_fn=lambda: t0,
            )
        self.assertTrue(ok)
        self.assertEqual(mp.call_count, 2)
        self.assertEqual(len(sleeps), 1)
        self.assertGreaterEqual(sleeps[0], 0.5)
        key1 = mp.call_args_list[0][1]["headers"]["Idempotency-Key"]
        key2 = mp.call_args_list[1][1]["headers"]["Idempotency-Key"]
        self.assertEqual(key1, key2, "Idempotency-Key must remain identical across retries")
        self.assertEqual(monitoring._COUNTERS["email_failures"], self.before_failures)

    def test_04_retry_exhaustion_max_two_retries_counts_failure_once(self):
        sleeps: list[float] = []
        mock_503 = MagicMock(status_code=503, headers={})
        with patch.dict(os.environ, self.base_env, clear=False), patch(
            "backup_db.requests.post",
            return_value=mock_503,
        ) as mp:
            ok = backup_db.send_failure_alert(
                "[Clock-In] Automated Backup FAILED",
                "Error code: PyMongoError",
                alert_type="database_backup",
                error_code="PyMongoError",
                sleep_fn=sleeps.append,
            )
        self.assertFalse(ok)
        self.assertEqual(mp.call_count, 3, "Initial attempt + max 2 retries = 3 total attempts")
        self.assertEqual(len(sleeps), 2)
        self.assertEqual(monitoring._COUNTERS["email_failures"], self.before_failures + 1)

    def test_05_rate_limiting_429_respects_retry_after_without_premature_retry(self):
        sleeps: list[float] = []
        r429_ok = MagicMock(status_code=429, headers={"Retry-After": "3"})
        r200 = MagicMock(status_code=200, headers={})
        with patch.dict(os.environ, self.base_env, clear=False), patch(
            "backup_db.requests.post",
            side_effect=[r429_ok, r200],
        ) as mp:
            ok = backup_db.send_failure_alert(
                "[Clock-In] Employee Storage Backup FAILED",
                "Error code: ClientError",
                alert_type="storage_backup",
                error_code="ClientError",
                sleep_fn=sleeps.append,
            )
        self.assertTrue(ok)
        self.assertEqual(mp.call_count, 2)
        self.assertEqual(sleeps, [3.0])

        # Long Retry-After (>30s) must NOT retry prematurely — fail cleanly as AlertRateLimited
        sleeps_long: list[float] = []
        r429_long = MagicMock(status_code=429, headers={"Retry-After": "120"})
        with patch.dict(os.environ, self.base_env, clear=False), patch(
            "backup_db.requests.post",
            return_value=r429_long,
        ) as mp2:
            ok2 = backup_db.send_failure_alert(
                "[Clock-In] Employee Storage Backup FAILED",
                "Error code: TimeoutError",
                alert_type="storage_backup",
                error_code="TimeoutError",
                sleep_fn=sleeps_long.append,
            )
        self.assertFalse(ok2)
        self.assertEqual(mp2.call_count, 1, "Must not retry prematurely when Retry-After exceeds max wait")
        self.assertEqual(sleeps_long, [])

    def test_06_duplicate_suppression_isolates_alert_types_and_error_codes(self):
        mock_ok = MagicMock(status_code=200, headers={})
        t0 = datetime(2026, 12, 23, 12, 0, 0, tzinfo=timezone.utc)
        t1 = t0 + timedelta(minutes=15)
        with patch.dict(os.environ, self.base_env, clear=False), patch("backup_db.requests.post", return_value=mock_ok) as mp:
            # 1st alert -> sent
            self.assertTrue(backup_db.send_failure_alert("DB Fail", "Error code: TimeoutError", alert_type="database_backup", error_code="TimeoutError", sleep_fn=lambda _: None, now_fn=lambda: t0))
            # Duplicate within 60m -> suppressed
            self.assertFalse(backup_db.send_failure_alert("DB Fail", "Error code: TimeoutError", alert_type="database_backup", error_code="TimeoutError", sleep_fn=lambda _: None, now_fn=lambda: t1))
            # Different error_code -> NOT suppressed
            self.assertTrue(backup_db.send_failure_alert("DB Fail", "Error code: OperationFailure", alert_type="database_backup", error_code="OperationFailure", sleep_fn=lambda _: None, now_fn=lambda: t1))
            # Different alert_type with same error_code -> NOT suppressed
            self.assertTrue(backup_db.send_failure_alert("Journal Fail", "Error code: TimeoutError", alert_type="incremental_journal", error_code="TimeoutError", sleep_fn=lambda _: None, now_fn=lambda: t1))
        self.assertEqual(mp.call_count, 3)
        self.assertEqual(monitoring._COUNTERS["email_failures"], self.before_failures)

    def test_07_concurrent_identical_failures_send_once(self):
        mock_ok = MagicMock(status_code=200, headers={})
        t0 = datetime(2026, 12, 23, 12, 0, 0, tzinfo=timezone.utc)
        barrier = threading.Barrier(2)
        outcomes: list[bool] = []

        def worker():
            barrier.wait()
            res = backup_db.send_failure_alert(
                "[Clock-In] Automated Backup FAILED",
                "Error code: AutoReconnect",
                alert_type="database_backup",
                error_code="AutoReconnect",
                sleep_fn=lambda _: None,
                now_fn=lambda: t0,
            )
            outcomes.append(res)

        with patch.dict(os.environ, self.base_env, clear=False), patch("backup_db.requests.post", return_value=mock_ok) as mp:
            threads = [threading.Thread(target=worker) for _ in range(2)]
            for th in threads:
                th.start()
            for th in threads:
                th.join(timeout=5)
        self.assertEqual(mp.call_count, 1)
        self.assertEqual(outcomes.count(True), 1)
        self.assertEqual(outcomes.count(False), 1)

    def test_08_cooldown_expiry_and_recovery_reset(self):
        mock_ok = MagicMock(status_code=200, headers={})
        t0 = datetime(2026, 12, 23, 12, 0, 0, tzinfo=timezone.utc)
        t_after_expiry = t0 + timedelta(minutes=61)
        t_soon_after_recovery = t_after_expiry + timedelta(minutes=5)
        with patch.dict(os.environ, self.base_env, clear=False), patch("backup_db.requests.post", return_value=mock_ok) as mp:
            # First failure -> sent
            self.assertTrue(backup_db.send_failure_alert("DB Fail", "Error code: TimeoutError", alert_type="database_backup", error_code="TimeoutError", sleep_fn=lambda _: None, now_fn=lambda: t0))
            # After cooldown expires (61m) -> sent again
            self.assertTrue(backup_db.send_failure_alert("DB Fail", "Error code: TimeoutError", alert_type="database_backup", error_code="TimeoutError", sleep_fn=lambda _: None, now_fn=lambda: t_after_expiry))
            # Recovery clears cooldown for database_backup
            publish_backup_status_detailed("database", success=True, duration_ms=100, encrypted=True, uploaded_to_r2=True, verified_in_r2=True)
            # New failure only 5m after recovery -> alerts immediately!
            self.assertTrue(backup_db.send_failure_alert("DB Fail", "Error code: TimeoutError", alert_type="database_backup", error_code="TimeoutError", sleep_fn=lambda _: None, now_fn=lambda: t_soon_after_recovery))

            # Scheduler recovery also resets missed_checkout_scheduler cooldown
            self.assertTrue(backup_db.send_failure_alert("Sched Fail", "Error code: RuntimeError", alert_type="missed_checkout_scheduler", error_code="RuntimeError", sleep_fn=lambda _: None, now_fn=lambda: t0))
            publish_scheduler_status(success=True, duration_ms=50, records_processed=3, failures_count=0)
            self.assertTrue(backup_db.send_failure_alert("Sched Fail", "Error code: RuntimeError", alert_type="missed_checkout_scheduler", error_code="RuntimeError", sleep_fn=lambda _: None, now_fn=lambda: t0 + timedelta(minutes=2)))
        self.assertEqual(mp.call_count, 5)

    def test_09_r2_unavailability_fails_open_safely(self):
        mock_ok = MagicMock(status_code=200, headers={})
        with patch.dict(os.environ, self.base_env, clear=False), patch("backup_db.requests.post", return_value=mock_ok) as mp:
            ok = backup_db.send_failure_alert(
                "[Clock-In] Automated Backup FAILED",
                "Error code: TimeoutError",
                alert_type="database_backup",
                error_code="TimeoutError",
                store=_FailingMonitorStore(),
                sleep_fn=lambda _: None,
            )
        self.assertTrue(ok)
        self.assertEqual(mp.call_count, 1)

    def test_10_privacy_allowlist_strips_raw_exception_pii_and_secrets(self):
        mock_ok = MagicMock(status_code=200, headers={})
        raw_leak = RuntimeError(
            "emp_id=EMP999 email=priya@college.edu PAN=ABCDE1234F UAN=100900112233 "
            "mongodb+srv://admin:TopSecretPass@cluster0.mongodb.net/Clock-In "
            "gps=12.9716, 77.5946 salary=₹65,000 punch_in=09:00"
        )
        with patch.dict(os.environ, self.base_env, clear=False), patch("backup_db.requests.post", return_value=mock_ok) as mp:
            ok = backup_db.send_failure_alert(
                "[Clock-In] Automated Backup FAILED",
                str(raw_leak),
                alert_type="database_backup",
                error_code=raw_leak,
                sleep_fn=lambda _: None,
            )
        self.assertTrue(ok)
        body = mp.call_args[1]["json"]["text"]
        self.assertIn("Error code: RuntimeError", body)
        for forbidden in ["EMP999", "priya@college.edu", "ABCDE1234F", "100900112233", "TopSecretPass", "cluster0.mongodb.net", "12.9716", "65,000", "09:00"]:
            self.assertNotIn(forbidden, body)

    def test_11_auth_email_failure_increments_counter_and_preserves_503_in_prod(self):
        from fastapi import HTTPException
        from routers import employee_auth

        before = monitoring._COUNTERS["email_failures"]
        mock_500 = MagicMock(status_code=500, text="Internal Error")
        fake_db = MagicMock()
        fake_db.email_outbox.insert_one = AsyncMock()

        with patch.dict(
            os.environ,
            {"APP_ENV": "production", "EMAIL_PROVIDER": "resend", "RESEND_API_KEY": "re_test_mock", "SMTP_FROM": "noreply@mail.redether.tech"},
            clear=False,
        ), patch.object(employee_auth, "requests") as mock_req, patch.object(employee_auth, "db", fake_db):
            mock_req.post.return_value = mock_500
            with self.assertRaises(HTTPException) as ctx:
                asyncio.run(
                    employee_auth._dispatch_institutional_email(
                        "org1",
                        "u1",
                        "staff@example.invalid",
                        "Clock-In Account Verification Code",
                        "Code: 123456",
                        "verify",
                        "tok1",
                    )
                )
        self.assertEqual(ctx.exception.status_code, 503)
        self.assertEqual(monitoring._COUNTERS["email_failures"], before + 1)

    def test_12_r2_etag_conditional_cas_initial_create_and_conflict(self):
        from utils.backup_monitoring import R2MonitorStore, acquire_alert_dispatch_slot

        class _FakeR2S3:
            def __init__(self):
                self.lock = threading.Lock()
                self.objects: dict[str, tuple[bytes, str]] = {}
                self.ver = 0
                self.if_none_match_seen = 0
                self.if_match_seen = 0
                self.conflicts = 0

            def get_object(self, Bucket, Key):
                with self.lock:
                    if Key not in self.objects:
                        err = Exception("NoSuchKey")
                        err.response = {"Error": {"Code": "NoSuchKey"}}
                        raise err
                    raw, etag = self.objects[Key]
                    body = MagicMock()
                    body.read.return_value = raw
                    return {"Body": body, "ETag": etag}

            def put_object(self, Bucket, Key, Body, ContentType="application/json", **kwargs):
                with self.lock:
                    if kwargs.get("IfNoneMatch") == "*":
                        self.if_none_match_seen += 1
                        if Key in self.objects:
                            self.conflicts += 1
                            err = Exception("PreconditionFailed")
                            err.response = {"Error": {"Code": "PreconditionFailed"}, "ResponseMetadata": {"HTTPStatusCode": 412}}
                            raise err
                    elif "IfMatch" in kwargs:
                        self.if_match_seen += 1
                        if Key not in self.objects or self.objects[Key][1] != kwargs["IfMatch"]:
                            self.conflicts += 1
                            err = Exception("PreconditionFailed")
                            err.response = {"Error": {"Code": "PreconditionFailed"}, "ResponseMetadata": {"HTTPStatusCode": 412}}
                            raise err
                    self.ver += 1
                    etag = f'"etag-v{self.ver}"'
                    self.objects[Key] = (Body, etag)
                    return {"ETag": etag}

        fake_s3 = _FakeR2S3()
        r2_env = {
            **self.base_env,
            "BACKUP_MONITOR_LOCAL_DIR": "",
            "BACKUP_MONITOR_S3_BUCKET": "clockin-backup-status",
            "BACKUP_MONITOR_S3_ENDPOINT_URL": "https://acct.r2.cloudflarestorage.com",
            "BACKUP_MONITOR_S3_ACCESS_KEY_ID": "ak",
            "BACKUP_MONITOR_S3_SECRET_ACCESS_KEY": "sk",
        }
        with patch.dict(os.environ, r2_env, clear=False):
            store = R2MonitorStore()
            store._client = fake_s3
            t0 = datetime(2026, 12, 23, 12, 0, 0, tzinfo=timezone.utc)

            # Initial creation uses IfNoneMatch="*"
            ok1, reason1, inc1 = acquire_alert_dispatch_slot("database_backup", "TimeoutError", store=store, now=t0)
            self.assertTrue(ok1)
            self.assertEqual(reason1, "acquired")
            self.assertTrue(bool(inc1))
            self.assertEqual(fake_s3.if_none_match_seen, 1)

            # Direct conditional conflict test: stale IfMatch fails with PreconditionFailed
            written, err_reason = store.put_json_conditional(
                STATUS_KEYS["alert_submission"], {"stale": True}, if_match='"stale-etag"'
            )
            self.assertFalse(written)
            self.assertEqual(err_reason, "PreconditionFailed")
            self.assertEqual(fake_s3.conflicts, 1)

            # Second independent worker attempting same alert sees inflight_duplicate
            ok2, reason2, _ = acquire_alert_dispatch_slot("database_backup", "TimeoutError", store=store, now=t0)
            self.assertFalse(ok2)
            self.assertEqual(reason2, "inflight_duplicate")

    def test_13_concurrent_different_alert_types_preserve_both_states(self):
        mock_ok = MagicMock(status_code=200, headers={})
        t0 = datetime(2026, 12, 23, 12, 0, 0, tzinfo=timezone.utc)
        barrier = threading.Barrier(2)
        results: list[bool] = []

        def run_alert(atype: str):
            barrier.wait()
            results.append(
                backup_db.send_failure_alert(
                    f"Fail {atype}",
                    "Error code: TimeoutError",
                    alert_type=atype,
                    error_code="TimeoutError",
                    sleep_fn=lambda _: None,
                    now_fn=lambda: t0,
                )
            )

        with patch.dict(os.environ, self.base_env, clear=False), patch("backup_db.requests.post", return_value=mock_ok) as mp:
            t1 = threading.Thread(target=run_alert, args=("database_backup",))
            t2 = threading.Thread(target=run_alert, args=("incremental_journal",))
            t1.start()
            t2.start()
            t1.join(timeout=5)
            t2.join(timeout=5)
            store = get_default_monitor_store()
            doc, st = store.get_json(STATUS_KEYS["alert_submission"])
        self.assertEqual(st, "ok")
        self.assertEqual(results, [True, True])
        self.assertEqual(mp.call_count, 2)
        dedup = doc.get("dedup_state") or {}
        self.assertIn("database_backup:TimeoutError", dedup)
        self.assertIn("incremental_journal:TimeoutError", dedup)

    def test_14_idempotency_identical_across_retries_and_fresh_after_recovery(self):
        t0 = datetime(2026, 12, 23, 12, 0, 0, tzinfo=timezone.utc)
        t_after_recovery = t0 + timedelta(minutes=5)  # Still inside same 60m clock window!
        mock_ok = MagicMock(status_code=200, headers={})
        with patch.dict(os.environ, self.base_env, clear=False), patch(
            "backup_db.requests.post",
            side_effect=[TimeoutError("slow net"), mock_ok, mock_ok],
        ) as mp:
            # Incident 1: fails on attempt 1, succeeds on retry 2
            self.assertTrue(
                backup_db.send_failure_alert(
                    "[Clock-In] Automated Backup FAILED",
                    "Error code: TimeoutError",
                    alert_type="database_backup",
                    error_code="TimeoutError",
                    sleep_fn=lambda _: None,
                    now_fn=lambda: t0,
                )
            )
            # Recovery clears cooldown
            publish_backup_status_detailed("database", success=True, duration_ms=80, encrypted=True, uploaded_to_r2=True, verified_in_r2=True)
            # Incident 2 (5 min later, same hour): MUST get a fresh Idempotency-Key!
            self.assertTrue(
                backup_db.send_failure_alert(
                    "[Clock-In] Automated Backup FAILED",
                    "Error code: TimeoutError",
                    alert_type="database_backup",
                    error_code="TimeoutError",
                    sleep_fn=lambda _: None,
                    now_fn=lambda: t_after_recovery,
                )
            )
        self.assertEqual(mp.call_count, 3)
        # Retries of Incident 1 have identical Idempotency-Key AND identical payload
        self.assertEqual(mp.call_args_list[0][1]["headers"]["Idempotency-Key"], mp.call_args_list[1][1]["headers"]["Idempotency-Key"])
        self.assertEqual(mp.call_args_list[0][1]["json"], mp.call_args_list[1][1]["json"])
        # Incident 2 after recovery has a FRESH Idempotency-Key (never collides with Resend 24h cache)
        self.assertNotEqual(mp.call_args_list[1][1]["headers"]["Idempotency-Key"], mp.call_args_list[2][1]["headers"]["Idempotency-Key"])

    def test_15_lease_duration_exceeds_retry_window_and_blocks_slow_duplicate(self):
        from utils.backup_monitoring import ALERT_INFLIGHT_LEASE_SECONDS, acquire_alert_dispatch_slot

        self.assertGreaterEqual(ALERT_INFLIGHT_LEASE_SECONDS, 90)
        t0 = datetime(2026, 12, 23, 12, 0, 0, tzinfo=timezone.utc)
        t_during_slow_retry = t0 + timedelta(seconds=55)  # Beyond old 45s lease, within new 120s lease
        with patch.dict(os.environ, self.base_env, clear=False):
            store = get_default_monitor_store()
            ok1, reason1, _ = acquire_alert_dispatch_slot("database_backup", "TimeoutError", store=store, now=t0)
            self.assertTrue(ok1)
            self.assertEqual(reason1, "acquired")
            ok2, reason2, _ = acquire_alert_dispatch_slot("database_backup", "TimeoutError", store=store, now=t_during_slow_retry)
            self.assertFalse(ok2)
            self.assertEqual(reason2, "inflight_duplicate")


if __name__ == "__main__":
    unittest.main(verbosity=2)
