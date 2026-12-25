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
from fastapi import HTTPException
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
    def __init__(self, objects: set[str] | None = None, fail_keys: set[str] | None = None, exists_fail_keys: set[str] | None = None):
        self.objects: set[str] = set(objects or set())
        self.fail_keys: set[str] = set(fail_keys or set())
        self.exists_fail_keys: set[str] = set(exists_fail_keys or set())
        self.delete_calls: list[str] = []
        self.exists_calls: list[str] = []

    def exists(self, key: str) -> bool:
        self.exists_calls.append(key)
        if key in self.exists_fail_keys:
            raise PermissionError("403 AccessDenied")
        return key in self.objects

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
        p_sess = "org-a/selfies/u1/selfie2.jpg"
        p_missing = "org-a/selfies/u2/gone.jpg"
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
        await self.mock_db.files.insert_one({
            "id": "f1", "org_id": "org-a", "owner_id": "u1", "storage_path": p_ok,
            "content_type": "image/jpeg", "purpose": "attendance_selfie", "ref_kinds": ["attendance_selfie"], "is_deleted": False,
        })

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
        p_fail = "org-a/selfies/u1/flaky.jpg"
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
        p_shared_active = "org-a/selfies/u1/shared_att.jpg"
        p_shared_avatar = "org-a/selfies/u2/shared_avatar.jpg"
        p_shared_claim = "org-a/selfies/u3/receipt.jpg"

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

    # ── SF-1: Structured Storage Error Classification ─────────────────────────

    async def test_13_sf1_permission_auth_and_missing_bucket_never_classified_as_missing_object(self):
        class _FakeClientErr(Exception):
            def __init__(self, code: str, status: int, msg: str):
                super().__init__(msg)
                self.response = {"Error": {"Code": code}, "ResponseMetadata": {"HTTPStatusCode": status}}

        # 403 AccessDenied with '404' inside RequestId MUST be 'failed'
        e_403_404 = _FakeClientErr("AccessDenied", 403, "Access Denied (RequestId: 9404123)")
        self.assertEqual(pm._classify_storage_delete_error(e_403_404), "failed")
        # InvalidAccessKeyId / SignatureDoesNotMatch -> 'failed'
        self.assertEqual(pm._classify_storage_delete_error(_FakeClientErr("InvalidAccessKeyId", 403, "Invalid key")), "failed")
        self.assertEqual(pm._classify_storage_delete_error(_FakeClientErr("SignatureDoesNotMatch", 403, "Bad sig")), "failed")
        # Missing bucket (NoSuchBucket with HTTP 404) -> 'failed' (NOT missing object!)
        self.assertEqual(pm._classify_storage_delete_error(_FakeClientErr("NoSuchBucket", 404, "Bucket missing")), "failed")
        # Unambiguous NoSuchKey (HTTP 404) -> 'already_missing'
        self.assertEqual(pm._classify_storage_delete_error(_FakeClientErr("NoSuchKey", 404, "Key missing")), "already_missing")

        # End-to-end: 403 AccessDenied with '404' in RequestId preserves DB selfie_path
        p_perm = "org-a/selfies/u1/perm_denied.jpg"
        await self.mock_db.attendance.insert_one({
            "id": "a-perm", "org_id": "org-a", "user_id": "u1", "date": self.expired_date,
            "selfie_path": p_perm, "sessions": [],
        })
        bad_store = MagicMock()
        bad_store.delete.side_effect = e_403_404
        with patch.object(pm, "get_storage", return_value=bad_store), patch.object(pm, "now_utc", return_value=self.now_t):
            res = await pm.purge_expired_location_and_photos(dry_run=False, user=self.hr_a)
        self.assertEqual(res["r2_failed"], 1)
        self.assertEqual(res["r2_already_missing"], 0)
        self.assertEqual((await self.mock_db.attendance.find_one({"id": "a-perm"}))["selfie_path"], p_perm)

    # ── SF-2: Strict Selfie Ownership & Prefix/Purpose Validation ─────────────

    async def test_14_sf2_avatar_logo_wrong_employee_and_pdf_rejected(self):
        # Avatars, logos, wrong user_id, PDF extension, and wrong metadata owner MUST be rejected
        self.assertFalse(pm._validate_org_owned_selfie_key("org-a/avatars/u1/pic.jpg", "org-a", "u1"))
        self.assertFalse(pm._validate_org_owned_selfie_key("org-a/logos/u1/logo.png", "org-a", "u1"))
        self.assertFalse(pm._validate_org_owned_selfie_key("org-a/receipts/u2/selfie.jpg", "org-a", "u1"))
        self.assertFalse(pm._validate_org_owned_selfie_key("org-a/receipts/u1/expense.pdf", "org-a", "u1"))
        self.assertTrue(pm._validate_org_owned_selfie_key("org-a/receipts/u1/selfie.jpg", "org-a", "u1"))
        self.assertTrue(pm._validate_org_owned_selfie_key("org-a/selfies/u1/selfie.webp", "org-a", "u1"))

        p_av = "org-a/avatars/u1/old_av.jpg"
        p_lg = "org-a/logos/u1/old_logo.png"
        p_other_emp = "org-a/receipts/u2/other.jpg"
        p_pdf_meta = "org-a/receipts/u1/masked.jpg"
        await self.mock_db.files.insert_one({
            "id": "f-pdf", "org_id": "org-a", "owner_id": "u1", "storage_path": p_pdf_meta, "content_type": "application/pdf",
        })
        await self.mock_db.attendance.insert_many([
            {"id": "a-sf2-1", "org_id": "org-a", "user_id": "u1", "date": self.expired_date, "selfie_path": p_av, "sessions": []},
            {"id": "a-sf2-2", "org_id": "org-a", "user_id": "u1", "date": self.expired_date, "selfie_path": p_lg, "sessions": []},
            {"id": "a-sf2-3", "org_id": "org-a", "user_id": "u1", "date": self.expired_date, "selfie_path": p_other_emp, "sessions": []},
            {"id": "a-sf2-4", "org_id": "org-a", "user_id": "u1", "date": self.expired_date, "selfie_path": p_pdf_meta, "sessions": []},
        ])
        fake_store = _FakeStorage(objects={p_av, p_lg, p_other_emp, p_pdf_meta})
        with patch.object(pm, "get_storage", return_value=fake_store), patch.object(pm, "now_utc", return_value=self.now_t):
            res = await pm.purge_expired_location_and_photos(dry_run=False, user=self.hr_a)

        self.assertEqual(fake_store.delete_calls, [])
        self.assertEqual(res["r2_deleted"], 0)
        self.assertEqual(res["r2_skipped_invalid"], 4)

    # ── SF-3: Lease Concurrency, Renewal, Expiry Recovery & Org Independence ──

    async def test_15_sf3_purge_lease_409_overlap_expiry_recovery_ownership_and_org_independence(self):
        with patch.object(pm, "now_utc", return_value=self.now_t):
            tok_a = await pm._acquire_purge_lease("org-a", "u-hr-a", ttl_seconds=60)
            # Same-org concurrent acquire MUST raise 409
            with self.assertRaises(HTTPException) as ctx_409:
                await pm._acquire_purge_lease("org-a", "u-hr-a-2", ttl_seconds=60)
            self.assertEqual(ctx_409.exception.status_code, 409)

            # Different org acquires independently without blocking
            tok_b = await pm._acquire_purge_lease("org-b", "u-hr-b", ttl_seconds=60)
            self.assertNotEqual(tok_a, tok_b)

            # Wrong token CANNOT renew or release org-a's lease
            self.assertFalse(await pm._renew_purge_lease("org-a", "wrong-token"))
            self.assertFalse(await pm._release_purge_lease("org-a", "wrong-token"))
            self.assertTrue(await pm._renew_purge_lease("org-a", tok_a))

        # Simulate worker crash & lease expiry -> next worker recovers expired lease atomically
        after_expiry = self.now_t + timedelta(seconds=120)
        with patch.object(pm, "now_utc", return_value=after_expiry):
            tok_recovered = await pm._acquire_purge_lease("org-a", "u-hr-a-new", ttl_seconds=60)
            self.assertNotEqual(tok_recovered, tok_a)
            self.assertTrue(await pm._release_purge_lease("org-a", tok_recovered))
            self.assertTrue(await pm._release_purge_lease("org-b", tok_b))

    # ── SF-3: Newly Protected Collections, Race Re-Check & Changed Path ───────

    async def test_16_sf3_all_shared_collections_race_recheck_and_changed_selfie_path(self):
        paths = {
            "offline": "org-a/selfies/u1/off.jpg",
            "helpdesk": "org-a/selfies/u1/hd.jpg",
            "hd_comment": "org-a/selfies/u1/hdc.jpg",
            "support": "org-a/selfies/u1/sup.jpg",
            "announce": "org-a/selfies/u1/ann.jpg",
            "ext_req": "org-a/selfies/u1/ext.jpg",
            "task": "org-a/selfies/u1/tsk.jpg",
            "leave": "org-a/selfies/u1/lv.jpg",
        }
        await self.mock_db.offline_attendance.insert_one({"id": "oa1", "org_id": "org-a", "selfie_url": paths["offline"]})
        await self.mock_db.helpdesk_tickets.insert_one({
            "id": "hd1", "org_id": "org-a", "attachment_url": paths["helpdesk"],
            "comments": [{"attachment_url": paths["hd_comment"]}],
        })
        await self.mock_db.support_tickets.insert_one({"id": "st1", "org_id": "org-a", "attachment_url": paths["support"]})
        await self.mock_db.announcements.insert_one({"id": "an1", "org_id": "org-a", "attachment_url": paths["announce"]})
        await self.mock_db.extended_requests.insert_one({"id": "er1", "org_id": "org-a", "attachment_url": paths["ext_req"]})
        await self.mock_db.tasks.insert_one({"id": "tk1", "org_id": "org-a", "attachment_url": paths["task"]})
        await self.mock_db.leaves.insert_one({"id": "lv1", "org_id": "org-a", "attachment_url": paths["leave"]})

        for idx, (k, p) in enumerate(paths.items()):
            await self.mock_db.attendance.insert_one({
                "id": f"a-col-{idx}", "org_id": "org-a", "user_id": "u1", "date": self.expired_date,
                "selfie_path": p, "sessions": [],
            })

        fake_store = _FakeStorage(objects=set(paths.values()))
        with patch.object(pm, "get_storage", return_value=fake_store), patch.object(pm, "now_utc", return_value=self.now_t):
            res = await pm.purge_expired_location_and_photos(dry_run=False, user=self.hr_a)
        self.assertEqual(fake_store.delete_calls, [])
        self.assertEqual(res["r2_skipped_shared"], len(paths))

        # Race test: newly created claim appears between quarantine mark and post-quarantine re-check
        p_race = "org-a/receipts/u1/raced.jpg"
        await self.mock_db.files.insert_one({
            "id": "f-race", "org_id": "org-a", "owner_id": "u1", "storage_path": p_race,
            "content_type": "image/jpeg", "purpose": "attendance_selfie", "ref_kinds": ["attendance_selfie"], "is_deleted": False,
        })
        await self.mock_db.attendance.insert_one({"id": "a-race", "org_id": "org-a", "user_id": "u1", "date": self.expired_date, "selfie_path": p_race, "sessions": []})
        race_store = _FakeStorage(objects={p_race})

        real_ref_check = pm._is_object_referenced_elsewhere
        call_n = {"n": 0}

        async def racing_ref_check(oid, path, expiring_ids):
            call_n["n"] += 1
            if path == p_race and call_n["n"] == 2:
                await self.mock_db.claims.insert_one({"id": "c-race", "org_id": "org-a", "receipt_path": p_race})
            return await real_ref_check(oid, path, expiring_ids)

        with patch.object(pm, "get_storage", return_value=race_store), \
             patch.object(pm, "_is_object_referenced_elsewhere", side_effect=racing_ref_check), \
             patch.object(pm, "now_utc", return_value=self.now_t):
            r_race = await pm.purge_expired_location_and_photos(dry_run=False, user=self.hr_a)

        self.assertEqual(race_store.delete_calls, [])
        self.assertEqual(r_race["r2_skipped_shared"], 1)
        # Quarantine rolled back cleanly to is_deleted=False!
        self.assertFalse((await self.mock_db.files.find_one({"id": "f-race"}))["is_deleted"])

        # Changed selfie_path during cleanup -> conditional DB update skips without overwriting
        p_orig = "org-a/selfies/u1/orig.jpg"
        p_new = "org-a/selfies/u1/new_concurrent.jpg"
        await self.mock_db.attendance.insert_one({"id": "a-chg", "org_id": "org-a", "user_id": "u1", "date": self.expired_date, "selfie_path": p_orig, "sessions": []})
        chg_store = _FakeStorage(objects={p_orig, p_new})
        real_renew = pm._renew_purge_lease

        async def mutate_att_on_renew(oid, token):
            # Simulate concurrent update changing selfie_path right before conditional DB clear
            await self.mock_db.attendance.update_one({"id": "a-chg"}, {"$set": {"selfie_path": p_new}})
            return await real_renew(oid, token)

        with patch.object(pm, "get_storage", return_value=chg_store), \
             patch.object(pm, "_renew_purge_lease", side_effect=mutate_att_on_renew), \
             patch.object(pm, "now_utc", return_value=self.now_t):
            r_chg = await pm.purge_expired_location_and_photos(dry_run=False, user=self.hr_a)

        self.assertEqual(r_chg["conditional_update_skipped"], 1)
        self.assertEqual((await self.mock_db.attendance.find_one({"id": "a-chg"}))["selfie_path"], p_new)

    # ── Stage 5C.2C.2 Step 3: Ambiguous receipts/ Purpose Protection ──────────

    async def test_17_ambiguous_receipts_without_selfie_purpose_never_deleted(self):
        p_ambig_no_meta = "org-a/receipts/u1/untagged.jpg"
        p_ambig_expense = "org-a/receipts/u1/hotel_bill.jpg"
        p_verified_selfie = "org-a/receipts/u1/tagged_selfie.jpg"

        await self.mock_db.files.insert_many([
            {"id": "f-exp", "org_id": "org-a", "owner_id": "u1", "storage_path": p_ambig_expense, "content_type": "image/jpeg", "ref_kinds": ["expense_receipt"], "is_deleted": False},
            {"id": "f-slf", "org_id": "org-a", "owner_id": "u1", "storage_path": p_verified_selfie, "content_type": "image/jpeg", "purpose": "attendance_selfie", "ref_kinds": ["attendance_selfie"], "is_deleted": False},
        ])
        await self.mock_db.attendance.insert_many([
            {"id": "a-amb-1", "org_id": "org-a", "user_id": "u1", "date": self.expired_date, "selfie_path": p_ambig_no_meta, "sessions": []},
            {"id": "a-amb-2", "org_id": "org-a", "user_id": "u1", "date": self.expired_date, "selfie_path": p_ambig_expense, "sessions": []},
            {"id": "a-amb-3", "org_id": "org-a", "user_id": "u1", "date": self.expired_date, "selfie_path": p_verified_selfie, "sessions": []},
        ])
        fake_store = _FakeStorage(objects={p_ambig_no_meta, p_ambig_expense, p_verified_selfie})
        with patch.object(pm, "get_storage", return_value=fake_store), patch.object(pm, "now_utc", return_value=self.now_t):
            res = await pm.purge_expired_location_and_photos(dry_run=False, user=self.hr_a)

        self.assertEqual(res["r2_skipped_ambiguous"], 2)
        self.assertEqual(res["r2_deleted"], 1)
        self.assertEqual(fake_store.delete_calls, [p_verified_selfie])
        self.assertIn(p_ambig_no_meta, fake_store.objects)
        self.assertIn(p_ambig_expense, fake_store.objects)

    # ── Stage 5C.2C.2 Step 2: Atomic Writer-Side File Reference Coordination ──

    async def test_18_atomic_attachment_writer_blocks_deleted_and_quarantined_files(self):
        from storage import claim_internal_file_reference

        p_ok = "org-a/receipts/u1/live.jpg"
        p_del = "org-a/receipts/u1/deleted.jpg"
        p_quar = "org-a/receipts/u1/quarantined.jpg"
        await self.mock_db.files.insert_many([
            {"id": "f-ok", "org_id": "org-a", "owner_id": "u1", "storage_path": p_ok, "is_deleted": False, "active_ref_count": 0, "ref_kinds": []},
            {"id": "f-del", "org_id": "org-a", "owner_id": "u1", "storage_path": p_del, "is_deleted": True},
            {"id": "f-quar", "org_id": "org-a", "owner_id": "u1", "storage_path": p_quar, "is_deleted": False, "purge_quarantine_token": "tok-1"},
        ])

        # 1. Valid internal file claimed atomically -> active_refs records stable token & ref_kind recorded
        await claim_internal_file_reference(self.mock_db, "org-a", p_ok, ref_kind="helpdesk_attachment", ref_id="tkt-1")
        fdoc = await self.mock_db.files.find_one({"id": "f-ok"})
        self.assertIn("helpdesk_attachment:tkt-1", fdoc["active_refs"])
        self.assertIn("helpdesk_attachment", fdoc["ref_kinds"])

        # 2. Deleted & quarantined files rejected with HTTP 409
        for blocked in (p_del, p_quar):
            with self.assertRaises(HTTPException) as ctx:
                await claim_internal_file_reference(self.mock_db, "org-a", blocked, ref_kind="expense_receipt")
            self.assertEqual(ctx.exception.status_code, 409)

        # 3. Cross-org file rejected with HTTP 403
        with self.assertRaises(HTTPException) as ctx_x:
            await claim_internal_file_reference(self.mock_db, "org-a", "org-b/receipts/u9/other.jpg", ref_kind="leave_attachment")
        self.assertEqual(ctx_x.exception.status_code, 403)

        # 4. Legitimate external URL passes through untouched
        ext = await claim_internal_file_reference(self.mock_db, "org-a", "https://example.edu/notice.pdf", ref_kind="announcement_attachment")
        self.assertEqual(ext, "https://example.edu/notice.pdf")

    # ── Stage 5C.2C.2 Step 4: Failure Recovery (Stale Quarantine & Lease Loss) ─

    async def test_19_failure_recovery_stale_quarantine_and_lease_loss_fail_closed(self):
        p_stale = "org-a/selfies/u1/crashed_worker.jpg"
        past_exp = (self.now_t - timedelta(minutes=10)).isoformat()
        await self.mock_db.files.insert_one({
            "id": "f-stale", "org_id": "org-a", "owner_id": "u1", "storage_path": p_stale,
            "content_type": "image/jpeg", "purpose": "attendance_selfie", "ref_kinds": ["attendance_selfie"],
            "is_deleted": True, "purge_quarantine_token": "dead-worker-tok", "purge_quarantine_expires_at": past_exp,
        })
        await self.mock_db.attendance.insert_one({
            "id": "a-stale", "org_id": "org-a", "user_id": "u1", "date": self.expired_date,
            "selfie_path": p_stale, "sessions": [],
        })
        fake_store = _FakeStorage(objects={p_stale})
        with patch.object(pm, "get_storage", return_value=fake_store), patch.object(pm, "now_utc", return_value=self.now_t):
            res = await pm.purge_expired_location_and_photos(dry_run=False, user=self.hr_a)

        self.assertEqual(res["stale_quarantines_recovered"], 1)
        self.assertEqual(res["r2_deleted"], 1)
        self.assertEqual(res["photos_purged"], 1)
        f_after = await self.mock_db.files.find_one({"id": "f-stale"})
        self.assertTrue(f_after["r2_deleted_confirmed"])
        self.assertNotIn("purge_quarantine_token", f_after)

        # Lease loss mid-run -> fail closed without deleting R2 objects
        p_lost = "org-a/selfies/u1/lease_lost.jpg"
        await self.mock_db.attendance.insert_one({
            "id": "a-lost", "org_id": "org-a", "user_id": "u1", "date": self.expired_date,
            "selfie_path": p_lost, "sessions": [],
        })
        lost_store = _FakeStorage(objects={p_lost})
        with patch.object(pm, "get_storage", return_value=lost_store), \
             patch.object(pm, "_renew_purge_lease", return_value=False), \
             patch.object(pm, "now_utc", return_value=self.now_t):
            res_lost = await pm.purge_expired_location_and_photos(dry_run=False, user=self.hr_a)
        self.assertEqual(lost_store.delete_calls, [])
        self.assertGreaterEqual(res_lost["r2_failed"], 1)
        self.assertEqual((await self.mock_db.attendance.find_one({"id": "a-lost"}))["selfie_path"], p_lost)

    # ── Stage 5C.2C.4: CR-1 Crash Recovery, LC-5 URL Parsing, LC-1..LC-4 ──────

    async def test_21_cr1_crash_before_vs_after_delete_and_uncertain_r2_state(self):
        # Case A: Crash AFTER delete (delete_attempted persisted, object already gone from R2)
        p_after = "org-a/selfies/u1/crash_after_del.jpg"
        past_exp = (self.now_t - timedelta(minutes=10)).isoformat()
        await self.mock_db.files.insert_one({
            "id": "f-after", "org_id": "org-a", "owner_id": "u1", "storage_path": p_after,
            "content_type": "image/jpeg", "purpose": "attendance_selfie", "ref_kinds": ["attendance_selfie"],
            "is_deleted": True, "purge_state": "delete_attempted",
            "purge_quarantine_token": "dead-w1", "purge_quarantine_expires_at": past_exp,
        })
        await self.mock_db.attendance.insert_one({
            "id": "a-after", "org_id": "org-a", "user_id": "u1", "date": self.expired_date,
            "selfie_path": p_after, "sessions": [],
        })
        store_a = _FakeStorage(objects=set())
        with patch.object(pm, "get_storage", return_value=store_a), patch.object(pm, "now_utc", return_value=self.now_t):
            res_a = await pm.purge_expired_location_and_photos(dry_run=False, user=self.hr_a)

        self.assertEqual(res_a["stale_quarantines_recovered"], 1)
        self.assertIn(p_after, store_a.exists_calls)
        f_after = await self.mock_db.files.find_one({"id": "f-after"})
        self.assertEqual(f_after["purge_state"], "deleted_confirmed")
        self.assertTrue(f_after["is_deleted"])
        self.assertTrue(f_after["r2_deleted_confirmed"])
        self.assertIsNone((await self.mock_db.attendance.find_one({"id": "a-after"}))["selfie_path"])

        # Case B: Ambiguous/network error during delete -> uncertain_r2_state (NEVER restored to available!)
        p_unc = "org-a/selfies/u1/uncertain_timeout.jpg"
        await self.mock_db.files.insert_one({
            "id": "f-unc", "org_id": "org-a", "owner_id": "u1", "storage_path": p_unc,
            "content_type": "image/jpeg", "purpose": "attendance_selfie", "ref_kinds": ["attendance_selfie"],
            "is_deleted": False,
        })
        await self.mock_db.attendance.insert_one({
            "id": "a-unc", "org_id": "org-a", "user_id": "u1", "date": self.expired_date,
            "selfie_path": p_unc, "sessions": [],
        })
        store_fail = _FakeStorage(objects={p_unc}, fail_keys={p_unc}, exists_fail_keys={p_unc})
        with patch.object(pm, "get_storage", return_value=store_fail), patch.object(pm, "now_utc", return_value=self.now_t):
            res_b = await pm.purge_expired_location_and_photos(dry_run=False, user=self.hr_a)
        self.assertEqual(res_b["r2_failed"], 1)
        f_unc = await self.mock_db.files.find_one({"id": "f-unc"})
        self.assertEqual(f_unc["purge_state"], "uncertain_r2_state")
        self.assertTrue(f_unc["is_deleted"])

        from storage import claim_internal_file_reference
        with self.assertRaises(HTTPException) as ctx_unc:
            await claim_internal_file_reference(self.mock_db, "org-a", p_unc, ref_kind="helpdesk_attachment", ref_id="t-unc")
        self.assertEqual(ctx_unc.exception.status_code, 409)

        # Next recovery run while exists() fails with 403 AccessDenied -> stays uncertain_r2_state
        later_t = self.now_t + timedelta(minutes=15)
        with patch.object(pm, "get_storage", return_value=store_fail), patch.object(pm, "now_utc", return_value=later_t):
            await pm.purge_expired_location_and_photos(dry_run=False, user=self.hr_a)
        f_still_unc = await self.mock_db.files.find_one({"id": "f-unc"})
        self.assertEqual(f_still_unc["purge_state"], "uncertain_r2_state")
        self.assertTrue(f_still_unc["is_deleted"])

        # Once storage responds and confirms object is absent -> reconciled to deleted_confirmed
        store_gone = _FakeStorage(objects=set())
        later_t2 = later_t + timedelta(minutes=15)
        with patch.object(pm, "get_storage", return_value=store_gone), patch.object(pm, "now_utc", return_value=later_t2):
            res_rec = await pm.purge_expired_location_and_photos(dry_run=False, user=self.hr_a)
        self.assertEqual(res_rec["stale_quarantines_recovered"], 1)
        f_final = await self.mock_db.files.find_one({"id": "f-unc"})
        self.assertEqual(f_final["purge_state"], "deleted_confirmed")
        self.assertTrue(f_final["r2_deleted_confirmed"])

    async def test_22_lc5_internal_url_parsing_absolute_relative_traversal_and_external(self):
        from storage import extract_internal_storage_key, claim_internal_file_reference

        self.assertEqual(
            extract_internal_storage_key("https://clockin-api-sg.onrender.com/api/files/org-a/receipts/u1/bill.pdf?dl=1"),
            "org-a/receipts/u1/bill.pdf",
        )
        self.assertEqual(
            extract_internal_storage_key("/api/files/org-a/selfies/u1/pic.jpg"),
            "org-a/selfies/u1/pic.jpg",
        )
        self.assertEqual(
            extract_internal_storage_key("org-a/receipts/u1/bill.pdf"),
            "org-a/receipts/u1/bill.pdf",
        )
        with patch.dict(os.environ, {"S3_ENDPOINT_URL": "https://acct123.r2.cloudflarestorage.com", "S3_BUCKET": "clockin-private"}):
            self.assertEqual(
                extract_internal_storage_key("https://acct123.r2.cloudflarestorage.com/clockin-private/org-a/receipts/u1/r.jpg"),
                "org-a/receipts/u1/r.jpg",
            )
        self.assertIsNone(extract_internal_storage_key("https://example.edu/documents/circular.pdf"))

        for bad_url in (
            "https://clockin-api-sg.onrender.com/api/files/org-a/%2e%2e/org-b/receipts/u1/x.jpg",
            "/api/files/org-a/receipts/%5c../secret.jpg",
            "org-a/receipts/u1/bad\x00.jpg",
        ):
            with self.assertRaises(HTTPException) as ctx_bad:
                extract_internal_storage_key(bad_url)
            self.assertEqual(ctx_bad.exception.status_code, 400)

        p_q = "org-a/receipts/u1/quar_abs.jpg"
        await self.mock_db.files.insert_one({
            "id": "f-qabs", "org_id": "org-a", "owner_id": "u1", "storage_path": p_q,
            "is_deleted": True, "purge_state": "quarantined",
        })
        with self.assertRaises(HTTPException) as ctx_q:
            await claim_internal_file_reference(
                self.mock_db, "org-a", f"https://clockin-api-sg.onrender.com/api/files/{p_q}",
                ref_kind="claim_receipt", ref_id="c-1",
            )
        self.assertEqual(ctx_q.exception.status_code, 409)

    async def test_23_lc1_lc2_lc3_claim_rollback_retry_idempotency_and_replace_release(self):
        from storage import claim_internal_file_reference, release_internal_file_reference, replace_internal_file_reference

        p1 = "org-a/receipts/u1/f1.jpg"
        p2 = "org-a/receipts/u1/f2.jpg"
        await self.mock_db.files.insert_many([
            {"id": "f-1", "org_id": "org-a", "owner_id": "u1", "storage_path": p1, "is_deleted": False, "active_refs": []},
            {"id": "f-2", "org_id": "org-a", "owner_id": "u1", "storage_path": p2, "is_deleted": False, "active_refs": []},
        ])

        # LC-2: Retry with identical ref_id is idempotent (no counter inflation)
        for _ in range(3):
            await claim_internal_file_reference(self.mock_db, "org-a", p1, ref_kind="claim_receipt", ref_id="claim-1")
        f1 = await self.mock_db.files.find_one({"id": "f-1"})
        self.assertEqual(f1["active_refs"], ["claim_receipt:claim-1"])

        await claim_internal_file_reference(self.mock_db, "org-a", p1, ref_kind="claim_receipt", ref_id="claim-2")
        f1 = await self.mock_db.files.find_one({"id": "f-1"})
        self.assertEqual(set(f1["active_refs"]), {"claim_receipt:claim-1", "claim_receipt:claim-2"})

        # LC-3: Replacing claim-1's attachment from p1 -> p2 releases ONLY claim-1 on p1, preserving claim-2
        await replace_internal_file_reference(self.mock_db, "org-a", p1, p2, ref_kind="claim_receipt", ref_id="claim-1")
        f1 = await self.mock_db.files.find_one({"id": "f-1"})
        f2 = await self.mock_db.files.find_one({"id": "f-2"})
        self.assertEqual(f1["active_refs"], ["claim_receipt:claim-2"])
        self.assertEqual(f2["active_refs"], ["claim_receipt:claim-1"])

        await release_internal_file_reference(self.mock_db, "org-a", p1, ref_kind="claim_receipt", ref_id="claim-2")
        self.assertEqual((await self.mock_db.files.find_one({"id": "f-1"}))["active_refs"], [])

        # LC-1 end-to-end: Failed DB insert in server.create_claim rolls back the file claim!
        import server as srv
        emp_a = {"id": "u1", "org_id": "org-a", "role": "employee", "name": "Emp 1"}
        orig_insert_one = type(self.mock_db.claims).insert_one

        async def _fail_claims_insert(col_self, *args, **kwargs):
            if getattr(col_self, "name", "") == "claims":
                raise RuntimeError("Simulated DB write failure")
            return await orig_insert_one(col_self, *args, **kwargs)

        with patch.object(srv, "db", self.mock_db), \
             patch.object(type(self.mock_db.claims), "insert_one", _fail_claims_insert):
            with self.assertRaises(RuntimeError):
                await srv.create_claim(
                    srv.ClaimIn(category="Travel", amount=100, description="Taxi", date="2026-12-20", receipt_path=p1),
                    user=emp_a,
                )
        self.assertEqual((await self.mock_db.files.find_one({"id": "f-1"}))["active_refs"], [])

    async def test_24_lc4_previously_unprotected_endpoints_block_quarantined_and_claim_valid(self):
        import server as srv
        from routers import super_admin as sa, stage3_institutional as s3i, smart_attendance as sma, role_dashboards as rd

        p_ok = "org-a/receipts/u1/valid_ep.jpg"
        p_quar = "org-a/receipts/u1/quar_ep.jpg"
        await self.mock_db.files.insert_many([
            {"id": "f-v", "org_id": "org-a", "owner_id": "u1", "storage_path": p_ok, "is_deleted": False, "active_refs": []},
            {"id": "f-q", "org_id": "org-a", "owner_id": "u1", "storage_path": p_quar, "is_deleted": True, "purge_state": "quarantined"},
        ])
        admin_a = {"id": "u1", "org_id": "org-a", "role": "hr_admin", "name": "HR A", "email": "hr@org-a.test", "department": "CSE"}

        with patch.object(srv, "db", self.mock_db):
            with self.assertRaises(HTTPException) as c1:
                await srv.post_announcement(srv.AnnouncementIn(title="Notice Title", body="Notice body text", attachment_url=p_quar), user=admin_a)
            self.assertEqual(c1.exception.status_code, 409)
            ann = await srv.post_announcement(srv.AnnouncementIn(title="Notice Title", body="Notice body text", attachment_url=p_ok), user=admin_a)
            self.assertIn(f"announcement_attachment:{ann['id']}", (await self.mock_db.files.find_one({"id": "f-v"}))["active_refs"])

        with patch.object(sa, "db", self.mock_db):
            with self.assertRaises(HTTPException) as c2:
                await sa.create_support_ticket(sa.SupportTicketIn(subject="Support Subject", message="Support details message", attachment_url=p_quar), user=admin_a)
            self.assertEqual(c2.exception.status_code, 409)
            tkt = await sa.create_support_ticket(sa.SupportTicketIn(subject="Support Subject", message="Support details message", attachment_url=p_ok), user=admin_a)
            self.assertIn(f"support_attachment:{tkt['id']}", (await self.mock_db.files.find_one({"id": "f-v"}))["active_refs"])

        with patch.object(s3i, "db", self.mock_db):
            with self.assertRaises(HTTPException) as c3:
                await s3i.create_extended_request(
                    s3i.ExtendedRequestIn(request_type="on_duty", target_date="2026-12-25", reason="Seminar", details={"attachment_url": p_quar}),
                    user=admin_a,
                )
            self.assertEqual(c3.exception.status_code, 409)
            req = await s3i.create_extended_request(
                s3i.ExtendedRequestIn(request_type="on_duty", target_date="2026-12-25", reason="Seminar", details={"attachment_url": p_ok}),
                user=admin_a,
            )
            self.assertIn(f"extended_request_attachment:{req['id']}", (await self.mock_db.files.find_one({"id": "f-v"}))["active_refs"])

        with patch.object(rd, "db", self.mock_db):
            with self.assertRaises(HTTPException) as c4:
                await rd.post_dept_announcement(rd.DeptAnnouncementIn(title="Dept", body="Info", attachment_url=p_quar), user=admin_a)
            self.assertEqual(c4.exception.status_code, 409)
            dann = await rd.post_dept_announcement(rd.DeptAnnouncementIn(title="Dept", body="Info", attachment_url=p_ok), user=admin_a)
            self.assertIn(f"announcement_attachment:{dann['id']}", (await self.mock_db.files.find_one({"id": "f-v"}))["active_refs"])

        with patch.object(sma, "db", self.mock_db):
            with self.assertRaises(HTTPException) as c5:
                await sma.sync_offline_attendance(
                    sma.OfflineSyncBatchIn(records=[sma.OfflineAttendanceItemIn(request_id="req-q1", action="in", device_timestamp="2026-12-24T09:00:00Z", evidence_url=p_quar)]),
                    user=admin_a,
                )
            self.assertEqual(c5.exception.status_code, 409)
            off = await sma.sync_offline_attendance(
                sma.OfflineSyncBatchIn(records=[sma.OfflineAttendanceItemIn(request_id="req-ok1", action="in", device_timestamp="2026-12-24T09:00:00Z", evidence_url=p_ok)]),
                user=admin_a,
            )
            self.assertEqual(off["synced"], 1)
            off_doc = await self.mock_db.offline_attendance.find_one({"request_id": "req-ok1"})
            self.assertIn(f"attendance_selfie:{off_doc['id']}", (await self.mock_db.files.find_one({"id": "f-v"}))["active_refs"])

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


