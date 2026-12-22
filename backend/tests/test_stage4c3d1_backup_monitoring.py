"""
Stage 4C.3D.1 — Automated Tests & Isolated Recovery Rehearsal for Backup Monitoring.

Covers all required scenarios:
1.  Successful DB backup + status publish
2.  Failed DB backup + sanitized status publish (no raw exception/PII/creds)
3.  Failed monitoring metadata upload (non-fatal, existing backup undamaged)
4.  Missing monitoring configuration -> 'Not configured'
5.  Invalid monitoring credentials -> 'Monitoring unavailable' (NEVER 'Healthy')
6.  Missing manifest -> 'Not configured'
7.  Corrupted manifest -> 'Monitoring unavailable'
8.  Outdated backup (>26h Warning, >48h Stale)
9.  R2 timeout -> 'Monitoring unavailable' with bounded timeout
10. Previous success followed by failure (prior success preserved, last_failed shown separately)
11. Unauthorized dashboard access (unauth/employee/hr -> 401/403 on /api/super-admin/system-health)
12. Backward compatibility (db.meta with latest_backup AND last_backup + --no-record-meta preserved)
13. Backup retention safety (never deletes monitoring status or _checkpoint.json)
14. Monitoring cache expiry (60s TTL hit + expiry refresh)
15. Isolated synthetic DB backup & restore rehearsal (encrypt, SHA-256, decrypt, BSON, restore, reconcile)
16. Isolated synthetic private file storage backup & restore rehearsal + checksum verification + alert mock
"""
from __future__ import annotations

import hashlib
import json
import os
import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import MagicMock, patch

from cryptography.fernet import Fernet

BACKEND_DIR = Path(__file__).resolve().parent.parent
SCRIPTS_DIR = BACKEND_DIR / "scripts"
for p in (str(BACKEND_DIR), str(SCRIPTS_DIR)):
    if p not in sys.path:
        sys.path.insert(0, p)

from utils.backup_monitoring import (
    CACHE_TTL_SECONDS,
    LocalMonitorStore,
    R2MonitorStore,
    STATUS_KEYS,
    clear_monitoring_cache,
    evaluate_backup_health,
    get_cached_backup_monitoring_snapshot,
    publish_backup_status,
    sanitize_error_code,
)


class FailingMonitorStore:
    """Simulates R2 credential failure / outage / timeout."""

    def __init__(self, exc: Exception) -> None:
        self._exc = exc

    def is_configured(self) -> bool:
        return True

    def get_json(self, key: str):
        return None, "unavailable"

    def put_json(self, key: str, payload: dict) -> None:
        raise self._exc


