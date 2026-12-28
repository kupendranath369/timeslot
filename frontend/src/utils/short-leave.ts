/**
 * Stage 5D.6A — Pure Short Leave time parsing, formatting, and validation helpers.
 * Shared by ApplyLeaveSheet and frontend unit tests.
 */

export const DEFAULT_MIN_SHORT_LEAVE_MINUTES = 30;
export const DEFAULT_MAX_SHORT_LEAVE_MINUTES = 240; // 4 hours

export function parseTimeToMinutes(hhmm: string): number | null {
  if (!/^\d{2}:\d{2}$/.test(String(hhmm || ""))) return null;
  const [h, m] = hhmm.split(":").map(Number);
  if (Number.isNaN(h) || Number.isNaN(m) || h < 0 || h > 23 || m < 0 || m > 59) return null;
  return h * 60 + m;
}

export function minutesToTime24(totalMinutes: number): string {
  const clamped = Math.max(0, Math.min(23 * 60 + 59, Math.round(totalMinutes)));
  const h = Math.floor(clamped / 60);
  const m = clamped % 60;
  return `${String(h).padStart(2, "0")}:${String(m).padStart(2, "0")}`;
}

export function formatTime12h(hhmm: string): string {
  const mins = parseTimeToMinutes(hhmm);
  if (mins === null) return hhmm;
  const h = Math.floor(mins / 60);
  const m = mins % 60;
  const period = h >= 12 ? "PM" : "AM";
  const h12 = h % 12 === 0 ? 12 : h % 12;
  return `${h12}:${String(m).padStart(2, "0")} ${period}`;
}

export function splitTime12h(hhmm: string): { hour12: number; minute: number; period: "AM" | "PM" } {
  const mins = parseTimeToMinutes(hhmm) ?? 600; // default 10:00 AM
  const h24 = Math.floor(mins / 60);
  const minute = mins % 60;
  const period: "AM" | "PM" = h24 >= 12 ? "PM" : "AM";
  const hour12 = h24 % 12 === 0 ? 12 : h24 % 12;
  return { hour12, minute, period };
}

export function composeTime24h(hour12: number, minute: number, period: "AM" | "PM"): string {
  const clampedH = Math.max(1, Math.min(12, Math.floor(hour12)));
  const clampedM = Math.max(0, Math.min(59, Math.floor(minute)));
  let h24 = clampedH % 12;
  if (period === "PM") h24 += 12;
  return `${String(h24).padStart(2, "0")}:${String(clampedM).padStart(2, "0")}`;
}

export function formatShortLeaveDuration(diffMinutes: number): string {
  if (!Number.isFinite(diffMinutes) || diffMinutes <= 0) return "—";
  const h = Math.floor(diffMinutes / 60);
  const m = diffMinutes % 60;
  if (h > 0 && m > 0) return `${h} hr ${m} min`;
  if (h > 0) return `${h} ${h === 1 ? "hour" : "hours"}`;
  return `${m} min`;
}

export function formatShortLeaveButtonDuration(diffMinutes: number): string {
  if (!Number.isFinite(diffMinutes) || diffMinutes <= 0) return "";
  const h = Math.floor(diffMinutes / 60);
  const m = diffMinutes % 60;
  if (h > 0 && m > 0) return `${h} hr ${m} min`;
  if (h > 0) return `${h} ${h === 1 ? "hr" : "hrs"}`;
  return `${m} min`;
}

export interface ShortLeavePolicyBounds {
  minMinutes?: number;
  maxMinutes?: number;
  shiftStart?: string | null;
  shiftEnd?: string | null;
}

export interface ShortLeaveValidationResult {
  valid: boolean;
  diffMinutes: number;
  shortHours: number;
  durationLabel: string;
  buttonDurationLabel: string;
  error: string;
}

export function validateShortLeaveRange(
  startTime: string,
  endTime: string,
  bounds: ShortLeavePolicyBounds = {},
): ShortLeaveValidationResult {
  const startMin = parseTimeToMinutes(startTime);
  const endMin = parseTimeToMinutes(endTime);
  const minAllowed = bounds.minMinutes ?? DEFAULT_MIN_SHORT_LEAVE_MINUTES;
  const maxAllowed = bounds.maxMinutes ?? DEFAULT_MAX_SHORT_LEAVE_MINUTES;

  if (startMin === null || endMin === null) {
    return {
      valid: false,
      diffMinutes: 0,
      shortHours: 0,
      durationLabel: "—",
      buttonDurationLabel: "",
      error: "Please select valid start and end times.",
    };
  }

  const diffMinutes = endMin - startMin;
  if (diffMinutes <= 0) {
    return {
      valid: false,
      diffMinutes,
      shortHours: 0,
      durationLabel: "—",
      buttonDurationLabel: "",
      error: "End time must be after start time.",
    };
  }

  if (diffMinutes < minAllowed) {
    return {
      valid: false,
      diffMinutes,
      shortHours: 0,
      durationLabel: formatShortLeaveDuration(diffMinutes),
      buttonDurationLabel: "",
      error: `Minimum short leave duration is ${minAllowed} minutes.`,
    };
  }

  if (diffMinutes > maxAllowed) {
    const maxLbl = maxAllowed % 60 === 0 ? `${maxAllowed / 60} hours` : `${maxAllowed} minutes`;
    return {
      valid: false,
      diffMinutes,
      shortHours: 0,
      durationLabel: formatShortLeaveDuration(diffMinutes),
      buttonDurationLabel: "",
      error: `Maximum short leave duration is ${maxLbl}.`,
    };
  }

  // Validate against assigned daytime shift working hours when configured
  const wsMin = bounds.shiftStart ? parseTimeToMinutes(bounds.shiftStart) : null;
  const weMin = bounds.shiftEnd ? parseTimeToMinutes(bounds.shiftEnd) : null;
  if (wsMin !== null && weMin !== null && weMin > wsMin) {
    if (startMin < wsMin || endMin > weMin) {
      return {
        valid: false,
        diffMinutes,
        shortHours: 0,
        durationLabel: formatShortLeaveDuration(diffMinutes),
        buttonDurationLabel: "",
        error: `Short leave must be within working hours (${formatTime12h(bounds.shiftStart!)} – ${formatTime12h(bounds.shiftEnd!)}).`,
      };
    }
  }

  return {
    valid: true,
    diffMinutes,
    shortHours: Math.round((diffMinutes / 60) * 100) / 100,
    durationLabel: formatShortLeaveDuration(diffMinutes),
    buttonDurationLabel: formatShortLeaveButtonDuration(diffMinutes),
    error: "",
  };
}
