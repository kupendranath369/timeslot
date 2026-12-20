"""
Clock-In Scheduled Missed Checkout Processor & Pending Audit Outbox Sweeper (Stage 4B.1 / 4C.3B).

Idempotent, retry-safe CLI runner for Render Cron Job (every 2 hours: `0 */2 * * *` UTC).
Also sweeps any pending attendance audit outbox entries so crashed-worker audit events
are automatically recovered even if the employee never retries.

Usage:
    python scripts/process_missed_checkouts.py [--org-id ORG_ID] [--dry-run] [--min-audit-age-sec 30]
"""
from __future__ import annotations

import argparse
import asyncio
import json
import sys
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parent.parent
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))
if str(BACKEND_DIR / "scripts") not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR / "scripts"))

from services.attendance_service import process_missed_checkouts, sweep_pending_attendance_audits  # noqa: E402


async def _main(org_id: str | None, dry_run: bool, min_audit_age_sec: int, skip_audit_sweep: bool) -> int:
    missed_res = await process_missed_checkouts(org_id=org_id, dry_run=dry_run, actor_id="system_cron_scheduler")
    audit_res = (
        {"skipped": True}
        if skip_audit_sweep
        else await sweep_pending_attendance_audits(org_id=org_id, min_age_seconds=min_audit_age_sec, dry_run=dry_run)
    )
    print(json.dumps({"missed_checkouts": missed_res, "pending_audit_sweep": audit_res}, indent=2))
    return 0


def main() -> None:
    parser = argparse.ArgumentParser(description="Process missed attendance checkouts and sweep pending audit outbox idempotently.")
    parser.add_argument("--org-id", default=None, help="Limit processing to a single organisation ID")
    parser.add_argument("--dry-run", action="store_true", help="Evaluate without mutating database records")
    parser.add_argument("--min-audit-age-sec", type=int, default=30, help="Minimum age in seconds before sweeping a pending audit outbox")
    parser.add_argument("--skip-audit-sweep", action="store_true", help="Skip pending attendance audit outbox recovery")
    args = parser.parse_args()
    try:
        raise SystemExit(asyncio.run(_main(args.org_id, args.dry_run, args.min_audit_age_sec, args.skip_audit_sweep)))
    except SystemExit:
        raise
    except Exception as exc:
        try:
            from backup_db import send_failure_alert
            send_failure_alert("[Clock-In] Missed-Checkout Scheduler FAILED", f"{type(exc).__name__}: {exc}")
        except Exception:
            pass
        print(f"SCHEDULER FAILED: {type(exc).__name__}: {exc}", file=sys.stderr)
        raise SystemExit(1)


if __name__ == "__main__":
    main()
