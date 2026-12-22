"""
Clock-In Encrypted Incremental Change-Journal Exporter & Replayer (Stage 4C.3A / 4C.3B / Final Cutover).

Enables post-backup recovery of attendance creations, checkouts, corrections, audit logs,
and explicit deletion instructions WITHOUT requiring the original database to remain
accessible.

Persistent Independent Checkpointing:
- Tracks the last successfully uploaded & verified journal in `_checkpoint.json`, stored
  independently in the dedicated backup store (`BACKUP_S3_BUCKET` under `journals/_checkpoint.json`
  when `--upload-r2` is set, or `<output_dir>/_checkpoint.json` locally) — NEVER in the primary DB.
- Failed exports, failed checksum verifications, or interrupted uploads NEVER advance the checkpoint.
- Subsequent successful runs automatically span from `last_verified_until - overlap_minutes` through
  `until_iso`, recovering 1, 3, or N consecutive missed hourly executions seamlessly.
- Missing or corrupt checkpoints trigger a safe 24-hour fallback lookback (`--fallback-hours 24`)
  spanning back to the last daily full backup, plus a Resend failure/warning alert.

Usage (Render Hourly Cron Job `15 * * * *` UTC):
    python scripts/export_incremental_journal.py --export --upload-r2 --retention-days 7

Local / Staging Usage:
    python scripts/export_incremental_journal.py --export --db-name Clock-In-Demo --output-dir /tmp/journals
    python scripts/export_incremental_journal.py --replay --journal-file /tmp/journals/clockin_journal_xxx.enc --target-db ClockIn_Recovery
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import sys
import tempfile
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Optional

from bson import json_util
from cryptography.fernet import Fernet
from pymongo import MongoClient

SCRIPTS_DIR = Path(__file__).resolve().parent
BACKEND_DIR = SCRIPTS_DIR.parent
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

CHECKPOINT_FILENAME = "_checkpoint.json"


def _sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _get_fernet() -> Fernet:
    key = (os.environ.get("BACKUP_ENCRYPTION_KEY") or "").strip()
    if not key:
        raise RuntimeError("BACKUP_ENCRYPTION_KEY must be set for encrypted journal export/replay")
    return Fernet(key.encode("utf-8"))


def _canonical_checkpoint_hash(body: dict[str, Any]) -> str:
    clean = {k: v for k, v in body.items() if k != "checkpoint_sha256"}
    return _sha256(json.dumps(clean, sort_keys=True, separators=(",", ":")).encode("utf-8"))


def build_checkpoint_payload(until_iso: str, journal_filename: str, enc_sha256: str) -> dict[str, Any]:
    body = {
        "schema_version": 1,
        "last_verified_until": until_iso,
        "last_journal_filename": journal_filename,
        "last_enc_sha256": enc_sha256,
        "updated_at": datetime.now(timezone.utc).isoformat(),
    }
    body["checkpoint_sha256"] = _canonical_checkpoint_hash(body)
    return body


def parse_and_validate_checkpoint(raw_bytes: bytes) -> dict[str, Any]:
    data = json.loads(raw_bytes.decode("utf-8"))
    if not isinstance(data, dict):
        raise ValueError("Checkpoint root is not a JSON object")
    expected = data.get("checkpoint_sha256")
    actual = _canonical_checkpoint_hash(data)
    if not expected or expected != actual:
        raise ValueError("Checkpoint integrity checksum mismatch")
    ts = data.get("last_verified_until")
    if not isinstance(ts, str) or not ts.strip():
        raise ValueError("Checkpoint missing last_verified_until")
    # Validate ISO timestamp parseability
    datetime.fromisoformat(ts.replace("Z", "+00:00"))
    return data


class LocalCheckpointStore:
    def __init__(self, checkpoint_path: Path) -> None:
        self.path = checkpoint_path

    def load(self) -> tuple[Optional[dict[str, Any]], str]:
        if not self.path.exists():
            return None, "missing"
        try:
            return parse_and_validate_checkpoint(self.path.read_bytes()), "ok"
        except Exception as exc:
            return None, f"corrupt:{type(exc).__name__}"

    def save(self, payload: dict[str, Any]) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp_path = self.path.with_suffix(".json.tmp")
        tmp_path.write_text(json.dumps(payload, indent=2), encoding="utf-8")
        tmp_path.replace(self.path)


class R2CheckpointStore:
    def __init__(self, r2_client: Any, prefix: str) -> None:
        self.r2 = r2_client
        self.key = f"{prefix.strip('/')}/{CHECKPOINT_FILENAME}"

    def load(self) -> tuple[Optional[dict[str, Any]], str]:
        try:
            obj = self.r2.client.get_object(Bucket=self.r2.bucket, Key=self.key)
            raw = obj["Body"].read()
        except Exception as exc:
            code = getattr(exc, "response", {}).get("Error", {}).get("Code", "")
            if code in ("NoSuchKey", "404") or "NoSuchKey" in str(exc):
                return None, "missing"
            return None, f"read_error:{type(exc).__name__}"
        try:
            return parse_and_validate_checkpoint(raw), "ok"
        except Exception as exc:
            return None, f"corrupt:{type(exc).__name__}"

    def save(self, payload: dict[str, Any]) -> None:
        raw = json.dumps(payload, indent=2).encode("utf-8")
        with tempfile.NamedTemporaryFile(delete=False, suffix=".json") as tf:
            tf.write(raw)
            tmp_p = Path(tf.name)
        try:
            self.r2.upload_and_verify(tmp_p, self.key, "application/json")
        finally:
            tmp_p.unlink(missing_ok=True)


def verify_journal_file(journal_path: Path, manifest_path: Optional[Path] = None) -> dict[str, Any]:
    """Verify encrypted journal SHA-256, Fernet decryption, and plaintext SHA-256."""
    enc_bytes = journal_path.read_bytes()
    actual_enc_sha = _sha256(enc_bytes)
    manifest = None
    if manifest_path and manifest_path.exists():
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        if manifest.get("enc_sha256") != actual_enc_sha:
            raise RuntimeError("Encrypted journal SHA-256 mismatch")

    raw_json = _get_fernet().decrypt(enc_bytes)
    actual_plain_sha = _sha256(raw_json)
    if manifest and manifest.get("plain_sha256") != actual_plain_sha:
        raise RuntimeError("Decrypted journal plaintext SHA-256 mismatch")

    payload = json_util.loads(raw_json.decode("utf-8"))
    if not isinstance(payload, dict) or "upserts" not in payload:
        raise RuntimeError("Invalid journal payload structure")
    return {"enc_sha256": actual_enc_sha, "plain_sha256": actual_plain_sha, "payload": payload}


def _parse_ts(val: Any) -> Optional[datetime]:
    if not isinstance(val, str) or not val.strip():
        return None
    try:
        dt = datetime.fromisoformat(val.replace("Z", "+00:00"))
        return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)
    except Exception:
        return None


def _doc_effective_timestamp(doc: dict[str, Any]) -> Optional[datetime]:
    """Return the newest modification/activity timestamp present on an attendance or regularization document."""
    candidates: list[datetime] = []
    for field in (
        "updated_at",
        "reviewed_at",
        "approved_at",
        "rejected_at",
        "cancelled_at",
        "regularized_at",
        "closed_at",
        "missed_checkout_flagged_at",
        "last_punch_at",
        "punch_out",
        "punch_in",
        "created_at",
    ):
        dt = _parse_ts(doc.get(field))
        if dt is not None:
            candidates.append(dt)
    return max(candidates) if candidates else None


def verify_remote_journal_content(
    r2_client: Any,
    remote_journal_key: str,
    expected_enc_sha256: str,
    expected_plain_sha256: str,
) -> dict[str, Any]:
    """
    Download the uploaded encrypted journal back from R2 and verify actual content integrity:
    1. Ciphertext SHA-256 matches `expected_enc_sha256` (catches same-size bit corruption).
    2. Fernet decryption succeeds.
    3. Plaintext SHA-256 matches `expected_plain_sha256` and payload parses as valid BSON JSON.
    """
    remote_bytes = r2_client.get_bytes(remote_journal_key)
    actual_enc_sha = _sha256(remote_bytes)
    if actual_enc_sha != expected_enc_sha256:
        raise RuntimeError(
            f"Remote journal content SHA-256 mismatch for {remote_journal_key} "
            f"(expected={expected_enc_sha256[:12]}..., actual={actual_enc_sha[:12]}...)"
        )
    plain_bytes = _get_fernet().decrypt(remote_bytes)
    actual_plain_sha = _sha256(plain_bytes)
    if actual_plain_sha != expected_plain_sha256:
        raise RuntimeError(f"Remote journal plaintext SHA-256 mismatch for {remote_journal_key}")
    payload = json_util.loads(plain_bytes.decode("utf-8"))
    if not isinstance(payload, dict) or "upserts" not in payload:
        raise RuntimeError(f"Remote journal payload invalid for {remote_journal_key}")
    return {"remote_content_verified": True, "remote_enc_sha256": actual_enc_sha, "remote_bytes": len(remote_bytes)}


def validate_journal_chain(
    manifests: list[dict[str, Any]],
    *,
    daily_backup_at: Optional[str] = None,
) -> dict[str, Any]:
    """
    Validate continuity across a sequence of incremental journal manifests (and optionally
    across the preceding daily full backup boundary `daily_backup_at`).
    - Detects any unbridged gap where `next.since > prev.until` or `first.since > daily_backup_at`.
    - Tracks overlapping/duplicated windows cleanly (safe under idempotent replay).
    - Flags outages exceeding 24 hours (`exceeds_24h_gap`).
    """
    parsed_items: list[tuple[datetime, datetime, str]] = []
    for m in manifests:
        s_dt = _parse_ts(m.get("since"))
        u_dt = _parse_ts(m.get("until"))
        if s_dt is not None and u_dt is not None:
            parsed_items.append((s_dt, u_dt, str(m.get("journal_filename") or "unknown")))
    parsed_items.sort(key=lambda x: (x[1], x[0]))

    gaps: list[dict[str, Any]] = []
    overlapping_windows = 0

    if daily_backup_at and parsed_items:
        daily_dt = _parse_ts(daily_backup_at)
        first_since, _, first_name = parsed_items[0]
        if daily_dt is not None and first_since > daily_dt:
            gap_sec = int((first_since - daily_dt).total_seconds())
            gaps.append({
                "after_journal": "daily_backup",
                "before_journal": first_name,
                "gap_start": daily_dt.isoformat(),
                "gap_end": first_since.isoformat(),
                "gap_seconds": gap_sec,
                "exceeds_24h_gap": gap_sec > 86400,
            })

    for idx in range(1, len(parsed_items)):
        _, prev_until, prev_name = parsed_items[idx - 1]
        cur_since, _, cur_name = parsed_items[idx]
        if cur_since > prev_until:
            gap_seconds = int((cur_since - prev_until).total_seconds())
            gaps.append({
                "after_journal": prev_name,
                "before_journal": cur_name,
                "gap_start": prev_until.isoformat(),
                "gap_end": cur_since.isoformat(),
                "gap_seconds": gap_seconds,
                "exceeds_24h_gap": gap_seconds > 86400,
            })
        elif cur_since < prev_until:
            overlapping_windows += 1

    return {
        "valid": len(gaps) == 0,
        "journals_checked": len(parsed_items),
        "overlapping_windows": overlapping_windows,
        "missing_journal_gaps": gaps,
        "exceeds_24h_gap": any(g.get("exceeds_24h_gap") for g in gaps),
    }


def export_journal(
    mongo_url: str,
    db_name: str,
    since_iso: str,
    output_dir: Path,
    *,
    until_iso: Optional[str] = None,
) -> dict[str, Any]:
    output_dir.mkdir(parents=True, exist_ok=True)
    effective_until = until_iso or datetime.now(timezone.utc).isoformat()
    client = MongoClient(mongo_url)
    mdb = client[db_name]

    def _window(field: str) -> dict[str, Any]:
        return {field: {"$gt": since_iso, "$lte": effective_until}}

    attendance_docs = list(
        mdb.attendance.find(
            {
                "$or": [
                    _window("last_punch_at"),
                    _window("punch_in"),
                    _window("punch_out"),
                    _window("updated_at"),
                    _window("regularized_at"),
                    _window("missed_checkout_flagged_at"),
                    _window("closed_at"),
                ]
            },
            {"_id": 0},
        )
    )
    regularization_docs = list(
        mdb.regularizations.find(
            {
                "$or": [
                    _window("created_at"),
                    _window("updated_at"),
                    _window("reviewed_at"),
                    _window("approved_at"),
                    _window("rejected_at"),
                    _window("cancelled_at"),
                ]
            },
            {"_id": 0},
        )
    )
    audit_docs = list(mdb.audit_logs.find(_window("created_at"), {"_id": 0}))
    punch_req_docs = list(mdb.punch_requests.find(_window("created_at"), {"_id": 0}))
    raw_tombstones = list(mdb.deletion_tombstones.find(_window("deleted_at"), {"_id": 0}))
    # Reconcile crash-interrupted `pending` deletion intents against live collections:
    # - `aborted` intents are NEVER exported (e.g. concurrent real check-in preserved the row).
    # - `committed` (or legacy stateless) tombstones are exported.
    # - `pending` intents are exported ONLY if the target record is actually absent (crash after delete).
    deletion_docs: list[dict[str, Any]] = []
    for tomb in raw_tombstones:
        t_state = tomb.get("state")
        if t_state == "aborted":
            continue
        if t_state == "pending":
            cname = tomb.get("collection")
            eid = tomb.get("entity_id")
            if cname and eid:
                q = {"id": eid, "org_id": tomb["org_id"]} if tomb.get("org_id") else {"id": eid}
                if mdb[cname].find_one(q, {"_id": 1}) is not None:
                    # Crash occurred BEFORE deletion; live record still exists -> do not export deletion
                    continue
        deletion_docs.append(tomb)
    client.close()

    payload = {
        "schema_version": 2,
        "exported_at": effective_until,
        "since": since_iso,
        "until": effective_until,
        "upserts": {
            "attendance": attendance_docs,
            "regularizations": regularization_docs,
            "audit_logs": audit_docs,
            "punch_requests": punch_req_docs,
        },
        "deletions": deletion_docs,
    }
    raw_json = json_util.dumps(payload).encode("utf-8")
    enc_bytes = _get_fernet().encrypt(raw_json)

    ts = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ_%f")
    journal_path = output_dir / f"clockin_journal_{ts}.enc"
    manifest_path = output_dir / f"clockin_journal_{ts}.manifest.json"
    journal_path.write_bytes(enc_bytes)

    manifest = {
        "journal_filename": journal_path.name,
        "exported_at": effective_until,
        "since": since_iso,
        "until": effective_until,
        "enc_sha256": _sha256(enc_bytes),
        "plain_sha256": _sha256(raw_json),
        "counts": {
            "attendance": len(attendance_docs),
            "regularizations": len(regularization_docs),
            "audit_logs": len(audit_docs),
            "punch_requests": len(punch_req_docs),
            "deletions": len(deletion_docs),
        },
    }
    manifest_path.write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    return {"journal_path": str(journal_path), "manifest_path": str(manifest_path), **manifest}


def run_checkpointed_export(
    *,
    mongo_url: str,
    db_name: str,
    output_dir: Path,
    checkpoint_store: Any,
    upload_fn: Any = None,
    explicit_since: Optional[str] = None,
    until_iso: Optional[str] = None,
    fallback_hours: int = 24,
    overlap_minutes: int = 5,
    alert_fn: Any = None,
) -> dict[str, Any]:
    """
    Execute an end-to-end checkpointed incremental export:
    1. Load & validate independent checkpoint (safe 24h fallback + alert if missing/corrupt).
    2. Export encrypted journal for (since_iso, until_iso].
    3. Verify encrypted journal SHA-256 & Fernet decryption locally.
    4. Upload & verify remotely via `upload_fn` (when provided).
    5. Advance checkpoint ONLY after local verification AND remote upload/verification succeed.
    """
    now_dt = datetime.fromisoformat(until_iso.replace("Z", "+00:00")) if until_iso else datetime.now(timezone.utc)
    effective_until = now_dt.isoformat()

    cp_status = "explicit_since"
    fallback_triggered = False
    if explicit_since:
        since_iso = explicit_since
    else:
        cp_data, cp_status = checkpoint_store.load()
        if cp_data is not None:
            prev_dt = datetime.fromisoformat(cp_data["last_verified_until"].replace("Z", "+00:00"))
            since_iso = (prev_dt - timedelta(minutes=max(0, overlap_minutes))).isoformat()
        else:
            fallback_triggered = True
            since_iso = (now_dt - timedelta(hours=max(1, fallback_hours))).isoformat()
            if alert_fn is not None:
                alert_fn(
                    "[Clock-In] Incremental Journal Checkpoint Missing/Corrupt — Safe Fallback Activated",
                    f"Checkpoint status={cp_status}. Exporting safe {fallback_hours}h lookback from {since_iso} to {effective_until}.",
                )

    res = export_journal(mongo_url, db_name, since_iso, output_dir, until_iso=effective_until)
    jp = Path(res["journal_path"])
    mp = Path(res["manifest_path"])

    # Mandatory local checksum + decrypt verification BEFORE upload or checkpoint advancement
    verified = verify_journal_file(jp, mp)

    if upload_fn is not None:
        upload_meta = upload_fn(jp, mp)
        if isinstance(upload_meta, dict):
            res.update(upload_meta)

    # Advance independent checkpoint ONLY after full verification & upload succeeded
    cp_payload = build_checkpoint_payload(effective_until, jp.name, verified["enc_sha256"])
    checkpoint_store.save(cp_payload)

    res["checkpoint_status_before"] = cp_status
    res["fallback_triggered"] = fallback_triggered
    res["checkpoint_advanced_to"] = effective_until
    res["verified_locally"] = True
    return res


def replay_journal(mongo_url: str, target_db: str, journal_path: Path, manifest_path: Path | None = None) -> dict[str, Any]:
    primary_db = (os.environ.get("DB_NAME") or "").strip()
    if primary_db and target_db == primary_db:
        raise RuntimeError(f"Refusing to replay journal onto primary DB '{target_db}' without explicit isolation")

    verified = verify_journal_file(journal_path, manifest_path)
    payload = verified["payload"]

    client = MongoClient(mongo_url)
    mdb = client[target_db]
    applied = {
        "attendance_upserted": 0,
        "attendance_skipped_stale": 0,
        "regularizations_upserted": 0,
        "regularizations_skipped_stale": 0,
        "audit_logs_upserted": 0,
        "punch_requests_upserted": 0,
        "deletions_applied": 0,
        "deletions_skipped_recreated": 0,
    }

    def _id_filter(doc_id: str, org_id: Optional[str]) -> dict[str, Any]:
        return {"id": doc_id, "org_id": org_id} if org_id else {"id": doc_id}

    def _latest_tombstone_dt(coll_name: str, entity_id: str, org_id: Optional[str]) -> Optional[datetime]:
        q: dict[str, Any] = {"collection": coll_name, "entity_id": entity_id}
        if org_id:
            q["org_id"] = org_id
        tomb_dts: list[datetime] = []
        for t in mdb.deletion_tombstones.find(q, {"_id": 0, "deleted_at": 1}):
            dt = _parse_ts(t.get("deleted_at"))
            if dt is not None:
                tomb_dts.append(dt)
        for t in payload.get("deletions", []):
            if t.get("collection") == coll_name and t.get("entity_id") == entity_id:
                if not org_id or not t.get("org_id") or t.get("org_id") == org_id:
                    dt = _parse_ts(t.get("deleted_at"))
                    if dt is not None:
                        tomb_dts.append(dt)
        return max(tomb_dts) if tomb_dts else None

    def _doc_richness_score(doc: dict[str, Any]) -> tuple[int, str]:
        """Deterministic tie-breaker when two versions share the exact same modification timestamp."""
        score = 0
        if doc.get("regularized") is True:
            score += 4
        if doc.get("punch_out"):
            score += 2
        if doc.get("status") in ("approved", "rejected", "cancelled", "present"):
            score += 1
        score += len([v for v in doc.values() if v is not None])
        return (score, _sha256(json.dumps(doc, sort_keys=True, default=str).encode("utf-8")))

    def _safe_upsert(coll_name: str, doc: dict[str, Any], up_key: str, skip_key: str) -> None:
        doc_id = doc.get("id")
        if not doc_id:
            return
        org_id = doc.get("org_id")
        doc_ts = _doc_effective_timestamp(doc)
        # Prevent resurrecting a record deleted at or after this document's timestamp
        tomb_ts = _latest_tombstone_dt(coll_name, doc_id, org_id)
        if tomb_ts is not None and (doc_ts is None or tomb_ts >= doc_ts):
            applied[skip_key] += 1
            return
        # Prevent older journal records from overwriting newer recovered data (out-of-order replay safety)
        q = _id_filter(doc_id, org_id)
        existing = mdb[coll_name].find_one(q, {"_id": 0})
        if existing is not None:
            existing_ts = _doc_effective_timestamp(existing)
            if existing_ts is not None and doc_ts is not None:
                if existing_ts > doc_ts:
                    applied[skip_key] += 1
                    return
                if existing_ts == doc_ts and _doc_richness_score(existing) >= _doc_richness_score(doc):
                    applied[skip_key] += 1
                    return
        mdb[coll_name].replace_one(q, doc, upsert=True)
        applied[up_key] += 1

    # 1. Persist deletion tombstones first (idempotent) so out-of-order upserts cannot resurrect deleted rows
    for tomb in payload.get("deletions", []):
        tomb_id = tomb.get("id")
        if tomb_id:
            mdb.deletion_tombstones.update_one({"id": tomb_id}, {"$setOnInsert": tomb}, upsert=True)

    # 2. Replay attendance & regularizations with timestamp-ordered & tombstone-aware protection
    for doc in payload.get("upserts", {}).get("attendance", []):
        _safe_upsert("attendance", doc, "attendance_upserted", "attendance_skipped_stale")

    for doc in payload.get("upserts", {}).get("regularizations", []):
        _safe_upsert("regularizations", doc, "regularizations_upserted", "regularizations_skipped_stale")

    for doc in payload.get("upserts", {}).get("audit_logs", []):
        if doc.get("id"):
            mdb.audit_logs.update_one({"id": doc["id"]}, {"$setOnInsert": doc}, upsert=True)
            applied["audit_logs_upserted"] += 1

    for doc in payload.get("upserts", {}).get("punch_requests", []):
        if doc.get("org_id") and doc.get("request_id"):
            mdb.punch_requests.update_one(
                {"org_id": doc["org_id"], "request_id": doc["request_id"]},
                {"$set": doc},
                upsert=True,
            )
            applied["punch_requests_upserted"] += 1

    # 3. Apply deletion tombstones while protecting newer recreated records (org-scoped when org_id present)
    for tomb in payload.get("deletions", []):
        coll_name = tomb.get("collection")
        entity_id = tomb.get("entity_id")
        org_id = tomb.get("org_id")
        if coll_name in ("attendance", "regularizations", "files", "employee_documents", "leaves") and entity_id:
            q = _id_filter(entity_id, org_id)
            tomb_ts = _parse_ts(tomb.get("deleted_at"))
            existing = mdb[coll_name].find_one(q, {"_id": 0})
            if existing is not None and tomb_ts is not None:
                existing_ts = _doc_effective_timestamp(existing)
                if existing_ts is not None and existing_ts > tomb_ts:
                    applied["deletions_skipped_recreated"] += 1
                    continue
            res = mdb[coll_name].delete_one(q)
            applied["deletions_applied"] += res.deleted_count

    client.close()
    return {"target_db": target_db, "since": payload.get("since"), "until": payload.get("until"), "applied": applied}


def replay_journal_chain(
    mongo_url: str,
    target_db: str,
    journal_pairs: list[tuple[Path, Optional[Path]]],
    *,
    daily_backup_at: Optional[str] = None,
    strict_continuity: bool = True,
) -> dict[str, Any]:
    """
    Validate continuity across a chain of journals before replaying them into an isolated target DB.
    Refuses to silently report successful recovery when journal gaps exist (`strict_continuity=True`).
    """
    manifests: list[dict[str, Any]] = []
    for jp, mp in journal_pairs:
        if mp and mp.exists():
            manifests.append(json.loads(mp.read_text(encoding="utf-8")))
        else:
            v = verify_journal_file(jp, None)
            p = v["payload"]
            manifests.append({"journal_filename": jp.name, "since": p.get("since"), "until": p.get("until")})

    chain_status = validate_journal_chain(manifests, daily_backup_at=daily_backup_at)
    if strict_continuity and not chain_status["valid"]:
        raise RuntimeError(
            f"Journal continuity check failed: {len(chain_status['missing_journal_gaps'])} gap(s) detected"
        )

    replayed: list[dict[str, Any]] = []
    for jp, mp in journal_pairs:
        replayed.append(replay_journal(mongo_url, target_db, jp, mp))
    return {
        "recovery_verified": chain_status["valid"],
        "continuity": chain_status,
        "journals_replayed": len(replayed),
        "details": replayed,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="Clock-In checkpointed encrypted incremental change-journal export/replay.")
    parser.add_argument("--export", action="store_true")
    parser.add_argument("--replay", action="store_true")
    parser.add_argument("--mongo-url", default=os.environ.get("BACKUP_MONGO_URL") or os.environ.get("MONGO_URL"))
    parser.add_argument("--db-name", default=os.environ.get("DB_NAME"))
    parser.add_argument("--since", default=None, help="Optional explicit ISO-8601 UTC lower bound (overrides checkpoint)")
    parser.add_argument("--fallback-hours", type=int, default=24, help="Safe lookback hours when checkpoint is missing or corrupt (default 24h)")
    parser.add_argument("--overlap-minutes", type=int, default=5, help="Idempotent overlap buffer before last checkpoint (default 5m)")
    parser.add_argument("--output-dir", default=None)
    parser.add_argument("--upload-r2", action="store_true", help="Upload encrypted journal, manifest, and independent checkpoint to BACKUP_S3_BUCKET")
    parser.add_argument("--r2-prefix", default="journals/", help="Prefix inside BACKUP_S3_BUCKET")
    parser.add_argument("--retention-days", type=int, default=7, help="Retention days for hourly journals in R2 (never prunes _checkpoint.json)")
    parser.add_argument("--journal-file", default=None)
    parser.add_argument("--manifest-file", default=None)
    parser.add_argument("--target-db", default=None)
    args = parser.parse_args()
    import time as _time
    _t0 = _time.perf_counter()

    try:
        if not args.mongo_url:
            raise SystemExit("BACKUP_MONGO_URL or MONGO_URL is required")

        if args.export:
            if not args.db_name:
                raise SystemExit("--db-name or DB_NAME env var is required for --export")
            out_dir = Path(args.output_dir) if args.output_dir else Path(tempfile.mkdtemp(prefix="clockin_journal_"))
            from backup_db import send_failure_alert

            if args.upload_r2:
                from backup_db import BackupR2Client
                r2 = BackupR2Client()
                prefix = args.r2_prefix.strip("/") + "/"
                cp_store: Any = R2CheckpointStore(r2, prefix)

                def _upload_r2(jp: Path, mp: Path) -> dict[str, Any]:
                    man_data = json.loads(mp.read_text(encoding="utf-8"))
                    remote_jkey = f"{prefix}{jp.name}"
                    r2.upload_and_verify(jp, remote_jkey, "application/octet-stream")
                    r2.upload_and_verify(mp, f"{prefix}{mp.name}", "application/json")
                    # Download-and-verify actual remote ciphertext SHA-256 & Fernet decrypt BEFORE advancing checkpoint
                    rc = verify_remote_journal_content(
                        r2,
                        remote_jkey,
                        man_data["enc_sha256"],
                        man_data["plain_sha256"],
                    )
                    pruned = r2.prune_older_than(f"{prefix}clockin_journal_", args.retention_days)
                    return {
                        "uploaded_to_r2": True,
                        "remote_content_verified": rc["remote_content_verified"],
                        "r2_bucket": r2.bucket,
                        "r2_prefix": prefix,
                        "pruned_old_objects": pruned,
                    }

                upload_fn = _upload_r2
            else:
                cp_store = LocalCheckpointStore(out_dir / CHECKPOINT_FILENAME)
                upload_fn = None

            from utils.backup_monitoring import publish_backup_status_detailed

            res = run_checkpointed_export(
                mongo_url=args.mongo_url,
                db_name=args.db_name,
                output_dir=out_dir,
                checkpoint_store=cp_store,
                upload_fn=upload_fn,
                explicit_since=args.since,
                fallback_hours=args.fallback_hours,
                overlap_minutes=args.overlap_minutes,
                alert_fn=send_failure_alert,
            )
            dur_ms = int((_time.perf_counter() - _t0) * 1000)
            cnts = res.get("counts") or {}
            remote_verified = bool(res.get("remote_content_verified"))
            mon_res = publish_backup_status_detailed(
                "journal",
                success=True,
                duration_ms=dur_ms,
                size_bytes=Path(res["journal_path"]).stat().st_size,
                total_documents=sum(int(v) for v in cnts.values()),
                encrypted=True,
                uploaded_to_r2=bool(res.get("uploaded_to_r2")),
                verified_in_r2=remote_verified,
                retention_days=args.retention_days,
            )
            res["export_succeeded"] = True
            res["remote_content_verified"] = remote_verified
            res["recovery_verified"] = False  # Actual recovery verification requires isolated replay test
            res["monitoring_configured"] = mon_res["monitoring_configured"]
            res["monitoring_status_published"] = mon_res["monitoring_status_published"]
            res["monitoring_error_code"] = mon_res["monitoring_error_code"]
            print(json.dumps(res, indent=2))
            return

        if args.replay:
            if not args.journal_file or not args.target_db:
                raise SystemExit("--journal-file and --target-db are required for --replay")
            mp = Path(args.manifest_file) if args.manifest_file else Path(str(args.journal_file).replace(".enc", ".manifest.json"))
            res = replay_journal(args.mongo_url, args.target_db, Path(args.journal_file), mp if mp.exists() else None)
            print(json.dumps(res, indent=2))
            return

        raise SystemExit("Specify --export or --replay")
    except SystemExit:
        raise
    except Exception as exc:
        if getattr(args, "export", False):
            try:
                from utils.backup_monitoring import publish_backup_status
                publish_backup_status(
                    "journal",
                    success=False,
                    duration_ms=int((_time.perf_counter() - _t0) * 1000),
                    error_code=exc,
                )
            except Exception:
                pass
        try:
            from backup_db import send_failure_alert
            send_failure_alert("[Clock-In] Incremental Journal Export FAILED", f"{type(exc).__name__}: {exc}")
        except Exception:
            pass
        print(f"JOURNAL FAILED: {type(exc).__name__}: {exc}", file=sys.stderr)
        raise SystemExit(1)


if __name__ == "__main__":
    main()
