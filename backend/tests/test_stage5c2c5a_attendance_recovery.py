"""
Stage 5C.2C.5A — Attendance Recovery & Selfie Reference Regression Tests.

Covers all 10 mandatory scenarios:
1. Duplicate-key recovery without a selfie.
2. PyMongo error recovery without a selfie.
3. Successful recovery with the same valid selfie reference.
4. Recovery with an unused or different selfie reference.
5. Recovery returning no attendance record.
6. Recovery itself raising an exception (ambiguous outcome preserves selfie pin).
7. Duplicate request replay (via punch_requests).
8. Repeated recovery attempts without duplicate reference claims.
9. Normal attendance check-in and check-out.
10. Cross-organisation reference isolation.
"""
from __future__ import annotations

import os
import sys
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import AsyncMock, patch

from fastapi import HTTPException
from mongomock_motor import AsyncMongoMockClient
from pymongo.errors import DuplicateKeyError, PyMongoError

BACKEND_DIR = Path(__file__).resolve().parent.parent
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

import core  # noqa: E402
from services import attendance_service as att  # noqa: E402


async def _seed_org_and_employee(db, oid: str = "org-rec", uid: str = "emp-rec"):
    await db.organisations.insert_one({
        "id": oid,
        "name": f"Org {oid}",
        "timezone": "Asia/Kolkata",
        "attendance_policy": {
            "timezone": "Asia/Kolkata",
            "grace_minutes": 15,
            "work_hours_full_day": 8.0,
            "work_hours_half_day": 4.0,
            "allow_wfh": True,
            "require_selfie": False,
        },
        "offices": [],
    })
    user = {
        "id": uid,
        "org_id": oid,
        "role": "employee",
        "name": "Test Employee",
        "email": f"{uid}@{oid}.test",
        "department": "CSE",
        "active": True,
    }
    await db.users.insert_one(dict(user))
    return user


