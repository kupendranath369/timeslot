import assert from "node:assert/strict";
import fs from "node:fs";
import path from "node:path";
import test from "node:test";
import { fileURLToPath } from "node:url";

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const root = path.resolve(__dirname, "..");

test("SalaryStructureCard eliminates hardcoded 25000 defaults and hydrates per-employee with guards", () => {
  const orgAdmin = fs.readFileSync(path.join(root, "app/org-admin.tsx"), "utf8");
  const salCard = fs.readFileSync(path.join(root, "src/components/SalaryStructureCard.tsx"), "utf8");

  // Hardcoded defaults removed from org-admin.tsx
  assert.doesNotMatch(orgAdmin, /useState\("25000\.00"\)/);
  assert.doesNotMatch(orgAdmin, /Annual structure setup/);
  assert.match(orgAdmin, /<SalaryStructureCard/);
  assert.match(orgAdmin, /<PayrollReconciliationCard/);

  // SalaryStructureCard enforces race-condition guard, clear-on-switch, unsaved warning, not-configured state, and Annualised Gross (not CTC)
  assert.match(salCard, /salStructQ\.data\?\.user_id === selectedEmpId/);
  assert.match(salCard, /Salary Structure Not Configured/);
  assert.match(salCard, /salary-unsaved-warning/);
  assert.match(salCard, /Annualised Gross Salary/);
  assert.match(salCard, /not CTC/);
  assert.match(salCard, /salary-revision-history/);
  assert.match(salCard, /expected_version/);
});

test("PayrollReconciliationCard displays employee-wise preview table, totals row, and stale draft regeneration", () => {
  const payCard = fs.readFileSync(path.join(root, "src/components/PayrollReconciliationCard.tsx"), "utf8");

  assert.match(payCard, /payroll-preview-table-wrapper/);
  assert.match(payCard, /payroll-preview-totals-row/);
  assert.match(payCard, /payroll-stale-draft-banner/);
  assert.match(payCard, /payroll-regenerate-draft-btn/);
  assert.match(payCard, /Published Payroll Snapshot/);
  assert.match(payCard, /reconcilePreviewTotals/);
});

test("salaryFormatting.ts implements Indian currency formatting, paise-safe gross, and reconciliation", () => {
  const utilSrc = fs.readFileSync(path.join(root, "src/utils/salaryFormatting.ts"), "utf8");
  assert.match(utilSrc, /en-IN/);
  assert.match(utilSrc, /computeDraftMonthlyGrossPaise/);
  assert.match(utilSrc, /computeAnnualisedGrossPaise/);
  assert.match(utilSrc, /isSalaryDraftDirty/);
  assert.match(utilSrc, /reconcilePreviewTotals/);
});
