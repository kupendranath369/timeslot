"""
Clock-In Phase A — Playwright Browser Transaction E2E Suite.
Tests Employee Asset Management, HR Helpdesk (including Confidential Grievance isolation),
Task & Work Management, and Disabled Module Enforcement through the real UI with persisted MongoDB verification.
"""
from __future__ import annotations

import os
import uuid
from pathlib import Path

import bcrypt
import requests
from dotenv import load_dotenv
from playwright.sync_api import sync_playwright
from pymongo import MongoClient

load_dotenv(r"d:\2026\app\timeslot-4-12-2026\05_12_timeslot_repo\timeslot\backend\.env")
WEB_BASE = "http://localhost:3000"
API_BASE = "http://127.0.0.1:8001/api"
DB = MongoClient(os.environ.get("MONGO_URL", "mongodb://127.0.0.1:27017"))[os.environ.get("DB_NAME", "timeslot_hrms")]

SHOT_DIR = Path(r"d:\2026\app\timeslot-4-12-2026\screenshots_phase_a")
SHOT_DIR.mkdir(parents=True, exist_ok=True)

results: list[tuple[str, bool, str]] = []


def rec(name: str, ok: bool, detail: str = ""):
    results.append((name, ok, detail))
    print(f"[{'PASS' if ok else 'FAIL'}] {name}" + (f" — {detail}" if detail else ""), flush=True)


def ui_login(page, email: str, password: str):
    page.goto(f"{WEB_BASE}/login", wait_until="domcontentloaded", timeout=30000)
    page.wait_for_timeout(1000)
    page.evaluate("() => { localStorage.clear(); sessionStorage.clear(); }")
    page.goto(f"{WEB_BASE}/login", wait_until="domcontentloaded", timeout=30000)
    page.wait_for_selector("input", timeout=15000)
    page.locator("input").nth(0).fill(email)
    page.locator("input").nth(1).fill(password)
    page.get_by_text("Sign in", exact=False).last.click()
    page.wait_for_timeout(2200)


