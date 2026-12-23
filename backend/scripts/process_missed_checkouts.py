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
import time
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parent.parent
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))
if str(BACKEND_DIR / "scripts") not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR / "scripts"))

from services.attendance_service import process_missed_checkouts, sweep_pending_attendance_audits  # noqa: E402
from utils.backup_monitoring import (  # noqa: E402
    publish_scheduler_status,
    sanitize_allowlisted_error_code,
)


def _extract_aggregate_counts(missed_res: dict, audit_res: dict) -> tuple[int, int, int]:
    """Extract strictly aggregate counts (no employee IDs or PII) from scheduler results."""
    m = missed_res if isinstance(missed_res, dict) else {}
    a = audit_res if isinstance(audit_res, dict) else {}
    processed = int(
        m.get("processed")
        or m.get("flagged")
        or m.get("evaluated")
        or m.get("count")
        or 0
    )
    failures = int(m.get("failures") or m.get("errors") or 0) + int(a.get("failures") or a.get("errors") or 0)
    audits = int(a.get("recovered") or a.get("swept") or a.get("processed") or 0)
    return max(0, processed), max(0, failures), max(0, audits)


async def _main(
    org_id: str | None,
    dry_run: bool,
    min_audit_age_sec: int,
    skip_audit_sweep: bool,
    batch_size: int = 500,
    interval_minutes: int | None = None,
    max_age_days: int = 3,
    require_activation: bool | None = None,
) -> int:
    t0 = time.perf_counter()
    missed_res = await process_missed_checkouts(
        org_id=org_id,
        dry_run=dry_run,
        actor_id="system_cron_scheduler",
        batch_size=batch_size,
        max_age_days=max_age_days,
        require_activation=require_activation,
    )
    audit_res = (
        {"skipped": True}
        if skip_audit_sweep
        else await sweep_pending_attendance_audits(
            org_id=org_id,
            min_age_seconds=min_audit_age_sec,
            dry_run=dry_run,
            max_age_days=max_age_days,
            require_activation=require_activation,
        )
    )
    dur_ms = int((time.perf_counter() - t0) * 1000)
    processed, failures, audits = _extract_aggregate_counts(missed_res, audit_res)
    mon_res = None
    if not dry_run:
        # Non-fatal persistent monitoring update; never interrupts attendance processing
        try:
            mon_res = publish_scheduler_status(
                success=(failures == 0),
                duration_ms=dur_ms,
                records_processed=processed,
                failures_count=failures,
                audits_recovered=audits,
                error_code="UnhandledError" if failures > 0 else None,
                interval_minutes=interval_minutes,
            )
        except Exception:
            mon_res = {"monitoring_configured": False, "monitoring_status_published": False, "monitoring_error_code": "UnhandledError"}
    print(json.dumps({
        "missed_checkouts": missed_res,
        "pending_audit_sweep": audit_res,
        "duration_ms": dur_ms,
        "monitoring": mon_res,
    }, indent=2))
    return 0


def main() -> None:
    parser = argparse.ArgumentParser(description="Process missed attendance checkouts and sweep pending audit outbox idempotently.")
    parser.add_argument("--org-id", default=None, help="Limit processing to a single organisation ID")
    parser.add_argument("--dry-run", action="store_true", help="Evaluate without mutating database records")
    parser.add_argument("--min-audit-age-sec", type=int, default=30, help="Minimum age in seconds before sweeping a pending audit outbox")
    parser.add_argument("--skip-audit-sweep", action="store_true", help="Skip pending attendance audit outbox recovery")
    parser.add_argument("--batch-size", type=int, default=500, help="Cursor pagination batch size (default 500)")
    parser.add_argument("--interval-minutes", type=int, default=None, choices=[15, 30, 60, 120], help="Configured cron interval in minutes (15, 30, 60, or 120)")
    parser.add_argument("--max-age-days", type=int, default=3, help="Maximum historical lookback in days (default 3)")
    parser.add_argument("--require-activation", action="store_true", default=None, help="Require institution-specific missed_checkout_activated_at timestamp")
    args = parser.parse_args()
    t0 = time.perf_counter()
    try:
        raise SystemExit(asyncio.run(_main(args.org_id, args.dry_run, args.min_audit_age_sec, args.skip_audit_sweep, args.batch_size, args.interval_minutes, args.max_age_days, args.require_activation)))
    except SystemExit:
        raise
    except Exception as exc:
        dur_ms = int((time.perf_counter() - t0) * 1000)
        # Strictly allowlisted error code — NEVER include raw exception messages in alerts, manifests, or logs
        err_code = sanitize_allowlisted_error_code(exc)
        if not args.dry_run:
            try:
                publish_scheduler_status(
                    success=False,
                    duration_ms=dur_ms,
                    records_processed=0,
                    failures_count=1,
                    error_code=err_code,
                )
            except Exception:
                pass
        if not args.dry_run:
            try:
                from backup_db import send_failure_alert
                send_failure_alert(
                    "[Clock-In] Missed-Checkout Scheduler FAILED",
                    f"Error code: {err_code}",
                    alert_type="missed_checkout_scheduler",
                    error_code=err_code,
                )
            except Exception:
                pass
        print(f"SCHEDULER FAILED: {err_code}", file=sys.stderr)
        raise SystemExit(1)


if __name__ == "__main__":
    main()
