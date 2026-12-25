/**
 * Stage 5D.3 — Employee Registration & Password Recovery pure helpers.
 *
 * Keeps OTP formatting, validation, countdown display, URL token stripping,
 * and sanitized error mapping deterministic and unit-testable without
 * storing sensitive values in persistent browser/device storage.
 */

export const OTP_LENGTH = 6;
export const OTP_EXPIRY_SECONDS = 600; // 10 minutes (authoritative backend TTL)
export const OTP_RESEND_COOLDOWN_SECONDS = 60; // 60 seconds (authoritative backend cooldown)
export const MIN_PASSWORD_LENGTH = 12;

export const REGISTER_CONFIRMATION_MESSAGE =
  "If your details match an eligible employee account, a verification code will be sent to your registered institutional email.";

export const FORGOT_PASSWORD_CONFIRMATION_MESSAGE =
  "If an eligible account matches your details, a password reset link will be sent to your registered institutional email.";

export function normalizeOrgCode(raw: string): string {
  return String(raw ?? "").trim().toUpperCase();
}

export function normalizeEmployeeId(raw: string): string {
  return String(raw ?? "").trim().toUpperCase();
}

export function normalizeEmail(raw: string): string {
  return String(raw ?? "").trim().toLowerCase();
}

export function isValidEmailFormat(raw: string): boolean {
  const email = normalizeEmail(raw);
  return /^[^\s@]+@[^\s@]+\.[^\s@]{2,}$/.test(email);
}

export function sanitizeOtpDigits(raw: string): string {
  return String(raw ?? "").replace(/\D+/g, "").slice(0, OTP_LENGTH);
}

export function isValidOtpFormat(code: string): boolean {
  return /^\d{6}$/.test(String(code ?? "").trim());
}

/**
 * Apply a single-character edit or multi-digit paste to the 6-box OTP array.
 * Returns the updated digit array and the next box index to focus.
 */
export function applyOtpChange(
  current: readonly string[],
  index: number,
  rawInput: string,
): { digits: string[]; nextIndex: number } {
  const next = Array.from({ length: OTP_LENGTH }, (_, i) => current[i] ?? "");
  const cleaned = sanitizeOtpDigits(rawInput);

  if (!cleaned) {
    next[index] = "";
    return { digits: next, nextIndex: index };
  }

  // Full 6-digit paste overwrites from box 0 regardless of which box was focused.
  if (cleaned.length >= OTP_LENGTH) {
    for (let i = 0; i < OTP_LENGTH; i++) {
      next[i] = cleaned[i] ?? "";
    }
    return { digits: next, nextIndex: OTP_LENGTH - 1 };
  }

  // Partial paste or single digit fills forward from `index`.
  let cursor = index;
  for (let i = 0; i < cleaned.length && cursor < OTP_LENGTH; i++) {
    next[cursor] = cleaned[i];
    cursor += 1;
  }
  return { digits: next, nextIndex: Math.min(cursor, OTP_LENGTH - 1) };
}

export function validatePasswordPair(
  password: string,
  confirmPassword: string,
): { valid: boolean; passwordError: string | null; confirmError: string | null } {
  const pw = String(password ?? "");
  const confirm = String(confirmPassword ?? "");

  let passwordError: string | null = null;
  let confirmError: string | null = null;

  if (pw.length > 0 && pw.length < MIN_PASSWORD_LENGTH) {
    passwordError = `Password must be at least ${MIN_PASSWORD_LENGTH} characters long.`;
  }
  if (confirm.length > 0 && pw !== confirm) {
    confirmError = "Passwords do not match.";
  }

  const valid = pw.length >= MIN_PASSWORD_LENGTH && confirm.length >= MIN_PASSWORD_LENGTH && pw === confirm;
  return { valid, passwordError, confirmError };
}

export function formatCountdown(totalSeconds: number): string {
  const clamped = Math.max(0, Math.floor(totalSeconds));
  const mins = Math.floor(clamped / 60);
  const secs = clamped % 60;
  return `${String(mins).padStart(2, "0")}:${String(secs).padStart(2, "0")}`;
}

export type OtpFailureKind = "expired" | "exhausted" | "invalid" | "rate_limited" | "generic";

export function classifyOtpError(err: unknown): { kind: OtpFailureKind; message: string } {
  const status = typeof (err as any)?.status === "number" ? (err as any).status : 0;
  const raw = String((err as any)?.message ?? "").trim();
  const lower = raw.toLowerCase();

  if (status === 429 || lower.includes("too many")) {
    return {
      kind: "rate_limited",
      message: "Too many verification attempts. Please wait a few minutes before trying again.",
    };
  }
  if (lower.includes("5 incorrect") || lower.includes("too many incorrect") || lower.includes("invalidated")) {
    return {
      kind: "exhausted",
      message: "This verification code was invalidated after too many incorrect attempts. Please request a new code.",
    };
  }
  if (lower.includes("expired")) {
    return {
      kind: "expired",
      message: "This verification code has expired. Please request a new code.",
    };
  }
  if (status === 400 || lower.includes("invalid") || lower.includes("already used")) {
    return {
      kind: "invalid",
      message: "The verification code or account details could not be verified. Please check your code or request a new one.",
    };
  }
  return {
    kind: "generic",
    message: sanitizeAuthErrorMessage(err, "Unable to activate your account right now. Please try again."),
  };
}

export function sanitizeAuthErrorMessage(err: unknown, fallback: string): string {
  const status = typeof (err as any)?.status === "number" ? (err as any).status : 0;
  const raw = String((err as any)?.message ?? "").trim();
  if (status === 0) {
    return "You're offline. Check your connection and try again.";
  }
  if (status === 408) {
    return "The server took too long to respond. Please try again in a moment.";
  }
  if (status === 429) {
    return "Too many attempts. Please wait a few minutes and try again.";
  }
  if (status >= 500 || !raw) {
    return fallback;
  }
  // Never surface raw URLs, tokens, tracebacks, or exception class names in UI errors.
  if (
    /traceback|exception|error:|mongodb|https?:\/\/|\?token=|bearer\s+/i.test(raw) ||
    raw.length > 220
  ) {
    return fallback;
  }
  return raw;
}

export function extractResetTokenFromParams(tokenParam: unknown): string {
  if (typeof tokenParam === "string") return tokenParam.trim();
  if (Array.isArray(tokenParam) && typeof tokenParam[0] === "string") return tokenParam[0].trim();
  return "";
}

/**
 * On web, remove `?token=...` (and `#token=...`) from the address bar immediately
 * after capturing it in component state so the reset token does not remain in
 * browser history, Referer headers, analytics, or Sentry breadcrumbs.
 */
export function stripResetTokenFromWebUrl(): void {
  if (typeof window === "undefined" || !window.location || !window.history?.replaceState) return;
  try {
    const u = new URL(window.location.href);
    let changed = false;
    if (u.searchParams.has("token")) {
      u.searchParams.delete("token");
      changed = true;
    }
    if (u.hash && u.hash.includes("token=")) {
      const cleaned = u.hash
        .replace(/^#/, "")
        .split("&")
        .filter((p) => p && !p.startsWith("token="))
        .join("&");
      u.hash = cleaned ? `#${cleaned}` : "";
      changed = true;
    }
    if (changed) {
      window.history.replaceState(window.history.state, "", u.toString());
    }
  } catch {
    // Non-fatal on restricted environments
  }
}
