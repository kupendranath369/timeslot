# Time Mark HRMS API regression tests (auth, RBAC, dashboard, attendance, leaves, payslips, claims, approvals, admin)
import os
import uuid
from datetime import date, timedelta

import pytest
import requests

BASE_URL = os.environ.get("EXPO_BACKEND_URL").rstrip("/")
API = f"{BASE_URL}/api"
CREDS = {
    "employee": ("employee@timemark.in", "Employee@123"),
    "manager": ("manager@timemark.in", "Manager@123"),
    "hr": ("hr@timemark.in", "HrAdmin@123"),
}
BLR = (12.9352, 77.6245)


def login(email, pw):
    r = requests.post(f"{API}/auth/login", json={"email": email, "password": pw}, timeout=30)
    assert r.status_code == 200, r.text
    return r.json()


def H(tok):
    return {"Authorization": f"Bearer {tok}"}


@pytest.fixture(scope="module")
def tokens():
    return {k: login(*v)["access_token"] for k, v in CREDS.items()}


@pytest.fixture(scope="module")
def manager_id(tokens):
    return requests.get(f"{API}/auth/me", headers=H(tokens["manager"])).json()["id"]


@pytest.fixture(scope="module")
def test_users(tokens, manager_id):
    """Create 2 TEST_ employees under manager (used for punch/leave/claim flows), deactivate after."""
    users = []
    for i in range(2):
        email = f"test_{uuid.uuid4().hex[:8]}@timemark.in"
        r = requests.post(f"{API}/admin/employees", headers=H(tokens["hr"]),
                          json={"name": f"TEST_User{i}", "email": email, "manager_id": manager_id, "office_id": "blr"})
        assert r.status_code == 200, r.text
        u = r.json()
        assert u["email"] == email and "password_hash" not in u and u["leave_balance"]["casual"] == 12
        # iter3: HR-created employees have no password until activated via /auth/activate
        act = requests.post(f"{API}/auth/activate", json={"employee_code": u["employee_code"], "email": email, "password": "Welcome@123"}, timeout=30)
        assert act.status_code == 200, act.text
        tok = act.json()["access_token"]
        users.append({"id": u["id"], "email": email, "token": tok})
    yield users
    for u in users:
        requests.patch(f"{API}/admin/employees/{u['id']}", headers=H(tokens["hr"]), json={"active": False})


def next_weekday(start, n=0):
    d = start
    while d.weekday() >= 5:
        d += timedelta(days=1)
    return d


# ---- Auth & RBAC
class TestAuth:
    def test_login_all_roles(self):
        for key, (e, p) in CREDS.items():
            d = login(e, p)
            assert d["access_token"] and d["user"]["email"] == e and "password_hash" not in d["user"]

    def test_login_bad_password(self):
        r = requests.post(f"{API}/auth/login", json={"email": CREDS["employee"][0], "password": "wrong"})
        assert r.status_code == 401

    def test_me_and_no_token(self, tokens):
        r = requests.get(f"{API}/auth/me", headers=H(tokens["hr"]))
        assert r.status_code == 200 and r.json()["role"] == "hr_admin"
        assert requests.get(f"{API}/auth/me").status_code == 401

    def test_rbac(self, tokens):
        assert requests.get(f"{API}/approvals", headers=H(tokens["employee"])).status_code == 403
        assert requests.get(f"{API}/admin/employees", headers=H(tokens["employee"])).status_code == 403
        assert requests.get(f"{API}/admin/employees", headers=H(tokens["manager"])).status_code == 403
        assert requests.get(f"{API}/admin/payroll", headers=H(tokens["manager"])).status_code == 403
        assert requests.get(f"{API}/approvals", headers=H(tokens["manager"])).status_code == 200


# ---- Dashboard
class TestDashboard:
    def test_summary_fields(self, tokens):
        r = requests.get(f"{API}/dashboard/summary", headers=H(tokens["manager"]))
        assert r.status_code == 200
        d = r.json()
        for k in ["user", "server_time", "settings", "office", "today", "leave_balance", "my_pending", "approvals_pending", "announcements", "latest_payslip"]:
            assert k in d, k
        assert d["office"]["id"] == "blr" and d["approvals_pending"] >= 1
        assert set(d["leave_balance"]) >= {"casual", "sick", "earned"}


