"""
Stage 5C.2B — Private Storage Backup Safety & Privacy Hardening Tests.

Covers all 12 required scenarios using isolated in-memory mongomock-motor and mocked R2 storage:
 1. Identical source and backup buckets rejected before storage ops.
 2. Missing / invalid bucket configuration rejected before storage ops.
 3. Valid separate buckets accepted.
 4. Successful expired selfie deletion (R2 + MongoDB + files metadata).
 5. Already missing selfie object (404 / NoSuchKey -> idempotent cleanup).
 6. R2 deletion failure preserves DB reference and succeeds on retry.
 7. Cross-organization isolation blocks deletion of another org's objects.
 8. Active (non-expired) selfie protection.
 9. Invalid or unauthorized object paths rejected without touching R2.
10. Repeated cleanup execution is idempotent.
11. Shared object reference protection (active attendance, user profile photo, claim receipt).
12. End-to-end encrypted backup & restore compatibility preserved.
"""
from __future__ import annotations

import os
import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import MagicMock, patch

from cryptography.fernet import Fernet
from mongomock_motor import AsyncMongoMockClient

BACKEND_DIR = Path(__file__).resolve().parent.parent
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))
if str(BACKEND_DIR / "scripts") not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR / "scripts"))

import backup_storage as bs  # noqa: E402
import core  # noqa: E402
from routers import privacy_monitoring as pm  # noqa: E402


class _FakeStorage:
    def __init__(self, objects: set[str] | None = None, fail_keys: set[str] | None = None):
        self.objects: set[str] = set(objects or set())
        self.fail_keys: set[str] = set(fail_keys or set())
        self.delete_calls: list[str] = []

    def delete(self, key: str) -> bool:
        self.delete_calls.append(key)
        if key in self.fail_keys:
            raise ConnectionError("Simulated R2 network outage")
        if key not in self.objects:
            raise FileNotFoundError("404 NoSuchKey")
        self.objects.remove(key)
        return True


class Stage5C2BStoragePrivacyHardeningTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.mock_client = AsyncMongoMockClient()
        self.mock_db = self.mock_client["ClockIn_Stage5C2B_Test"]
        self._patches = [
            patch.object(core, "db", self.mock_db),
            patch.object(pm, "db", self.mock_db),
        ]
        for p in self._patches:
            p.start()

        self.now_t = datetime(2026, 12, 24, 2, 0, 0, tzinfo=timezone.utc)
        self.expired_date = (self.now_t.date() - timedelta(days=120)).isoformat()
        self.active_date = (self.now_t.date() - timedelta(days=10)).isoformat()

        await self.mock_db.organisations.insert_many([
            {"id": "org-a", "name": "Org A", "privacy_policy": {"photo_retention_days": 90, "location_retention_days": 180}},
            {"id": "org-b", "name": "Org B", "privacy_policy": {"photo_retention_days": 90, "location_retention_days": 180}},
        ])
        self.hr_a = {"id": "u-hr-a", "org_id": "org-a", "role": "hr_admin", "name": "HR A"}

    async def asyncTearDown(self):
        for p in reversed(self._patches):
            p.stop()
        self.mock_client.close()

    # ── Scenarios 1, 2, 3: Backup Bucket Separation & Validation ──────────────

    def test_01_identical_source_and_backup_buckets_rejected_before_storage_ops(self):
        env = {"S3_BUCKET": "clockin-prod-private", "BACKUP_S3_BUCKET": "clockin-prod-private"}
        with patch.dict(os.environ, env, clear=False):
            with self.assertRaises(ValueError) as ctx:
                bs.validate_storage_bucket_separation(source="r2", upload_r2=True)
        self.assertIn("separate buckets", str(ctx.exception))
        # Sanitized: raw bucket name not echoed
        self.assertNotIn("clockin-prod-private", str(ctx.exception))

        # Verify main() fails BEFORE calling backup_r2_storage or BackupR2Client
        with patch.dict(os.environ, env, clear=False), \
             patch.object(bs, "backup_r2_storage") as m_src, \
             patch("sys.argv", ["backup_storage.py", "--source", "r2", "--upload-r2"]):
            with self.assertRaises(SystemExit) as sx:
                bs.main()
            self.assertEqual(sx.exception.code, 1)
            m_src.assert_not_called()

    def test_02_missing_and_invalid_bucket_config_rejected(self):
        for bad_env in [
            {"S3_BUCKET": "", "BACKUP_S3_BUCKET": "clockin-db-backups"},
            {"S3_BUCKET": "clockin-prod-private", "BACKUP_S3_BUCKET": ""},
            {"S3_BUCKET": "bad/bucket/../name", "BACKUP_S3_BUCKET": "clockin-db-backups"},
            {"S3_BUCKET": "clockin-prod-private", "BACKUP_S3_BUCKET": "INVALID_UPPER"},
        ]:
            with patch.dict(os.environ, bad_env, clear=False):
                with self.assertRaises(ValueError):
                    bs.validate_storage_bucket_separation(source="r2", upload_r2=True)

    def test_03_valid_separate_buckets_accepted(self):
        env = {"S3_BUCKET": "clockin-prod-private", "BACKUP_S3_BUCKET": "clockin-db-backups"}
        with patch.dict(os.environ, env, clear=False):
            res = bs.validate_storage_bucket_separation(source="r2", upload_r2=True)
        self.assertEqual(res["source_bucket"], "clockin-prod-private")
        self.assertEqual(res["backup_bucket"], "clockin-db-backups")

    # ── Scenarios 4, 5, 10: Successful Deletion, Already Missing, Repeated Runs ─

    async def test_04_05_10_expired_selfie_deletion_already_missing_and_repeated_runs(self):
        p_ok = "org-a/receipts/u1/selfie1.jpg"
        p_sess = "org-a/receipts/u1/selfie2.jpg"
        p_missing = "org-a/receipts/u2/gone.jpg"
        await self.mock_db.attendance.insert_many([
            {
                "id": "a-exp-1", "org_id": "org-a", "user_id": "u1", "date": self.expired_date,
                "selfie_path": p_ok, "sessions": [{"selfie_path": p_sess}],
            },
            {
                "id": "a-exp-2", "org_id": "org-a", "user_id": "u2", "date": self.expired_date,
                "selfie_path": p_missing, "sessions": [],
            },
        ])
        await self.mock_db.files.insert_one({"id": "f1", "org_id": "org-a", "storage_path": p_ok, "is_deleted": False})

        fake_store = _FakeStorage(objects={p_ok, p_sess})
        with patch.object(pm, "get_storage", return_value=fake_store), patch.object(pm, "now_utc", return_value=self.now_t):
            r1 = await pm.purge_expired_location_and_photos(dry_run=False, user=self.hr_a)
            # Repeated execution is safe & idempotent
            r2 = await pm.purge_expired_location_and_photos(dry_run=False, user=self.hr_a)

        self.assertEqual(r1["photos_purged"], 2)
        self.assertEqual(r1["r2_deleted"], 2)
        self.assertEqual(r1["r2_already_missing"], 1)
        self.assertEqual(r1["r2_failed"], 0)
        self.assertEqual(fake_store.objects, set())
        self.assertIsNone((await self.mock_db.attendance.find_one({"id": "a-exp-1"}))["selfie_path"])
        self.assertIsNone((await self.mock_db.attendance.find_one({"id": "a-exp-1"}))["sessions"][0]["selfie_path"])
        self.assertTrue((await self.mock_db.files.find_one({"id": "f1"}))["is_deleted"])

        # Repeated run finds 0 expired selfies, makes 0 extra deletes
        self.assertEqual(r2["photos_purged"], 0)
        self.assertEqual(r2["r2_deleted"], 0)
        self.assertEqual(r2["r2_failed"], 0)

    # ── Scenario 6: R2 Deletion Failure Preserves DB Ref & Succeeds on Retry ──

    async def test_06_r2_deletion_failure_preserves_db_reference_and_retries_cleanly(self):
        p_fail = "org-a/receipts/u1/flaky.jpg"
        await self.mock_db.attendance.insert_one({
            "id": "a-flaky", "org_id": "org-a", "user_id": "u1", "date": self.expired_date,
            "selfie_path": p_fail, "sessions": [{"selfie_path": p_fail}],
        })
        fake_store = _FakeStorage(objects={p_fail}, fail_keys={p_fail})

        with patch.object(pm, "get_storage", return_value=fake_store), patch.object(pm, "now_utc", return_value=self.now_t):
            r_fail = await pm.purge_expired_location_and_photos(dry_run=False, user=self.hr_a)

        self.assertEqual(r_fail["r2_failed"], 1)
        self.assertEqual(r_fail["photos_purged"], 0)
        # DB reference MUST remain intact for retry!
        doc_after_fail = await self.mock_db.attendance.find_one({"id": "a-flaky"})
        self.assertEqual(doc_after_fail["selfie_path"], p_fail)
        self.assertEqual(doc_after_fail["sessions"][0]["selfie_path"], p_fail)

        # Transient R2 failure clears -> retry succeeds and clears DB reference
        fake_store.fail_keys.clear()
        with patch.object(pm, "get_storage", return_value=fake_store), patch.object(pm, "now_utc", return_value=self.now_t):
            r_retry = await pm.purge_expired_location_and_photos(dry_run=False, user=self.hr_a)

        self.assertEqual(r_retry["r2_deleted"], 1)
        self.assertEqual(r_retry["r2_failed"], 0)
        self.assertEqual(r_retry["photos_purged"], 1)
        self.assertIsNone((await self.mock_db.attendance.find_one({"id": "a-flaky"}))["selfie_path"])

    # ── Scenarios 7, 8, 9: Cross-Org, Active Selfie, and Invalid Path Protection ─

    async def test_07_08_09_cross_org_active_and_invalid_paths_protected(self):
        p_active = "org-a/receipts/u1/recent.jpg"
        p_other_org = "org-b/receipts/u9/other.jpg"
        p_traversal = "../org-b/receipts/u9/secret.jpg"
        p_abs = "/etc/passwd"

        await self.mock_db.attendance.insert_many([
            {"id": "a-active", "org_id": "org-a", "user_id": "u1", "date": self.active_date, "selfie_path": p_active, "sessions": []},
            {"id": "a-cross", "org_id": "org-a", "user_id": "u1", "date": self.expired_date, "selfie_path": p_other_org, "sessions": []},
            {"id": "a-trav", "org_id": "org-a", "user_id": "u2", "date": self.expired_date, "selfie_path": p_traversal, "sessions": [{"selfie_path": p_abs}]},
            {"id": "a-orgb", "org_id": "org-b", "user_id": "u9", "date": self.expired_date, "selfie_path": p_other_org, "sessions": []},
        ])

        fake_store = _FakeStorage(objects={p_active, p_other_org})
        with patch.object(pm, "get_storage", return_value=fake_store), patch.object(pm, "now_utc", return_value=self.now_t):
            res = await pm.purge_expired_location_and_photos(dry_run=False, user=self.hr_a)

        # ZERO R2 deletions executed for active, cross-org, or traversal paths!
        self.assertEqual(fake_store.delete_calls, [])
        self.assertEqual(res["r2_deleted"], 0)
        self.assertEqual(res["r2_skipped_invalid"], 3)
        self.assertIn(p_active, fake_store.objects)
        self.assertIn(p_other_org, fake_store.objects)
        # Active selfie record untouched
        self.assertEqual((await self.mock_db.attendance.find_one({"id": "a-active"}))["selfie_path"], p_active)
        # Org B's attendance record untouched
        self.assertEqual((await self.mock_db.attendance.find_one({"id": "a-orgb"}))["selfie_path"], p_other_org)

    # ── Scenario 11: Shared Object Reference Protection ───────────────────────

    async def test_11_shared_object_references_protected_from_r2_deletion(self):
        p_shared_active = "org-a/receipts/u1/shared_att.jpg"
        p_shared_avatar = "org-a/avatars/u1/avatar.jpg"
        p_shared_claim = "org-a/receipts/u1/receipt.jpg"

        await self.mock_db.attendance.insert_many([
            {"id": "a-exp-s1", "org_id": "org-a", "user_id": "u1", "date": self.expired_date, "selfie_path": p_shared_active, "sessions": []},
            {"id": "a-act-s1", "org_id": "org-a", "user_id": "u1", "date": self.active_date, "selfie_path": p_shared_active, "sessions": []},
            {"id": "a-exp-s2", "org_id": "org-a", "user_id": "u2", "date": self.expired_date, "selfie_path": p_shared_avatar, "sessions": []},
            {"id": "a-exp-s3", "org_id": "org-a", "user_id": "u3", "date": self.expired_date, "selfie_path": p_shared_claim, "sessions": []},
        ])
        await self.mock_db.users.insert_one({"id": "u2", "org_id": "org-a", "profile_photo_key": p_shared_avatar})
        await self.mock_db.claims.insert_one({"id": "c1", "org_id": "org-a", "receipt_path": p_shared_claim})

        fake_store = _FakeStorage(objects={p_shared_active, p_shared_avatar, p_shared_claim})
        with patch.object(pm, "get_storage", return_value=fake_store), patch.object(pm, "now_utc", return_value=self.now_t):
            res = await pm.purge_expired_location_and_photos(dry_run=False, user=self.hr_a)

        # All 3 shared R2 objects MUST be preserved; expired attendance links cleared
        self.assertEqual(fake_store.delete_calls, [])
        self.assertEqual(res["r2_deleted"], 0)
        self.assertEqual(res["r2_skipped_shared"], 3)
        self.assertEqual(res["photos_purged"], 3)
        self.assertEqual(len(fake_store.objects), 3)

    # ── Scenario 12: Encrypted Backup & Restore Compatibility Preserved ───────

    def test_12_encrypted_backup_and_restore_preserved(self):
        key = Fernet.generate_key().decode()
        with tempfile.TemporaryDirectory() as td, patch.dict(os.environ, {"BACKUP_ENCRYPTION_KEY": key}):
            root = Path(td)
            src = root / "src"
            out = root / "out"
            rest = root / "rest"
            f = src / "org-a" / "receipts" / "u1" / "doc.pdf"
            f.parent.mkdir(parents=True, exist_ok=True)
            f.write_bytes(b"%PDF-1.4\nSynthetic")

            bkp = bs.backup_local_storage(src, out)
            r = bs.restore_encrypted_archive(Path(bkp["archive_path"]), rest, Path(bkp["manifest_path"]), org_id="org-a")
            self.assertEqual(r["restored_count"], 1)
            self.assertTrue(r["manifest_verified"])
            self.assertEqual((rest / "org-a/receipts/u1/doc.pdf").read_bytes(), b"%PDF-1.4\nSynthetic")


if __name__ == "__main__":
    unittest.main()