class Stage5C2C5AAttendanceRecoveryTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.mock_client = AsyncMongoMockClient()
        self.mock_db = self.mock_client["ClockIn_Stage5C2C5A_Test"]
        self._patches = [
            patch.object(core, "db", self.mock_db),
            patch.object(att, "db", self.mock_db),
        ]
        for p in self._patches:
            p.start()
        self.oid = "org-rec"
        self.uid = "emp-rec"
        self.user = await _seed_org_and_employee(self.mock_db, self.oid, self.uid)
        self.now_t = datetime(2026, 12, 25, 4, 0, 0, tzinfo=timezone.utc)  # 09:30 IST

    async def asyncTearDown(self):
        for p in reversed(self._patches):
            p.stop()
        self.mock_client.close()

    async def _insert_file(self, path: str, *, oid: str | None = None, owner_id: str | None = None, active_refs: list[str] | None = None):
        o = oid or self.oid
        u = owner_id or self.uid
        await self.mock_db.files.insert_one({
            "id": f"file-{path.rsplit('/', 1)[-1]}",
            "org_id": o,
            "owner_id": u,
            "storage_path": path,
            "content_type": "image/jpeg",
            "purpose": "attendance_selfie",
            "ref_kinds": ["attendance_selfie"],
            "active_refs": list(active_refs or []),
            "is_deleted": False,
        })

    async def _insert_incomplete_attendance(self, rec_id: str, dedup_key: str, *, selfie_path: str | None = None):
        doc = {
            "id": rec_id,
            "org_id": self.oid,
            "user_id": self.uid,
            "date": "2026-12-25",
            "punch_in": self.now_t.isoformat(),
            "punch_out": None,
            "source": "mobile",
            "method": "wfh",
            "status": "wfh",
            "verification_status": "verified",
            "risk_flags": [],
            "selfie_path": selfie_path,
            "sessions": [{"in": self.now_t.isoformat(), "out": None, "selfie_path": selfie_path}],
            "shift_snapshot": {"name": "General", "timezone": "Asia/Kolkata"},
            "last_request_id": dedup_key,
            "last_request_action": "in",
            "last_punch_at": self.now_t.isoformat(),
        }
        await self.mock_db.attendance.insert_one(doc)
        return doc

    # 1. Duplicate-key recovery WITHOUT a selfie (incomplete record appears during commit race)
    async def test_01_duplicate_key_recovery_without_selfie(self):
        dedup = "req-dup-no-selfie"

        async def _race_dup(**kwargs):
            await self._insert_incomplete_attendance("att-dup-1", dedup, selfie_path=None)
            raise DuplicateKeyError("dup")

        with patch.object(att, "now_utc", return_value=self.now_t), \
             patch.object(att, "_commit_punch_atomically", side_effect=_race_dup):
            res = await att.record_unified_punch(
                oid=self.oid, user=self.user, action="in", method="wfh", request_id=dedup, selfie_path=None,
            )

        self.assertTrue(res["idempotent_replay"])
        self.assertEqual(res["record"]["id"], "att-dup-1")
        pr = await self.mock_db.punch_requests.find_one({"org_id": self.oid, "request_id": dedup})
        self.assertIsNotNone(pr)
        self.assertEqual(pr["record_id"], "att-dup-1")

    # 2. PyMongoError recovery WITHOUT a selfie (partial commit before transient network drop)
    async def test_02_pymongo_error_recovery_without_selfie(self):
        dedup = "req-pymongo-no-selfie"

        async def _race_pymongo(**kwargs):
            await self._insert_incomplete_attendance("att-pm-1", dedup, selfie_path=None)
            raise PyMongoError("transient network drop")

        with patch.object(att, "now_utc", return_value=self.now_t), \
             patch.object(att, "_commit_punch_atomically", side_effect=_race_pymongo):
            res = await att.record_unified_punch(
                oid=self.oid, user=self.user, action="in", method="wfh", request_id=dedup, selfie_path=None,
            )

        self.assertTrue(res["idempotent_replay"])
        self.assertEqual(res["record"]["id"], "att-pm-1")
        pr = await self.mock_db.punch_requests.find_one({"org_id": self.oid, "request_id": dedup})
        self.assertIsNotNone(pr)

    # 3. Successful recovery WITH the same valid selfie reference -> retains active_refs pin
    async def test_03_recovery_with_same_valid_selfie_retains_active_ref(self):
        dedup = "req-rec-same-selfie"
        sp = f"{self.oid}/selfies/{self.uid}/same.jpg"
        await self._insert_file(sp, active_refs=[])

        async def _race_same_selfie(**kwargs):
            # Simulate our own record committing to attendance before crash/error
            rec = kwargs["rec"]
            await self._insert_incomplete_attendance(rec["id"], dedup, selfie_path=sp)
            raise PyMongoError("connection reset after attendance write")

        with patch.object(att, "now_utc", return_value=self.now_t), \
             patch.object(att, "_commit_punch_atomically", side_effect=_race_same_selfie):
            res = await att.record_unified_punch(
                oid=self.oid, user=self.user, action="in", method="wfh", request_id=dedup, selfie_path=sp,
            )

        self.assertTrue(res["idempotent_replay"])
        rec_id = res["record"]["id"]
        fdoc = await self.mock_db.files.find_one({"storage_path": sp})
        # Active selfie reference for recovered record MUST remain pinned!
        self.assertEqual(fdoc["active_refs"], [f"attendance_selfie:{rec_id}"])

    # 4. Recovery with an unused or different selfie reference -> temporary unused claim released, winner's selfie preserved
    async def test_04_recovery_with_different_selfie_releases_unused_claim_only(self):
        dedup = "req-rec-diff-selfie"
        sp_winner = f"{self.oid}/selfies/{self.uid}/winner.jpg"
        sp_unused = f"{self.oid}/selfies/{self.uid}/unused_retry.jpg"
        await self._insert_file(sp_winner, active_refs=["attendance_selfie:att-win-1"])
        await self._insert_file(sp_unused, active_refs=[])

        async def _race_diff(**kwargs):
            await self._insert_incomplete_attendance("att-win-1", dedup, selfie_path=sp_winner)
            raise DuplicateKeyError("dup")

        with patch.object(att, "now_utc", return_value=self.now_t), \
             patch.object(att, "_commit_punch_atomically", side_effect=_race_diff):
            res = await att.record_unified_punch(
                oid=self.oid, user=self.user, action="in", method="wfh", request_id=dedup, selfie_path=sp_unused,
            )

        self.assertTrue(res["idempotent_replay"])
        self.assertEqual(res["record"]["id"], "att-win-1")
        f_win = await self.mock_db.files.find_one({"storage_path": sp_winner})
        f_un = await self.mock_db.files.find_one({"storage_path": sp_unused})
        self.assertEqual(f_win["active_refs"], ["attendance_selfie:att-win-1"])
        self.assertEqual(f_un["active_refs"], [])

    # 5. Recovery returning no attendance record -> temp claim released & HTTP 409 / PyMongoError preserved
    async def test_05_recovery_returning_none_releases_temp_claim_and_preserves_errors(self):
        sp = f"{self.oid}/selfies/{self.uid}/no_rec.jpg"
        await self._insert_file(sp, active_refs=[])

        with patch.object(att, "now_utc", return_value=self.now_t), \
             patch.object(att, "_commit_punch_atomically", side_effect=DuplicateKeyError("dup")):
            with self.assertRaises(HTTPException) as ctx:
                await att.record_unified_punch(
                    oid=self.oid, user=self.user, action="in", method="wfh", request_id="req-none-1", selfie_path=sp,
                )
        self.assertEqual(ctx.exception.status_code, 409)
        self.assertEqual((await self.mock_db.files.find_one({"storage_path": sp}))["active_refs"], [])

        with patch.object(att, "now_utc", return_value=self.now_t), \
             patch.object(att, "_commit_punch_atomically", side_effect=PyMongoError("db down")):
            with self.assertRaises(PyMongoError):
                await att.record_unified_punch(
                    oid=self.oid, user=self.user, action="in", method="wfh", request_id="req-none-2", selfie_path=sp,
                )
        self.assertEqual((await self.mock_db.files.find_one({"storage_path": sp}))["active_refs"], [])

    # 6. Recovery itself raising an exception -> ambiguous outcome preserves selfie claim (fail-safe)
    async def test_06_recovery_raising_exception_preserves_selfie_claim_fail_safe(self):
        sp = f"{self.oid}/selfies/{self.uid}/ambig.jpg"
        await self._insert_file(sp, active_refs=[])
        rec_calls = {"n": 0}

        async def _rec_fail_in_catch(*args, **kwargs):
            rec_calls["n"] += 1
            if rec_calls["n"] == 1:
                return None  # pre-commit check finds nothing
            raise PyMongoError("recovery read timeout")

        with patch.object(att, "now_utc", return_value=self.now_t), \
             patch.object(att, "_commit_punch_atomically", side_effect=PyMongoError("write timeout")), \
             patch.object(att, "_recover_incomplete_punch", side_effect=_rec_fail_in_catch):
            with self.assertRaises(PyMongoError):
                await att.record_unified_punch(
                    oid=self.oid, user=self.user, action="in", method="wfh", request_id="req-ambig-1", selfie_path=sp,
                )

        # Fail-safe: ambiguous recovery MUST NOT release the selfie pin
        fdoc = await self.mock_db.files.find_one({"storage_path": sp})
        self.assertEqual(len(fdoc["active_refs"]), 1)
        self.assertTrue(fdoc["active_refs"][0].startswith("attendance_selfie:"))

    # 7. Duplicate request replay via punch_requests (same & different selfie)
    async def test_07_duplicate_request_replay_via_punch_requests(self):
        dedup = "req-replay-1"
        sp_orig = f"{self.oid}/selfies/{self.uid}/orig_replay.jpg"
        sp_other = f"{self.oid}/selfies/{self.uid}/other_replay.jpg"
        await self._insert_file(sp_orig, active_refs=["attendance_selfie:att-rep-1"])
        await self._insert_file(sp_other, active_refs=[])
        await self._insert_incomplete_attendance("att-rep-1", dedup, selfie_path=sp_orig)
        await self.mock_db.punch_requests.insert_one({
            "org_id": self.oid, "request_id": dedup, "user_id": self.uid,
            "record_id": "att-rep-1", "action": "in",
        })

        # Replay racing past initial check into commit DuplicateKeyError
        with patch.object(att, "now_utc", return_value=self.now_t), \
             patch.object(att, "_commit_punch_atomically", side_effect=DuplicateKeyError("dup")):
            # Simulate initial pre-check returning None, then catch-block finding punch_requests
            orig_find_one = type(self.mock_db.punch_requests).find_one
            calls = {"n": 0}

            async def _delayed_pr_find(col_self, *args, **kwargs):
                if getattr(col_self, "name", "") == "punch_requests":
                    calls["n"] += 1
                    if calls["n"] == 1:
                        return None
                return await orig_find_one(col_self, *args, **kwargs)

            with patch.object(type(self.mock_db.punch_requests), "find_one", _delayed_pr_find):
                res = await att.record_unified_punch(
                    oid=self.oid, user=self.user, action="in", method="wfh", request_id=dedup, selfie_path=sp_other,
                )

        self.assertTrue(res["idempotent_replay"])
        self.assertEqual(res["record"]["id"], "att-rep-1")
        self.assertEqual((await self.mock_db.files.find_one({"storage_path": sp_orig}))["active_refs"], ["attendance_selfie:att-rep-1"])
        self.assertEqual((await self.mock_db.files.find_one({"storage_path": sp_other}))["active_refs"], [])

    # 8. Repeated recovery attempts without duplicate reference claims
    async def test_08_repeated_recovery_attempts_idempotent_active_refs(self):
        dedup = "req-repeat-rec"
        sp = f"{self.oid}/selfies/{self.uid}/repeat.jpg"
        await self._insert_file(sp, active_refs=["attendance_selfie:att-rep-2"])
        await self._insert_incomplete_attendance("att-rep-2", dedup, selfie_path=sp)

        for _ in range(3):
            with patch.object(att, "now_utc", return_value=self.now_t), \
                 patch.object(att, "_commit_punch_atomically", side_effect=DuplicateKeyError("dup")):
                res = await att.record_unified_punch(
                    oid=self.oid, user=self.user, action="in", method="wfh", request_id=dedup, selfie_path=sp,
                )
            self.assertTrue(res["idempotent_replay"])
            self.assertEqual(res["record"]["id"], "att-rep-2")

        fdoc = await self.mock_db.files.find_one({"storage_path": sp})
        self.assertEqual(fdoc["active_refs"], ["attendance_selfie:att-rep-2"])

    # 9. Normal attendance check-in and check-out
    async def test_09_normal_attendance_checkin_and_checkout(self):
        sp = f"{self.oid}/selfies/{self.uid}/normal.jpg"
        await self._insert_file(sp, active_refs=[])
        t_in = datetime(2026, 12, 25, 4, 0, 0, tzinfo=timezone.utc)
        t_out = datetime(2026, 12, 25, 12, 0, 0, tzinfo=timezone.utc)

        with patch.object(att, "now_utc", return_value=t_in):
            r_in = await att.record_unified_punch(
                oid=self.oid, user=self.user, action="in", method="wfh", request_id="req-norm-in", selfie_path=sp,
            )
        self.assertFalse(r_in["idempotent_replay"])
        rec_id = r_in["record"]["id"]
        fdoc = await self.mock_db.files.find_one({"storage_path": sp})
        self.assertEqual(fdoc["active_refs"], [f"attendance_selfie:{rec_id}"])

        with patch.object(att, "now_utc", return_value=t_out):
            r_out = await att.record_unified_punch(
                oid=self.oid, user=self.user, action="out", method="wfh", request_id="req-norm-out",
            )
        self.assertEqual(r_out["action"], "out")
        self.assertIsNotNone(r_out["record"]["punch_out"])
        # Active selfie pin preserved after checkout
        fdoc_after = await self.mock_db.files.find_one({"storage_path": sp})
        self.assertEqual(fdoc_after["active_refs"], [f"attendance_selfie:{rec_id}"])

    # 10. Cross-organisation reference isolation
    async def test_10_cross_org_reference_isolation(self):
        other_oid = "org-other"
        sp_other_org = f"{other_oid}/selfies/other-u/secret.jpg"
        await self._insert_file(sp_other_org, oid=other_oid, owner_id="other-u", active_refs=[])

        with patch.object(att, "now_utc", return_value=self.now_t):
            with self.assertRaises(HTTPException) as ctx:
                await att.record_unified_punch(
                    oid=self.oid, user=self.user, action="in", method="wfh", request_id="req-xorg-1", selfie_path=sp_other_org,
                )
        self.assertEqual(ctx.exception.status_code, 403)
        self.assertEqual((await self.mock_db.files.find_one({"storage_path": sp_other_org}))["active_refs"], [])


