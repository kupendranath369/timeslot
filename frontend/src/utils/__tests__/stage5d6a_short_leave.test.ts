import {
  composeTime24h,
  formatShortLeaveButtonDuration,
  formatShortLeaveDuration,
  formatTime12h,
  splitTime12h,
  validateShortLeaveRange,
} from "../short-leave";

const assert = {
  equal<T>(actual: T, expected: T, msg?: string): void {
    if (actual !== expected) {
      throw new Error(msg || `Expected ${String(expected)}, got ${String(actual)}`);
    }
  },
  ok(cond: unknown, msg?: string): void {
    if (!cond) {
      throw new Error(msg || "Expected truthy value");
    }
  },
  match(actual: string, pattern: RegExp, msg?: string): void {
    if (!pattern.test(actual)) {
      throw new Error(msg || `Expected "${actual}" to match ${String(pattern)}`);
    }
  },
};

let passed = 0;
function test(name: string, fn: () => void) {
  fn();
  passed += 1;
  console.log(`  PASS: ${name}`);
}

console.log("Stage 5D.6A — Short Leave Timing & Validation Unit Tests");

test("12-hour formatting & round-trip split/compose", () => {
  assert.equal(formatTime12h("10:00"), "10:00 AM");
  assert.equal(formatTime12h("11:30"), "11:30 AM");
  assert.equal(formatTime12h("12:00"), "12:00 PM");
  assert.equal(formatTime12h("13:15"), "1:15 PM");
  assert.equal(formatTime12h("00:00"), "12:00 AM");

  const parts = splitTime12h("14:30");
  assert.equal(parts.hour12, 2);
  assert.equal(parts.minute, 30);
  assert.equal(parts.period, "PM");
  assert.equal(composeTime24h(parts.hour12, parts.minute, parts.period), "14:30");
  assert.equal(composeTime24h(12, 0, "AM"), "00:00");
  assert.equal(composeTime24h(12, 0, "PM"), "12:00");
});

test("automatic duration calculation and button formatting", () => {
  assert.equal(formatShortLeaveDuration(60), "1 hour");
  assert.equal(formatShortLeaveDuration(90), "1 hr 30 min");
  assert.equal(formatShortLeaveDuration(120), "2 hours");
  assert.equal(formatShortLeaveDuration(30), "30 min");

  assert.equal(formatShortLeaveButtonDuration(60), "1 hr");
  assert.equal(formatShortLeaveButtonDuration(120), "2 hrs");
  assert.equal(formatShortLeaveButtonDuration(90), "1 hr 30 min");
});

test("valid 1-hour short leave inside working hours passes", () => {
  const res = validateShortLeaveRange("10:00", "11:00", {
    shiftStart: "09:00",
    shiftEnd: "17:00",
  });
  assert.equal(res.valid, true);
  assert.equal(res.diffMinutes, 60);
  assert.equal(res.shortHours, 1);
  assert.equal(res.durationLabel, "1 hour");
  assert.equal(res.buttonDurationLabel, "1 hr");
  assert.equal(res.error, "");
});

test("rejects end time earlier than or equal to start time", () => {
  const eq = validateShortLeaveRange("10:00", "10:00");
  assert.equal(eq.valid, false);
  assert.match(eq.error, /after start time/i);

  const rev = validateShortLeaveRange("11:00", "10:00");
  assert.equal(rev.valid, false);
  assert.match(rev.error, /after start time/i);
});

test("rejects below minimum (<30 min) and above maximum (>4 hrs)", () => {
  const tooShort = validateShortLeaveRange("10:00", "10:15");
  assert.equal(tooShort.valid, false);
  assert.match(tooShort.error, /30 minutes/i);

  const tooLong = validateShortLeaveRange("10:00", "14:30");
  assert.equal(tooLong.valid, false);
  assert.match(tooLong.error, /4 hours/i);
});

test("validates against assigned shift working hours", () => {
  const beforeShift = validateShortLeaveRange("08:00", "09:30", {
    shiftStart: "09:00",
    shiftEnd: "17:00",
  });
  assert.equal(beforeShift.valid, false);
  assert.match(beforeShift.error, /working hours/i);

  const afterShift = validateShortLeaveRange("16:30", "17:30", {
    shiftStart: "09:00",
    shiftEnd: "17:00",
  });
  assert.equal(afterShift.valid, false);
  assert.match(afterShift.error, /working hours/i);
});

console.log(`ALL ${passed} SHORT LEAVE TESTS PASSED`);
