"""
Stage 4C.3D.3 Step 2 — Comprehensive 18-Scenario Isolated Test Suite for
Hourly Incremental Attendance Journal Reliability & Recovery.

Uses disposable synthetic MongoDB databases (dropped in tearDown/finally) and
isolated temporary directories — never writes to production databases or R2.
Compares recovered records against source records by full field content, not just counts.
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
from unittest.mock import MagicMock, patch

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
import restore_db
from utils.backup_monitoring import (
    compute_next_hourly_journal_utc,
    evaluate_backup_health,
)


class Stage4C3D3IncrementalJournalTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.mongo_url = os.environ.get("MONGO_URL")
        if not cls.mongo_url:
            raise unittest.SkipTest("MONGO_URL required for isolated synthetic MongoDB tests")
        cls.src_db = "ClockIn_Stage4C3D3_Synth_Src"
        cls.dst_db = "ClockIn_Stage4C3D3_Synth_Dst"
        cls.test_key = Fernet.generate_key().decode("utf-8")
        cls.client = MongoClient(cls.mongo_url)

    @classmethod
    def tearDownClass(cls) -> None:
        if hasattr(cls, "client"):
            cls.client.drop_database(cls.src_db)
            cls.client.drop_database(cls.dst_db)
            cls.client.close()

    def setUp(self) -> None:
        self.client.drop_database(self.src_db)
        self.client.drop_database(self.dst_db)
        self.src = self.client[self.src_db]
        self.dst = self.client[self.dst_db]
        self._env_patch = patch.dict(os.environ, {"BACKUP_ENCRYPTION_KEY": self.test_key}, clear=False)
        self._env_patch.start()

    def tearDown(self) -> None:
        self._env_patch.stop()

    # 1 & 2. Regularization export & recovery (pending, approved, rejected, cancelled) — content comparison
    def test_01_and_02_regularization_all_statuses_export_and_content_recovery(self) -> None:
        regs = [
            {"id": "reg-pending", "org_id": "org-a", "user_id": "u1", "date": "2026-12-22", "status": "pending", "reason": "Biometric glitch", "created_at": "2026-12-22T10:05:00+00:00"},
            {"id": "reg-approved", "org_id": "org-a", "user_id": "u2", "date": "2026-12-21", "status": "approved", "reason": "Field visit", "created_at": "2026-12-21T09:00:00+00:00", "reviewed_at": "2026-12-22T10:12:00+00:00", "approved_at": "2026-12-22T10:12:00+00:00"},
            {"id": "reg-rejected", "org_id": "org-a", "user_id": "u3", "date": "2026-12-21", "status": "rejected", "reason": "Late submission", "created_at": "2026-12-21T09:00:00+00:00", "rejected_at": "2026-12-22T10:20:00+00:00"},
            {"id": "reg-cancelled", "org_id": "org-a", "user_id": "u4", "date": "2026-12-22", "status": "cancelled", "reason": "Duplicate", "created_at": "2026-12-22T09:00:00+00:00", "cancelled_at": "2026-12-22T10:30:00+00:00"},
        ]
        self.src.regularizations.insert_many([dict(r) for r in regs])

        with tempfile.TemporaryDirectory() as td:
            exp = ej.export_journal(self.mongo_url, self.src_db, "2026-12-22T10:00:00+00:00", Path(td), until_iso="2026-12-22T11:00:00+00:00")
            self.assertEqual(exp["counts"]["regularizations"], 4)
            rep = ej.replay_journal(self.mongo_url, self.dst_db, Path(exp["journal_path"]), Path(exp["manifest_path"]))
            self.assertEqual(rep["applied"]["regularizations_upserted"], 4)

            for expected in regs:
                actual = self.dst.regularizations.find_one({"id": expected["id"], "org_id": "org-a"}, {"_id": 0})
                self.assertEqual(actual, expected)

    # 3 & 4. Approved attendance corrections & missed checkout recovery
    def test_03_and_04_attendance_corrections_and_missed_checkout_recovery(self) -> None:
        corrected = {
            "id": "att-corr-1", "org_id": "org-a", "user_id": "u1", "date": "2026-12-22",
            "status": "present", "hours": 8.0, "regularized": True,
            "punch_in": "2026-12-22T03:30:00+00:00",
            "regularized_at": "2026-12-22T11:10:00+00:00",
            "correction_note": "Approved by HOD",
        }
        missed_flagged = {
            "id": "att-mc-1", "org_id": "org-a", "user_id": "u2", "date": "2026-12-22",
            "status": "missed_checkout", "punch_in": "2026-12-22T03:30:00+00:00",
            "missed_checkout_flagged_at": "2026-12-22T11:25:00+00:00",
        }
        auto_closed = {
            "id": "att-mc-2", "org_id": "org-a", "user_id": "u3", "date": "2026-12-22",
            "status": "present", "punch_in": "2026-12-22T03:30:00+00:00",
            "closed_at": "2026-12-22T11:40:00+00:00", "auto_closed": True,
        }
        self.src.attendance.insert_many([dict(corrected), dict(missed_flagged), dict(auto_closed)])

        with tempfile.TemporaryDirectory() as td:
            exp = ej.export_journal(self.mongo_url, self.src_db, "2026-12-22T11:00:00+00:00", Path(td), until_iso="2026-12-22T12:00:00+00:00")
            self.assertEqual(exp["counts"]["attendance"], 3)
            ej.replay_journal(self.mongo_url, self.dst_db, Path(exp["journal_path"]), Path(exp["manifest_path"]))
            for expected in (corrected, missed_flagged, auto_closed):
                actual = self.dst.attendance.find_one({"id": expected["id"], "org_id": "org-a"}, {"_id": 0})
                self.assertEqual(actual, expected)

    # 5 & 6. Attendance deletion tombstones + deleted-then-recreated protection
    def test_05_and_06_deletion_tombstones_and_recreated_record_protection(self) -> None:
        # Seed dst with two existing attendance rows
        self.dst.attendance.insert_many([
            {"id": "att-del-1", "org_id": "org-a", "user_id": "u1", "status": "on_duty", "updated_at": "2026-12-22T09:00:00+00:00"},
            {"id": "att-recreated", "org_id": "org-a", "user_id": "u2", "status": "present", "updated_at": "2026-12-22T10:30:00+00:00"},
        ])
        # Source has tombstones: att-del-1 deleted at 10:15 (newer than 09:00 -> delete),
        # att-recreated deleted at 10:05 (older than 10:30 recreated -> MUST NOT delete!)
        self.src.deletion_tombstones.insert_many([
            {"id": "tomb-1", "collection": "attendance", "entity_id": "att-del-1", "org_id": "org-a", "deleted_at": "2026-12-22T10:15:00+00:00"},
            {"id": "tomb-2", "collection": "attendance", "entity_id": "att-recreated", "org_id": "org-a", "deleted_at": "2026-12-22T10:05:00+00:00"},
        ])
        # Also test that an older upsert of att-del-1 in the same or later replay CANNOT resurrect it
        self.src.attendance.insert_one({"id": "att-del-1", "org_id": "org-a", "user_id": "u1", "status": "on_duty", "updated_at": "2026-12-22T10:10:00+00:00"})

        with tempfile.TemporaryDirectory() as td:
            exp = ej.export_journal(self.mongo_url, self.src_db, "2026-12-22T10:00:00+00:00", Path(td), until_iso="2026-12-22T11:00:00+00:00")
            rep = ej.replay_journal(self.mongo_url, self.dst_db, Path(exp["journal_path"]), Path(exp["manifest_path"]))
            self.assertIsNone(self.dst.attendance.find_one({"id": "att-del-1", "org_id": "org-a"}))
            self.assertIsNotNone(self.dst.attendance.find_one({"id": "att-recreated", "org_id": "org-a"}))
            self.assertEqual(rep["applied"]["deletions_applied"], 1)
            self.assertEqual(rep["applied"]["deletions_skipped_recreated"], 1)

    # 7 & 8. Duplicate journal replay & multi-organisation isolation
    def test_07_and_08_duplicate_replay_and_multi_org_isolation(self) -> None:
        org_a_att = {"id": "att-shared-id", "org_id": "org-a", "user_id": "ua1", "status": "present", "updated_at": "2026-12-22T10:10:00+00:00"}
        org_b_att = {"id": "att-shared-id", "org_id": "org-b", "user_id": "ub1", "status": "half_day", "updated_at": "2026-12-22T10:12:00+00:00"}
        self.src.attendance.insert_many([dict(org_a_att), dict(org_b_att)])
        # Tombstone ONLY for org-a's record must NOT touch org-b's record with same ID
        self.dst.attendance.insert_one(dict(org_b_att))

        with tempfile.TemporaryDirectory() as td:
            exp = ej.export_journal(self.mongo_url, self.src_db, "2026-12-22T10:00:00+00:00", Path(td), until_iso="2026-12-22T11:00:00+00:00")
            # Replay twice (duplicate replay)
            ej.replay_journal(self.mongo_url, self.dst_db, Path(exp["journal_path"]), Path(exp["manifest_path"]))
            ej.replay_journal(self.mongo_url, self.dst_db, Path(exp["journal_path"]), Path(exp["manifest_path"]))
            self.assertEqual(self.dst.attendance.count_documents({"org_id": "org-a"}), 1)
            self.assertEqual(self.dst.attendance.count_documents({"org_id": "org-b"}), 1)
            self.assertEqual(self.dst.attendance.find_one({"id": "att-shared-id", "org_id": "org-a"}, {"_id": 0}), org_a_att)
            self.assertEqual(self.dst.attendance.find_one({"id": "att-shared-id", "org_id": "org-b"}, {"_id": 0}), org_b_att)

    # 9, 10, 11. Empty export, interrupted upload, corrupted checkpoint
    def test_09_10_11_empty_export_interrupted_upload_and_corrupt_checkpoint(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            cp = ej.LocalCheckpointStore(Path(td) / "_checkpoint.json")
            # 9. Empty export succeeds & advances checkpoint
            r1 = ej.run_checkpointed_export(
                mongo_url=self.mongo_url, db_name=self.src_db, output_dir=Path(td),
                checkpoint_store=cp, explicit_since="2026-12-22T10:00:00+00:00", until_iso="2026-12-22T11:00:00+00:00",
            )
            self.assertEqual(r1["counts"]["attendance"], 0)
            self.assertEqual(r1["checkpoint_advanced_to"], "2026-12-22T11:00:00+00:00")

            # 10. Interrupted upload must NEVER advance checkpoint
            def _fail_upload(jp, mp):
                raise ConnectionError("Simulated R2 network drop")

            with self.assertRaises(ConnectionError):
                ej.run_checkpointed_export(
                    mongo_url=self.mongo_url, db_name=self.src_db, output_dir=Path(td),
                    checkpoint_store=cp, upload_fn=_fail_upload, until_iso="2026-12-22T12:00:00+00:00",
                )
            loaded_cp, st = cp.load()
            self.assertEqual(st, "ok")
            self.assertEqual(loaded_cp["last_verified_until"], "2026-12-22T11:00:00+00:00")

            # 11. Corrupted checkpoint triggers safe 24h fallback + alert
            (Path(td) / "_checkpoint.json").write_text('{"last_verified_until":"2026-12-22T11:00:00+00:00","checkpoint_sha256":"bad"}', encoding="utf-8")
            alerts: list[str] = []
            r_fb = ej.run_checkpointed_export(
                mongo_url=self.mongo_url, db_name=self.src_db, output_dir=Path(td),
                checkpoint_store=cp, until_iso="2026-12-22T13:00:00+00:00",
                alert_fn=lambda subj, body: alerts.append(subj),
            )
            self.assertTrue(r_fb["fallback_triggered"])
            self.assertEqual(len(alerts), 1)

    # 12 & 13. Late-arriving records (5-min overlap) & concurrent modifications during export
    def test_12_and_13_late_arriving_and_concurrent_modifications(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            cp = ej.LocalCheckpointStore(Path(td) / "_checkpoint.json")
            # Run 1 at 11:00
            ej.run_checkpointed_export(
                mongo_url=self.mongo_url, db_name=self.src_db, output_dir=Path(td),
                checkpoint_store=cp, explicit_since="2026-12-22T10:00:00+00:00", until_iso="2026-12-22T11:00:00+00:00",
            )
            # Late-arriving record stamped 10:57 (within 5-min overlap before 11:00) + concurrent mod at 11:01
            late_rec = {"id": "att-late-1", "org_id": "org-a", "user_id": "u1", "punch_in": "2026-12-22T10:57:00+00:00", "status": "present"}
            conc_rec = {"id": "att-conc-1", "org_id": "org-a", "user_id": "u2", "punch_in": "2026-12-22T11:01:00+00:00", "status": "present"}
            self.src.attendance.insert_many([dict(late_rec), dict(conc_rec)])

            r2 = ej.run_checkpointed_export(
                mongo_url=self.mongo_url, db_name=self.src_db, output_dir=Path(td),
                checkpoint_store=cp, until_iso="2026-12-22T12:00:00+00:00", overlap_minutes=5,
            )
            self.assertEqual(r2["counts"]["attendance"], 2)
            ej.replay_journal(self.mongo_url, self.dst_db, Path(r2["journal_path"]), Path(r2["manifest_path"]))
            self.assertEqual(self.dst.attendance.find_one({"id": "att-late-1"}, {"_id": 0}), late_rec)
            self.assertEqual(self.dst.attendance.find_one({"id": "att-conc-1"}, {"_id": 0}), conc_rec)

    # 14. Failed monitoring publication preserves independent journal export success & JSON diagnostic fields
    def test_14_failed_monitoring_publication_independent_of_export(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            buf = io.StringIO()
            env_bad_mon = {
                "BACKUP_MONGO_URL": self.mongo_url,
                "DB_NAME": self.src_db,
                "BACKUP_ENCRYPTION_KEY": self.test_key,
                "BACKUP_MONITOR_LOCAL_DIR": "",
                "BACKUP_MONITOR_S3_BUCKET": "clockin-backup-status",
                "BACKUP_MONITOR_S3_ENDPOINT_URL": "https://acct.r2.cloudflarestorage.com/clockin-backup-status",
                "BACKUP_MONITOR_S3_ACCESS_KEY_ID": "ak",
                "BACKUP_MONITOR_S3_SECRET_ACCESS_KEY": "sk",
            }
            with (
                patch.dict(os.environ, env_bad_mon, clear=False),
                patch("sys.argv", ["export_incremental_journal.py", "--export", "--db-name", self.src_db, "--output-dir", td]),
                redirect_stdout(buf),
            ):
                ej.main()
            out = json.loads(buf.getvalue())
            self.assertTrue(out["verified_locally"])
            self.assertFalse(out["monitoring_configured"])
            self.assertFalse(out["monitoring_status_published"])
            self.assertEqual(out["monitoring_error_code"], "EndpointContainsBucketPath")

    # 15 & 16. Daily backup + hourly journal full recovery & out-of-order replay protection
    def test_15_and_16_daily_plus_hourly_recovery_and_out_of_order_replay(self) -> None:
        # Step A: Baseline daily backup at 02:00 AM
        base_att = {"id": "att-1", "org_id": "org-a", "user_id": "u1", "status": "present", "punch_in": "2026-12-22T01:30:00+00:00", "updated_at": "2026-12-22T01:30:00+00:00"}
        self.src.attendance.insert_one(dict(base_att))

        with tempfile.TemporaryDirectory() as td:
            daily_meta = backup_db.run_backup(self.mongo_url, self.src_db, Path(td) / "daily", key_str=self.test_key, upload_r2=False, record_meta=False)

            # Step B: Hour 1 update (v1) + new regularization
            v1_att = {**base_att, "punch_out": "2026-12-22T03:15:00+00:00", "updated_at": "2026-12-22T03:15:00+00:00", "hours": 1.75}
            self.src.attendance.replace_one({"id": "att-1"}, dict(v1_att))
            j1 = ej.export_journal(self.mongo_url, self.src_db, "2026-12-22T02:00:00+00:00", Path(td) / "j", until_iso="2026-12-22T03:30:00+00:00")

            # Step C: Hour 2 correction (v2 — newer!)
            v2_att = {**v1_att, "hours": 8.0, "regularized": True, "regularized_at": "2026-12-22T04:10:00+00:00", "updated_at": "2026-12-22T04:10:00+00:00"}
            self.src.attendance.replace_one({"id": "att-1"}, dict(v2_att))
            j2 = ej.export_journal(self.mongo_url, self.src_db, "2026-12-22T03:25:00+00:00", Path(td) / "j", until_iso="2026-12-22T04:30:00+00:00")

            # Wipe source DB completely to prove zero reliance on source DB
            self.client.drop_database(self.src_db)

            # Restore daily backup into isolated dst DB
            restore_db.run_restore(self.mongo_url, Path(daily_meta["enc_path"]), self.dst_db, key_str=self.test_key)
            # Replay OUT OF ORDER: j2 FIRST, then older j1!
            ej.replay_journal(self.mongo_url, self.dst_db, Path(j2["journal_path"]), Path(j2["manifest_path"]))
            rep_old = ej.replay_journal(self.mongo_url, self.dst_db, Path(j1["journal_path"]), Path(j1["manifest_path"]))
            self.assertEqual(rep_old["applied"]["attendance_skipped_stale"], 1)

            # Recovered record MUST match v2 (newer) byte-for-byte!
            recovered = self.dst.attendance.find_one({"id": "att-1"}, {"_id": 0})
            self.assertEqual(recovered, v2_att)

    # 17. Missing journal detection (validate_journal_chain)
    def test_17_missing_journal_chain_gap_detection(self) -> None:
        contiguous = [
            {"journal_filename": "j1.enc", "since": "2026-12-22T10:00:00+00:00", "until": "2026-12-22T11:00:00+00:00"},
            {"journal_filename": "j2.enc", "since": "2026-12-22T10:55:00+00:00", "until": "2026-12-22T12:00:00+00:00"},
        ]
        res_ok = ej.validate_journal_chain(contiguous)
        self.assertTrue(res_ok["valid"])
        self.assertEqual(len(res_ok["missing_journal_gaps"]), 0)

        gapped = [
            {"journal_filename": "j1.enc", "since": "2026-12-22T10:00:00+00:00", "until": "2026-12-22T11:00:00+00:00"},
            {"journal_filename": "j3.enc", "since": "2026-12-22T12:55:00+00:00", "until": "2026-12-22T14:00:00+00:00"},
        ]
        res_gap = ej.validate_journal_chain(gapped)
        self.assertFalse(res_gap["valid"])
        self.assertEqual(len(res_gap["missing_journal_gaps"]), 1)
        self.assertEqual(res_gap["missing_journal_gaps"][0]["gap_seconds"], 6900)

    # 18. IST schedule calculations & no fake schedule when Not configured
    def test_18_ist_hourly_schedule_and_not_configured_suppression(self) -> None:
        # 15:10 UTC = 20:40 IST -> next run at 15:15 UTC = 20:45 IST
        ref1 = datetime(2026, 12, 22, 15, 10, 0, tzinfo=timezone.utc)
        nxt1 = compute_next_hourly_journal_utc(ref1)
        self.assertEqual(nxt1, "2026-12-22T15:15:00+00:00")

        # 15:20 UTC = 20:50 IST -> next run at 16:15 UTC = 21:45 IST
        ref2 = datetime(2026, 12, 22, 15, 20, 0, tzinfo=timezone.utc)
        nxt2 = compute_next_hourly_journal_utc(ref2)
        self.assertEqual(nxt2, "2026-12-22T16:15:00+00:00")

        # When journal is NOT configured, next_scheduled_backup MUST remain None
        unconf = evaluate_backup_health(None, "missing", now=ref1, warn_hours=2.0, crit_hours=6.0, include_next_schedule=True, schedule_mode="hourly")
        self.assertEqual(unconf["status"], "Not configured")
        self.assertIsNone(unconf["next_scheduled_backup"])

        # When journal IS configured & healthy (with explicit integrity + continuity evidence), next_scheduled_backup MUST be populated
        ok_doc = {
            "last_attempt": {"at": "2026-12-22T14:15:00+00:00", "status": "ok"},
            "last_successful_backup": {"at": "2026-12-22T14:15:00+00:00", "encrypted": True, "uploaded_to_r2": True, "verified_in_r2": True, "continuity_verified": True, "total_documents": 12},
        }
        conf = evaluate_backup_health(ok_doc, "ok", now=ref1, warn_hours=2.0, crit_hours=6.0, include_next_schedule=True, schedule_mode="hourly")
        self.assertEqual(conf["status"], "Healthy")
        self.assertEqual(conf["next_scheduled_backup"], "2026-12-22T15:15:00+00:00")

    # 19. Step 2B: Atomic deletion crash-before, crash-after, tombstone failure, and DB interruption
    def test_19_atomic_deletion_crash_before_and_after_and_failure_safety(self) -> None:
        import asyncio
        from motor.motor_asyncio import AsyncIOMotorClient
        from routers.stage3d_education import safe_delete_on_duty_placeholders

        # Case A: Crash BEFORE deletion -> pending tombstone exists, live attendance row STILL exists
        self.src.attendance.insert_one({"id": "att-crash-before", "org_id": "org-a", "on_duty_id": "od1", "on_duty_auto_created": True, "punch_in": None, "updated_at": "2026-12-22T09:00:00+00:00"})
        self.src.deletion_tombstones.insert_one({
            "id": "tomb-cb", "collection": "attendance", "entity_id": "att-crash-before", "org_id": "org-a",
            "deleted_at": "2026-12-22T10:10:00+00:00", "state": "pending",
        })
        # Case B: Crash AFTER deletion before commit -> pending tombstone exists, attendance row is GONE
        self.src.deletion_tombstones.insert_one({
            "id": "tomb-ca", "collection": "attendance", "entity_id": "att-crash-after", "org_id": "org-a",
            "deleted_at": "2026-12-22T10:15:00+00:00", "state": "pending",
        })
        # Case C: Aborted tombstone (concurrent check-in) -> must NEVER be exported
        self.src.deletion_tombstones.insert_one({
            "id": "tomb-ab", "collection": "attendance", "entity_id": "att-aborted", "org_id": "org-a",
            "deleted_at": "2026-12-22T10:20:00+00:00", "state": "aborted",
        })

        with tempfile.TemporaryDirectory() as td:
            exp = ej.export_journal(self.mongo_url, self.src_db, "2026-12-22T10:00:00+00:00", Path(td), until_iso="2026-12-22T11:00:00+00:00")
            verified = ej.verify_journal_file(Path(exp["journal_path"]), Path(exp["manifest_path"]))
            exported_ids = [t["entity_id"] for t in verified["payload"]["deletions"]]
            self.assertEqual(exported_ids, ["att-crash-after"])

        # Case D: Tombstone insertion failure aborts BEFORE any attendance row is deleted
        async def _test_tombstone_fail():
            fake_db = MagicMock()
            fake_cur = MagicMock()
            async def _to_list(n):
                return [{"id": "att-keep", "org_id": "org-a"}]
            fake_cur.to_list = _to_list
            fake_db.attendance.find.return_value = fake_cur
            async def _fail_tomb(*a, **kw):
                raise ConnectionError("DB interrupted during tombstone write")
            fake_db.deletion_tombstones.update_one = _fail_tomb
            fake_db.attendance.delete_one = MagicMock()
            with self.assertRaises(ConnectionError):
                await safe_delete_on_duty_placeholders(fake_db, "org-a", "od-fail", "hr1", "2026-12-22T10:30:00+00:00")
            self.assertFalse(fake_db.attendance.delete_one.called)

        asyncio.run(_test_tombstone_fail())

    # 20. Step 2B: Concurrent real employee check-in, repeated deletion, and cross-org isolation
    def test_20_concurrent_checkin_repeated_delete_and_cross_org_isolation(self) -> None:
        import asyncio
        from motor.motor_asyncio import AsyncIOMotorClient
        from routers.stage3d_education import safe_delete_on_duty_placeholders

        async def _run():
            mc = AsyncIOMotorClient(self.mongo_url)
            adb = mc[self.src_db]
            try:
                # Seed org-a placeholder, org-a real punch (concurrent check-in), and org-b placeholder with same od_id
                await adb.attendance.insert_many([
                    {"id": "att-ph-a", "org_id": "org-a", "on_duty_id": "od-shared", "on_duty_auto_created": True, "punch_in": None},
                    {"id": "att-real-a", "org_id": "org-a", "on_duty_id": "od-shared", "on_duty_auto_created": True, "punch_in": "2026-12-22T09:05:00+00:00"},
                    {"id": "att-ph-b", "org_id": "org-b", "on_duty_id": "od-shared", "on_duty_auto_created": True, "punch_in": None},
                ])
                res1 = await safe_delete_on_duty_placeholders(adb, "org-a", "od-shared", "hr-a", "2026-12-22T10:00:00+00:00")
                self.assertEqual(res1["deleted_count"], 1)
                # Repeated deletion request is idempotent
                res2 = await safe_delete_on_duty_placeholders(adb, "org-a", "od-shared", "hr-a", "2026-12-22T10:01:00+00:00")
                self.assertEqual(res2["deleted_count"], 0)
                # Verify org-a real punch and org-b placeholder are BOTH intact
                self.assertIsNone(await adb.attendance.find_one({"id": "att-ph-a", "org_id": "org-a"}))
                self.assertIsNotNone(await adb.attendance.find_one({"id": "att-real-a", "org_id": "org-a"}))
                self.assertIsNotNone(await adb.attendance.find_one({"id": "att-ph-b", "org_id": "org-b"}))
                tomb = await adb.deletion_tombstones.find_one({"entity_id": "att-ph-a", "org_id": "org-a"})
                self.assertEqual(tomb["state"], "committed")
            finally:
                mc.close()

        asyncio.run(_run())

    # 21. Step 2B: Same-size remote corruption & interrupted remote verification never advance checkpoint
    def test_21_remote_same_size_corruption_blocks_checkpoint_advancement(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            cp = ej.LocalCheckpointStore(Path(td) / "_checkpoint.json")
            # Initial verified run at 10:00
            ej.run_checkpointed_export(
                mongo_url=self.mongo_url, db_name=self.src_db, output_dir=Path(td),
                checkpoint_store=cp, explicit_since="2026-12-22T09:00:00+00:00", until_iso="2026-12-22T10:00:00+00:00",
            )

            # Simulate R2 storing same-size bit-flipped bytes
            def _corrupt_upload(jp: Path, mp: Path) -> dict:
                man = json.loads(mp.read_text(encoding="utf-8"))
                raw = bytearray(jp.read_bytes())
                raw[-1] ^= 0xFF  # Flip last byte: IDENTICAL size, corrupted content!
                fake_r2 = MagicMock()
                fake_r2.get_bytes.return_value = bytes(raw)
                ej.verify_remote_journal_content(fake_r2, f"journals/{jp.name}", man["enc_sha256"], man["plain_sha256"])
                return {"uploaded_to_r2": True, "remote_content_verified": True}

            with self.assertRaises(RuntimeError) as ctx:
                ej.run_checkpointed_export(
                    mongo_url=self.mongo_url, db_name=self.src_db, output_dir=Path(td),
                    checkpoint_store=cp, upload_fn=_corrupt_upload, until_iso="2026-12-22T11:00:00+00:00",
                )
            self.assertIn("SHA-256 mismatch", str(ctx.exception))
            # Checkpoint MUST remain pinned at 10:00!
            cp_data, st = cp.load()
            self.assertEqual(st, "ok")
            self.assertEqual(cp_data["last_verified_until"], "2026-12-22T10:00:00+00:00")

    # 22. Step 2B: Daily boundary gap, >24h outage, strict_continuity refusal, and equal-timestamp tie-breaker
    def test_22_recovery_continuity_daily_boundary_24h_outage_and_equal_timestamps(self) -> None:
        # Daily backup at 02:00, first journal starts at 04:00 (2h gap) and second starts >24h later
        gapped = [
            {"journal_filename": "j1.enc", "since": "2026-12-22T04:00:00+00:00", "until": "2026-12-22T05:00:00+00:00"},
            {"journal_filename": "j2.enc", "since": "2026-12-23T06:00:00+00:00", "until": "2026-12-23T07:00:00+00:00"},
        ]
        chain = ej.validate_journal_chain(gapped, daily_backup_at="2026-12-22T02:00:00+00:00")
        self.assertFalse(chain["valid"])
        self.assertEqual(len(chain["missing_journal_gaps"]), 2)
        self.assertTrue(chain["exceeds_24h_gap"])

        # Equal modification timestamps: richer/regularized doc wins deterministically
        ts_tie = "2026-12-22T10:30:00+00:00"
        basic = {"id": "att-tie", "org_id": "org-a", "user_id": "u1", "status": "half_day", "updated_at": ts_tie}
        enriched = {"id": "att-tie", "org_id": "org-a", "user_id": "u1", "status": "present", "regularized": True, "punch_out": ts_tie, "updated_at": ts_tie}
        self.dst.attendance.insert_one(dict(basic))
        self.src.attendance.insert_one(dict(enriched))
        with tempfile.TemporaryDirectory() as td:
            exp = ej.export_journal(self.mongo_url, self.src_db, "2026-12-22T10:00:00+00:00", Path(td), until_iso="2026-12-22T11:00:00+00:00")
            ej.replay_journal(self.mongo_url, self.dst_db, Path(exp["journal_path"]), Path(exp["manifest_path"]))
            self.assertEqual(self.dst.attendance.find_one({"id": "att-tie"}, {"_id": 0}), enriched)

            # strict_continuity=True refuses to silently succeed when daily_backup_at has a gap before journal
            with self.assertRaises(RuntimeError):
                ej.replay_journal_chain(
                    self.mongo_url, self.dst_db,
                    [(Path(exp["journal_path"]), Path(exp["manifest_path"]))],
                    daily_backup_at="2026-12-22T02:00:00+00:00",
                    strict_continuity=True,
                )

    # 23. Step 2B: Monitoring never reports Healthy when remote verification or continuity fails
    def test_23_monitoring_never_healthy_on_integrity_or_continuity_failure(self) -> None:
        now = datetime(2026, 12, 22, 15, 20, 0, tzinfo=timezone.utc)
        unverified_doc = {
            "last_attempt": {"at": "2026-12-22T15:15:00+00:00", "status": "ok"},
            "last_successful_backup": {"at": "2026-12-22T15:15:00+00:00", "encrypted": True, "uploaded_to_r2": True, "verified_in_r2": False},
        }
        h1 = evaluate_backup_health(unverified_doc, "ok", now=now, warn_hours=2.0, crit_hours=6.0, schedule_mode="hourly")
        self.assertNotEqual(h1["status"], "Healthy")
        self.assertEqual(h1["severity"], "red")

        gap_doc = {
            "last_attempt": {"at": "2026-12-22T15:15:00+00:00", "status": "ok"},
            "last_successful_backup": {"at": "2026-12-22T15:15:00+00:00", "encrypted": True, "uploaded_to_r2": True, "verified_in_r2": True, "continuity_verified": False},
        }
        h2 = evaluate_backup_health(gap_doc, "ok", now=now, warn_hours=2.0, crit_hours=6.0, schedule_mode="hourly")
        self.assertEqual(h2["status"], "Failed")
        self.assertEqual(h2["severity"], "red")


if __name__ == "__main__":
    unittest.main()
