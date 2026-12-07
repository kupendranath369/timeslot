"""
Clock-In Stage 3E — Automated Playwright Browser E2E & Responsive UI Suite (Parts F & G).
Drives real headless Chromium against http://localhost:3000 with synthetic test accounts
in an isolated test organisation (cleaned up in finally). Saves workflow screenshots.
"""
from __future__ import annotations

import sys
import uuid
from datetime import datetime, timezone
from pathlib import Path

from playwright.sync_api import sync_playwright
from pymongo import MongoClient

BACKEND_DIR = Path(r"d:\2026\app\timeslot-4-12-2026\05_12_timeslot_repo\timeslot\backend")
SHOT_DIR = Path(r"d:\2026\app\timeslot-4-12-2026\screenshots_stage3e")
SHOT_DIR.mkdir(parents=True, exist_ok=True)
sys.path.insert(0, str(BACKEND_DIR))

from core import hash_pw

APP_URL = "http://localhost:3000"
MONGO_URL = "mongodb://127.0.0.1:27017"
DB_NAME = "timeslot_hrms"

RESULTS: list[tuple[str, str, str]] = []


def check(name: str, condition: bool, detail: str = ""):
    status = "PASS" if condition else "FAIL"
    RESULTS.append((name, status, detail))
    print(f"[{status}] {name}" + (f" — {detail}" if detail else ""))


def ui_login(page, email: str, password: str):
    page.goto(f"{APP_URL}/login", wait_until="networkidle")
    page.wait_for_selector('[data-testid="login-email-input"]', timeout=15000)
    page.locator('[data-testid="login-email-input"]').fill(email)
    page.locator('[data-testid="login-password-input"]').fill(password)
    page.locator('[data-testid="login-submit-button"]').click()
    page.wait_for_url(lambda u: "/login" not in u, timeout=12000)
    page.wait_for_timeout(1200)


