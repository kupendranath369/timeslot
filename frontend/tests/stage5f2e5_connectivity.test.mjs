import test from "node:test";
import assert from "node:assert/strict";
import fs from "node:fs";
import path from "node:path";

const FRONTEND_ROOT = path.resolve(import.meta.dirname, "..");

// Import pure TypeScript connectivity module directly (Node 26 native TS stripping!)
const connMod = await import("../src/utils/connectivity.ts");
const {
  ConnectivityManager,
  RETRY_BACKOFF_MS,
  computeBackoffWithJitterMs,
  getFriendlyNetworkError,
  parseRetryAfterMs,
  validateHealthPayload,
} = connMod;

function makeResponse(status, body, headers = {}) {
  const lower = Object.fromEntries(Object.entries(headers).map(([k, v]) => [k.toLowerCase(), v]));
  return {
    status,
    ok: status >= 200 && status < 300,
    headers: { get: (k) => lower[k.toLowerCase()] ?? null },
    text: async () => body,
  };
}

test("1. Backend available immediately transitions to CONNECTED with zero retries", async () => {
  let calls = 0;
  const mgr = new ConnectivityManager({
    healthUrl: "http://test/api/health",
    isDeviceOnline: () => true,
    fetchImpl: async () => {
      calls += 1;
      return makeResponse(200, JSON.stringify({ status: "ok", database: "connected" }), { "content-type": "application/json" });
    },
  });
  const ok = await mgr.checkHealth();
  assert.equal(ok, true);
  assert.equal(calls, 1);
  // First connect from INITIALIZING -> CONNECTING -> RECOVERING -> CONNECTED
  assert.ok(["RECOVERING", "CONNECTED"].includes(mgr.getSnapshot().state));
  mgr.destroy();
});

test("2. Cold start (30-60s) escalates message after 8s, uses bounded backoff with jitter, and recovers", async () => {
  let fakeNow = 1_000_000;
  let healthCalls = 0;
  let recoveredCount = 0;
  const mgr = new ConnectivityManager({
    healthUrl: "http://test/api/health",
    isDeviceOnline: () => true,
    nowFn: () => fakeNow,
    randomFn: () => 0.5,
    fetchImpl: async () => {
      healthCalls += 1;
      if (healthCalls === 1) return makeResponse(502, "<html>Starting...</html>", { "content-type": "text/html" });
      return makeResponse(200, JSON.stringify({ status: "ok", database: "connected" }), { "content-type": "application/json" });
    },
  });
  mgr.onRecovered(() => { recoveredCount += 1; });

  // Verify bounded backoff intervals: 2s, 4s, 8s, 15s, 30s (+10% jitter at random=0.5)
  assert.deepEqual(Array.from(RETRY_BACKOFF_MS), [2000, 4000, 8000, 15000, 30000]);
  assert.equal(computeBackoffWithJitterMs(0, null, () => 0.5), 2200);
  assert.equal(computeBackoffWithJitterMs(4, null, () => 0.5), 33000);
  assert.equal(computeBackoffWithJitterMs(99, null, () => 0.0), 30000);

  const ok1 = await mgr.checkHealth();
  assert.equal(ok1, false);
  assert.equal(mgr.getSnapshot().state, "CONNECTING");
  assert.equal(mgr.getSnapshot().message, "Connecting to Clock-In…");

  // Advance clock by 12s -> escalates copy without false offline
  fakeNow += 12_000;
  assert.equal(mgr.getSnapshot().takingLonger, true);
  assert.equal(mgr.getSnapshot().message, "Taking a little longer than usual…");

  // Backend finishes waking up
  const ok2 = await mgr.checkHealth({ manual: true });
  assert.equal(ok2, true);
  assert.equal(mgr.getSnapshot().state, "RECOVERING");
  assert.equal(mgr.getSnapshot().message, "Connection restored");
  assert.equal(recoveredCount, 1);
  mgr.destroy();
});

