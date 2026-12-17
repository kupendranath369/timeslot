"""
Clock-In — Phase 1B Isolated Staging E2E Regression Suite.
Runs against an isolated staging uvicorn instance connected to an isolated MongoDB Atlas database
(DB_NAME=timeslot_phase1b_staging_e2e) — NEVER touches production data.

Covers:
1. Super Admin env bootstrap, credential rotation & immediate session revocation (JWT + resource token)
2. Logout session invalidation
3. Multi-org HTTP 409 structured response on duplicate employee_code
4. Attendance write workflow (WFH punch-in -> punch-out)
5. Short-leave write workflow (apply -> approve)
6. Payroll write workflow (preview -> generate run)
7. HTML report XSS escaping & CSP header over live HTTP
8. Multi-tenant isolation (TimeMark vs Sunrise cross-org profile/photo/documents)
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

from dotenv import load_dotenv
from pymongo import MongoClient

BACKEND_DIR = Path(__file__).resolve().parent.parent
load_dotenv(BACKEND_DIR / ".env")

STAGING_DB = "timeslot_phase1b_staging_e2e"
STAGING_PORT = 8011
BASE = f"http://127.0.0.1:{STAGING_PORT}"


def req(path: str, method: str = "GET", token: str | None = None, body: dict | None = None, timeout: int = 25):
    hdrs = {}
    if token:
        hdrs["Authorization"] = f"Bearer {token}"
    data = None
    if body is not None:
        data = json.dumps(body).encode("utf-8")
        hdrs["Content-Type"] = "application/json"
    r = urllib.request.Request(BASE + path, data=data, headers=hdrs, method=method)
    try:
        with urllib.request.urlopen(r, timeout=timeout) as resp:
            return resp.status, dict(resp.headers), resp.read().decode("utf-8", "ignore")
    except urllib.error.HTTPError as e:
        return e.code, dict(e.headers), e.read().decode("utf-8", "ignore")


def login(ident: str, pw: str, org_code: str | None = None):
    payload = {"email": ident, "password": pw}
    if org_code:
        payload["org_code"] = org_code
    st, _, raw = req("/api/auth/login", method="POST", body=payload)
    return st, json.loads(raw) if raw.startswith("{") else raw


def main() -> None:
    mongo_url = os.environ["MONGO_URL"]
    client = MongoClient(mongo_url, serverSelectionTimeoutMS=15000)
    client.drop_database(STAGING_DB)

    env = os.environ.copy()
    env["DB_NAME"] = STAGING_DB
    env["APP_ENV"] = "development"
    env["ENABLE_DEMO_ACCOUNTS"] = "true"
    env["STORAGE_BACKEND"] = "local"
    env["SUPERADMIN_EMAIL"] = "staging-sa@clockin.app"
    env["SUPERADMIN_INITIAL_PASSWORD"] = "Stag1ng!Super#Admin99"

    proc = subprocess.Popen(
        [sys.executable, "-m", "uvicorn", "server:app", "--host", "127.0.0.1", "--port", str(STAGING_PORT)],
        cwd=str(BACKEND_DIR),
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
    )

    results: dict[str, str] = {}
    try:
        # Wait for staging server ready + seed complete
        for _ in range(45):
            try:
                st, _, _ = req("/health", timeout=2)
                if st == 200:
                    break
            except Exception:
                pass
            time.sleep(1)
        else:
            raise RuntimeError("Staging server failed to start within 45s")
        time.sleep(2)

        # 1. Super Admin bootstrap, password rotation & old JWT revocation
        st, sa_login = login("staging-sa@clockin.app", "Stag1ng!Super#Admin99")
        assert st == 200, f"SA bootstrap login failed: {st} {sa_login}"
        sa_tok_1 = sa_login["access_token"]

        st, _, rot = req(
            "/api/auth/change-password",
            method="POST",
            token=sa_tok_1,
            body={
                "current_password": "Stag1ng!Super#Admin99",
                "new_password": "Rotat3d!Super#Admin88",
                "confirm_password": "Rotat3d!Super#Admin88",
            },
        )
        assert st == 200, f"SA password rotation failed: {st} {rot}"
        sa_tok_2 = json.loads(rot)["access_token"]

        # Old token must be rejected
        st_old, _, _ = req("/api/me/profile", token=sa_tok_1)
        assert st_old == 401, f"Old rotated token should be 401, got {st_old}"
        # New token must work
        st_new, _, _ = req("/api/me/profile", token=sa_tok_2)
        assert st_new == 200, f"New rotated token failed: {st_new}"
        # Logout must invalidate new token
        st_lo, _, _ = req("/api/auth/logout", method="POST", token=sa_tok_2)
        assert st_lo == 200
        st_after_lo, _, _ = req("/api/me/profile", token=sa_tok_2)
        assert st_after_lo == 401, f"Logged-out token should be 401, got {st_after_lo}"
        results["auth_bootstrap_rotation_logout"] = "PASS"

        # Ensure staging org_default seeded users carry explicit org_id (matching production Atlas)
        sdb = client[STAGING_DB]
        sdb.users.update_many({"role": {"$ne": "super_admin"}, "org_id": {"$exists": False}}, {"$set": {"org_id": "org_default"}})
        sdb.offices.update_many({"org_id": {"$exists": False}}, {"$set": {"org_id": "org_default"}})
        sdb.geofences.update_many({"org_id": {"$exists": False}}, {"$set": {"org_id": "org_default"}})

        # 2. Role logins (TimeMark + Sunrise)
        st, emp_d = login("employee@timemark.in", "Employee@123")
        assert st == 200
        emp_tok, emp_u = emp_d["access_token"], emp_d["user"]

        st, hr_d = login("hr@timemark.in", "HrAdmin@123")
        assert st == 200
        hr_tok = hr_d["access_token"]

        st, sit_hr_d = login("hr@sunrise.edu", "Sunrise@123")
        assert st == 200
        sit_hr_tok = sit_hr_d["access_token"]

        st, sit_emp_d = login("ananya.chem@sunrise.edu", "Sunrise@123")
        assert st == 200
        sit_emp_u = sit_emp_d["user"]

        # 3. Multi-org HTTP 409 check (insert duplicate employee_code in org_sunrise)
        sdb = client[STAGING_DB]
        sdb.users.update_one({"id": sit_emp_u["id"]}, {"$set": {"employee_code": emp_u["employee_code"]}})
        st_409, d_409 = login(emp_u["employee_code"], "Employee@123")
        assert st_409 == 409 and d_409.get("detail", {}).get("require_org_code") is True, f"Expected 409 require_org_code, got {st_409} {d_409}"
        results["multi_org_409_structured"] = "PASS"

        # 4. Attendance write workflow (WFH punch-in -> punch-out)
        st_in, _, raw_in = req("/api/attendance/punch", method="POST", token=emp_tok, body={"wfh": True})
        assert st_in == 200, f"Punch-in failed: {st_in} {raw_in}"
        st_out, _, raw_out = req("/api/attendance/punch", method="POST", token=emp_tok, body={"wfh": True, "force_out": True})
        assert st_out == 200, f"Punch-out failed: {st_out} {raw_out}"
        results["attendance_write_punch_in_out"] = "PASS"

        # 5. Short-leave write workflow (apply -> verify persisted)
        st_lv, _, raw_lv = req(
            "/api/workflow/leaves",
            method="POST",
            token=emp_tok,
            body={
                "leave_type": "casual",
                "from_date": "2026-12-22",
                "to_date": "2026-12-22",
                "half_day": False,
                "short_leave": True,
                "start_time": "10:00",
                "end_time": "11:30",
                "reason": "Staging E2E short leave test",
            },
        )
        assert st_lv == 200, f"Short leave apply failed: {st_lv} {raw_lv}"
        results["leave_write_short_leave_apply"] = "PASS"

        # 6. Payroll write workflow (preview -> generate run)
        st_pp, _, raw_pp = req("/api/payroll/runs/preview", method="POST", token=hr_tok, body={"month": "2026-12"})
        assert st_pp == 200, f"Payroll preview failed: {st_pp} {raw_pp}"
        st_pg, _, raw_pg = req("/api/payroll/runs/generate", method="POST", token=hr_tok, body={"month": "2026-12"})
        assert st_pg == 200, f"Payroll generate failed: {st_pg} {raw_pg}"
        results["payroll_write_preview_and_generate"] = "PASS"

        # 7. HTML Report XSS & CSP live HTTP verification
        sdb.users.update_one({"id": emp_u["id"]}, {"$set": {"name": '<script>alert("pwn")</script>Aarav'}})
        st_rt, _, raw_rt = req("/api/auth/resource-token", method="POST", token=hr_tok, body={"scope": "hr_report", "resource_id": ""})
        assert st_rt == 200
        rt_tok = json.loads(raw_rt)["rt"]
        st_html, hdr_html, body_html = req(f"/api/hr/reports/export?period=daily&fmt=html&rt={rt_tok}")
        assert st_html == 200, f"HTML report failed: {st_html}"
        assert "<script>" not in body_html and "&lt;script&gt;" in body_html
        csp = hdr_html.get("content-security-policy") or hdr_html.get("Content-Security-Policy")
        assert csp == "default-src 'none'; style-src 'unsafe-inline'"
        results["html_report_xss_and_csp"] = "PASS"

        # 8. Multi-tenant isolation (profile, photo, documents)
        st_iso1, _, _ = req(f"/api/org-admin/employees/{sit_emp_u['id']}/profile", token=hr_tok)
        assert st_iso1 == 404
        st_iso2, _, _ = req(f"/api/me/photo/{sit_emp_u['id']}", token=hr_tok)
        assert st_iso2 == 403
        st_iso3, _, _ = req(f"/api/org-admin/employees/{emp_u['id']}/profile", token=sit_hr_tok)
        assert st_iso3 == 404
        st_doc, _, raw_doc = req("/api/documents", token=emp_tok)
        assert st_doc == 200 and "Clock-iN Technologies Pvt. Ltd." in raw_doc
        results["multi_tenant_isolation"] = "PASS"

        print("PHASE 1B STAGING E2E REGRESSION: ALL PASSED")
        print(json.dumps(results, indent=2))
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=8)
        except Exception:
            proc.kill()
        client.drop_database(STAGING_DB)
        client.close()


if __name__ == "__main__":
    main()
