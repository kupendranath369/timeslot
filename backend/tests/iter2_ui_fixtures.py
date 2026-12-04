# Creates TEST_ pending leave/claim/regularization for employee for UI cancel tests; prints ids
import os
from datetime import date, timedelta
import requests

API = os.environ.get("EXPO_BACKEND_URL").rstrip("/") + "/api"
t = requests.post(f"{API}/auth/login", json={"email": "employee@timemark.in", "password": "Employee@123"}).json()["access_token"]
h = {"Authorization": f"Bearer {t}"}
out = {}
for off in range(90, 200, 2):
    d = date.today() + timedelta(days=off)
    if d.weekday() >= 5:
        continue
    r = requests.post(f"{API}/leaves", headers=h, json={"leave_type": "sick", "from_date": d.isoformat(), "to_date": d.isoformat(), "reason": "TEST_ui_cancel"})
    if r.status_code == 200:
        out["leave"] = r.json()["id"]
        break
r = requests.post(f"{API}/claims", headers=h, json={"category": "Travel", "amount": 77, "date": date.today().isoformat(), "description": "TEST_ui_claim"})
out["claim"] = r.json().get("id")
for back in range(1, 40):
    d = date.today() - timedelta(days=back)
    if d.weekday() >= 5:
        continue
    r = requests.post(f"{API}/attendance/regularize", headers=h, json={"date": d.isoformat(), "kind": "missed_punch", "punch_in": "09:00", "punch_out": "18:00", "reason": "TEST_ui_reg"})
    if r.status_code == 200:
        out["regularization"] = r.json()["id"]
        break
print(out)
