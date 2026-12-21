"""
Clock-In Stage 4B.1 — Unit & Regression Tests for Core Attendance Reliability
and Security Corrections.
"""
from __future__ import annotations

import asyncio
import sys
import unittest
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

from fastapi import HTTPException

BACKEND_DIR = Path(__file__).resolve().parent.parent
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from core import IST, require_roles, validate_new_password  # noqa: E402
from services.attendance_service import (  # noqa: E402
    _is_open_record_stale,
    compute_shift_window_tz,
    count_working_days,
    get_org_tz,
    is_weekly_off_date,
)


class TestWorkingDayAndSaturdayRules(unittest.TestCase):
    def test_default_sat_sun_off(self):
        # Dec 2026: 5=1st Sat, 12=2nd Sat, 19=3rd Sat, 26=4th Sat, 6=Sun, 7=Mon
        self.assertTrue(is_weekly_off_date(date(2026, 12, 5)))
        self.assertTrue(is_weekly_off_date(date(2026, 12, 6)))
        self.assertFalse(is_weekly_off_date(date(2026, 12, 7)))

    def test_alternate_even_saturdays_off(self):
        pol = {"working_days": ["mon", "tue", "wed", "thu", "fri", "sat"], "saturday_rule": "alternate_even_off"}
        # 1st Sat (5th) working, 2nd Sat (12th) off, 3rd Sat (19th) working, 4th Sat (26th) off
        self.assertFalse(is_weekly_off_date(date(2026, 12, 5), pol))
        self.assertTrue(is_weekly_off_date(date(2026, 12, 12), pol))
        self.assertFalse(is_weekly_off_date(date(2026, 12, 19), pol))
        self.assertTrue(is_weekly_off_date(date(2026, 12, 26), pol))
        # Jan 2027: 30th is 5th Saturday -> working
        self.assertFalse(is_weekly_off_date(date(2027, 1, 30), pol))
        # Sunday still off
        self.assertTrue(is_weekly_off_date(date(2026, 12, 6), pol))

    def test_alternate_odd_saturdays_off(self):
        pol = {"working_days": ["mon", "tue", "wed", "thu", "fri", "sat"], "saturday_rule": "alternate_odd_off"}
        self.assertTrue(is_weekly_off_date(date(2026, 12, 5), pol))
        self.assertFalse(is_weekly_off_date(date(2026, 12, 12), pol))
        self.assertTrue(is_weekly_off_date(date(2026, 12, 19), pol))
        self.assertFalse(is_weekly_off_date(date(2026, 12, 26), pol))

    def test_custom_working_saturdays_and_friday_holiday(self):
        # e.g., Friday weekly off + only 1st & 3rd Saturday working
        pol = {
            "working_days": ["mon", "tue", "wed", "thu", "sat", "sun"],
            "weekly_holidays": ["fri"],
            "saturday_rule": "custom",
            "working_saturdays": [1, 3],
        }
        self.assertTrue(is_weekly_off_date(date(2026, 12, 4), pol))   # Friday off
        self.assertFalse(is_weekly_off_date(date(2026, 12, 6), pol))  # Sunday working
        self.assertFalse(is_weekly_off_date(date(2026, 12, 5), pol))  # 1st Sat working
        self.assertTrue(is_weekly_off_date(date(2026, 12, 12), pol))  # 2nd Sat off
        self.assertFalse(is_weekly_off_date(date(2026, 12, 19), pol)) # 3rd Sat working

    def test_count_working_days_with_holiday(self):
        pol = {"working_days": ["mon", "tue", "wed", "thu", "fri", "sat"], "saturday_rule": "alternate_even_off"}
        hols = {"2026-12-08": "Campus Founder Day"}
        # Mon 7..Sat 12 Dec: Mon(1), Tue(hol), Wed(2), Thu(3), Fri(4), 2nd Sat(off) => 4 days
        self.assertEqual(count_working_days(date(2026, 12, 7), date(2026, 12, 12), pol, hols), 4.0)


class TestOvernightAndStaleProtection(unittest.TestCase):
    def test_overnight_shift_business_date_and_staleness(self):
        tz = get_org_tz("Asia/Kolkata")
        night_shift = {"shift_start": "22:00", "shift_end": "06:00"}
        # Punch in at 22:15 IST on Dec 18
        pin_local = datetime(2026, 12, 18, 22, 15, tzinfo=tz)
        win_in = compute_shift_window_tz(pin_local, night_shift)
        self.assertTrue(win_in["is_overnight"])
        self.assertEqual(win_in["business_date"], "2026-12-18")

        # Punch out at 06:05 IST on Dec 19 -> belongs to business_date 2026-12-18
        pout_local = datetime(2026, 12, 19, 6, 5, tzinfo=tz)
        win_out = compute_shift_window_tz(pout_local, night_shift)
        self.assertEqual(win_out["business_date"], "2026-12-18")

        # Record is NOT stale at 06:05 IST (only 5m past shift end)
        rec = {"punch_in": pin_local.astimezone(timezone.utc).isoformat(), "shift_snapshot": night_shift}
        self.assertFalse(_is_open_record_stale(rec, pout_local.astimezone(timezone.utc), tz))

        # Record IS stale at 13:00 IST (7h past shift end > 6h buffer)
        stale_now = datetime(2026, 12, 19, 13, 0, tzinfo=tz).astimezone(timezone.utc)
        self.assertTrue(_is_open_record_stale(rec, stale_now, tz))


class TestSecurityAndActiveRoleRBAC(unittest.TestCase):
    def test_password_policy_standardisation(self):
        with self.assertRaises(HTTPException):
            validate_new_password("Short1!")
        with self.assertRaises(HTTPException):
            validate_new_password("alllowercase1234")
        with self.assertRaises(HTTPException):
            validate_new_password("NoDigitsHereAtAll")
        # Valid 12+ char strong password passes
        validate_new_password("StrongCampus2026!")

    def test_require_roles_enforces_active_role_not_assigned_superset(self):
        dep = require_roles("hr_admin", "org_admin")
        # HR admin currently switched to active role "employee" -> MUST get 403
        switched_user = {"id": "u1", "role": "employee", "roles": ["hr_admin", "employee"]}
        with self.assertRaises(HTTPException) as ctx:
            asyncio.run(dep(user=switched_user))
        self.assertEqual(ctx.exception.status_code, 403)

        # HR admin with active role "hr_admin" -> allowed
        active_hr = {"id": "u1", "role": "hr_admin", "roles": ["hr_admin", "employee"]}
        res = asyncio.run(dep(user=active_hr))
        self.assertEqual(res["id"], "u1")

        # Forged/unauthorised active role not in roles list -> MUST get 403
        forged = {"id": "u2", "role": "hr_admin", "roles": ["employee"]}
        with self.assertRaises(HTTPException) as ctx2:
            asyncio.run(dep(user=forged))
        self.assertEqual(ctx2.exception.status_code, 403)


if __name__ == "__main__":
    unittest.main()