# ---- Attendance punch / month / regularize
class TestAttendance:
    def test_office_punch_flow(self, test_users):
        t = test_users[0]["token"]
        r = requests.post(f"{API}/attendance/punch", headers=H(t), json={"wfh": False, "lat": 19.07, "lng": 72.87})
        assert r.status_code == 400 and "km" in r.json()["detail"]
        r = requests.post(f"{API}/attendance/punch", headers=H(t), json={"wfh": False})
        assert r.status_code == 400
        r = requests.post(f"{API}/attendance/punch", headers=H(t), json={"wfh": False, "lat": BLR[0], "lng": BLR[1]})
        assert r.status_code == 200 and r.json()["action"] == "in" and r.json()["record"]["mode"] == "office"
        r = requests.post(f"{API}/attendance/punch", headers=H(t), json={"wfh": False, "lat": BLR[0], "lng": BLR[1]})
        assert r.status_code == 200 and r.json()["action"] == "out" and r.json()["record"]["punch_out"]
        r = requests.post(f"{API}/attendance/punch", headers=H(t), json={"wfh": False, "lat": BLR[0], "lng": BLR[1]})
        assert r.status_code == 400

    def test_wfh_punch_no_coords(self, test_users):
        t = test_users[1]["token"]
        r = requests.post(f"{API}/attendance/punch", headers=H(t), json={"wfh": True})
        assert r.status_code == 200 and r.json()["record"]["mode"] == "wfh"
        d = requests.get(f"{API}/dashboard/summary", headers=H(t)).json()
        assert d["today"] and d["today"]["punch_in"] and not d["today"]["punch_out"]
        r = requests.post(f"{API}/attendance/punch", headers=H(t), json={"wfh": False})  # punch-out keeps WFH mode
        assert r.status_code == 200 and r.json()["action"] == "out"

    def test_month(self, tokens):
        m = date.today().strftime("%Y-%m")
        r = requests.get(f"{API}/attendance/month", params={"month": m}, headers=H(tokens["employee"]))
        assert r.status_code == 200
        d = r.json()
        assert len(d["days"]) >= 28 and "counts" in d and isinstance(d["logs"], list)
        assert requests.get(f"{API}/attendance/month", params={"month": "bad"}, headers=H(tokens["employee"])).status_code == 422

    def test_regularize_and_approve(self, tokens, test_users):
        t = test_users[0]["token"]
        d = date.today() - timedelta(days=3)
        while d.weekday() >= 5:
            d -= timedelta(days=1)
        ds = d.isoformat()
        fut = (date.today() + timedelta(days=5)).isoformat()
        assert requests.post(f"{API}/attendance/regularize", headers=H(t), json={"date": fut, "punch_in": "09:30", "punch_out": "18:00", "reason": "TEST_x"}).status_code == 400
        assert requests.post(f"{API}/attendance/regularize", headers=H(t), json={"date": ds, "punch_in": "18:00", "punch_out": "09:30", "reason": "TEST_x"}).status_code == 400
        r = requests.post(f"{API}/attendance/regularize", headers=H(t), json={"date": ds, "punch_in": "09:30", "punch_out": "18:00", "reason": "TEST_missed"})
        assert r.status_code == 200, r.text
        rid = r.json()["id"]
        assert requests.post(f"{API}/attendance/regularize", headers=H(t), json={"date": ds, "punch_in": "09:30", "punch_out": "18:00", "reason": "TEST_dup"}).status_code == 400
        ap = requests.get(f"{API}/approvals", headers=H(tokens["manager"])).json()
        assert rid in [x["id"] for x in ap["regularizations"]]
        r = requests.post(f"{API}/approvals/regularization/{rid}", headers=H(tokens["manager"]), json={"action": "approve", "comment": "ok"})
        assert r.status_code == 200 and r.json()["status"] == "approved"
        mon = requests.get(f"{API}/attendance/month", params={"month": ds[:7]}, headers=H(t)).json()
        rec = [x for x in mon["logs"] if x["date"] == ds]
        assert rec and rec[0]["regularized"] and rec[0]["hours"] == 8.5


