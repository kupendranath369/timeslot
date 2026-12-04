# Cleans pending items created by TEST_ UI fixture user (rejects them as manager) and deactivates that user. Usage: python cleanup_ui_fixtures.py <email> <user_id>
import os, sys, requests
API = os.environ["EXPO_BACKEND_URL"].rstrip("/") + "/api"
email, uid = sys.argv[1], sys.argv[2]
lg = lambda e, p: requests.post(f"{API}/auth/login", json={"email": e, "password": p}).json()["access_token"]
mg, hr = {"Authorization": f"Bearer {lg('manager@timemark.in', 'Manager@123')}"}, {"Authorization": f"Bearer {lg('hr@timemark.in', 'HrAdmin@123')}"}
ap = requests.get(f"{API}/approvals", headers=mg).json()
for key, kind in [("leaves", "leave"), ("regularizations", "regularization"), ("claims", "claim")]:
    for it in ap[key]:
        if it["user_id"] == uid:
            r = requests.post(f"{API}/approvals/{kind}/{it['id']}", headers=mg, json={"action": "reject", "comment": "TEST_cleanup"})
            print(kind, it["id"], r.status_code)
print("deactivate", requests.patch(f"{API}/admin/employees/{uid}", headers=hr, json={"active": False}).status_code)
