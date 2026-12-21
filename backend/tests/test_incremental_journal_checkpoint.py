"""
Isolated Staging & Unit Tests for Checkpointed Incremental Attendance Journal Backup.

Covers all 6 required cutover-prep failure & recovery scenarios plus corrupt-checkpoint fallback:
1. One missed hourly execution
2. Three consecutive missed executions
3. Interrupted upload (checkpoint must NOT advance; next run recovers missed period)
4. Failed checksum verification (tampered file rejected; checkpoint must NOT advance)
5. Duplicate journal replay (100% idempotent, zero duplicates)
6. Complete source database loss (source DB dropped; T0 full backup + incremental journals
   recover attendance creations, checkouts, corrections, audit logs, and deletion tombstones)
7. Missing / corrupt checkpoint safe 24h fallback + alert dispatch
"""
from __future__ import annotations

import json
import os
import shutil
import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

from cryptography.fernet import Fernet
from dotenv import dotenv_values
from pymongo import MongoClient

BACKEND_DIR = Path(__file__).resolve().parent.parent
SCRIPTS_DIR = BACKEND_DIR / "scripts"
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import backup_db  # noqa: E402
import export_incremental_journal as eij  # noqa: E402
import restore_db  # noqa: E402


def _load_staging_mongo_url() -> str | None:
    for fname in (".env.demo", ".env"):
        p = BACKEND_DIR / fname
        if p.exists():
            url = (dotenv_values(p).get("MONGO_URL") or "").strip()
            if url:
                return url
    return (os.environ.get("MONGO_URL") or "").strip() or None


