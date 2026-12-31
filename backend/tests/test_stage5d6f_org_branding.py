"""
Stage 5D.6F — Dynamic Organisation Branding & Multi-Tenant Logo Isolation Tests.

Covers:
1. Super Admin logo upload, versioned URL generation, and private storage persistence.
2. Organisation-specific logo visibility across Employee, HOD, HR Admin, Principal, Manager, Org Admin.
3. Multi-organisation isolation: Org B cannot request resource token or fetch Org A's logo (HTTP 403).
4. Private caching headers (Cache-Control: private, no-store on /branding/me; private, max-age=300 on /logo).
5. Signed ?rt= token access (valid, expired, wrong-org, unauthenticated).
6. Platform Super Admin branding (platform branding only, plus ability to inspect org logos in org context).
7. Logo replacement (new millisecond logo_version, old storage key deleted) and removal (DELETE -> 404 + fallback).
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
from fastapi import HTTPException, Response, UploadFile
from starlette.datastructures import Headers
from starlette.requests import Request

BACKEND_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
if BACKEND_DIR not in sys.path:
    sys.path.insert(0, BACKEND_DIR)

os.environ.setdefault("APP_ENV", "test")
os.environ.setdefault("JWT_SECRET", "test-stage5d6f-jwt-secret-key-minimum-32-chars!!")
os.environ.setdefault("OTP_HMAC_SECRET", "test-stage5d6f-otp-hmac-secret-minimum-32-chars!!")
os.environ.setdefault("ALLOW_LEGACY_ACTIVATION", "false")

import core  # noqa: E402
from routers import role_dashboards, super_admin  # noqa: E402


# Minimal valid 1x1 PNG payloads (distinct bytes for upload vs replace)
PNG_LOGO_A_V1 = (
    b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01"
    b"\x08\x02\x00\x00\x00\x90wS\xde\x00\x00\x00\x0cIDATx\x9cc\xf8\xcf\xc0\x00\x00"
    b"\x03\x01\x01\x00\x18\xdd\x8d\xb0\x00\x00\x00\x00IEND\xaeB`\x82"
)
PNG_LOGO_A_V2 = (
    b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01"
    b"\x08\x02\x00\x00\x00\x90wS\xde\x00\x00\x00\x0cIDATx\x9cc\x60\xf8\xcf\x00\x00"
    b"\x02\x02\x01\x00\x0f\x8a\x19\x7c\x00\x00\x00\x00IEND\xaeB`\x82"
)


class _AsyncCursor:
    def __init__(self, docs):
        self._docs = list(docs)

    def sort(self, key, direction=1):
        self._docs.sort(key=lambda d: d.get(key) or "", reverse=(direction < 0))
        return self

    def limit(self, n):
        self._docs = self._docs[:n]
        return self

    async def to_list(self, length=None):
        return list(self._docs if length is None else self._docs[:length])


class _AsyncColl:
    def __init__(self, sync_coll):
        self._c = sync_coll

    async def find_one(self, flt=None, proj=None, **kw):
        return self._c.find_one(flt or {}, proj, **kw)

    def find(self, flt=None, proj=None, **kw):
        return _AsyncCursor(self._c.find(flt or {}, proj, **kw))

    async def insert_one(self, doc):
        return self._c.insert_one(doc)

    async def update_one(self, flt, upd, upsert=False):
        return self._c.update_one(flt, upd, upsert=upsert)

    async def delete_one(self, flt):
        return self._c.delete_one(flt)

    async def count_documents(self, flt=None):
        return self._c.count_documents(flt or {})


class _AsyncDB:
    def __init__(self):
        self._client = mongomock.MongoClient()
        self._db = self._client["clockin_stage5d6f_test"]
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
            raise FileNotFoundError(key)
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


def _make_upload(raw: bytes, filename: str = "logo.png", content_type: str = "image/png") -> UploadFile:
    return UploadFile(
        file=io.BytesIO(raw),
        filename=filename,
        headers=Headers({"content-type": content_type}),
    )


class Stage5D6FOrgBrandingTests(unittest.TestCase):
    def setUp(self):
        self.db = _AsyncDB()
        self.storage = _MemStorage()
        self.org_a = "ORG-APEX-001"
        self.org_b = "ORG-BEACON-002"

        self.db._db["organisations"].insert_many([
            {
                "id": self.org_a,
                "name": "Apex Institute of Technology",
                "joining_code": "APEX01",
                "status": "active",
                "active": True,
                "logo_url": None,
                "logo_key": None,
                "logo_version": None,
            },
            {
                "id": self.org_b,
                "name": "Beacon Medical College",
                "joining_code": "BEAC02",
                "status": "active",
                "active": True,
                "logo_url": None,
                "logo_key": None,
                "logo_version": None,
            },
        ])

        self.super_admin_user = {
            "id": "u-sa-1",
            "role": "super_admin",
            "org_id": None,
            "name": "Platform Super Admin",
            "email": "sa@clockin.test",
            "active": True,
            "token_version": 1,
        }
        self.org_a_users = {
            role: {
                "id": f"u-a-{role}",
                "role": role,
                "org_id": self.org_a,
                "name": f"Apex {role.title()}",
                "employee_code": f"APX-{role[:3].upper()}",
                "active": True,
                "token_version": 1,
            }
            for role in ("employee", "hod", "hr_admin", "principal", "manager", "org_admin")
        }
        self.org_b_employee = {
            "id": "u-b-emp",
            "role": "employee",
            "org_id": self.org_b,
            "name": "Beacon Employee",
            "employee_code": "BCN-EMP",
            "active": True,
            "token_version": 1,
        }
        self.org_b_hr = {
            "id": "u-b-hr",
            "role": "hr_admin",
            "org_id": self.org_b,
            "name": "Beacon HR",
            "employee_code": "BCN-HR",
            "active": True,
            "token_version": 1,
        }
        self.db._db["users"].insert_many(
            [self.super_admin_user, self.org_b_employee, self.org_b_hr, *self.org_a_users.values()]
        )

    def _run(self, coro):
        with (
            patch.object(core, "db", self.db),
            patch.object(super_admin, "db", self.db),
            patch.object(role_dashboards, "db", self.db),
            patch.object(super_admin, "get_storage", return_value=self.storage),
        ):
            return asyncio.run(coro)

    def test_01_upload_logo_and_visibility_across_all_roles(self):
        async def scenario():
            res = await super_admin.upload_organisation_logo(
                self.org_a,
                file=_make_upload(PNG_LOGO_A_V1, "apex.png", "image/png"),
                user=self.super_admin_user,
            )
            self.assertIn(f"/api/organisations/{self.org_a}/logo?v=", res["logo_url"])
            self.assertTrue(res["logo_version"].isdigit())

            # Every authenticated role in Org A sees Org A's logo
            for role, u in self.org_a_users.items():
                resp = Response()
                b = await super_admin.get_my_branding(resp, user=u)
                self.assertEqual(resp.headers.get("Cache-Control"), "private, no-store")
                self.assertEqual(b["org_id"], self.org_a, msg=f"role={role}")
                self.assertEqual(b["org_name"], "Apex Institute of Technology", msg=f"role={role}")
                self.assertTrue(b["has_logo"], msg=f"role={role}")
                self.assertEqual(b["logo_url"], res["logo_url"], msg=f"role={role}")
                self.assertEqual(b["logo_version"], res["logo_version"], msg=f"role={role}")
                self.assertFalse(b["is_super_admin"], msg=f"role={role}")

            # Org B users see Org B name with has_logo=False (fallback)
            for u in (self.org_b_employee, self.org_b_hr):
                resp = Response()
                b = await super_admin.get_my_branding(resp, user=u)
                self.assertEqual(b["org_id"], self.org_b)
                self.assertEqual(b["org_name"], "Beacon Medical College")
                self.assertFalse(b["has_logo"])
                self.assertIsNone(b["logo_url"])

            # Platform Super Admin retains platform branding
            resp_sa = Response()
            b_sa = await super_admin.get_my_branding(resp_sa, user=self.super_admin_user)
            self.assertTrue(b_sa["is_super_admin"])
            self.assertIsNone(b_sa["org_id"])
            self.assertEqual(b_sa["org_name"], "Clock-In")
            self.assertFalse(b_sa["has_logo"])
            self.assertIsNone(b_sa["logo_url"])

        self._run(scenario())

    def test_02_strict_cross_org_logo_isolation_and_signed_rt(self):
        async def scenario():
            await super_admin.upload_organisation_logo(
                self.org_a,
                file=_make_upload(PNG_LOGO_A_V1, "apex.png", "image/png"),
                user=self.super_admin_user,
            )

            # Org A employee can mint org_logo resource token for Org A and fetch logo
            emp_a = self.org_a_users["employee"]
            rt_res = await role_dashboards.issue_resource_token(
                role_dashboards.ResourceTokenIn(scope="org_logo", resource_id=self.org_a),
                user=emp_a,
            )
            req_rt = _make_request(
                path=f"/api/organisations/{self.org_a}/logo",
                query_string=f"rt={rt_res['rt']}",
            )
            logo_resp = await super_admin.get_organisation_logo(self.org_a, req_rt)
            self.assertEqual(logo_resp.body, PNG_LOGO_A_V1)
            self.assertEqual(logo_resp.media_type, "image/png")
            self.assertEqual(logo_resp.headers.get("Cache-Control"), "private, max-age=300, must-revalidate")
            self.assertEqual(logo_resp.headers.get("X-Content-Type-Options"), "nosniff")

            # Org A employee can also fetch logo with Bearer token
            jwt_a = core.make_token(emp_a)
            req_bearer = _make_request(
                path=f"/api/organisations/{self.org_a}/logo",
                headers={"Authorization": f"Bearer {jwt_a}"},
            )
            logo_resp_2 = await super_admin.get_organisation_logo(self.org_a, req_bearer)
            self.assertEqual(logo_resp_2.body, PNG_LOGO_A_V1)

            # Cross-org block 1: Org B employee CANNOT mint resource token for Org A -> 403
            with self.assertRaises(HTTPException) as ctx1:
                await role_dashboards.issue_resource_token(
                    role_dashboards.ResourceTokenIn(scope="org_logo", resource_id=self.org_a),
                    user=self.org_b_employee,
                )
            self.assertEqual(ctx1.exception.status_code, 403)

            # Cross-org block 2: Org B employee CANNOT fetch Org A logo with Bearer -> 403
            jwt_b = core.make_token(self.org_b_employee)
            req_cross = _make_request(
                path=f"/api/organisations/{self.org_a}/logo",
                headers={"Authorization": f"Bearer {jwt_b}"},
            )
            with self.assertRaises(HTTPException) as ctx2:
                await super_admin.get_organisation_logo(self.org_a, req_cross)
            self.assertEqual(ctx2.exception.status_code, 403)

            # Unauthenticated request -> 401
            req_unauth = _make_request(path=f"/api/organisations/{self.org_a}/logo")
            with self.assertRaises(HTTPException) as ctx3:
                await super_admin.get_organisation_logo(self.org_a, req_unauth)
            self.assertEqual(ctx3.exception.status_code, 401)

            # Tampered / expired ?rt= token -> 401
            req_bad_rt = _make_request(
                path=f"/api/organisations/{self.org_a}/logo",
                query_string="rt=invalid.token.payload",
            )
            with self.assertRaises(HTTPException) as ctx4:
                await super_admin.get_organisation_logo(self.org_a, req_bad_rt)
            self.assertEqual(ctx4.exception.status_code, 401)

            # Super Admin CAN fetch Org A logo in organisation context
            sa_rt = await role_dashboards.issue_resource_token(
                role_dashboards.ResourceTokenIn(scope="org_logo", resource_id=self.org_a),
                user=self.super_admin_user,
            )
            req_sa = _make_request(
                path=f"/api/organisations/{self.org_a}/logo",
                query_string=f"rt={sa_rt['rt']}",
            )
            sa_resp = await super_admin.get_organisation_logo(self.org_a, req_sa)
            self.assertEqual(sa_resp.body, PNG_LOGO_A_V1)

        self._run(scenario())

    def test_03_logo_replacement_and_removal_sync(self):
        async def scenario():
            r1 = await super_admin.upload_organisation_logo(
                self.org_a,
                file=_make_upload(PNG_LOGO_A_V1, "apex_v1.png", "image/png"),
                user=self.super_admin_user,
            )
            old_key = (await self.db.organisations.find_one({"id": self.org_a}))["logo_key"]
            self.assertIn(old_key, self.storage.objects)

            # Ensure millisecond version advances
            time.sleep(0.01)
            r2 = await super_admin.upload_organisation_logo(
                self.org_a,
                file=_make_upload(PNG_LOGO_A_V2, "apex_v2.png", "image/png"),
                user=self.super_admin_user,
            )
            self.assertNotEqual(r1["logo_version"], r2["logo_version"])
            self.assertNotEqual(r1["logo_url"], r2["logo_url"])
            self.assertIn(old_key, self.storage.deleted)

            # Employee immediately sees new version and new image bytes
            emp_a = self.org_a_users["employee"]
            b = await super_admin.get_my_branding(Response(), user=emp_a)
            self.assertEqual(b["logo_version"], r2["logo_version"])
            self.assertEqual(b["logo_url"], r2["logo_url"])

            jwt_a = core.make_token(emp_a)
            logo_resp = await super_admin.get_organisation_logo(
                self.org_a,
                _make_request(
                    path=f"/api/organisations/{self.org_a}/logo",
                    headers={"Authorization": f"Bearer {jwt_a}"},
                ),
            )
            self.assertEqual(logo_resp.body, PNG_LOGO_A_V2)

            # Remove logo -> storage deleted, branding falls back, logo endpoint returns 404
            new_key = (await self.db.organisations.find_one({"id": self.org_a}))["logo_key"]
            del_res = await super_admin.remove_organisation_logo(self.org_a, user=self.super_admin_user)
            self.assertTrue(del_res["ok"])
            self.assertIsNone(del_res["logo_url"])
            self.assertIn(new_key, self.storage.deleted)

            b_after = await super_admin.get_my_branding(Response(), user=emp_a)
            self.assertFalse(b_after["has_logo"])
            self.assertIsNone(b_after["logo_url"])
            self.assertEqual(b_after["org_name"], "Apex Institute of Technology")

            with self.assertRaises(HTTPException) as ctx_404:
                await super_admin.get_organisation_logo(
                    self.org_a,
                    _make_request(
                        path=f"/api/organisations/{self.org_a}/logo",
                        headers={"Authorization": f"Bearer {jwt_a}"},
                    ),
                )
            self.assertEqual(ctx_404.exception.status_code, 404)

        self._run(scenario())

    def test_04_failed_replacement_preserves_previous_logo_and_legacy_logo_compat(self):
        async def scenario():
            # 1. Seed a legacy pre-5D.6F org logo (no logo_version field)
            legacy_key = f"orgs/{self.org_a}/logos/legacy_logo.png"
            self.storage.objects[legacy_key] = PNG_LOGO_A_V1
            await self.db.organisations.update_one(
                {"id": self.org_a},
                {
                    "$set": {
                        "logo_key": legacy_key,
                        "logo_url": f"/api/organisations/{self.org_a}/logo?v=1700000000",
                        "logo_mime": "image/png",
                    },
                    "$unset": {"logo_version": ""},
                },
            )
            emp_a = self.org_a_users["employee"]
            b_legacy = await super_admin.get_my_branding(Response(), user=emp_a)
            self.assertTrue(b_legacy["has_logo"])
            self.assertEqual(b_legacy["logo_url"], f"/api/organisations/{self.org_a}/logo?v=1700000000")

            # Legacy logo serves cleanly without requiring re-upload
            rt_a = await role_dashboards.issue_resource_token(
                role_dashboards.ResourceTokenIn(scope="org_logo", resource_id=self.org_a),
                user=emp_a,
            )
            resp_legacy = await super_admin.get_organisation_logo(
                self.org_a,
                _make_request(path=f"/api/organisations/{self.org_a}/logo", query_string=f"rt={rt_a['rt']}"),
            )
            self.assertEqual(resp_legacy.body, PNG_LOGO_A_V1)

            # 2. Failed upload (storage error) must NOT touch existing logo_key or DB
            orig_put = self.storage.put_bytes

            def failing_put(*args, **kwargs):
                raise RuntimeError("Simulated R2 transient outage")

            self.storage.put_bytes = failing_put
            try:
                with self.assertRaises(RuntimeError):
                    await super_admin.upload_organisation_logo(
                        self.org_a,
                        file=_make_upload(PNG_LOGO_A_V2, "new.png", "image/png"),
                        user=self.super_admin_user,
                    )
            finally:
                self.storage.put_bytes = orig_put

            self.assertIn(legacy_key, self.storage.objects)
            self.assertNotIn(legacy_key, self.storage.deleted)

            # 3. Failed DB update AFTER put_bytes must NOT delete previously working logo
            orig_update = self.db.organisations.update_one

            async def failing_update(*args, **kwargs):
                raise RuntimeError("Simulated MongoDB write failure")

            self.db.organisations.update_one = failing_update
            try:
                with self.assertRaises(RuntimeError):
                    await super_admin.upload_organisation_logo(
                        self.org_a,
                        file=_make_upload(PNG_LOGO_A_V2, "new2.png", "image/png"),
                        user=self.super_admin_user,
                    )
            finally:
                self.db.organisations.update_one = orig_update

            # Previously working logo is still intact in storage and DB and still serves!
            self.assertIn(legacy_key, self.storage.objects)
            self.assertNotIn(legacy_key, self.storage.deleted)
            resp_still_ok = await super_admin.get_organisation_logo(
                self.org_a,
                _make_request(path=f"/api/organisations/{self.org_a}/logo", query_string=f"rt={rt_a['rt']}"),
            )
            self.assertEqual(resp_still_ok.body, PNG_LOGO_A_V1)

            # 4. Cross-session / token_version revocation: bumping token_version invalidates old ?rt=
            await self.db.users.update_one({"id": emp_a["id"]}, {"$inc": {"token_version": 1}})
            with self.assertRaises(HTTPException) as ctx_revoked:
                await super_admin.get_organisation_logo(
                    self.org_a,
                    _make_request(path=f"/api/organisations/{self.org_a}/logo", query_string=f"rt={rt_a['rt']}"),
                )
            self.assertEqual(ctx_revoked.exception.status_code, 401)

        self._run(scenario())


if __name__ == "__main__":
    unittest.main()