def main():
    tag = uuid.uuid4().hex[:6]
    pw = "PhaseAE2E@2026!"
    pwh = bcrypt.hashpw(pw.encode(), bcrypt.gensalt(rounds=4)).decode()
    oid = f"org_pae_{tag}"

    DB.organisations.insert_one({
        "id": oid, "name": f"PhaseA E2E Org {tag}", "slug": f"pae-{tag}",
        "joining_code": f"PAE{tag.upper()}", "status": "active", "active": True,
        "enabled_modules": {"assets": True, "helpdesk": True, "tasks": True},
    })
    u_adm, u_hod, u_emp = f"adm_{tag}", f"hod_{tag}", f"emp_{tag}"
    DB.users.insert_many([
        {"id": u_adm, "org_id": oid, "name": "PA E2E Admin", "email": f"adm.{tag}@pae.local", "employee_code": f"A{tag}", "password_hash": pwh, "token_version": 0, "role": "org_admin", "roles": ["org_admin", "employee"], "department": "CSE", "active": True, "joining_date": "2025-01-01"},
        {"id": u_hod, "org_id": oid, "name": "PA E2E HOD", "email": f"hod.{tag}@pae.local", "employee_code": f"H{tag}", "password_hash": pwh, "token_version": 0, "role": "hod", "roles": ["hod", "employee"], "department": "CSE", "active": True, "joining_date": "2025-01-01"},
        {"id": u_emp, "org_id": oid, "name": "PA E2E Faculty", "email": f"emp.{tag}@pae.local", "employee_code": f"E{tag}", "password_hash": pwh, "token_version": 0, "role": "employee", "roles": ["employee"], "department": "CSE", "active": True, "joining_date": "2025-01-01"},
    ])
    tok_adm = requests.post(f"{API_BASE}/auth/login", json={"email": f"adm.{tag}@pae.local", "password": pw}, timeout=10).json()["access_token"]
    tok_hod = requests.post(f"{API_BASE}/auth/login", json={"email": f"hod.{tag}@pae.local", "password": pw}, timeout=10).json()["access_token"]

    try:
        with sync_playwright() as p:
            browser = p.chromium.launch(headless=True)
            page = browser.new_page(viewport={"width": 1280, "height": 900})
            page_errors = []
            page.on("pageerror", lambda err: page_errors.append(str(err)))

            # 1. Admin registers Asset & assigns to Employee
            ui_login(page, f"adm.{tag}@pae.local", pw)
            page.goto(f"{WEB_BASE}/workplace", wait_until="domcontentloaded", timeout=30000)
            page.wait_for_timeout(2000)
            reg_card = page.get_by_test_id("asset-register-card")
            asset_code = f"LP-{tag.upper()}"
            reg_card.get_by_placeholder("AST-LP-001", exact=False).fill(asset_code)
            reg_card.get_by_placeholder("Dell Latitude 5440", exact=False).fill("MacBook Pro 14")
            reg_card.get_by_placeholder("SN-987654", exact=False).fill(f"SN-{tag}")
            reg_card.get_by_text("Register Asset", exact=True).click()
            page.wait_for_timeout(1800)

            # Pick PA E2E Faculty and click Assign
            page.get_by_text("PA E2E Faculty", exact=False).first.click()
            page.wait_for_timeout(400)
            page.get_by_test_id("asset-list-card").get_by_text("Assign", exact=True).first.click()
            page.wait_for_timeout(1800)
            a_doc = DB.assets.find_one({"org_id": oid, "asset_code": asset_code})
            page.screenshot(path=str(SHOT_DIR / "pa01_assets_admin.png"))
            rec("PA-E2E-1: Admin registers & assigns asset via Workplace UI", bool(a_doc and a_doc.get("status") == "assigned" and a_doc.get("assigned_to") == u_emp), f"status={a_doc.get('status') if a_doc else None}")

            # 2. Admin creates Task assigned to PA E2E Faculty
            page.get_by_text("Tasks", exact=True).first.click()
            page.wait_for_timeout(1200)
            tk_card = page.get_by_test_id("task-create-card")
            tk_card.get_by_placeholder("Prepare NBA Accreditation Report", exact=False).fill("Lab Safety Audit")
            tk_card.get_by_placeholder("Collect department syllabus PDFs", exact=False).fill("Check fire extinguishers")
            tk_card.get_by_text("PA E2E Faculty", exact=False).first.click()
            tk_card.get_by_text("Create Task", exact=True).last.click()
            page.wait_for_timeout(1800)
            tk_doc = DB.tasks.find_one({"org_id": oid, "title": "Lab Safety Audit"})
            page.screenshot(path=str(SHOT_DIR / "pa04_tasks_admin.png"))

            # 3. Employee logs in: acknowledges Asset, submits Confidential Grievance, completes Task
            ui_login(page, f"emp.{tag}@pae.local", pw)
            page.goto(f"{WEB_BASE}/workplace", wait_until="domcontentloaded", timeout=30000)
            page.wait_for_timeout(2000)
            page.get_by_text("Acknowledge", exact=True).first.click()
            page.wait_for_timeout(1500)
            a_ack = DB.assets.find_one({"org_id": oid, "asset_code": asset_code})
            rec("PA-E2E-2: Employee acknowledges assigned asset via UI", bool(a_ack and a_ack.get("acknowledgement_status") == "acknowledged"), f"ack={a_ack.get('acknowledgement_status') if a_ack else None}")

            # Submit Confidential Grievance
            page.get_by_text("HR Helpdesk", exact=True).first.click()
            page.wait_for_timeout(1200)
            hd_card = page.get_by_test_id("helpdesk-create-card")
            hd_card.get_by_text("Confidential Grievance", exact=True).click()
            hd_card.get_by_placeholder("Brief summary", exact=False).fill("Private HR Matter")
            hd_card.get_by_placeholder("Provide relevant details", exact=False).fill("Confidential workplace concern for HR only")
            hd_card.get_by_text("Submit Ticket", exact=True).click()
            page.wait_for_timeout(1800)
            cg_doc = DB.helpdesk_tickets.find_one({"org_id": oid, "subject": "Private HR Matter"})
            page.screenshot(path=str(SHOT_DIR / "pa02_helpdesk_grievance.png"))

            # Complete Task as Employee
            page.get_by_text("Tasks", exact=True).first.click()
            page.wait_for_timeout(1200)
            page.get_by_test_id("task-list-card").get_by_text("Complete", exact=True).first.click()
            page.wait_for_timeout(1500)

            # 4. Verify HOD cannot see confidential grievance (UI + API 403)
            ui_login(page, f"hod.{tag}@pae.local", pw)
            page.goto(f"{WEB_BASE}/workplace", wait_until="domcontentloaded", timeout=30000)
            page.wait_for_timeout(1500)
            page.get_by_text("HR Helpdesk", exact=True).first.click()
            page.wait_for_timeout(1200)
            hod_sees_cg_ui = page.get_by_text("Private HR Matter", exact=False).count() > 0
            r_hod_cg = requests.get(f"{API_BASE}/helpdesk/tickets/{cg_doc['id']}", headers={"Authorization": f"Bearer {tok_hod}"}, timeout=10) if cg_doc else None

            # 5. Admin resolves Confidential Grievance & confirms Task
            ui_login(page, f"adm.{tag}@pae.local", pw)
            page.goto(f"{WEB_BASE}/workplace", wait_until="domcontentloaded", timeout=30000)
            page.wait_for_timeout(1500)
            page.get_by_text("HR Helpdesk", exact=True).first.click()
            page.wait_for_timeout(1200)
            page.get_by_text("Mark Resolved", exact=True).first.click()
            page.wait_for_timeout(1500)
            cg_res = DB.helpdesk_tickets.find_one({"id": cg_doc["id"]}) if cg_doc else None
            page.screenshot(path=str(SHOT_DIR / "pa03_helpdesk_resolved.png"))
            rec(
                "PA-E2E-3: Confidential grievance hidden from HOD (UI & 403) & resolved by HR/Admin",
                bool(cg_doc and cg_doc.get("is_confidential")) and not hod_sees_cg_ui and (r_hod_cg is not None and r_hod_cg.status_code == 403) and bool(cg_res and cg_res.get("status") == "resolved"),
                f"hod_ui={hod_sees_cg_ui} hod_api={r_hod_cg.status_code if r_hod_cg is not None else None} final={cg_res.get('status') if cg_res else None}",
            )

            page.get_by_text("Tasks", exact=True).first.click()
            page.wait_for_timeout(1200)
            page.get_by_test_id("task-list-card").get_by_text("Confirm", exact=True).first.click()
            page.wait_for_timeout(1500)
            tk_final = DB.tasks.find_one({"id": tk_doc["id"]}) if tk_doc else None
            rec("PA-E2E-4: Task created, completed by employee & confirmed by admin via UI", bool(tk_final and tk_final.get("status") == "confirmed" and tk_final.get("progress_pct") == 100), f"status={tk_final.get('status') if tk_final else None}")

            # 6. Disabled module enforcement in UI & backend
            requests.put(
                f"{API_BASE}/org-admin/industry-config",
                json={"org_type": "general_business", "enabled_modules": {"assets": False, "helpdesk": False, "tasks": False}},
                headers={"Authorization": f"Bearer {tok_adm}"},
                timeout=10,
            )
            page.goto(f"{WEB_BASE}/workplace", wait_until="domcontentloaded", timeout=30000)
            page.wait_for_timeout(1800)
            ui_dis = page.get_by_text("Workplace Modules Disabled", exact=False).count() > 0
            r_dis = requests.get(f"{API_BASE}/assets", headers={"Authorization": f"Bearer {tok_adm}"}, timeout=10)
            page.screenshot(path=str(SHOT_DIR / "pa05_disabled_modules.png"))
            rec("PA-E2E-5: Disabled Phase A modules blocked in UI & backend (403) with 0 page errors", ui_dis and r_dis.status_code == 403 and len(page_errors) == 0, f"ui_dis={ui_dis} api={r_dis.status_code} page_errors={len(page_errors)}")

            browser.close()
    finally:
        for col in ("organisations", "users", "assets", "asset_history", "helpdesk_tickets", "tasks", "notifications", "audit_logs"):
            DB[col].delete_many({"org_id": oid})
        DB.organisations.delete_many({"id": oid})

    passed = sum(1 for _, ok, _ in results if ok)
    failed = sum(1 for _, ok, _ in results if not ok)
    print(f"\n=== PHASE A PLAYWRIGHT BROWSER E2E SUMMARY: {passed}/{len(results)} PASSED, {failed} FAILED ===")
    raise SystemExit(0 if failed == 0 else 1)


if __name__ == "__main__":
    main()
