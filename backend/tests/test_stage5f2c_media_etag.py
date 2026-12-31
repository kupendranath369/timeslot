"""
Stage 5F.2C — Authenticated ETag / HTTP 304 Media Caching & Authorization Tests.
Runs against an isolated local MongoDB test database and local temp storage.
"""

import asyncio
from datetime import datetime, timezone
import sys
import unittest
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parents[1]
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from fastapi import HTTPException  # noqa: E402
from core import db, make_token  # noqa: E402
from routers.employees_ext import get_user_photo  # noqa: E402
from routers.super_admin import get_organisation_logo  # noqa: E402
from storage import get_storage  # noqa: E402


class _FakeReq:
    def __init__(self, headers=None, query_params=None):
        self.headers = {k.lower(): v for k, v in (headers or {}).items()}
        self.query_params = query_params or {}


class Stage5F2CMediaEtagTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        db.client._io_loop = asyncio.get_running_loop()
        if "prod" in db.name.lower() or "staging" in db.name.lower():
            raise RuntimeError(f"Refusing to run on non-test DB: {db.name}")
        await db.users.delete_many({})
        await db.organisations.delete_many({})

        self.org_a = "org_media_a"
        self.org_b = "org_media_b"
        store = get_storage()
        self.photo_key = f"{self.org_a}/avatars/u_a_v1.jpg"
        self.photo_key_v2 = f"{self.org_a}/avatars/u_a_v2.jpg"
        self.logo_key = f"{self.org_a}/logos/logo_v1.png"
        store.put_bytes(self.photo_key, b"\xff\xd8\xff\xe0PHOTO_V1", "image/jpeg")
        store.put_bytes(self.photo_key_v2, b"\xff\xd8\xff\xe0PHOTO_V2", "image/jpeg")
        store.put_bytes(self.logo_key, b"\x89PNG\r\n\x1a\nLOGO_V1", "image/png")

        self.user_a = {
            "id": "u_media_a", "org_id": self.org_a, "email": "ua@a.test", "name": "User A",
            "role": "employee", "active": True, "token_version": 0,
            "profile_photo_key": self.photo_key, "profile_photo_mime": "image/jpeg",
        }
        self.user_b = {
            "id": "u_media_b", "org_id": self.org_b, "email": "ub@b.test", "name": "User B",
            "role": "employee", "active": True, "token_version": 0,
        }
        await db.users.insert_many([self.user_a, self.user_b])
        await db.organisations.insert_many([
            {"id": self.org_a, "name": "Org A", "joining_code": "ORGA", "status": "active", "logo_key": self.logo_key, "logo_mime": "image/png", "logo_version": "v1"},
            {"id": self.org_b, "name": "Org B", "joining_code": "ORGB", "status": "active"},
        ])
        self.tok_a = make_token(self.user_a)
        self.tok_b = make_token(self.user_b)

    async def test_1_profile_photo_etag_304_update_and_cross_org_denial(self):
        # 1. Authorized fetch returns 200 with ETag + private Cache-Control + Vary: Authorization
        r1 = await get_user_photo("u_media_a", _FakeReq({"authorization": f"Bearer {self.tok_a}"}))
        self.assertEqual(r1.status_code, 200)
        etag1 = r1.headers.get("etag")
        self.assertTrue(etag1)
        self.assertIn("private", r1.headers.get("cache-control", ""))
        self.assertEqual(r1.headers.get("vary"), "Authorization")

        # 2. Repeat authorized fetch with If-None-Match returns 304 (no body)
        r2 = await get_user_photo("u_media_a", _FakeReq({"authorization": f"Bearer {self.tok_a}", "if-none-match": etag1}))
        self.assertEqual(r2.status_code, 304)
        self.assertEqual(r2.headers.get("etag"), etag1)

        # 3. Cross-org user supplying the VALID ETag MUST still get 403 (auth runs before 304!)
        with self.assertRaises(HTTPException) as ctx:
            await get_user_photo("u_media_a", _FakeReq({"authorization": f"Bearer {self.tok_b}", "if-none-match": etag1}))
        self.assertEqual(ctx.exception.status_code, 403)

        # 4. Unauthenticated caller supplying the VALID ETag MUST get 401
        with self.assertRaises(HTTPException) as ctx_unauth:
            await get_user_photo("u_media_a", _FakeReq({"if-none-match": etag1}))
        self.assertEqual(ctx_unauth.exception.status_code, 401)

        # 5. Updating photo changes ETag and returns 200 with new bytes
        await db.users.update_one({"id": "u_media_a"}, {"$set": {"profile_photo_key": self.photo_key_v2}})
        r3 = await get_user_photo("u_media_a", _FakeReq({"authorization": f"Bearer {self.tok_a}", "if-none-match": etag1}))
        self.assertEqual(r3.status_code, 200)
        self.assertNotEqual(r3.headers.get("etag"), etag1)
        self.assertIn(b"PHOTO_V2", r3.body)

    async def test_2_org_logo_etag_304_and_cross_org_denial(self):
        r1 = await get_organisation_logo(self.org_a, _FakeReq({"authorization": f"Bearer {self.tok_a}"}))
        self.assertEqual(r1.status_code, 200)
        etag1 = r1.headers.get("etag")
        self.assertTrue(etag1)
        self.assertIn("private", r1.headers.get("cache-control", ""))
        self.assertEqual(r1.headers.get("vary"), "Authorization")

        r2 = await get_organisation_logo(self.org_a, _FakeReq({"authorization": f"Bearer {self.tok_a}", "if-none-match": etag1}))
        self.assertEqual(r2.status_code, 304)

        # Cross-org user with valid ETag MUST be denied with 403
        with self.assertRaises(HTTPException) as ctx:
            await get_organisation_logo(self.org_a, _FakeReq({"authorization": f"Bearer {self.tok_b}", "if-none-match": etag1}))
        self.assertEqual(ctx.exception.status_code, 403)


if __name__ == "__main__":
    unittest.main(verbosity=2)
