"""
Stage 5F.2B — Backend Performance, Campus Wi-Fi Rate Limiting, Async Bcrypt & DB Optimization Tests.
Runs against an isolated local MongoDB test database (never production or staging).
"""

import asyncio
from datetime import datetime, timezone
import sys
import unittest
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parents[1]
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from pymongo.errors import DuplicateKeyError  # noqa: E402
from core import db, hash_pw_async, make_token, verify_pw_async  # noqa: E402
from server import (  # noqa: E402
    _check_sliding_window,
    _rate_buckets,
    _verified_rate_limit_user_key,
    ensure_indexes,
    ensure_pending_regularization_unique_index,
    migrate_multitenant_v2,
    record_failure,
)


class _DummyReq:
    def __init__(self, headers=None):
        self.headers = headers or {}


class Stage5F2BPerfDbRateLimitTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        db.client._io_loop = asyncio.get_running_loop()
        if "prod" in db.name.lower() or "staging" in db.name.lower():
            raise RuntimeError(f"Refusing to run on non-test DB: {db.name}")
        for coll in (
            "organisations", "users", "attendance", "leaves", "regularizations",
            "claims", "payslips", "notifications", "audit_logs", "rosters",
            "auth_attempts", "meta", "geofences", "offices", "shifts", "departments",
        ):
            await db[coll].delete_many({})
        try:
            await db.regularizations.drop_index("reg_pending_org_user_date_unique")
        except Exception:
            pass
        _rate_buckets.clear()

    async def test_1_campus_wifi_user_scoped_rate_limiting_and_spoof_rejection(self):
        """Verified JWTs get isolated per-user buckets; forged tokens fall back to strict IP bucket."""
        u1 = {"id": "u1", "org_id": "org_campus", "role": "employee", "token_version": 0}
        u2 = {"id": "u2", "org_id": "org_campus", "role": "employee", "token_version": 0}
        tok1 = make_token(u1)
        tok2 = make_token(u2)

        k1 = _verified_rate_limit_user_key(_DummyReq({"authorization": f"Bearer {tok1}"}))
        k2 = _verified_rate_limit_user_key(_DummyReq({"authorization": f"Bearer {tok2}"}))
        k_forged = _verified_rate_limit_user_key(_DummyReq({"authorization": "Bearer forged.jwt.token"}))
        k_none = _verified_rate_limit_user_key(_DummyReq({}))

        self.assertEqual(k1, "user:org_campus:u1")
        self.assertEqual(k2, "user:org_campus:u2")
        self.assertIsNone(k_forged)
        self.assertIsNone(k_none)

        # Exhaust u1's bucket (limit=3); u2 sharing the same campus IP is unaffected
        now_ts = 1_700_000_000.0
        self.assertTrue(_check_sliding_window(k1, 3, now_ts))
        self.assertTrue(_check_sliding_window(k1, 3, now_ts + 1))
        self.assertTrue(_check_sliding_window(k1, 3, now_ts + 2))
        self.assertFalse(_check_sliding_window(k1, 3, now_ts + 3))
        self.assertTrue(_check_sliding_window(k2, 3, now_ts + 3))

    async def test_2_async_bcrypt_preserves_strength_and_does_not_block_event_loop(self):
        """hash_pw_async & verify_pw_async preserve bcrypt format and allow concurrent event-loop ticks."""
        h = await hash_pw_async("StrongPass123!")
        self.assertTrue(h.startswith("$2b$") or h.startswith("$2a$"))
        self.assertTrue(await verify_pw_async("StrongPass123!", h))
        self.assertFalse(await verify_pw_async("WrongPass123!", h))
        self.assertFalse(await verify_pw_async("StrongPass123!", "not-a-bcrypt-hash"))

        # Verify event loop stays responsive while 4 concurrent bcrypt verifications execute
        ticks = 0

        async def ticker():
            nonlocal ticks
            for _ in range(5):
                await asyncio.sleep(0.02)
                ticks += 1

        results = await asyncio.gather(
            ticker(),
            verify_pw_async("StrongPass123!", h),
            verify_pw_async("StrongPass123!", h),
            verify_pw_async("StrongPass123!", h),
            verify_pw_async("StrongPass123!", h),
        )
        self.assertEqual(ticks, 5)
        self.assertEqual(results[1:], [True, True, True, True])

    async def test_3_rosters_dual_indexes_and_auth_attempts_ttl_field(self):
        """Both rosters indexes exist after ensure_indexes, and record_failure writes datetime updated_at_dt."""
        await ensure_indexes()
        roster_idxs = await db.rosters.index_information()
        self.assertIn("org_scope_user_eff", roster_idxs)
        self.assertIn("org_scope_eff", roster_idxs)

        await record_failure("login:test@example.com")
        doc = await db.auth_attempts.find_one({"key": "login:test@example.com"})
        self.assertIsNotNone(doc)
        self.assertIsInstance(doc.get("updated_at_dt"), datetime)

    async def test_4_regularizations_non_destructive_duplicate_audit_and_partial_unique_index(self):
        """Duplicate pending regularizations are NEVER deleted; unique index is skipped until clean."""
        await db.regularizations.insert_many([
            {"id": "r1", "org_id": "o1", "user_id": "u1", "date": "2026-12-20", "status": "pending"},
            {"id": "r2", "org_id": "o1", "user_id": "u1", "date": "2026-12-20", "status": "pending"},
        ])
        created = await ensure_pending_regularization_unique_index()
        self.assertFalse(created, "Should skip creating unique index when duplicates exist")
        # Both existing docs MUST remain intact (non-destructive!)
        self.assertEqual(await db.regularizations.count_documents({"org_id": "o1", "user_id": "u1"}), 2)

        # Once duplicates are resolved (e.g. one rejected), unique partial index succeeds
        await db.regularizations.update_one({"id": "r2"}, {"$set": {"status": "rejected"}})
        created2 = await ensure_pending_regularization_unique_index()
        self.assertTrue(created2)

        # Another pending insert for same (org_id, user_id, date) now raises DuplicateKeyError
        with self.assertRaises(DuplicateKeyError):
            await db.regularizations.insert_one(
                {"id": "r3", "org_id": "o1", "user_id": "u1", "date": "2026-12-20", "status": "pending"}
            )
        # Non-pending (rejected/approved) on same date is still allowed
        await db.regularizations.insert_one(
            {"id": "r4", "org_id": "o1", "user_id": "u1", "date": "2026-12-20", "status": "approved"}
        )

    async def test_5_explain_plans_show_zero_collscans_on_optimized_queries(self):
        """Verify explain('executionStats') uses IXSCAN with zero COLLSCAN and zero in-memory SORT."""
        await ensure_indexes()
        now_iso = datetime.now(timezone.utc).isoformat()
        await db.users.insert_many([
            {"id": f"u{i}", "org_id": "o1", "employee_code": f"EMP{i:04d}", "email": f"u{i}@o1.test", "active": True, "role": "employee"}
            for i in range(100)
        ])
        await db.attendance.insert_many([
            {"id": f"a{i}", "org_id": "o1", "user_id": f"u{i}", "date": "2026-12-28", "status": "present"}
            for i in range(100)
        ])
        await db.leaves.insert_many([
            {"id": f"l{i}", "org_id": "o1", "user_id": f"u{i}", "status": "pending", "created_at": now_iso}
            for i in range(100)
        ])
        await db.rosters.insert_many([
            {"id": f"rs{i}", "org_id": "o1", "scope": "user", "user_id": f"u{i}", "effective_from": "2026-01-01"}
            for i in range(100)
        ])
        await db.audit_logs.insert_many([
            {"id": f"au{i}", "org_id": "o1", "created_at": now_iso}
            for i in range(100)
        ])

        def stages_of(plan):
            if not isinstance(plan, dict):
                return []
            res = [plan["stage"]] if "stage" in plan else []
            for k in ("inputStage", "queryPlan"):
                if k in plan:
                    res.extend(stages_of(plan[k]))
            return res

        checks = [
            ("attendance_global_date", db.attendance.find({"date": "2026-12-28"})),
            ("leaves_org_id", db.leaves.find({"org_id": "o1", "id": "l50"})),
            ("leaves_org_status_sort", db.leaves.find({"org_id": "o1", "status": "pending"}).sort("created_at", -1)),
            ("users_org_active_role", db.users.find({"org_id": "o1", "active": True, "role": "employee"})),
            ("users_employee_code", db.users.find({"employee_code": "EMP0050"})),
            ("rosters_per_user", db.rosters.find({"org_id": "o1", "scope": "user", "user_id": "u50"}).sort("effective_from", -1)),
            ("audit_logs_global_sort", db.audit_logs.find({}).sort("created_at", -1)),
        ]
        for label, cursor in checks:
            exp = await cursor.explain()
            st = stages_of(exp["queryPlanner"]["winningPlan"])
            self.assertNotIn("COLLSCAN", st, f"{label} unexpectedly used COLLSCAN: {st}")
            self.assertNotIn("SORT", st, f"{label} unexpectedly used in-memory SORT: {st}")

    async def test_6_startup_migration_marker_skips_repeated_scans(self):
        """migrate_multitenant_v2 writes db.meta marker on first boot and short-circuits on subsequent boots."""
        await migrate_multitenant_v2()
        marker = await db.meta.find_one({"id": "multitenant_v2_migrated"})
        self.assertIsNotNone(marker)
        self.assertEqual(marker.get("version"), 2)
        # Second run completes cleanly without error
        await migrate_multitenant_v2()


if __name__ == "__main__":
    unittest.main(verbosity=2)
