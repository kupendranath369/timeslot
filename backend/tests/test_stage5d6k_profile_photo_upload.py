"""
Stage 5D.6K — Employee Profile Photo Upload, Safe Replacement & Privacy Tests.
"""
from __future__ import annotations

import asyncio
import io
import os
import sys
import time
import unittest
from unittest.mock import patch

import mongomock
from fastapi import HTTPException, UploadFile
from starlette.datastructures import Headers
from starlette.requests import Request

BACKEND_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
if BACKEND_DIR not in sys.path:
    sys.path.insert(0, BACKEND_DIR)

os.environ.setdefault("APP_ENV", "test")
os.environ.setdefault("JWT_SECRET", "test-stage5d6k-jwt-secret-key-minimum-32-chars!!")
os.environ.setdefault("OTP_HMAC_SECRET", "test-stage5d6k-otp-hmac-secret-minimum-32-chars!!")
os.environ.setdefault("ALLOW_LEGACY_ACTIVATION", "false")

import core  # noqa: E402
from routers import employees_ext, role_dashboards  # noqa: E402


PNG_V1 = (
    b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01"
    b"\x08\x02\x00\x00\x00\x90wS\xde\x00\x00\x00\x0cIDATx\x9cc\xf8\xcf\xc0\x00\x00"
    b"\x03\x01\x01\x00\x18\xdd\x8d\xb0\x00\x00\x00\x00IEND\xaeB`\x82"
)
JPG_V2 = b"\xff\xd8\xff\xe0\x00\x10JFIF\x00\x01\x01\x00\x00\x01\x00\x01\x00\x00\xff\xd9"
WEBP_V3 = b"RIFF\x1a\x00\x00\x00WEBPVP8 \x0e\x00\x00\x000\x01\x00\x9d\x01*\x01\x00\x01\x00"


class _AsyncColl:
    def __init__(self, sync_coll):
        self._c = sync_coll

    async def find_one(self, flt=None, proj=None, **kw):
        return self._c.find_one(flt or {}, proj, **kw)

    async def insert_one(self, doc):
        return self._c.insert_one(doc)

    async def update_one(self, flt, upd, upsert=False):
        return self._c.update_one(flt, upd, upsert=upsert)

    async def find_one_and_update(self, flt, upd, projection=None, **kw):
        return self._c.find_one_and_update(flt, upd, projection=projection, **kw)


class _AsyncDB:
    def __init__(self):
        self._client = mongomock.MongoClient()
        self._db = self._client["clockin_stage5d6k_test"]
        self._colls: dict[str, _AsyncColl] = {}

    def __getattr__(self, name: str) -> _AsyncColl:
        if name.startswith("_"):
            raise AttributeError(name)
        if name not in self._colls:
            self._colls[name] = _AsyncColl(self._db[name])
        return self._colls[name]


class _MemStorage:
    def __init__(self):
        self.objects: dict[str, bytes] = {}
        self.deleted: list[str] = []

    def put_bytes(self, key: str, raw: bytes, content_type: str):
        self.objects[key] = raw
        return {"path": key, "size": len(raw), "content_type": content_type}

    def get_bytes(self, key: str) -> bytes:
        if key not in self.objects:
            raise HTTPException(404, "Not found")
        return self.objects[key]

    def delete(self, key: str):
        self.deleted.append(key)
        self.objects.pop(key, None)


def _make_request(path: str = "/", headers: dict[str, str] | None = None, query_string: str = "") -> Request:
    raw_headers = [(k.lower().encode(), v.encode()) for k, v in (headers or {}).items()]
    scope = {
        "type": "http",
        "method": "GET",
        "path": path,
        "headers": raw_headers,
        "query_string": query_string.encode(),
        "client": ("127.0.0.1", 50000),
    }
    return Request(scope)


def _make_upload(raw: bytes, filename: str, content_type: str) -> UploadFile:
    return UploadFile(
        file=io.BytesIO(raw),
        filename=filename,
        headers=Headers({"content-type": content_type}),
    )