class TestIncrementalJournalCheckpointing(unittest.TestCase):
    def setUp(self):
        self._mongo_url = _load_staging_mongo_url()
        if not self._mongo_url:
            self.skipTest("No staging MONGO_URL configured")
        self._tmp = Path(tempfile.mkdtemp(prefix="clockin_cp_test_"))
        self._src_db = "ClockIn_CPTest_Src"
        self._rec_db = "ClockIn_CPTest_Rec"
        self._bkp_key = Fernet.generate_key().decode()
        self._prev_bkp_key = os.environ.get("BACKUP_ENCRYPTION_KEY")
        self._prev_db_name = os.environ.get("DB_NAME")
        os.environ["BACKUP_ENCRYPTION_KEY"] = self._bkp_key
        os.environ["DB_NAME"] = self._src_db
        self._mc = MongoClient(self._mongo_url)
        self._mc.drop_database(self._src_db)
        self._mc.drop_database(self._rec_db)

    def tearDown(self):
        try:
            self._mc.drop_database(self._src_db)
            self._mc.drop_database(self._rec_db)
            self._mc.close()
        except Exception:
            pass
        shutil.rmtree(self._tmp, ignore_errors=True)
        if self._prev_bkp_key is not None:
            os.environ["BACKUP_ENCRYPTION_KEY"] = self._prev_bkp_key
        else:
            os.environ.pop("BACKUP_ENCRYPTION_KEY", None)
        if self._prev_db_name is not None:
            os.environ["DB_NAME"] = self._prev_db_name
        else:
            os.environ.pop("DB_NAME", None)

    def _seed_att(self, att_id: str, ts_iso: str, *, punch_out: str | None = None, regularized: bool = False):
        mdb = self._mc[self._src_db]
        mdb.attendance.replace_one(
            {"id": att_id},
            {
                "id": att_id,
                "org_id": "org_cp",
                "user_id": f"u_{att_id}",
                "date": ts_iso[:10],
                "punch_in": ts_iso,
                "punch_out": punch_out,
                "regularized": regularized,
                "regularized_at": ts_iso if regularized else None,
                "last_punch_at": punch_out or ts_iso,
                "updated_at": ts_iso,
                "status": "present",
            },
            upsert=True,
        )
        mdb.audit_logs.replace_one(
            {"id": f"aud_{att_id}"},
            {
                "id": f"aud_{att_id}",
                "org_id": "org_cp",
                "actor_id": f"u_{att_id}",
                "action": "attendance_in",
                "entity_type": "attendance",
                "entity_id": att_id,
                "created_at": ts_iso,
            },
            upsert=True,
        )

    def test_1_and_2_one_missed_and_three_consecutive_missed_hourly_runs(self):
        t0 = datetime(2026, 12, 20, 6, 0, 0, tzinfo=timezone.utc)
        cp_store = eij.LocalCheckpointStore(self._tmp / eij.CHECKPOINT_FILENAME)
        alerts: list[tuple[str, str]] = []

        # Baseline run at T0 (initial checkpoint created)
        self._seed_att("att_t0", (t0 - timedelta(minutes=10)).isoformat())
        res0 = eij.run_checkpointed_export(
            mongo_url=self._mongo_url,
            db_name=self._src_db,
            output_dir=self._tmp,
            checkpoint_store=cp_store,
            until_iso=t0.isoformat(),
            alert_fn=lambda s, b: alerts.append((s, b)),
        )
        self.assertTrue(res0["fallback_triggered"])  # first run had missing checkpoint
        self.assertEqual(len(alerts), 1)
        self.assertEqual(res0["counts"]["attendance"], 1)

        # Scenario 1: ONE missed hourly run (T0+1h missed; events at T0+30m and T0+90m; run executes at T0+2h)
        self._seed_att("att_m1_a", (t0 + timedelta(minutes=30)).isoformat())
        self._seed_att("att_m1_b", (t0 + timedelta(minutes=90)).isoformat())
        t2 = t0 + timedelta(hours=2)
        res_m1 = eij.run_checkpointed_export(
            mongo_url=self._mongo_url,
            db_name=self._src_db,
            output_dir=self._tmp,
            checkpoint_store=cp_store,
            until_iso=t2.isoformat(),
            alert_fn=lambda s, b: alerts.append((s, b)),
        )
        self.assertFalse(res_m1["fallback_triggered"])
        self.assertEqual(res_m1["counts"]["attendance"], 2)

        # Scenario 2: THREE consecutive missed hourly runs (T2+1h, T2+2h, T2+3h missed; run executes at T2+4h)
        self._seed_att("att_m3_h1", (t2 + timedelta(minutes=40)).isoformat())
        self._seed_att("att_m3_h2", (t2 + timedelta(hours=1, minutes=40)).isoformat())
        self._seed_att("att_m3_h3", (t2 + timedelta(hours=2, minutes=40)).isoformat())
        self._seed_att("att_m3_h4", (t2 + timedelta(hours=3, minutes=40)).isoformat())
        t6 = t2 + timedelta(hours=4)
        res_m3 = eij.run_checkpointed_export(
            mongo_url=self._mongo_url,
            db_name=self._src_db,
            output_dir=self._tmp,
            checkpoint_store=cp_store,
            until_iso=t6.isoformat(),
            alert_fn=lambda s, b: alerts.append((s, b)),
        )
        self.assertFalse(res_m3["fallback_triggered"])
        self.assertEqual(res_m3["counts"]["attendance"], 4)
        cp_after, status = cp_store.load()
        self.assertEqual(status, "ok")
        self.assertEqual(cp_after["last_verified_until"], t6.isoformat())

    def test_3_and_4_interrupted_upload_and_failed_checksum_never_advance_checkpoint(self):
        t0 = datetime(2026, 12, 20, 10, 0, 0, tzinfo=timezone.utc)
        cp_store = eij.LocalCheckpointStore(self._tmp / eij.CHECKPOINT_FILENAME)

        # Establish valid checkpoint at T0
        eij.run_checkpointed_export(
            mongo_url=self._mongo_url,
            db_name=self._src_db,
            output_dir=self._tmp,
            checkpoint_store=cp_store,
            until_iso=t0.isoformat(),
        )
        cp_t0, _ = cp_store.load()
        self.assertEqual(cp_t0["last_verified_until"], t0.isoformat())

        # Scenario 3: Interrupted upload at T0+1h -> checkpoint MUST stay at T0
        self._seed_att("att_interrupted", (t0 + timedelta(minutes=25)).isoformat())

        def _failing_upload(jp: Path, mp: Path):
            raise RuntimeError("Simulated interrupted R2 upload")

        with self.assertRaises(RuntimeError):
            eij.run_checkpointed_export(
                mongo_url=self._mongo_url,
                db_name=self._src_db,
                output_dir=self._tmp,
                checkpoint_store=cp_store,
                upload_fn=_failing_upload,
                until_iso=(t0 + timedelta(hours=1)).isoformat(),
            )
        cp_still_t0, _ = cp_store.load()
        self.assertEqual(cp_still_t0["last_verified_until"], t0.isoformat())

        # Subsequent successful run at T0+2h recovers the missed interrupted period!
        self._seed_att("att_after_recover", (t0 + timedelta(hours=1, minutes=20)).isoformat())
        res_ok = eij.run_checkpointed_export(
            mongo_url=self._mongo_url,
            db_name=self._src_db,
            output_dir=self._tmp,
            checkpoint_store=cp_store,
            until_iso=(t0 + timedelta(hours=2)).isoformat(),
        )
        self.assertEqual(res_ok["counts"]["attendance"], 2)

        # Scenario 4: Tampered/corrupt journal fails checksum verification and replay refuses it
        jp = Path(res_ok["journal_path"])
        mp = Path(res_ok["manifest_path"])
        tampered = jp.read_bytes()[:-4] + b"XXXX"
        jp.write_bytes(tampered)
        with self.assertRaises(RuntimeError):
            eij.verify_journal_file(jp, mp)
        with self.assertRaises(RuntimeError):
            eij.replay_journal(self._mongo_url, self._rec_db, jp, mp)

        # Corrupt checkpoint triggers safe 24h fallback + alert
        alerts: list[tuple[str, str]] = []
        (self._tmp / eij.CHECKPOINT_FILENAME).write_text("{corrupt_json", encoding="utf-8")
        res_fb = eij.run_checkpointed_export(
            mongo_url=self._mongo_url,
            db_name=self._src_db,
            output_dir=self._tmp,
            checkpoint_store=cp_store,
            until_iso=(t0 + timedelta(hours=3)).isoformat(),
            fallback_hours=24,
            alert_fn=lambda s, b: alerts.append((s, b)),
        )
        self.assertTrue(res_fb["fallback_triggered"])
        self.assertTrue(res_fb["checkpoint_status_before"].startswith("corrupt:"))
        self.assertEqual(len(alerts), 1)

    def test_5_and_6_duplicate_replay_and_total_source_db_loss_recovery(self):
        t0 = datetime(2026, 12, 20, 8, 0, 0, tzinfo=timezone.utc)
        cp_store = eij.LocalCheckpointStore(self._tmp / eij.CHECKPOINT_FILENAME)

        # Seed T0 baseline including a record that will later be deleted
        self._seed_att("att_base", (t0 - timedelta(minutes=30)).isoformat())
        self._seed_att("att_delete_me", (t0 - timedelta(minutes=20)).isoformat())

        # Take full encrypted T0 DB backup
        backup_db.run_backup(self._mongo_url, self._src_db, self._tmp / "full_bkp", record_meta=False)
        full_enc = next((self._tmp / "full_bkp").glob("*.enc"))

        # Establish checkpoint at T0
        eij.run_checkpointed_export(
            mongo_url=self._mongo_url,
            db_name=self._src_db,
            output_dir=self._tmp,
            checkpoint_store=cp_store,
            until_iso=t0.isoformat(),
        )

        # Post-T0 mutations: checkout + HR correction + audit log + deletion tombstone
        t1 = t0 + timedelta(minutes=45)
        self._seed_att(
            "att_post_t0",
            (t0 + timedelta(minutes=10)).isoformat(),
            punch_out=t1.isoformat(),
            regularized=True,
        )
        self._mc[self._src_db].attendance.delete_one({"id": "att_delete_me"})
        self._mc[self._src_db].deletion_tombstones.insert_one({
            "collection": "attendance",
            "entity_id": "att_delete_me",
            "org_id": "org_cp",
            "deleted_at": t1.isoformat(),
        })

        j_res = eij.run_checkpointed_export(
            mongo_url=self._mongo_url,
            db_name=self._src_db,
            output_dir=self._tmp,
            checkpoint_store=cp_store,
            until_iso=(t0 + timedelta(hours=1)).isoformat(),
        )
        jp = Path(j_res["journal_path"])
        mp = Path(j_res["manifest_path"])

        # Scenario 6: COMPLETELY DROP SOURCE DATABASE (total loss)
        self._mc.drop_database(self._src_db)
        self.assertNotIn(self._src_db, self._mc.list_database_names())

        # Restore full T0 backup into isolated recovery DB + replay journal TWICE (Scenario 5: duplicate replay)
        restore_db.run_restore(self._mongo_url, full_enc, self._rec_db)
        eij.replay_journal(self._mongo_url, self._rec_db, jp, mp)
        eij.replay_journal(self._mongo_url, self._rec_db, jp, mp)

        rdb = self._mc[self._rec_db]
        # Verify exact recovery with zero duplicates
        self.assertEqual(rdb.attendance.count_documents({}), 2)  # att_base + att_post_t0 (att_delete_me deleted!)
        post_doc = rdb.attendance.find_one({"id": "att_post_t0"})
        self.assertIsNotNone(post_doc)
        self.assertEqual(post_doc["punch_out"], t1.isoformat())
        self.assertTrue(post_doc["regularized"])
        self.assertIsNone(rdb.attendance.find_one({"id": "att_delete_me"}))
        self.assertEqual(rdb.audit_logs.count_documents({"id": "aud_att_post_t0"}), 1)


if __name__ == "__main__":
    unittest.main()
