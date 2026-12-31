import assert from "node:assert/strict";
import fs from "node:fs";
import path from "node:path";
import test from "node:test";
import { fileURLToPath } from "node:url";

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const root = path.resolve(__dirname, "..");

test("SalaryStructureCard provides Employee Salary Dashboard, Mode A/B entry, custom allowances, and save confirmation", () => {
  const salCard = fs.readFileSync(path.join(root, "src/components/SalaryStructureCard.tsx"), "utf8");
  const payCard = fs.readFileSync(path.join(root, "src/components/PayrollReconciliationCard.tsx"), "utf8");
  const utilSrc = fs.readFileSync(path.join(root, "src/utils/salaryFormatting.ts"), "utf8");

  assert.match(salCard, /salary-dashboard-summary-cards/);
  assert.match(salCard, /salary-dashboard-filters/);
  assert.match(salCard, /salary-dashboard-table/);
  assert.match(salCard, /salary-entry-mode-selector/);
  assert.match(salCard, /salary-mode-a-panel/);
  assert.match(salCard, /additional-allowances-section/);
  assert.match(salCard, /salary-save-confirmation-box/);
  assert.match(salCard, /salary-adopt-legacy-btn/);
  assert.match(salCard, /Salary Not Configured/);

  assert.match(payCard, /payroll-missing-salary-warning/);
  assert.match(utilSrc, /applyBreakupTemplateToGross/);
});
