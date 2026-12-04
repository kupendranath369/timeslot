# Iteration 3 UI fixture: create a TEST_ not-yet-activated employee for /signup UI test
import os
import sys
import uuid

import requests

API = os.environ.get("EXPO_BACKEND_URL").rstrip("/") + "/api"
tok = requests.post(f"{API}/auth/login", json={"email": "hr@timemark.in", "password": "HrAdmin@123"}).json()["access_token"]
H = {"Authorization": f"Bearer {tok}"}
if len(sys.argv) > 1 and sys.argv[1] == "deactivate":
    for eid in sys.argv[2:]:
        print(eid, requests.patch(f"{API}/admin/employees/{eid}", json={"active": False}, headers=H).status_code)
else:
    sfx = uuid.uuid4().hex[:6]
    r = requests.post(f"{API}/admin/employees", json={"name": f"TEST_ Signup {sfx}", "email": f"test_signup_{sfx}@timemark.in"}, headers=H)
    d = r.json()
    print(d["id"], d["employee_code"], d["email"], d["has_password"])
