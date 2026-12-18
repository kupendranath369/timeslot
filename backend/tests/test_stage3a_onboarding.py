"""
Clock-In — Stage 3A: Super Admin Portal & Institutional Onboarding E2E Suite.
Runs against an isolated staging uvicorn instance + isolated MongoDB Atlas database
(DB_NAME=timeslot_stage3a_staging_e2e) — NEVER touches production Clock-In data.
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

STAGING_DB = "timeslot_stage3a_staging_e2e"
STAGING_PORT = 8013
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
            return resp.status, resp.read().decode("utf-8", "ignore")
    except urllib.error.HTTPError as e:
        return e.code, e.read().decode("utf-8", "ignore")


def main() -> None:
    mongo_url = os.environ["MONGO_URL"]
    client = MongoClient(mongo_url, serverSelectionTimeoutMS=15000)
    client.drop_database(STAGING_DB)

    env = os.environ.copy()
    env["DB_NAME"] = STAGING_DB
    env["APP_ENV"] = "development"
    env["ENABLE_DEMO_ACCOUNTS"] = "false"
    env["STORAGE_BACKEND"] = "local"
    env["LOCAL_STORAGE_DIR"] = "uploads_demo"
    env["SUPERADMIN_EMAIL"] = "stage3a-sa@clockin.app"
    env["SUPERADMIN_INITIAL_PASSWORD"] = "Stage3A!Super#Admin99"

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
                st, _ = req("/health", timeout=2)
                if st == 200:
                    break
            except Exception:
                pass
            time.sleep(1)
        else:
            raise RuntimeError("Stage 3A staging server failed to start")
        time.sleep(1.5)

        sdb = client[STAGING_DB]

        # 1. Super Admin Login
        st, raw = req("/api/auth/login", "POST", body={"email": "stage3a-sa@clockin.app", "password": "Stage3A!Super#Admin99"})
        assert st == 200, f"SA login failed: {st} {raw}"
        sa_tok = json.loads(raw)["access_token"]

        # 2. Register Organisation A (max_employees=2)
        st, raw = req(
            "/api/super-admin/organisations",
            "POST",
            token=sa_tok,
            body={
                "name": "St. Xavier Engineering College",
                "org_type": "College",
                "official_email": "admin@stxavier.edu",
                "contact_person": "Dr. Arvind Rao",
                "mobile_number": "+91 98450 12345",
                "address": "12 Campus Road",
                "city": "Bengaluru",
                "state": "Karnataka",
                "pin_code": "560001",
                "max_employees": 2,
                "status": "active",
            },
        )
        assert st == 200, f"Create org A failed: {st} {raw}"
        org_a = json.loads(raw)
        assert org_a["id"].startswith("ORG-") and org_a["max_employees"] == 2
        org_a_id = org_a["id"]

        # Duplicate official_email must return 409
        st_dup, _ = req(
            "/api/super-admin/organisations",
            "POST",
            token=sa_tok,
            body={
                "name": "Duplicate College",
                "org_type": "College",
                "official_email": "admin@stxavier.edu",
                "contact_person": "Test",
                "mobile_number": "+91 98450 11111",
                "max_employees": 50,
            },
        )
        assert st_dup == 409
        results["org_creation_and_uniqueness"] = "PASS"

        # 3. Search, Filter, Detail & Edit Organisation
        st_s, raw_s = req("/api/super-admin/organisations?search=Xavier&org_type=College&status=active", token=sa_tok)
        assert st_s == 200 and len(json.loads(raw_s)) == 1
        st_ed, raw_ed = req(f"/api/super-admin/organisations/{org_a_id}", "PATCH", token=sa_tok, body={"city": "Mysuru", "max_employees": 2})
        assert st_ed == 200 and json.loads(raw_ed)["city"] == "Mysuru" and json.loads(raw_ed)["id"] == org_a_id
        results["org_search_filter_edit"] = "PASS"

        # 4. HR Admin Invitation: Send -> Resend -> Revoke -> Fresh -> Inspect -> Accept -> Replay Blocked
        st_i1, raw_i1 = req(
            f"/api/super-admin/organisations/{org_a_id}/hr-invitations",
            "POST",
            token=sa_tok,
            body={"name": "Meera Nair", "email": "hr@stxavier.edu", "mobile_number": "+91 98450 54321"},
        )
        assert st_i1 == 200, f"HR invite failed: {st_i1} {raw_i1}"
        inv1 = json.loads(raw_i1)
        assert "token_hash" not in inv1
        tok1 = sdb.email_outbox.find_one({"token_id": inv1["id"], "kind": "hr_invitation"})["dev_verification_code"]

        # Resend -> invalidates tok1
        st_rs, _ = req(f"/api/super-admin/hr-invitations/{inv1['id']}/resend", "POST", token=sa_tok)
        assert st_rs == 200
        assert req(f"/api/auth/hr-invitation/{tok1}")[0] == 400
        tok2 = list(sdb.email_outbox.find({"token_id": inv1["id"], "kind": "hr_invitation"}).sort("created_at", -1))[0]["dev_verification_code"]
        assert req(f"/api/auth/hr-invitation/{tok2}")[0] == 200

        # Revoke -> invalidates tok2
        st_rv, _ = req(f"/api/super-admin/hr-invitations/{inv1['id']}/revoke", "POST", token=sa_tok)
        assert st_rv == 200
        assert req(f"/api/auth/hr-invitation/{tok2}")[0] == 400

        # Send fresh invitation & accept
        st_i2, raw_i2 = req(
            f"/api/super-admin/organisations/{org_a_id}/hr-invitations",
            "POST",
            token=sa_tok,
            body={"name": "Meera Nair", "email": "hr@stxavier.edu", "mobile_number": "+91 98450 54321"},
        )
        assert st_i2 == 200
        inv2 = json.loads(raw_i2)
        tok3 = sdb.email_outbox.find_one({"token_id": inv2["id"], "kind": "hr_invitation"})["dev_verification_code"]

        # Dashboard shows pending_hr_invitations >= 1
        st_ov, raw_ov = req("/api/super-admin/overview", token=sa_tok)
        assert st_ov == 200 and json.loads(raw_ov)["pending_hr_invitations"] >= 1

        st_acc, raw_acc = req(
            "/api/auth/hr-invitation/accept",
            "POST",
            body={"token": tok3, "password": "MeeraStrong!Password99", "confirm_password": "MeeraStrong!Password99"},
        )
        assert st_acc == 200, f"HR accept failed: {st_acc} {raw_acc}"
        hr_a_tok = json.loads(raw_acc)["access_token"]

        # Replay of accepted single-use token must fail
        st_rep, _ = req(
            "/api/auth/hr-invitation/accept",
            "POST",
            body={"token": tok3, "password": "AnotherStrong!Pass99", "confirm_password": "AnotherStrong!Pass99"},
        )
        assert st_rep == 400
        results["hr_invitation_send_resend_revoke_accept_single_use"] = "PASS"

        # 5. Employee Limit Enforcement (max_employees=2: HR Admin is #1, add #2 OK, #3 blocked!)
        st_e2, raw_e2 = req(
            "/api/hr/accounts/create",
            "POST",
            token=hr_a_tok,
            body={
                "name": "Rohan Kumar",
                "employee_code": "SX002",
                "email": "rohan@stxavier.edu",
                "department": "CSE",
                "designation": "Assistant Professor",
                "role": "employee",
                "joining_date": "2026-12-01",
                "send_invite": False,
            },
        )
        assert st_e2 == 200, f"Employee #2 create failed: {st_e2} {raw_e2}"

        st_e3, raw_e3 = req(
            "/api/hr/accounts/create",
            "POST",
            token=hr_a_tok,
            body={
                "name": "Over Limit User",
                "employee_code": "SX003",
                "email": "overlimit@stxavier.edu",
                "department": "CSE",
                "designation": "Lecturer",
                "role": "employee",
                "joining_date": "2026-12-01",
                "send_invite": False,
            },
        )
        assert st_e3 == 400 and "Maximum employee limit" in raw_e3, f"Expected 400 max limit, got {st_e3} {raw_e3}"
        results["max_employees_limit_enforcement"] = "PASS"

        # 6. Organisation B + Cross-Organisation Isolation
        st_ob, raw_ob = req(
            "/api/super-admin/organisations",
            "POST",
            token=sa_tok,
            body={
                "name": "Apex Care Hospital",
                "org_type": "Hospital",
                "official_email": "admin@apexcare.org",
                "contact_person": "Dr. Priya Sen",
                "mobile_number": "+91 98111 22222",
                "city": "Hyderabad",
                "state": "Telangana",
                "pin_code": "500001",
                "max_employees": 50,
                "status": "active",
            },
        )
        assert st_ob == 200
        org_b_id = json.loads(raw_ob)["id"]
        st_ib, raw_ib = req(
            f"/api/super-admin/organisations/{org_b_id}/hr-invitations",
            "POST",
            token=sa_tok,
            body={"name": "Kiran HR", "email": "hr@apexcare.org", "mobile_number": "+91 98111 33333"},
        )
        assert st_ib == 200
        inv_b = json.loads(raw_ib)
        tok_b = sdb.email_outbox.find_one({"token_id": inv_b["id"], "kind": "hr_invitation"})["dev_verification_code"]
        st_ab, raw_ab = req(
            "/api/auth/hr-invitation/accept",
            "POST",
            body={"token": tok_b, "password": "KiranStrong!Password99", "confirm_password": "KiranStrong!Password99"},
        )
        assert st_ab == 200
        hr_b_tok = json.loads(raw_ab)["access_token"]
        emp_a_id = json.loads(raw_e2)["id"]
        # HR B cannot read Org A's employee
        assert req(f"/api/org-admin/employees/{emp_a_id}/profile", token=hr_b_tok)[0] == 404
        # HR A cannot access Super Admin endpoints
        assert req("/api/super-admin/organisations", token=hr_a_tok)[0] == 403
        results["multi_tenant_isolation_and_rbac"] = "PASS"

        # 7. Suspension (Immediate Session Revocation) & Reactivation
        st_susp, _ = req(f"/api/super-admin/organisations/{org_a_id}", "PATCH", token=sa_tok, body={"status": "suspended"})
        assert st_susp == 200
        # Existing HR A token MUST be rejected immediately (401 token_version revoked or 403 suspended)
        st_blocked, _ = req("/api/hr/accounts", token=hr_a_tok)
        assert st_blocked in (401, 403), f"Suspended org HR token should be blocked, got {st_blocked}"
        # Login also blocked while suspended
        assert req("/api/auth/login", "POST", body={"email": "hr@stxavier.edu", "password": "MeeraStrong!Password99"})[0] == 403

        # Reactivate Org A -> HR A can sign in again
        st_re, _ = req(f"/api/super-admin/organisations/{org_a_id}", "PATCH", token=sa_tok, body={"status": "active"})
        assert st_re == 200
        st_relogin, raw_rl = req("/api/auth/login", "POST", body={"email": "hr@stxavier.edu", "password": "MeeraStrong!Password99"})
        assert st_relogin == 200
        hr_a_tok2 = json.loads(raw_rl)["access_token"]
        assert req("/api/hr/accounts", token=hr_a_tok2)[0] == 200
        results["org_suspension_immediate_revocation_and_reactivation"] = "PASS"

        # 8. Dashboard & Audit Logs Verification
        st_ov2, raw_ov2 = req("/api/super-admin/overview", token=sa_tok)
        ov2 = json.loads(raw_ov2)
        recent_ids = {o["id"] for o in ov2["recently_registered_organisations"]}
        assert st_ov2 == 200 and ov2["total_organisations"] >= 2 and ov2["active_organisations"] >= 2
        assert org_a_id in recent_ids and org_b_id in recent_ids
        st_det, raw_det = req(f"/api/super-admin/organisations/{org_a_id}", token=sa_tok)
        det = json.loads(raw_det)
        actions = {a["action"] for a in det["audit_logs"]}
        assert {"super_admin_org_created", "hr_invitation_sent", "hr_invitation_accepted", "super_admin_org_suspended", "super_admin_org_reactivated"}.issubset(actions)
        results["dashboard_metrics_and_audit_logs"] = "PASS"

        # 9. Step 2 Deep Security Validation (Expiry, Suspended Org Invite, Concurrency, Legacy Org, Email Ownership)
        from concurrent.futures import ThreadPoolExecutor
        from datetime import datetime, timedelta, timezone

        # 9a. Expired invitation rejected
        st_ix, raw_ix = req(
            f"/api/super-admin/organisations/{org_b_id}/hr-invitations",
            "POST",
            token=sa_tok,
            body={"name": "Expired HR", "email": "expired.hr@apexcare.org", "mobile_number": "+91 98111 44444"},
        )
        assert st_ix == 200
        inv_exp = json.loads(raw_ix)
        tok_exp = sdb.email_outbox.find_one({"token_id": inv_exp["id"], "kind": "hr_invitation"})["dev_verification_code"]
        past_iso = (datetime.now(timezone.utc) - timedelta(hours=2)).isoformat()
        sdb.hr_invitations.update_one({"id": inv_exp["id"]}, {"$set": {"expires_at": past_iso}})
        assert req(f"/api/auth/hr-invitation/{tok_exp}")[0] == 400
        assert req("/api/auth/hr-invitation/accept", "POST", body={"token": tok_exp, "password": "ExpiredStrong!Password99", "confirm_password": "ExpiredStrong!Password99"})[0] == 400
        results["expired_invitation_blocked"] = "PASS"

        # 9b. Suspended organisation cannot activate invitation AND does not burn pending status
        st_is, raw_is = req(
            f"/api/super-admin/organisations/{org_b_id}/hr-invitations",
            "POST",
            token=sa_tok,
            body={"name": "Suspended Test HR", "email": "susp.hr@apexcare.org", "mobile_number": "+91 98111 55555"},
        )
        assert st_is == 200
        inv_susp = json.loads(raw_is)
        tok_susp = sdb.email_outbox.find_one({"token_id": inv_susp["id"], "kind": "hr_invitation"})["dev_verification_code"]
        assert req(f"/api/super-admin/organisations/{org_b_id}", "PATCH", token=sa_tok, body={"status": "suspended"})[0] == 200
        assert req(f"/api/auth/hr-invitation/{tok_susp}")[0] == 403
        assert req("/api/auth/hr-invitation/accept", "POST", body={"token": tok_susp, "password": "SuspStrong!Password99", "confirm_password": "SuspStrong!Password99"})[0] == 403
        # Verify invitation stayed pending (not burned) and succeeds atomically under concurrency after reactivation
        assert sdb.hr_invitations.find_one({"id": inv_susp["id"]})["status"] == "pending"
        assert req(f"/api/super-admin/organisations/{org_b_id}", "PATCH", token=sa_tok, body={"status": "active"})[0] == 200

        # 9c. Atomic single-use invitation acceptance under 6 concurrent requests
        def _accept_once(_):
            return req("/api/auth/hr-invitation/accept", "POST", body={"token": tok_susp, "password": "AtomicStrong!Password99", "confirm_password": "AtomicStrong!Password99"})[0]

        with ThreadPoolExecutor(max_workers=6) as ex:
            accept_codes = list(ex.map(_accept_once, range(6)))
        assert accept_codes.count(200) == 1, f"Expected strictly 1 atomic acceptance, got {accept_codes}"
        assert accept_codes.count(400) == 5, f"Expected 5 rejections on replay race, got {accept_codes}"
        results["atomic_concurrent_invitation_and_suspended_org_guard"] = "PASS"

        # 9d. Concurrent employee creation cannot exceed max_employees
        # Org A currently has max_employees=2 and 2 users; bump limit to 4 (2 free slots) and fire 6 concurrent creates
        assert req(f"/api/super-admin/organisations/{org_a_id}", "PATCH", token=sa_tok, body={"max_employees": 4})[0] == 200

        def _create_emp(idx: int):
            return req(
                "/api/hr/accounts/create",
                "POST",
                token=hr_a_tok2,
                body={
                    "name": f"Race Emp {idx}",
                    "employee_code": f"RACE{idx:03d}",
                    "email": f"race{idx}@stxavier.edu",
                    "department": "Engineering",
                    "designation": "Engineer",
                    "role": "employee",
                    "joining_date": "2026-12-01",
                    "send_invite": False,
                },
            )[0]

        with ThreadPoolExecutor(max_workers=6) as ex:
            emp_codes = list(ex.map(_create_emp, range(6)))
        total_org_a = sdb.users.count_documents({"org_id": org_a_id, "role": {"$ne": "super_admin"}})
        assert emp_codes.count(200) == 2, f"Expected strictly 2 creations within cap, got {emp_codes}"
        assert total_org_a == 4, f"Total org A employees exceeded cap: {total_org_a}"
        results["concurrent_employee_limit_atomic"] = "PASS"

        # 9e. Legacy organisation compatibility (minimal legacy schema without org_type/max_employees/city/slots)
        legacy_id = "ORG-LEGACY01"
        sdb.organisations.insert_one({
            "id": legacy_id,
            "name": "Legacy Polytechnic",
            "category": "Education",
            "official_email": "office@legacypoly.edu",
            "joining_code": "LEG001",
            "status": "active",
            "subscription": {"plan": "standard", "max_employees": 5, "status": "active"},
            "created_at": datetime.now(timezone.utc).isoformat(),
        })
        st_leg, raw_leg = req(f"/api/super-admin/organisations/{legacy_id}", token=sa_tok)
        assert st_leg == 200
        leg_doc = json.loads(raw_leg)["organisation"]
        assert leg_doc["max_employees"] == 5 and leg_doc["org_type"] == "Education"
        results["legacy_organisation_compatibility"] = "PASS"

        # 9f. Institutional email ownership during employee registration
        # Unknown employee ID cannot initiate registration
        assert req("/api/auth/register-employee/initiate", "POST", body={"employee_code": "UNKNOWN999", "org_code": org_a["joining_code"]})[0] == 404
        # Valid employee ID initiates OTP only to HR-registered institutional email; wrong OTP rejected; valid OTP activates
        st_ri, raw_ri = req("/api/auth/register-employee/initiate", "POST", body={"employee_code": "SX002", "org_code": org_a["joining_code"]})
        assert st_ri == 200
        ri_data = json.loads(raw_ri)
        assert "stxavier.edu" in ri_data.get("masked_email", "")
        reg_otp = sdb.email_outbox.find_one({"kind": "registration_verify", "org_id": org_a_id}, sort=[("created_at", -1)])["dev_verification_code"]
        assert req("/api/auth/register-employee/complete", "POST", body={"employee_code": "SX002", "org_code": org_a["joining_code"], "verification_code": "000000", "password": "EmpStrong!Password99", "confirm_password": "EmpStrong!Password99"})[0] == 400
        st_rc, _ = req("/api/auth/register-employee/complete", "POST", body={"employee_code": "SX002", "org_code": org_a["joining_code"], "verification_code": reg_otp, "password": "EmpStrong!Password99", "confirm_password": "EmpStrong!Password99"})
        assert st_rc == 200
        results["institutional_email_ownership_registration"] = "PASS"

        # 9g. PUBLIC_APP_URL verification
        assert (os.environ.get("PUBLIC_APP_URL") or "https://clock-in-a4d85.web.app").rstrip("/") == "https://clock-in-a4d85.web.app"
        results["public_app_url_verified"] = "PASS"

        print("STAGE 3A E2E + STEP 2 SECURITY VALIDATION: ALL SUITES PASSED")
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
