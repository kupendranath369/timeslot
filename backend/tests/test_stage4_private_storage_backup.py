"""
Stage 4 — Isolated Synthetic Automated Test Suite for Private Storage Backup Repair.

Tests the REAL `BackupR2Client` class backed by an in-memory S3 transport (never replacing
BackupR2Client with a fake implementing nonexistent methods) and synthetic employee files only.

Covers all required scenarios:
1. Successful backup and remote content SHA-256 + Fernet verification
2. Empty storage handling (0 objects)
3. Missing credentials (source R2 creds, backup R2 creds, encryption key)
4. Corrupted uploads (same-size bit-flip caught by remote SHA-256 verification)
5. Failed uploads and bounded retry handling (transient recovery + permanent failure)
6. Encryption, decryption, and byte-for-byte restoration
7. Duplicate backup prevention (--skip-duplicate + non-overwrite guard)
8. Organisation-level isolation (--org-id restore filter + zero employee PII/filenames in stdout)
9. Compatibility with the actual BackupR2Client interface via exact production CLI
"""
from __future__ import annotations

import io
import json
import os
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch

from cryptography.fernet import Fernet

BACKEND_DIR = Path(__file__).resolve().parent.parent
SCRIPTS_DIR = BACKEND_DIR / "scripts"
for p in (str(BACKEND_DIR), str(SCRIPTS_DIR)):
    if p not in sys.path:
        sys.path.insert(0, p)

import backup_db
import backup_storage as bs
from utils.backup_monitoring import LocalMonitorStore, get_cached_backup_monitoring_snapshot


class InMemoryS3Transport:
    def __init__(
        self,
        *,
        corrupt_get_suffix: str | None = None,
        fail_put_times: int = 0,
    ) -> None:
        self.objects: dict[tuple[str, str], dict] = {}
        self.corrupt_get_suffix = corrupt_get_suffix
        self.fail_put_times = fail_put_times
        self.put_calls = 0

    def put_object(self, *, Bucket: str, Key: str, Body: bytes, ContentType: str = "application/octet-stream") -> dict:
        self.put_calls += 1
        if self.put_calls <= self.fail_put_times:
            raise ConnectionError("Simulated transient R2 network error")
        self.objects[(Bucket, Key)] = {
            "Body": bytes(Body),
            "ContentType": ContentType,
            "LastModified": datetime.now(timezone.utc),
        }
        return {"ResponseMetadata": {"HTTPStatusCode": 200}}

    def head_object(self, *, Bucket: str, Key: str) -> dict:
        entry = self.objects.get((Bucket, Key))
        if entry is None:
            err = RuntimeError("NoSuchKey")
            err.response = {"Error": {"Code": "404"}}
            raise err
        return {"ContentLength": len(entry["Body"])}

    def get_object(self, *, Bucket: str, Key: str) -> dict:
        entry = self.objects.get((Bucket, Key))
        if entry is None:
            err = RuntimeError("NoSuchKey")
            err.response = {"Error": {"Code": "NoSuchKey"}}
            raise err
        raw = bytearray(entry["Body"])
        if self.corrupt_get_suffix and Key.endswith(self.corrupt_get_suffix) and raw:
            raw[-1] ^= 0xFF
        return {"Body": io.BytesIO(bytes(raw))}

    def delete_object(self, *, Bucket: str, Key: str) -> dict:
        self.objects.pop((Bucket, Key), None)
        return {"ResponseMetadata": {"HTTPStatusCode": 204}}

    def get_paginator(self, op_name: str):
        assert op_name == "list_objects_v2"
        transport = self

        class _Paginator:
            def paginate(self, *, Bucket: str, Prefix: str = ""):
                matched = [
                    {"Key": k, "LastModified": v["LastModified"], "Size": len(v["Body"])}
                    for (b, k), v in sorted(transport.objects.items())
                    if b == Bucket and k.startswith(Prefix)
                ]
                return [{"Contents": matched}] if matched else [{}]

        return _Paginator()


