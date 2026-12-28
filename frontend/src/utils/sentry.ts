/**
 * Clock-In Privacy-Strict Frontend Sentry Error-Only Integration (Stage 5B.2B).
 *
 * Compatible with Expo React Native (iOS/Android) AND Expo Web (Firebase Hosting).
 * - Controlled exclusively via EXPO_PUBLIC_SENTRY_ENABLED and EXPO_PUBLIC_SENTRY_DSN.
 * - Disabled by default; never hardcodes credentials; uses a separate frontend Sentry project.
 * - Error monitoring ONLY: no session replay, no performance tracing, no profiling,
 *   no automatic screenshots, no user PII, no request bodies/cookies/auth headers.
 * - Scrubs tokens, passwords, GPS coordinates, photos/selfies, salary, banking, PAN/UAN,
 *   and attendance data before transmission.
 * - Fails open safely: initialization or transport errors never crash the application.
 */

export type FrontendSentryStatus =
  | "Configured"
  | "Disabled"
  | "Not configured"
  | "Invalid DSN"
  | "Initialization failed";

export interface ParsedSentryDsn {
  protocol: "https" | "http";
  publicKey: string;
  host: string;
  projectId: string;
  envelopeUrl: string;
}

export interface FrontendSentryTransport {
  sendEnvelope: (url: string, envelopeBody: string) => Promise<boolean> | boolean;
}

export interface FrontendSentryEvent {
  event_id: string;
  timestamp: number;
  platform: "javascript";
  level: "error";
  environment: string;
  sdk: { name: string; version: string };
  exception?: {
    values: {
      type: string;
      value: string;
      stacktrace?: { frames: { filename: string; function?: string }[] };
    }[];
  };
  tags?: Record<string, string>;
  extra?: Record<string, unknown>;
}

const SENSITIVE_KEY_TERMS = [
  "password",
  "passwd",
  "pwd",
  "token",
  "reset_token",
  "otp",
  "verification_code",
  "secret",
  "auth",
  "cookie",
  "jwt",
  "api_key",
  "apikey",
  "dsn",
  "biometric",
  "pan",
  "uan",
  "bank",
  "account_number",
  "acct",
  "ifsc",
  "salary",
  "gross",
  "net_pay",
  "basic",
  "hra",
  "tds",
  "ctc",
  "deduction",
  "earning",
  "payslip",
  "payroll",
  "email",
  "phone",
  "mobile",
  "employee_name",
  "emp_name",
  "full_name",
  "employee_code",
  "emp_id",
  "employee_id",
  "user_id",
  "address",
  "dob",
  "date_of_birth",
  "lat",
  "lng",
  "latitude",
  "longitude",
  "coord",
  "location",
  "gps",
  "photo",
  "avatar",
  "selfie",
  "document",
  "file_url",
  "base64",
  "punch_in",
  "punch_out",
  "attendance",
] as const;

