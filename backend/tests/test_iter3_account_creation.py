# Iteration 3: account creation — login by email/employee ID, activate, HR google_email, Google session
import os
import uuid

import pytest
import requests

BASE_URL = os.environ.get("EXPO_BACKEND_URL").rstrip("/")
API = f"{BASE_URL}/api"


def H(tok):
    return {"Authorization": f"Bearer {tok}"}


@pytest.fixture(scope="module")
def hr():
    r = requests.post(f"{API}/auth/login", json={"email": "hr@timemark.in", "password": "HrAdmin@123"}, timeout=30)
    assert r.status_code == 200, r.text
    return r.json()["access_token"]


@pytest.fixture(scope="module")
def created(hr):
    """Create TEST_ employees; deactivate them at the end (no delete endpoint)."""
    made = []

    def _make(**extra):
        sfx = uuid.uuid4().hex[:6]
        body = {"name": f"TEST_ Emp {sfx}", "email": f"test_emp_{sfx}@timemark.in", **extra}
        r = requests.post(f"{API}/admin/employees", json=body, headers=H(hr), timeout=30)
        assert r.status_code == 200, r.text
        made.append(r.json()["id"])
        return r.json()

    yield _make
    for eid in made:
        requests.patch(f"{API}/admin/employees/{eid}", json={"active": False}, headers=H(hr), timeout=30)


# ---- Login by work email OR employee ID
class TestLogin:
    def test_login_by_employee_code_lowercase(self):
        r = requests.post(f"{API}/auth/login", json={"email": "tm1003", "password": "Employee@123"}, timeout=30)
        assert r.status_code == 200, r.text
        d = r.json()
        assert d["user"]["employee_code"] == "TM1003"
        assert d["user"]["email"] == "employee@timemark.in"
        assert "password_hash" not in d["user"] and d["user"]["has_password"] is True

    def test_login_by_email_uppercase(self):
        r = requests.post(f"{API}/auth/login", json={"email": "EMPLOYEE@timemark.in", "password": "Employee@123"}, timeout=30)
        assert r.status_code == 200 and r.json()["access_token"]

    def test_wrong_password_401(self):
        r = requests.post(f"{API}/auth/login", json={"email": "TM1003", "password": "nope12345"}, timeout=30)
        assert r.status_code == 401
        assert "Incorrect" in r.json()["detail"]

    def test_unknown_code_401(self):
        r = requests.post(f"{API}/auth/login", json={"email": "TM9999", "password": "whatever1"}, timeout=30)
        assert r.status_code == 401

    def test_not_activated_401_message(self, created):
        emp = created()
        assert emp["has_password"] is False and emp["employee_code"].startswith("TM")
        for ident in (emp["email"], emp["employee_code"].lower()):
            r = requests.post(f"{API}/auth/login", json={"email": ident, "password": "Welcome@123"}, timeout=30)
            assert r.status_code == 401
            assert "isn't set up yet" in r.json()["detail"]


# ---- Activation with employee ID + work email
class TestActivate:
    def test_activate_flow(self, created):
        emp = created()
        code, email = emp["employee_code"], emp["email"]
        # mismatched email
        r = requests.post(f"{API}/auth/activate", json={"employee_code": code, "email": "someone.else@timemark.in", "password": "NewPass@123"}, timeout=30)
        assert r.status_code == 400
        # short password -> 422
        r = requests.post(f"{API}/auth/activate", json={"employee_code": code, "email": email, "password": "short"}, timeout=30)
        assert r.status_code == 422
        # success (lowercase code, uppercase email)
        r = requests.post(f"{API}/auth/activate", json={"employee_code": code.lower(), "email": email.upper(), "password": "NewPass@123"}, timeout=30)
        assert r.status_code == 200, r.text
        d = r.json()
        assert d["access_token"] and d["user"]["has_password"] is True and d["user"]["employee_code"] == code
        me = requests.get(f"{API}/auth/me", headers=H(d["access_token"]), timeout=30)
        assert me.status_code == 200 and me.json()["email"] == email
        # already active
        r = requests.post(f"{API}/auth/activate", json={"employee_code": code, "email": email, "password": "Other@1234"}, timeout=30)
        assert r.status_code == 400 and "already active" in r.json()["detail"]
        # login with new password by code and by email
        for ident in (code, email):
            r = requests.post(f"{API}/auth/login", json={"email": ident, "password": "NewPass@123"}, timeout=30)
            assert r.status_code == 200, r.text

    def test_activate_unknown_code_400(self):
        r = requests.post(f"{API}/auth/activate", json={"employee_code": "TM9999", "email": "x@timemark.in", "password": "NewPass@123"}, timeout=30)
        assert r.status_code == 400

    def test_activate_seeded_active_user_400(self):
        r = requests.post(f"{API}/auth/activate", json={"employee_code": "TM1003", "email": "employee@timemark.in", "password": "Hacker@123"}, timeout=30)
        assert r.status_code == 400
        # password unchanged
        r = requests.post(f"{API}/auth/login", json={"email": "TM1003", "password": "Employee@123"}, timeout=30)
        assert r.status_code == 200


