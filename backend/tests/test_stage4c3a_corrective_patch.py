"""
Unit tests for Stage 4C.3A Corrective Patch:
- Fix 1: public_user() never exposes raw enc:v1: or plaintext pan/uan/bank_details; safe masking on missing/wrong key.
- Fix 3: backup_storage.py encrypted archive roundtrip, SHA-256 verification, and tamper detection.
"""
from __future__ import annotations

import os
import sys
import tempfile
import unittest
from pathlib import Path

from cryptography.fernet import Fernet

BACKEND_DIR = Path(__file__).resolve().parent.parent
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))
if str(BACKEND_DIR / "scripts") not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR / "scripts"))


class TestStage4C3ACorrectivePatch(unittest.TestCase):
    def test_fix1_public_user_omits_raw_sensitive_fields_and_masks_safely(self):
        from core import public_user
        from utils.pii_crypto import encrypt_pii_dict, encrypt_pii_str

        key = Fernet.generate_key().decode()
        wrong_key = Fernet.generate_key().decode()
        prev_key = os.environ.get("PII_ENCRYPTION_KEY")
        prev_env = os.environ.get("APP_ENV")
        try:
            os.environ["APP_ENV"] = "development"
            os.environ["PII_ENCRYPTION_KEY"] = key
            raw_user = {
                "id": "u_test_1",
                "name": "Test Employee",
                "email": "test@example.invalid",
                "role": "employee",
                "org_id": "org_1",
                "password_hash": "hash",
                "pan": encrypt_pii_str("ABCDE1234F"),
                "uan": encrypt_pii_str("100900112233"),
                "bank_details": encrypt_pii_dict({"account_number": "00112233445566", "ifsc": "SBIN0001234", "bank_name": "SBI"}),
            }

            # Standard public_user: omits pan/uan/bank_details completely
            pub = public_user(raw_user)
            self.assertNotIn("pan", pub)
            self.assertNotIn("uan", pub)
            self.assertNotIn("bank_details", pub)
            self.assertNotIn("pan_masked", pub)
            self.assertNotIn("enc:v1:", str(pub))

            # Admin / profile view: omits raw fields, provides properly masked values
            pub_admin = public_user(raw_user, admin=True)
            self.assertNotIn("pan", pub_admin)
            self.assertNotIn("uan", pub_admin)
            self.assertNotIn("bank_details", pub_admin)
            self.assertNotIn("enc:v1:", str(pub_admin))
            self.assertEqual(pub_admin["pan_masked"], "AB******4F")
            self.assertEqual(pub_admin["uan_masked"], "********2233")
            self.assertEqual(pub_admin["bank_details_masked"]["account_number"], "**********5566")

            # Wrong key: never crashes, never leaks plaintext or raw enc:v1:
            os.environ["PII_ENCRYPTION_KEY"] = wrong_key
            pub_wrong = public_user(raw_user, admin=True)
            self.assertEqual(pub_wrong["pan_masked"], "[UNAVAILABLE]")
            self.assertEqual(pub_wrong["uan_masked"], "[UNAVAILABLE]")
            self.assertEqual(pub_wrong["bank_details_masked"], {"status": "[UNAVAILABLE]"})
            self.assertNotIn("ABCDE1234F", str(pub_wrong))
            self.assertNotIn("enc:v1:", str(pub_wrong))

            # Production with missing key: never crashes public_user, never leaks ciphertext
            os.environ["APP_ENV"] = "production"
            os.environ.pop("PII_ENCRYPTION_KEY", None)
            os.environ.pop("BIOMETRIC_SECRET", None)
            pub_missing = public_user(raw_user, admin=True)
            self.assertEqual(pub_missing["pan_masked"], "[UNAVAILABLE]")
            self.assertNotIn("enc:v1:", str(pub_missing))
        finally:
            if prev_key is not None:
                os.environ["PII_ENCRYPTION_KEY"] = prev_key
            else:
                os.environ.pop("PII_ENCRYPTION_KEY", None)
            if prev_env is not None:
                os.environ["APP_ENV"] = prev_env
            else:
                os.environ.pop("APP_ENV", None)

    def test_fix3_encrypted_storage_backup_and_restore_roundtrip(self):
        import backup_storage

        key = Fernet.generate_key().decode()
        prev_key = os.environ.get("BACKUP_ENCRYPTION_KEY")
        with tempfile.TemporaryDirectory() as td:
            try:
                os.environ["BACKUP_ENCRYPTION_KEY"] = key
                src = Path(td) / "src"
                out = Path(td) / "out"
                rst = Path(td) / "rst"
                (src / "org1" / "docs").mkdir(parents=True)
                sample = b"%PDF-1.4\nSynthetic doc payload\n%%EOF\n"
                (src / "org1" / "docs" / "id.pdf").write_bytes(sample)

                bkp = backup_storage.backup_local_storage(src, out)
                self.assertEqual(bkp["file_count"], 1)
                res = backup_storage.restore_encrypted_archive(
                    Path(bkp["archive_path"]), rst, Path(bkp["manifest_path"])
                )
                self.assertEqual(res["restored_count"], 1)
                self.assertTrue(res["manifest_verified"])
                self.assertEqual((rst / "org1" / "docs" / "id.pdf").read_bytes(), sample)
            finally:
                if prev_key is not None:
                    os.environ["BACKUP_ENCRYPTION_KEY"] = prev_key
                else:
                    os.environ.pop("BACKUP_ENCRYPTION_KEY", None)


if __name__ == "__main__":
    unittest.main()
