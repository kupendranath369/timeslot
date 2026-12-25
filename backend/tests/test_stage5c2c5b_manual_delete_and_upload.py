"""
Stage 5C.2C.5B — Manual File Deletion & Upload Failure Safety Hardening Tests.

Covers:
1. Authorization & file reference protection (selfie, expense receipt, leave, helpdesk,
   HR/org admin on referenced file, cross-org, unauthorized same-org, legitimate unreferenced,
   legacy file missing active_refs).
2. Concurrency (claim wins before delete, delete quarantine wins before claim, simultaneous
   deletions, repeated deletion & recovery idempotency).
3. Deletion recovery (crash after quarantine, crash after delete_attempted, timeout/ambiguous,
   403 permission failure, object absent after delete attempt, physical delete + DB update failure).
4. Upload recovery (normal upload, storage failure, confirmed DB metadata failure, ambiguous DB
   write where metadata exists, DB unavailable during confirmation, repeated uploads, safe orphan).
5. Real MongoDB 7.0.50 integration tests (atomic claim vs quarantine, concurrent deletes, legacy
   protection, recovery idempotency, upload metadata failure & ambiguous outcomes).
"""
from __future__ import annotations

import asyncio
import io
import os
import sys
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch

from fastapi import HTTPException, UploadFile
from mongomock_motor import AsyncMongoMockClient

BACKEND_DIR = Path(__file__).resolve().parent.parent
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

import core  # noqa: E402
import server as srv  # noqa: E402
import storage as st  # noqa: E402
from routers import privacy_monitoring as pm  # noqa: E402


class _FakeStorage5B:
    def __init__(
        self,
        objects: dict[str, bytes] | None = None,
        fail_put: bool = False,
        fail_delete_exc: dict[str, Exception] | None = None,
        fail_exists_exc: dict[str, Exception] | None = None,
    ):
        self.objects: dict[str, bytes] = dict(objects or {})
        self.fail_put = fail_put
        self.fail_delete_exc: dict[str, Exception] = dict(fail_delete_exc or {})
        self.fail_exists_exc: dict[str, Exception] = dict(fail_exists_exc or {})
        self.put_calls: list[str] = []
        self.delete_calls: list[str] = []
        self.exists_calls: list[str] = []

    def put_bytes(self, key: str, data: bytes, content_type: str) -> dict:
        self.put_calls.append(key)
        if self.fail_put:
            raise ConnectionError("Simulated R2 upload failure")
        self.objects[key] = data
        return {"path": key, "size": len(data), "backend": "r2"}

    def exists(self, key: str) -> bool:
        self.exists_calls.append(key)
        if key in self.fail_exists_exc:
            raise self.fail_exists_exc[key]
        return key in self.objects

    def delete(self, key: str) -> bool:
        self.delete_calls.append(key)
        if key in self.fail_delete_exc:
            raise self.fail_delete_exc[key]
        if key not in self.objects:
            err = RuntimeError("NoSuchKey")
            err.response = {"Error": {"Code": "NoSuchKey"}, "ResponseMetadata": {"HTTPStatusCode": 404}}
            raise err
        del self.objects[key]
        return True


def _perm_error() -> Exception:
    err = RuntimeError("AccessDenied")
    err.response = {"Error": {"Code": "AccessDenied"}, "ResponseMetadata": {"HTTPStatusCode": 403}}
    return err


