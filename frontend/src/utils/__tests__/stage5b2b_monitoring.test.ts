/**
 * Stage 5B.2B — Isolated Frontend Monitoring & Privacy-Strict Sentry Automated Tests.
 * Uses synthetic DSNs and an in-memory mock transport (zero external network calls).
 */
import {
  classifyFailureState,
  formatAlertSubmissionNote,
  formatISTTimestamp,
  formatMonitoringFreshness,
  getMonitoringBadgeSeverity,
} from "../monitoring-helpers";
import {
  captureFrontendException,
  getFrontendSentryStatus,
  initFrontendSentry,
  parseSentryDsn,
  resetFrontendSentryForTests,
} from "../sentry";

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

const SYNTHETIC_DSN = "https://00000000000000000000000000000000@o0.ingest.sentry.invalid/42";

function runTests(): void {
  let passed = 0;
  const check = (name: string, fn: () => void) => {
    resetFrontendSentryForTests();
    fn();
    passed += 1;
    console.log(`PASS: ${name}`);
  };

  check("01. Disabled by default and missing config fallback", () => {
    assert.equal(initFrontendSentry({ enabled: undefined, dsn: SYNTHETIC_DSN, registerGlobalHandlers: false }), false);
    assert.equal(getFrontendSentryStatus({ enabled: "false", dsn: SYNTHETIC_DSN }), "Disabled");
    assert.equal(getFrontendSentryStatus({ enabled: "true", dsn: "" }), "Not configured");
    assert.equal(formatISTTimestamp(null), "Not configured");
    assert.equal(formatMonitoringFreshness(null), "Not configured");
    assert.equal(formatAlertSubmissionNote(null), "Not configured");
  });

  check("02. DSN validation: quotes, invalid prefixes, dashboard URL", () => {
    const q = parseSentryDsn(`"${SYNTHETIC_DSN}"`);
    assert.ok(q.parsed);
    assert.equal(q.error, null);
    assert.equal(q.parsed?.envelopeUrl, "https://o0.ingest.sentry.invalid/api/42/envelope/");

    assert.equal(parseSentryDsn(`EXPO_PUBLIC_SENTRY_DSN=${SYNTHETIC_DSN}`).error, "InvalidDsn");
    assert.equal(parseSentryDsn("https://sentry.io/organizations/acme/projects/clockin/").error, "InvalidDsn");

    assert.equal(
      initFrontendSentry({ enabled: "true", dsn: `EXPO_PUBLIC_SENTRY_DSN=${SYNTHETIC_DSN}`, registerGlobalHandlers: false }),
      false,
    );
    assert.equal(getFrontendSentryStatus({ enabled: "true", dsn: `EXPO_PUBLIC_SENTRY_DSN=${SYNTHETIC_DSN}` }), "Invalid DSN");
  });

  check("03. Privacy scrubbing removes tokens, passwords, GPS, photos, salary, banking & attendance", () => {
    const sent: { url: string; body: string }[] = [];
    const ok = initFrontendSentry({
      enabled: "true",
      dsn: `"${SYNTHETIC_DSN}"`,
      environment: "staging",
      registerGlobalHandlers: false,
      transport: {
        sendEnvelope(url, body) {
          sent.push({ url, body });
          return true;
        },
      },
    });
    assert.equal(ok, true);
    assert.equal(getFrontendSentryStatus({ enabled: "true", dsn: SYNTHETIC_DSN }), "Configured");

    const jwt = "eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiJ1Xzk5In0.SignatureToken12345";
    const selfie = "data:image/jpeg;base64,/9j/4AAQSkZJRgABAQAAAQABAAD";
    const captured = captureFrontendException(
      new Error(
        `Punch failed for emp_id=EMP99 email=priya@college.edu phone=+919876543210 ` +
          `PAN=ABCDE1234F UAN=100900112233 IFSC=SBIN0001234 salary=₹52,000 ` +
          `gps=12.9716, 77.5946 Bearer ${jwt} selfie=${selfie}`,
      ),
      {
        source: "ErrorBoundary",
        extra: {
          password: "SecretPassword#99",
          bank_details: { account_number: "00112233445566" },
          attendance: { punch_in: "09:00", lat: 12.9716, lng: 77.5946 },
          safe_tag: "ui_render",
        },
      },
    );
    assert.equal(captured, true);
    assert.equal(sent.length, 1);

    const payload = sent[0].body;
    for (const secret of [
      "EMP99",
      "priya@college.edu",
      "9876543210",
      "ABCDE1234F",
      "100900112233",
      "SBIN0001234",
      "52,000",
      "12.9716",
      "77.5946",
      jwt,
      "/9j/4AAQSkZJRg",
      "SecretPassword#99",
      "00112233445566",
    ]) {
      assert.equal(payload.includes(secret), false, `Sensitive data leaked: ${secret}`);
    }
    assert.ok(payload.includes('"replay":"disabled"'));
    assert.ok(payload.includes('"tracing":"disabled"'));
    assert.ok(payload.includes('"safe_tag":"ui_render"'));
  });

  check("04. Transport failure never crashes the app", () => {
    initFrontendSentry({
      enabled: "true",
      dsn: SYNTHETIC_DSN,
      registerGlobalHandlers: false,
      transport: {
        sendEnvelope() {
          throw new Error("Simulated network failure");
        },
      },
    });
    assert.equal(captureFrontendException(new Error("Synthetic error")), false);
  });

  check("05. Historical vs Active failure distinction", () => {
    assert.equal(classifyFailureState("2026-12-23T06:00:00Z", null), "none");
    assert.equal(classifyFailureState("2026-12-23T06:00:00Z", "2026-12-23T02:00:00Z"), "historical");
    assert.equal(classifyFailureState("2026-12-23T02:00:00Z", "2026-12-23T06:00:00Z"), "active");
    assert.equal(classifyFailureState(null, "2026-12-23T06:00:00Z"), "active");
  });

  check("06. Six-state scheduler badges, freshness, IST formatting & honest alert submission", () => {
    assert.equal(getMonitoringBadgeSeverity("Healthy"), "green");
    assert.equal(getMonitoringBadgeSeverity("Pending first run"), "amber");
    assert.equal(getMonitoringBadgeSeverity("Delayed"), "amber");
    assert.equal(getMonitoringBadgeSeverity("Failed"), "red");
    assert.equal(getMonitoringBadgeSeverity("Not configured"), "grey");
    assert.equal(getMonitoringBadgeSeverity("Monitoring unavailable"), "grey");
    assert.equal(getMonitoringBadgeSeverity("Configured"), "green");
    assert.equal(getMonitoringBadgeSeverity("Invalid DSN"), "red");
    assert.equal(getMonitoringBadgeSeverity("Initialization failed"), "red");

    assert.equal(formatMonitoringFreshness({ status: "fresh" }), "Fresh");
    assert.equal(formatMonitoringFreshness({ status: "cached", cache_age_seconds: 18.4 }), "Cached (18s ago)");
    assert.equal(formatMonitoringFreshness({ status: "unavailable" }), "Unavailable");

    const ist = formatISTTimestamp("2026-12-23T02:00:00Z");
    assert.ok(ist.includes("IST"), `Expected IST suffix, got: ${ist}`);

    const subNote = formatAlertSubmissionNote({ last_submission_status: "Submitted", delivery_confirmed: false });
    assert.ok(subNote.toLowerCase().includes("not confirmed"), `Must distinguish submission from delivery: ${subNote}`);
  });

  check("07. Disabled-mode sends zero events even when a valid DSN is supplied", () => {
    const sent: { url: string; body: string }[] = [];
    const ok = initFrontendSentry({
      enabled: "false",
      dsn: SYNTHETIC_DSN,
      environment: "staging",
      registerGlobalHandlers: false,
      transport: {
        sendEnvelope(url, body) {
          sent.push({ url, body });
          return true;
        },
      },
    });
    assert.equal(ok, false);
    assert.equal(getFrontendSentryStatus({ enabled: "false", dsn: SYNTHETIC_DSN }), "Disabled");
    assert.equal(captureFrontendException(new Error("Should not send")), false);
    assert.equal(sent.length, 0);
  });

  check("08. Firebase CSP allows exact Sentry ingest origin without broad wildcards and preserves security headers", () => {
    const cfg = require("../../../firebase.json") as {
      hosting: { headers: { source: string; headers: { key: string; value: string }[] }[] };
    };
    const allHeaders = cfg.hosting.headers.find((h) => h.source === "**")?.headers || [];
    const byKey = new Map<string, string>(
      allHeaders.map((h) => [h.key, h.value]),
    );
    assert.equal(byKey.get("X-Frame-Options"), "DENY");
    assert.equal(byKey.get("X-Content-Type-Options"), "nosniff");
    assert.equal(byKey.get("Referrer-Policy"), "strict-origin-when-cross-origin");
    assert.ok((byKey.get("Permissions-Policy") || "").includes("geolocation=(self)"));

    const csp = byKey.get("Content-Security-Policy") || "";
    const connectSrc = csp
      .split(";")
      .map((s) => s.trim())
      .find((s) => s.startsWith("connect-src ")) || "";
    assert.ok(connectSrc.includes("'self'"));
    assert.ok(connectSrc.includes("https://clockin-api-sg.onrender.com"));
    assert.ok(connectSrc.includes("https://*.r2.cloudflarestorage.com"));
    assert.ok(connectSrc.includes("https://o4512634516078592.ingest.de.sentry.io"));
    assert.equal(connectSrc.includes("*.sentry.io"), false, "Must not use broad *.sentry.io wildcard");
    assert.equal(connectSrc.includes("*.ingest.de.sentry.io"), false, "Must not use broad *.ingest.de.sentry.io wildcard");
  });

  console.log(`ALL_FRONTEND_TESTS_PASSED=${passed}`);
}

runTests();
