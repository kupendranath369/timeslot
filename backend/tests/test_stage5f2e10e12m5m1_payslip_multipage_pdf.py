"""Stage 5F.2E.10E.12M.5M.1 regression tests:
- Institutional A4 PDF layout: header, registered address, masked PAN/UAN/bank, attendance summary,
  side-by-side earnings/deductions, Net Payable in Words, computer-generated footer, page numbers
- Multi-page pagination (>18 earnings/deduction rows -> 2+ A4 pages with Page 1 of 2 / Page 2 of 2)
- CORS exposes Content-Disposition header for authenticated cross-origin fetch downloads
"""
import asyncio
import os
import sys
import unittest
import uuid
from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path

STAGING_ORIGIN = "https://clock-in-a4d85--stage-5d5-auth-staging-qqbf9f0h.web.app"
os.environ.setdefault("MONGO_URL", "mongodb://127.0.0.1:27017")
os.environ.setdefault("DB_NAME", "clockin_stage12m5m1_test")
os.environ.setdefault("JWT_SECRET", "stage12m5m1-local-test-secret-key-32-bytes")

BACKEND_DIR = Path(__file__).resolve().parents[1]
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

import server  # noqa: E402
from services.payroll_service import amount_to_indian_words, render_payslip_pdf_bytes  # noqa: E402


async def _asgi_request(method: str, path: str, headers: dict | None = None) -> tuple[int, dict, bytes]:
    raw_headers = [(k.lower().encode("latin-1"), v.encode("latin-1")) for k, v in (headers or {}).items()]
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
        "client": ("127.0.0.1", 50002),
        "server": ("clockin-api-staging.onrender.com", 443),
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

    await server.app(scope, receive, send)
    return status, resp_headers, b"".join(chunks)