class Stage5C2C5BManualDeleteAndUploadTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.mock_client = AsyncMongoMockClient()
        self.mock_db = self.mock_client["ClockIn_Stage5C2C5B_Test"]
        self._patches = [
            patch.object(core, "db", self.mock_db),
            patch.object(srv, "db", self.mock_db),
            patch.object(pm, "db", self.mock_db),
        ]
        for p in self._patches:
            p.start()

        self.oid = "org-a"
        self.emp1 = {"id": "u-emp-1", "org_id": "org-a", "role": "employee", "name": "Emp 1"}
        self.emp2 = {"id": "u-emp-2", "org_id": "org-a", "role": "employee", "name": "Emp 2"}
        self.hr = {"id": "u-hr-1", "org_id": "org-a", "role": "hr_admin", "name": "HR 1"}
        self.org_admin = {"id": "u-admin-1", "org_id": "org-a", "role": "org_admin", "name": "Admin 1"}
        self.other_org_admin = {"id": "u-other-1", "org_id": "org-b", "role": "org_admin", "name": "Other Admin"}
        self.now_t = datetime(2026, 12, 25, 10, 0, 0, tzinfo=timezone.utc)

    async def asyncTearDown(self):
        for p in reversed(self._patches):
            p.stop()
        self.mock_client.close()

    async def _seed_file(self, path: str, *, owner_id: str = "u-emp-1", oid: str = "org-a", active_refs=None, extra=None):
        doc = {
            "id": f"f-{path.rsplit('/', 1)[-1]}",
            "org_id": oid,
            "owner_id": owner_id,
            "storage_path": path,
            "content_type": "image/jpeg",
            "is_deleted": False,
            "created_at": self.now_t.isoformat(),
        }
        if active_refs is not None:
            doc["active_refs"] = list(active_refs)
        if extra:
            doc.update(extra)
        await self.mock_db.files.insert_one(doc)
        return doc

    # ── 1. Authorization & Active Reference Protection ───────────────────────

    async def test_01_employee_cannot_delete_actively_referenced_selfie_or_receipt(self):
        p_selfie = "org-a/selfies/u-emp-1/active_selfie.jpg"
        p_receipt = "org-a/receipts/u-emp-1/active_receipt.jpg"
        await self._seed_file(p_selfie, active_refs=["attendance_selfie:att-1"])
        await self._seed_file(p_receipt, active_refs=["expense_receipt:clm-1"])
        store = _FakeStorage5B(objects={p_selfie: b"img1", p_receipt: b"img2"})

        with patch.object(srv, "get_storage", return_value=store), patch.object(srv, "now_utc", return_value=self.now_t):
            for p in (p_selfie, p_receipt):
                with self.assertRaises(HTTPException) as ctx:
                    await srv.delete_uploaded_file(p, user=self.emp1)
                self.assertEqual(ctx.exception.status_code, 409)

        self.assertEqual(store.delete_calls, [])
        self.assertIn(p_selfie, store.objects)
        self.assertIn(p_receipt, store.objects)
        self.assertFalse((await self.mock_db.files.find_one({"storage_path": p_selfie}))["is_deleted"])
        self.assertFalse((await self.mock_db.files.find_one({"storage_path": p_receipt}))["is_deleted"])

    async def test_02_hrms_attachments_and_hr_org_admin_blocked_when_referenced(self):
        cases = [
            ("org-a/receipts/u-emp-1/leave.pdf", "leaves", {"id": "lv-1", "org_id": "org-a", "attachment_url": "org-a/receipts/u-emp-1/leave.pdf"}),
            ("org-a/receipts/u-emp-1/helpdesk.pdf", "helpdesk_tickets", {"id": "hd-1", "org_id": "org-a", "attachment_url": "org-a/receipts/u-emp-1/helpdesk.pdf"}),
            ("org-a/receipts/u-emp-1/task.pdf", "tasks", {"id": "tk-1", "org_id": "org-a", "attachment_url": "/api/files/org-a/receipts/u-emp-1/task.pdf"}),
            ("org-a/receipts/u-emp-1/support.pdf", "support_tickets", {"id": "sp-1", "org_id": "org-a", "attachment_url": "org-a/receipts/u-emp-1/support.pdf"}),
        ]
        objs = {}
        for path, col_name, rec in cases:
            # Legacy record style: NO active_refs field on db.files, only live collection reference!
            await self._seed_file(path, active_refs=None)
            await self.mock_db[col_name].insert_one(rec)
            objs[path] = b"%PDF-1.4"

        store = _FakeStorage5B(objects=objs)
        with patch.object(srv, "get_storage", return_value=store), patch.object(srv, "now_utc", return_value=self.now_t):
            for path, _, _ in cases:
                for actor in (self.emp1, self.hr, self.org_admin):
                    with self.assertRaises(HTTPException) as ctx:
                        await srv.delete_uploaded_file(path, user=actor)
                    self.assertEqual(ctx.exception.status_code, 409)
                    fdoc = await self.mock_db.files.find_one({"storage_path": path})
                    self.assertFalse(fdoc["is_deleted"])
                    self.assertNotIn("purge_state", fdoc)

        self.assertEqual(store.delete_calls, [])

    async def test_03_cross_org_404_unauthorized_same_org_403_and_legitimate_unreferenced_delete(self):
        p_ok = "org-a/receipts/u-emp-1/unreferenced.jpg"
        await self._seed_file(p_ok, active_refs=[])
        store = _FakeStorage5B(objects={p_ok: b"data"})

        with patch.object(srv, "get_storage", return_value=store), patch.object(srv, "now_utc", return_value=self.now_t):
            # Cross-org returns 404 (does not leak existence or delete)
            with self.assertRaises(HTTPException) as c_xorg:
                await srv.delete_uploaded_file(p_ok, user=self.other_org_admin)
            self.assertEqual(c_xorg.exception.status_code, 404)

            # Unauthorized same-org employee returns 403
            with self.assertRaises(HTTPException) as c_unauth:
                await srv.delete_uploaded_file(p_ok, user=self.emp2)
            self.assertEqual(c_unauth.exception.status_code, 403)

            # Owner legitimately deletes unreferenced file
            res = await srv.delete_uploaded_file(p_ok, user=self.emp1)
            self.assertTrue(res["ok"])
            self.assertNotIn(p_ok, store.objects)
            fdoc = await self.mock_db.files.find_one({"storage_path": p_ok})
            self.assertTrue(fdoc["is_deleted"])
            self.assertEqual(fdoc["purge_state"], "deleted_confirmed")
            self.assertTrue(fdoc["r2_deleted_confirmed"])

            # Repeated delete is idempotent
            res2 = await srv.delete_uploaded_file(p_ok, user=self.emp1)
            self.assertTrue(res2["ok"])
            self.assertTrue(res2.get("already_deleted"))

    # ── 2. Concurrency (Claim vs Delete Quarantine & Simultaneous Deletes) ───

    async def test_04_concurrency_claim_vs_manual_delete_and_simultaneous_deletes(self):
        # A. Claim wins before delete -> delete rejected with 409
        p_cfirst = "org-a/receipts/u-emp-1/claim_first.jpg"
        await self._seed_file(p_cfirst, active_refs=[])
        await st.claim_internal_file_reference(self.mock_db, "org-a", p_cfirst, ref_kind="expense_receipt", ref_id="c-win")
        store = _FakeStorage5B(objects={p_cfirst: b"x"})
        with patch.object(srv, "get_storage", return_value=store), patch.object(srv, "now_utc", return_value=self.now_t):
            with self.assertRaises(HTTPException) as ctx:
                await srv.delete_uploaded_file(p_cfirst, user=self.emp1)
            self.assertEqual(ctx.exception.status_code, 409)
        self.assertIn(p_cfirst, store.objects)

        # B. Delete quarantine wins before claim -> claim rejected with 409
        p_qfirst = "org-a/receipts/u-emp-1/quar_first.jpg"
        await self._seed_file(
            p_qfirst,
            active_refs=[],
            extra={
                "is_deleted": True,
                "purge_state": "quarantined",
                "purge_quarantine_token": "tok-active",
                "purge_quarantine_expires_at": (self.now_t + timedelta(minutes=5)).isoformat(),
            },
        )
        with self.assertRaises(HTTPException) as ctx_clm:
            await st.claim_internal_file_reference(self.mock_db, "org-a", p_qfirst, ref_kind="expense_receipt", ref_id="c-late")
        self.assertEqual(ctx_clm.exception.status_code, 409)

        # Active quarantine also rejects concurrent second delete with 409
        with patch.object(srv, "get_storage", return_value=store), patch.object(srv, "now_utc", return_value=self.now_t):
            with self.assertRaises(HTTPException) as ctx_del2:
                await srv.delete_uploaded_file(p_qfirst, user=self.emp1)
            self.assertEqual(ctx_del2.exception.status_code, 409)

    # ── 3. Deletion Crash Recovery & Storage Failure Classification ──────────

    async def test_05_deletion_recovery_crash_states_timeout_permission_and_db_fail_after_delete(self):
        past_exp = (self.now_t - timedelta(minutes=15)).isoformat()

        # A. Crash AFTER quarantine (before delete_attempted) -> recovered cleanly & deleted on retry
        p_cq = "org-a/receipts/u-emp-1/crash_quar.jpg"
        await self._seed_file(
            p_cq, active_refs=[],
            extra={"is_deleted": True, "deleted_reason": "manual_delete", "purge_state": "quarantined",
                   "purge_quarantine_token": "dead-1", "purge_quarantine_expires_at": past_exp},
        )
        st_a = _FakeStorage5B(objects={p_cq: b"data"})
        with patch.object(srv, "get_storage", return_value=st_a), patch.object(srv, "now_utc", return_value=self.now_t):
            r_a = await srv.delete_uploaded_file(p_cq, user=self.emp1)
        self.assertTrue(r_a["ok"])
        self.assertNotIn(p_cq, st_a.objects)
        self.assertEqual((await self.mock_db.files.find_one({"storage_path": p_cq}))["purge_state"], "deleted_confirmed")

        # B. Crash AFTER delete_attempted when object is already absent -> finalized to deleted_confirmed
        p_da = "org-a/receipts/u-emp-1/crash_da_absent.jpg"
        await self._seed_file(
            p_da, active_refs=[],
            extra={"is_deleted": True, "deleted_reason": "manual_delete", "purge_state": "delete_attempted",
                   "purge_quarantine_token": "dead-2", "purge_quarantine_expires_at": past_exp},
        )
        st_b = _FakeStorage5B(objects={})
        with patch.object(srv, "get_storage", return_value=st_b), patch.object(srv, "now_utc", return_value=self.now_t):
            r_b = await srv.delete_uploaded_file(p_da, user=self.emp1)
        self.assertTrue(r_b["ok"])
        self.assertIn(p_da, st_b.exists_calls)
        self.assertEqual((await self.mock_db.files.find_one({"storage_path": p_da}))["purge_state"], "deleted_confirmed")

        # C. Storage timeout AND 403 permission failure -> uncertain_r2_state (503, kept quarantined!)
        for tag, exc_obj in (("timeout", TimeoutError("R2 timeout")), ("perm403", _perm_error())):
            p_err = f"org-a/receipts/u-emp-1/err_{tag}.jpg"
            await self._seed_file(p_err, active_refs=[])
            st_e = _FakeStorage5B(objects={p_err: b"x"}, fail_delete_exc={p_err: exc_obj}, fail_exists_exc={p_err: exc_obj})
            with patch.object(srv, "get_storage", return_value=st_e), patch.object(srv, "now_utc", return_value=self.now_t):
                with self.assertRaises(HTTPException) as ctx_e:
                    await srv.delete_uploaded_file(p_err, user=self.emp1)
                self.assertEqual(ctx_e.exception.status_code, 503)
            f_e = await self.mock_db.files.find_one({"storage_path": p_err})
            self.assertEqual(f_e["purge_state"], "uncertain_r2_state")
            self.assertTrue(f_e["is_deleted"])
            # New writers MUST be blocked while uncertain
            with self.assertRaises(HTTPException) as ctx_blk:
                await st.claim_internal_file_reference(self.mock_db, "org-a", p_err, ref_kind="expense_receipt", ref_id="c-u")
            self.assertEqual(ctx_blk.exception.status_code, 409)

        # D. Successful physical deletion followed by DB finalize failure -> stays delete_attempted, next retry confirms
        p_dbfail = "org-a/receipts/u-emp-1/db_fail_after_del.jpg"
        await self._seed_file(p_dbfail, active_refs=[])
        st_d = _FakeStorage5B(objects={p_dbfail: b"data"})
        orig_upd = type(self.mock_db.files).update_one
        upd_n = {"n": 0}

        async def _fail_finalize_upd(col_self, *args, **kwargs):
            if getattr(col_self, "name", "") == "files":
                upd_n["n"] += 1
                if upd_n["n"] == 2:  # 1st update_one is delete_attempted; 2nd is deleted_confirmed
                    raise RuntimeError("DB disconnect after physical delete")
            return await orig_upd(col_self, *args, **kwargs)

        with patch.object(srv, "get_storage", return_value=st_d), \
             patch.object(srv, "now_utc", return_value=self.now_t), \
             patch.object(type(self.mock_db.files), "update_one", _fail_finalize_upd):
            with self.assertRaises(RuntimeError):
                await srv.delete_uploaded_file(p_dbfail, user=self.emp1)

        self.assertNotIn(p_dbfail, st_d.objects)
        f_mid = await self.mock_db.files.find_one({"storage_path": p_dbfail})
        self.assertEqual(f_mid["purge_state"], "delete_attempted")
        self.assertTrue(f_mid["is_deleted"])

        # After quarantine expiry, retry reconciles via exists()==False -> deleted_confirmed
        later_t = self.now_t + timedelta(minutes=15)
        with patch.object(srv, "get_storage", return_value=st_d), patch.object(srv, "now_utc", return_value=later_t):
            r_rec = await srv.delete_uploaded_file(p_dbfail, user=self.emp1)
        self.assertTrue(r_rec["ok"])
        self.assertEqual((await self.mock_db.files.find_one({"storage_path": p_dbfail}))["purge_state"], "deleted_confirmed")

    # ── 4. Upload Failure Safety & Recovery ──────────────────────────────────

    async def test_06_upload_normal_storage_fail_confirmed_db_fail_ambiguous_and_repeated(self):
        def _jpeg_upload(name="pic.jpg"):
            return UploadFile(filename=name, file=io.BytesIO(b"\xff\xd8\xff\xe0JPEGDATA"), headers={"content-type": "image/jpeg"})

        # A. Normal successful upload + repeated upload gets unique key (never overwrites prior)
        st_ok = _FakeStorage5B()
        with patch.object(srv, "get_storage", return_value=st_ok), patch.object(srv, "now_utc", return_value=self.now_t):
            u1 = await srv.upload(file=_jpeg_upload("a.jpg"), purpose="attendance_selfie", user=self.emp1)
            u2 = await srv.upload(file=_jpeg_upload("a.jpg"), purpose="attendance_selfie", user=self.emp1)
        self.assertNotEqual(u1["path"], u2["path"])
        self.assertIn(u1["path"], st_ok.objects)
        self.assertIn(u2["path"], st_ok.objects)
        f1 = await self.mock_db.files.find_one({"storage_path": u1["path"]})
        self.assertEqual(f1["active_refs"], [])
        self.assertEqual(f1["purpose"], "attendance_selfie")

        # B. Storage upload failure -> no DB metadata created
        st_fail = _FakeStorage5B(fail_put=True)
        cnt_before = await self.mock_db.files.count_documents({})
        with patch.object(srv, "get_storage", return_value=st_fail):
            with self.assertRaises(ConnectionError):
                await srv.upload(file=_jpeg_upload(), purpose=None, user=self.emp1)
        self.assertEqual(await self.mock_db.files.count_documents({}), cnt_before)

        # C. Confirmed MongoDB metadata insert failure -> compensating delete cleans orphan!
        st_comp = _FakeStorage5B()
        orig_ins = type(self.mock_db.files).insert_one

        async def _fail_files_ins(col_self, *args, **kwargs):
            if getattr(col_self, "name", "") == "files":
                raise RuntimeError("Simulated DB insert failure")
            return await orig_ins(col_self, *args, **kwargs)

        with patch.object(srv, "get_storage", return_value=st_comp), \
             patch.object(type(self.mock_db.files), "insert_one", _fail_files_ins):
            with self.assertRaises(RuntimeError):
                await srv.upload(file=_jpeg_upload(), purpose=None, user=self.emp1)
        # Object was uploaded, confirmed absent in DB, and cleanly deleted (0 orphans left!)
        self.assertEqual(len(st_comp.put_calls), 1)
        self.assertEqual(st_comp.delete_calls, st_comp.put_calls)
        self.assertEqual(len(st_comp.objects), 0)

        # D. Ambiguous DB write where metadata ACTUALLY committed -> object NOT deleted, returned safely!
        st_amb = _FakeStorage5B()

        async def _commit_then_raise(col_self, doc, *args, **kwargs):
            res = await orig_ins(col_self, doc, *args, **kwargs)
            if getattr(col_self, "name", "") == "files":
                raise RuntimeError("Network drop after DB commit ack")
            return res

        with patch.object(srv, "get_storage", return_value=st_amb), \
             patch.object(type(self.mock_db.files), "insert_one", _commit_then_raise):
            u_amb = await srv.upload(file=_jpeg_upload(), purpose=None, user=self.emp1)
        self.assertIn(u_amb["path"], st_amb.objects)
        self.assertEqual(st_amb.delete_calls, [])
        self.assertIsNotNone(await self.mock_db.files.find_one({"storage_path": u_amb["path"]}))

        # E. DB completely unavailable during confirmation -> object preserved (NOT blindly deleted!)
        st_unavail = _FakeStorage5B()
        orig_find = type(self.mock_db.files).find_one

        async def _fail_files_find(col_self, *args, **kwargs):
            if getattr(col_self, "name", "") == "files":
                raise ConnectionError("MongoDB unreachable during confirmation")
            return await orig_find(col_self, *args, **kwargs)

        with patch.object(srv, "get_storage", return_value=st_unavail), \
             patch.object(type(self.mock_db.files), "insert_one", _fail_files_ins), \
             patch.object(type(self.mock_db.files), "find_one", _fail_files_find):
            with self.assertRaises(RuntimeError):
                await srv.upload(file=_jpeg_upload(), purpose=None, user=self.emp1)
        # Because DB confirmation failed, object MUST be preserved safely!
        self.assertEqual(st_unavail.delete_calls, [])
        self.assertEqual(len(st_unavail.objects), 1)

    # ── 5. Stage 5C.2C.5D: R-1 Delayed Deletion Safety & R-2 Ambiguous Uploads ─

    async def test_08_r1_delayed_worker_after_delete_attempted_never_restores_availability(self):
        past_exp = (self.now_t - timedelta(minutes=15)).isoformat()

        # A. Object STILL exists in storage after `delete_attempted` & lease expiry (delayed Worker A).
        # Recovery MUST NOT restore `is_deleted: False`; instead it completes deletion safely so a
        # concurrent writer can NEVER claim an object that delayed Worker A may still delete!
        p_del_still = "org-a/receipts/u-emp-1/delayed_worker_still_exists.jpg"
        await self._seed_file(
            p_del_still, active_refs=[],
            extra={"is_deleted": True, "deleted_reason": "manual_delete", "purge_state": "delete_attempted",
                   "purge_quarantine_token": "delayed-wA", "purge_quarantine_expires_at": past_exp},
        )
        st_still = _FakeStorage5B(objects={p_del_still: b"payload"})

        # Concurrent writer attempting to claim during/after recovery MUST be blocked with HTTP 409
        async def _try_claim():
            try:
                await st.claim_internal_file_reference(self.mock_db, "org-a", p_del_still, ref_kind="expense_receipt", ref_id="c-race")
                return "claimed"
            except HTTPException as exc:
                return f"http_{exc.status_code}"

        async def _try_recover():
            with patch.object(srv, "get_storage", return_value=st_still), patch.object(srv, "now_utc", return_value=self.now_t):
                return await srv.delete_uploaded_file(p_del_still, user=self.emp1)

        rec_out, claim_out = await asyncio.gather(_try_recover(), _try_claim())
        self.assertTrue(rec_out["ok"])
        self.assertEqual(claim_out, "http_409")
        self.assertNotIn(p_del_still, st_still.objects)
        fdoc = await self.mock_db.files.find_one({"storage_path": p_del_still})
        self.assertEqual(fdoc["purge_state"], "deleted_confirmed")
        self.assertTrue(fdoc["is_deleted"])

        # Repeated recovery is idempotent (no errors, no extra delete calls)
        with patch.object(srv, "get_storage", return_value=st_still), patch.object(srv, "now_utc", return_value=self.now_t):
            rec_repeat = await srv.delete_uploaded_file(p_del_still, user=self.emp1)
        self.assertTrue(rec_repeat["ok"])
        self.assertTrue(rec_repeat.get("already_deleted"))
        self.assertEqual(len(st_still.delete_calls), 1)

        # B. Object STILL exists after `delete_attempted`, AND retry delete times out -> stays uncertain_r2_state (NEVER restored!)
        p_unc = "org-a/receipts/u-emp-1/delayed_worker_timeout.jpg"
        await self._seed_file(
            p_unc, active_refs=[],
            extra={"is_deleted": True, "deleted_reason": "manual_delete", "purge_state": "delete_attempted",
                   "purge_quarantine_token": "delayed-wB", "purge_quarantine_expires_at": past_exp},
        )
        st_to = _FakeStorage5B(objects={p_unc: b"payload"}, fail_delete_exc={p_unc: TimeoutError("R2 timeout")})
        with patch.object(srv, "get_storage", return_value=st_to), patch.object(srv, "now_utc", return_value=self.now_t):
            with self.assertRaises(HTTPException) as ctx_503:
                await srv.delete_uploaded_file(p_unc, user=self.emp1)
            self.assertEqual(ctx_503.exception.status_code, 503)
        f_unc = await self.mock_db.files.find_one({"storage_path": p_unc})
        self.assertEqual(f_unc["purge_state"], "uncertain_r2_state")
        self.assertTrue(f_unc["is_deleted"])
        with self.assertRaises(HTTPException) as ctx_blk:
            await st.claim_internal_file_reference(self.mock_db, "org-a", p_unc, ref_kind="expense_receipt", ref_id="c-blk")
        self.assertEqual(ctx_blk.exception.status_code, 409)

        # C. Quarantine where deletion was NEVER attempted (`purge_state == "quarantined"`) STILL legitimately restores!
        p_qonly = "org-a/receipts/u-emp-1/quar_only_never_deleted.jpg"
        await self._seed_file(
            p_qonly, active_refs=[],
            extra={"is_deleted": True, "deleted_reason": "manual_delete", "purge_state": "quarantined",
                   "purge_quarantine_token": "dead-qonly", "purge_quarantine_expires_at": past_exp},
        )
        f_qdoc = await self.mock_db.files.find_one({"storage_path": p_qonly})
        rec_q = await st.reconcile_file_deletion_state(self.mock_db, "org-a", f_qdoc, st_still, now_dt=self.now_t)
        self.assertEqual(rec_q, "restored")
        f_qafter = await self.mock_db.files.find_one({"storage_path": p_qonly})
        self.assertFalse(f_qafter["is_deleted"])
        self.assertNotIn("purge_state", f_qafter)

    async def test_09_r2_ambiguous_upload_timeout_empty_read_preserves_object_vs_definitive_write_error(self):
        from pymongo.errors import AutoReconnect, NetworkTimeout, WriteError

        def _jpeg_upload(name="ambig.jpg"):
            return UploadFile(filename=name, file=io.BytesIO(b"\xff\xd8\xff\xe0JPEGDATA"), headers={"content-type": "image/jpeg"})

        orig_ins = type(self.mock_db.files).insert_one

        # A. Ambiguous NetworkTimeout & AutoReconnect followed by an EMPTY initial confirmation read ->
        #    MUST preserve storage object (0 delete calls!) so a delayed primary commit stays valid!
        for amb_exc in (NetworkTimeout("primary socket timeout"), AutoReconnect("primary stepdown")):
            st_amb = _FakeStorage5B()

            async def _fail_ambiguous(col_self, doc, *args, _exc=amb_exc, **kwargs):
                if getattr(col_self, "name", "") == "files":
                    raise _exc
                return await orig_ins(col_self, doc, *args, **kwargs)

            with patch.object(srv, "get_storage", return_value=st_amb), \
                 patch.object(type(self.mock_db.files), "insert_one", _fail_ambiguous):
                with self.assertRaises(type(amb_exc)):
                    await srv.upload(file=_jpeg_upload(), purpose="attendance_selfie", user=self.emp1)

            self.assertEqual(len(st_amb.put_calls), 1)
            self.assertEqual(st_amb.delete_calls, [])  # NEVER deleted after ambiguous write!
            self.assertEqual(len(st_amb.objects), 1)

        # B. Delayed commit where metadata becomes visible on confirmation read -> returns committed path, 0 deletes
        st_delay = _FakeStorage5B()

        async def _commit_then_timeout(col_self, doc, *args, **kwargs):
            res = await orig_ins(col_self, doc, *args, **kwargs)
            if getattr(col_self, "name", "") == "files":
                raise NetworkTimeout("ack lost after commit")
            return res

        with patch.object(srv, "get_storage", return_value=st_delay), \
             patch.object(type(self.mock_db.files), "insert_one", _commit_then_timeout):
            out = await srv.upload(file=_jpeg_upload(), purpose=None, user=self.emp1)
        self.assertIn(out["path"], st_delay.objects)
        self.assertEqual(st_delay.delete_calls, [])

        # C. Definitive WriteError (explicit server rejection) -> confirmed absent -> compensating delete cleans orphan!
        st_def = _FakeStorage5B()

        async def _fail_definitive(col_self, doc, *args, **kwargs):
            if getattr(col_self, "name", "") == "files":
                raise WriteError("Document failed validation", code=121)
            return await orig_ins(col_self, doc, *args, **kwargs)

        with patch.object(srv, "get_storage", return_value=st_def), \
             patch.object(type(self.mock_db.files), "insert_one", _fail_definitive):
            with self.assertRaises(WriteError):
                await srv.upload(file=_jpeg_upload(), purpose=None, user=self.emp1)
        self.assertEqual(len(st_def.delete_calls), 1)
        self.assertEqual(len(st_def.objects), 0)


