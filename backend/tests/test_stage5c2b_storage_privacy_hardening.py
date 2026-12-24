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
        p_shared_avatar = "org-a/receipts/u2/shared_avatar.jpg"
        p_shared_claim = "org-a/receipts/u3/receipt.jpg"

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
        p_perm = "org-a/receipts/u1/perm_denied.jpg"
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
            "offline": "org-a/receipts/u1/off.jpg",
            "helpdesk": "org-a/receipts/u1/hd.jpg",
            "hd_comment": "org-a/receipts/u1/hdc.jpg",
            "support": "org-a/receipts/u1/sup.jpg",
            "announce": "org-a/receipts/u1/ann.jpg",
            "ext_req": "org-a/receipts/u1/ext.jpg",
        }
        await self.mock_db.offline_attendance.insert_one({"id": "oa1", "org_id": "org-a", "selfie_url": paths["offline"]})
        await self.mock_db.helpdesk_tickets.insert_one({
            "id": "hd1", "org_id": "org-a", "attachment_url": paths["helpdesk"],
            "comments": [{"attachment_url": paths["hd_comment"]}],
        })
        await self.mock_db.support_tickets.insert_one({"id": "st1", "org_id": "org-a", "attachment_url": paths["support"]})
        await self.mock_db.announcements.insert_one({"id": "an1", "org_id": "org-a", "attachment_url": paths["announce"]})
        await self.mock_db.extended_requests.insert_one({"id": "er1", "org_id": "org-a", "attachment_url": paths["ext_req"]})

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
        await self.mock_db.files.insert_one({"id": "f-race", "org_id": "org-a", "owner_id": "u1", "storage_path": p_race, "content_type": "image/jpeg", "is_deleted": False})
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
        p_orig = "org-a/receipts/u1/orig.jpg"
        p_new = "org-a/receipts/u1/new_concurrent.jpg"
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