# ---- HR google_email management
class TestGoogleEmail:
    def test_create_with_gmail_and_duplicate(self, hr, created):
        g = f"test.{uuid.uuid4().hex[:6]}@gmail.com"
        emp = created(google_email=g.upper())
        assert emp["google_email"] == g
        sfx = uuid.uuid4().hex[:6]
        r = requests.post(f"{API}/admin/employees", json={"name": "TEST_ Dup", "email": f"test_dup_{sfx}@timemark.in", "google_email": g}, headers=H(hr), timeout=30)
        assert r.status_code == 400 and "Gmail" in r.json()["detail"]

    def test_patch_gmail_duplicate_and_clear(self, hr, created):
        g = f"test.{uuid.uuid4().hex[:6]}@gmail.com"
        a = created(google_email=g)
        b = created()
        r = requests.patch(f"{API}/admin/employees/{b['id']}", json={"google_email": g}, headers=H(hr), timeout=30)
        assert r.status_code == 400
        # gmail equal to another employee's work email -> 400
        r = requests.patch(f"{API}/admin/employees/{b['id']}", json={"google_email": "employee@timemark.in"}, headers=H(hr), timeout=30)
        assert r.status_code == 400
        r = requests.patch(f"{API}/admin/employees/{b['id']}", json={"google_email": "notanemail"}, headers=H(hr), timeout=30)
        assert r.status_code == 400
        g2 = f"test.{uuid.uuid4().hex[:6]}@gmail.com"
        r = requests.patch(f"{API}/admin/employees/{b['id']}", json={"google_email": g2}, headers=H(hr), timeout=30)
        assert r.status_code == 200 and r.json()["google_email"] == g2
        r = requests.patch(f"{API}/admin/employees/{a['id']}", json={"google_email": ""}, headers=H(hr), timeout=30)
        assert r.status_code == 200 and r.json()["google_email"] is None
        lst = requests.get(f"{API}/admin/employees", headers=H(hr), timeout=30).json()
        row = next(e for e in lst if e["id"] == a["id"])
        assert row["google_email"] is None

    def test_list_has_password_no_hash(self, hr):
        lst = requests.get(f"{API}/admin/employees", headers=H(hr), timeout=30).json()
        assert all("password_hash" not in e and "_id" not in e for e in lst)
        assert all(isinstance(e["has_password"], bool) for e in lst)
        aarav = next(e for e in lst if e["employee_code"] == "TM1003")
        assert aarav["has_password"] is True

    def test_employee_cannot_create(self):
        t = requests.post(f"{API}/auth/login", json={"email": "employee@timemark.in", "password": "Employee@123"}, timeout=30).json()["access_token"]
        r = requests.post(f"{API}/admin/employees", json={"name": "TEST_ X", "email": "test_x@timemark.in"}, headers=H(t), timeout=30)
        assert r.status_code == 403


# ---- Google session exchange (real OAuth not automatable)
class TestGoogleSession:
    def test_invalid_session_401(self):
        r = requests.post(f"{API}/auth/session", json={"session_id": "invalid-session-xyz"}, timeout=30)
        assert r.status_code == 401