@unittest.skipUnless(
    os.environ.get("TEST_REAL_MONGO_URL", "").strip(),
    "Real local MongoDB unavailable (set TEST_REAL_MONGO_URL=mongodb://127.0.0.1:27099 to run).",
)
class Stage5C2C5BRealMongoTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        from motor.motor_asyncio import AsyncIOMotorClient

        url = os.environ["TEST_REAL_MONGO_URL"].strip()
        if "mongodb+srv://" in url.lower() or "mongodb.net" in url.lower():
            raise RuntimeError("REFUSED: Real MongoDB test must target local 127.0.0.1/localhost only")
        self.client = AsyncIOMotorClient(url, serverSelectionTimeoutMS=3000)
        self.db_name = "clockin_stage5c2c5b_real_mongo_test"
        await self.client.drop_database(self.db_name)
        self.db = self.client[self.db_name]
        self._patches = [
            patch.object(core, "db", self.db),
            patch.object(srv, "db", self.db),
            patch.object(pm, "db", self.db),
        ]
        for p in self._patches:
            p.start()
        self.emp = {"id": "u-r1", "org_id": "org-r", "role": "employee", "name": "Real Emp"}
        self.now_t = datetime(2026, 12, 25, 10, 0, 0, tzinfo=timezone.utc)

    async def asyncTearDown(self):
        for p in reversed(self._patches):
            p.stop()
        await self.client.drop_database(self.db_name)
        self.client.close()

    async def test_07_real_mongo_claim_vs_manual_delete_concurrent_deletes_legacy_and_upload(self):
        # A. 10 concurrent races: claim_internal_file_reference vs DELETE /api/files
        violations = 0
        for i in range(10):
            p = f"org-r/receipts/u-r1/race_{i}.jpg"
            await self.db.files.insert_one({
                "id": f"rf-{i}", "org_id": "org-r", "owner_id": "u-r1", "storage_path": p,
                "content_type": "image/jpeg", "is_deleted": False, "active_refs": [],
            })
            store = _FakeStorage5B(objects={p: b"bytes"})

            async def _w_del():
                with patch.object(srv, "get_storage", return_value=store), patch.object(srv, "now_utc", return_value=self.now_t):
                    try:
                        await srv.delete_uploaded_file(p, user=self.emp)
                        return "deleted"
                    except HTTPException as exc:
                        return f"http_{exc.status_code}"

            async def _w_claim():
                try:
                    await st.claim_internal_file_reference(self.db, "org-r", p, ref_kind="expense_receipt", ref_id=f"c-{i}")
                    return "claimed"
                except HTTPException as exc:
                    return f"http_{exc.status_code}"

            d_out, c_out = await asyncio.gather(_w_del(), _w_claim())
            if d_out == "deleted" and c_out == "claimed":
                violations += 1
        self.assertEqual(violations, 0)

        # B. 6 simultaneous DELETE /api/files on same unreferenced object -> exactly 1 physical delete
        p_sim = "org-r/receipts/u-r1/sim_del.jpg"
        await self.db.files.insert_one({
            "id": "rf-sim", "org_id": "org-r", "owner_id": "u-r1", "storage_path": p_sim,
            "content_type": "image/jpeg", "is_deleted": False, "active_refs": [],
        })
        st_sim = _FakeStorage5B(objects={p_sim: b"bytes"})

        async def _try_del():
            with patch.object(srv, "get_storage", return_value=st_sim), patch.object(srv, "now_utc", return_value=self.now_t):
                try:
                    return await srv.delete_uploaded_file(p_sim, user=self.emp)
                except HTTPException as exc:
                    return {"http": exc.status_code}

        sim_res = await asyncio.gather(*(_try_del() for _ in range(6)))
        self.assertEqual(len(st_sim.delete_calls), 1)
        self.assertNotIn(p_sim, st_sim.objects)
        self.assertEqual((await self.db.files.find_one({"id": "rf-sim"}))["purge_state"], "deleted_confirmed")

        # C. Legacy record (missing active_refs) referenced in attendance -> blocked with 409, record intact
        p_leg = "org-r/selfies/u-r1/legacy_att.jpg"
        await self.db.files.insert_one({
            "id": "rf-leg", "org_id": "org-r", "owner_id": "u-r1", "storage_path": p_leg,
            "content_type": "image/jpeg", "is_deleted": False,
        })
        await self.db.attendance.insert_one({
            "id": "ra-leg", "org_id": "org-r", "user_id": "u-r1", "date": "2026-12-25", "selfie_path": p_leg, "sessions": [],
        })
        st_leg = _FakeStorage5B(objects={p_leg: b"selfie"})
        with patch.object(srv, "get_storage", return_value=st_leg), patch.object(srv, "now_utc", return_value=self.now_t):
            with self.assertRaises(HTTPException) as c_leg:
                await srv.delete_uploaded_file(p_leg, user=self.emp)
            self.assertEqual(c_leg.exception.status_code, 409)
        self.assertIn(p_leg, st_leg.objects)
        self.assertEqual((await self.db.attendance.find_one({"id": "ra-leg"}))["selfie_path"], p_leg)

        # D. Upload confirmed failure vs ambiguous commit on real MongoDB
        st_up = _FakeStorage5B()
        orig_ins = type(self.db.files).insert_one

        async def _fail_ins(col_self, *args, **kwargs):
            if getattr(col_self, "name", "") == "files":
                raise RuntimeError("Confirmed insert fail")
            return await orig_ins(col_self, *args, **kwargs)

        with patch.object(srv, "get_storage", return_value=st_up), \
             patch.object(type(self.db.files), "insert_one", _fail_ins):
            with self.assertRaises(RuntimeError):
                await srv.upload(
                    file=UploadFile(filename="x.jpg", file=io.BytesIO(b"\xff\xd8\xff\xe0REAL"), headers={"content-type": "image/jpeg"}),
                    purpose=None, user=self.emp,
                )
        self.assertEqual(len(st_up.objects), 0)
        self.assertEqual(len(st_up.delete_calls), 1)

    async def test_10_real_mongo_r1_delayed_delete_and_r2_ambiguous_upload(self):
        from pymongo.errors import NetworkTimeout

        # R-1 on real MongoDB: stale `delete_attempted` with object still present MUST NOT restore availability
        past_exp = (self.now_t - timedelta(minutes=15)).isoformat()
        p_r1 = "org-r/receipts/u-r1/real_r1_delayed.jpg"
        await self.db.files.insert_one({
            "id": "rf-r1", "org_id": "org-r", "owner_id": "u-r1", "storage_path": p_r1,
            "content_type": "image/jpeg", "is_deleted": True, "deleted_reason": "manual_delete",
            "purge_state": "delete_attempted", "purge_quarantine_token": "stale-tok",
            "purge_quarantine_expires_at": past_exp, "active_refs": [],
        })
        st_r1 = _FakeStorage5B(objects={p_r1: b"realbytes"})

        async def _r1_claim():
            try:
                await st.claim_internal_file_reference(self.db, "org-r", p_r1, ref_kind="expense_receipt", ref_id="rc-1")
                return "claimed"
            except HTTPException as exc:
                return f"http_{exc.status_code}"

        async def _r1_recover():
            with patch.object(srv, "get_storage", return_value=st_r1), patch.object(srv, "now_utc", return_value=self.now_t):
                return await srv.delete_uploaded_file(p_r1, user=self.emp)

        r_rec, r_clm = await asyncio.gather(_r1_recover(), _r1_claim())
        self.assertTrue(r_rec["ok"])
        self.assertEqual(r_clm, "http_409")
        self.assertNotIn(p_r1, st_r1.objects)
        f_r1 = await self.db.files.find_one({"id": "rf-r1"})
        self.assertEqual(f_r1["purge_state"], "deleted_confirmed")
        self.assertTrue(f_r1["is_deleted"])

        # R-2 on real MongoDB: NetworkTimeout + empty initial read MUST preserve storage object
        st_r2 = _FakeStorage5B()
        orig_ins = type(self.db.files).insert_one

        async def _fail_net_to(col_self, *args, **kwargs):
            if getattr(col_self, "name", "") == "files":
                raise NetworkTimeout("real mongo simulated timeout")
            return await orig_ins(col_self, *args, **kwargs)

        with patch.object(srv, "get_storage", return_value=st_r2), \
             patch.object(type(self.db.files), "insert_one", _fail_net_to):
            with self.assertRaises(NetworkTimeout):
                await srv.upload(
                    file=UploadFile(filename="t.jpg", file=io.BytesIO(b"\xff\xd8\xff\xe0TO"), headers={"content-type": "image/jpeg"}),
                    purpose=None, user=self.emp,
                )
        self.assertEqual(st_r2.delete_calls, [])
        self.assertEqual(len(st_r2.objects), 1)


if __name__ == "__main__":
    unittest.main()
