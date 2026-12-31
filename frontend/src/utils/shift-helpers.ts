/**
 * Stage 5F.2E.3C — Pure Shift Management Helpers, AM/PM Conversion & Validation.
 * Shared across HR Admin Shift Management, TimePicker12h, Employee Home/My Shifts,
 * and automated frontend unit tests.
 */
import { composeTime24h, formatTime12h, parseTimeToMinutes, splitTime12h } from "./short-leave";

export { composeTime24h, formatTime12h, parseTimeToMinutes, splitTime12h };

export const WEEKDAY_OPTIONS: { key: string; short: string; label: string }[] = [
  { key: "mon", short: "Mon", label: "Monday" },
  { key: "tue", short: "Tue", label: "Tuesday" },
  { key: "wed", short: "Wed", label: "Wednesday" },
  { key: "thu", short: "Thu", label: "Thursday" },
  { key: "fri", short: "Fri", label: "Friday" },
  { key: "sat", short: "Sat", label: "Saturday" },
  { key: "sun", short: "Sun", label: "Sunday" },
];

export const SATURDAY_RULE_OPTIONS: { key: string; label: string; desc: string }[] = [
  { key: "all_off", label: "All Saturdays Off", desc: "Every Saturday is a weekly holiday" },
  { key: "all_working", label: "All Saturdays Working", desc: "Every Saturday is a working day" },
  { key: "alternate_even_off", label: "2nd & 4th Saturdays Off", desc: "1st, 3rd & 5th Saturdays are working" },
  { key: "alternate_odd_off", label: "1st, 3rd & 5th Saturdays Off", desc: "2nd & 4th Saturdays are working" },
  { key: "custom", label: "Custom (1st–5th Saturdays)", desc: "Choose exact working/off Saturday weeks" },
];

export const TEMPLATE_TYPE_OPTIONS: { key: string; label: string }[] = [
  { key: "general", label: "General" },
  { key: "teaching", label: "Teaching Staff" },
  { key: "non_teaching", label: "Non-Teaching Staff" },
  { key: "morning", label: "Morning" },
  { key: "evening", label: "Evening" },
  { key: "night", label: "Night / Overnight" },
  { key: "rotational", label: "Rotational" },
  { key: "flexible", label: "Flexible" },
  { key: "part_time", label: "Part-Time" },
  { key: "custom", label: "Custom" },
];

export const MISSED_CHECKOUT_OPTIONS: { key: string; label: string; desc: string }[] = [
  { key: "flag_for_review", label: "Flag for HR Review", desc: "Hold for HR verification without auto-closing" },
  { key: "auto_close_shift_end", label: "Auto-Close at Shift End", desc: "Automatically close open check-in at shift end" },
  { key: "mark_half_day", label: "Mark Half-Day", desc: "Mark open attendance as half-day after grace expiry" },
];

export function isOvernightShift(shiftStart: string, shiftEnd: string): boolean {
  const s = parseTimeToMinutes(shiftStart);
  const e = parseTimeToMinutes(shiftEnd);
  if (s === null || e === null) return false;
  return e < s;
}

export function formatWorkingDaysSummary(days?: string[] | null): string {
  if (!Array.isArray(days) || days.length === 0) return "Mon – Fri";
  const set = new Set(days.map((d) => String(d).toLowerCase().slice(0, 3)));
  if (set.size === 5 && ["mon", "tue", "wed", "thu", "fri"].every((d) => set.has(d))) return "Mon – Fri";
  if (set.size === 6 && ["mon", "tue", "wed", "thu", "fri", "sat"].every((d) => set.has(d))) return "Mon – Sat";
  return WEEKDAY_OPTIONS.filter((w) => set.has(w.key)).map((w) => w.short).join(", ");
}

export function formatSaturdayRuleLabel(rule?: string | null): string {
  const found = SATURDAY_RULE_OPTIONS.find((r) => r.key === rule);
  return found ? found.label : "Org Default";
}

export function computeExpectedCheckoutLabel(
  shiftEnd: string | null | undefined,
  isOvernight?: boolean,
): string {
  if (!shiftEnd) return "--:--";
  const base = formatTime12h(shiftEnd);
  return isOvernight ? `${base} (+1d)` : base;
}

