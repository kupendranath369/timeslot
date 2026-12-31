"""
Stage 5F.2E.1 — Strictly Read-Only Pre-Rollout Institutional Readiness Audit Script.

Inspects a target Clock-In MongoDB database (NEVER writes, modifies, or deletes any document)
and reports:
  1. Active institutions count & summary (no credentials or personal PII).
  2. Geofencing enabled status per institution.
  3. Valid campus configuration count per institution (geofences + offices with valid coordinates).
  4. Institutions affected by the Stage 5F.2D.2 missing-campus Punch In block rule.
  5. Existing explicit GPS policy overrides per institution.
  6. Duplicate pending regularizations affecting `reg_pending_org_user_date_unique`.

Usage (read-only):
    MONGO_URL="mongodb://..." DB_NAME="clockin_..." python backend/scripts/audit_stage5f_prerollout.py
"""

import json
import os
import sys
from pathlib import Path
from pymongo import MongoClient

BACKEND_DIR = Path(__file__).resolve().parents[1]
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from scripts.audit_pending_regularization_duplicates import audit_pending_regularization_duplicates  # noqa: E402

GPS_KEYS = ("reject_mock_gps", "reject_low_gps_accuracy", "max_gps_accuracy_m", "block_punch_without_campus")


def _is_valid_campus(entry: dict) -> bool:
    if entry.get("fence_type") == "polygon" and len(entry.get("polygon") or []) >= 3:
        return True
    lat, lng = entry.get("lat"), entry.get("lng")
    if isinstance(lat, (int, float)) and isinstance(lng, (int, float)):
        return -90 <= float(lat) <= 90 and -180 <= float(lng) <= 180
    return False


def audit_stage5f_prerollout(db) -> dict:
    orgs = list(
        db.organisations.find(
            {"status": "active", "active": {"$ne": False}},
            {"_id": 0, "id": 1, "joining_code": 1, "attendance_config": 1, "attendance_policy": 1},
        )
    )
    inst_reports = []
    affected_missing_campus = []

    for org in orgs:
        oid = org["id"]
        cfg = org.get("attendance_config") or {}
        pol = org.get("attendance_policy") or {}
        geofence_enabled = bool(cfg.get("geofence", True))
        block_missing = bool(pol.get("block_punch_without_campus", True))

        fences = list(db.geofences.find({"org_id": oid, "active": True}, {"_id": 0, "fence_type": 1, "polygon": 1, "lat": 1, "lng": 1}))
        offices = list(db.offices.find({"org_id": oid}, {"_id": 0, "lat": 1, "lng": 1}))
        valid = [f for f in fences if _is_valid_campus(f)]
        seen = {(round(float(f["lat"]), 5), round(float(f["lng"]), 5)) for f in valid if f.get("lat") is not None and f.get("lng") is not None}
        for o in offices:
            if _is_valid_campus(o):
                k = (round(float(o["lat"]), 5), round(float(o["lng"]), 5))
                if k not in seen:
                    valid.append(o)
                    seen.add(k)

        explicit_overrides = {k: pol[k] for k in GPS_KEYS if k in pol}
        will_block_punch_in = geofence_enabled and block_missing and len(valid) == 0
        row = {
            "org_id": oid,
            "joining_code": org.get("joining_code"),
            "geofence_enabled": geofence_enabled,
            "valid_campus_count": len(valid),
            "affected_by_missing_campus_rule": will_block_punch_in,
            "explicit_gps_overrides": explicit_overrides,
        }
        inst_reports.append(row)
        if will_block_punch_in:
            affected_missing_campus.append(oid)

    reg_audit = audit_pending_regularization_duplicates(db)
    return {
        "database": db.name,
        "active_institution_count": len(orgs),
        "affected_missing_campus_count": len(affected_missing_campus),
        "affected_missing_campus_org_ids": affected_missing_campus,
        "institutions": inst_reports,
        "pending_regularizations_audit": reg_audit,
        "ready_for_rollout_without_manual_action": (
            len(affected_missing_campus) == 0 and reg_audit["safe_to_create_unique_index"]
        ),
    }


def main() -> int:
    mongo_url = os.environ.get("MONGO_URL", "").strip()
    db_name = os.environ.get("DB_NAME", "").strip()
    if not mongo_url or not db_name:
        print("ERROR: Set MONGO_URL and DB_NAME environment variables (read-only audit).", file=sys.stderr)
        return 2
    client = MongoClient(mongo_url, serverSelectionTimeoutMS=5000, connectTimeoutMS=5000)
    try:
        client.admin.command("ping")
        report = audit_stage5f_prerollout(client[db_name])
        print(json.dumps(report, indent=2))
        return 0 if report["ready_for_rollout_without_manual_action"] else 1
    finally:
        client.close()


if __name__ == "__main__":
    raise SystemExit(main())
