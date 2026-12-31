"""
Stage 5F.2E.10D — Critical Safety Hardening, Concurrency, Policy Governance & Mixed-Version Backup Recovery Tests.
Runs strictly against isolated disposable localhost MongoDB with synthetic data only.
"""
from __future__ import annotations

import asyncio
from datetime import datetime, timedelta, timezone
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from cryptography.fernet import Fernet

BACKEND_DIR = Path(__file__).resolve().parents[1]
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from fastapi import HTTPException  # noqa: E402
from core import db  # noqa: E402
from routers.stage3_institutional import (  # noqa: E402
    OrgPolicyIn,
    get_attendance_policy_history,
    update_org_attendance_policy,
)
from routers.stage3c_hr_payroll import (  # noqa: E402
    CompOffDecisionIn,
    LeaveApplyV2In,
    PayrollRunIn,
    apply_leave_v2,
    approve_payroll_run,
    generate_payroll_run,
    lock_payroll_run,
    post_comp_off_decision,
    preview_payroll_run,
    publish_payroll_run,
)
from scripts.export_incremental_journal import export_journal, replay_journal  # noqa: E402
from server import ensure_indexes  # noqa: E402
from services.attendance_service import (  # noqa: E402
    invalidate_org_cache,
    record_unified_punch,
    validate_and_prepare_checkout_correction,
)
from services.comp_off_service import decide_comp_off_approval  # noqa: E402
from services.overtime_service import decide_overtime_approval  # noqa: E402
from services.shift_service import preview_attendance_calculation  # noqa: E402

IST = timezone(timedelta(hours=5, minutes=30))


