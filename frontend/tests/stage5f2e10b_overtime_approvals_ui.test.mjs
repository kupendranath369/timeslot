import assert from "node:assert/strict";
import fs from "node:fs";
import path from "node:path";
import test from "node:test";

const FRONTEND_ROOT = path.resolve(import.meta.dirname, "..");

test("1. OvertimeApprovalsPanel provides policy controls, status filters, search, and approve/partial/reject actions", () => {
  const src = fs.readFileSync(path.join(FRONTEND_ROOT, "src/components/OvertimeApprovalsPanel.tsx"), "utf8");
  assert.match(src, /testID="overtime-policy-controls"/);
  assert.match(src, /Track Only/);
  assert.match(src, /HR Approval Required/);
  assert.match(src, /Automatic Payment/);
  assert.match(src, /overtime_hourly_multiplier/);
  assert.match(src, /weekly_off_work_exempt_penalties/);
  assert.match(src, /holiday_work_exempt_penalties/);
  assert.match(src, /\/overtime\/approvals/);
  assert.match(src, /Approve Full/);
  assert.match(src, /Partial Approve/);
  assert.match(src, /Reject/);
});

test("2. org-admin.tsx mounts OvertimeApprovalsPanel and attendance.tsx shows status, approved, payable, and rejection reason", () => {
  const orgAdminSrc = fs.readFileSync(path.join(FRONTEND_ROOT, "app/org-admin.tsx"), "utf8");
  assert.match(orgAdminSrc, /<OvertimeApprovalsPanel/);

  const attSrc = fs.readFileSync(path.join(FRONTEND_ROOT, "app/(tabs)/attendance.tsx"), "utf8");
  assert.match(attSrc, /testID="selected-date-overtime-status"/);
  assert.match(attSrc, /testID="selected-date-overtime-rejection"/);
  assert.match(attSrc, /overtime_approved_hours/);
  assert.match(attSrc, /overtime_payable_hours/);
  assert.match(attSrc, /Recorded overtime is not guaranteed payment/);
});