def main():
    client = MongoClient(MONGO_URL)
    db = client[DB_NAME]

    tag = f"e2e_{uuid.uuid4().hex[:8]}"
    org_id = f"org_{tag}"
    pw_plain = "E2eSynthetic#2026!"
    pw_hash = hash_pw(pw_plain)

    emp_email = f"fac_{tag}@e2e.local"
    adm_email = f"adm_{tag}@e2e.local"
    uid_emp = f"u_emp_{tag}"
    uid_adm = f"u_adm_{tag}"

    try:
        now_iso = datetime.now(timezone.utc).isoformat()
        db.organisations.insert_one({
            "id": org_id,
            "name": "E2E Synthetic Institute",
            "joining_code": f"E2E{tag[-5:]}",
            "status": "active",
            "org_type": "college",
            "education_mode": True,
            "enabled_modules": {"education": True, "payroll": True, "biometric_hardware": True},
            "leave_workflow": ["hod", "principal"],
            "timezone": "Asia/Kolkata",
            "created_at": now_iso,
        })
        base = {"password_hash": pw_hash, "active": True, "token_version": 0, "joining_date": "2025-01-01", "monthly_gross": 50000, "leave_balance": {"casual": 12, "sick": 10, "earned": 15}}
        db.users.insert_many([
            {**base, "id": uid_adm, "org_id": org_id, "email": adm_email, "employee_code": "E2E01", "name": "E2E Admin", "role": "org_admin", "roles": ["org_admin", "hr_admin", "principal", "employee"], "department": "Admin"},
            {**base, "id": uid_emp, "org_id": org_id, "email": emp_email, "employee_code": "E2E02", "name": "E2E Faculty", "role": "employee", "roles": ["employee"], "department": "CSE", "designation": "Assistant Professor"},
        ])
        db.payslips.insert_one({
            "id": f"slip_{tag}", "org_id": org_id, "user_id": uid_emp, "employee_name": "E2E Faculty", "employee_code": "E2E02",
            "department": "CSE", "month": "2026-11", "month_label": "November 2026", "gross": 50000, "gross_pay": 50000, "net_pay": 46500, "published": True, "status": "published", "created_at": now_iso,
        })

        with sync_playwright() as p:
            browser = p.chromium.launch(headless=True)
            context = browser.new_context(viewport={"width": 1280, "height": 860})
            page = context.new_page()
            console_errors: list[str] = []
            page.on("pageerror", lambda err: console_errors.append(str(err)))

            # 1. Login screen renders cleanly + invalid password shows error
            page.goto(f"{APP_URL}/login", wait_until="networkidle")
            page.wait_for_selector('[data-testid="login-email-input"]', timeout=15000)
            page.screenshot(path=str(SHOT_DIR / "01_login.png"))
            page.fill('[data-testid="login-email-input"]', emp_email)
            page.fill('[data-testid="login-password-input"]', "WrongPass123")
            page.click('[data-testid="login-submit-button"]')
            page.wait_for_timeout(1200)
            bad_err_visible = page.locator("text=Incorrect").count() > 0
            check("E2E-1: Login page loads & rejects wrong password cleanly", bad_err_visible)

            # 2. Employee valid UI login -> Home Dashboard renders with Academic tile
            ui_login(page, emp_email, pw_plain)
            home_ok = page.locator('[data-testid="home-screen"]').count() > 0 and "/login" not in page.url
            page.screenshot(path=str(SHOT_DIR / "02_employee_dashboard.png"))
            check("E2E-2: Employee UI login loads Home Dashboard", home_ok, f"url={page.url}")

            # 3. Role-based URL restriction: Employee visiting /org-admin is redirected away
            page.goto(f"{APP_URL}/org-admin", wait_until="networkidle")
            page.wait_for_timeout(1000)
            blocked_admin = page.locator('[data-testid="org-admin-portal"]').count() == 0
            check("E2E-3: Employee blocked from /org-admin via direct URL", blocked_admin, f"url={page.url}")

            # 4. Employee Academic Portal accessible directly & shows tabs
            page.goto(f"{APP_URL}/academic", wait_until="networkidle")
            page.wait_for_timeout(1200)
            acad_ok = page.locator('[data-testid="academic-portal"]').count() > 0
            page.screenshot(path=str(SHOT_DIR / "03_academic_portal.png"))
            check("E2E-4: Faculty accesses Academic Portal directly", acad_ok)

            # 5. Employee Leaves screen + Short Leave modal
            page.goto(f"{APP_URL}/leaves", wait_until="networkidle")
            page.wait_for_timeout(1200)
            leaves_ok = page.locator('[data-testid="apply-leave-button"]').count() > 0
            if leaves_ok:
                page.click('[data-testid="apply-leave-button"]')
                page.wait_for_timeout(800)
                short_tab = page.locator('[data-testid="leave-duration-mode-short_leave"]')
                if short_tab.count() > 0:
                    short_tab.click()
                    page.wait_for_timeout(500)
                page.screenshot(path=str(SHOT_DIR / "04_apply_short_leave.png"))
            short_ui_ok = page.locator('[data-testid="short-leave-start-time"]').count() > 0
            check("E2E-5: Apply Short Leave (HH:MM to HH:MM) UI opens & renders time pickers", leaves_ok and short_ui_ok)

            # 6. Employee Payslips screen renders published slip & PDF download icon
            page.goto(f"{APP_URL}/pay", wait_until="networkidle")
            page.wait_for_timeout(1200)
            pdf_btn = page.locator('[data-testid="payslip-pdf-2026-11"]').count() > 0
            page.screenshot(path=str(SHOT_DIR / "05_employee_payslips.png"))
            check("E2E-6: Employee Payslips screen renders published payslip & PDF button", pdf_btn)

            # 7. Sign in as Org Admin -> Org Admin Portal (Org & Methods, Biometric Devices, HR & Payroll)
            context.clear_cookies()
            page.evaluate("localStorage.clear()")
            ui_login(page, adm_email, pw_plain)
            page.goto(f"{APP_URL}/org-admin", wait_until="networkidle")
            page.wait_for_timeout(1500)
            adm_ok = page.locator('[data-testid="org-admin-portal"]').count() > 0
            page.screenshot(path=str(SHOT_DIR / "06_org_admin_methods.png"))
            if adm_ok:
                page.locator("text=Biometric Devices").first.click()
                page.wait_for_timeout(800)
                page.screenshot(path=str(SHOT_DIR / "07_org_admin_biometric.png"))
                page.locator("text=HR, Payroll & Reports").first.click()
                page.wait_for_timeout(800)
                page.screenshot(path=str(SHOT_DIR / "08_org_admin_hr_payroll.png"))
            hr_tab_ok = page.locator("text=Configurable Indian Payroll").count() > 0
            check("E2E-7: Org Admin Portal renders Methods, Biometric Devices & HR/Payroll tabs", adm_ok and hr_tab_ok)

            # 8. Responsive viewport checks (Mobile 390x844, Tablet 768x1024, Desktop 1440x900)
            resp_ok = True
            for label, w, h in [("mobile", 390, 844), ("tablet", 768, 1024), ("desktop", 1440, 900)]:
                page.set_viewport_size({"width": w, "height": h})
                page.goto(f"{APP_URL}/", wait_until="networkidle")
                page.wait_for_timeout(800)
                overflow = page.evaluate("document.documentElement.scrollWidth > window.innerWidth + 24")
                if overflow:
                    resp_ok = False
                if label == "mobile":
                    page.screenshot(path=str(SHOT_DIR / "09_mobile_responsive.png"))
            check("E2E-8: Responsive layouts (Mobile 390px, Tablet 768px, Desktop 1440px) & zero page errors", resp_ok and len(console_errors) == 0, f"resp_ok={resp_ok}, page_errors={len(console_errors)}")

            browser.close()

    finally:
        for col in ("organisations", "users", "payslips", "leaves", "audit_logs"):
            db[col].delete_many({"org_id": org_id})
        db.organisations.delete_many({"id": org_id})
        db.users.delete_many({"id": {"$in": [uid_emp, uid_adm]}})
        client.close()

    passed = sum(1 for _, s, _ in RESULTS if s == "PASS")
    failed = sum(1 for _, s, _ in RESULTS if s == "FAIL")
    print(f"\n=== PLAYWRIGHT BROWSER E2E SUMMARY: {passed}/{len(RESULTS)} PASSED, {failed} FAILED ===")
    sys.exit(0 if failed == 0 else 1)


if __name__ == "__main__":
    main()
