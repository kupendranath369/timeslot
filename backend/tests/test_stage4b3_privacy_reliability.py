"""
Clock-In Stage 4B.3 — Unit Tests for PII Encryption/Masking & Privacy-Safe Log Scrubbing.
"""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parent.parent
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from utils.monitoring import scrub_log_text  # noqa: E402
from utils.pii_crypto import (  # noqa: E402
    decrypt_pii_dict,
    decrypt_pii_str,
    encrypt_pii_dict,
    encrypt_pii_str,
    is_encrypted,
    mask_bank_details,
    mask_pan,
    mask_phone,
    mask_uan,
)


class TestPiiCryptoAndMonitoring(unittest.TestCase):
    def test_str_encrypt_decrypt_idempotent(self):
        enc = encrypt_pii_str("ABCDE1234F")
        self.assertTrue(is_encrypted(enc))
        self.assertNotIn("ABCDE1234F", enc)
        self.assertEqual(encrypt_pii_str(enc), enc)  # idempotent
        self.assertEqual(decrypt_pii_str(enc), "ABCDE1234F")
        self.assertEqual(decrypt_pii_str("PLAIN123"), "PLAIN123")  # legacy plaintext readable

    def test_dict_encrypt_decrypt_and_mask(self):
        bank = {"account_number": "123456789012", "ifsc": "SBIN0001234"}
        enc = encrypt_pii_dict(bank)
        self.assertTrue(is_encrypted(enc))
        self.assertEqual(decrypt_pii_dict(enc), bank)
        masked = mask_bank_details(enc)
        self.assertTrue(masked["account_number"].endswith("9012"))
        self.assertNotIn("123456", masked["account_number"])

    def test_masking_helpers(self):
        self.assertEqual(mask_pan("ABCDE1234F"), "AB******4F")
        self.assertEqual(mask_uan("100123456789"), "********6789")
        self.assertEqual(mask_phone("+919876543210"), "*********3210")

    def test_log_scrubbing_redacts_secrets_and_gps(self):
        raw = "Authorization: Bearer eyJhbGci.secret.tok password=MySecret123 lat=17.385012 lng=78.486712 pan=ABCDE1234F"
        clean = scrub_log_text(raw)
        self.assertNotIn("eyJhbGci", clean)
        self.assertNotIn("MySecret123", clean)
        self.assertNotIn("17.385012", clean)
        self.assertNotIn("78.486712", clean)
        self.assertNotIn("ABCDE1234F", clean)
        self.assertIn("[GPS_REDACTED]", clean)
        self.assertIn("[REDACTED]", clean)


if __name__ == "__main__":
    unittest.main()
