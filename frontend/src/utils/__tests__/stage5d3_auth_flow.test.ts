/**
 * Stage 5D.3 — Frontend Employee Registration, Password Recovery & Privacy Unit Tests.
 */
import {
  applyOtpChange,
  classifyOtpError,
  extractResetTokenFromParams,
  FORGOT_PASSWORD_CONFIRMATION_MESSAGE,
  formatCountdown,
  isValidEmailFormat,
  isValidOtpFormat,
  MIN_PASSWORD_LENGTH,
  normalizeEmail,
  normalizeEmployeeId,
  normalizeOrgCode,
  OTP_EXPIRY_SECONDS,
  OTP_RESEND_COOLDOWN_SECONDS,
  REGISTER_CONFIRMATION_MESSAGE,
  sanitizeAuthErrorMessage,
  sanitizeOtpDigits,
  stripResetTokenFromWebUrl,
  validatePasswordPair,
} from "../auth-flow";
import { buildSanitizedSentryEvent, scrubFrontendObject, scrubFrontendText } from "../sentry";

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
};

function runTests(): void {
  let passed = 0;

  // 1. Constants & anti-enumeration messages
  assert.equal(OTP_EXPIRY_SECONDS, 600);
  assert.equal(OTP_RESEND_COOLDOWN_SECONDS, 60);
  assert.equal(MIN_PASSWORD_LENGTH, 10);
  assert.ok(REGISTER_CONFIRMATION_MESSAGE.includes("If your details match an eligible employee account"));
  assert.ok(FORGOT_PASSWORD_CONFIRMATION_MESSAGE.includes("If an eligible account matches your details"));
  passed++;

  // 2. Normalization & email validation
  assert.equal(normalizeOrgCode("  clockin "), "CLOCKIN");
  assert.equal(normalizeEmployeeId("  emp001 "), "EMP001");
  assert.equal(normalizeEmail("  Alice@College.EDU "), "alice@college.edu");
  assert.equal(isValidEmailFormat("alice@college.edu"), true);
  assert.equal(isValidEmailFormat("not-an-email"), false);
  passed++;

  // 3. OTP digit sanitization & 6-box paste/entry
  assert.equal(sanitizeOtpDigits("12-34 56ab78"), "123456");
  assert.equal(isValidOtpFormat("123456"), true);
  assert.equal(isValidOtpFormat("12345"), false);
  assert.equal(isValidOtpFormat("12345a"), false);

  const empty = ["", "", "", "", "", ""];
  const single = applyOtpChange(empty, 0, "4");
  assert.equal(single.digits.join(""), "4");
  assert.equal(single.nextIndex, 1);

  // Full 6-digit paste into box 2 overwrites from box 0
  const pasted = applyOtpChange(single.digits, 2, "987654");
  assert.equal(pasted.digits.join(""), "987654");
  assert.equal(pasted.nextIndex, 5);

  // Partial 3-digit paste starting at box 1
  const partial = applyOtpChange(empty, 1, "321");
  assert.equal(partial.digits.join(""), "321");
  assert.equal(partial.digits[1], "3");
  assert.equal(partial.digits[2], "2");
  assert.equal(partial.digits[3], "1");
  assert.equal(partial.nextIndex, 4);
  passed++;

  // 4. Password validation (min 10 chars + match)
  const shortPw = validatePasswordPair("Short123!", "Short123!");
  assert.equal(shortPw.valid, false);
  assert.ok(shortPw.passwordError?.includes("10 characters"));

  const exact10Pw = validatePasswordPair("ValidPw10!", "ValidPw10!");
  assert.equal(exact10Pw.valid, true);
  assert.equal(exact10Pw.passwordError, null);
  assert.equal(exact10Pw.confirmError, null);

  const mismatchPw = validatePasswordPair("ValidPassword123!", "DifferentPassword!");
  assert.equal(mismatchPw.valid, false);
  assert.equal(mismatchPw.passwordError, null);
  assert.equal(mismatchPw.confirmError, "Passwords do not match.");

  const validPw = validatePasswordPair("ValidPassword123!", "ValidPassword123!");
  assert.equal(validPw.valid, true);
  assert.equal(validPw.passwordError, null);
  assert.equal(validPw.confirmError, null);
  passed++;

  // 5. Countdown formatting
  assert.equal(formatCountdown(600), "10:00");
  assert.equal(formatCountdown(65), "01:05");
  assert.equal(formatCountdown(0), "00:00");
  assert.equal(formatCountdown(-5), "00:00");
  passed++;

  // 6. OTP error classification & error sanitization
  assert.equal(classifyOtpError({ status: 400, message: "Verification code has expired." }).kind, "expired");
  assert.equal(
    classifyOtpError({ status: 400, message: "Verification code has been invalidated after 5 incorrect attempts." }).kind,
    "exhausted",
  );
  assert.equal(classifyOtpError({ status: 400, message: "Invalid or already used verification code" }).kind, "invalid");
  assert.equal(classifyOtpError({ status: 429, message: "Too many attempts" }).kind, "rate_limited");

  const sanitized = sanitizeAuthErrorMessage(
    { status: 400, message: "Traceback: https://clock-in-a4d85.web.app/reset-password?token=SUPERSECRETTOKEN123456" },
    "Safe fallback message",
  );
  assert.equal(sanitized, "Safe fallback message");
  passed++;

  // 7. Reset token extraction & web URL scrubbing
  assert.equal(extractResetTokenFromParams("  tok_abc1234567890123  "), "tok_abc1234567890123");
  assert.equal(extractResetTokenFromParams(["tok_first_1234567890"]), "tok_first_1234567890");
  assert.equal(extractResetTokenFromParams(undefined), "");

  let replacedUrl = "";
  const origWindow = (globalThis as any).window;
  try {
    (globalThis as any).window = {
      location: { href: "https://clock-in-a4d85.web.app/reset-password?token=SECRET_RESET_TOKEN_999&src=email" },
      history: {
        state: {},
        replaceState: (_state: unknown, _title: string, url: string) => {
          replacedUrl = url;
        },
      },
    };
    stripResetTokenFromWebUrl();
    assert.ok(!replacedUrl.includes("SECRET_RESET_TOKEN_999"), "Token must be stripped from URL");
    assert.ok(replacedUrl.includes("src=email"), "Non-sensitive params preserved");
  } finally {
    (globalThis as any).window = origWindow;
  }
  passed++;

  // 8. Sentry scrubbing prevents reset tokens and OTPs from leaking
  const scrubbedUrl = scrubFrontendText(
    "Failed navigation to https://clock-in-a4d85.web.app/reset-password?token=LIVE_RESET_SECRET_1234567890",
  );
  assert.ok(!scrubbedUrl.includes("LIVE_RESET_SECRET_1234567890"), "Reset token query param must be scrubbed");

  const scrubbedObj = scrubFrontendObject({
    otp: "654321",
    verification_code: "654321",
    reset_token: "LIVE_RESET_SECRET_1234567890",
    safe_step: "step_2",
  }) as Record<string, unknown>;
  assert.equal(scrubbedObj.otp, "[REDACTED]");
  assert.equal(scrubbedObj.verification_code, "[REDACTED]");
  assert.equal(scrubbedObj.reset_token, "[REDACTED]");
  assert.equal(scrubbedObj.safe_step, "step_2");

  const ev = buildSanitizedSentryEvent(
    new Error("Error at /reset-password?token=VERY_SECRET_TOKEN_XYZ987654321"),
    { source: "reset-password", extra: { verification_code: "112233" } },
  );
  const serialized = JSON.stringify(ev);
  assert.ok(!serialized.includes("VERY_SECRET_TOKEN_XYZ987654321"));
  assert.ok(!serialized.includes("112233"));
  passed++;

  console.log(`Stage 5D.3 frontend auth flow tests: ${passed}/${passed} PASSED`);
}

runTests();
