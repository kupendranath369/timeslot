"""
Clock-In Stage 4B.2 — Unit Tests for Overnight Break Deduction Accuracy,
Audit Scrubbing, and Performance Cache Invalidation.
"""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parent.parent
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from routers.stage3_institutional import _scrub_audit  # noqa: E402
from services.attendance_service import _compute_metrics, invalidate_org_cache  # noqa: E402


class TestOvernightAndBreakPolicies(unittest.TestCase):
    def test_overnight_8h_never_deducts_unconfigured_break(self):
        # 22:00 IST -> 06:00 IST next day (16:30 UTC -> 00:30 UTC) = exact 8.0 hours
        sessions = [{"in": "2026-12-18T16:30:00+00:00", "out": "2026-12-19T00:30:00+00:00"}]
        pol = {"break_minutes": 60, "break_deduction_enabled": False, "break_paid": True, "overtime_after_hours": 9.0}
        work_h, break_h, ot_h, gross_h, ded_h = _compute_metrics(sessions, pol, {"break_minutes": 30})
        self.assertEqual(gross_h, 8.0)
        self.assertEqual(ded_h, 0.0)
        self.assertEqual(work_h, 8.0)
        self.assertEqual(ot_h, 0.0)

    def test_overnight_8h_deducts_explicit_unpaid_break(self):
        sessions = [{"in": "2026-12-18T16:30:00+00:00", "out": "2026-12-19T00:30:00+00:00"}]
        pol = {
            "break_minutes": 60,
            "break_deduction_enabled": True,
            "break_paid": False,
            "min_hours_for_break_deduction": 6.0,
            "overtime_after_hours": 9.0,
        }
        work_h, _, _, gross_h, ded_h = _compute_metrics(sessions, pol, {"break_minutes": 30})
        self.assertEqual(gross_h, 8.0)
        self.assertEqual(ded_h, 0.5)
        self.assertEqual(work_h, 7.5)

    def test_paid_break_never_deducted_even_when_enabled(self):
        sessions = [{"in": "2026-12-18T16:30:00+00:00", "out": "2026-12-19T00:30:00+00:00"}]
        pol = {"break_minutes": 60, "break_deduction_enabled": True, "break_paid": True}
        work_h, _, _, gross_h, ded_h = _compute_metrics(sessions, pol)
        self.assertEqual(gross_h, 8.0)
        self.assertEqual(ded_h, 0.0)
        self.assertEqual(work_h, 8.0)

    def test_audit_scrubbing_redacts_sensitive_fields(self):
        raw = {
            "action": "employee_updated",
            "after": {"name": "Priya", "password_hash": "$2b$...", "pan": "ABCDE1234F", "bank_details": {"acct": "123"}},
        }
        clean = _scrub_audit(raw)
        self.assertEqual(clean["after"]["name"], "Priya")
        self.assertEqual(clean["after"]["password_hash"], "[REDACTED]")
        self.assertEqual(clean["after"]["pan"], "[REDACTED]")
        self.assertEqual(clean["after"]["bank_details"], "[REDACTED]")

    def test_cache_invalidation_safe(self):
        invalidate_org_cache("org_nonexistent")
        invalidate_org_cache(None)


if __name__ == "__main__":
    unittest.main()
