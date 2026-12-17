"""
Phase 1C — Automated Encrypted Database Backup Configuration Test Suite.
Verifies separate BACKUP_S3_* bucket isolation, 30-day R2 retention pruning,
Resend HTTPS failure alerts, and Super Admin backup health monitoring.
"""
from __future__ import annotations

import asyncio
import os
import sys
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

BACKEND_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BACKEND_DIR))

os.environ.setdefault("MONGO_URL", "mongodb://127.0.0.1:27017")
os.environ.setdefault("DB_NAME", "timeslot_test_isolated")
os.environ.setdefault("JWT_SECRET", "test-only-jwt-secret-key-at-least-32-bytes-long")

from routers import super_admin  # noqa: E402
from scripts import backup_db  # noqa: E402


class TestPhase1CBackups(unittest.TestCase):
    def test_backup_r2_rejects_missing_dedicated_credentials(self):
        with patch.dict(
            os.environ,
            {
                "S3_BUCKET": "clockin-prod-private",
                "BACKUP_S3_BUCKET": "",
                "BACKUP_S3_ENDPOINT_URL": "",
                "BACKUP_S3_ACCESS_KEY_ID": "",
                "BACKUP_S3_SECRET_ACCESS_KEY": "",
            },
            clear=False,
        ):
            with self.assertRaisesRegex(RuntimeError, "Dedicated backup storage credentials"):
                backup_db.BackupR2Client()

    def test_backup_r2_rejects_same_bucket_as_app_storage(self):
        with patch.dict(
            os.environ,
            {
                "S3_BUCKET": "clockin-prod-private",
                "BACKUP_S3_BUCKET": "clockin-prod-private",
                "BACKUP_S3_ENDPOINT_URL": "https://acct.r2.cloudflarestorage.com",
                "BACKUP_S3_ACCESS_KEY_ID": "ak",
                "BACKUP_S3_SECRET_ACCESS_KEY": "sk",
            },
            clear=False,
        ):
            with self.assertRaisesRegex(RuntimeError, "must be separate"):
                backup_db.BackupR2Client()

    def test_backup_r2_prunes_objects_older_than_30_days(self):
        old_dt = datetime.now(timezone.utc) - timedelta(days=35)
        fresh_dt = datetime.now(timezone.utc) - timedelta(days=5)
        fake_paginator = MagicMock()
        fake_paginator.paginate.return_value = [
            {
                "Contents": [
                    {"Key": "backups/old.bson.gz.enc", "LastModified": old_dt},
                    {"Key": "backups/old.manifest.json", "LastModified": old_dt},
                    {"Key": "backups/fresh.bson.gz.enc", "LastModified": fresh_dt},
                ]
            }
        ]
        fake_s3 = MagicMock()
        fake_s3.get_paginator.return_value = fake_paginator

        r2 = backup_db.BackupR2Client.__new__(backup_db.BackupR2Client)
        r2.bucket = "clockin-db-backups"
        r2.client = fake_s3

        deleted = r2.prune_older_than("backups/", retention_days=30)
        self.assertEqual(deleted, 2)
        deleted_keys = [c.kwargs["Key"] for c in fake_s3.delete_object.call_args_list]
        self.assertEqual(deleted_keys, ["backups/old.bson.gz.enc", "backups/old.manifest.json"])

    def test_resend_failure_alert_dispatches_over_https(self):
        fake_resp = MagicMock(status_code=200)
        with patch.dict(
            os.environ,
            {
                "RESEND_API_KEY": "re_test_key",
                "BACKUP_ALERT_EMAIL": "ops@mail.redether.tech",
                "BACKUP_ALERT_FROM": "alerts@mail.redether.tech",
            },
            clear=False,
        ):
            with patch.object(backup_db.requests, "post", return_value=fake_resp) as mock_post:
                ok = backup_db.send_failure_alert("Backup Failed", "Connection refused")
                self.assertTrue(ok)
                mock_post.assert_called_once()
                self.assertEqual(mock_post.call_args[0][0], "https://api.resend.com/emails")
                payload = mock_post.call_args.kwargs["json"]
                self.assertEqual(payload["from"], "alerts@mail.redether.tech")
                self.assertEqual(payload["to"], ["ops@mail.redether.tech"])

    def test_super_admin_health_reports_ok_stale_and_failed_backup_states(self):
        sa = {"id": "sa-1", "role": "super_admin", "roles": ["super_admin"]}
        fake_db = MagicMock()
        fake_db.command = AsyncMock(return_value={"collections": 45, "objects": 616, "dataSize": 102400, "storageSize": 204800})

        # Fresh backup -> ok
        fake_db.meta.find_one = AsyncMock(
            return_value={
                "backup_id": "Clock-In_20261217T203000Z",
                "status": "ok",
                "backup_bucket": "clockin-db-backups",
                "created_at": datetime.now(timezone.utc).isoformat(),
            }
        )
        with patch.object(super_admin, "db", fake_db):
            res = asyncio.run(super_admin.platform_health(user=sa))
            self.assertEqual(res["backup_status"], "ok")
            self.assertEqual(res["backup_bucket"], "clockin-db-backups")

        # Stale backup (>36h) -> stale
        fake_db.meta.find_one = AsyncMock(
            return_value={
                "backup_id": "Clock-In_old",
                "status": "ok",
                "backup_bucket": "clockin-db-backups",
                "created_at": (datetime.now(timezone.utc) - timedelta(hours=40)).isoformat(),
            }
        )
        with patch.object(super_admin, "db", fake_db):
            res = asyncio.run(super_admin.platform_health(user=sa))
            self.assertEqual(res["backup_status"], "stale")

        # Failed backup -> failed
        fake_db.meta.find_one = AsyncMock(return_value={"status": "failed", "last_error": "R2 timeout"})
        with patch.object(super_admin, "db", fake_db):
            res = asyncio.run(super_admin.platform_health(user=sa))
            self.assertEqual(res["backup_status"], "failed")
            self.assertEqual(res["last_backup_error"], "R2 timeout")


if __name__ == "__main__":
    unittest.main()
