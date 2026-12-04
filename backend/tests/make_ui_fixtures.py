# Creates TEST_ employee under manager with a pending leave + claim (for UI approvals testing). Prints ids.
import os, uuid, json, requests
from datetime import date, timedelta
API = os.environ["EXPO_BACKEND_URL"].rstrip("/") + "/api"
lg = lambda e, p: requests.post(f"{API}/auth/login", json={"email": e, "password": p}).json()["access_token"]
hr, mg = lg("hr@timemark.in", "HrAdmin@123"), lg("manager@timemark.in", "Manager@123")
mid = requests.get(f"{API}/auth/me", headers={"Authorization": f"Bearer {mg}"}).json()["id"]
email = f"test_ui_{uuid.uuid4().hex[:6]}@timemark.in"
u = requests.post(f"{API}/admin/employees", headers={"Authorization": f"Bearer {hr}"}, json={"name": "TEST_UI Person", "email": email, "manager_id": mid}).json()
t = {"Authorization": f"Bearer {lg(email, 'Welcome@123')}"}
f = date.today() + timedelta(days=50)
while f.weekday() >= 5:
    f += timedelta(days=1)
lv = requests.post(f"{API}/leaves", headers=t, json={"leave_type": "sick", "from_date": f.isoformat(), "to_date": f.isoformat(), "reason": "TEST_ui leave"}).json()
cl = requests.post(f"{API}/claims", headers=t, json={"category": "Travel", "amount": 1234, "date": date.today().isoformat(), "description": "TEST_ui claim"}).json()
print(json.dumps({"user_id": u["id"], "email": email, "leave_id": lv["id"], "claim_id": cl["id"]}))
