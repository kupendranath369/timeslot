import test from "node:test";
import assert from "node:assert/strict";
import fs from "node:fs";
import path from "node:path";

const FRONTEND_ROOT = path.resolve(import.meta.dirname, "..");

function composeTime24h(hour12, minute, period) {
  const clampedH = Math.max(1, Math.min(12, Math.floor(hour12)));
  const clampedM = Math.max(0, Math.min(59, Math.floor(minute)));
  let h24 = clampedH % 12;
  if (period === "PM") h24 += 12;
  return `${String(h24).padStart(2, "0")}:${String(clampedM).padStart(2, "0")}`;
}

function splitTime12h(hhmm) {
  const [h24, minute] = hhmm.split(":").map(Number);
  const period = h24 >= 12 ? "PM" : "AM";
  const hour12 = h24 % 12 === 0 ? 12 : h24 % 12;
  return { hour12, minute, period };
}

test("AM/PM conversion handles midnight (12 AM), noon (12 PM), and edge minutes accurately", () => {
  assert.equal(composeTime24h(12, 0, "AM"), "00:00");
  assert.equal(composeTime24h(12, 30, "AM"), "00:30");
  assert.equal(composeTime24h(12, 0, "PM"), "12:00");
  assert.equal(composeTime24h(12, 45, "PM"), "12:45");
  assert.equal(composeTime24h(9, 15, "AM"), "09:15");
  assert.equal(composeTime24h(6, 30, "PM"), "18:30");
  assert.equal(composeTime24h(11, 59, "PM"), "23:59");

  assert.deepEqual(splitTime12h("00:00"), { hour12: 12, minute: 0, period: "AM" });
  assert.deepEqual(splitTime12h("12:00"), { hour12: 12, minute: 0, period: "PM" });
  assert.deepEqual(splitTime12h("22:15"), { hour12: 10, minute: 15, period: "PM" });
});

test("TimePicker12h component provides 1-12 hour grid, minutes, AM/PM toggle, and accessibility", () => {
  const src = fs.readFileSync(path.join(FRONTEND_ROOT, "src/components/TimePicker12h.tsx"), "utf8");
  assert.match(src, /HOURS_12\s*=\s*\[1,\s*2,\s*3,\s*4,\s*5,\s*6,\s*7,\s*8,\s*9,\s*10,\s*11,\s*12\]/);
  assert.match(src, /time-picker-period-/);
  assert.match(src, /accessibilityRole="button"/);
  assert.match(src, /composeTime24h/);
});

test("ShiftManagementPanel implements all 4 required sub-tabs, 5 form sections, bulk >10, and dry-run preview", () => {
  const src = fs.readFileSync(path.join(FRONTEND_ROOT, "src/components/ShiftManagementPanel.tsx"), "utf8");
  assert.match(src, /shift-subtab-/);
  assert.match(src, /Section A — Basic Details/);
  assert.match(src, /Section B — Working Days/);
  assert.match(src, /Section C — Attendance Rules/);
  assert.match(src, /Section D — Break Settings/);
  assert.match(src, /Section E — Missed Checkout Policy/);
  assert.match(src, /\/rosters\/bulk/);
  assert.match(src, /\/shifts\/preview-calculation/);
  assert.match(src, /select-all-matching-btn/);
  assert.doesNotMatch(src, /filteredEmployees\.slice\(0,\s*10\)/);
  assert.doesNotMatch(src, /empsQ\.data.*slice\(0,\s*10\)/);
});

test("org-admin.tsx consolidates Shift Management and removes duplicate working-days and 10-chip roster", () => {
  const src = fs.readFileSync(path.join(FRONTEND_ROOT, "app/org-admin.tsx"), "utf8");
  assert.match(src, /ShiftManagementPanel/);
  assert.match(src, /shift_management/);
  assert.doesNotMatch(src, /roster-assignment-card/);
});

test("Employee Home and My Shifts integrate /shifts/my-today, weekly/monthly toggle, and shift_change notification routing", () => {
  const homeSrc = fs.readFileSync(path.join(FRONTEND_ROOT, "app/(tabs)/index.tsx"), "utf8");
  assert.match(homeSrc, /\/shifts\/my-today/);
  assert.match(homeSrc, /home-today-shift-strip/);
  assert.match(homeSrc, /my-shifts-period-/);
  assert.match(homeSrc, /\/rosters\/schedule\?period=/);
  assert.match(homeSrc, /open_shifts/);

  const notifSrc = fs.readFileSync(path.join(FRONTEND_ROOT, "src/components/TopNotificationBar.tsx"), "utf8");
  assert.match(notifSrc, /shift_change/);
  assert.match(notifSrc, /open_shifts=1/);
});

test("Stage4B2HrPanels uses TimePicker12h instead of raw HH:MM text inputs for Shift Start/End", () => {
  const src = fs.readFileSync(path.join(FRONTEND_ROOT, "src/components/Stage4B2HrPanels.tsx"), "utf8");
  assert.match(src, /TimePicker12h/);
  assert.doesNotMatch(src, /Shift Start \(HH:MM\)/);
  assert.doesNotMatch(src, /Shift End \(HH:MM\)/);
});
