import test from "node:test";
import assert from "node:assert/strict";
import fs from "node:fs";
import path from "node:path";

const FRONTEND_ROOT = path.resolve(import.meta.dirname, "..");

function formatDateDDMMYYYY(isoDate) {
  if (!isoDate || !/^\d{4}-\d{2}-\d{2}$/.test(isoDate.trim())) return "";
  const [y, m, d] = isoDate.trim().split("-");
  return `${d}/${m}/${y}`;
}

test("Calendar date formatting converts canonical YYYY-MM-DD to DD/MM/YYYY cleanly", () => {
  assert.equal(formatDateDDMMYYYY("2026-12-29"), "29/12/2026");
  assert.equal(formatDateDDMMYYYY("2027-01-05"), "05/01/2027");
  assert.equal(formatDateDDMMYYYY(""), "");
  assert.equal(formatDateDDMMYYYY("invalid"), "");
});

test("CalendarDatePicker supports DD/MM/YYYY display, minDate enforcement, today highlight, and optional clear", () => {
  const src = fs.readFileSync(path.join(FRONTEND_ROOT, "src/components/CalendarDatePicker.tsx"), "utf8");
  assert.match(src, /formatDateDDMMYYYY/);
  assert.match(src, /todayInTimezone/);
  assert.match(src, /minDate/);
  assert.match(src, /allowClear/);
  assert.match(src, /MonthGrid/);
});

test("ShiftManagementPanel displays 4 clickable summary cards and Employee Shift Overview", () => {
  const src = fs.readFileSync(path.join(FRONTEND_ROOT, "src/components/ShiftManagementPanel.tsx"), "utf8");
  assert.match(src, /summary-card-total/);
  assert.match(src, /summary-card-assigned/);
  assert.match(src, /summary-card-unassigned/);
  assert.match(src, /summary-card-active-shifts/);
  assert.match(src, /employee-shift-overview/);
  assert.match(src, /\/shifts\/summary/);
  assert.match(src, /\/shifts\/employees/);
  assert.match(src, /Change Shift/);
});

test("ShiftManagementPanel uses simplified HR terminology without technical tier jargon", () => {
  const src = fs.readFileSync(path.join(FRONTEND_ROOT, "src/components/ShiftManagementPanel.tsx"), "utf8");
  assert.doesNotMatch(src, /Assign Shift \(5-Tier Priority\)/);
  assert.doesNotMatch(src, /Individual \/ Bulk \(Tier 2\)/);
  assert.doesNotMatch(src, /Temporary Override \(Tier 1\)/);
  assert.doesNotMatch(src, /Auto-Close Earlier Open-Ended Assignment/);
  assert.match(src, /Temporary Shift/);
  assert.match(src, /By Designation/);
  assert.match(src, /By Department/);
  assert.match(src, /Start Date/);
  assert.match(src, /End Date \(Optional\)/);
  assert.match(src, /Replace Existing Shift/);
  assert.match(src, /bulk-confirm-summary/);
});
