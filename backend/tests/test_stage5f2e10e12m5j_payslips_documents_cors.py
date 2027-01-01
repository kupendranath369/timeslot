"""Stage 5F.2E.10E.12M.5J regression tests:
- /api/documents handles canonical dict-based and legacy list-based payslips without 500 TypeError
- /api/payslips and /api/payslips/{pid} normalize canonical dict-based payslips cleanly
- Strict staging/production CORS origin isolation (no wildcard '*') on OPTIONS, 200, 401, 403, 404, and 500
"""
import asyncio
import json
import os
import sys
import unittest
import uuid
from datetime import datetime, timezone
from pathlib import Path

STAGING_ORIGIN = "https://clock-in-a4d85--stage-5d5-auth-staging-qqbf9f0h.web.app"
DISALLOWED_PROD_ORIGIN = "https://clock-in-a4d85.web.app"
DISALLOWED_EVIL_ORIGIN = "https://evil.example.com"

# Configure staging-like CORS allowlist BEFORE importing server.py so CORSMiddleware
# and global_exception_handler bind to the exact staging origin (no wildcard).
os.environ["CORS_ORIGINS"] = STAGING_ORIGIN
os.environ.setdefault("MONGO_URL", "mongodb://127.0.0.1:27017")
os.environ.setdefault("DB_NAME", "clockin_stage12m5j_test")
os.environ.setdefault("JWT_SECRET", "stage12m5j-local-test-secret-key-32-bytes")

BACKEND_DIR = Path(__file__).resolve().parents[1]
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

import server  # noqa: E402


# Register a test-only route that triggers an unhandled exception to verify
# global_exception_handler preserves strict CORS headers on HTTP 500.
@server.app.get("/api/_test_stage12m5j_unhandled_500")
async def _test_stage12m5j_unhandled_500():
    raise RuntimeError("Simulated unhandled exception for Stage 12M.5J CORS test")


async def _asgi_request(method: str, path: str, headers: dict | None = None, body: bytes = b"") -> tuple[int, dict, bytes]:
    """Execute a raw ASGI HTTP request against server.app (full Starlette middleware stack)."""
    raw_headers = [
        (k.lower().encode("latin-1"), v.encode("latin-1"))
        for k, v in (headers or {}).items()
    ]
    scope = {
        "type": "http",
        "asgi": {"version": "3.0"},
        "http_version": "1.1",
        "method": method.upper(),
        "scheme": "https",
        "path": path,
        "raw_path": path.encode("ascii"),
        "query_string": b"",
        "headers": raw_headers,
        "client": ("127.0.0.1", 50000),
        "server": ("clockin-api-staging.onrender.com", 443),
    }
    sent_body = False

    async def receive():
        nonlocal sent_body
        if not sent_body:
            sent_body = True
            return {"type": "http.request", "body": body, "more_body": False}
        return {"type": "http.disconnect"}

    status_code = 0
    resp_headers: dict[str, str] = {}
    chunks: list[bytes] = []

    async def send(message):
        nonlocal status_code
        if message["type"] == "http.response.start":
            status_code = message["status"]
            for k, v in message.get("headers", []):
                resp_headers[k.decode("latin-1").lower()] = v.decode("latin-1")
        elif message["type"] == "http.response.body":
            chunks.append(message.get("body", b""))

    try:
        await server.app(scope, receive, send)
    except Exception:
        if status_code == 0:
            raise
    return status_code, resp_headers, b"".join(chunks)