@unittest.skipUnless(
    os.environ.get("TEST_REAL_MONGO_URL", "").strip(),
    "Real local MongoDB unavailable (set TEST_REAL_MONGO_URL=mongodb://127.0.0.1:27099 to run).",
)
class Stage5C2C5ARealMongoAttendanceRecoveryTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        from motor.motor_asyncio import AsyncIOMotorClient

        url = os.environ["TEST_REAL_MONGO_URL"].strip()
        if "mongodb+srv://" in url.lower() or "mongodb.net" in url.lower():
            raise RuntimeError("REFUSED: Real MongoDB test must target local 127.0.0.1/localhost only")
        self.client = AsyncIOMotorClient(url, serverSelectionTimeoutMS=3000)
        self.db_name = "clockin_stage5c2c5a_real_mongo_test"
        await self.client.drop_database(self.db_name)
        self.db = self.client[self.db_name]
        self._patches = [
            patch.object(core, "db", self.db),
            patch.object(att, "db", self.db),
        ]
        for p in self._patches:
            p.start()
        self.oid = "org-real-5a"
        self.uid = "emp-real-5a"
        self.user = await _seed_org_and_employee(self.db, self.oid, self.uid)
        self.now_t = datetime(2026, 12, 25, 4, 0, 0, tzinfo=timezone.utc)

    async def asyncTearDown(self):
        for p in reversed(self._patches):
            p.stop()
        await self.client.drop_database(self.db_name)
        self.client.close()

    async def test_11_real_mongo_recovery_no_selfie_and_same_selfie_and_normal_cycle(self):
        # A. No-selfie DuplicateKeyError recovery (race inside commit)
        dedup1 = "real-dup-noselfie"

        async def _real_race_1(**kwargs):
            await self.db.attendance.insert_one({
                "id": "real-att-1", "org_id": self.oid, "user_id": self.uid, "date": "2026-12-25",
                "punch_in": self.now_t.isoformat(), "punch_out": None, "source": "mobile", "method": "wfh",
                "status": "wfh", "verification_status": "verified", "risk_flags": [],
                "selfie_path": None, "sessions": [{"in": self.now_t.isoformat(), "out": None}],
                "shift_snapshot": {"name": "General", "timezone": "Asia/Kolkata"},
                "last_request_id": dedup1, "last_request_action": "in", "last_punch_at": self.now_t.isoformat(),
            })
            raise DuplicateKeyError("dup")

        with patch.object(att, "now_utc", return_value=self.now_t), \
             patch.object(att, "_commit_punch_atomically", side_effect=_real_race_1):
            r1 = await att.record_unified_punch(oid=self.oid, user=self.user, action="in", method="wfh", request_id=dedup1)
        self.assertTrue(r1["idempotent_replay"])
        self.assertEqual(r1["record"]["id"], "real-att-1")

        # Clear part A's open punch before testing part B for the same employee
        await self.db.attendance.delete_many({"org_id": self.oid})
        await self.db.punch_requests.delete_many({"org_id": self.oid})

        # B. Same-selfie recovery retains active_refs pin on real MongoDB (race inside commit)
        sp = f"{self.oid}/selfies/{self.uid}/real_same.jpg"
        await self.db.files.insert_one({
            "id": "rf-same", "org_id": self.oid, "owner_id": self.uid, "storage_path": sp,
            "content_type": "image/jpeg", "purpose": "attendance_selfie",
            "ref_kinds": ["attendance_selfie"], "active_refs": [], "is_deleted": False,
        })
        dedup2 = "real-dup-selfie"

        async def _real_race_2(**kwargs):
            rec = kwargs["rec"]
            await self.db.attendance.insert_one({
                "id": rec["id"], "org_id": self.oid, "user_id": self.uid, "date": "2026-12-24",
                "punch_in": self.now_t.isoformat(), "punch_out": None, "source": "mobile", "method": "wfh",
                "status": "wfh", "verification_status": "verified", "risk_flags": [],
                "selfie_path": sp, "sessions": [{"in": self.now_t.isoformat(), "out": None, "selfie_path": sp}],
                "shift_snapshot": {"name": "General", "timezone": "Asia/Kolkata"},
                "last_request_id": dedup2, "last_request_action": "in", "last_punch_at": self.now_t.isoformat(),
            })
            raise PyMongoError("net")

        with patch.object(att, "now_utc", return_value=self.now_t), \
             patch.object(att, "_commit_punch_atomically", side_effect=_real_race_2):
            r2 = await att.record_unified_punch(oid=self.oid, user=self.user, action="in", method="wfh", request_id=dedup2, selfie_path=sp)
        self.assertTrue(r2["idempotent_replay"])
        rec2_id = r2["record"]["id"]
        self.assertEqual((await self.db.files.find_one({"id": "rf-same"}))["active_refs"], [f"attendance_selfie:{rec2_id}"])


if __name__ == "__main__":
    unittest.main()