export function formatDateDDMMYYYY(isoDate?: string | null): string {
  if (!isoDate || !/^\d{4}-\d{2}-\d{2}$/.test(isoDate.trim())) return "";
  const [y, m, d] = isoDate.trim().split("-");
  return `${d}/${m}/${y}`;
}

export function isDateBefore(a?: string | null, b?: string | null): boolean {
  if (!a || !b) return false;
  return a.trim() < b.trim();
}

export function todayInTimezone(tz?: string | null): string {
  try {
    if (tz) {
      const formatted = new Intl.DateTimeFormat("en-CA", {
        timeZone: tz,
        year: "numeric",
        month: "2-digit",
        day: "2-digit",
      }).format(new Date());
      if (/^\d{4}-\d{2}-\d{2}$/.test(formatted)) return formatted;
    }
  } catch {}
  return new Date().toISOString().slice(0, 10);
}

export interface ShiftFormState {
  name: string;
  template_type: string;
  shift_start: string;
  shift_end: string;
  effective_from: string;
  is_default: boolean;
  active: boolean;
  working_days: string[];
  saturday_rule: string;
  off_saturdays: number[];
  use_saturday_hours: boolean;
  saturday_shift_start: string;
  saturday_shift_end: string;
  saturday_min_working_hours: string;
  saturday_half_day_hours: string;
  grace_minutes: string;
  early_departure_grace_min: string;
  min_working_hours: string;
  half_day_hours: string;
  short_hours_action: "hr_review" | "auto_half_day";
  overtime_after_hours: string;
  break_minutes: string;
  break_paid: boolean;
  break_deduction_enabled: boolean;
  min_hours_for_break_deduction: string;
  missed_checkout_grace_minutes: string;
  missed_checkout_action: "flag_for_review" | "auto_close_shift_end" | "mark_half_day";
}

export function createDefaultShiftForm(existing?: Record<string, any> | null): ShiftFormState {
  const s = existing || {};
  const hasSatHours = Boolean(s.saturday_shift_start && s.saturday_shift_end);
  return {
    name: s.name ?? "",
    template_type: s.template_type ?? "general",
    shift_start: s.shift_start ?? "09:00",
    shift_end: s.shift_end ?? "17:30",
    effective_from: s.effective_from ?? "",
    is_default: Boolean(s.is_default),
    active: s.active !== false,
    working_days: Array.isArray(s.working_days) && s.working_days.length > 0
      ? s.working_days
      : ["mon", "tue", "wed", "thu", "fri"],
    saturday_rule: s.saturday_rule ?? "all_off",
    off_saturdays: Array.isArray(s.off_saturdays) ? s.off_saturdays.map(Number) : [2, 4],
    use_saturday_hours: hasSatHours,
    saturday_shift_start: s.saturday_shift_start ?? "09:30",
    saturday_shift_end: s.saturday_shift_end ?? "13:30",
    saturday_min_working_hours: s.saturday_min_working_hours != null ? String(s.saturday_min_working_hours) : "4",
    saturday_half_day_hours: s.saturday_half_day_hours != null ? String(s.saturday_half_day_hours) : "2",
    grace_minutes: String(s.grace_minutes ?? 15),
    early_departure_grace_min: String(s.early_departure_grace_min ?? 15),
    min_working_hours: String(s.min_working_hours ?? 8),
    half_day_hours: String(s.half_day_hours ?? 4.5),
    short_hours_action: s.short_hours_action === "auto_half_day" ? "auto_half_day" : "hr_review",
    overtime_after_hours: String(s.overtime_after_hours ?? 9),
    break_minutes: String(s.break_minutes ?? 60),
    break_paid: s.break_paid !== false,
    break_deduction_enabled: Boolean(s.break_deduction_enabled),
    min_hours_for_break_deduction: String(s.min_hours_for_break_deduction ?? 6),
    missed_checkout_grace_minutes: String(s.missed_checkout_grace_minutes ?? 120),
    missed_checkout_action: s.missed_checkout_action ?? "flag_for_review",
  };
}

