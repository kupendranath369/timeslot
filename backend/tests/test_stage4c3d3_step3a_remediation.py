"""
Stage 4C.3D.3 Step 3A — 20-Scenario Critical Recovery Defect Remediation Test Suite.

Covers all 20 required scenarios using disposable synthetic MongoDB databases
and isolated local storage (never touching production databases or R2).
"""
from __future__ import annotations

import json
import os
import sys
import tempfile
import unittest
from datetime import datetime, timezone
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
import restore_db
from utils.backup_monitoring import (
    LocalMonitorStore,
    STATUS_KEYS,
    evaluate_backup_health,
    get_cached_backup_monitoring_snapshot,
    publish_backup_status_detailed,
)


class Stage4C3D3Step3ARemediationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.mongo_url = os.environ.get("MONGO_URL")
        if not cls.mongo_url:
            raise unittest.SkipTest("MONGO_URL required for isolated synthetic MongoDB tests")
        cls.src_db = "ClockIn_Step3A_Synth_Src"
        cls.dst_db = "ClockIn_Step3A_Synth_Dst"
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
        self._env = patch.dict(os.environ, {"BACKUP_ENCRYPTION_KEY": self.test_key}, clear=False)
        self._env.start()

    def tearDown(self) -> None:
        self._env.stop()

    # 1, 2, 3, 4. Pending deletion across multiple checkpoints, delayed commit beyond overlap,
    #             crash-after-delete recovery, and concurrent record recreation protection
    def test_01_to_04_delayed_pending_deletions_and_recreation_protection(self) -> None:
        # Scenario 1 & 3: Pending tombstone created at 09:10; row still live at 10:00, deleted after crash at 11:20
        self.src.attendance.insert_one({"id": "att-multi-cp", "org_id": "org-a", "status": "on_duty", "updated_at": "2026-12-22T09:00:00+00:00"})
        self.src.deletion_tombstones.insert_one({
            "id": "t-multi", "collection": "attendance", "entity_id": "att-multi-cp", "org_id": "org-a",
            "deleted_at": "2026-12-22T09:10:00+00:00", "state": "pending",
        })
        # Scenario 2: Delayed deletion committed at 11:25 (deleted_at was 08:30, well beyond 5m overlap!)
        self.src.deletion_tombstones.insert_one({
            "id": "t-delayed", "collection": "attendance", "entity_id": "att-delayed", "org_id": "org-a",
            "deleted_at": "2026-12-22T08:30:00+00:00", "committed_at": "2026-12-22T11:25:00+00:00", "state": "committed",
        })
        # Scenario 4: Pending tombstone for att-recreated, but live recreated row exists -> MUST NOT delete!
        self.src.attendance.insert_one({"id": "att-recreated", "org_id": "org-a", "status": "present", "updated_at": "2026-12-22T11:30:00+00:00"})
        self.src.deletion_tombstones.insert_one({
            "id": "t-recreated", "collection": "attendance", "entity_id": "att-recreated", "org_id": "org-a",
            "deleted_at": "2026-12-22T09:15:00+00:00", "state": "pending",
        })

        with tempfile.TemporaryDirectory() as td:
            cp = ej.LocalCheckpointStore(Path(td) / "_checkpoint.json")
            # Checkpoint 1 at 10:00: att-multi-cp still exists -> skipped
            r1 = ej.run_checkpointed_export(
                mongo_url=self.mongo_url, db_name=self.src_db, output_dir=Path(td),
                checkpoint_store=cp, explicit_since="2026-12-22T09:00:00+00:00", until_iso="2026-12-22T10:00:00+00:00",
            )
            v1 = ej.verify_journal_file(Path(r1["journal_path"]), Path(r1["manifest_path"]))
            self.assertEqual([t["entity_id"] for t in v1["payload"]["deletions"]], [])

            # Checkpoint 2 at 11:00: still exists -> skipped
            ej.run_checkpointed_export(
                mongo_url=self.mongo_url, db_name=self.src_db, output_dir=Path(td),
                checkpoint_store=cp, until_iso="2026-12-22T11:00:00+00:00",
            )

            # Now row disappears (crash after delete, before finalization!)
            self.src.attendance.delete_one({"id": "att-multi-cp", "org_id": "org-a"})

            # Checkpoint 3 at 12:00: MUST recover BOTH att-multi-cp (pending+absent) AND att-delayed (committed_at in window),
            # while NOT exporting att-recreated (live row present)!
            r3 = ej.run_checkpointed_export(
                mongo_url=self.mongo_url, db_name=self.src_db, output_dir=Path(td),
                checkpoint_store=cp, until_iso="2026-12-22T12:00:00+00:00",
            )
            v3 = ej.verify_journal_file(Path(r3["journal_path"]), Path(r3["manifest_path"]))
            del_ids = sorted(t["entity_id"] for t in v3["payload"]["deletions"])
            self.assertEqual(del_ids, ["att-delayed", "att-multi-cp"])

    # 5, 6, 7, 8. Equal-timestamp field clearing & field removal, reverse-order replay, duplicate/overlapping replay, zero metadata pollution
    def test_05_to_08_equal_timestamp_cleared_removed_fields_and_reverse_order(self) -> None:
        # Timestamp inside both j1 (10:00..11:00] and j2 overlap (10:55..12:00]
        ts = "2026-12-22T10:57:00+00:00"
        # Hour 1 doc has punch_out set and on_duty_approved=True
        doc_v1 = {"id": "att-eq", "org_id": "org-a", "user_id": "u1", "punch_in": ts, "punch_out": ts, "on_duty_approved": True, "updated_at": ts}
        # Hour 2 correction at EXACT SAME updated_at clears punch_out=None AND removes on_duty_approved key!
        doc_v2 = {"id": "att-eq", "org_id": "org-a", "user_id": "u1", "punch_in": ts, "punch_out": None, "updated_at": ts}

        with tempfile.TemporaryDirectory() as td:
            self.src.attendance.insert_one(dict(doc_v1))
            j1 = ej.export_journal(self.mongo_url, self.src_db, "2026-12-22T10:00:00+00:00", Path(td), until_iso="2026-12-22T11:00:00+00:00")

            self.src.attendance.replace_one({"id": "att-eq"}, dict(doc_v2))
            j2 = ej.export_journal(self.mongo_url, self.src_db, "2026-12-22T10:55:00+00:00", Path(td), until_iso="2026-12-22T12:00:00+00:00")

            # Forward replay: j1 then j2 -> cleared punch_out=None & removed on_duty_approved MUST win!
            ej.replay_journal(self.mongo_url, self.dst_db, Path(j1["journal_path"]), Path(j1["manifest_path"]))
            ej.replay_journal(self.mongo_url, self.dst_db, Path(j2["journal_path"]), Path(j2["manifest_path"]))
            got_fwd = self.dst.attendance.find_one({"id": "att-eq", "org_id": "org-a"}, {"_id": 0})
            self.assertEqual(got_fwd, doc_v2)
            self.assertNotIn("on_duty_approved", got_fwd)
            # Zero internal replay metadata polluting restored app document!
            self.assertFalse(any(k.startswith("_") for k in got_fwd.keys()))

            # Duplicate replay of j2 is idempotent
            rep_dup = ej.replay_journal(self.mongo_url, self.dst_db, Path(j2["journal_path"]), Path(j2["manifest_path"]))
            self.assertEqual(rep_dup["applied"]["attendance_upserted"], 0)

            # Reverse-order replay on fresh dst: j2 FIRST, then older j1 -> j2 MUST remain intact!
            self.client.drop_database(self.dst_db)
            ej.replay_journal(self.mongo_url, self.dst_db, Path(j2["journal_path"]), Path(j2["manifest_path"]))
            ej.replay_journal(self.mongo_url, self.dst_db, Path(j1["journal_path"]), Path(j1["manifest_path"]))
            got_rev = self.dst.attendance.find_one({"id": "att-eq", "org_id": "org-a"}, {"_id": 0})
            self.assertEqual(got_rev, doc_v2)

    # 9. Older journal replay against newer daily backup must NOT override newer daily backup
    def test_09_older_journal_cannot_override_newer_daily_backup(self) -> None:
        ts = "2026-12-22T01:30:00+00:00"
        older_doc = {"id": "att-daily", "org_id": "org-a", "status": "half_day", "updated_at": ts}
        newer_daily_doc = {"id": "att-daily", "org_id": "org-a", "status": "present", "updated_at": ts}

        with tempfile.TemporaryDirectory() as td:
            self.src.attendance.insert_one(dict(older_doc))
            j_old = ej.export_journal(self.mongo_url, self.src_db, "2026-12-22T01:00:00+00:00", Path(td), until_iso="2026-12-22T01:45:00+00:00")

            # Seed dst with newer daily backup restored from 02:00:00
            self.dst.attendance.insert_one(dict(newer_daily_doc))
            ej.replay_journal(
                self.mongo_url, self.dst_db, Path(j_old["journal_path"]), Path(j_old["manifest_path"]),
                baseline_backup_at="2026-12-22T02:00:00+00:00",
            )
            self.assertEqual(self.dst.attendance.find_one({"id": "att-daily"}, {"_id": 0}), newer_daily_doc)

    # 10, 11, 12, 17, 18. Missing earlier journal object, valid checkpoint with broken chain,
    #                     corrupt checkpoint fallback, first-run init, and gap resolution
    def test_10_11_12_17_18_continuity_verification_and_gap_resolution(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            cp = ej.LocalCheckpointStore(Path(td) / "_checkpoint.json")
            # 17. Safe first-run initialization (cp missing, 1 valid journal -> continuity_verified=True)
            r1 = ej.run_checkpointed_export(
                mongo_url=self.mongo_url, db_name=self.src_db, output_dir=Path(td),
                checkpoint_store=cp, until_iso="2026-12-22T10:00:00+00:00",
            )
            self.assertEqual(r1["checkpoint_status_before"], "missing")
            self.assertTrue(r1["continuity_verified"])

            # 10 & 11. Delete earlier journal .enc while keeping valid _checkpoint.json!
            # Subsequent successful export MUST detect missing object and set continuity_verified=False!
            Path(r1["journal_path"]).unlink()
            r2 = ej.run_checkpointed_export(
                mongo_url=self.mongo_url, db_name=self.src_db, output_dir=Path(td),
                checkpoint_store=cp, until_iso="2026-12-22T11:00:00+00:00",
            )
            self.assertEqual(r2["checkpoint_status_before"], "ok")
            self.assertFalse(r2["continuity_verified"])
            self.assertEqual(len(r2["continuity_report"]["missing_objects"]), 1)

            # 12. Corrupt checkpoint triggers fallback AND sets continuity_verified=False
            (Path(td) / "_checkpoint.json").write_text('{"bad":"json"}', encoding="utf-8")
            alerts: list[str] = []
            r3 = ej.run_checkpointed_export(
                mongo_url=self.mongo_url, db_name=self.src_db, output_dir=Path(td),
                checkpoint_store=cp, until_iso="2026-12-22T12:00:00+00:00",
                alert_fn=lambda s, b: alerts.append(s),
            )
            self.assertTrue(r3["fallback_triggered"])
            self.assertFalse(r3["continuity_verified"])
            self.assertEqual(len(alerts), 1)

            # 18. Gap resolution: fresh clean chain covering from daily backup restores continuity_verified=True
            clean_dir = Path(td) / "clean_after_daily"
            cp_clean = ej.LocalCheckpointStore(clean_dir / "_checkpoint.json")
            r_clean = ej.run_checkpointed_export(
                mongo_url=self.mongo_url, db_name=self.src_db, output_dir=clean_dir,
                checkpoint_store=cp_clean, explicit_since="2026-12-22T12:00:00+00:00", until_iso="2026-12-22T13:00:00+00:00",
            )
            self.assertTrue(r_clean["continuity_verified"])

    # 13, 14, 15, 16, 20. Fail-closed hourly monitoring (missing/null/false continuity_verified),
    #                     end-to-end manifest propagation, and daily backup monitoring regression
    def test_13_14_15_16_20_fail_closed_monitoring_and_daily_regression(self) -> None:
        now = datetime(2026, 12, 22, 15, 20, 0, tzinfo=timezone.utc)
        base_ok = {"at": "2026-12-22T15:15:00+00:00", "encrypted": True, "uploaded_to_r2": True, "verified_in_r2": True}

        # 13. Missing continuity_verified -> NOT Healthy for hourly journal
        h_missing = evaluate_backup_health({"last_successful_backup": dict(base_ok)}, "ok", now=now, warn_hours=2.0, crit_hours=6.0, schedule_mode="hourly")
        self.assertEqual(h_missing["status"], "Failed")
        self.assertEqual(h_missing["failure_category"], "continuity_failure")

        # 14. Null continuity_verified -> NOT Healthy
        h_null = evaluate_backup_health({"last_successful_backup": {**base_ok, "continuity_verified": None}}, "ok", now=now, warn_hours=2.0, crit_hours=6.0, schedule_mode="hourly")
        self.assertEqual(h_null["status"], "Failed")
        self.assertEqual(h_null["failure_category"], "continuity_failure")

        # 15. Explicit False continuity_verified -> NOT Healthy
        h_false = evaluate_backup_health({"last_successful_backup": {**base_ok, "continuity_verified": False}}, "ok", now=now, warn_hours=2.0, crit_hours=6.0, schedule_mode="hourly")
        self.assertEqual(h_false["status"], "Failed")
        self.assertEqual(h_false["failure_category"], "continuity_failure")

        # 20. Existing daily backup without continuity_verified field MUST STILL be Healthy!
        h_daily = evaluate_backup_health({"last_successful_backup": dict(base_ok)}, "ok", now=now, warn_hours=26.0, crit_hours=48.0, schedule_mode="daily")
        self.assertEqual(h_daily["status"], "Healthy")

        # 16. End-to-end monitoring manifest propagation via LocalMonitorStore -> snapshot API
        with tempfile.TemporaryDirectory() as td:
            store = LocalMonitorStore(Path(td))
            pub = publish_backup_status_detailed(
                "journal", success=True, duration_ms=350, size_bytes=1200, total_documents=9,
                encrypted=True, uploaded_to_r2=True, verified_in_r2=True,
                continuity_verified=True, recovery_verified=False, store=store,
            )
            self.assertTrue(pub["monitoring_status_published"])
            snap = get_cached_backup_monitoring_snapshot(store=store)
            self.assertEqual(snap["journal"]["status"], "Healthy")
            self.assertTrue(snap["journal"]["continuity_verified"])
            self.assertFalse(snap["journal"]["recovery_verified"])

    # 19. Complete content-level end-to-end recovery comparison (daily backup + hourly journals + cleared fields + deletions)
    def test_19_complete_content_level_end_to_end_recovery(self) -> None:
        base_att = {"id": "att-e2e-1", "org_id": "org-a", "user_id": "u1", "punch_in": "2026-12-22T01:30:00+00:00", "punch_out": "2026-12-22T01:45:00+00:00", "updated_at": "2026-12-22T01:45:00+00:00"}
        self.src.attendance.insert_one(dict(base_att))
        with tempfile.TemporaryDirectory() as td:
            daily = backup_db.run_backup(self.mongo_url, self.src_db, Path(td) / "daily", key_str=self.test_key, upload_r2=False, record_meta=False)

            # Hour 1: clear erroneous punch_out (equal timestamp) + create pending regularization
            fixed_att = {**base_att, "punch_out": None}
            reg = {"id": "reg-e2e-1", "org_id": "org-a", "user_id": "u1", "status": "pending", "created_at": "2026-12-22T02:20:00+00:00"}
            self.src.attendance.replace_one({"id": "att-e2e-1"}, dict(fixed_att))
            self.src.regularizations.insert_one(dict(reg))
            j1 = ej.export_journal(self.mongo_url, self.src_db, "2026-12-22T01:40:00+00:00", Path(td) / "j", until_iso="2026-12-22T03:00:00+00:00")

            # Wipe source DB completely and recover into dst DB
            self.client.drop_database(self.src_db)
            restore_db.run_restore(self.mongo_url, Path(daily["enc_path"]), self.dst_db, key_str=self.test_key)
            chain_rep = ej.replay_journal_chain(
                self.mongo_url, self.dst_db,
                [(Path(j1["journal_path"]), Path(j1["manifest_path"]))],
                daily_backup_at="2026-12-22T02:00:00+00:00",
                strict_continuity=True,
            )
            self.assertTrue(chain_rep["recovery_verified"])
            self.assertEqual(self.dst.attendance.find_one({"id": "att-e2e-1", "org_id": "org-a"}, {"_id": 0}), fixed_att)
            self.assertEqual(self.dst.regularizations.find_one({"id": "reg-e2e-1", "org_id": "org-a"}, {"_id": 0}), reg)


if __name__ == "__main__":
    unittest.main()