# ---- Leaves
class TestLeaves:
    def test_leave_flow(self, tokens, test_users):
        t = test_users[1]["token"]
        f = next_weekday(date.today() + timedelta(days=40))
        pv = requests.get(f"{API}/leaves/preview", params={"from_date": f.isoformat(), "to_date": f.isoformat(), "half_day": "true"}, headers=H(t)).json()
        assert pv["days"] == 0.5
        # balance validation (casual=12)
        r = requests.post(f"{API}/leaves", headers=H(t), json={"leave_type": "casual", "from_date": f.isoformat(), "to_date": (f + timedelta(days=30)).isoformat(), "reason": "TEST_long"})
        assert r.status_code == 400 and "Insufficient" in r.json()["detail"]
        r = requests.post(f"{API}/leaves", headers=H(t), json={"leave_type": "casual", "from_date": f.isoformat(), "to_date": f.isoformat(), "half_day": True, "reason": "TEST_half"})
        assert r.status_code == 200 and r.json()["days"] == 0.5
        lid = r.json()["id"]
        r = requests.post(f"{API}/leaves", headers=H(t), json={"leave_type": "sick", "from_date": f.isoformat(), "to_date": f.isoformat(), "reason": "TEST_overlap"})
        assert r.status_code == 400 and "already" in r.json()["detail"]
        r = requests.post(f"{API}/leaves", headers=H(t), json={"leave_type": "casual", "from_date": f.isoformat(), "to_date": (f + timedelta(days=1)).isoformat(), "half_day": True, "reason": "TEST_bad"})
        assert r.status_code == 400
        r = requests.post(f"{API}/approvals/leave/{lid}", headers=H(tokens["manager"]), json={"action": "approve"})
        assert r.status_code == 200
        d = requests.get(f"{API}/leaves", headers=H(t)).json()
        assert d["balance"]["casual"] == 11.5
        assert [x for x in d["items"] if x["id"] == lid][0]["status"] == "approved"
        r = requests.post(f"{API}/approvals/leave/{lid}", headers=H(tokens["manager"]), json={"action": "approve"})
        assert r.status_code == 404


# ---- Payslips & documents
class TestPayslips:
    def test_payslips_and_docs(self, tokens):
        t = tokens["employee"]
        ps = requests.get(f"{API}/payslips", headers=H(t)).json()
        assert len(ps) >= 6
        p = requests.get(f"{API}/payslips/{ps[0]['id']}", headers=H(t))
        assert p.status_code == 200 and p.json()["net_pay"] > 0
        assert requests.get(f"{API}/payslips/{ps[0]['id']}", headers=H(tokens["manager"])).status_code == 404
        docs = requests.get(f"{API}/documents", headers=H(t)).json()
        assert docs[0]["category"] == "Tax" and len(docs) == 5


# ---- Upload + claims + pay
class TestClaims:
    PNG = bytes.fromhex("89504E470D0A1A0A0000000D49484452000000010000000108060000001F15C4890000000D49444154789C6360000002000154A24F5D0000000049454E44AE426082")

    def test_upload_claim_flow(self, tokens, test_users):
        t = test_users[0]["token"]
        r = requests.post(f"{API}/upload", headers=H(t), files={"file": ("TEST_r.png", self.PNG, "image/png")}, timeout=90)
        assert r.status_code == 200, r.text
        path = r.json()["path"]
        f = requests.get(f"{API}/files/{path}", params={"token": t}, timeout=60)
        assert f.status_code == 200 and f.content[:4] == self.PNG[:4]
        assert requests.get(f"{API}/files/{path}", params={"token": tokens["employee"]}).status_code == 403
        assert requests.post(f"{API}/upload", headers=H(t), files={"file": ("x.txt", b"hi", "text/plain")}).status_code == 400
        r = requests.post(f"{API}/claims", headers=H(t), json={"category": "Food", "amount": 450.5, "date": date.today().isoformat(), "description": "TEST_lunch", "receipt_path": path})
        assert r.status_code == 200 and r.json()["status"] == "pending"
        cid = r.json()["id"]
        assert requests.post(f"{API}/claims", headers=H(t), json={"category": "Food", "amount": 10, "date": (date.today() + timedelta(days=3)).isoformat()}).status_code == 400
        assert requests.post(f"{API}/claims/{cid}/pay", headers=H(tokens["hr"])).status_code == 400
        assert requests.post(f"{API}/approvals/claim/{cid}", headers=H(tokens["manager"]), json={"action": "approve"}).status_code == 200
        ap = requests.get(f"{API}/approvals", headers=H(tokens["hr"])).json()
        assert cid in [x["id"] for x in ap["to_pay"]]
        assert requests.post(f"{API}/claims/{cid}/pay", headers=H(tokens["manager"])).status_code == 403
        assert requests.post(f"{API}/claims/{cid}/pay", headers=H(tokens["hr"])).status_code == 200
        c = [x for x in requests.get(f"{API}/claims", headers=H(t)).json() if x["id"] == cid][0]
        assert c["status"] == "paid" and [s["status"] for s in c["timeline"]] == ["pending", "approved", "paid"]

    def test_reject_with_comment(self, tokens, test_users):
        t = test_users[1]["token"]
        cid = requests.post(f"{API}/claims", headers=H(t), json={"category": "Internet", "amount": 999, "date": date.today().isoformat(), "description": "TEST_net"}).json()["id"]
        r = requests.post(f"{API}/approvals/claim/{cid}", headers=H(tokens["manager"]), json={"action": "reject", "comment": "TEST_no receipt"})
        assert r.status_code == 200 and r.json()["status"] == "rejected"
        c = [x for x in requests.get(f"{API}/claims", headers=H(t)).json() if x["id"] == cid][0]
        assert c["status"] == "rejected" and c["comment"] == "TEST_no receipt"


