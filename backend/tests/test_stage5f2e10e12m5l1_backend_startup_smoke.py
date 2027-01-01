"""Stage 5F.2E.10E.12M.5L.1 permanent fresh-process backend startup & Python-3.12-equivalent
eager annotation evaluation smoke tests.

Prevents PEP 649/749 (Python 3.14+/3.15 lazy annotations) from masking missing typing
imports (such as NameError: name 'Any' is not defined) that fail eagerly on Python 3.12.
"""
import inspect
import json
import os
import socket
import subprocess
import sys
import tempfile
import time
import unittest
import urllib.error
import urllib.request
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parents[1]
MONGO_URL = os.environ.get("MONGO_URL", "mongodb://127.0.0.1:27017")
DB_NAME = os.environ.get("DB_NAME", "clockin_stage12m5l1_startup_smoke")
JWT_SECRET = os.environ.get("JWT_SECRET", "stage12m5l1-startup-smoke-secret-32-bytes")


def _find_free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


class Stage12M5L1BackendStartupSmokeTests(unittest.TestCase):
    def _isolated_env(self) -> dict[str, str]:
        env = os.environ.copy()
        env.update({
            "MONGO_URL": MONGO_URL,
            "DB_NAME": DB_NAME,
            "JWT_SECRET": JWT_SECRET,
            "CORS_ORIGINS": "http://127.0.0.1:4190",
            "PYTHONPATH": str(BACKEND_DIR),
        })
        return env

    def test_01_fresh_process_import_and_eager_annotation_evaluation(self):
        """Simulate Python 3.12 eager annotation evaluation in a brand-new Python process."""
        script = r"""
import inspect, sys
import server, core
from services import payroll_service
from routers import stage3c_hr_payroll

errors = []
for mod in (server, core, payroll_service, stage3c_hr_payroll):
    for name, obj in vars(mod).items():
        if getattr(obj, "__module__", None) != mod.__name__:
            continue
        if inspect.isfunction(obj) or inspect.isclass(obj):
            try:
                inspect.get_annotations(obj, eval_str=True)
            except Exception as exc:
                errors.append(f"{mod.__name__}.{name}: {exc!r}")

assert server.app is not None, "FastAPI app missing"
if errors:
    print("ANNOTATION_ERRORS:", errors)
    sys.exit(1)
print("FRESH_IMPORT_AND_ANNOTATIONS_OK")
"""
        res = subprocess.run(
            [sys.executable, "-c", script],
            cwd=str(BACKEND_DIR),
            env=self._isolated_env(),
            capture_output=True,
            text=True,
            timeout=30,
        )
        self.assertEqual(
            res.returncode,
            0,
            f"Fresh-process import/annotation check failed:\nSTDOUT:\n{res.stdout}\nSTDERR:\n{res.stderr}",
        )
        self.assertIn("FRESH_IMPORT_AND_ANNOTATIONS_OK", res.stdout)

    def test_02_fresh_uvicorn_startup_health_and_route_protection(self):
        """Start actual Uvicorn server:app (Render entry point) and verify /api/health + auth protection."""
        port = _find_free_port()
        with tempfile.NamedTemporaryFile(mode="w", suffix=".log", delete=False, encoding="utf-8") as log_f:
            log_path = Path(log_f.name)
            proc = subprocess.Popen(
                [sys.executable, "-m", "uvicorn", "server:app", "--host", "127.0.0.1", "--port", str(port)],
                cwd=str(BACKEND_DIR),
                env=self._isolated_env(),
                stdout=log_f,
                stderr=subprocess.STDOUT,
            )
        try:
            # Wait up to 25s for Uvicorn startup + /api/health 200
            health_url = f"http://127.0.0.1:{port}/api/health"
            deadline = time.time() + 25.0
            health_data = None
            while time.time() < deadline:
                if proc.poll() is not None:
                    break
                try:
                    with urllib.request.urlopen(health_url, timeout=2) as r:
                        if r.status == 200:
                            health_data = json.loads(r.read().decode("utf-8"))
                            break
                except Exception:
                    time.sleep(0.4)

            if health_data is None:
                logs = log_path.read_text(encoding="utf-8", errors="replace")
                self.fail(f"Uvicorn failed to start or /api/health did not return 200. Logs:\n{logs}")

            self.assertEqual(health_data.get("status"), "ok")
            self.assertEqual(health_data.get("database"), "connected")

            # Verify auth protection and route registration (none may return 404 or 500)
            for path in (
                "/api/auth/me",
                "/api/documents",
                "/api/payslips",
                "/api/payroll/payslips/nonexistent_smoke_id/pdf",
            ):
                url = f"http://127.0.0.1:{port}{path}"
                try:
                    urllib.request.urlopen(url, timeout=5)
                    self.fail(f"Expected 401/403 for unauthenticated {path}, got 200")
                except urllib.error.HTTPError as err:
                    self.assertIn(
                        err.code,
                        (401, 403),
                        f"Expected 401/403 for unauthenticated {path}, got HTTP {err.code}",
                    )
        finally:
            proc.terminate()
            try:
                proc.wait(timeout=5)
            except Exception:
                proc.kill()
            try:
                log_path.unlink(missing_ok=True)
            except Exception:
                pass


if __name__ == "__main__":
    unittest.main()
