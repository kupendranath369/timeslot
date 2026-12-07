"""
Clock-In Optional Local Biometric Gateway (Stage 3B — Part G).

Lightweight, stdlib-only Python agent for institutions whose biometric devices
operate strictly on a private LAN without public internet exposure.
Features:
- Outbound HTTPS-only communication to Clock-In API (no inbound firewall ports needed)
- Persistent SQLite offline event queue with deduplication & automatic retry
- Environment-based credential loading (never hardcode device secrets)
- Periodic device heartbeat & batch event synchronization

NOTE: Do not install on customer machines without explicit administrator approval.
"""
from __future__ import annotations

import json
import os
import sqlite3
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

API_BASE = os.environ.get("CLOCKIN_API_URL", "https://api.clockin.example.com/api").rstrip("/")
DEVICE_ID = os.environ.get("CLOCKIN_DEVICE_ID", "")
DEVICE_SECRET = os.environ.get("CLOCKIN_DEVICE_SECRET", "")
QUEUE_DB = Path(os.environ.get("CLOCKIN_QUEUE_DB", "clockin_gateway_queue.db"))
POLL_INTERVAL_SEC = int(os.environ.get("CLOCKIN_POLL_INTERVAL_SEC", "30"))
ALLOW_HTTP_LOCAL = os.environ.get("CLOCKIN_ALLOW_HTTP_LOCAL", "false").lower() == "true"


def _validate_config() -> None:
    if not DEVICE_ID or not DEVICE_SECRET:
        raise RuntimeError("CLOCKIN_DEVICE_ID and CLOCKIN_DEVICE_SECRET must be set via environment variables")
    if not API_BASE.startswith("https://"):
        if not (ALLOW_HTTP_LOCAL and API_BASE.startswith("http://127.0.0.1")):
            raise RuntimeError("CLOCKIN_API_URL must use https:// in production")


def _init_queue(db_path: Path = QUEUE_DB) -> sqlite3.Connection:
    conn = sqlite3.connect(str(db_path))
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS event_queue (
            event_id TEXT PRIMARY KEY,
            payload_json TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'pending',
            attempts INTEGER NOT NULL DEFAULT 0,
            last_error TEXT,
            created_at INTEGER NOT NULL
        )
        """
    )
    conn.commit()
    return conn


def enqueue_event(conn: sqlite3.Connection, event_id: str, payload: dict[str, Any]) -> bool:
    """Persist a device punch event locally with deduplication on event_id."""
    try:
        conn.execute(
            "INSERT INTO event_queue (event_id, payload_json, status, attempts, created_at) VALUES (?, ?, 'pending', 0, ?)",
            (event_id, json.dumps(payload), int(time.time())),
        )
        conn.commit()
        return True
    except sqlite3.IntegrityError:
        return False


def _post_json(path: str, body: dict[str, Any], timeout: int = 15) -> dict[str, Any]:
    url = f"{API_BASE}{path}"
    data = json.dumps(body).encode("utf-8")
    req = urllib.request.Request(
        url,
        data=data,
        method="POST",
        headers={
            "Content-Type": "application/json",
            "X-Device-ID": DEVICE_ID,
            "X-Device-Secret": DEVICE_SECRET,
        },
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8"))


def send_heartbeat() -> dict[str, Any]:
    return _post_json("/biometric/heartbeat", {})


def flush_queue(conn: sqlite3.Connection, batch_size: int = 50) -> dict[str, Any]:
    rows = conn.execute(
        "SELECT event_id, payload_json FROM event_queue WHERE status = 'pending' ORDER BY created_at ASC LIMIT ?",
        (batch_size,),
    ).fetchall()
    if not rows:
        return {"flushed": 0}
    events = [json.loads(r[1]) for r in rows]
    try:
        res = _post_json("/biometric/ingest/batch", {"events": events})
        for detail in res.get("details", []):
            ev_id = detail.get("event_id")
            st = detail.get("status")
            if st in ("synced", "duplicate"):
                conn.execute("UPDATE event_queue SET status = 'synced' WHERE event_id = ?", (ev_id,))
            else:
                conn.execute(
                    "UPDATE event_queue SET attempts = attempts + 1, last_error = ? WHERE event_id = ?",
                    (detail.get("detail") or st, ev_id),
                )
        conn.commit()
        return res
    except urllib.error.URLError as exc:
        for ev_id, _ in rows:
            conn.execute(
                "UPDATE event_queue SET attempts = attempts + 1, last_error = ? WHERE event_id = ?",
                (str(exc), ev_id),
            )
        conn.commit()
        return {"error": str(exc)}


def run_loop() -> None:
    _validate_config()
    conn = _init_queue()
    print(f"[Clock-In Gateway] Started for device={DEVICE_ID} -> {API_BASE}")
    while True:
        try:
            send_heartbeat()
            flush_queue(conn)
        except Exception as exc:
            print(f"[Clock-In Gateway] Sync warning (will retry): {exc}")
        time.sleep(POLL_INTERVAL_SEC)


if __name__ == "__main__":
    run_loop()
