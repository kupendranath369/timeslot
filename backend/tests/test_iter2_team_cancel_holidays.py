# Iteration 2 regression: team board, cancel own requests, holiday calendar CRUD + effects
import os
from datetime import date, timedelta

import pytest
import requests

BASE_URL = os.environ.get("EXPO_BACKEND_URL").rstrip("/")
API = f"{BASE_URL}/api"
CREDS = {
    "employee": ("employee@timemark.in", "Employee@123"),
    "manager": ("manager@timemark.in", "Manager@123"),
    "hr": ("hr@timemark.in", "HrAdmin@123"),
    "priya": ("priya.nair@timemark.in", "Welcome@123"),
}
STATUSES = {"in_office", "wfh", "late", "on_leave", "not_in", "off"}


def H(tok):
    return {"Authorization": f"Bearer {tok}"}


@pytest.fixture(scope="module")
def tok():
    out = {}
    for k, (e, p) in CREDS.items():
        r = requests.post(f"{API}/auth/login", json={"email": e, "password": p}, timeout=30)
        assert r.status_code == 200, r.text
        out[k] = r.json()["access_token"]
    return out


@pytest.fixture(scope="module")
def me(tok):
    return {k: requests.get(f"{API}/auth/me", headers=H(t)).json() for k, t in tok.items()}


def future_weekday(offset_days):
    d = date.today() + timedelta(days=offset_days)
    while d.weekday() >= 5:
        d += timedelta(days=1)
    return d


# ---------------- Team board
class TestTeamToday:
    def test_manager_sees_direct_reports(self, tok, me):
        r = requests.get(f"{API}/team/today", headers=H(tok["manager"]))
        assert r.status_code == 200, r.text
        d = r.json()
        names = sorted(m["name"].split()[0] for m in d["members"])
        print("manager team:", names, d["counts"])
        assert {"Aarav", "Priya", "Vikram"}.issubset(set(names))
        assert all(m["status"] in STATUSES for m in d["members"])
        assert sum(d["counts"].values()) == len(d["members"])
        assert me["manager"]["id"] not in [m["id"] for m in d["members"]]
        assert "password_hash" not in str(d)

    def test_hr_sees_all_active_except_self(self, tok, me):
        r = requests.get(f"{API}/team/today", headers=H(tok["hr"]))
        assert r.status_code == 200
        d = r.json()
        ids = {m["id"] for m in d["members"]}
        emps = requests.get(f"{API}/admin/employees", headers=H(tok["hr"])).json()
        expected = {e["id"] for e in emps if e.get("active") and e["id"] != me["hr"]["id"]}
        assert ids == expected
        for k, v in d["counts"].items():
            assert v == sum(1 for m in d["members"] if m["status"] == k)

    def test_employee_forbidden(self, tok):
        assert requests.get(f"{API}/team/today", headers=H(tok["employee"])).status_code == 403


