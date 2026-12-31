import assert from "node:assert/strict";
import fs from "node:fs";
import path from "node:path";
import test from "node:test";
import { fileURLToPath } from "node:url";

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const root = path.resolve(__dirname, "..");

function read(rel) {
  return fs.readFileSync(path.join(root, rel), "utf8");
}

test("PolicyHistoryCard displays effective dates, legacy mode, and policy history timeline", () => {
  const src = read("src/components/PolicyHistoryCard.tsx");
  assert.match(src, /policy-history-card/);
  assert.match(src, /\/org-admin\/attendance-policy\/history/);
  assert.match(src, /policy-effective-summary/);
  assert.match(src, /Before Effective Date \(Legacy\)/);
  assert.match(src, /Effective from:/);
});

test("OvertimeApprovalsPanel includes effective date, legacy mode, unsaved warning, cancel, and confirmation summary", () => {
  const src = read("src/components/OvertimeApprovalsPanel.tsx");
  assert.match(src, /ot-effective-from-input/);
  assert.match(src, /legacy_overtime_payout_mode/);
  assert.match(src, /ot-unsaved-banner/);
  assert.match(src, /ot-confirm-summary/);
  assert.match(src, /confirm-save-overtime-policy-btn/);
  assert.match(src, /discard-overtime-policy-btn/);
  assert.match(src, /Confirm Payroll-Affecting Policy Change/);
});

test("CompOffManagementPanel includes unsaved warning, cancel, and confirmation summary", () => {
  const src = read("src/components/CompOffManagementPanel.tsx");
  assert.match(src, /comp-off-unsaved-banner/);
  assert.match(src, /comp-off-confirm-summary/);
  assert.match(src, /confirm-save-comp-off-policy-btn/);
  assert.match(src, /discard-comp-off-policy-btn/);
});

test("OrgAdminPortal renders Institutional Policy Hub and mounts PolicyHistoryCard", () => {
  const src = read("app/org-admin.tsx");
  assert.match(src, /institutional-policy-hub-nav/);
  assert.match(src, /import \{ PolicyHistoryCard \} from "@\/src\/components\/PolicyHistoryCard"/);
  assert.match(src, /<PolicyHistoryCard policy=\{attPolicyQ\.data\} \/>/);
});
