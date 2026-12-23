"""
Stage 5C.1D — Isolated Real-MongoDB Index & Query-Plan Verification Suite.

SAFETY GUARD:
- ONLY runs when `TEST_REAL_MONGO_URL` is explicitly set to a local/disposable
  MongoDB instance (e.g. `mongodb://127.0.0.1:27017` or local Docker container).
- Explicitly REFUSES `mongodb+srv://`, Atlas hostnames, or production DB names.
- Never touches production databases.

Usage (on a host with local MongoDB or Docker):
    docker run -d --name clockin-mongo-test -p 27017:27017 mongo:7
    set TEST_REAL_MONGO_URL=mongodb://127.0.0.1:27017
    python -m unittest backend/tests/test_stage5c1d_real_mongo_indexes.py -v
    docker rm -f clockin-mongo-test
"""
from __future__ import annotations

import os
import sys
import unittest
from pathlib import Path
from typing import Any

BACKEND_DIR = Path(__file__).resolve().parent.parent
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

import server  # noqa: E402


async def preflight_check_duplicate_notification_dedup_keys(db_handle: Any) -> dict:
    """
    Read-only preflight check for legacy duplicate string `dedup_key` values in `notifications`
    before creating the `notif_dedup_unique` partial unique index.
    Never modifies or deletes documents.
    """
    pipeline = [
        {"$match": {"dedup_key": {"$type": "string"}}},
        {"$group": {"_id": {"org_id": "$org_id", "dedup_key": "$dedup_key"}, "count": {"$sum": 1}}},
        {"$match": {"count": {"$gt": 1}}},
        {"$project": {"_id": 0, "org_id": "$_id.org_id", "count": 1}},
    ]
    dups = await db_handle.notifications.aggregate(pipeline).to_list(100)
    return {
        "duplicate_groups": len(dups),
        "safe_to_create_unique_index": len(dups) == 0,
        "sample_groups": dups[:10],
    }


def _extract_winning_stages(plan_node: Any) -> list[str]:
    stages: list[str] = []
    if isinstance(plan_node, dict):
        if "stage" in plan_node:
            stages.append(str(plan_node["stage"]))
        for key in ("inputStage", "winningPlan", "queryPlan"):
            if key in plan_node:
                stages.extend(_extract_winning_stages(plan_node[key]))
        for key in ("inputStages", "shards"):
            if isinstance(plan_node.get(key), list):
                for item in plan_node[key]:
                    stages.extend(_extract_winning_stages(item))
    return stages


def _get_safe_local_mongo_url() -> str | None:
    url = os.environ.get("TEST_REAL_MONGO_URL", "").strip()
    if not url:
        return None
    lower = url.lower()
    if lower.startswith("mongodb+srv://") or "mongodb.net" in lower or "atlas" in lower:
        raise RuntimeError("REFUSED: TEST_REAL_MONGO_URL must be a local/disposable MongoDB instance, never Atlas/SRV.")
    if not (lower.startswith("mongodb://127.0.0.1") or lower.startswith("mongodb://localhost")):
        raise RuntimeError("REFUSED: TEST_REAL_MONGO_URL must point to 127.0.0.1 or localhost.")
    return url


