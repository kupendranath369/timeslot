"""
Clock-In Scheduled Missed Checkout Processor (Stage 4B.1 Step 4).

Idempotent, retry-safe CLI runner for Render Cron Job or local staging validation.
Usage:
    python scripts/process_missed_checkouts.py [--org-id ORG_ID] [--dry-run]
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

from services.attendance_service import process_missed_checkouts  # noqa: E402


async def _main(org_id: str | None, dry_run: bool) -> int:
    result = await process_missed_checkouts(org_id=org_id, dry_run=dry_run, actor_id="system_cron_scheduler")
    print(json.dumps(result, indent=2))
    return 0


def main() -> None:
    parser = argparse.ArgumentParser(description="Process missed attendance checkouts idempotently.")
    parser.add_argument("--org-id", default=None, help="Limit processing to a single organisation ID")
    parser.add_argument("--dry-run", action="store_true", help="Evaluate without mutating database records")
    args = parser.parse_args()
    raise SystemExit(asyncio.run(_main(args.org_id, args.dry_run)))


if __name__ == "__main__":
    main()
