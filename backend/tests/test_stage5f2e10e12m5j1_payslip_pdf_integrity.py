"""Stage 5F.2E.10E.12M.5J.1 regression tests:
1. Exact 2-decimal Indian currency precision across API + A4 PDF (synthetic reference values)
2. Missing financial values never coerced to 0; legitimate 0.00 preserved; incomplete PDF blocked (HTTP 422)
3. Strict access control matrix (own, other employee, cross-org, draft, approved unpublished, legacy schema, documents API, error log hygiene)
4. Historical integrity (subsequent salary revision does not alter published payslips)
"""
import asyncio
import json
import os
import sys
import unittest
import uuid
from datetime import datetime, timezone
from pathlib import Path

os.environ.setdefault("MONGO_URL", "mongodb://127.0.0.1:27017")
os.environ.setdefault("DB_NAME", "clockin_stage12m5j1_test")
os.environ.setdefault("JWT_SECRET", "stage12m5j1-local-test-secret-key-32-bytes")

BACKEND_DIR = Path(__file__).resolve().parents[1]
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

import server  # noqa: E402
from services.payroll_service import (  # noqa: E402
    financial_year_for_month,
    format_indian_currency,
    render_payslip_pdf_bytes,
    validate_payslip_financial_completeness,
)


async def _asgi_request(method: str, path: str, headers: dict | None = None) -> tuple[int, dict, bytes]:
    raw_headers = [(k.lower().encode("latin-1"), v.encode("latin-1")) for k, v in (headers or {}).items()]
    scope = {
        "type": "http",
        "asgi": {"version": "3.0"},
        "http_version": "1.1",
        "method": method.upper(),
        "scheme": "http",
        "path": path,
        "raw_path": path.encode("ascii"),
        "query_string": b"",
        "headers": raw_headers,
        "client": ("127.0.0.1", 50001),
        "server": ("127.0.0.1", 8024),
    }
    sent = False

    async def receive():
        nonlocal sent
        if not sent:
            sent = True
            return {"type": "http.request", "body": b"", "more_body": False}
        return {"type": "http.disconnect"}

    status = 0
    resp_headers: dict[str, str] = {}
    chunks: list[bytes] = []

    async def send(msg):
        nonlocal status
        if msg["type"] == "http.response.start":
            status = msg["status"]
            for k, v in msg.get("headers", []):
                resp_headers[k.decode("latin-1").lower()] = v.decode("latin-1")
        elif msg["type"] == "http.response.body":
            chunks.append(msg.get("body", b""))

    try:
        await server.app(scope, receive, send)
    except Exception:
        if status == 0:
            raise
    return status, resp_headers, b"".join(chunks)