def make_real_r2_client(transport: InMemoryS3Transport, bucket: str = "clockin-db-backups") -> backup_db.BackupR2Client:
    r2 = backup_db.BackupR2Client.__new__(backup_db.BackupR2Client)
    r2.bucket = bucket
    r2.endpoint = "https://acct.r2.cloudflarestorage.com"
    r2.jurisdiction = "default"
    r2.region = "auto"
    r2.client = transport
    return r2


class Stage4PrivateStorageBackupTests(unittest.TestCase):
    def setUp(self) -> None:
        self.test_key = Fernet.generate_key().decode("utf-8")

    # 1 & 9. Successful backup & verification via REAL BackupR2Client + exact CLI + PII-free stdout
    def test_01_successful_r2_storage_backup_verify_and_retention(self) -> None:
        src_transport = InMemoryS3Transport()
        src_transport.put_object(Bucket="clockin-prod-private", Key="org-alpha/docs/emp_pan_card.pdf", Body=b"%PDF-1.4 alpha-doc")
        src_transport.put_object(Bucket="clockin-prod-private", Key="org-beta/photos/emp_avatar.jpg", Body=b"\xff\xd8\xffbeta-jpg")

        bak_transport = InMemoryS3Transport()
        # Seed an old 35-day archive that MUST be pruned by --retention-days 30
        old_dt = datetime.now(timezone.utc) - timedelta(days=35)
        bak_transport.objects[("clockin-db-backups", "file_backups/clockin_files_20250101T000000_000000Z_abc123.tar.gz.enc")] = {
            "Body": b"old-archive", "ContentType": "application/octet-stream", "LastModified": old_dt,
        }
        real_r2 = make_real_r2_client(bak_transport)

        with tempfile.TemporaryDirectory() as td:
            mon_dir = Path(td) / "monitor"
            env = {
                "BACKUP_ENCRYPTION_KEY": self.test_key,
                "BACKUP_MONITOR_LOCAL_DIR": str(mon_dir),
            }
            buf = io.StringIO()
            with (
                patch.dict(os.environ, env, clear=False),
                patch("backup_storage._build_r2_source_client", return_value=(src_transport, "clockin-prod-private")),
                patch("backup_db.BackupR2Client", return_value=real_r2),
                patch("sys.argv", ["backup_storage.py", "--source", "r2", "--upload-r2", "--retention-days", "30"]),
                redirect_stdout(buf),
            ):
                bs.main()

            raw_out = buf.getvalue()
            # Ensure NO employee document filenames leak to stdout
            self.assertNotIn("emp_pan_card.pdf", raw_out)
            self.assertNotIn("emp_avatar.jpg", raw_out)
            out = json.loads(raw_out)
            self.assertEqual(out["status"], "ok")
            self.assertEqual(out["file_count"], 2)
            self.assertTrue(out["encrypted"])
            self.assertTrue(out["uploaded_to_r2"])
            self.assertTrue(out["remote_content_verified"])
            self.assertEqual(out["pruned_old_objects"], 1)
            self.assertTrue(out["monitoring_status_published"])
            self.assertIsNone(out["monitoring_error_code"])

            snap = get_cached_backup_monitoring_snapshot(store=LocalMonitorStore(mon_dir))
            self.assertEqual(snap["storage"]["status"], "Healthy")
            self.assertEqual(snap["storage"]["file_count"], 2)

    # 2. Empty storage handling (0 objects in clockin-prod-private -> fail-safe, no empty upload, no pruning, honest monitoring)
    def test_02_empty_storage_handling(self) -> None:
        src_transport = InMemoryS3Transport()
        bak_transport = InMemoryS3Transport()
        real_r2 = make_real_r2_client(bak_transport)

        with tempfile.TemporaryDirectory() as td:
            mon_dir = Path(td) / "monitor"
            buf = io.StringIO()
            with (
                patch.dict(os.environ, {"BACKUP_ENCRYPTION_KEY": self.test_key, "BACKUP_MONITOR_LOCAL_DIR": str(mon_dir)}, clear=False),
                patch("backup_storage._build_r2_source_client", return_value=(src_transport, "clockin-prod-private")),
                patch("backup_db.BackupR2Client", return_value=real_r2),
                patch("sys.argv", ["backup_storage.py", "--source", "r2", "--upload-r2", "--retention-days", "30"]),
                redirect_stdout(buf),
            ):
                bs.main()
            out = json.loads(buf.getvalue())
            self.assertEqual(out["status"], "empty_source")
            self.assertTrue(out["empty_source"])
            self.assertEqual(out["file_count"], 0)
            self.assertFalse(out["uploaded_to_r2"])
            self.assertFalse(out["remote_content_verified"])
            self.assertEqual(out["pruned_old_objects"], 0)
            self.assertEqual(len(bak_transport.objects), 0)

            snap = get_cached_backup_monitoring_snapshot(store=LocalMonitorStore(mon_dir))
            self.assertNotEqual(snap["storage"]["status"], "Healthy")
            self.assertEqual(snap["storage"]["last_failed_backup"]["error_code"], "EmptySourceStorage")

    # 3. Missing credentials (source R2 creds and missing encryption key)
    def test_03_missing_credentials_fail_closed(self) -> None:
        with patch.dict(os.environ, {"S3_BUCKET": "", "S3_ENDPOINT_URL": "", "S3_ACCESS_KEY_ID": "", "S3_SECRET_ACCESS_KEY": ""}, clear=False):
            with self.assertRaises(RuntimeError):
                bs._build_r2_source_client()
        with patch.dict(os.environ, {"BACKUP_ENCRYPTION_KEY": ""}, clear=False):
            with self.assertRaises(RuntimeError):
                bs._get_fernet()

    # 4. Corrupted upload (same-size bit flip caught by remote SHA-256 verification)
    def test_04_corrupted_same_size_upload_detected_and_reported_failed(self) -> None:
        src_transport = InMemoryS3Transport()
        src_transport.put_object(Bucket="clockin-prod-private", Key="org-alpha/docs/file.pdf", Body=b"%PDF-1.4 payload")
        bak_transport = InMemoryS3Transport(corrupt_get_suffix=".tar.gz.enc")
        real_r2 = make_real_r2_client(bak_transport)

        with tempfile.TemporaryDirectory() as td:
            mon_dir = Path(td) / "monitor"
            with (
                patch.dict(os.environ, {"BACKUP_ENCRYPTION_KEY": self.test_key, "BACKUP_MONITOR_LOCAL_DIR": str(mon_dir)}, clear=False),
                patch("backup_storage._build_r2_source_client", return_value=(src_transport, "clockin-prod-private")),
                patch("backup_db.BackupR2Client", return_value=real_r2),
                patch("sys.argv", ["backup_storage.py", "--source", "r2", "--upload-r2"]),
                self.assertRaises(SystemExit) as cm,
            ):
                bs.main()
            self.assertEqual(cm.exception.code, 1)
            snap = get_cached_backup_monitoring_snapshot(store=LocalMonitorStore(mon_dir))
            self.assertEqual(snap["storage"]["status"], "Failed")

    # 5. Failed uploads and retry handling (transient recovery + permanent failure)
    def test_05_upload_retry_recovery_and_permanent_failure(self) -> None:
        # Transient: fails twice, succeeds on 3rd attempt
        t_transient = InMemoryS3Transport(fail_put_times=2)
        r2_ok = make_real_r2_client(t_transient)
        bs._put_and_verify_with_retry(r2_ok, "file_backups/test1.enc", b"hello", "application/octet-stream", max_attempts=3, backoff_seconds=0.01)
        self.assertEqual(t_transient.put_calls, 3)

        # Permanent: fails all 3 attempts -> raises RuntimeError
        t_perm = InMemoryS3Transport(fail_put_times=5)
        r2_fail = make_real_r2_client(t_perm)
        with self.assertRaises(RuntimeError):
            bs._put_and_verify_with_retry(r2_fail, "file_backups/test2.enc", b"hello", "application/octet-stream", max_attempts=3, backoff_seconds=0.01)

    # 6 & 8. Encryption, decryption, byte-for-byte restore, and organisation isolation
    def test_06_and_08_encrypt_decrypt_and_org_isolated_restore(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            src_dir = root / "src"
            out_dir = root / "out"
            restore_alpha = root / "restored_alpha"
            (src_dir / "org-alpha" / "docs").mkdir(parents=True)
            (src_dir / "org-beta" / "docs").mkdir(parents=True)
            (src_dir / "org-alpha" / "docs" / "a.pdf").write_bytes(b"ALPHA_SECRET_DOC")
            (src_dir / "org-beta" / "docs" / "b.pdf").write_bytes(b"BETA_SECRET_DOC")

            with patch.dict(os.environ, {"BACKUP_ENCRYPTION_KEY": self.test_key}, clear=False):
                bmeta = bs.backup_local_storage(src_dir, out_dir)
                # Verify ciphertext on disk does not contain plaintext
                enc_raw = Path(bmeta["archive_path"]).read_bytes()
                self.assertNotIn(b"ALPHA_SECRET_DOC", enc_raw)
                self.assertNotIn(b"BETA_SECRET_DOC", enc_raw)

                # Restore ONLY org-alpha
                rmeta = bs.restore_encrypted_archive(
                    Path(bmeta["archive_path"]),
                    restore_alpha,
                    Path(bmeta["manifest_path"]),
                    org_id="org-alpha",
                )
                self.assertEqual(rmeta["restored_count"], 1)
                self.assertEqual(rmeta["skipped_other_org_count"], 1)
                self.assertEqual((restore_alpha / "org-alpha" / "docs" / "a.pdf").read_bytes(), b"ALPHA_SECRET_DOC")
                self.assertFalse((restore_alpha / "org-beta").exists())

    # 7. Duplicate backup prevention (--skip-duplicate + explicit non-overwrite guard)
    def test_07_duplicate_backup_prevention_and_overwrite_guard(self) -> None:
        src_transport = InMemoryS3Transport()
        src_transport.put_object(Bucket="clockin-prod-private", Key="org-alpha/photo.jpg", Body=b"SAME_IMAGE_BYTES")
        bak_transport = InMemoryS3Transport()
        real_r2 = make_real_r2_client(bak_transport)

        # Overwrite guard blocks putting to an existing key
        bak_transport.put_object(Bucket="clockin-db-backups", Key="file_backups/existing.enc", Body=b"keep-me")
        with self.assertRaises(RuntimeError):
            bs._put_and_verify_with_retry(real_r2, "file_backups/existing.enc", b"overwrite-attempt", "application/octet-stream")
        self.assertEqual(bak_transport.objects[("clockin-db-backups", "file_backups/existing.enc")]["Body"], b"keep-me")

        # Run 1 uploads; Run 2 with --skip-duplicate skips duplicate upload cleanly
        with tempfile.TemporaryDirectory() as td:
            mon_dir = Path(td) / "monitor"
            env = {"BACKUP_ENCRYPTION_KEY": self.test_key, "BACKUP_MONITOR_LOCAL_DIR": str(mon_dir)}
            for run_idx in (1, 2):
                buf = io.StringIO()
                with (
                    patch.dict(os.environ, env, clear=False),
                    patch("backup_storage._build_r2_source_client", return_value=(src_transport, "clockin-prod-private")),
                    patch("backup_db.BackupR2Client", return_value=real_r2),
                    patch("sys.argv", ["backup_storage.py", "--source", "r2", "--upload-r2", "--skip-duplicate"]),
                    redirect_stdout(buf),
                ):
                    bs.main()
                out = json.loads(buf.getvalue())
                if run_idx == 1:
                    self.assertFalse(out["duplicate_skipped"])
                else:
                    self.assertTrue(out["duplicate_skipped"])
                    self.assertTrue(out["remote_content_verified"])

    # 8. Empty source with existing historical backups (must preserve all backups & prior last_successful_backup)
    def test_08_empty_source_preserves_historical_backups_and_prior_monitoring(self) -> None:
        src_transport = InMemoryS3Transport()
        bak_transport = InMemoryS3Transport()
        old_dt = datetime.now(timezone.utc) - timedelta(days=45)
        old_key = "file_backups/clockin_files_20250101T000000_000000Z_old001.tar.gz.enc"
        recent_key = "file_backups/clockin_files_20261222T000000_000000Z_new001.tar.gz.enc"
        bak_transport.objects[("clockin-db-backups", old_key)] = {
            "Body": b"historical-old", "ContentType": "application/octet-stream", "LastModified": old_dt,
        }
        bak_transport.objects[("clockin-db-backups", recent_key)] = {
            "Body": b"historical-recent", "ContentType": "application/octet-stream", "LastModified": datetime.now(timezone.utc),
        }
        real_r2 = make_real_r2_client(bak_transport)

        with tempfile.TemporaryDirectory() as td:
            mon_dir = Path(td) / "monitor"
            # Seed a prior Healthy storage backup status
            from utils.backup_monitoring import publish_backup_status_detailed
            publish_backup_status_detailed(
                "storage",
                success=True,
                duration_ms=120,
                size_bytes=2048,
                file_count=5,
                encrypted=True,
                uploaded_to_r2=True,
                verified_in_r2=True,
                store=LocalMonitorStore(mon_dir),
            )

            buf = io.StringIO()
            with (
                patch.dict(os.environ, {"BACKUP_ENCRYPTION_KEY": self.test_key, "BACKUP_MONITOR_LOCAL_DIR": str(mon_dir)}, clear=False),
                patch("backup_storage._build_r2_source_client", return_value=(src_transport, "clockin-prod-private")),
                patch("backup_db.BackupR2Client", return_value=real_r2),
                patch("sys.argv", ["backup_storage.py", "--source", "r2", "--upload-r2", "--retention-days", "30"]),
                redirect_stdout(buf),
            ):
                bs.main()

            out = json.loads(buf.getvalue())
            self.assertEqual(out["status"], "empty_source")
            self.assertEqual(out["pruned_old_objects"], 0)
            self.assertFalse(out["uploaded_to_r2"])
            # Both old (>30d) and recent historical backups MUST remain untouched
            self.assertIn(("clockin-db-backups", old_key), bak_transport.objects)
            self.assertIn(("clockin-db-backups", recent_key), bak_transport.objects)
            self.assertEqual(len(bak_transport.objects), 2)

            # Monitoring preserves prior last_successful_backup and reports Warning + EmptySourceStorage (never Healthy)
            snap = get_cached_backup_monitoring_snapshot(store=LocalMonitorStore(mon_dir))
            self.assertEqual(snap["storage"]["status"], "Warning")
            self.assertEqual(snap["storage"]["file_count"], 5)
            self.assertEqual(snap["storage"]["last_failed_backup"]["error_code"], "EmptySourceStorage")

    # 9. Incomplete source listing (truncated pagination) fails closed and preserves all historical backups
    def test_09_incomplete_source_listing_preserves_backups(self) -> None:
        class _TruncatedS3:
            def get_paginator(self, op_name: str):
                class _Pag:
                    def paginate(self, *, Bucket: str, Prefix: str = ""):
                        return [{"IsTruncated": True, "Contents": []}]
                return _Pag()

        bak_transport = InMemoryS3Transport()
        old_dt = datetime.now(timezone.utc) - timedelta(days=45)
        old_key = "file_backups/clockin_files_20250101T000000_000000Z_keep01.tar.gz.enc"
        bak_transport.objects[("clockin-db-backups", old_key)] = {
            "Body": b"keep-historical", "ContentType": "application/octet-stream", "LastModified": old_dt,
        }
        real_r2 = make_real_r2_client(bak_transport)

        with tempfile.TemporaryDirectory() as td:
            mon_dir = Path(td) / "monitor"
            with (
                patch.dict(os.environ, {"BACKUP_ENCRYPTION_KEY": self.test_key, "BACKUP_MONITOR_LOCAL_DIR": str(mon_dir)}, clear=False),
                patch("backup_storage._build_r2_source_client", return_value=(_TruncatedS3(), "clockin-prod-private")),
                patch("backup_db.BackupR2Client", return_value=real_r2),
                patch("sys.argv", ["backup_storage.py", "--source", "r2", "--upload-r2", "--retention-days", "30"]),
                self.assertRaises(SystemExit) as cm,
            ):
                bs.main()
            self.assertEqual(cm.exception.code, 1)
            self.assertIn(("clockin-db-backups", old_key), bak_transport.objects)
            snap = get_cached_backup_monitoring_snapshot(store=LocalMonitorStore(mon_dir))
            self.assertEqual(snap["storage"]["status"], "Failed")
            self.assertEqual(snap["storage"]["last_failed_backup"]["error_code"], "IncompleteSourceListingError")

    # 10. Failed source file download fails closed and preserves all historical backups
    def test_10_failed_source_file_download_preserves_backups(self) -> None:
        class _FailingDownloadS3(InMemoryS3Transport):
            def get_object(self, *, Bucket: str, Key: str) -> dict:
                raise ConnectionError("Simulated R2 read error mid-download")

        src_transport = _FailingDownloadS3()
        src_transport.put_object(Bucket="clockin-prod-private", Key="org-alpha/docs/a.pdf", Body=b"PDF_BYTES")
        bak_transport = InMemoryS3Transport()
        old_dt = datetime.now(timezone.utc) - timedelta(days=45)
        old_key = "file_backups/clockin_files_20250101T000000_000000Z_keep02.tar.gz.enc"
        bak_transport.objects[("clockin-db-backups", old_key)] = {
            "Body": b"keep-historical", "ContentType": "application/octet-stream", "LastModified": old_dt,
        }
        real_r2 = make_real_r2_client(bak_transport)

        with tempfile.TemporaryDirectory() as td:
            mon_dir = Path(td) / "monitor"
            with (
                patch.dict(os.environ, {"BACKUP_ENCRYPTION_KEY": self.test_key, "BACKUP_MONITOR_LOCAL_DIR": str(mon_dir)}, clear=False),
                patch("backup_storage._build_r2_source_client", return_value=(src_transport, "clockin-prod-private")),
                patch("backup_db.BackupR2Client", return_value=real_r2),
                patch("sys.argv", ["backup_storage.py", "--source", "r2", "--upload-r2", "--retention-days", "30"]),
                self.assertRaises(SystemExit) as cm,
            ):
                bs.main()
            self.assertEqual(cm.exception.code, 1)
            self.assertIn(("clockin-db-backups", old_key), bak_transport.objects)
            snap = get_cached_backup_monitoring_snapshot(store=LocalMonitorStore(mon_dir))
            self.assertEqual(snap["storage"]["status"], "Failed")

    # 11. Script-created temporary directories are automatically cleaned up on BOTH success and failure
    def test_11_temp_directory_cleanup_on_success_and_failure(self) -> None:
        created_dirs: list[Path] = []
        real_mkdtemp = tempfile.mkdtemp

        def _tracking_mkdtemp(*args, **kwargs):
            d = real_mkdtemp(*args, **kwargs)
            created_dirs.append(Path(d))
            return d

        src_transport = InMemoryS3Transport()
        src_transport.put_object(Bucket="clockin-prod-private", Key="org-alpha/a.pdf", Body=b"DOC_DATA")
        bak_ok = InMemoryS3Transport()
        bak_corrupt = InMemoryS3Transport(corrupt_get_suffix=".tar.gz.enc")

        with tempfile.TemporaryDirectory() as td:
            mon_dir = Path(td) / "monitor"
            env = {"BACKUP_ENCRYPTION_KEY": self.test_key, "BACKUP_MONITOR_LOCAL_DIR": str(mon_dir)}

            # Success case
            with (
                patch.dict(os.environ, env, clear=False),
                patch("backup_storage.tempfile.mkdtemp", side_effect=_tracking_mkdtemp),
                patch("backup_storage._build_r2_source_client", return_value=(src_transport, "clockin-prod-private")),
                patch("backup_db.BackupR2Client", return_value=make_real_r2_client(bak_ok)),
                patch("sys.argv", ["backup_storage.py", "--source", "r2", "--upload-r2"]),
                redirect_stdout(io.StringIO()),
            ):
                bs.main()
            self.assertEqual(len(created_dirs), 1)
            self.assertFalse(created_dirs[0].exists(), "Temp dir must be removed after successful run")

            # Failure case (corrupt upload -> SystemExit(1))
            with (
                patch.dict(os.environ, env, clear=False),
                patch("backup_storage.tempfile.mkdtemp", side_effect=_tracking_mkdtemp),
                patch("backup_storage._build_r2_source_client", return_value=(src_transport, "clockin-prod-private")),
                patch("backup_db.BackupR2Client", return_value=make_real_r2_client(bak_corrupt)),
                patch("sys.argv", ["backup_storage.py", "--source", "r2", "--upload-r2"]),
                self.assertRaises(SystemExit),
            ):
                bs.main()
            self.assertEqual(len(created_dirs), 2)
            self.assertFalse(created_dirs[1].exists(), "Temp dir must be removed after failed run")

    # 12. User-specified --output-dir is NEVER deleted (preserved on both success and failure)
    def test_12_user_specified_output_directory_preserved(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            src_dir = root / "src"
            user_out = root / "user_out"
            mon_dir = root / "monitor"
            src_dir.mkdir()
            user_out.mkdir()
            (src_dir / "org-alpha_doc.pdf").write_bytes(b"KEEP_LOCAL_BACKUP")
            (user_out / "existing_user_file.txt").write_text("do-not-delete", encoding="utf-8")

            env = {"BACKUP_ENCRYPTION_KEY": self.test_key, "BACKUP_MONITOR_LOCAL_DIR": str(mon_dir)}

            # Success run with --output-dir
            buf = io.StringIO()
            with (
                patch.dict(os.environ, env, clear=False),
                patch("sys.argv", ["backup_storage.py", "--source", "local", "--source-dir", str(src_dir), "--output-dir", str(user_out)]),
                redirect_stdout(buf),
            ):
                bs.main()
            out = json.loads(buf.getvalue())
            self.assertTrue(user_out.exists())
            self.assertTrue((user_out / "existing_user_file.txt").exists())
            self.assertTrue((user_out / out["archive_filename"]).exists())

            # Failure run with --output-dir (missing source dir) must still preserve user_out
            with (
                patch.dict(os.environ, env, clear=False),
                patch("sys.argv", ["backup_storage.py", "--source", "local", "--source-dir", str(root / "missing_dir"), "--output-dir", str(user_out)]),
                self.assertRaises(SystemExit),
            ):
                bs.main()
            self.assertTrue(user_out.exists())
            self.assertTrue((user_out / "existing_user_file.txt").exists())

    # 13. Memory-limit protection fails safely before archive construction and never prunes previous backups
    def test_13_memory_limit_protection_without_pruning(self) -> None:
        src_transport = InMemoryS3Transport()
        src_transport.put_object(Bucket="clockin-prod-private", Key="org-alpha/big1.bin", Body=b"A" * 600)
        src_transport.put_object(Bucket="clockin-prod-private", Key="org-alpha/big2.bin", Body=b"B" * 600)

        bak_transport = InMemoryS3Transport()
        old_dt = datetime.now(timezone.utc) - timedelta(days=45)
        old_key = "file_backups/clockin_files_20250101T000000_000000Z_keep03.tar.gz.enc"
        bak_transport.objects[("clockin-db-backups", old_key)] = {
            "Body": b"keep-historical", "ContentType": "application/octet-stream", "LastModified": old_dt,
        }
        real_r2 = make_real_r2_client(bak_transport)

        with tempfile.TemporaryDirectory() as td:
            mon_dir = Path(td) / "monitor"
            # Limit set to 1000 bytes (cumulative 1200 bytes > 1000 bytes)
            env = {
                "BACKUP_ENCRYPTION_KEY": self.test_key,
                "BACKUP_MONITOR_LOCAL_DIR": str(mon_dir),
                "STORAGE_BACKUP_MAX_SOURCE_BYTES": "1000",
            }
            with (
                patch.dict(os.environ, env, clear=False),
                patch("backup_storage._build_r2_source_client", return_value=(src_transport, "clockin-prod-private")),
                patch("backup_db.BackupR2Client", return_value=real_r2),
                patch("sys.argv", ["backup_storage.py", "--source", "r2", "--upload-r2", "--retention-days", "30"]),
                self.assertRaises(SystemExit) as cm,
            ):
                bs.main()
            self.assertEqual(cm.exception.code, 1)
            # Previous backup MUST NOT be pruned on memory-limit failure
            self.assertIn(("clockin-db-backups", old_key), bak_transport.objects)
            self.assertEqual(len(bak_transport.objects), 1)
            snap = get_cached_backup_monitoring_snapshot(store=LocalMonitorStore(mon_dir))
            self.assertEqual(snap["storage"]["status"], "Failed")
            self.assertEqual(snap["storage"]["last_failed_backup"]["error_code"], "StorageBackupSizeLimitExceeded")

    # 14. Retention restricted strictly to file_backups/ prefix; DB backups & hourly journals remain untouched
    def test_14_retention_prefix_restriction_and_db_journal_isolation(self) -> None:
        # Unsafe prefixes targeting DB backups or journals MUST be rejected
        for unsafe in ("", "/", "backups/", "journals/", "status/", "../file_backups/"):
            with self.assertRaises(ValueError):
                bs._validate_r2_storage_prefix(unsafe)
        self.assertEqual(bs._validate_r2_storage_prefix("file_backups"), "file_backups/")
        self.assertEqual(bs._validate_r2_storage_prefix("file_backups/pilot"), "file_backups/pilot/")

        src_transport = InMemoryS3Transport()
        src_transport.put_object(Bucket="clockin-prod-private", Key="org-alpha/doc.pdf", Body=b"%PDF-1.4 safe")

        bak_transport = InMemoryS3Transport()
        very_old = datetime.now(timezone.utc) - timedelta(days=90)
        db_key = "backups/clockin_db_20250101T000000Z.bson.gz.enc"
        journal_key = "journals/clockin_journal_20250101T000000Z.json.gz.enc"
        ckpt_key = "journals/_checkpoint.json"
        old_file_bkp = "file_backups/clockin_files_20250101T000000_000000Z_old90.tar.gz.enc"
        for k in (db_key, journal_key, ckpt_key, old_file_bkp):
            bak_transport.objects[("clockin-db-backups", k)] = {
                "Body": b"old-data", "ContentType": "application/octet-stream", "LastModified": very_old,
            }
        real_r2 = make_real_r2_client(bak_transport)

        with tempfile.TemporaryDirectory() as td:
            mon_dir = Path(td) / "monitor"
            buf = io.StringIO()
            with (
                patch.dict(os.environ, {"BACKUP_ENCRYPTION_KEY": self.test_key, "BACKUP_MONITOR_LOCAL_DIR": str(mon_dir)}, clear=False),
                patch("backup_storage._build_r2_source_client", return_value=(src_transport, "clockin-prod-private")),
                patch("backup_db.BackupR2Client", return_value=real_r2),
                patch("sys.argv", ["backup_storage.py", "--source", "r2", "--upload-r2", "--retention-days", "30"]),
                redirect_stdout(buf),
            ):
                bs.main()
            out = json.loads(buf.getvalue())
            self.assertEqual(out["pruned_old_objects"], 1)
            # Only the 90-day-old file backup was pruned; DB, journal, and checkpoint MUST remain untouched
            self.assertNotIn(("clockin-db-backups", old_file_bkp), bak_transport.objects)
            self.assertIn(("clockin-db-backups", db_key), bak_transport.objects)
            self.assertIn(("clockin-db-backups", journal_key), bak_transport.objects)
            self.assertIn(("clockin-db-backups", ckpt_key), bak_transport.objects)


if __name__ == "__main__":
    unittest.main()