# ---------------- Cancel own requests
class TestCancel:
    def test_leave_cancel_flow(self, tok, me):
        # pick a far future single weekday with no overlap
        lid = None
        for off in range(70, 140, 3):
            d = future_weekday(off).isoformat()
            r = requests.post(f"{API}/leaves", headers=H(tok["employee"]), json={"leave_type": "sick", "from_date": d, "to_date": d, "reason": "TEST_cancel"})
            if r.status_code == 200:
                lid = r.json()["id"]
                break
        assert lid, f"could not create leave: {r.text}"
        # visible in manager approvals
        ap = requests.get(f"{API}/approvals", headers=H(tok["manager"])).json()
        assert lid in [x["id"] for x in ap["leaves"]]
        # other user can't cancel
        assert requests.post(f"{API}/requests/leave/{lid}/cancel", headers=H(tok["priya"])).status_code == 404
        assert requests.post(f"{API}/requests/leave/{lid}/cancel", headers=H(tok["manager"])).status_code == 404
        r = requests.post(f"{API}/requests/leave/{lid}/cancel", headers=H(tok["employee"]))
        assert r.status_code == 200 and r.json()["status"] == "cancelled"
        items = requests.get(f"{API}/leaves", headers=H(tok["employee"])).json()["items"]
        assert next(i for i in items if i["id"] == lid)["status"] == "cancelled"
        # second cancel -> 400
        assert requests.post(f"{API}/requests/leave/{lid}/cancel", headers=H(tok["employee"])).status_code == 400
        # gone from approvals; manager can't approve it
        ap = requests.get(f"{API}/approvals", headers=H(tok["manager"])).json()
        assert lid not in [x["id"] for x in ap["leaves"]]
        dr = requests.post(f"{API}/approvals/leave/{lid}", headers=H(tok["manager"]), json={"action": "approve", "comment": ""})
        assert dr.status_code in (400, 404, 422), dr.text
        # same dates can be re-applied (overlap + balance freed)
        r2 = requests.post(f"{API}/leaves", headers=H(tok["employee"]), json={"leave_type": "sick", "from_date": d, "to_date": d, "reason": "TEST_reapply"})
        assert r2.status_code == 200, r2.text
        assert requests.post(f"{API}/requests/leave/{r2.json()['id']}/cancel", headers=H(tok["employee"])).status_code == 200

    def test_cancel_freed_balance(self, tok):
        bal = requests.get(f"{API}/leaves", headers=H(tok["employee"])).json()
        items = bal["items"]
        pend = sum(i["days"] for i in items if i["status"] == "pending" and i["leave_type"] == "sick")
        avail = bal["balance"].get("sick", 0) - pend
        print("sick available", avail)
        if avail < 1:
            pytest.skip("no sick balance")
        # apply leave consuming entire available sick balance, cancel, re-apply 1 day
        start = future_weekday(200)
        end = start
        days = 1
        while days < avail:
            end += timedelta(days=1)
            if end.weekday() < 5:
                days += 1
        r = requests.post(f"{API}/leaves", headers=H(tok["employee"]), json={"leave_type": "sick", "from_date": start.isoformat(), "to_date": end.isoformat(), "reason": "TEST_full"})
        if r.status_code != 200:
            pytest.skip(f"could not create full leave: {r.text}")
        lid = r.json()["id"]
        x = future_weekday(260).isoformat()
        blocked = requests.post(f"{API}/leaves", headers=H(tok["employee"]), json={"leave_type": "sick", "from_date": x, "to_date": x, "reason": "TEST_block"})
        assert blocked.status_code == 400 and "Insufficient" in blocked.text
        assert requests.post(f"{API}/requests/leave/{lid}/cancel", headers=H(tok["employee"])).status_code == 200
        ok = requests.post(f"{API}/leaves", headers=H(tok["employee"]), json={"leave_type": "sick", "from_date": x, "to_date": x, "reason": "TEST_after"})
        assert ok.status_code == 200, ok.text
        requests.post(f"{API}/requests/leave/{ok.json()['id']}/cancel", headers=H(tok["employee"]))

    def test_claim_cancel_timeline(self, tok):
        r = requests.post(f"{API}/claims", headers=H(tok["employee"]), json={"category": "Food", "amount": 101, "date": date.today().isoformat(), "description": "TEST_claim_cancel"})
        assert r.status_code == 200, r.text
        cid = r.json()["id"]
        assert requests.post(f"{API}/requests/claim/{cid}/cancel", headers=H(tok["hr"])).status_code == 404
        assert requests.post(f"{API}/requests/claim/{cid}/cancel", headers=H(tok["employee"])).status_code == 200
        claims = requests.get(f"{API}/claims", headers=H(tok["employee"])).json()
        claims = claims if isinstance(claims, list) else claims.get("items", claims.get("claims", []))
        c = next(i for i in claims if i["id"] == cid)
        assert c["status"] == "cancelled"
        assert c["timeline"][-1]["status"] == "cancelled"
        ap = requests.get(f"{API}/approvals", headers=H(tok["hr"])).json()
        assert cid not in [x["id"] for x in ap["claims"]]

    def test_regularization_cancel(self, tok):
        rid = None
        for back in range(1, 40):
            d = date.today() - timedelta(days=back)
            if d.weekday() >= 5:
                continue
            r = requests.post(f"{API}/attendance/regularize", headers=H(tok["employee"]), json={"date": d.isoformat(), "kind": "missed_punch", "punch_in": "09:00", "punch_out": "18:00", "reason": "TEST_reg_cancel"})
            if r.status_code == 200:
                rid = r.json()["id"]
                break
        assert rid, r.text
        assert requests.post(f"{API}/requests/regularization/{rid}/cancel", headers=H(tok["employee"])).status_code == 200
        regs = requests.get(f"{API}/attendance/regularizations", headers=H(tok["employee"])).json()
        regs = regs if isinstance(regs, list) else regs.get("items", [])
        assert next(i for i in regs if i["id"] == rid)["status"] == "cancelled"
        ap = requests.get(f"{API}/approvals", headers=H(tok["manager"])).json()
        assert rid not in [x["id"] for x in ap["regularizations"]]

    def test_cancel_non_pending_and_bad_kind(self, tok):
        items = requests.get(f"{API}/leaves", headers=H(tok["employee"])).json()["items"]
        done = [i for i in items if i["status"] in ("approved", "rejected")]
        if done:
            assert requests.post(f"{API}/requests/leave/{done[0]['id']}/cancel", headers=H(tok["employee"])).status_code == 400
        assert requests.post(f"{API}/requests/foo/x/cancel", headers=H(tok["employee"])).status_code == 422
        assert requests.post(f"{API}/requests/leave/nonexistent/cancel", headers=H(tok["employee"])).status_code == 404


