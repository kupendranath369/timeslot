import assert from "node:assert/strict";
import fs from "node:fs";
import path from "node:path";
import test from "node:test";
import ts from "typescript";

const helperPath = path.resolve("src/utils/punch-safety.ts");
const src = fs.readFileSync(helperPath, "utf8");
const { outputText } = ts.transpileModule(src, {
  compilerOptions: { module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2020 },
});
const mod = { exports: {} };
new Function("exports", "module", outputText)(mod.exports, mod);

const {
  PENDING_PUNCH_TTL_MS,
  shouldPreservePunchRequestId,
  shouldReconcileAttendanceAfterError,
  resolvePunchRequestId,
  tryAcquirePunchLock,
  releasePunchLock,
} = mod.exports;

test("preserves request_id on HTTP 408, network drop (0/undefined), and 5xx", () => {
  for (const status of [undefined, null, 0, 408, 500, 502, 503, 504]) {
    assert.equal(shouldPreservePunchRequestId(status), true, `Expected preserve=true for status=${status}`);
  }
});

test("clears request_id on deterministic non-408 4xx responses", () => {
  for (const status of [400, 401, 403, 404, 409, 422, 429]) {
    assert.equal(shouldPreservePunchRequestId(status), false, `Expected preserve=false for status=${status}`);
  }
});

test("reconciles dashboard/attendance cache on ambiguous and state-conflict errors", () => {
  for (const status of [undefined, 0, 400, 408, 409, 500, 503]) {
    assert.equal(shouldReconcileAttendanceAfterError(status), true, `Expected reconcile=true for status=${status}`);
  }
  assert.equal(shouldReconcileAttendanceAfterError(403), false);
});

test("reuses pending request_id only for matching action within TTL", () => {
  let seq = 0;
  const gen = () => `req_${++seq}`;
  const t0 = 1_700_000_000_000;

  const first = resolvePunchRequestId(null, "in", t0, gen);
  assert.equal(first.requestId, "req_1");
  assert.equal(first.action, "in");

  // Retry after 408 timeout for same action="in" reuses exact request_id
  const retry = resolvePunchRequestId(first, "in", t0 + 15_000, gen);
  assert.equal(retry.requestId, "req_1");
  assert.equal(retry.action, "in");

  // Different action ("out") NEVER reuses Punch In request_id
  const outAttempt = resolvePunchRequestId(first, "out", t0 + 15_000, gen);
  assert.equal(outAttempt.requestId, "req_2");
  assert.equal(outAttempt.action, "out");

  // Expired pending attempt generates a fresh request_id
  const expired = resolvePunchRequestId(first, "in", t0 + PENDING_PUNCH_TTL_MS + 1, gen);
  assert.equal(expired.requestId, "req_3");
});

test("synchronous submission lock blocks same-frame double-taps", () => {
  const lockRef = { current: false };
  assert.equal(tryAcquirePunchLock(lockRef), true);
  assert.equal(tryAcquirePunchLock(lockRef), false);
  releasePunchLock(lockRef);
  assert.equal(tryAcquirePunchLock(lockRef), true);
});
