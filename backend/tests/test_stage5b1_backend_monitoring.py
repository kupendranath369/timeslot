"""
Stage 5B.1 — Isolated Synthetic Test Suite for Backend Monitoring & Privacy Hardening.

Tests strictly against isolated local/in-memory stores and mocked HTTP transports:
- Zero production DB access
- Zero live R2 calls
- Zero real emails or external alerts
"""
from __future__ import annotations

import io
import json
import os
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import MagicMock, patch

BACKEND_DIR = Path(__file__).resolve().parent.parent
SCRIPTS_DIR = BACKEND_DIR / "scripts"
for p in (str(BACKEND_DIR), str(SCRIPTS_DIR)):
    if p not in sys.path:
        sys.path.insert(0, p)

import backup_db
import process_missed_checkouts as pmc
from utils.backup_monitoring import (
    LocalMonitorStore,
    STATUS_KEYS,
    clear_monitoring_cache,
    evaluate_alert_submission_health,
    evaluate_scheduler_health,
    get_cached_backup_monitoring_snapshot,
    is_uptime_monitor_configured,
    publish_alert_submission_status,
    publish_scheduler_status,
    sanitize_alert_summary,
    sanitize_allowlisted_error_code,
)


class _UnavailableStore:
    def is_configured(self) -> bool:
        return True

    def get_json(self, key: str):
        return None, "unavailable"

    def put_json(self, key: str, payload: dict) -> None:
        raise ConnectionError("Simulated R2 outage")