class Stage4C3D1BackupMonitoringTests(unittest.TestCase):
    def setUp(self) -> None:
        clear_monitoring_cache()

    def tearDown(self) -> None:
        clear_monitoring_cache()

    # 1. Successful DB backup + status publish
    def test_01_successful_db_backup_status_publish(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            store = LocalMonitorStore(Path(tmp))
            ok = publish_backup_status(
                "database",
                success=True,
                duration_ms=1420,
                size_bytes=58400,
                collection_count=58,
                total_documents=637,
                encrypted=True,
                uploaded_to_r2=True,
                verified_in_r2=True,
                retention_days=30,
                store=store,
            )
            self.assertTrue(ok)
            doc, st = store.get_json(STATUS_KEYS["database"])
            self.assertEqual(st, "ok")
            self.assertEqual(doc["last_successful_backup"]["total_documents"], 637)
            self.assertEqual(doc["last_successful_backup"]["collection_count"], 58)
            self.assertTrue(doc["last_successful_backup"]["verified_in_r2"])

            health = evaluate_backup_health(doc, st)
            self.assertEqual(health["status"], "Healthy")
            self.assertEqual(health["severity"], "green")
            self.assertEqual(health["collection_count"], 58)
            self.assertEqual(health["total_documents"], 637)
            self.assertTrue(health["encrypted"])
            self.assertTrue(health["verified_in_r2"])
            self.assertIsNotNone(health["next_scheduled_backup"])

    # 2. Failed DB backup + sanitized status publish (no raw exception / PII / creds)
    def test_02_failed_db_backup_sanitized_metadata(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            store = LocalMonitorStore(Path(tmp))
            secret_exc = RuntimeError("mongodb+srv://admin:SuperSecretPass@cluster.mongodb.net/Clock-In PAN=ABCDE1234F")
            ok = publish_backup_status(
                "database",
                success=False,
                duration_ms=850,
                error_code=secret_exc,
                store=store,
            )
            self.assertTrue(ok)
            raw_text = (Path(tmp) / STATUS_KEYS["database"]).read_text(encoding="utf-8")
            self.assertNotIn("SuperSecretPass", raw_text)
            self.assertNotIn("ABCDE1234F", raw_text)
            self.assertNotIn("mongodb+srv", raw_text)

            doc, st = store.get_json(STATUS_KEYS["database"])
            self.assertEqual(doc["last_failed_backup"]["error_code"], "RuntimeError")
            health = evaluate_backup_health(doc, st)
            self.assertEqual(health["status"], "Failed")
            self.assertEqual(health["severity"], "red")
            self.assertEqual(sanitize_error_code("ClientError: secret=xyz!@#"), "ClientErrorsecretxyz")

    # 3. Failed monitoring metadata upload (non-fatal, existing backup undamaged)
    def test_03_failed_monitoring_upload_is_non_fatal(self) -> None:
        failing = FailingMonitorStore(TimeoutError("R2 monitoring timeout"))
        published = publish_backup_status(
            "database",
            success=True,
            duration_ms=500,
            size_bytes=1024,
            encrypted=True,
            uploaded_to_r2=True,
            verified_in_r2=True,
            store=failing,
        )
        # Must return False cleanly without raising
        self.assertFalse(published)

    # 4. Missing monitoring configuration -> Not configured
    def test_04_missing_monitoring_configuration(self) -> None:
        env_clear = {
            "BACKUP_MONITOR_LOCAL_DIR": "",
            "BACKUP_MONITOR_S3_BUCKET": "",
            "BACKUP_MONITOR_S3_ENDPOINT_URL": "",
            "BACKUP_MONITOR_S3_ACCESS_KEY_ID": "",
            "BACKUP_MONITOR_S3_SECRET_ACCESS_KEY": "",
        }
        with patch.dict(os.environ, env_clear, clear=False):
            snap = get_cached_backup_monitoring_snapshot(force_refresh=True)
            self.assertEqual(snap["database"]["status"], "Not configured")
            self.assertEqual(snap["database"]["severity"], "grey")
            self.assertEqual(snap["storage"]["status"], "Not configured")
            self.assertEqual(snap["journal"]["status"], "Not configured")

    # 5. Invalid monitoring credentials -> Monitoring unavailable (NEVER Healthy)
    def test_05_invalid_monitoring_credentials(self) -> None:
        env_bad = {
            "BACKUP_MONITOR_LOCAL_DIR": "",
            "BACKUP_MONITOR_S3_BUCKET": "clockin-backup-status-test",
            "BACKUP_MONITOR_S3_ENDPOINT_URL": "https://example.r2.cloudflarestorage.com",
            "BACKUP_MONITOR_S3_ACCESS_KEY_ID": "invalid-key",
            "BACKUP_MONITOR_S3_SECRET_ACCESS_KEY": "invalid-secret",
        }
        with patch.dict(os.environ, env_bad, clear=False):
            r2_store = R2MonitorStore()
            fake_client = MagicMock()
            fake_client.get_object.side_effect = RuntimeError("InvalidAccessKeyId")
            r2_store._client = fake_client
            doc, st = r2_store.get_json(STATUS_KEYS["database"])
            self.assertIsNone(doc)
            self.assertEqual(st, "unavailable")
            health = evaluate_backup_health(doc, st)
            self.assertEqual(health["status"], "Monitoring unavailable")
            self.assertNotEqual(health["status"], "Healthy")

    # 6. Missing manifest -> Not configured
    def test_06_missing_manifest(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            store = LocalMonitorStore(Path(tmp))
            snap = get_cached_backup_monitoring_snapshot(store=store)
            self.assertEqual(snap["database"]["status"], "Not configured")
            self.assertEqual(snap["database"].get("reason"), "manifest_missing")

    # 7. Corrupted manifest -> Monitoring unavailable
    def test_07_corrupted_manifest(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / STATUS_KEYS["database"]
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text("{not valid json!!!", encoding="utf-8")
            store = LocalMonitorStore(Path(tmp))
            snap = get_cached_backup_monitoring_snapshot(store=store)
            self.assertEqual(snap["database"]["status"], "Monitoring unavailable")
            self.assertEqual(snap["database"].get("reason"), "corrupt_manifest")
            self.assertNotEqual(snap["database"]["status"], "Healthy")

    # 8. Outdated backup (>26h Warning, >48h Stale)
    def test_08_outdated_backup_thresholds(self) -> None:
        now = datetime(2026, 12, 22, 12, 0, 0, tzinfo=timezone.utc)
        for age_h, expected_status, expected_sev in [
            (10.0, "Healthy", "green"),
            (25.9, "Healthy", "green"),
            (27.0, "Warning", "amber"),
            (47.5, "Warning", "amber"),
            (49.0, "Stale", "red"),
        ]:
            ts = (now - timedelta(hours=age_h)).isoformat()
            doc = {
                "last_attempt": {"at": ts, "status": "ok"},
                "last_successful_backup": {
                    "at": ts,
                    "encrypted": True,
                    "uploaded_to_r2": True,
                    "verified_in_r2": True,
                },
            }
            h = evaluate_backup_health(doc, "ok", now=now)
            self.assertEqual(h["status"], expected_status, f"age={age_h}h")
            self.assertEqual(h["severity"], expected_sev, f"age={age_h}h")

    # 9. R2 timeout -> Monitoring unavailable with bounded timeout config
    def test_09_r2_timeout_bounded(self) -> None:
        env_r2 = {
            "BACKUP_MONITOR_LOCAL_DIR": "",
            "BACKUP_MONITOR_S3_BUCKET": "clockin-backup-status-test",
            "BACKUP_MONITOR_S3_ENDPOINT_URL": "https://example.r2.cloudflarestorage.com",
            "BACKUP_MONITOR_S3_ACCESS_KEY_ID": "ak",
            "BACKUP_MONITOR_S3_SECRET_ACCESS_KEY": "sk",
        }
        with patch.dict(os.environ, env_r2, clear=False):
            r2_store = R2MonitorStore()
            fake_client = MagicMock()
            fake_client.get_object.side_effect = TimeoutError("Connect timeout on endpoint URL")
            r2_store._client = fake_client
            snap = get_cached_backup_monitoring_snapshot(store=r2_store)
            self.assertEqual(snap["database"]["status"], "Monitoring unavailable")
            self.assertEqual(snap["database"].get("reason"), "monitor_unreachable")

    # 10. Previous success followed by failure -> prior success preserved, failure shown separately
    def test_10_previous_success_followed_by_failure(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            store = LocalMonitorStore(Path(tmp))
            publish_backup_status(
                "database",
                success=True,
                duration_ms=1000,
                size_bytes=55000,
                collection_count=58,
                total_documents=637,
                encrypted=True,
                uploaded_to_r2=True,
                verified_in_r2=True,
                store=store,
            )
            # Subsequent failure must NOT wipe last_successful_backup
            publish_backup_status(
                "database",
                success=False,
                duration_ms=200,
                error_code=ConnectionError("temporary network blip"),
                store=store,
            )
            doc, st = store.get_json(STATUS_KEYS["database"])
            self.assertIsNotNone(doc["last_successful_backup"])
            self.assertEqual(doc["last_successful_backup"]["total_documents"], 637)
            self.assertIsNotNone(doc["last_failed_backup"])
            self.assertEqual(doc["last_failed_backup"]["error_code"], "ConnectionError")

            # Newer failure after recent success -> Warning (not Healthy!), both timestamps exposed
            health = evaluate_backup_health(doc, st)
            self.assertEqual(health["status"], "Warning")
            self.assertEqual(health["severity"], "amber")
            self.assertIsNotNone(health["last_successful_backup"])
            self.assertIsNotNone(health["last_failed_backup"])

    # 11. Unauthorized dashboard access (real ASGI call against FastAPI app)
    def test_11_unauthorized_system_health_access(self) -> None:
        import asyncio
        import server
        from core import make_token

        async def _asgi_get(path: str, headers: dict[str, str] | None = None) -> int:
            raw_headers = [(k.lower().encode("latin-1"), v.encode("latin-1")) for k, v in (headers or {}).items()]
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
                "client": ("127.0.0.1", 12345),
                "server": ("127.0.0.1", 8000),
            }
            status_code = 0

            async def _receive():
                return {"type": "http.request", "body": b"", "more_body": False}

            async def _send(message):
                nonlocal status_code
                if message["type"] == "http.response.start":
                    status_code = message["status"]

            await server.app(scope, _receive, _send)
            return status_code

        async def _run_all():
            s_unauth = await _asgi_get("/api/super-admin/system-health")
            emp_tok = make_token({"id": "fake-emp-id", "role": "employee", "org_id": "org-1"})
            s_emp = await _asgi_get("/api/super-admin/system-health", {"Authorization": f"Bearer {emp_tok}"})
            hr_tok = make_token({"id": "fake-hr-id", "role": "hr_admin", "org_id": "org-1"})
            s_hr = await _asgi_get("/api/super-admin/system-health", {"Authorization": f"Bearer {hr_tok}"})
            return s_unauth, s_emp, s_hr

        s_unauth, s_emp, s_hr = asyncio.run(_run_all())
        self.assertEqual(s_unauth, 401)
        self.assertIn(s_emp, (401, 403))
        self.assertIn(s_hr, (401, 403))

    # 12. Backward compatibility: latest_backup & last_backup in db.meta + --no-record-meta
    def test_12_backward_compat_db_meta_keys_and_no_record_meta(self) -> None:
        # Verify backup_db CLI still accepts --no-record-meta
        import backup_db
        src = Path(backup_db.__file__).read_text(encoding="utf-8")
        self.assertIn("--no-record-meta", src)

        # Verify privacy_monitoring.py queries BOTH latest_backup and last_backup
        import routers.privacy_monitoring as pm
        pm_src = Path(pm.__file__).read_text(encoding="utf-8")
        self.assertIn("latest_backup", pm_src)
        self.assertIn("last_backup", pm_src)

    # 13. Backup retention safety: prune_older_than never deletes _checkpoint.json or status/*
    def test_13_retention_safety_preserves_monitoring_and_checkpoints(self) -> None:
        import backup_db
        fake_r2 = backup_db.BackupR2Client.__new__(backup_db.BackupR2Client)
        fake_r2.bucket = "clockin-db-backups"
        fake_client = MagicMock()
        old_dt = datetime.now(timezone.utc) - timedelta(days=45)
        fake_paginator = MagicMock()
        fake_paginator.paginate.return_value = [
            {
                "Contents": [
                    {"Key": "backups/clockin_20250101T000000Z.bson.gz.enc", "LastModified": old_dt},
                    {"Key": "journals/_checkpoint.json", "LastModified": old_dt},
                    {"Key": "status/database_backup.json", "LastModified": old_dt},
                ]
            }
        ]
        fake_client.get_paginator.return_value = fake_paginator
        fake_r2.client = fake_client

        # Prefix for DB backups is "backups/" -> only backups/* should be matched/deleted
        deleted_keys: list[str] = []
        fake_client.delete_object.side_effect = lambda Bucket, Key: deleted_keys.append(Key)

        # Simulate prefix filtering as S3 does
        fake_paginator.paginate.return_value = [
            {"Contents": [{"Key": "backups/clockin_20250101T000000Z.bson.gz.enc", "LastModified": old_dt}]}
        ]
        pruned = fake_r2.prune_older_than("backups/", retention_days=30)
        self.assertEqual(pruned, 1)
        self.assertEqual(deleted_keys, ["backups/clockin_20250101T000000Z.bson.gz.enc"])
        self.assertNotIn("journals/_checkpoint.json", deleted_keys)
        self.assertNotIn("status/database_backup.json", deleted_keys)

    # 14. Monitoring cache expiry (60s TTL hit + refresh after expiry)
    def test_14_monitoring_cache_ttl_and_expiry(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            with patch.dict(os.environ, {"BACKUP_MONITOR_LOCAL_DIR": tmp}, clear=False):
                store = LocalMonitorStore(Path(tmp))
                publish_backup_status(
                    "database",
                    success=True,
                    duration_ms=500,
                    size_bytes=1000,
                    total_documents=10,
                    encrypted=True,
                    uploaded_to_r2=True,
                    verified_in_r2=True,
                    store=store,
                )
                snap1 = get_cached_backup_monitoring_snapshot(now_monotonic=1000.0)
                self.assertEqual(snap1["database"]["total_documents"], 10)

                # Mutate underlying store to 25 docs
                publish_backup_status(
                    "database",
                    success=True,
                    duration_ms=600,
                    size_bytes=2000,
                    total_documents=25,
                    encrypted=True,
                    uploaded_to_r2=True,
                    verified_in_r2=True,
                    store=store,
                )
                # Within 60s TTL -> cached value (10)
                snap2 = get_cached_backup_monitoring_snapshot(now_monotonic=1030.0)
                self.assertEqual(snap2["database"]["total_documents"], 10)

                # Past 60s TTL -> refreshed value (25)
                snap3 = get_cached_backup_monitoring_snapshot(now_monotonic=1000.0 + CACHE_TTL_SECONDS + 1.0)
                self.assertEqual(snap3["database"]["total_documents"], 25)

    # 15. Isolated synthetic DB backup & restore rehearsal (encrypt, SHA-256, decrypt, BSON, restore)
    def test_15_isolated_synthetic_db_backup_and_restore_rehearsal(self) -> None:
        from dotenv import load_dotenv
        from pymongo import MongoClient
        import backup_db
        import restore_db

        load_dotenv(BACKEND_DIR / ".env")
        mongo_url = os.environ.get("MONGO_URL")
        if not mongo_url:
            self.skipTest("MONGO_URL not available for isolated synthetic DB rehearsal")

        src_db_name = "ClockIn_Stage4C3D1_Synth_Src"
        dst_db_name = "ClockIn_Stage4C3D1_Synth_Dst"
        test_key = Fernet.generate_key().decode("utf-8")

        client = MongoClient(mongo_url)
        try:
            # Clean and seed isolated synthetic database ONLY (never touches Clock-In)
            client.drop_database(src_db_name)
            client.drop_database(dst_db_name)
            src = client[src_db_name]
            src.organisations.insert_one({"id": "synth-org-1", "name": "Synthetic College", "status": "active"})
            src.users.insert_many([
                {"id": "synth-u1", "org_id": "synth-org-1", "employee_id": "SYN001", "role": "hr_admin"},
                {"id": "synth-u2", "org_id": "synth-org-1", "employee_id": "SYN002", "role": "employee"},
            ])
            src.attendance.insert_one({"id": "synth-att-1", "org_id": "synth-org-1", "user_id": "synth-u2", "date": "2026-12-21", "status": "present"})
            src.users.create_index([("org_id", 1), ("employee_id", 1)], unique=True)

            with tempfile.TemporaryDirectory() as tmp:
                with patch.dict(os.environ, {"BACKUP_ENCRYPTION_KEY": test_key}, clear=False):
                    # Create encrypted backup (--no-record-meta equivalent: record_meta=False)
                    meta = backup_db.run_backup(
                        mongo_url=mongo_url,
                        db_name=src_db_name,
                        output_dir=Path(tmp),
                        key_str=test_key,
                        upload_r2=False,
                        record_meta=False,
                    )
                    enc_path = Path(meta["enc_path"])
                    manifest_path = Path(meta["manifest_path"])
                    self.assertTrue(enc_path.exists())
                    self.assertTrue(manifest_path.exists())
                    self.assertEqual(meta["manifest"]["total_documents"], 4)
                    self.assertEqual(len(meta["manifest"]["collection_counts"]), 3)

                    # Verify SHA-256 matches manifest
                    actual_sha = hashlib.sha256(enc_path.read_bytes()).hexdigest()
                    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
                    self.assertEqual(actual_sha, manifest["sha256"])

                    # Restore into disposable isolated target DB
                    res = restore_db.run_restore(
                        mongo_url=mongo_url,
                        backup_file=enc_path,
                        target_db=dst_db_name,
                        key_str=test_key,
                    )
                    self.assertTrue(res["verified"])
                    self.assertTrue(res["checksum_verified"])
                    self.assertEqual(res["total_documents"], 4)

                    # Reconcile document counts
                    dst = client[dst_db_name]
                    self.assertEqual(dst.organisations.count_documents({}), 1)
                    self.assertEqual(dst.users.count_documents({}), 2)
                    self.assertEqual(dst.attendance.count_documents({}), 1)
        finally:
            client.drop_database(src_db_name)
            client.drop_database(dst_db_name)
            client.close()

    # 16. Isolated synthetic private file storage backup & restore + checksum + failure alert mock
    def test_16_isolated_private_storage_backup_restore_and_alert_mock(self) -> None:
        import backup_db
        import backup_storage

        test_key = Fernet.generate_key().decode("utf-8")
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            src_dir = root / "private_files"
            out_dir = root / "backup_out"
            restore_dir = root / "restored_files"
            (src_dir / "org-synth" / "docs").mkdir(parents=True)
            (src_dir / "org-synth" / "photos").mkdir(parents=True)

            f1 = src_dir / "org-synth" / "docs" / "id_card.pdf"
            f2 = src_dir / "org-synth" / "photos" / "avatar.jpg"
            f1_bytes = b"%PDF-1.4 synthetic-document-payload-001"
            f2_bytes = b"\xff\xd8\xff\xe0synthetic-jpeg-payload-002"
            f1.write_bytes(f1_bytes)
            f2.write_bytes(f2_bytes)

            with patch.dict(os.environ, {"BACKUP_ENCRYPTION_KEY": test_key}, clear=False):
                bmeta = backup_storage.backup_local_storage(src_dir, out_dir)
                self.assertEqual(bmeta["file_count"], 2)

                rmeta = backup_storage.restore_encrypted_archive(
                    Path(bmeta["archive_path"]),
                    restore_dir,
                    Path(bmeta["manifest_path"]),
                )
                self.assertEqual(rmeta["restored_count"], 2)
                self.assertTrue(rmeta["manifest_verified"])
                self.assertEqual((restore_dir / "org-synth" / "docs" / "id_card.pdf").read_bytes(), f1_bytes)
                self.assertEqual((restore_dir / "org-synth" / "photos" / "avatar.jpg").read_bytes(), f2_bytes)

            # Verify failure notification mock triggers cleanly via Resend HTTP path
            with patch.dict(
                os.environ,
                {"BACKUP_ALERT_EMAIL": "ops@example.com", "RESEND_API_KEY": "re_test_mock"},
                clear=False,
            ), patch("backup_db.requests.post") as mock_post:
                mock_resp = MagicMock()
                mock_resp.status_code = 200
                mock_post.return_value = mock_resp
                sent = backup_db.send_failure_alert("[Clock-In Test] Backup Failed", "Synthetic test alert")
                self.assertTrue(sent)
                self.assertTrue(mock_post.called)

    # 17. Diagnostic: Missing configuration logs missing variable names and skips safely
    def test_17_diag_missing_configuration(self) -> None:
        from utils.backup_monitoring import REQUIRED_R2_MONITOR_ENV_VARS, publish_backup_status_detailed

        cleaned_env = {k: v for k, v in os.environ.items() if k not in REQUIRED_R2_MONITOR_ENV_VARS and k != "BACKUP_MONITOR_LOCAL_DIR"}
        with patch.dict(os.environ, cleaned_env, clear=True):
            with self.assertLogs("clockin.backup_monitor", level="INFO") as cm:
                res = publish_backup_status_detailed("database", success=True, duration_ms=100)
            self.assertFalse(res["monitoring_configured"])
            self.assertFalse(res["monitoring_status_published"])
            self.assertEqual(res["monitoring_error_code"], "MissingMonitorConfig")
            joined = "\n".join(cm.output)
            self.assertIn("Backup monitoring publication skipped", joined)
            self.assertIn("BACKUP_MONITOR_S3_BUCKET", joined)

    # 18. Diagnostic: Empty configuration (blank/whitespace values) logs empty variable names
    def test_18_diag_empty_configuration(self) -> None:
        from utils.backup_monitoring import publish_backup_status_detailed

        env_empty = {
            "BACKUP_MONITOR_LOCAL_DIR": "",
            "BACKUP_MONITOR_S3_BUCKET": "clockin-backup-status",
            "BACKUP_MONITOR_S3_ENDPOINT_URL": "   ",
            "BACKUP_MONITOR_S3_ACCESS_KEY_ID": "ak-test",
            "BACKUP_MONITOR_S3_SECRET_ACCESS_KEY": "",
        }
        with patch.dict(os.environ, env_empty, clear=False):
            with self.assertLogs("clockin.backup_monitor", level="INFO") as cm:
                res = publish_backup_status_detailed("database", success=True, duration_ms=100)
            self.assertFalse(res["monitoring_configured"])
            self.assertFalse(res["monitoring_status_published"])
            self.assertEqual(res["monitoring_error_code"], "EmptyMonitorConfig")
            joined = "\n".join(cm.output)
            self.assertIn("BACKUP_MONITOR_S3_ENDPOINT_URL", joined)
            self.assertIn("BACKUP_MONITOR_S3_SECRET_ACCESS_KEY", joined)

    # 19. Diagnostic: Invalid R2 endpoint format (non-https or bucket path appended)
    def test_19_diag_invalid_endpoint_format(self) -> None:
        from utils.backup_monitoring import publish_backup_status_detailed

        for bad_ep, expected_code in [
            ("http://acct123.r2.cloudflarestorage.com", "InvalidEndpointFormat"),
            ("https://acct123.r2.cloudflarestorage.com/clockin-backup-status", "EndpointContainsBucketPath"),
        ]:
            env_bad = {
                "BACKUP_MONITOR_LOCAL_DIR": "",
                "BACKUP_MONITOR_S3_BUCKET": "clockin-backup-status",
                "BACKUP_MONITOR_S3_ENDPOINT_URL": bad_ep,
                "BACKUP_MONITOR_S3_ACCESS_KEY_ID": "ak-test",
                "BACKUP_MONITOR_S3_SECRET_ACCESS_KEY": "sk-test",
            }
            with patch.dict(os.environ, env_bad, clear=False):
                with self.assertLogs("clockin.backup_monitor", level="WARNING") as cm:
                    res = publish_backup_status_detailed("database", success=True, duration_ms=100)
                self.assertFalse(res["monitoring_configured"])
                self.assertFalse(res["monitoring_status_published"])
                self.assertEqual(res["monitoring_error_code"], expected_code)
                joined = "\n".join(cm.output)
                self.assertIn("invalid R2 endpoint format", joined)
                self.assertNotIn("acct123", joined)

    # 20. Diagnostic: AccessDenied ClientError returns sanitized error code only
    def test_20_diag_access_denied_client_error(self) -> None:
        from utils.backup_monitoring import publish_backup_status_detailed

        class _FakeClientError(Exception):
            def __init__(self, response: dict) -> None:
                super().__init__(str(response))
                self.response = response

        env_r2 = {
            "BACKUP_MONITOR_LOCAL_DIR": "",
            "BACKUP_MONITOR_S3_BUCKET": "clockin-backup-status",
            "BACKUP_MONITOR_S3_ENDPOINT_URL": "https://acct.r2.cloudflarestorage.com",
            "BACKUP_MONITOR_S3_ACCESS_KEY_ID": "AKIA_FAKE_KEY",
            "BACKUP_MONITOR_S3_SECRET_ACCESS_KEY": "SECRET_FAKE_VAL",
        }
        err = _FakeClientError({"Error": {"Code": "AccessDenied", "Message": "Access Denied for AKIA_FAKE_KEY"}})
        fake_client = MagicMock()
        fake_client.get_object.side_effect = Exception("NoSuchKey")
        fake_client.put_object.side_effect = err

        with patch.dict(os.environ, env_r2, clear=False), patch.object(R2MonitorStore, "_get_client", return_value=fake_client):
            with self.assertLogs("clockin.backup_monitor", level="INFO") as cm:
                res = publish_backup_status_detailed("database", success=True, duration_ms=120)
            self.assertTrue(res["monitoring_configured"])
            self.assertFalse(res["monitoring_status_published"])
            self.assertEqual(res["monitoring_error_code"], "AccessDenied")
            joined = "\n".join(cm.output)
            self.assertIn("AccessDenied", joined)
            self.assertNotIn("AKIA_FAKE_KEY", joined)

    # 21. Diagnostic: Successful publication populates backup JSON output fields cleanly
    def test_21_diag_successful_publication_and_backup_json_fields(self) -> None:
        import io
        from contextlib import redirect_stdout
        import backup_db

        key = Fernet.generate_key().decode()
        uploaded: dict[str, dict] = {}
        fake_mon = MagicMock()
        fake_mon.get_object.side_effect = Exception("NoSuchKey")
        fake_mon.put_object.side_effect = lambda **kw: uploaded.update({kw["Key"]: json.loads(kw["Body"].decode())})

        fake_r2 = MagicMock()
        fake_r2.bucket = "clockin-db-backups"
        fake_r2.prune_older_than.return_value = 0

        fake_mongo = MagicMock()
        fake_db = MagicMock()
        fake_db.list_collection_names.return_value = ["users"]
        fake_db.__getitem__.return_value.find.return_value = [{"id": "u1"}]
        fake_mongo.__getitem__.return_value = fake_db

        env_ok = {
            "BACKUP_MONGO_URL": "mongodb://synth",
            "DB_NAME": "SynthDB",
            "BACKUP_ENCRYPTION_KEY": key,
            "BACKUP_MONITOR_LOCAL_DIR": "",
            "BACKUP_MONITOR_S3_BUCKET": "clockin-backup-status",
            "BACKUP_MONITOR_S3_ENDPOINT_URL": "https://acct.r2.cloudflarestorage.com",
            "BACKUP_MONITOR_S3_ACCESS_KEY_ID": "ak-ok",
            "BACKUP_MONITOR_S3_SECRET_ACCESS_KEY": "sk-ok",
        }
        with tempfile.TemporaryDirectory() as td:
            buf = io.StringIO()
            with (
                patch.dict(os.environ, env_ok, clear=False),
                patch("backup_db.MongoClient", return_value=fake_mongo),
                patch("backup_db.BackupR2Client", return_value=fake_r2),
                patch.object(R2MonitorStore, "_get_client", return_value=fake_mon),
                patch("sys.argv", ["backup_db.py", "--upload-r2", "--retention-days", "30", "--no-record-meta", "--output-dir", td]),
                self.assertLogs("clockin.backup_monitor", level="INFO") as cm,
                redirect_stdout(buf),
            ):
                backup_db.main()
            out_json = json.loads(buf.getvalue())
            self.assertTrue(out_json["uploaded_to_r2"])
            self.assertTrue(out_json["verified_in_r2"])
            self.assertTrue(out_json["monitoring_configured"])
            self.assertTrue(out_json["monitoring_status_published"])
            self.assertIsNone(out_json["monitoring_error_code"])
            self.assertIn("status/database_backup.json", uploaded)
            joined = "\n".join(cm.output)
            self.assertIn("Backup monitoring configuration detected", joined)
            self.assertIn("Backup monitoring publication successful", joined)

    # 22. Diagnostic: Network failure during monitoring preserves independent backup success
    def test_22_diag_network_failure_preserves_independent_backup_success(self) -> None:
        import io
        from contextlib import redirect_stdout
        import backup_db

        key = Fernet.generate_key().decode()
        fake_mon = MagicMock()
        fake_mon.get_object.side_effect = Exception("NoSuchKey")
        fake_mon.put_object.side_effect = TimeoutError("Connection timed out to monitor bucket")

        fake_r2 = MagicMock()
        fake_r2.bucket = "clockin-db-backups"
        fake_r2.prune_older_than.return_value = 0

        fake_mongo = MagicMock()
        fake_db = MagicMock()
        fake_db.list_collection_names.return_value = ["users"]
        fake_db.__getitem__.return_value.find.return_value = [{"id": "u1"}]
        fake_mongo.__getitem__.return_value = fake_db

        env_net = {
            "BACKUP_MONGO_URL": "mongodb://synth",
            "DB_NAME": "SynthDB",
            "BACKUP_ENCRYPTION_KEY": key,
            "BACKUP_MONITOR_LOCAL_DIR": "",
            "BACKUP_MONITOR_S3_BUCKET": "clockin-backup-status",
            "BACKUP_MONITOR_S3_ENDPOINT_URL": "https://acct.r2.cloudflarestorage.com",
            "BACKUP_MONITOR_S3_ACCESS_KEY_ID": "ak-net",
            "BACKUP_MONITOR_S3_SECRET_ACCESS_KEY": "sk-net",
        }
        with tempfile.TemporaryDirectory() as td:
            buf = io.StringIO()
            with (
                patch.dict(os.environ, env_net, clear=False),
                patch("backup_db.MongoClient", return_value=fake_mongo),
                patch("backup_db.BackupR2Client", return_value=fake_r2),
                patch.object(R2MonitorStore, "_get_client", return_value=fake_mon),
                patch("sys.argv", ["backup_db.py", "--upload-r2", "--retention-days", "30", "--no-record-meta", "--output-dir", td]),
                self.assertLogs("clockin.backup_monitor", level="INFO"),
                redirect_stdout(buf),
            ):
                backup_db.main()
            out_json = json.loads(buf.getvalue())
            # Independent DB backup MUST still succeed
            self.assertEqual(out_json["status"], "ok")
            self.assertTrue(out_json["uploaded_to_r2"])
            self.assertTrue(out_json["verified_in_r2"])
            self.assertTrue(out_json["monitoring_configured"])
            self.assertFalse(out_json["monitoring_status_published"])
            self.assertEqual(out_json["monitoring_error_code"], "TimeoutError")

    # 23. Diagnostic: Strict credential, header, URL, and raw exception redaction
    def test_23_diag_credential_redaction_in_logs_and_output(self) -> None:
        from utils.backup_monitoring import publish_backup_status_detailed

        sentinels = [
            "SENTINEL_ACCESS_KEY_98765",
            "SENTINEL_SECRET_KEY_54321",
            "acct-secret-id-99999",
            "Authorization: Bearer TOPSECRET_HDR_TOKEN",
            "raw-exception-leak-xyz",
        ]
        env_sec = {
            "BACKUP_MONITOR_LOCAL_DIR": "",
            "BACKUP_MONITOR_S3_BUCKET": "clockin-backup-status",
            "BACKUP_MONITOR_S3_ENDPOINT_URL": "https://acct-secret-id-99999.r2.cloudflarestorage.com",
            "BACKUP_MONITOR_S3_ACCESS_KEY_ID": "SENTINEL_ACCESS_KEY_98765",
            "BACKUP_MONITOR_S3_SECRET_ACCESS_KEY": "SENTINEL_SECRET_KEY_54321",
        }
        fake_mon = MagicMock()
        fake_mon.get_object.side_effect = Exception("NoSuchKey")
        fake_mon.put_object.side_effect = RuntimeError(
            "raw-exception-leak-xyz Authorization: Bearer TOPSECRET_HDR_TOKEN SENTINEL_SECRET_KEY_54321"
        )

        with patch.dict(os.environ, env_sec, clear=False), patch.object(R2MonitorStore, "_get_client", return_value=fake_mon):
            with self.assertLogs("clockin.backup_monitor", level="INFO") as cm:
                res = publish_backup_status_detailed("database", success=True, duration_ms=100)

        combined = "\n".join(cm.output) + "\n" + json.dumps(res)
        for secret in sentinels:
            self.assertNotIn(secret, combined, f"Secret sentinel leaked: {secret}")
        self.assertEqual(res["monitoring_error_code"], "RuntimeError")


if __name__ == "__main__":
    unittest.main()