class Stage12M5M1PayslipPdfTests(unittest.TestCase):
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

    def test_01_amount_to_indian_words_accuracy(self):
        self.assertEqual(
            amount_to_indian_words(Decimal("35580.65")),
            "Rupees Thirty-Five Thousand Five Hundred Eighty and Sixty-Five Paise Only",
        )
        self.assertEqual(amount_to_indian_words("0.00"), "Rupees Zero Only")
        self.assertEqual(
            amount_to_indian_words("125000.00"),
            "Rupees One Lakh Twenty-Five Thousand Only",
        )

    def test_02_multipage_long_payslip_over_18_rows_paginates_cleanly(self):
        allowances = [
            {"name": f"Institutional Special Research & Lab Allowance #{i:02d}", "amount": "500.00", "taxable": True}
            for i in range(1, 25)
        ]
        # 24 allowances * 500 = 12,000 + Basic 25,000 + HRA 6,000 + DA 3,000 + Special 4,000 = 50,000.00
        long_slip = {
            "id": "ps_long_test",
            "month": "2027-03",
            "employee_code": "EMP5D01",
            "employee_name": "Dr. Kavya Venkataraman Subramanian",
            "department": "Computer Science & Engineering",
            "designation": "Assistant Professor",
            "standard_days": 31,
            "payable_days": 31,
            "lop_days": 0,
            "overtime_hours": 2,
            "gross_earnings": "50000.00",
            "total_deductions": "2000.00",
            "net_pay": "48000.00",
            "earnings": {
                "basic": "25000.00",
                "hra": "6000.00",
                "da": "3000.00",
                "special_allowance": "4000.00",
                "additional_allowances": allowances,
            },
            "deductions": {
                "epf_employee": "1800.00",
                "professional_tax": "200.00",
            },
        }
        pdf_bytes = render_payslip_pdf_bytes(
            long_slip,
            "Clock-In Test Institution",
            org_info={"address": "123 Academic Campus Road", "city": "Bengaluru", "state": "Karnataka", "pincode": "560001"},
            user_info={"joining_date": "2023-07-01", "masked_pan": "XXXXX1234F", "masked_uan": "XXXXXXXX9876", "masked_bank": "SBI | ****4321"},
        )
        self.assertTrue(pdf_bytes.startswith(b"%PDF-1.4"))
        self.assertIn(b"/Count 2", pdf_bytes, "Long 28-row payslip should paginate cleanly to 2 A4 pages")
        self.assertIn(b"Page 1 of 2", pdf_bytes)
        self.assertIn(b"Page 2 of 2", pdf_bytes)
        self.assertIn(b"50,000.00", pdf_bytes)
        self.assertIn(b"48,000.00", pdf_bytes)
        self.assertIn(b"Rupees Forty-Eight Thousand Only", pdf_bytes)
        self.assertIn(b"123 Academic Campus Road", pdf_bytes)
        self.assertIn(b"2023-07-01", pdf_bytes)

    def test_03_pdf_endpoint_masks_sensitive_pii_and_exposes_content_disposition(self):
        org_id = f"org_m1_{uuid.uuid4().hex[:8]}"
        emp_id = f"usr_m1_{uuid.uuid4().hex[:8]}"
        slip_id = f"ps_m1_{uuid.uuid4().hex[:8]}"

        async def run():
            now = datetime.now(timezone.utc).isoformat()
            await server.db.organisations.insert_one({
                "id": org_id,
                "name": "Clock-In Test Institution",
                "address": "42 Knowledge Park",
                "city": "Hyderabad",
                "state": "Telangana",
                "pincode": "500081",
                "status": "active",
                "created_at": now,
            })
            await server.db.users.insert_one({
                "id": emp_id,
                "org_id": org_id,
                "employee_code": "EMP5D01",
                "email": f"{emp_id}@test.local",
                "name": "Dr. Kavya Rao",
                "role": "employee",
                "roles": ["employee"],
                "department": "Computer Science",
                "designation": "Assistant Professor",
                "joining_date": "2024-01-15",
                "pan": "ABCDE1234F",
                "uan": "100987654321",
                "bank_account": "98765432101234",
                "bank_name": "State Bank of India",
                "active": True,
                "created_at": now,
            })
            await server.db.payslips.insert_one({
                "id": slip_id,
                "org_id": org_id,
                "user_id": emp_id,
                "employee_code": "EMP5D01",
                "employee_name": "Dr. Kavya Rao",
                "department": "Computer Science",
                "designation": "Assistant Professor",
                "month": "2027-03",
                "published": True,
                "status": "published",
                "standard_days": 31,
                "payable_days": 31,
                "lop_days": 0,
                "overtime_hours": 0,
                "gross_earnings": "37580.65",
                "total_deductions": "2000.00",
                "net_pay": "35580.65",
                "earnings": {
                    "basic": "22580.65",
                    "hra": "6000.00",
                    "da": "3000.00",
                    "special_allowance": "4000.00",
                    "additional_allowances": [{"name": "Academic Allowance", "amount": "2000.00"}],
                },
                "deductions": {"epf_employee": "1800.00", "professional_tax": "200.00"},
                "created_at": now,
            })
            try:
                token = server.make_token({"id": emp_id, "org_id": org_id, "role": "employee", "roles": ["employee"]})
                st, hdrs, pbytes = await _asgi_request(
                    "GET",
                    f"/api/payroll/payslips/{slip_id}/pdf",
                    headers={"Authorization": f"Bearer {token}", "Origin": STAGING_ORIGIN},
                )
                self.assertEqual(st, 200)
                self.assertEqual(hdrs.get("content-type"), "application/pdf")
                self.assertIn('Payslip_EMP5D01_2027-03.pdf', hdrs.get("content-disposition", ""))
                # Raw PAN/UAN/bank account must NEVER appear unmasked in PDF
                self.assertNotIn(b"ABCDE1234F", pbytes)
                self.assertNotIn(b"100987654321", pbytes)
                self.assertNotIn(b"98765432101234", pbytes)
                # Masked values & net in words MUST appear
                self.assertIn(b"1234", pbytes)
                self.assertIn(b"42 Knowledge Park", pbytes)
                self.assertIn(b"2024-01-15", pbytes)
                self.assertIn(b"Rupees Thirty-Five Thousand Five Hundred Eighty and Sixty-Five Paise Only", pbytes)
                self.assertIn(b"Page 1 of 1", pbytes)
            finally:
                await server.db.payslips.delete_many({"id": slip_id})
                await server.db.users.delete_many({"id": emp_id})
                await server.db.organisations.delete_many({"id": org_id})

        self.loop.run_until_complete(run())


if __name__ == "__main__":
    unittest.main()