@unittest.skipUnless(
    os.environ.get("TEST_REAL_MONGO_URL", "").strip(),
    "Real local MongoDB unavailable (set TEST_REAL_MONGO_URL=mongodb://127.0.0.1:27017 to run).",
)
class Stage5C2C2RealMongoConcurrencyTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        from motor.motor_asyncio import AsyncIOMotorClient

        url = os.environ["TEST_REAL_MONGO_URL"].strip()
        if "mongodb+srv://" in url.lower() or "mongodb.net" in url.lower():
            raise RuntimeError("REFUSED: Real MongoDB test must target local 127.0.0.1/localhost only")
        self.client = AsyncIOMotorClient(url, serverSelectionTimeoutMS=3000)
        self.db_name = "clockin_stage5c2c2_real_mongo_test"
        await self.client.drop_database(self.db_name)
        self.db = self.client[self.db_name]
        self._p = patch.object(pm, "db", self.db)
        self._p_core = patch.object(core, "db", self.db)
        self._p.start()
        self._p_core.start()

    async def asyncTearDown(self):
        self._p_core.stop()
        self._p.stop()
        await self.client.drop_database(self.db_name)
        self.client.close()

    async def test_20_real_mongo_simultaneous_first_insert_purge_lease_mutually_exclusive(self):
        import asyncio

        async def try_acq(i: int) -> str:
            try:
                await pm._acquire_purge_lease("org-real", f"worker-{i}", ttl_seconds=60)
                return "acquired"
            except HTTPException as exc:
                return f"http_{exc.status_code}"

        outcomes = await asyncio.gather(*(try_acq(i) for i in range(8)))
        self.assertEqual(outcomes.count("acquired"), 1)
        self.assertEqual(outcomes.count("http_409"), 7)

    async def test_25_real_mongo_cr1_crash_before_after_delete_and_uncertain_recovery(self):
        now_t = datetime(2026, 12, 24, 2, 0, 0, tzinfo=timezone.utc)
        exp_date = (now_t.date() - timedelta(days=120)).isoformat()
        past_exp = (now_t - timedelta(minutes=10)).isoformat()
        hr_real = {"id": "hr-real", "org_id": "org-real", "role": "hr_admin", "name": "HR Real"}
        await self.db.organisations.insert_one({
            "id": "org-real", "name": "Org Real",
            "privacy_policy": {"photo_retention_days": 90, "location_retention_days": 180},
        })

        p_before = "org-real/selfies/u1/crash_before.jpg"
        p_after = "org-real/selfies/u1/crash_after.jpg"
        p_unc = "org-real/selfies/u1/uncertain.jpg"
        await self.db.files.insert_many([
            {
                "id": "rf-before", "org_id": "org-real", "owner_id": "u1", "storage_path": p_before,
                "content_type": "image/jpeg", "purpose": "attendance_selfie", "ref_kinds": ["attendance_selfie"],
                "is_deleted": True, "purge_state": "quarantined",
                "purge_quarantine_token": "dead-1", "purge_quarantine_expires_at": past_exp,
            },
            {
                "id": "rf-after", "org_id": "org-real", "owner_id": "u1", "storage_path": p_after,
                "content_type": "image/jpeg", "purpose": "attendance_selfie", "ref_kinds": ["attendance_selfie"],
                "is_deleted": True, "purge_state": "delete_attempted",
                "purge_quarantine_token": "dead-2", "purge_quarantine_expires_at": past_exp,
            },
            {
                "id": "rf-unc", "org_id": "org-real", "owner_id": "u1", "storage_path": p_unc,
                "content_type": "image/jpeg", "purpose": "attendance_selfie", "ref_kinds": ["attendance_selfie"],
                "is_deleted": True, "purge_state": "uncertain_r2_state",
                "purge_quarantine_token": "dead-3", "purge_quarantine_expires_at": past_exp,
            },
        ])
        await self.db.attendance.insert_many([
            {"id": "ra-before", "org_id": "org-real", "user_id": "u1", "date": exp_date, "selfie_path": p_before, "sessions": []},
            {"id": "ra-after", "org_id": "org-real", "user_id": "u1", "date": exp_date, "selfie_path": p_after, "sessions": []},
            {"id": "ra-unc", "org_id": "org-real", "user_id": "u1", "date": exp_date, "selfie_path": p_unc, "sessions": []},
        ])
        store = _FakeStorage(objects={p_before}, exists_fail_keys={p_unc})
        with patch.object(pm, "get_storage", return_value=store), patch.object(pm, "now_utc", return_value=now_t):
            res = await pm.purge_expired_location_and_photos(dry_run=False, user=hr_real)

        self.assertEqual(res["stale_quarantines_recovered"], 2)
        self.assertEqual((await self.db.files.find_one({"id": "rf-before"}))["purge_state"], "deleted_confirmed")
        self.assertEqual((await self.db.files.find_one({"id": "rf-after"}))["purge_state"], "deleted_confirmed")
        f_unc = await self.db.files.find_one({"id": "rf-unc"})
        self.assertEqual(f_unc["purge_state"], "uncertain_r2_state")
        self.assertTrue(f_unc["is_deleted"])
        self.assertIsNone((await self.db.attendance.find_one({"id": "ra-before"}))["selfie_path"])
        self.assertIsNone((await self.db.attendance.find_one({"id": "ra-after"}))["selfie_path"])
        self.assertEqual((await self.db.attendance.find_one({"id": "ra-unc"}))["selfie_path"], p_unc)

    async def test_26_real_mongo_concurrent_claim_vs_quarantine_and_idempotent_retry(self):
        import asyncio
        from storage import claim_internal_file_reference, release_internal_file_reference

        now_t = datetime(2026, 12, 24, 2, 0, 0, tzinfo=timezone.utc)
        exp_date = (now_t.date() - timedelta(days=120)).isoformat()
        hr_real = {"id": "hr-real", "org_id": "org-real", "role": "hr_admin", "name": "HR Real"}
        await self.db.organisations.insert_one({
            "id": "org-real", "name": "Org Real",
            "privacy_policy": {"photo_retention_days": 90, "location_retention_days": 180},
        })
        p_race = "org-real/selfies/u1/race.jpg"
        await self.db.files.insert_one({
            "id": "rf-race", "org_id": "org-real", "owner_id": "u1", "storage_path": p_race,
            "content_type": "image/jpeg", "purpose": "attendance_selfie", "ref_kinds": ["attendance_selfie"],
            "is_deleted": False, "active_refs": [],
        })
        await self.db.attendance.insert_one({
            "id": "ra-race", "org_id": "org-real", "user_id": "u1", "date": exp_date,
            "selfie_path": p_race, "sessions": [],
        })
        store = _FakeStorage(objects={p_race})

        async def claim_worker(i: int):
            try:
                await claim_internal_file_reference(
                    self.db, "org-real", f"https://clockin-api-sg.onrender.com/api/files/{p_race}",
                    ref_kind="claim_receipt", ref_id=f"c-{i % 2}",
                )
                return "claimed"
            except HTTPException as exc:
                return f"http_{exc.status_code}"

        async def purge_worker():
            with patch.object(pm, "get_storage", return_value=store), patch.object(pm, "now_utc", return_value=now_t):
                return await pm.purge_expired_location_and_photos(dry_run=False, user=hr_real)

        res = await asyncio.gather(purge_worker(), *(claim_worker(i) for i in range(6)))
        p_res = res[0]
        c_res = res[1:]
        doc = await self.db.files.find_one({"id": "rf-race"})
        # Mutual exclusion invariant: NEVER both physically deleted AND claimed!
        if p_res["r2_deleted"] == 1:
            self.assertEqual(doc["purge_state"], "deleted_confirmed")
            self.assertEqual(c_res.count("claimed"), 0)
            self.assertNotIn(p_race, store.objects)
        else:
            self.assertIn(p_race, store.objects)
            self.assertGreaterEqual(c_res.count("claimed"), 1)
            self.assertLessEqual(len(doc["active_refs"]), 2)
            for rid in ("c-0", "c-1"):
                await release_internal_file_reference(self.db, "org-real", p_race, ref_kind="claim_receipt", ref_id=rid)
            self.assertEqual((await self.db.files.find_one({"id": "rf-race"}))["active_refs"], [])

    async def test_27_real_mongo_legacy_file_compatibility_and_expired_selfie_purge(self):
        now_t = datetime(2026, 12, 24, 2, 0, 0, tzinfo=timezone.utc)
        exp_date = (now_t.date() - timedelta(days=120)).isoformat()
        hr_real = {"id": "hr-real", "org_id": "org-real", "role": "hr_admin", "name": "HR Real"}
        await self.db.organisations.insert_one({
            "id": "org-real", "name": "Org Real",
            "privacy_policy": {"photo_retention_days": 90, "location_retention_days": 180},
        })
        p_leg = "org-real/selfies/u1/legacy_selfie.jpg"
        await self.db.files.insert_one({
            "id": "rf-leg", "org_id": "org-real", "owner_id": "u1", "storage_path": p_leg,
            "content_type": "image/jpeg", "is_deleted": False,
        })
        await self.db.attendance.insert_one({
            "id": "ra-leg", "org_id": "org-real", "user_id": "u1", "date": exp_date,
            "selfie_path": p_leg, "sessions": [],
        })
        store = _FakeStorage(objects={p_leg})
        with patch.object(pm, "get_storage", return_value=store), patch.object(pm, "now_utc", return_value=now_t):
            res = await pm.purge_expired_location_and_photos(dry_run=False, user=hr_real)
        self.assertEqual(res["r2_deleted"], 1)
        self.assertEqual(res["photos_purged"], 1)
        self.assertNotIn(p_leg, store.objects)
        f_leg = await self.db.files.find_one({"id": "rf-leg"})
        self.assertEqual(f_leg["purge_state"], "deleted_confirmed")
        self.assertTrue(f_leg["r2_deleted_confirmed"])


if __name__ == "__main__":
    unittest.main()
