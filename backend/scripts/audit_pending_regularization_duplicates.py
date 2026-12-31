"""
Stage 5F.2D.1 — Strictly Read-Only Audit Script for Duplicate Pending Regularizations.

Inspects `db.regularizations` for duplicate `status="pending"` documents sharing the same
`(org_id, user_id, date)` key before creating `reg_pending_org_user_date_unique`.

STRICTLY READ-ONLY:
- Never modifies, updates, or deletes any document.
- Never prints credentials or sensitive PII.
- Usage:
    MONGO_URL="mongodb://..." DB_NAME="clockin_..." python backend/scripts/audit_pending_regularization_duplicates.py
"""

import json
import os
import sys
from pymongo import MongoClient


def audit_pending_regularization_duplicates(db) -> dict:
    pipeline = [
        {"$match": {"status": "pending"}},
        {
            "$group": {
                "_id": {"org_id": "$org_id", "user_id": "$user_id", "date": "$date"},
                "count": {"$sum": 1},
                "doc_ids": {"$push": "$id"},
                "created_ats": {"$push": "$created_at"},
            }
        },
        {"$match": {"count": {"$gt": 1}}},
        {"$sort": {"count": -1, "_id.date": -1}},
    ]
    groups = list(db.regularizations.aggregate(pipeline))
    total_pending = db.regularizations.count_documents({"status": "pending"})
    idxs = db.regularizations.index_information()
    return {
        "database": db.name,
        "total_pending_regularizations": total_pending,
        "duplicate_group_count": len(groups),
        "unique_partial_index_present": "reg_pending_org_user_date_unique" in idxs,
        "safe_to_create_unique_index": len(groups) == 0,
        "duplicate_groups": [
            {
                "org_id": g["_id"].get("org_id"),
                "user_id": g["_id"].get("user_id"),
                "date": g["_id"].get("date"),
                "count": g["count"],
                "doc_ids": g["doc_ids"],
            }
            for g in groups
        ],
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
        report = audit_pending_regularization_duplicates(client[db_name])
        print(json.dumps(report, indent=2))
        return 0 if report["safe_to_create_unique_index"] else 1
    finally:
        client.close()


if __name__ == "__main__":
    raise SystemExit(main())