export function validateShiftForm(form: ShiftFormState): string | null {
  const name = form.name.trim();
  if (name.length < 2 || name.length > 100) {
    return "Shift name must be between 2 and 100 characters.";
  }
  const sMin = parseTimeToMinutes(form.shift_start);
  const eMin = parseTimeToMinutes(form.shift_end);
  if (sMin === null || eMin === null) return "Please select valid start and end times.";
  if (sMin === eMin) return "Start time and end time cannot be identical.";

  if (form.working_days.length === 0) return "Select at least one working day.";
  if (form.saturday_rule === "custom" && form.off_saturdays.length === 0) {
    return "Custom Saturday policy requires selecting at least one off Saturday (1st–5th).";
  }

  const minH = Number(form.min_working_hours);
  const halfH = Number(form.half_day_hours);
  const otH = Number(form.overtime_after_hours);
  if (!Number.isFinite(minH) || minH < 0.5 || minH > 24) return "Full-day minimum hours must be between 0.5 and 24.";
  if (!Number.isFinite(halfH) || halfH < 0.25 || halfH > 24) return "Half-day minimum hours must be between 0.25 and 24.";
  if (halfH >= minH) return "Half-day minimum hours must be strictly less than full-day minimum hours.";
  if (!Number.isFinite(otH) || otH < minH || otH > 24) return "Overtime threshold must be at least full-day minimum hours.";

  const breakMin = Number(form.break_minutes);
  if (!Number.isFinite(breakMin) || breakMin < 0 || breakMin > 240) return "Break duration must be 0–240 minutes.";
  if (form.break_deduction_enabled && form.break_paid) {
    return "Automatic break deduction cannot be enabled when breaks are marked paid.";
  }
  if (form.break_deduction_enabled && breakMin <= 0) {
    return "Break duration must be greater than 0 when automatic break deduction is enabled.";
  }

  if (form.use_saturday_hours && form.saturday_rule !== "all_off") {
    const ss = parseTimeToMinutes(form.saturday_shift_start);
    const se = parseTimeToMinutes(form.saturday_shift_end);
    if (ss === null || se === null || ss === se) {
      return "Saturday start and end times must be valid and different.";
    }
    const satMin = Number(form.saturday_min_working_hours);
    const satHalf = Number(form.saturday_half_day_hours);
    if (!Number.isFinite(satMin) || !Number.isFinite(satHalf) || satHalf >= satMin) {
      return "Saturday half-day hours must be strictly less than Saturday full-day hours.";
    }
  }

  if (form.effective_from && !/^\d{4}-\d{2}-\d{2}$/.test(form.effective_from.trim())) {
    return "Effective date must be in YYYY-MM-DD format.";
  }
  return null;
}

export function buildShiftApiPayload(form: ShiftFormState): Record<string, any> {
  const workingSet = new Set(form.working_days);
  const weeklyHolidays = WEEKDAY_OPTIONS.map((w) => w.key).filter((k) => !workingSet.has(k));
  const includeSatHours = form.use_saturday_hours && form.saturday_rule !== "all_off";
  return {
    name: form.name.trim(),
    template_type: form.template_type,
    shift_start: form.shift_start,
    shift_end: form.shift_end,
    effective_from: form.effective_from.trim() || null,
    is_default: form.is_default,
    active: form.active,
    working_days: form.working_days,
    weekly_holidays: weeklyHolidays,
    saturday_rule: form.saturday_rule,
    off_saturdays: form.saturday_rule === "custom" ? form.off_saturdays : [],
    working_saturdays: [],
    saturday_shift_start: includeSatHours ? form.saturday_shift_start : null,
    saturday_shift_end: includeSatHours ? form.saturday_shift_end : null,
    saturday_min_working_hours: includeSatHours ? Number(form.saturday_min_working_hours) : null,
    saturday_half_day_hours: includeSatHours ? Number(form.saturday_half_day_hours) : null,
    grace_minutes: Number(form.grace_minutes) || 0,
    early_departure_grace_min: Number(form.early_departure_grace_min) || 0,
    min_working_hours: Number(form.min_working_hours),
    half_day_hours: Number(form.half_day_hours),
    short_hours_action: form.short_hours_action,
    overtime_after_hours: Number(form.overtime_after_hours),
    break_minutes: Number(form.break_minutes) || 0,
    break_paid: form.break_paid,
    break_deduction_enabled: form.break_paid ? false : form.break_deduction_enabled,
    min_hours_for_break_deduction: Number(form.min_hours_for_break_deduction) || 6,
    missed_checkout_grace_minutes: Number(form.missed_checkout_grace_minutes) || 120,
    missed_checkout_action: form.missed_checkout_action,
  };
}