class Stage12M5J1PayslipIntegrityTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from motor.motor_asyncio import AsyncIOMotorClient
        import core
        from routers import stage3c_hr_payroll

        cls.loop = asyncio.new_event_loop()
        asyncio.set_event_loop(cls.loop)
        cls._orig_client = server.client
        cls._orig_db = server.db
        cls._orig_core_db = core.db
        cls._orig_payroll_db = stage3c_hr_payroll.db
        cls._test_client = AsyncIOMotorClient(os.environ["MONGO_URL"], io_loop=cls.loop)
        test_db = cls._test_client[os.environ["DB_NAME"]]
        server.client = cls._test_client
        server.db = test_db
        core.db = test_db
        stage3c_hr_payroll.db = test_db

    @classmethod
    def tearDownClass(cls):
        import core
        from routers import stage3c_hr_payroll

        server.client = cls._orig_client
        server.db = cls._orig_db
        core.db = cls._orig_core_db
        stage3c_hr_payroll.db = cls._orig_payroll_db
        cls._test_client.close()
        cls.loop.close()

    def setUp(self):
        self.org_a = f"org_a_{uuid.uuid4().hex[:8]}"
        self.org_b = f"org_b_{uuid.uuid4().hex[:8]}"
        self.emp1 = f"usr_e1_{uuid.uuid4().hex[:8]}"
        self.emp2 = f"usr_e2_{uuid.uuid4().hex[:8]}"
        self.emp_b = f"usr_eb_{uuid.uuid4().hex[:8]}"
        self.slip_ref = f"ps_ref_{uuid.uuid4().hex[:8]}"
        self.slip_legacy = f"ps_leg_{uuid.uuid4().hex[:8]}"
        self.slip_incomplete = f"ps_inc_{uuid.uuid4().hex[:8]}"
        self.slip_zero = f"ps_zero_{uuid.uuid4().hex[:8]}"
        self.slip_draft = f"ps_drf_{uuid.uuid4().hex[:8]}"
        self.slip_approved_unpub = f"ps_app_{uuid.uuid4().hex[:8]}"
        self.slip_emp2 = f"ps_e2_{uuid.uuid4().hex[:8]}"
        self.loop.run_until_complete(self._seed())

    def tearDown(self):
        self.loop.run_until_complete(self._cleanup())

    async def _seed(self):
        now = datetime.now(timezone.utc).isoformat()
        await server.db.organisations.insert_many([
            {"id": self.org_a, "name": "Clock-In Test Institution of Engineering & Sciences", "status": "active", "created_at": now},
            {"id": self.org_b, "name": "Other External College", "status": "active", "created_at": now},
        ])
        await server.db.users.insert_many([
            {
                "id": self.emp1, "org_id": self.org_a, "employee_code": "EMP5D01",
                "email": f"{self.emp1}@test.local", "name": "Dr. Kavya Venkataraman Subramanian",
                "role": "employee", "roles": ["employee"], "department": "Computer Science & Engineering",
                "designation": "Assistant Professor", "active": True, "salary": 95000, "monthly_gross": 95000, "created_at": now,
            },
            {
                "id": self.emp2, "org_id": self.org_a, "employee_code": "EMP5D02",
                "email": f"{self.emp2}@test.local", "name": "Prof. Rohan Deshmukh",
                "role": "employee", "roles": ["employee"], "department": "Electronics",
                "designation": "Associate Professor", "active": True, "salary": 60000, "created_at": now,
            },
            {
                "id": self.emp_b, "org_id": self.org_b, "employee_code": "EXT01",
                "email": f"{self.emp_b}@other.local", "name": "External User",
                "role": "employee", "roles": ["employee"], "department": "General",
                "designation": "Staff", "active": True, "created_at": now,
            },
        ])
        await server.db.payslips.insert_many([
            # 1. Authoritative published canonical payslip matching Stage 12M.5J.1 reference values
            {
                "id": self.slip_ref, "org_id": self.org_a, "user_id": self.emp1, "employee_id": self.emp1,
                "employee_code": "EMP5D01", "employee_name": "Dr. Kavya Venkataraman Subramanian",
                "department": "Computer Science & Engineering", "designation": "Assistant Professor",
                "month": "2027-03", "published": True, "status": "published",
                "payable_days": 31, "standard_days": 31, "lop_days": 0, "overtime_hours": 0,
                "gross_earnings": "37580.65", "total_deductions": "2000.00", "net_pay": "35580.65", "net_pay_str": "35580.65",
                "earnings": {
                    "basic": "22580.65",
                    "hra": "6000.00",
                    "da": "3000.00",
                    "special_allowance": "4000.00",
                    "other_earnings": "0.00",
                    "additional_allowances": [
                        {"name": "Academic Allowance", "amount": "2000.00", "taxable": True},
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
                    "tds": "0.00",
                    "lop_deduction": "0.00",
                    "salary_advance": "0.00",
                    "other_deductions": "0.00",
                },
                "created_at": now,
            },
            # 2. Legacy list-based published payslip
            {
                "id": self.slip_legacy, "org_id": self.org_a, "user_id": self.emp1,
                "employee_code": "EMP5D01", "employee_name": "Dr. Kavya Venkataraman Subramanian",
                "month": "2027-02", "month_label": "February 2027", "published": True, "status": "published",
                "paid_days": 28, "total_days": 28,
                "gross": 35000.00, "total_deductions": 2000.00, "net_pay": 33000.00,
                "earnings": [{"label": "Basic Salary", "amount": 25000.00}, {"label": "HRA", "amount": 10000.00}],
                "deductions": [{"label": "EPF", "amount": 1800.00}, {"label": "Professional Tax", "amount": 200.00}],
                "created_at": now,
            },
            # 3. Incomplete financial record (missing gross_earnings and net_pay)
            {
                "id": self.slip_incomplete, "org_id": self.org_a, "user_id": self.emp1,
                "employee_code": "EMP5D01", "employee_name": "Dr. Kavya Venkataraman Subramanian",
                "month": "2027-01", "published": True, "status": "published",
                "earnings": {"basic": "20000.00"}, "deductions": {"epf_employee": "1800.00"},
                "total_deductions": "1800.00",
                "created_at": now,
            },
            # 4. Legitimate zero payslip (e.g. full-month LOP)
            {
                "id": self.slip_zero, "org_id": self.org_a, "user_id": self.emp1,
                "employee_code": "EMP5D01", "employee_name": "Dr. Kavya Venkataraman Subramanian",
                "month": "2026-12", "published": True, "status": "published",
                "payable_days": 0, "standard_days": 31, "lop_days": 31,
                "gross_earnings": "0.00", "total_deductions": "0.00", "net_pay": "0.00",
                "earnings": {"basic": "0.00"}, "deductions": {},
                "created_at": now,
            },
            # 5. Draft payslip
            {
                "id": self.slip_draft, "org_id": self.org_a, "user_id": self.emp1,
                "employee_code": "EMP5D01", "employee_name": "Dr. Kavya Venkataraman Subramanian",
                "month": "2027-04", "published": False, "status": "draft",
                "gross_earnings": "50000.00", "total_deductions": "2000.00", "net_pay": "48000.00",
                "earnings": {"basic": "50000.00"}, "deductions": {"epf_employee": "2000.00"},
                "created_at": now,
            },
            # 6. Approved but unpublished payslip
            {
                "id": self.slip_approved_unpub, "org_id": self.org_a, "user_id": self.emp1,
                "employee_code": "EMP5D01", "employee_name": "Dr. Kavya Venkataraman Subramanian",
                "month": "2027-05", "published": False, "status": "approved",
                "gross_earnings": "55000.00", "total_deductions": "2000.00", "net_pay": "53000.00",
                "earnings": {"basic": "55000.00"}, "deductions": {"epf_employee": "2000.00"},
                "created_at": now,
            },
            # 7. Employee 2's published payslip in same org
            {
                "id": self.slip_emp2, "org_id": self.org_a, "user_id": self.emp2,
                "employee_code": "EMP5D02", "employee_name": "Prof. Rohan Deshmukh",
                "month": "2027-03", "published": True, "status": "published",
                "gross_earnings": "60000.00", "total_deductions": "2000.00", "net_pay": "58000.00",
                "earnings": {"basic": "60000.00"}, "deductions": {"epf_employee": "2000.00"},
                "created_at": now,
            },
        ])

    async def _cleanup(self):
        await server.db.payslips.delete_many({"org_id": {"$in": [self.org_a, self.org_b]}})
        await server.db.users.delete_many({"org_id": {"$in": [self.org_a, self.org_b]}})
        await server.db.organisations.delete_many({"id": {"$in": [self.org_a, self.org_b]}})

    def _auth(self, uid: str, oid: str, role: str = "employee") -> dict:
        token = server.make_token({"id": uid, "org_id": oid, "role": role, "roles": [role]})
        return {"Authorization": f"Bearer {token}"}

    def test_01_reference_financial_precision_and_a4_pdf_generation(self):
        self.assertEqual(format_indian_currency("22580.65"), "22,580.65")
        self.assertEqual(format_indian_currency("37580.65"), "37,580.65")
        self.assertEqual(format_indian_currency("35580.65"), "35,580.65")
        self.assertEqual(format_indian_currency("2000.00"), "2,000.00")
        self.assertEqual(format_indian_currency("0"), "0.00")
        self.assertEqual(financial_year_for_month("2027-03"), "FY 2026-27")
        self.assertEqual(financial_year_for_month("2027-04"), "FY 2027-28")

        async def run():
            # Detail API exact precision
            st, _, body = await _asgi_request("GET", f"/api/payslips/{self.slip_ref}", self._auth(self.emp1, self.org_a))
            self.assertEqual(st, 200)
            slip = json.loads(body.decode("utf-8"))
            self.assertTrue(slip["financial_data_complete"])
            self.assertEqual(slip["gross"], 37580.65)
            self.assertEqual(slip["total_deductions"], 2000.00)
            self.assertEqual(slip["net_pay"], 35580.65)
            earn_map = {e["label"]: e["amount"] for e in slip["earnings"]}
            self.assertEqual(earn_map["Basic Salary"], 22580.65)
            self.assertEqual(earn_map["House Rent Allowance (HRA)"], 6000.00)
            self.assertEqual(earn_map["Dearness Allowance (DA)"], 3000.00)
            self.assertEqual(earn_map["Special Allowance"], 4000.00)
            self.assertEqual(earn_map["Academic Allowance"], 2000.00)

            # PDF download endpoint
            pst, pheaders, pbytes = await _asgi_request(
                "GET", f"/api/payroll/payslips/{self.slip_ref}/pdf", self._auth(self.emp1, self.org_a)
            )
            self.assertEqual(pst, 200)
            self.assertEqual(pheaders.get("content-type"), "application/pdf")
            self.assertIn('filename="Payslip_EMP5D01_2027-03.pdf"', pheaders.get("content-disposition", ""))
            self.assertTrue(pbytes.startswith(b"%PDF-1.4"))
            self.assertIn(b"/MediaBox [0 0 595.28 841.89]", pbytes)
            self.assertIn(b"/ActualText <FEFF20B9>", pbytes)
            for expected in (
                b"22,580.65", b"6,000.00", b"3,000.00", b"4,000.00", b"2,000.00",
                b"37,580.65", b"35,580.65", b"Academic Allowance", b"March 2027", b"FY 2026-27",
                b"EMP5D01", b"Clock-In Test Institution",
            ):
                self.assertIn(expected, pbytes, f"PDF missing {expected!r}")

            # Legacy list-based PDF also works cleanly
            lst, _, lbytes = await _asgi_request(
                "GET", f"/api/payroll/payslips/{self.slip_legacy}/pdf", self._auth(self.emp1, self.org_a)
            )
            self.assertEqual(lst, 200)
            self.assertTrue(lbytes.startswith(b"%PDF-1.4"))
            self.assertIn(b"35,000.00", lbytes)
            self.assertIn(b"33,000.00", lbytes)

        self.loop.run_until_complete(run())

    def test_02_missing_financial_values_vs_legitimate_zero(self):
        async def run():
            # Incomplete payslip: never silently coerced to 0; PDF blocked with HTTP 422
            st, _, body = await _asgi_request("GET", f"/api/payslips/{self.slip_incomplete}", self._auth(self.emp1, self.org_a))
            self.assertEqual(st, 200)
            inc = json.loads(body.decode("utf-8"))
            self.assertFalse(inc["financial_data_complete"])
            self.assertIsNone(inc["gross"])
            self.assertIsNone(inc["net_pay"])
            self.assertEqual(inc["total_deductions"], 1800.0)
            self.assertIn("gross_earnings", inc["missing_financial_fields"])
            self.assertIn("net_pay", inc["missing_financial_fields"])

            pst, _, pbody = await _asgi_request(
                "GET", f"/api/payroll/payslips/{self.slip_incomplete}/pdf", self._auth(self.emp1, self.org_a)
            )
            self.assertEqual(pst, 422)
            self.assertIn("incomplete", pbody.decode("utf-8").lower())
            # Must not leak salary figures in error payload
            self.assertNotIn("20000", pbody.decode("utf-8"))

            # Legitimate zero payslip: complete=True, exact 0.0 values, PDF allowed
            zst, _, zbody = await _asgi_request("GET", f"/api/payslips/{self.slip_zero}", self._auth(self.emp1, self.org_a))
            self.assertEqual(zst, 200)
            zero_slip = json.loads(zbody.decode("utf-8"))
            self.assertTrue(zero_slip["financial_data_complete"])
            self.assertEqual(zero_slip["gross"], 0.0)
            self.assertEqual(zero_slip["total_deductions"], 0.0)
            self.assertEqual(zero_slip["net_pay"], 0.0)

            zpst, _, zpbytes = await _asgi_request(
                "GET", f"/api/payroll/payslips/{self.slip_zero}/pdf", self._auth(self.emp1, self.org_a)
            )
            self.assertEqual(zpst, 200)
            self.assertIn(b"0.00", zpbytes)

        self.loop.run_until_complete(run())

    def test_03_access_control_matrix_and_documents_isolation(self):
        async def run():
            # Employee 1 list only returns published slips (excludes draft, approved-unpublished, emp2)
            st, _, body = await _asgi_request("GET", "/api/payslips", self._auth(self.emp1, self.org_a))
            self.assertEqual(st, 200)
            ids = {s["id"] for s in json.loads(body.decode("utf-8"))}
            self.assertEqual(ids, {self.slip_ref, self.slip_legacy, self.slip_incomplete, self.slip_zero})
            self.assertNotIn(self.slip_draft, ids)
            self.assertNotIn(self.slip_approved_unpub, ids)
            self.assertNotIn(self.slip_emp2, ids)

            # Employee 1 cannot access Employee 2's slip (detail or PDF)
            s_other, _, _ = await _asgi_request("GET", f"/api/payslips/{self.slip_emp2}", self._auth(self.emp1, self.org_a))
            self.assertIn(s_other, (403, 404))
            p_other, _, _ = await _asgi_request("GET", f"/api/payroll/payslips/{self.slip_emp2}/pdf", self._auth(self.emp1, self.org_a))
            self.assertEqual(p_other, 403)

            # Cross-org employee cannot access Org A slip (detail or PDF)
            s_xorg, _, _ = await _asgi_request("GET", f"/api/payslips/{self.slip_ref}", self._auth(self.emp_b, self.org_b))
            self.assertEqual(s_xorg, 404)
            p_xorg, _, _ = await _asgi_request("GET", f"/api/payroll/payslips/{self.slip_ref}/pdf", self._auth(self.emp_b, self.org_b))
            self.assertEqual(p_xorg, 404)

            # Draft and approved-unpublished slips blocked on both detail and PDF
            for blocked_id in (self.slip_draft, self.slip_approved_unpub):
                sd, _, _ = await _asgi_request("GET", f"/api/payslips/{blocked_id}", self._auth(self.emp1, self.org_a))
                self.assertEqual(sd, 403)
                pd, _, _ = await _asgi_request("GET", f"/api/payroll/payslips/{blocked_id}/pdf", self._auth(self.emp1, self.org_a))
                self.assertEqual(pd, 403)

            # Documents API excludes draft (50k), approved (55k), emp2 (60k), and user.salary (95k*12=11.4L)
            # Published slips sum for emp1: 37580.65 + 35000.00 + 0.00 = 72,580.65 -> rounded "72,581"
            dst, _, dbody = await _asgi_request("GET", "/api/documents", self._auth(self.emp1, self.org_a))
            self.assertEqual(dst, 200)
            docs = json.loads(dbody.decode("utf-8"))
            form16 = next(d for d in docs if str(d.get("id", "")).startswith("form16"))
            self.assertIn("72,581", form16["body"])
            self.assertNotIn("1,140,000", form16["body"])  # Never uses current user.salary * 12

        self.loop.run_until_complete(run())

    def test_04_historical_integrity_subsequent_salary_revision_does_not_alter_published_slip(self):
        async def run():
            # Mutate employee's current salary fields to simulate a later revision (e.g. April 2027 hike to 120,000)
            await server.db.users.update_one(
                {"id": self.emp1},
                {"$set": {"salary": 120000, "monthly_gross": 120000}},
            )
            st, _, body = await _asgi_request("GET", f"/api/payslips/{self.slip_ref}", self._auth(self.emp1, self.org_a))
            self.assertEqual(st, 200)
            slip = json.loads(body.decode("utf-8"))
            self.assertEqual(slip["gross"], 37580.65)
            self.assertEqual(slip["net_pay"], 35580.65)

            pst, _, pbytes = await _asgi_request(
                "GET", f"/api/payroll/payslips/{self.slip_ref}/pdf", self._auth(self.emp1, self.org_a)
            )
            self.assertEqual(pst, 200)
            self.assertIn(b"37,580.65", pbytes)
            self.assertIn(b"35,580.65", pbytes)
            self.assertNotIn(b"1,20,000", pbytes)

        self.loop.run_until_complete(run())


if __name__ == "__main__":
    unittest.main()