class Stage5D6KProfilePhotoTests(unittest.TestCase):
    def setUp(self):
        self.db = _AsyncDB()
        self.storage = _MemStorage()
        self.emp_a = {
            "id": "u-emp-a",
            "org_id": "ORG-A",
            "role": "employee",
            "name": "Alice OrgA",
            "employee_code": "A001",
            "active": True,
            "token_version": 1,
        }
        self.emp_b = {
            "id": "u-emp-b",
            "org_id": "ORG-B",
            "role": "employee",
            "name": "Bob OrgB",
            "employee_code": "B001",
            "active": True,
            "token_version": 1,
        }
        self.db._db["organisations"].insert_many([
            {"id": "ORG-A", "name": "Org A", "status": "active", "active": True},
            {"id": "ORG-B", "name": "Org B", "status": "active", "active": True},
        ])
        self.db._db["users"].insert_many([dict(self.emp_a), dict(self.emp_b)])

    def _run(self, coro):
        with (
            patch.object(core, "db", self.db),
            patch.object(employees_ext, "db", self.db),
            patch.object(role_dashboards, "db", self.db),
            patch.object(employees_ext, "get_storage", return_value=self.storage),
        ):
            return asyncio.run(coro)

    def test_01_upload_jpg_png_webp_validation_and_cross_org_privacy(self):
        async def scenario():
            # Reject invalid MIME & oversized (> 3 MB)
            with self.assertRaises(HTTPException) as ctx_mime:
                await employees_ext.upload_my_photo(
                    file=_make_upload(b"plain text", "bad.txt", "text/plain"),
                    user=self.emp_a,
                )
            self.assertEqual(ctx_mime.exception.status_code, 400)

            with self.assertRaises(HTTPException) as ctx_size:
                await employees_ext.upload_my_photo(
                    file=_make_upload(PNG_V1 + b"\x00" * (3 * 1024 * 1024 + 10), "big.png", "image/png"),
                    user=self.emp_a,
                )
            self.assertEqual(ctx_size.exception.status_code, 400)

            # Upload PNG, JPG, and WebP cleanly
            r1 = await employees_ext.upload_my_photo(
                file=_make_upload(PNG_V1, "a.png", "image/png"),
                user=self.emp_a,
            )
            self.assertTrue(r1["profile_photo_url"].startswith(f"/me/photo/{self.emp_a['id']}?v="))

            u_doc = await self.db.users.find_one({"id": self.emp_a["id"]})
            time.sleep(0.01)
            r2 = await employees_ext.upload_my_photo(
                file=_make_upload(JPG_V2, "a.jpg", "image/jpeg"),
                user=u_doc,
            )
            self.assertNotEqual(r1["profile_photo_url"], r2["profile_photo_url"])

            u_doc2 = await self.db.users.find_one({"id": self.emp_a["id"]})
            time.sleep(0.01)
            r3 = await employees_ext.upload_my_photo(
                file=_make_upload(WEBP_V3, "a.webp", "image/webp"),
                user=u_doc2,
            )
            self.assertNotEqual(r2["profile_photo_url"], r3["profile_photo_url"])

            # Authenticated retrieval via signed ?rt= token succeeds
            rt_res = await role_dashboards.issue_resource_token(
                role_dashboards.ResourceTokenIn(scope="photo", resource_id=self.emp_a["id"]),
                user=self.emp_a,
            )
            resp = await employees_ext.get_user_photo(
                self.emp_a["id"],
                _make_request(path=f"/api/me/photo/{self.emp_a['id']}", query_string=f"rt={rt_res['rt']}"),
            )
            self.assertEqual(resp.body, WEBP_V3)

            # Cross-org privacy: Org B employee gets 403
            jwt_b = core.make_token(self.emp_b)
            with self.assertRaises(HTTPException) as ctx_403:
                await employees_ext.get_user_photo(
                    self.emp_a["id"],
                    _make_request(
                        path=f"/api/me/photo/{self.emp_a['id']}",
                        headers={"Authorization": f"Bearer {jwt_b}"},
                    ),
                )
            self.assertEqual(ctx_403.exception.status_code, 403)

            # Unauthenticated request gets 401
            with self.assertRaises(HTTPException) as ctx_401:
                await employees_ext.get_user_photo(
                    self.emp_a["id"],
                    _make_request(path=f"/api/me/photo/{self.emp_a['id']}"),
                )
            self.assertEqual(ctx_401.exception.status_code, 401)

        self._run(scenario())

    def test_02_failed_replacement_preserves_existing_photo_and_delete_works(self):
        async def scenario():
            await employees_ext.upload_my_photo(
                file=_make_upload(PNG_V1, "orig.png", "image/png"),
                user=self.emp_a,
            )
            u_doc = await self.db.users.find_one({"id": self.emp_a["id"]})
            orig_key = u_doc["profile_photo_key"]
            self.assertIn(orig_key, self.storage.objects)

            # Simulate MongoDB failure AFTER put_bytes -> existing photo MUST NOT be deleted
            orig_fau = self.db.users.find_one_and_update

            async def failing_fau(*args, **kwargs):
                raise RuntimeError("Simulated MongoDB outage")

            self.db.users.find_one_and_update = failing_fau
            try:
                with self.assertRaises(RuntimeError):
                    await employees_ext.upload_my_photo(
                        file=_make_upload(JPG_V2, "new.jpg", "image/jpeg"),
                        user=u_doc,
                    )
            finally:
                self.db.users.find_one_and_update = orig_fau

            self.assertIn(orig_key, self.storage.objects)
            self.assertNotIn(orig_key, self.storage.deleted)

            # Simultaneous photo replacements: currently referenced photo MUST remain intact in storage
            await asyncio.gather(
                employees_ext.upload_my_photo(file=_make_upload(JPG_V2, "c1.jpg", "image/jpeg"), user=u_doc),
                employees_ext.upload_my_photo(file=_make_upload(WEBP_V3, "c2.webp", "image/webp"), user=u_doc),
            )
            after_doc = await self.db.users.find_one({"id": self.emp_a["id"]})
            active_key = after_doc["profile_photo_key"]
            self.assertIsNotNone(active_key)
            self.assertIn(active_key, self.storage.objects)

            # Delete photo -> storage object deleted and DB cleared
            del_res = await employees_ext.delete_my_photo(user=after_doc)
            self.assertTrue(del_res["ok"])
            self.assertIsNone(del_res["profile_photo_url"])
            self.assertIn(active_key, self.storage.deleted)

        self._run(scenario())


if __name__ == "__main__":
    unittest.main()
