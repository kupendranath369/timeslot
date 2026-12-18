"""
Clock-In — Phase 2 Full End-to-End Production Readiness Regression Suite.
Runs against an isolated staging uvicorn instance + isolated MongoDB Atlas database
(DB_NAME=timeslot_phase2_staging_e2e) — NEVER modifies production Clock-In data.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import time
import urllib.error
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path

from dotenv import load_dotenv
from pymongo import MongoClient

BACKEND_DIR = Path(__file__).resolve().parent.parent
load_dotenv(BACKEND_DIR / ".env")

STAGING_DB = "timeslot_phase2_staging_e2e"
STAGING_PORT = 8012
BASE = f"http://127.0.0.1:{STAGING_PORT}"


def req(path: str, method: str = "GET", token: str | None = None, body: dict | None = None, timeout: int = 25):
    hdrs = {"X-Forwarded-For": "203.0.113.42"}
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


def login(ident: str, pw: str):
    st, _, raw = req("/api/auth/login", "POST", body={"email": ident, "password": pw})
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
    env["LOCAL_STORAGE_DIR"] = "uploads_demo"
    env["SUPERADMIN_EMAIL"] = "p2-sa@clockin.app"
    env["SUPERADMIN_INITIAL_PASSWORD"] = "Phas2!Super#Admin99"

    proc = subprocess.Popen(
        [sys.executable, "-m", "uvicorn", "server:app", "--host", "127.0.0.1", "--port", str(STAGING_PORT)],
        cwd=str(BACKEND_DIR),
        env=env,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )

    results: dict[str, str] = {}
    try:
        for _ in range(45):
            try:
                st, _, _ = req("/health", timeout=2)
                if st == 200:
                    break
            except Exception:
                pass
            time.sleep(1)
        else:
            raise RuntimeError("Staging server failed to start")
        time.sleep(2)

        sdb = client[STAGING_DB]
        for coll in ("users", "offices", "geofences", "attendance", "leaves", "payslips", "settings"):
            q = {"role": {"$ne": "super_admin"}, "org_id": {"$exists": False}} if coll == "users" else {"org_id": {"$exists": False}}
            sdb[coll].update_many(q, {"$set": {"org_id": "org_default"}})

        # 1. Health & Backend Security Headers
        st_h1, h_h1, raw_h1 = req("/health")
        st_h2, _, raw_h2 = req("/api/health")
        assert st_h1 == 200 and st_h2 == 200
        assert json.loads(raw_h1).get("database") == "connected"
        assert (h_h1.get("X-Content-Type-Options") or h_h1.get("x-content-type-options")) == "nosniff"
        assert (h_h1.get("X-Frame-Options") or h_h1.get("x-frame-options")) == "DENY"
        results["health_and_security_headers"] = "PASS"

        # 2. Super Admin Workflow
        st, sa_d = login("p2-sa@clockin.app", "Phas2!Super#Admin99")
        assert st == 200
        sa_tok = sa_d["access_token"]
        st_ov, _, _ = req("/api/super-admin/overview", token=sa_tok)
        st_sh, _, _ = req("/api/super-admin/health", token=sa_tok)
        assert st_ov == 200 and st_sh == 200
        results["super_admin_workflow"] = "PASS"

        # 3. HR Admin + Single-Query /hr/accounts + Create Master Employee
        st, hr_d = login("hr@timemark.in", "HrAdmin@123")
        assert st == 200
        hr_tok = hr_d["access_token"]
        st_hd, _, _ = req("/api/hr/dashboard", token=hr_tok)
        st_acc, _, raw_acc = req("/api/hr/accounts", token=hr_tok)
        assert st_hd == 200 and st_acc == 200 and "password_hash" not in raw_acc
        st_cr, _, raw_cr = req(
            "/api/hr/accounts/create",
            "POST",
            token=hr_tok,
            body={
                "name": "Neha Verma",
                "employee_code": "TM9901",
                "email": "neha.verma@timemark.in",
                "department": "Engineering",
                "designation": "Backend Engineer",
                "role": "employee",
                "joining_date": "2026-12-01",
                "send_invite": False,
            },
        )
        assert st_cr == 200, f"HR create employee failed: {st_cr} {raw_cr}"
        results["hr_admin_workflow"] = "PASS"

        # 4. Employee Registration: Unknown ID Blocked + Existing ID 2-Step Registration
        st_unk, _, _ = req("/api/auth/register-employee/initiate", "POST", body={"employee_code": "UNKNOWN999"})
        assert st_unk == 404, f"Unknown employee ID should return 404, got {st_unk}"

        st_ini, _, raw_ini = req("/api/auth/register-employee/initiate", "POST", body={"employee_code": "TM9901"})
        assert st_ini == 200, f"Register initiate failed: {st_ini} {raw_ini}"
        outbox_reg = sdb.email_outbox.find_one({"kind": "registration_verify", "to_email": "neha.verma@timemark.in"})
        assert outbox_reg and outbox_reg.get("dev_verification_code")
        otp = outbox_reg["dev_verification_code"]

        st_cmp, _, raw_cmp = req(
            "/api/auth/register-employee/complete",
            "POST",
            body={
                "employee_code": "TM9901",
                "verification_code": otp,
                "password": "NehaStrong!Password99",
                "confirm_password": "NehaStrong!Password99",
            },
        )
        assert st_cmp == 200, f"Register complete failed: {st_cmp} {raw_cmp}"
        neha_tok_1 = json.loads(raw_cmp)["access_token"]
        results["employee_registration_and_unknown_id_block"] = "PASS"

        # 5. Institutional Password Recovery + Expired Link Rejection + Invalid Login
        st_fp1, _, _ = req("/api/auth/forgot-password", "POST", body={"employee_code": "TM9901"})
        assert st_fp1 == 200
        outbox_fp1 = sdb.email_outbox.find_one({"kind": "password_reset", "to_email": "neha.verma@timemark.in"})
        raw_reset_1 = outbox_fp1["dev_verification_code"]
        # Force expire token 1 and verify rejection
        sdb.auth_tokens.update_one(
            {"id": outbox_fp1["token_id"]},
            {"$set": {"expires_at": (datetime.now(timezone.utc) - timedelta(minutes=5)).isoformat()}},
        )
        st_exp, _, _ = req(
            "/api/auth/reset-password",
            "POST",
            body={"token": raw_reset_1, "new_password": "NewStrong!Password88", "confirm_password": "NewStrong!Password88"},
        )
        assert st_exp == 400, f"Expired reset token should fail with 400, got {st_exp}"

        # Fresh reset token -> succeeds & revokes old JWT
        st_fp2, _, _ = req("/api/auth/forgot-password", "POST", body={"employee_code": "TM9901"})
        assert st_fp2 == 200
        outbox_fp2 = list(sdb.email_outbox.find({"kind": "password_reset", "to_email": "neha.verma@timemark.in"}).sort("created_at", -1))[0]
        raw_reset_2 = outbox_fp2["dev_verification_code"]
        st_rst, _, raw_rst = req(
            "/api/auth/reset-password",
            "POST",
            body={"token": raw_reset_2, "new_password": "NewStrong!Password88", "confirm_password": "NewStrong!Password88"},
        )
        assert st_rst == 200, f"Password reset failed: {st_rst} {raw_rst}"
        # Old JWT revoked, invalid password rejected, new password works
        assert req("/api/me/profile", token=neha_tok_1)[0] == 401
        assert login("TM9901", "WrongPassword!99")[0] == 401
        assert login("TM9901", "NewStrong!Password88")[0] == 200
        results["password_recovery_expired_link_and_revocation"] = "PASS"

        # 6. HOD Workflow
        st, hod_d = login("hod.chem@sunrise.edu", "Sunrise@123")
        assert st == 200
        hod_tok = hod_d["access_token"]
        assert req("/api/hod/dashboard", token=hod_tok)[0] == 200
        assert req("/api/academic/department-report", token=hod_tok)[0] == 200
        assert req("/api/payroll/runs", token=hod_tok)[0] == 403
        results["hod_workflow"] = "PASS"

        # 7. Attendance Check-In & Check-Out
        st, emp_d = login("employee@timemark.in", "Employee@123")
        assert st == 200
        emp_tok, emp_u = emp_d["access_token"], emp_d["user"]
        assert req("/api/attendance/punch", "POST", token=emp_tok, body={"wfh": True})[0] == 200
        assert req("/api/attendance/punch", "POST", token=emp_tok, body={"wfh": True, "force_out": True})[0] == 200
        results["attendance_checkin_checkout"] = "PASS"

        # 8. Leave Management + Atomic Approval Guard
        st_lv, _, raw_lv = req(
            "/api/leaves",
            "POST",
            token=emp_tok,
            body={
                "leave_type": "casual",
                "from_date": "2026-12-23",
                "to_date": "2026-12-23",
                "half_day": False,
                "reason": "Phase 2 E2E leave",
            },
        )
        assert st_lv == 200, f"Leave apply failed: {st_lv} {raw_lv}"
        lv_id = json.loads(raw_lv)["id"]
        st_ap1, _, raw_ap1 = req(f"/api/approvals/leave/{lv_id}", "POST", token=hr_tok, body={"action": "approve", "comment": "Approved"})
        assert st_ap1 == 200, f"Leave approve failed: {st_ap1} {raw_ap1}"
        st_ap2, _, _ = req(f"/api/approvals/leave/{lv_id}", "POST", token=hr_tok, body={"action": "approve", "comment": "Dup"})
        assert st_ap2 in (404, 409), f"Duplicate approval must be blocked, got {st_ap2}"
        results["leave_management_and_atomic_approval"] = "PASS"

        # 9. Payroll Workflow
        assert req("/api/payroll/runs/preview", "POST", token=hr_tok, body={"month": "2026-12"})[0] == 200
        assert req("/api/payroll/runs/generate", "POST", token=hr_tok, body={"month": "2026-12"})[0] == 200
        results["payroll_workflow"] = "PASS"

        # 10. Shift Management
        st_sh1, _, _ = req("/api/admin/shift", token=hr_tok)
        st_sh2, _, _ = req("/api/admin/shift", "PUT", token=hr_tok, body={"shift_start": "09:30", "shift_end": "18:30", "grace_minutes": 15})
        assert st_sh1 == 200 and st_sh2 == 200
        results["shift_management"] = "PASS"

        # 11. Notifications
        assert req("/api/notifications", token=emp_tok)[0] == 200
        assert req("/api/notifications", token=hr_tok)[0] == 200
        results["notifications"] = "PASS"

        # 12. Multi-Tenant Isolation
        st, sit_hr_d = login("hr@sunrise.edu", "Sunrise@123")
        assert st == 200
        sit_hr_tok = sit_hr_d["access_token"]
        st, sit_emp_d = login("ananya.chem@sunrise.edu", "Sunrise@123")
        assert st == 200
        sit_emp_u = sit_emp_d["user"]

        assert req(f"/api/org-admin/employees/{sit_emp_u['id']}/profile", token=hr_tok)[0] == 404
        assert req(f"/api/me/photo/{sit_emp_u['id']}", token=hr_tok)[0] == 403
        assert req(f"/api/org-admin/employees/{emp_u['id']}/profile", token=sit_hr_tok)[0] == 404
        results["multi_tenant_isolation"] = "PASS"

        print("PHASE 2 FULL E2E VALIDATION: ALL 12 WORKFLOWS PASSED")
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