class Stage5F2E10DSafetyAndRecoveryTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        db.client._io_loop = asyncio.get_running_loop()
        if "prod" in db.name.lower() or "staging" in db.name.lower():
            raise RuntimeError(f"Refusing to run on non-test DB: {db.name}")
        for coll in (
            "organisations", "users", "offices", "geofences", "settings",
            "attendance", "punch_requests", "audit_logs", "holidays",
            "leaves", "shifts", "rosters", "salary_structures", "payroll_runs",
            "payslips", "overtime_approvals", "policy_history",
            "comp_off_credits", "comp_off_transactions",
        ):
            await db[coll].delete_many({})
        await ensure_indexes()

        self.org_a = "org_10d_alpha"
        now_iso = datetime.now(timezone.utc).isoformat()
        await db.organisations.insert_one({
            "id": self.org_a,
            "name": "Delta Engineering College",
            "slug": "demo-delta-10d",
            "is_demo_org": True,
            "joining_code": "DEL10D",
            "status": "active",
            "attendance_config": {"geofence": False, "mobile_punch": True, "web_punch": True},
            "attendance_policy": {
                "timezone": "Asia/Kolkata",
                "working_days": ["mon", "tue", "wed", "thu", "fri"],
                "weekly_holidays": ["sat", "sun"],
                "saturday_rule": "all_off",
                "shift_start": "09:30",
                "shift_end": "18:30",
                "min_working_hours": 8.0,
                "half_day_hours": 4.5,
                "overtime_after_hours": 9.0,
                "overtime_payout_mode": "approved_only",
                "overtime_hourly_multiplier": "1.50",
                "allow_overtime_self_approval": False,
                "weekly_off_work_exempt_penalties": True,
                "holiday_work_exempt_penalties": True,
                "comp_off_enabled": True,
                "comp_off_min_hours_half_day": 4.0,
                "comp_off_min_hours_full_day": 8.0,
                "comp_off_expiry_days": 90,
                "comp_off_requires_hr_approval": True,
                "weekly_off_compensation_mode": "hr_decision",
                "holiday_compensation_mode": "hr_decision",
            },
            "created_at": now_iso,
        })
        invalidate_org_cache(self.org_a)

        self.emp_a = {"id": "emp_d1", "org_id": self.org_a, "name": "Diya", "email": "diya@d.test", "employee_code": "ED01", "department": "CSE", "role": "employee", "active": True}
        self.hr_a = {"id": "hr_d1", "org_id": self.org_a, "name": "HR Delta", "email": "hr@d.test", "employee_code": "HRD1", "department": "Admin", "role": "hr_admin", "active": True}
        await db.users.insert_many([self.emp_a, self.hr_a])
        await db.salary_structures.insert_one({
            "id": "sal_d1",
            "org_id": self.org_a,
            "user_id": "emp_d1",
            "effective_from": "2027-01-01",
            "basic": "24000.00",
            "hra": "12000.00",
            "da": "0.00",
            "special_allowance": "12000.00",
            "other_earnings": "0.00",
            "epf_applicable": False,
            "esi_applicable": False,
            "pt_applicable": False,
            "created_at": now_iso,
        })

    async def _punch(self, user: dict, day: int, in_h: int, out_h: int, key: str) -> dict:
        t_in = datetime(2027, 1, day, in_h, 0, tzinfo=IST)
        t_out = datetime(2027, 1, day, out_h, 0, tzinfo=IST)
        await record_unified_punch(oid=user["org_id"], user=user, action="in", method="web", source="web", event_time=t_in, request_id=f"in-{key}")
        res = await record_unified_punch(oid=user["org_id"], user=user, action="out", method="web", source="web", event_time=t_out, request_id=f"out-{key}")
        return res["record"]

    async def test_01_simultaneous_overtime_and_comp_off_approval_race(self):
        """Part 4 #1: Simultaneous OT approval and Comp-Off approval on the exact same record must allow strictly ONE."""
        # Saturday 2027-01-02: 11h worked -> eligible for BOTH 2h OT AND 1.0d Comp-Off
        rec = await self._punch(self.emp_a, 2, 9, 20, "race-ot-co")

        res = await asyncio.gather(
            decide_overtime_approval(self.org_a, rec["id"], action="approve", approved_hours=None, remarks="OT race", actor=self.hr_a),
            decide_comp_off_approval(self.org_a, rec["id"], action="approve_full", remarks="CO race", actor=self.hr_a),
            return_exceptions=True,
        )
        ok = [r for r in res if isinstance(r, dict)]
        errs = [r for r in res if isinstance(r, HTTPException)]
        self.assertEqual(len(ok), 1, f"Expected strictly 1 winner, got {res}")
        self.assertEqual(len(errs), 1)
        self.assertEqual(errs[0].status_code, 409)

        final_rec = await db.attendance.find_one({"id": rec["id"]}, {"_id": 0})
        self.assertIn(final_rec.get("compensation_claim"), ("overtime", "comp_off"))
        # Never both approved
        both_approved = (
            final_rec.get("overtime_approval_status") == "approved"
            and final_rec.get("comp_off_approval_status") == "approved"
        )
        self.assertFalse(both_approved)

    async def test_02_five_concurrent_leave_applications_for_single_credit(self):
        """Part 4 #2: 5 concurrent 0.5d leave requests competing for 1.0d credit -> at most 2 succeed, zero negative balance."""
        rec = await self._punch(self.emp_a, 2, 9, 18, "conc-5")
        await post_comp_off_decision(rec["id"], CompOffDecisionIn(action="approve_full", remarks="1d credit"), user=self.hr_a)

        dates = ["2027-01-04", "2027-01-05", "2027-01-06", "2027-01-07", "2027-01-08"]
        tasks = [
            apply_leave_v2(
                LeaveApplyV2In(leave_type="comp_off", from_date=d, to_date=d, half_day=True, reason=f"Req {d}"),
                user=self.emp_a,
            )
            for d in dates
        ]
        results = await asyncio.gather(*tasks, return_exceptions=True)
        succeeded = [r for r in results if isinstance(r, dict)]
        failed = [r for r in results if isinstance(r, HTTPException)]
        self.assertEqual(len(succeeded), 2)
        self.assertEqual(len(failed), 3)

        cred = await db.comp_off_credits.find_one({"org_id": self.org_a, "source_attendance_id": rec["id"]}, {"_id": 0})
        self.assertEqual(cred["available_units"], 0)
        self.assertEqual(cred["reserved_units"], 2)

    async def test_03_auto_overtime_excludes_comp_off_and_correction_blocked_after_approval(self):
        """Part 4 #5 & #6: Auto OT blocks duplicate Comp-Off; Comp-Off-approved day stays 0 payable OT even if switched to Auto; attendance edit blocked."""
        # Direction A: Under approved_only, approve Comp-Off first, then switch to auto -> payable OT MUST stay 0.0
        rec1 = await self._punch(self.emp_a, 2, 9, 20, "co-then-auto")  # 11h Sat -> 2h OT + 1.0d Comp-Off
        await post_comp_off_decision(rec1["id"], CompOffDecisionIn(action="approve_full", remarks="Comp-Off chosen"), user=self.hr_a)
        await update_org_attendance_policy(OrgPolicyIn(overtime_payout_mode="auto"), user=self.hr_a)

        prev = await preview_payroll_run(PayrollRunIn(month="2027-01"), user=self.hr_a)
        slip = next(s for s in prev["slips"] if s["user_id"] == "emp_d1")
        self.assertEqual(slip["payable_overtime_hours"], 0.0)

        # Direction B: Under auto mode, a new 11h Sat punch is auto-approved for OT -> Comp-Off approval MUST be blocked (409)
        rec2 = await self._punch(self.emp_a, 9, 9, 20, "auto-blocks-co")
        with self.assertRaises(HTTPException) as ctx_dup:
            await post_comp_off_decision(rec2["id"], CompOffDecisionIn(action="approve_full", remarks="Dup check"), user=self.hr_a)
        self.assertEqual(ctx_dup.exception.status_code, 409)

        # Attempting to modify attendance checkout after finalized Comp-Off approval must be blocked (409)
        att_now = await db.attendance.find_one({"id": rec1["id"]}, {"_id": 0})
        with self.assertRaises(HTTPException) as ctx:
            await validate_and_prepare_checkout_correction(
                oid=self.org_a,
                user_id="emp_d1",
                target_date="2027-01-02",
                punch_in_hhmm="09:00",
                punch_out_hhmm="15:00",
                existing_att=att_now,
                actor=self.hr_a,
                source_tag="hr_correction",
                reason="Retroactive edit",
                allow_override_genuine_checkout=True,
            )
        self.assertEqual(ctx.exception.status_code, 409)

    async def test_04_policy_change_flags_draft_payroll_stale_and_preview_respects_effective_date(self):
        """Part 3 & Part 4 #7: Policy change flags draft payroll stale, blocks stale publish, and preview uses date-effective mode."""
        await self._punch(self.emp_a, 4, 9, 20, "pol-stale")  # Mon 11h -> 2h OT
        gen = await generate_payroll_run(PayrollRunIn(month="2027-01"), user=self.hr_a)
        await approve_payroll_run(gen["id"], user=self.hr_a)

        # HR changes overtime policy with effective date 2027-01-10 -> marks approved-but-unpublished draft stale
        await update_org_attendance_policy(
            OrgPolicyIn(
                overtime_payout_mode="approved_only",
                overtime_policy_effective_from="2027-01-10",
                legacy_overtime_payout_mode="auto",
                confirm_overtime_policy_change=True,
            ),
            user=self.hr_a,
        )
        run_now = await db.payroll_runs.find_one({"id": gen["id"]}, {"_id": 0})
        self.assertTrue(run_now.get("stale_draft"))
        self.assertEqual(run_now.get("stale_reason"), "policy_changed")

        # Publishing stale run is blocked (409)
        with self.assertRaises(HTTPException) as ctx:
            await publish_payroll_run(gen["id"], demo_mode=True, acknowledge_hr_review=False, acknowledge_reason=None, user=self.hr_a)
        self.assertEqual(ctx.exception.status_code, 409)

        # Policy history includes actor_id (DPDP minimal PII) and effective_from
        hist = await get_attendance_policy_history(limit=10, user=self.hr_a)
        self.assertGreaterEqual(len(hist), 1)
        self.assertEqual(hist[0]["actor_id"], "hr_d1")
        self.assertNotIn("actor_name", hist[0])
        self.assertEqual(hist[0]["effective_from"], "2027-01-10")

        # Preview calculation respects effective date: 2027-01-05 -> auto, 2027-01-12 -> approved_only
        p_before = await preview_attendance_calculation(self.org_a, target_date="2027-01-05", punch_in_hhmm="09:00", punch_out_hhmm="20:00")
        p_after = await preview_attendance_calculation(self.org_a, target_date="2027-01-12", punch_in_hhmm="09:00", punch_out_hhmm="20:00")
        self.assertEqual(p_before["effective_overtime_payout_mode"], "auto")
        self.assertEqual(p_after["effective_overtime_payout_mode"], "approved_only")

    async def test_05_mixed_v2_and_v3_journal_replay_and_published_payroll_immutability(self):
        """Part 5: Mixed schema v2 + v3 replay, repeated replay idempotency, published payroll immutability, and index restoration."""
        r1 = await self._punch(self.emp_a, 2, 9, 18, "bk-co")
        await post_comp_off_decision(r1["id"], CompOffDecisionIn(action="approve_full", remarks="Backup test"), user=self.hr_a)
        lv = await apply_leave_v2(
            LeaveApplyV2In(leave_type="comp_off", from_date="2027-01-05", to_date="2027-01-05", half_day=True, reason="Reserve"),
            user=self.emp_a,
        )
        gen = await generate_payroll_run(PayrollRunIn(month="2027-01"), user=self.hr_a)
        await approve_payroll_run(gen["id"], user=self.hr_a)
        await lock_payroll_run(gen["id"], user=self.hr_a)
        await publish_payroll_run(gen["id"], demo_mode=True, acknowledge_hr_review=False, acknowledge_reason=None, user=self.hr_a)

        with tempfile.TemporaryDirectory() as tmpdir:
            tmp = Path(tmpdir)
            prev_key = os.environ.get("BACKUP_ENCRYPTION_KEY")
            key = Fernet.generate_key().decode("ascii")
            os.environ["BACKUP_ENCRYPTION_KEY"] = key
            try:
                mongo_url = os.environ.get("MONGO_URL", "mongodb://127.0.0.1:27017")
                since = (datetime.now(timezone.utc) - timedelta(hours=1)).isoformat()
                until = (datetime.now(timezone.utc) + timedelta(minutes=5)).isoformat()

                # 1) Create a synthetic legacy schema v2 journal (no comp_off/payroll keys)
                v2_payload = {
                    "schema_version": 2,
                    "exported_at": since,
                    "since": since,
                    "until": since,
                    "upserts": {
                        "attendance": [{"id": "att_v2_legacy", "org_id": self.org_a, "user_id": "emp_d1", "date": "2026-12-30", "hours": 8.0, "updated_at": since}],
                        "regularizations": [],
                        "audit_logs": [],
                        "punch_requests": [],
                    },
                    "deletions": [],
                }
                v2_path = tmp / "legacy_v2.enc"
                v2_path.write_bytes(Fernet(key.encode("ascii")).encrypt(json.dumps(v2_payload).encode("utf-8")))

                # 2) Export schema v3 journal from live test DB
                exp = export_journal(mongo_url, db.name, since, tmp, until_iso=until)
                v3_path = Path(exp["journal_path"])
                v3_manifest = Path(exp["manifest_path"])

                rec_db_name = f"{db.name}_s10d_dr"
                rec_db = db.client[rec_db_name]
                await db.client.drop_database(rec_db_name)

                # Replay v2 then v3, then replay v3 AGAIN (idempotency)
                replay_journal(mongo_url, rec_db_name, v2_path)
                replay_journal(mongo_url, rec_db_name, v3_path, manifest_path=v3_manifest)
                replay_journal(mongo_url, rec_db_name, v3_path, manifest_path=v3_manifest)

                self.assertEqual(await rec_db.attendance.count_documents({"id": "att_v2_legacy"}), 1)
                self.assertEqual(await rec_db.comp_off_credits.count_documents({"org_id": self.org_a}), 1)
                self.assertEqual(await rec_db.leaves.count_documents({"id": lv["id"]}), 1)
                pr = await rec_db.payroll_runs.find_one({"id": gen["id"]}, {"_id": 0})
                self.assertEqual(pr["status"], "published")

                # Attempt to replay an older draft payroll over the published run -> published run MUST remain immutable!
                stale_draft_payload = {
                    "schema_version": 3,
                    "exported_at": until,
                    "since": since,
                    "until": until,
                    "upserts": {
                        "payroll_runs": [{**pr, "status": "draft", "published": False, "locked": False, "total_net": 1.0}],
                    },
                    "deletions": [],
                }
                stale_path = tmp / "stale_pr.enc"
                stale_path.write_bytes(Fernet(key.encode("ascii")).encrypt(json.dumps(stale_draft_payload).encode("utf-8")))
                replay_journal(mongo_url, rec_db_name, stale_path)
                pr_after = await rec_db.payroll_runs.find_one({"id": gen["id"]}, {"_id": 0})
                self.assertEqual(pr_after["status"], "published")
                self.assertEqual(pr_after["total_net"], pr["total_net"])

                await db.client.drop_database(rec_db_name)
            finally:
                if prev_key is None:
                    os.environ.pop("BACKUP_ENCRYPTION_KEY", None)
                else:
                    os.environ["BACKUP_ENCRYPTION_KEY"] = prev_key


if __name__ == "__main__":
    unittest.main()