class Stage5B1BackendMonitoringTests(unittest.TestCase):
    def setUp(self) -> None:
        clear_monitoring_cache()

    def tearDown(self) -> None:
        clear_monitoring_cache()

    # 1. Successful scheduler execution + cross-process / restart persistence
    def test_01_successful_scheduler_run_and_restart_persistence(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            mon_dir = Path(td) / "monitor"
            env = {
                "BACKUP_MONITOR_LOCAL_DIR": str(mon_dir),
                "MISSED_CHECKOUT_SCHEDULER_ENABLED": "true",
            }
            fake_missed = {"processed": 4, "flagged": 4, "failures": 0}
            fake_audit = {"recovered": 1, "failures": 0}
            buf = io.StringIO()
            with (
                patch.dict(os.environ, env, clear=False),
                patch.object(pmc, "process_missed_checkouts", return_value=fake_missed),
                patch.object(pmc, "sweep_pending_attendance_audits", return_value=fake_audit),
                patch("sys.argv", ["process_missed_checkouts.py"]),
                redirect_stdout(buf),
                self.assertRaises(SystemExit) as cm,
            ):
                pmc.main()
            self.assertEqual(cm.exception.code, 0)

            # Simulate web process restart / separate container: clear in-memory cache and read fresh
            clear_monitoring_cache()
            with patch.dict(os.environ, env, clear=False):
                snap = get_cached_backup_monitoring_snapshot(force_refresh=True)
            sc = snap["missed_checkout_scheduler"]
            self.assertEqual(sc["status"], "Healthy")
            self.assertEqual(sc["records_processed"], 4)
            self.assertEqual(sc["failures_count"], 0)
            self.assertIsNotNone(sc["last_successful_execution"])
            self.assertIsNotNone(sc["last_attempted_execution"])
            self.assertIsNotNone(sc["next_expected_execution"])
            self.assertIsNotNone(sc["last_monitoring_update"])
            self.assertEqual(snap["monitoring_freshness"]["status"], "fresh")

    # 2. Failed scheduler execution preserves prior success & redacts raw exception secrets/PII
    def test_02_failed_scheduler_privacy_redaction_and_prior_success_preserved(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            mon_dir = Path(td) / "monitor"
            store = LocalMonitorStore(mon_dir)
            # Seed a prior successful run
            publish_scheduler_status(success=True, duration_ms=110, records_processed=3, failures_count=0, store=store)

            secret_exc = RuntimeError(
                "Auth failed for priya@college.edu phone +919876543210 PAN ABCDE1234F "
                "salary ₹72,000 gps 12.9716, 77.5946 mongodb+srv://admin:SuperSecret@cluster.mongodb.net/db "
                "Bearer eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiJ1MSJ9.sig biometric_secret=bio_xyz_99"
            )
            captured_posts: list[dict] = []

            def _fake_post(url, *, headers=None, json=None, timeout=None):
                captured_posts.append({"url": url, "json": json, "timeout": timeout})
                resp = MagicMock()
                resp.status_code = 200
                return resp

            env = {
                "BACKUP_MONITOR_LOCAL_DIR": str(mon_dir),
                "RESEND_API_KEY": "re_test_synthetic_key",
                "BACKUP_ALERT_EMAIL": "ops@example.com",
            }
            err_buf = io.StringIO()
            with (
                patch.dict(os.environ, env, clear=False),
                patch.object(pmc, "process_missed_checkouts", side_effect=secret_exc),
                patch("backup_db.requests.post", side_effect=_fake_post),
                patch("sys.argv", ["process_missed_checkouts.py"]),
                redirect_stderr(err_buf),
                self.assertRaises(SystemExit) as cm,
            ):
                pmc.main()
            self.assertEqual(cm.exception.code, 1)

            # Verify ZERO PII/secrets in stderr, outbound alert payload, OR persisted manifest
            raw_manifest = (mon_dir / STATUS_KEYS["missed_checkout_scheduler"]).read_text(encoding="utf-8")
            alert_body = json.dumps(captured_posts[0]["json"]) if captured_posts else ""
            combined = err_buf.getvalue() + "\n" + alert_body + "\n" + raw_manifest
            for leaked in ("priya@college.edu", "9876543210", "ABCDE1234F", "72,000", "12.9716", "SuperSecret", "eyJhbGciOiJIUzI1NiJ9", "bio_xyz_99"):
                self.assertNotIn(leaked, combined)

            self.assertEqual(len(captured_posts), 1)
            self.assertIn("Error code: RuntimeError", captured_posts[0]["json"]["text"])

            # Verify monitoring state: Failed with prior last_successful_execution preserved
            snap = get_cached_backup_monitoring_snapshot(store=store)
            self.assertEqual(snap["missed_checkout_scheduler"]["status"], "Failed")
            self.assertEqual(snap["missed_checkout_scheduler"]["error_code"], "RuntimeError")
            self.assertIsNotNone(snap["missed_checkout_scheduler"]["last_successful_execution"])
            # Alert submission recorded accurately and distinguishes submission from confirmed delivery
            al = snap["alert_submission"]
            self.assertEqual(al["last_submission_status"], "Submitted")
            self.assertIsNotNone(al["last_successful_submission"])
            self.assertFalse(al["delivery_confirmed"])

    # 3. Scheduler never configured vs configured pending first run (never Healthy without success)
    def test_03_scheduler_not_configured_and_pending_first_run(self) -> None:
        not_cfg = evaluate_scheduler_health(None, "missing", configured=False)
        self.assertEqual(not_cfg["status"], "Not configured")
        self.assertIsNone(not_cfg["next_expected_execution"])

        pending = evaluate_scheduler_health(None, "missing", configured=True)
        self.assertEqual(pending["status"], "Pending first run")
        self.assertNotEqual(pending["status"], "Healthy")
        self.assertIsNotNone(pending["next_expected_execution"])

        no_store = evaluate_scheduler_health(None, "not_configured", configured=False)
        self.assertEqual(no_store["status"], "Not configured")

    # 4. Missing, corrupted, delayed/stale manifests, and R2 unavailable
    def test_04_corrupt_delayed_and_unavailable_manifests(self) -> None:
        now = datetime(2026, 12, 23, 12, 0, 0, tzinfo=timezone.utc)
        # Corrupt manifest -> Monitoring unavailable
        corrupt = evaluate_scheduler_health(None, "corrupt", now=now, configured=True)
        self.assertEqual(corrupt["status"], "Monitoring unavailable")

        # Empty dict manifest -> Monitoring unavailable
        empty_doc = evaluate_scheduler_health({}, "ok", now=now, configured=True)
        self.assertEqual(empty_doc["status"], "Monitoring unavailable")

        # Stale/Delayed (>3h old) -> Delayed
        stale_doc = {
            "updated_at": (now - timedelta(hours=5)).isoformat(),
            "last_attempt": {"at": (now - timedelta(hours=5)).isoformat(), "status": "ok"},
            "last_successful_run": {
                "at": (now - timedelta(hours=5)).isoformat(),
                "duration_ms": 90,
                "records_processed": 2,
                "failures_count": 0,
            },
        }
        delayed = evaluate_scheduler_health(stale_doc, "ok", now=now, configured=True)
        self.assertEqual(delayed["status"], "Delayed")
        self.assertEqual(delayed["age_hours"], 5.0)

        # R2 service unavailable -> Monitoring unavailable + non-fatal write
        unavail_store = _UnavailableStore()
        snap = get_cached_backup_monitoring_snapshot(store=unavail_store)
        self.assertEqual(snap["missed_checkout_scheduler"]["status"], "Monitoring unavailable")
        self.assertEqual(snap["alert_submission"]["last_submission_status"], "Monitoring unavailable")
        self.assertEqual(snap["monitoring_freshness"]["status"], "unavailable")
        pub_res = publish_scheduler_status(success=True, duration_ms=50, store=unavail_store)
        self.assertFalse(pub_res["monitoring_status_published"])
        self.assertEqual(pub_res["monitoring_error_code"], "ConnectionError")

    # 5. Alert submission failure, not-configured, and non-recursion
    def test_05_alert_submission_failure_and_scrubbing(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            mon_dir = Path(td) / "monitor"
            # Missing RESEND_API_KEY -> Not configured
            with patch.dict(os.environ, {"BACKUP_MONITOR_LOCAL_DIR": str(mon_dir), "RESEND_API_KEY": "", "BACKUP_ALERT_EMAIL": ""}, clear=False):
                ok = backup_db.send_failure_alert("Test", "Detail", alert_type="database_backup")
            self.assertFalse(ok)
            snap = get_cached_backup_monitoring_snapshot(store=LocalMonitorStore(mon_dir))
            self.assertEqual(snap["alert_submission"]["last_submission_status"], "Not configured")
            self.assertFalse(snap["alert_submission"]["delivery_confirmed"])

            # HTTP 502 from Resend -> Failed (AlertHttpError)
            bad_resp = MagicMock()
            bad_resp.status_code = 502
            with (
                patch.dict(os.environ, {"BACKUP_MONITOR_LOCAL_DIR": str(mon_dir), "RESEND_API_KEY": "re_test", "BACKUP_ALERT_EMAIL": "a@b.com"}, clear=False),
                patch("backup_db.requests.post", return_value=bad_resp),
            ):
                ok2 = backup_db.send_failure_alert("Alert", "Error for user@org.com PAN ABCDE1234F", alert_type="database_backup")
            self.assertFalse(ok2)
            snap2 = get_cached_backup_monitoring_snapshot(store=LocalMonitorStore(mon_dir))
            self.assertEqual(snap2["alert_submission"]["last_submission_status"], "Failed")
            self.assertEqual(snap2["alert_submission"]["last_attempt"]["error_code"], "AlertHttpError")

            # Allowlist maps arbitrary unknown exception classes to UnhandledError
            class CustomInternalSecretError(Exception):
                pass
            self.assertEqual(sanitize_allowlisted_error_code(CustomInternalSecretError("secret")), "UnhandledError")
            scrubbed = sanitize_alert_summary("Failed mongodb://u:p@host/db token=abc123")
            self.assertNotIn("u:p@host", scrubbed)
            self.assertNotIn("abc123", scrubbed)

    # 6. Cache freshness & uptime URL validation
    def test_06_cache_freshness_and_uptime_validation(self) -> None:
        with patch.dict(os.environ, {"UPTIME_MONITOR_URL": ""}, clear=False):
            self.assertFalse(is_uptime_monitor_configured())
        with patch.dict(os.environ, {"UPTIME_MONITOR_URL": "http://insecure.local"}, clear=False):
            self.assertFalse(is_uptime_monitor_configured())
        with patch.dict(os.environ, {"UPTIME_MONITOR_URL": "https://stats.uptimerobot.com/example"}, clear=False):
            self.assertTrue(is_uptime_monitor_configured())

        with tempfile.TemporaryDirectory() as td:
            mon_dir = Path(td) / "monitor"
            with patch.dict(os.environ, {"BACKUP_MONITOR_LOCAL_DIR": str(mon_dir)}, clear=False):
                s1 = get_cached_backup_monitoring_snapshot(force_refresh=True, now_monotonic=100.0)
                self.assertEqual(s1["monitoring_freshness"]["status"], "fresh")
                s2 = get_cached_backup_monitoring_snapshot(now_monotonic=120.0)
                self.assertEqual(s2["monitoring_freshness"]["status"], "cached")
                self.assertEqual(s2["monitoring_freshness"]["cache_age_seconds"], 20.0)

    # 7. Super Admin System Health API access control & backward compatibility (direct ASGI invocation)
    def test_07_super_admin_health_api_rbac_and_backward_compatibility(self) -> None:
        import asyncio
        import server

        async def _asgi_get(path: str, headers: dict[str, str] | None = None) -> tuple[int, dict]:
            raw_headers = [
                (k.lower().encode("latin-1"), v.encode("latin-1"))
                for k, v in (headers or {}).items()
            ]
            scope = {
                "type": "http",
                "asgi": {"version": "3.0"},
                "http_version": "1.1",
                "method": "GET",
                "scheme": "http",
                "path": path,
                "raw_path": path.encode("ascii"),
                "query_string": b"",
                "headers": raw_headers,
                "client": ("127.0.0.1", 50000),
                "server": ("testserver", 80),
            }
            status_code = 0
            chunks: list[bytes] = []

            async def _receive():
                return {"type": "http.request", "body": b"", "more_body": False}

            async def _send(message):
                nonlocal status_code
                if message["type"] == "http.response.start":
                    status_code = int(message["status"])
                elif message["type"] == "http.response.body":
                    chunks.append(message.get("body", b""))

            await server.app(scope, _receive, _send)
            raw_body = b"".join(chunks).decode("utf-8")
            return status_code, json.loads(raw_body) if raw_body else {}

        class _FakeCursor:
            async def to_list(self, n):
                return []

        class _FakeColl:
            def __init__(self, doc=None, count=2):
                self._doc = doc
                self._count = count

            async def find_one(self, *args, **kwargs):
                return self._doc

            def find(self, *args, **kwargs):
                return _FakeCursor()

            async def count_documents(self, *args, **kwargs):
                return self._count

        class _FakeAsyncDB:
            def __init__(self, user_doc=None, org_doc=None):
                self.users = _FakeColl(user_doc, count=5)
                self.organisations = _FakeColl(org_doc, count=2)
                self.revoked_tokens = _FakeColl(None, count=0)
                self.meta = _FakeColl(None, count=0)

            async def command(self, cmd, *args, **kwargs):
                if cmd == "ping":
                    return {"ok": 1}
                return {"dataSize": 1024 * 1024, "storageSize": 2 * 1024 * 1024, "collections": 10, "objects": 100}

        import core as core_mod
        import routers.privacy_monitoring as pm_mod

        # Unauthenticated -> 401
        st_unauth, _ = asyncio.run(_asgi_get("/api/super-admin/system-health"))
        self.assertEqual(st_unauth, 401)

        # Non-Super-Admin (employee) -> 403
        emp_user = {"id": "emp1", "role": "employee", "org_id": "org1", "active": True, "token_version": 1}
        emp_token = server.make_token(emp_user)
        fake_emp_db = _FakeAsyncDB(user_doc=emp_user, org_doc={"id": "org1", "status": "active"})
        with patch.object(core_mod, "db", fake_emp_db):
            st_emp, _ = asyncio.run(_asgi_get("/api/super-admin/system-health", {"Authorization": f"Bearer {emp_token}"}))
        self.assertEqual(st_emp, 403)

        # Super Admin -> 200 with all backward-compatible AND new Stage 5B.1 fields
        with tempfile.TemporaryDirectory() as td:
            mon_dir = Path(td) / "monitor"
            store = LocalMonitorStore(mon_dir)
            publish_scheduler_status(success=True, duration_ms=75, records_processed=2, failures_count=0, store=store)
            publish_alert_submission_status(submitted=True, alert_type="database_backup", http_status=200, store=store)

            sa_user = {"id": "sa1", "role": "super_admin", "org_id": None, "active": True, "token_version": 1}
            sa_token = server.make_token(sa_user)
            fake_sa_db = _FakeAsyncDB(user_doc=sa_user)

            with (
                patch.dict(
                    os.environ,
                    {
                        "BACKUP_MONITOR_LOCAL_DIR": str(mon_dir),
                        "UPTIME_MONITOR_URL": "https://stats.uptimerobot.com/test",
                        "MISSED_CHECKOUT_SCHEDULER_ENABLED": "true",
                    },
                    clear=False,
                ),
                patch.object(core_mod, "db", fake_sa_db),
                patch.object(pm_mod, "db", fake_sa_db),
            ):
                clear_monitoring_cache()
                st_sa, body = asyncio.run(_asgi_get("/api/super-admin/system-health", {"Authorization": f"Bearer {sa_token}"}))

            self.assertEqual(st_sa, 200)
            # Existing backward-compatible fields
            for key in (
                "backend_health", "database_connectivity", "database_ping_ms",
                "backup", "private_storage_backup", "incremental_journal",
                "background_jobs", "attendance_metrics", "email_failures",
                "http_500_count", "storage", "recent_errors", "external_monitoring",
                "checked_at",
            ):
                self.assertIn(key, body)
            # New Stage 5B.1 fields
            self.assertEqual(body["missed_checkout_scheduler"]["status"], "Healthy")
            self.assertEqual(body["background_jobs"]["missed_checkout_scheduler"]["status"], "Healthy")
            self.assertEqual(body["alert_submission"]["last_submission_status"], "Submitted")
            self.assertFalse(body["alert_submission"]["delivery_confirmed"])
            self.assertIsNotNone(body["monitoring_checked_at"])
            self.assertIn("status", body["monitoring_freshness"])
            self.assertEqual(body["external_monitoring"]["uptime_monitor"], "Configured")


if __name__ == "__main__":
    unittest.main()
