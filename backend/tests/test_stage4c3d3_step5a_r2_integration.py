"""
Stage 4C.3D.3 Step 5A — Real BackupR2Client Integration Tests (Mocked Underlying S3 Transport Only).

Instantiates the ACTUAL production `BackupR2Client` class from `backup_db.py` (never replacing it
with a fake implementing nonexistent methods) and mocks ONLY the underlying S3 transport layer
(`put_object`, `head_object`, `get_object`, `delete_object`, `get_paginator`).

Exercises the EXACT production Cron Job command:
    python scripts/export_incremental_journal.py --export --upload-r2 --retention-days 7
"""
from __future__ import annotations

import io
import json
import os
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch

from cryptography.fernet import Fernet
from dotenv import load_dotenv
from pymongo import MongoClient

BACKEND_DIR = Path(__file__).resolve().parent.parent
SCRIPTS_DIR = BACKEND_DIR / "scripts"
for p in (str(BACKEND_DIR), str(SCRIPTS_DIR)):
    if p not in sys.path:
        sys.path.insert(0, p)

load_dotenv(BACKEND_DIR / ".env")

import backup_db
import export_incremental_journal as ej
from utils.backup_monitoring import LocalMonitorStore, get_cached_backup_monitoring_snapshot


class InMemoryS3Transport:
    """Minimal S3/R2 wire-protocol transport backing the REAL BackupR2Client."""

    def __init__(self, *, corrupt_get_key_suffix: str | None = None) -> None:
        self.objects: dict[tuple[str, str], dict] = {}
        self.corrupt_get_key_suffix = corrupt_get_key_suffix

    def put_object(self, *, Bucket: str, Key: str, Body: bytes, ContentType: str = "application/octet-stream") -> dict:
        self.objects[(Bucket, Key)] = {
            "Body": bytes(Body),
            "ContentType": ContentType,
            "LastModified": datetime.now(timezone.utc),
        }
        return {"ResponseMetadata": {"HTTPStatusCode": 200}}

    def head_object(self, *, Bucket: str, Key: str) -> dict:
        entry = self.objects.get((Bucket, Key))
        if entry is None:
            err = RuntimeError("NoSuchKey")
            err.response = {"Error": {"Code": "404"}}
            raise err
        return {"ContentLength": len(entry["Body"])}

    def get_object(self, *, Bucket: str, Key: str) -> dict:
        entry = self.objects.get((Bucket, Key))
        if entry is None:
            err = RuntimeError("NoSuchKey")
            err.response = {"Error": {"Code": "NoSuchKey"}}
            raise err
        raw = bytearray(entry["Body"])
        if self.corrupt_get_key_suffix and Key.endswith(self.corrupt_get_key_suffix) and raw:
            raw[-1] ^= 0xFF
        return {"Body": io.BytesIO(bytes(raw))}

    def delete_object(self, *, Bucket: str, Key: str) -> dict:
        self.objects.pop((Bucket, Key), None)
        return {"ResponseMetadata": {"HTTPStatusCode": 204}}

    def get_paginator(self, op_name: str):
        assert op_name == "list_objects_v2"
        transport = self

        class _Paginator:
            def paginate(self, *, Bucket: str, Prefix: str = ""):
                matched = [
                    {"Key": k, "LastModified": v["LastModified"], "Size": len(v["Body"])}
                    for (b, k), v in sorted(transport.objects.items())
                    if b == Bucket and k.startswith(Prefix)
                ]
                return [{"Contents": matched}] if matched else [{}]

        return _Paginator()


def make_real_backup_r2_client(transport: InMemoryS3Transport, bucket: str = "clockin-db-backups") -> backup_db.BackupR2Client:
    """Construct the REAL BackupR2Client instance backed by InMemoryS3Transport."""
    r2 = backup_db.BackupR2Client.__new__(backup_db.BackupR2Client)
    r2.bucket = bucket
    r2.endpoint = "https://acct.r2.cloudflarestorage.com"
    r2.jurisdiction = "default"
    r2.region = "auto"
    r2.client = transport
    return r2