@unittest.skipUnless(
    os.environ.get("TEST_REAL_MONGO_URL", "").strip(),
    "Real local MongoDB unavailable (set TEST_REAL_MONGO_URL=mongodb://127.0.0.1:27017 to run).",
)
class Stage5C1DRealMongoIndexTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        from motor.motor_asyncio import AsyncIOMotorClient

        url = _get_safe_local_mongo_url()
        self.client = AsyncIOMotorClient(url, serverSelectionTimeoutMS=3000)
        self.db_name = "clockin_stage5c1d_isolated_index_test"
        await self.client.drop_database(self.db_name)
        self.db = self.client[self.db_name]

    async def asyncTearDown(self):
        await self.client.drop_database(self.db_name)
        self.client.close()

    async def test_01_legacy_null_and_missing_dedup_key_partial_index_compatibility(self):
        # Seed legacy notifications with missing dedup_key and explicit null dedup_key (multiple per org)
        await self.db.notifications.insert_many([
            {"id": "n-1", "org_id": "org-a", "user_id": "u1", "title": "Legacy 1"},
            {"id": "n-2", "org_id": "org-a", "user_id": "u2", "title": "Legacy 2"},
            {"id": "n-3", "org_id": "org-a", "user_id": "u1", "title": "Legacy Null 1", "dedup_key": None},
            {"id": "n-4", "org_id": "org-a", "user_id": "u2", "title": "Legacy Null 2", "dedup_key": None},
            {"id": "n-5", "org_id": "org-a", "user_id": "u1", "title": "MC 1", "dedup_key": "mc:a1"},
        ])

        preflight = await preflight_check_duplicate_notification_dedup_keys(self.db)
        self.assertTrue(preflight["safe_to_create_unique_index"])
        self.assertEqual(preflight["duplicate_groups"], 0)

        # Create actual production INDEXES["notifications"] including partial notif_dedup_unique
        await self.db.notifications.create_indexes(server.INDEXES["notifications"])

        # Inserting another null dedup_key MUST succeed
        await self.db.notifications.insert_one(
            {"id": "n-6", "org_id": "org-a", "user_id": "u3", "title": "Legacy Null 3", "dedup_key": None}
        )
        # Inserting a duplicate non-null string dedup_key MUST fail with DuplicateKeyError
        from pymongo.errors import DuplicateKeyError

        with self.assertRaises(DuplicateKeyError):
            await self.db.notifications.insert_one(
                {"id": "n-dup", "org_id": "org-a", "user_id": "u1", "title": "MC Dup", "dedup_key": "mc:a1"}
            )

    async def test_02_preflight_detects_duplicate_string_dedup_keys_read_only(self):
        await self.db.notifications.insert_many([
            {"id": "d-1", "org_id": "org-a", "dedup_key": "mc:dup"},
            {"id": "d-2", "org_id": "org-a", "dedup_key": "mc:dup"},
        ])
        preflight = await preflight_check_duplicate_notification_dedup_keys(self.db)
        self.assertFalse(preflight["safe_to_create_unique_index"])
        self.assertEqual(preflight["duplicate_groups"], 1)
        # Verify strictly read-only: both docs remain untouched
        self.assertEqual(await self.db.notifications.count_documents({}), 2)

    async def test_03_attendance_partial_index_and_ixscan_explain_plan(self):
        await self.db.attendance.create_indexes(server.INDEXES["attendance"])
        docs = [
            {
                "id": f"att-{i:04d}",
                "org_id": "org-a",
                "user_id": f"u-{i:04d}",
                "date": "2026-12-22",
                "punch_in": f"2026-12-22T03:{i % 60:02d}:00+00:00",
                "punch_out": None if i % 10 == 0 else "2026-12-22T12:00:00+00:00",
                "missed_checkout": False,
                "missed_checkout_processed_at": None,
                "status": "present",
            }
            for i in range(200)
        ]
        await self.db.attendance.insert_many(docs)

        explain_out = await self.db.command(
            "explain",
            {
                "find": "attendance",
                "filter": {
                    "org_id": "org-a",
                    "punch_out": None,
                    "punch_in": {"$ne": None},
                    "missed_checkout": {"$ne": True},
                    "missed_checkout_processed_at": None,
                },
                "sort": {"_id": 1},
                "limit": 500,
            },
            verbosity="executionStats",
        )
        stages = _extract_winning_stages(explain_out.get("queryPlanner", {}))
        es = explain_out.get("executionStats", {})
        self.assertIn("IXSCAN", stages, f"Expected IXSCAN in query plan, got: {stages}")
        self.assertNotIn("SORT", stages, f"Unexpected blocking SORT stage in org-scoped scheduler plan: {stages}")
        self.assertEqual(es.get("nReturned"), 20)
        self.assertEqual(es.get("totalDocsExamined"), 20)

    async def test_04_notification_recovery_partial_index_explain_plan(self):
        await self.db.attendance.create_indexes(server.INDEXES["attendance"])
        docs = [
            {
                "id": f"att-nr-{i:04d}",
                "org_id": "org-a",
                "user_id": f"u-nr-{i:04d}",
                "date": "2026-12-22",
                "punch_in": "2026-12-22T03:30:00+00:00",
                "punch_out": None if i < 15 else "2026-12-22T12:00:00+00:00",
                "missed_checkout": i < 15,
                "missed_checkout_notification_sent": False if i < 15 else True,
                "status": "present",
            }
            for i in range(300)
        ]
        await self.db.attendance.insert_many(docs)

        explain_out = await self.db.command(
            "explain",
            {
                "find": "attendance",
                "filter": {
                    "org_id": "org-a",
                    "missed_checkout": True,
                    "missed_checkout_notification_sent": False,
                },
                "sort": {"_id": 1},
                "limit": 500,
            },
            verbosity="executionStats",
        )
        stages = _extract_winning_stages(explain_out.get("queryPlanner", {}))
        es = explain_out.get("executionStats", {})
        self.assertIn("IXSCAN", stages, f"Expected IXSCAN in recovery plan, got: {stages}")
        self.assertNotIn("SORT", stages, f"Unexpected blocking SORT stage in recovery plan: {stages}")
        self.assertEqual(es.get("nReturned"), 15)
        self.assertEqual(es.get("totalDocsExamined"), 15)


if __name__ == "__main__":
    unittest.main()