test("3. Device offline vs internet restoration transitions cleanly", async () => {
  let online = false;
  const mgr = new ConnectivityManager({
    healthUrl: "http://test/api/health",
    isDeviceOnline: () => online,
    fetchImpl: async () => makeResponse(200, JSON.stringify({ status: "ok", database: "connected" }), { "content-type": "application/json" }),
  });
  assert.equal(mgr.getSnapshot().state, "OFFLINE");
  assert.match(getFriendlyNetworkError(0, false), /offline/i);
  // While online, network fetch error must NOT claim user is offline!
  assert.doesNotMatch(getFriendlyNetworkError(0, true), /You're offline/i);

  online = true;
  mgr.setDeviceOnline(true);
  await new Promise((r) => setTimeout(r, 30));
  assert.equal(mgr.getSnapshot().state, "RECOVERING");
  mgr.destroy();
});

test("4. Slow network & HTTP 408 never misclassify as OFFLINE", () => {
  const mgr = new ConnectivityManager({ healthUrl: "http://test/api/health", isDeviceOnline: () => true });
  mgr.reportApiOutcome({ ok: true, status: 200, durationMs: 4500 });
  assert.equal(mgr.getSnapshot().state, "SLOW_CONNECTION");

  mgr.reportApiOutcome({ ok: false, status: 408, durationMs: 45000 });
  assert.equal(mgr.getSnapshot().state, "SLOW_CONNECTION");
  assert.notEqual(mgr.getSnapshot().state, "OFFLINE");
  mgr.destroy();
});

test("5. HTTP 429 Retry-After, 500/502/503/504, invalid JSON, and HTML loading pages handled safely", () => {
  assert.equal(parseRetryAfterMs("12"), 12_000);
  assert.equal(parseRetryAfterMs("500"), 120_000); // clamped
  assert.equal(validateHealthPayload(200, "text/html", "<!DOCTYPE html><html>Booting</html>").ok, false);
  assert.equal(validateHealthPayload(200, "application/json", "not json").ok, false);
  assert.equal(validateHealthPayload(200, "application/json", JSON.stringify({ status: "degraded" })).ok, false);
  assert.equal(validateHealthPayload(200, "application/json", JSON.stringify({ status: "ok", database: "disconnected" })).ok, false);
  assert.equal(validateHealthPayload(503, "application/json", JSON.stringify({ status: "ok" })).ok, false);
  assert.equal(validateHealthPayload(200, "application/json", JSON.stringify({ status: "ok", database: "connected" })).ok, true);

  for (const st of [429, 500, 502, 503, 504]) {
    const mgr = new ConnectivityManager({ healthUrl: "http://test/api/health", isDeviceOnline: () => true });
    mgr.reportApiOutcome({ ok: false, status: st, durationMs: 200, retryAfterHeader: st === 429 ? "7" : null });
    assert.equal(mgr.getSnapshot().state, "CONNECTING");
    assert.equal(mgr.getSnapshot().lastErrorStatus, st);
    mgr.destroy();
  }
});

test("6. Expired auth session (401/403) proves backend IS reachable and does not mark offline", () => {
  const mgr = new ConnectivityManager({ healthUrl: "http://test/api/health", isDeviceOnline: () => true });
  mgr.reportApiOutcome({ ok: false, status: 401, durationMs: 120 });
  assert.equal(mgr.getSnapshot().state, "CONNECTED");
  mgr.destroy();
});

test("7. Simultaneous health checks deduplicate to a single inflight fetch and background pauses retries", async () => {
  let calls = 0;
  const mgr = new ConnectivityManager({
    healthUrl: "http://test/api/health",
    isDeviceOnline: () => true,
    fetchImpl: async () => {
      calls += 1;
      await new Promise((r) => setTimeout(r, 40));
      return makeResponse(503, "unavailable", { "content-type": "text/plain" });
    },
  });
  await Promise.all([mgr.checkHealth(), mgr.checkHealth(), mgr.checkHealth()]);
  assert.equal(calls, 1);

  // Backgrounding cancels pending retry timer
  mgr.setBackgrounded(true);
  assert.equal(mgr.getSnapshot().nextRetryInSec, null);
  mgr.destroy();
});

test("8. Attendance & auth safety invariants preserved across OfflineBanner, query-client, api, and auth", () => {
  const bannerSrc = fs.readFileSync(path.join(FRONTEND_ROOT, "src/components/OfflineBanner.tsx"), "utf8");
  assert.doesNotMatch(bannerSrc, /\/attendance\/offline-sync/);
  assert.doesNotMatch(bannerSrc, /clockin_offline_queue/);
  assert.match(bannerSrc, /connectivity-retry-btn/);

  const qcSrc = fs.readFileSync(path.join(FRONTEND_ROOT, "src/query-client.ts"), "utf8");
  assert.match(qcSrc, /mutations:\s*\{[\s\S]*retry:\s*false/);

  const authSrc = fs.readFileSync(path.join(FRONTEND_ROOT, "src/auth.tsx"), "utf8");
  assert.match(authSrc, /connectivity\.onRecovered/);

  const apiSrc = fs.readFileSync(path.join(FRONTEND_ROOT, "src/api.ts"), "utf8");
  assert.match(apiSrc, /connectivity\.reportApiOutcome/);
  assert.match(apiSrc, /getFriendlyNetworkError/);

  // Root layout mounts OfflineBanner globally so /login, /org-admin, /super-admin, and offline launch show status
  const rootLayoutSrc = fs.readFileSync(path.join(FRONTEND_ROOT, "app/_layout.tsx"), "utf8");
  assert.match(rootLayoutSrc, /<OfflineBanner\s*\/>/);
});
