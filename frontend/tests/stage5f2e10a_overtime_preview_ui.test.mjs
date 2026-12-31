import assert from "node:assert/strict";
import fs from "node:fs";
import path from "node:path";
import test from "node:test";

const FRONTEND_ROOT = path.resolve(import.meta.dirname, "..");

test("1. ShiftManagementPanel displays Overtime Hours card with threshold and recorded-unapproved label", () => {
  const src = fs.readFileSync(path.join(FRONTEND_ROOT, "src/components/ShiftManagementPanel.tsx"), "utf8");
  assert.match(src, /testID="preview-overtime-metric"/);
  assert.match(src, /Overtime \(Recorded\)/);
  assert.match(src, /prevResult\.overtime_hours/);
  assert.match(src, /Pending HR approval/);
  assert.match(src, /prevResult\.is_holiday/);
  assert.match(src, /prevResult\.holiday_name/);
  assert.match(src, /prevResult\.overlap_holiday_and_weekly_off/);
});

test("2. Employee Attendance details display Recorded Overtime and Weekly Off / Holiday Work labels", () => {
  const src = fs.readFileSync(path.join(FRONTEND_ROOT, "app/(tabs)/attendance.tsx"), "utf8");
  assert.match(src, /testID="selected-date-overtime"/);
  assert.match(src, /Overtime \(Recorded\)/);
  assert.match(src, /Subject to institutional policy & HR approval/);
  assert.match(src, /weekly_off_work/);
  assert.match(src, /holiday_work/);
});