# ---------------- Holidays
class TestHolidays:
    created = []

    @classmethod
    def teardown_class(cls):
        t = requests.post(f"{API}/auth/login", json={"email": CREDS["hr"][0], "password": CREDS["hr"][1]}).json()["access_token"]
        for hid in cls.created:
            requests.delete(f"{API}/admin/holidays/{hid}", headers=H(t))

    def test_list_holidays(self, tok, me):
        r = requests.get(f"{API}/holidays", headers=H(tok["employee"]))
        assert r.status_code == 200
        office = me["employee"].get("office_id")
        assert all(h["office_ids"] == [] or office in h["office_ids"] for h in r.json())
        allh = requests.get(f"{API}/holidays?all_offices=true", headers=H(tok["hr"])).json()
        assert len(allh) >= len(r.json())
        print("office", office, "own", len(r.json()), "all", len(allh))

    def test_rbac_and_validation(self, tok):
        body = {"date": "2030-01-02", "name": "TEST_x", "office_ids": []}
        assert requests.post(f"{API}/admin/holidays", headers=H(tok["employee"]), json=body).status_code == 403
        assert requests.post(f"{API}/admin/holidays", headers=H(tok["manager"]), json=body).status_code == 403
        assert requests.post(f"{API}/admin/holidays", headers=H(tok["hr"]), json={**body, "office_ids": ["zzz"]}).status_code == 400
        assert requests.post(f"{API}/admin/holidays", headers=H(tok["hr"]), json={**body, "date": "2030-13-45"}).status_code in (400, 422)
        assert requests.put(f"{API}/admin/holidays/nope", headers=H(tok["hr"]), json=body).status_code == 404
        assert requests.delete(f"{API}/admin/holidays/nope", headers=H(tok["hr"])).status_code == 404

    def test_blr_holiday_effects(self, tok, me):
        assert me["employee"].get("office_id") == "blr"
        existing = {h["date"] for h in requests.get(f"{API}/holidays?all_offices=true&year={date.today().year + 1}", headers=H(tok["hr"])).json()}
        existing |= {h["date"] for h in requests.get(f"{API}/holidays?all_offices=true", headers=H(tok["hr"])).json()}
        d = future_weekday(20)
        while d.isoformat() in existing:
            d = future_weekday((d - date.today()).days + 1)
        ds = d.isoformat()
        month = ds[:7]
        before = requests.get(f"{API}/leaves/preview", headers=H(tok["employee"]), params={"from_date": ds, "to_date": ds}).json()["days"]
        assert before == 1
        r = requests.post(f"{API}/admin/holidays", headers=H(tok["hr"]), json={"date": ds, "name": "TEST_BLR Day", "office_ids": ["blr"]})
        assert r.status_code == 200, r.text
        hid = r.json()["id"]
        self.created.append(hid)
        assert "_id" not in r.json()
        days = requests.get(f"{API}/attendance/month", headers=H(tok["employee"]), params={"month": month}).json()["days"]
        day = next(x for x in days if x["date"] == ds)
        assert day["status"] == "holiday" and day["holiday"] == "TEST_BLR Day"
        assert requests.get(f"{API}/leaves/preview", headers=H(tok["employee"]), params={"from_date": ds, "to_date": ds}).json()["days"] == 0
        # leave apply rejects
        la = requests.post(f"{API}/leaves", headers=H(tok["employee"]), json={"leave_type": "casual", "from_date": ds, "to_date": ds, "reason": "TEST_on_hol"})
        assert la.status_code == 400
        # edit -> mumbai only: no longer affects blr
        u = requests.put(f"{API}/admin/holidays/{hid}", headers=H(tok["hr"]), json={"date": ds, "name": "TEST_BOM Day", "office_ids": ["bom"]})
        assert u.status_code == 200 and u.json()["office_ids"] == ["bom"] and u.json()["name"] == "TEST_BOM Day"
        days = requests.get(f"{API}/attendance/month", headers=H(tok["employee"]), params={"month": month}).json()["days"]
        assert next(x for x in days if x["date"] == ds)["status"] != "holiday"
        assert requests.get(f"{API}/leaves/preview", headers=H(tok["employee"]), params={"from_date": ds, "to_date": ds}).json()["days"] == 1
        assert ds not in [h["date"] for h in requests.get(f"{API}/holidays", headers=H(tok["employee"]), params={"year": d.year}).json()]
        assert ds in [h["date"] for h in requests.get(f"{API}/holidays", headers=H(tok["hr"]), params={"year": d.year, "all_offices": "true"}).json()]
        # delete
        assert requests.delete(f"{API}/admin/holidays/{hid}", headers=H(tok["hr"])).status_code == 200
        self.created.remove(hid)
        assert ds not in [h["date"] for h in requests.get(f"{API}/holidays", headers=H(tok["hr"]), params={"year": d.year, "all_offices": "true"}).json()]