class Stage12M5JPayslipsDocumentsCorsTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from motor.motor_asyncio import AsyncIOMotorClient
        import core

        cls.loop = asyncio.new_event_loop()
        asyncio.set_event_loop(cls.loop)
        cls._orig_client = server.client
        cls._orig_db = server.db
        cls._orig_core_db = core.db
        cls._orig_cors = list(server._cors_origins)
        if STAGING_ORIGIN not in server._cors_origins:
            server._cors_origins.append(STAGING_ORIGIN)
        cls._test_client = AsyncIOMotorClient(os.environ["MONGO_URL"], io_loop=cls.loop)
        test_db = cls._test_client[os.environ["DB_NAME"]]
        server.client = cls._test_client
        server.db = test_db
        core.db = test_db

    @classmethod
    def tearDownClass(cls):
        import core

        server.client = cls._orig_client
        server.db = cls._orig_db
        core.db = cls._orig_core_db
        server._cors_origins[:] = cls._orig_cors
        cls._test_client.close()
        cls.loop.close()

    def setUp(self):
        self.org_id = f"org_12m5j_{uuid.uuid4().hex[:8]}"
        self.emp_id = f"usr_12m5j_{uuid.uuid4().hex[:8]}"
        self.other_org_id = f"org_other_{uuid.uuid4().hex[:8]}"
        self.canonical_pid = f"ps_canon_{uuid.uuid4().hex[:8]}"
        self.legacy_pid = f"ps_legacy_{uuid.uuid4().hex[:8]}"
        self.unpub_pid = f"ps_unpub_{uuid.uuid4().hex[:8]}"
        self.other_org_pid = f"ps_other_{uuid.uuid4().hex[:8]}"
        self.loop.run_until_complete(self._seed())

    def tearDown(self):
        self.loop.run_until_complete(self._cleanup())

    async def _seed(self):
        now = datetime.now(timezone.utc).isoformat()
        await server.db.organisations.insert_one({
            "id": self.org_id,
            "name": "Clock-In Test Institution",
            "status": "active",
            "created_at": now,
        })
        await server.db.users.insert_one({
            "id": self.emp_id,
            "org_id": self.org_id,
            "employee_code": "EMP12M5J",
            "email": f"emp_{self.emp_id}@test.local",
            "name": "Dr. Kavya Rao",
            "role": "employee",
            "roles": ["employee"],
            "department": "Computer Science",
            "designation": "Assistant Professor",
            "active": True,
            "salary": 40000,
            "created_at": now,
        })
        # 1. Canonical dict-based published payslip (exact shape written by stage3c_hr_payroll.py)
        await server.db.payslips.insert_one({
            "id": self.canonical_pid,
            "org_id": self.org_id,
            "user_id": self.emp_id,
            "employee_id": self.emp_id,
            "employee_code": "EMP12M5J",
            "employee_name": "Dr. Kavya Rao",
            "department": "Computer Science",
            "designation": "Assistant Professor",
            "month": "2027-03",
            "published": True,
            "status": "published",
            "payable_days": 31,
            "standard_days": 31,
            "gross_earnings": "40000.00",
            "total_deductions": "3250.00",
            "net_pay": "36750.00",
            "earnings": {
                "basic": "20000.00",
                "hra": "10000.00",
                "da": "0.00",
                "special_allowance": "8000.00",
                "other_earnings": "0.00",
                "additional_allowances": [
                    {"name": "Academic Research Allowance", "amount": "2000.00", "taxable": True}
                ],
                "additional_allowances_total": "2000.00",
                "overtime_pay": "0.00",
                "bonus": "0.00",
                "incentives": "0.00",
            },
            "deductions": {
                "epf_employee": "1800.00",
                "esi_employee": "0.00",
                "professional_tax": "200.00",
                "tds": "1250.00",
                "lop_deduction": "0.00",
                "salary_advance": "0.00",
                "other_deductions": "0.00",
            },
            "created_at": now,
        })
        # 2. Legacy list-based published payslip (backward compatibility check)
        await server.db.payslips.insert_one({
            "id": self.legacy_pid,
            "org_id": self.org_id,
            "user_id": self.emp_id,
            "employee_code": "EMP12M5J",
            "employee_name": "Dr. Kavya Rao",
            "month": "2027-02",
            "month_label": "February 2027",
            "published": True,
            "gross": 35000.0,
            "total_deductions": 2500.0,
            "net_pay": 32500.0,
            "paid_days": 28,
            "total_days": 28,
            "earnings": [
                {"label": "Basic Salary", "amount": 20000.0},
                {"label": "HRA", "amount": 15000.0},
            ],
            "deductions": [
                {"label": "EPF", "amount": 1800.0},
                {"label": "TDS", "amount": 700.0},
            ],
            "created_at": now,
        })
        # 3. Unpublished draft payslip (employee must get HTTP 403)
        await server.db.payslips.insert_one({
            "id": self.unpub_pid,
            "org_id": self.org_id,
            "user_id": self.emp_id,
            "employee_code": "EMP12M5J",
            "employee_name": "Dr. Kavya Rao",
            "month": "2027-04",
            "published": False,
            "gross_earnings": "40000.00",
            "total_deductions": "2000.00",
            "net_pay": "38000.00",
            "earnings": {"basic": "40000.00"},
            "deductions": {"epf_employee": "2000.00"},
            "created_at": now,
        })
        # 4. Cross-organisation payslip (employee must get HTTP 404)
        await server.db.payslips.insert_one({
            "id": self.other_org_pid,
            "org_id": self.other_org_id,
            "user_id": self.emp_id,
            "employee_code": "EMP12M5J",
            "employee_name": "Dr. Kavya Rao",
            "month": "2027-03",
            "published": True,
            "gross_earnings": "99999.00",
            "total_deductions": "0.00",
            "net_pay": "99999.00",
            "earnings": {"basic": "99999.00"},
            "deductions": {},
            "created_at": now,
        })

    async def _cleanup(self):
        await server.db.payslips.delete_many({"org_id": {"$in": [self.org_id, self.other_org_id]}})
        await server.db.users.delete_many({"org_id": self.org_id})
        await server.db.organisations.delete_many({"id": self.org_id})

    def _auth_headers(self, origin: str = STAGING_ORIGIN) -> dict:
        token = server.make_token({"id": self.emp_id, "org_id": self.org_id, "role": "employee", "roles": ["employee"]})
        return {
            "Authorization": f"Bearer {token}",
            "Origin": origin,
        }

    def test_options_preflight_documents_and_payslips_origin_isolation(self):
        async def run():
            for path in ("/api/documents", "/api/payslips"):
                status, headers, body = await _asgi_request(
                    "OPTIONS",
                    path,
                    headers={
                        "Origin": STAGING_ORIGIN,
                        "Access-Control-Request-Method": "GET",
                        "Access-Control-Request-Headers": "authorization,content-type",
                    },
                )
                self.assertEqual(status, 200, f"OPTIONS {path} failed: {body!r}")
                self.assertEqual(headers.get("access-control-allow-origin"), STAGING_ORIGIN)
                self.assertNotEqual(headers.get("access-control-allow-origin"), "*")

            for bad_origin in (DISALLOWED_PROD_ORIGIN, DISALLOWED_EVIL_ORIGIN):
                _, headers, _ = await _asgi_request(
                    "OPTIONS",
                    "/api/documents",
                    headers={
                        "Origin": bad_origin,
                        "Access-Control-Request-Method": "GET",
                    },
                )
                self.assertIsNone(
                    headers.get("access-control-allow-origin"),
                    f"Disallowed origin {bad_origin} must not receive ACAO header",
                )

        self.loop.run_until_complete(run())

    def test_get_documents_succeeds_with_canonical_dict_and_legacy_list_payslips(self):
        async def run():
            status, headers, body = await _asgi_request(
                "GET", "/api/documents", headers=self._auth_headers(STAGING_ORIGIN)
            )
            self.assertEqual(status, 200, f"GET /api/documents failed: {body!r}")
            self.assertEqual(headers.get("access-control-allow-origin"), STAGING_ORIGIN)
            docs = json.loads(body.decode("utf-8"))
            self.assertIsInstance(docs, list)
            self.assertGreaterEqual(len(docs), 3)
            form16 = next((d for d in docs if str(d.get("id") or "").startswith("form16")), None)
            self.assertIsNotNone(form16)
            # Combined TDS: 1250 (canonical dict) + 700 (legacy list) = 1,950
            self.assertIn("1,950", form16["body"])

        self.loop.run_until_complete(run())

    def test_get_payslips_and_detail_normalize_canonical_dict_payslip(self):
        async def run():
            status, headers, body = await _asgi_request(
                "GET", "/api/payslips", headers=self._auth_headers(STAGING_ORIGIN)
            )
            self.assertEqual(status, 200, f"GET /api/payslips failed: {body!r}")
            self.assertEqual(headers.get("access-control-allow-origin"), STAGING_ORIGIN)
            slips = json.loads(body.decode("utf-8"))
            ids = {s["id"] for s in slips}
            self.assertEqual(ids, {self.canonical_pid, self.legacy_pid})

            d_status, d_headers, d_body = await _asgi_request(
                "GET", f"/api/payslips/{self.canonical_pid}", headers=self._auth_headers(STAGING_ORIGIN)
            )
            self.assertEqual(d_status, 200, d_body)
            self.assertEqual(d_headers.get("access-control-allow-origin"), STAGING_ORIGIN)
            slip = json.loads(d_body.decode("utf-8"))
            self.assertEqual(slip["month_label"], "March 2027")
            self.assertEqual(slip["organisation_name"], "Clock-In Test Institution")
            self.assertEqual(slip["gross"], 40000.0)
            self.assertEqual(slip["total_deductions"], 3250.0)
            self.assertEqual(slip["net_pay"], 36750.0)
            self.assertEqual(slip["paid_days"], 31)
            self.assertEqual(slip["total_days"], 31)
            self.assertIsInstance(slip["earnings"], list)
            self.assertIsInstance(slip["deductions"], list)
            self.assertIsInstance(slip["earnings_breakdown"], dict)
            self.assertIsInstance(slip["deductions_breakdown"], dict)
            earn_labels = {item["label"]: item["amount"] for item in slip["earnings"]}
            self.assertEqual(earn_labels.get("Basic Salary"), 20000.0)
            self.assertEqual(earn_labels.get("Academic Research Allowance"), 2000.0)
            ded_labels = {item["label"]: item["amount"] for item in slip["deductions"]}
            self.assertEqual(ded_labels.get("Employee Provident Fund (EPF)"), 1800.0)
            self.assertEqual(ded_labels.get("Tax Deducted at Source (TDS)"), 1250.0)
            self.assertEqual(slip["pan"], "Not Provided")
            self.assertEqual(slip["uan"], "Not Provided")
            self.assertEqual(slip["bank"], "Registered Bank Account")

        self.loop.run_until_complete(run())

    def test_error_responses_401_403_404_500_preserve_strict_cors_headers(self):
        async def run():
            # 401 Unauthenticated
            s401_ok, h401_ok, _ = await _asgi_request(
                "GET", "/api/documents", headers={"Origin": STAGING_ORIGIN}
            )
            self.assertEqual(s401_ok, 401)
            self.assertEqual(h401_ok.get("access-control-allow-origin"), STAGING_ORIGIN)

            s401_bad, h401_bad, _ = await _asgi_request(
                "GET", "/api/documents", headers={"Origin": DISALLOWED_EVIL_ORIGIN}
            )
            self.assertEqual(s401_bad, 401)
            self.assertIsNone(h401_bad.get("access-control-allow-origin"))

            # 403 Unpublished payslip
            s403, h403, _ = await _asgi_request(
                "GET", f"/api/payslips/{self.unpub_pid}", headers=self._auth_headers(STAGING_ORIGIN)
            )
            self.assertEqual(s403, 403)
            self.assertEqual(h403.get("access-control-allow-origin"), STAGING_ORIGIN)

            # 404 Non-existent & cross-org payslip
            for missing_id in ("does_not_exist_123", self.other_org_pid):
                s404, h404, _ = await _asgi_request(
                    "GET", f"/api/payslips/{missing_id}", headers=self._auth_headers(STAGING_ORIGIN)
                )
                self.assertEqual(s404, 404)
                self.assertEqual(h404.get("access-control-allow-origin"), STAGING_ORIGIN)

            # 500 Unhandled exception (global_exception_handler)
            s500_ok, h500_ok, b500_ok = await _asgi_request(
                "GET", "/api/_test_stage12m5j_unhandled_500", headers={"Origin": STAGING_ORIGIN}
            )
            self.assertEqual(s500_ok, 500)
            self.assertEqual(h500_ok.get("access-control-allow-origin"), STAGING_ORIGIN)
            self.assertIn("Origin", h500_ok.get("vary", ""))
            self.assertEqual(json.loads(b500_ok.decode("utf-8")).get("detail"), "Internal server error")

            # 500 with disallowed origins must NOT echo Access-Control-Allow-Origin
            for bad_origin in (DISALLOWED_PROD_ORIGIN, DISALLOWED_EVIL_ORIGIN):
                s500_bad, h500_bad, _ = await _asgi_request(
                    "GET", "/api/_test_stage12m5j_unhandled_500", headers={"Origin": bad_origin}
                )
                self.assertEqual(s500_bad, 500)
                self.assertIsNone(
                    h500_bad.get("access-control-allow-origin"),
                    f"500 response leaked ACAO for disallowed origin {bad_origin}",
                )

        self.loop.run_until_complete(run())


if __name__ == "__main__":
    unittest.main()
