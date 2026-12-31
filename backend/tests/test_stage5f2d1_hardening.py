"""
Stage 5F.2D.1 — Shared Multi-Worker Rate Limiter, Failure Fallback, Regularization Audit & Punch Index Tests.
Runs strictly against an isolated local MongoDB test database.
"""

import asyncio
import os
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

BACKEND_DIR = Path(__file__).resolve().parents[1]
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from pymongo import MongoClient  # noqa: E402
from core import db  # noqa: E402
from scripts.audit_pending_regularization_duplicates import audit_pending_regularization_duplicates  # noqa: E402
from server import (  # noqa: E402
    _check_rate_limit,
    _rate_buckets,
    ensure_indexes,
    ensure_pending_regularization_unique_index,
)


class Stage5F2D1HardeningTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        db.client._io_loop = asyncio.get_running_loop()
        if "prod" in db.name.lower() or "staging" in db.name.lower():
            raise RuntimeError(f"Refusing to run on non-test DB: {db.name}")
        for coll in ("api_rate_limits", "regularizations", "attendance"):
            await db[coll].delete_many({})
        try:
            await db.regularizations.drop_index("reg_pending_org_user_date_unique")
        except Exception:
            pass
        _rate_buckets.clear()
        await ensure_indexes()

    async def test_1_shared_mongo_rate_limiter_exact_limit_under_concurrency(self):
        """Atomic MongoDB rate limiter enforces exact limit across concurrent requests."""
        with patch.dict(os.environ, {"RATE_LIMIT_STORE": "mongo"}):
            now_ts = 1_750_000_000.0
            results = await asyncio.gather(*(_check_rate_limit("user:o1:u_shared", 5, now_ts) for _ in range(10)))
            self.assertEqual(results.count(True), 5, f"Expected exactly 5 allowed, got {results}")
            self.assertEqual(results.count(False), 5, f"Expected exactly 5 blocked, got {results}")

    async def test_2_shared_store_failure_falls_back_to_local_memory_limiter(self):
        """If MongoDB rate-limit store fails, fallback to local sliding window still enforces limits."""
        async def boom(*args, **kwargs):
            raise RuntimeError("Simulated MongoDB outage")

        with patch.dict(os.environ, {"RATE_LIMIT_STORE": "mongo"}), patch.object(
            db.api_rate_limits, "find_one_and_update", side_effect=boom
        ):
            now_ts = 1_750_000_100.0
            r1 = await _check_rate_limit("user:o1:u_fb", 2, now_ts)
            r2 = await _check_rate_limit("user:o1:u_fb", 2, now_ts + 1)
            r3 = await _check_rate_limit("user:o1:u_fb", 2, now_ts + 2)
            self.assertEqual([r1, r2, r3], [True, True, False])

    async def test_3_read_only_regularization_audit_script_and_concurrent_uniqueness(self):
        """Read-only audit detects duplicates without modifying data; unique index blocks concurrent duplicates."""
        sync_client = MongoClient(os.environ["MONGO_URL"])
        sync_db = sync_client[os.environ["DB_NAME"]]
        try:
            await db.regularizations.drop_index("reg_pending_org_user_date_unique")
        except Exception:
            pass

        await db.regularizations.insert_many([
            {"id": "dup1", "org_id": "o1", "user_id": "u1", "date": "2026-12-20", "status": "pending", "created_at": "2026-12-21T00:00:00Z"},
            {"id": "dup2", "org_id": "o1", "user_id": "u1", "date": "2026-12-20", "status": "pending", "created_at": "2026-12-21T00:01:00Z"},
        ])
        rep_dirty = audit_pending_regularization_duplicates(sync_db)
        self.assertFalse(rep_dirty["safe_to_create_unique_index"])
        self.assertEqual(rep_dirty["duplicate_group_count"], 1)
        # Strictly read-only: both records still exist untouched
        self.assertEqual(await db.regularizations.count_documents({"org_id": "o1"}), 2)

        # Clean dataset -> safe_to_create_unique_index=True -> unique index created -> concurrent duplicates blocked
        await db.regularizations.update_one({"id": "dup2"}, {"$set": {"status": "rejected"}})
        rep_clean = audit_pending_regularization_duplicates(sync_db)
        self.assertTrue(rep_clean["safe_to_create_unique_index"])
        self.assertTrue(await ensure_pending_regularization_unique_index())

        async def try_insert(idx):
            try:
                await db.regularizations.insert_one(
                    {"id": f"c_{idx}", "org_id": "o1", "user_id": "u2", "date": "2026-12-22", "status": "pending"}
                )
                return "ok"
            except Exception:
                return "dup"

        res = await asyncio.gather(*(try_insert(i) for i in range(5)))
        self.assertEqual(res.count("ok"), 1)
        self.assertEqual(res.count("dup"), 4)
        sync_client.close()

    async def test_4_attendance_hot_path_indexes_exist_and_avoid_collscan(self):
        """Verify attendance org_id_lookup and org_user_last_req indexes avoid COLLSCAN."""
        await db.attendance.insert_many([
            {"id": f"a_{i}", "org_id": "o1", "user_id": f"u_{i}", "date": "2026-12-28", "last_request_id": f"req_{i}"}
            for i in range(50)
        ])
        for q in (
            {"org_id": "o1", "id": "a_25"},
            {"org_id": "o1", "user_id": "u_25", "last_request_id": "req_25"},
        ):
            exp = await db.attendance.find(q).explain()
            plan_str = str(exp["queryPlanner"]["winningPlan"])
            self.assertNotIn("COLLSCAN", plan_str)
            self.assertIn("IXSCAN", plan_str)


if __name__ == "__main__":
    unittest.main(verbosity=2)