# ---- HR admin
class TestAdmin:
    def test_employees_list_patch(self, tokens, test_users):
        h = H(tokens["hr"])
        lst = requests.get(f"{API}/admin/employees", headers=h).json()
        assert len(lst) >= 6 and all("password_hash" not in u for u in lst)
        dup = requests.post(f"{API}/admin/employees", headers=h, json={"name": "TEST_dup", "email": CREDS["employee"][0]})
        assert dup.status_code == 400
        uid = test_users[0]["id"]
        r = requests.patch(f"{API}/admin/employees/{uid}", headers=h, json={"designation": "TEST_Senior"})
        assert r.status_code == 200 and r.json()["designation"] == "TEST_Senior"
        assert requests.patch(f"{API}/admin/employees/nope", headers=h, json={"designation": "x"}).status_code == 404

    def test_office_and_shift(self, tokens):
        h = H(tokens["hr"])
        offs = requests.get(f"{API}/offices", headers=h).json()
        assert {o["id"] for o in offs} >= {"blr", "bom", "del"}
        blr = [o for o in offs if o["id"] == "blr"][0]
        r = requests.put(f"{API}/admin/offices/blr", headers=h, json={"lat": blr["lat"], "lng": blr["lng"], "radius_m": blr["radius_m"] + 1})
        assert r.status_code == 200 and r.json()["radius_m"] == blr["radius_m"] + 1
        requests.put(f"{API}/admin/offices/blr", headers=h, json={"lat": blr["lat"], "lng": blr["lng"], "radius_m": blr["radius_m"]})
        assert requests.put(f"{API}/admin/offices/blr", headers=h, json={"lat": 100, "lng": 0, "radius_m": 300}).status_code == 422
        s = requests.get(f"{API}/admin/shift", headers=h).json()
        assert requests.put(f"{API}/admin/shift", headers=h, json={"shift_start": "18:00", "shift_end": "09:00", "grace_minutes": 15}).status_code == 400
        r = requests.put(f"{API}/admin/shift", headers=h, json={"shift_start": s["shift_start"], "shift_end": s["shift_end"], "grace_minutes": s["grace_minutes"]})
        assert r.status_code == 200 and r.json()["shift_start"] == s["shift_start"]

    def test_announcement(self, tokens):
        r = requests.post(f"{API}/announcements", headers=H(tokens["hr"]), json={"title": "TEST_Announce", "body": "TEST body", "tag": "General"})
        assert r.status_code == 200
        assert requests.post(f"{API}/announcements", headers=H(tokens["manager"]), json={"title": "TEST_x", "body": "xxx"}).status_code == 403
        assert any(a["id"] == r.json()["id"] for a in requests.get(f"{API}/announcements", headers=H(tokens["employee"])).json())

    def test_payroll(self, tokens):
        h = H(tokens["hr"])
        rows = requests.get(f"{API}/admin/payroll", headers=h).json()
        assert len(rows) >= 6
        m = rows[0]["month"]  # re-publish latest month (idempotent, keeps state published)
        assert rows[0]["published"] is True
        r = requests.post(f"{API}/admin/payroll/publish", headers=h, json={"month": m, "publish": True})
        assert r.status_code == 200 and r.json()["ok"]
        assert requests.post(f"{API}/admin/payroll/generate", headers=h, json={"month": "bad"}).status_code == 422