class Stage4C3D3Step5AR2IntegrationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.mongo_url = os.environ.get("MONGO_URL")
        if not cls.mongo_url:
            raise unittest.SkipTest("MONGO_URL required for isolated synthetic MongoDB integration tests")
        cls.src_db = "ClockIn_Step5A_Synth_Src"
        cls.test_key = Fernet.generate_key().decode("utf-8")
        cls.client = MongoClient(cls.mongo_url)

    @classmethod
    def tearDownClass(cls) -> None:
        if hasattr(cls, "client"):
            cls.client.drop_database(cls.src_db)
            cls.client.close()

    def setUp(self) -> None:
        self.client.drop_database(self.src_db)
        self.src = self.client[self.src_db]

    def test_01_exact_prod_command_first_run_subsequent_run_retention_and_monitoring(self) -> None:
        transport = InMemoryS3Transport()
        real_r2 = make_real_backup_r2_client(transport)

        # Seed an 8-day-old journal object (must be pruned by --retention-days 7)
        old_dt = datetime.now(timezone.utc) - timedelta(days=8)
        transport.objects[("clockin-db-backups", "journals/clockin_journal_20261201T000000Z_000000.enc")] = {
            "Body": b"old-journal",
            "ContentType": "application/octet-stream",
            "LastModified": old_dt,
        }

        now_iso = datetime.now(timezone.utc).isoformat()
        self.src.attendance.insert_one({
            "id": "att-step5a-1", "org_id": "org-a", "user_id": "u1",
            "punch_in": now_iso, "updated_at": now_iso, "status": "present",
        })

        with tempfile.TemporaryDirectory() as td:
            mon_dir = Path(td) / "monitor"
            env = {
                "BACKUP_MONGO_URL": self.mongo_url,
                "DB_NAME": self.src_db,
                "BACKUP_ENCRYPTION_KEY": self.test_key,
                "BACKUP_MONITOR_LOCAL_DIR": str(mon_dir),
            }

            # RUN 1: First-run initialization via EXACT production CLI flags
            buf1 = io.StringIO()
            with (
                patch.dict(os.environ, env, clear=False),
                patch("backup_db.BackupR2Client", return_value=real_r2),
                patch("sys.argv", ["export_incremental_journal.py", "--export", "--upload-r2", "--retention-days", "7"]),
                redirect_stdout(buf1),
            ):
                ej.main()

            out1 = json.loads(buf1.getvalue())
            self.assertTrue(out1["export_succeeded"])
            self.assertTrue(out1["uploaded_to_r2"])
            self.assertTrue(out1["remote_content_verified"])
            self.assertTrue(out1["continuity_verified"])
            self.assertFalse(out1["recovery_verified"])
            self.assertTrue(out1["monitoring_configured"])
            self.assertTrue(out1["monitoring_status_published"])
            self.assertIsNone(out1["monitoring_error_code"])
            self.assertEqual(out1["pruned_old_objects"], 1)
            self.assertEqual(out1["checkpoint_status_before"], "missing")

            # Verify checkpoint persisted in R2 & old 8-day journal pruned
            self.assertIn(("clockin-db-backups", "journals/_checkpoint.json"), transport.objects)
            self.assertNotIn(("clockin-db-backups", "journals/clockin_journal_20261201T000000Z_000000.enc"), transport.objects)

            # Verify Super Admin monitoring snapshot reads Healthy
            snap1 = get_cached_backup_monitoring_snapshot(store=LocalMonitorStore(mon_dir))
            self.assertEqual(snap1["journal"]["status"], "Healthy")
            self.assertTrue(snap1["journal"]["continuity_verified"])
            self.assertFalse(snap1["journal"]["recovery_verified"])

            # RUN 2: Subsequent hourly export loads checkpoint from real BackupR2Client
            now_iso2 = datetime.now(timezone.utc).isoformat()
            self.src.regularizations.insert_one({
                "id": "reg-step5a-2", "org_id": "org-a", "user_id": "u1",
                "status": "pending", "created_at": now_iso2,
            })
            buf2 = io.StringIO()
            with (
                patch.dict(os.environ, env, clear=False),
                patch("backup_db.BackupR2Client", return_value=real_r2),
                patch("sys.argv", ["export_incremental_journal.py", "--export", "--upload-r2", "--retention-days", "7"]),
                redirect_stdout(buf2),
            ):
                ej.main()

            out2 = json.loads(buf2.getvalue())
            self.assertEqual(out2["checkpoint_status_before"], "ok")
            self.assertTrue(out2["remote_content_verified"])
            self.assertTrue(out2["continuity_verified"])
            self.assertEqual(out2["counts"]["regularizations"], 1)

    def test_02_real_r2_client_catches_remote_same_size_corruption_without_advancing_checkpoint(self) -> None:
        transport = InMemoryS3Transport(corrupt_get_key_suffix=".enc")
        real_r2 = make_real_backup_r2_client(transport)

        with tempfile.TemporaryDirectory() as td:
            mon_dir = Path(td) / "monitor"
            env = {
                "BACKUP_MONGO_URL": self.mongo_url,
                "DB_NAME": self.src_db,
                "BACKUP_ENCRYPTION_KEY": self.test_key,
                "BACKUP_MONITOR_LOCAL_DIR": str(mon_dir),
            }
            with (
                patch.dict(os.environ, env, clear=False),
                patch("backup_db.BackupR2Client", return_value=real_r2),
                patch("sys.argv", ["export_incremental_journal.py", "--export", "--upload-r2", "--retention-days", "7"]),
                self.assertRaises(SystemExit) as cm,
            ):
                ej.main()
            self.assertEqual(cm.exception.code, 1)
            # Checkpoint MUST NOT have been created/advanced
            self.assertNotIn(("clockin-db-backups", "journals/_checkpoint.json"), transport.objects)
            # Failure status MUST have been published to monitoring
            snap = get_cached_backup_monitoring_snapshot(store=LocalMonitorStore(mon_dir))
            self.assertEqual(snap["journal"]["status"], "Failed")


if __name__ == "__main__":
    unittest.main()
