import assert from "node:assert/strict";
import fs from "node:fs";
import path from "node:path";
import test from "node:test";
import { fileURLToPath } from "node:url";

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const root = path.resolve(__dirname, "..");

test("PayrollReconciliationCard renders proration policy controls and expandable multi-revision breakdown", () => {
  const payCard = fs.readFileSync(path.join(root, "src/components/PayrollReconciliationCard.tsx"), "utf8");
  const orgAdmin = fs.readFileSync(path.join(root, "app/org-admin.tsx"), "utf8");

  assert.match(payCard, /payroll-proration-policy-box/);
  assert.match(payCard, /proration-method-\$\{m\}/);
  assert.match(payCard, /proration-midmonth-confirm-toggle/);
  assert.match(payCard, /save-proration-policy-btn/);
  assert.match(payCard, /expand-breakdown-\$\{s\.employee_code\}/);
  assert.match(payCard, /breakdown-panel-\$\{s\.employee_code\}/);
  assert.match(payCard, /Period-by-Period Calculation Breakdown/);

  assert.match(orgAdmin, /\/payroll\/proration-policy/);
  assert.match(orgAdmin, /onSaveProrationPolicy=/);
});