const VALUE_SCRUB_PATTERNS: [RegExp, string][] = [
  [/mongodb(?:\+srv)?:\/\/[^\s'"<>]+/gi, "[DB_URI_REDACTED]"],
  [/https?:\/\/[^@\s'"<>:]+:[^@\s'"<>]+@[^\s'"<>]+/gi, "[CREDENTIAL_URL_REDACTED]"],
  [/([?&#](?:token|reset_token|otp|verification_code|code|session_id|id_token)=)[^&#\s'"]+/gi, "$1[REDACTED]"],
  [/data:(?:image|application)\/[A-Za-z0-9.+-]+;base64,[A-Za-z0-9+/=]+/gi, "[MEDIA_REDACTED]"],
  [/enc:v1:[A-Za-z0-9_\-=]+/g, "[CIPHERTEXT_REDACTED]"],
  [/\bBearer\s+[A-Za-z0-9._\-]+/gi, "Bearer [REDACTED]"],
  [/\beyJ[A-Za-z0-9_\-]{8,}\.eyJ[A-Za-z0-9_\-]{8,}\.[A-Za-z0-9_\-]{8,}\b/g, "[JWT_REDACTED]"],
  [/(?:₹|INR|Rs\.?)\s?[\d,]+(?:\.\d+)?/gi, "[AMOUNT_REDACTED]"],
  [
    /((?:[A-Za-z0-9_]*_)?(?:password|passwd|secret|token|api_key|pan|uan|account_number|ifsc|bank_account|salary|net_pay|gross|ctc|employee_name|emp_name|employee_code|emp_id|employee_id|user_id|phone|mobile|email|photo|selfie|document|punch_in|punch_out)\b["']?\s*[:=]\s*["']?)([^,"'\s}\]]+)/gi,
    "$1[REDACTED]",
  ],
  [/(\b(?:lat|lng|latitude|longitude)\b["']?\s*[:=]\s*["']?)(-?\d{1,3}\.\d+)/gi, "$1[GPS_REDACTED]"],
  [/(?<!\d)-?(?:[1-8]?\d\.\d{3,8})\s*,\s*-?(?:1[0-7]\d|\d{1,2})\.\d{3,8}(?!\d)/g, "[GPS_REDACTED]"],
  [/\b[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,}\b/g, "[EMAIL_REDACTED]"],
  [/\b[A-Z]{5}[0-9]{4}[A-Z]\b/g, "[PAN_REDACTED]"],
  [/\b[A-Z]{4}0[A-Z0-9]{6}\b/g, "[IFSC_REDACTED]"],
  [/(?:\+91[\-\s]?|(?<!\d))[6-9]\d{9}\b/g, "[PHONE_REDACTED]"],
  [/\b\d{12,18}\b/g, "[NUMBER_REDACTED]"],
  [/\/(?:api\/)?(?:files|me\/photo|uploads|avatars|receipts)\/[^\s'"?]+/gi, "[FILE_PATH_REDACTED]"],
];

let activeDsn: ParsedSentryDsn | null = null;
let activeEnv = "production";
let activeTransport: FrontendSentryTransport | null = null;
let lastErrorCode: "InvalidDsn" | "InitError" | null = null;
let hooksRegistered = false;

function isTruthy(val?: string | null): boolean {
  const s = String(val ?? "").trim().toLowerCase();
  return s === "1" || s === "true" || s === "yes" || s === "on";
}

export function normalizeSentryDsn(raw?: string | null): string {
  let s = String(raw ?? "").trim();
  if (s.length >= 2 && s[0] === s[s.length - 1] && (s[0] === '"' || s[0] === "'")) {
    s = s.slice(1, -1).trim();
  }
  return s;
}

export function parseSentryDsn(raw?: string | null): { parsed: ParsedSentryDsn | null; error: "InvalidDsn" | null } {
  const dsn = normalizeSentryDsn(raw);
  if (!dsn) return { parsed: null, error: null };
  if (/^[A-Za-z_][A-Za-z0-9_]*=/.test(dsn) || /\s/.test(dsn)) {
    return { parsed: null, error: "InvalidDsn" };
  }
  try {
    const u = new URL(dsn);
    if (u.protocol !== "https:" && u.protocol !== "http:") {
      return { parsed: null, error: "InvalidDsn" };
    }
    const publicKey = (u.username || "").trim();
    const host = (u.host || "").trim();
    const parts = (u.pathname || "").split("/").filter(Boolean);
    const projectId = parts.length > 0 ? parts[parts.length - 1] : "";
    if (!publicKey || !host || !/^\d+$/.test(projectId)) {
      return { parsed: null, error: "InvalidDsn" };
    }
    const protocol = u.protocol === "http:" ? "http" : "https";
    return {
      parsed: {
        protocol,
        publicKey,
        host,
        projectId,
        envelopeUrl: `${protocol}://${host}/api/${projectId}/envelope/`,
      },
      error: null,
    };
  } catch {
    return { parsed: null, error: "InvalidDsn" };
  }
}

export function scrubFrontendText(input: unknown): string {
  let text = String(input ?? "");
  for (const [pattern, replacement] of VALUE_SCRUB_PATTERNS) {
    text = text.replace(pattern, replacement);
  }
  return text.slice(0, 1000);
}

function isSensitiveKey(key: string): boolean {
  const lk = key.toLowerCase();
  return SENSITIVE_KEY_TERMS.some((term) => lk.includes(term));
}

export function scrubFrontendObject(obj: unknown, depth = 0): unknown {
  if (depth > 8) return "[TRUNCATED]";
  if (typeof obj === "string") return scrubFrontendText(obj);
  if (Array.isArray(obj)) return obj.map((item) => scrubFrontendObject(item, depth + 1));
  if (obj && typeof obj === "object") {
    const out: Record<string, unknown> = {};
    for (const [k, v] of Object.entries(obj as Record<string, unknown>)) {
      if (isSensitiveKey(k)) {
        out[k] = "[REDACTED]";
      } else {
        out[k] = scrubFrontendObject(v, depth + 1);
      }
    }
    return out;
  }
  return obj;
}

function generateEventId(): string {
  let out = "";
  const hex = "0123456789abcdef";
  for (let i = 0; i < 32; i++) {
    out += hex[Math.floor(Math.random() * 16)];
  }
  return out;
}

export function buildSanitizedSentryEvent(
  error: unknown,
  context?: { source?: string; extra?: Record<string, unknown> },
): FrontendSentryEvent {
  const errObj = error instanceof Error ? error : new Error(String(error ?? "Unknown error"));
  const safeType = scrubFrontendText(errObj.name || "Error").slice(0, 80);
  const safeValue = scrubFrontendText(errObj.message || "Unhandled frontend error");

  // Keep only sanitized filenames/function names; never include local variables or full file paths with tokens
  const frames: { filename: string; function?: string }[] = [];
  if (typeof errObj.stack === "string") {
    const lines = errObj.stack.split("\n").slice(1, 15);
    for (const ln of lines) {
      const cleaned = scrubFrontendText(ln.trim()).slice(0, 180);
      if (cleaned) frames.push({ filename: cleaned });
    }
  }

  const safeExtra = context?.extra
    ? (scrubFrontendObject(context.extra) as Record<string, unknown>)
    : undefined;

  return {
    event_id: generateEventId(),
    timestamp: Math.floor(Date.now() / 1000),
    platform: "javascript",
    level: "error",
    environment: activeEnv,
    sdk: { name: "clockin.frontend.error-only", version: "1.0.0" },
    exception: {
      values: [
        {
          type: safeType,
          value: safeValue,
          ...(frames.length > 0 ? { stacktrace: { frames } } : {}),
        },
      ],
    },
    tags: {
      source: scrubFrontendText(context?.source || "frontend").slice(0, 40),
      replay: "disabled",
      tracing: "disabled",
    },
    ...(safeExtra ? { extra: safeExtra } : {}),
  };
}

function serializeEnvelope(dsn: ParsedSentryDsn, event: FrontendSentryEvent): string {
  const header = JSON.stringify({
    event_id: event.event_id,
    dsn: `${dsn.protocol}://${dsn.publicKey}@${dsn.host}/${dsn.projectId}`,
    sdk: event.sdk,
  });
  const itemHeader = JSON.stringify({ type: "event", content_type: "application/json" });
  const payload = JSON.stringify(event);
  return `${header}\n${itemHeader}\n${payload}`;
}

const defaultFetchTransport: FrontendSentryTransport = {
  async sendEnvelope(url: string, envelopeBody: string): Promise<boolean> {
    if (typeof fetch !== "function") return false;
    try {
      const resp = await fetch(url, {
        method: "POST",
        credentials: "omit",
        referrerPolicy: "no-referrer",
        headers: { "Content-Type": "application/x-sentry-envelope" },
        body: envelopeBody,
      });
      return resp.ok;
    } catch {
      return false;
    }
  },
};

export function getFrontendSentryStatus(env?: {
  enabled?: string;
  dsn?: string;
}): FrontendSentryStatus {
  if (activeDsn) return "Configured";
  const rawDsn = normalizeSentryDsn(
    env?.dsn !== undefined ? env.dsn : process.env.EXPO_PUBLIC_SENTRY_DSN,
  );
  const rawEnabled =
    env?.enabled !== undefined ? env.enabled : process.env.EXPO_PUBLIC_SENTRY_ENABLED;
  if (!rawDsn) return "Not configured";
  if (!isTruthy(rawEnabled)) return "Disabled";
  if (lastErrorCode === "InvalidDsn") return "Invalid DSN";
  const { error } = parseSentryDsn(rawDsn);
  if (error === "InvalidDsn") return "Invalid DSN";
  return "Initialization failed";
}

export function resetFrontendSentryForTests(): void {
  activeDsn = null;
  activeTransport = null;
  lastErrorCode = null;
}

export function initFrontendSentry(options?: {
  enabled?: string;
  dsn?: string;
  environment?: string;
  transport?: FrontendSentryTransport;
  registerGlobalHandlers?: boolean;
}): boolean {
  activeDsn = null;
  activeTransport = null;
  lastErrorCode = null;

  try {
    const rawEnabled =
      options?.enabled !== undefined ? options.enabled : process.env.EXPO_PUBLIC_SENTRY_ENABLED;
    const rawDsn =
      options?.dsn !== undefined ? options.dsn : process.env.EXPO_PUBLIC_SENTRY_DSN;

    if (!isTruthy(rawEnabled) || !normalizeSentryDsn(rawDsn)) {
      return false;
    }

    const { parsed, error } = parseSentryDsn(rawDsn);
    if (error || !parsed) {
      lastErrorCode = "InvalidDsn";
      return false;
    }

    activeDsn = parsed;
    activeEnv =
      (options?.environment || process.env.EXPO_PUBLIC_APP_ENV || "production").trim() ||
      "production";
    activeTransport = options?.transport ?? defaultFetchTransport;

    if (options?.registerGlobalHandlers !== false && !hooksRegistered) {
      hooksRegistered = true;
      if (typeof window !== "undefined" && typeof window.addEventListener === "function") {
        window.addEventListener("error", (ev: ErrorEvent) => {
          captureFrontendException(ev.error || ev.message || "Window error", {
            source: "window.error",
          });
        });
        window.addEventListener("unhandledrejection", (ev: PromiseRejectionEvent) => {
          captureFrontendException(ev.reason || "Unhandled promise rejection", {
            source: "window.unhandledrejection",
          });
        });
      }
    }
    return true;
  } catch {
    activeDsn = null;
    activeTransport = null;
    lastErrorCode = "InitError";
    return false;
  }
}

export function captureFrontendException(
  error: unknown,
  context?: { source?: string; extra?: Record<string, unknown> },
): boolean {
  if (!activeDsn || !activeTransport) return false;
  try {
    const event = buildSanitizedSentryEvent(error, context);
    const envelope = serializeEnvelope(activeDsn, event);
    const res = activeTransport.sendEnvelope(activeDsn.envelopeUrl, envelope);
    if (res && typeof (res as Promise<boolean>).catch === "function") {
      (res as Promise<boolean>).catch(() => {});
    }
    return true;
  } catch {
    return false;
  }
}
