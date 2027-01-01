import assert from "node:assert/strict";
import fs from "node:fs";
import path from "node:path";
import test from "node:test";
import { fileURLToPath } from "node:url";
import ts from "typescript";

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const root = path.resolve(__dirname, "..");

async function loadSalaryFormatting() {
  const srcPath = path.join(root, "src/utils/salaryFormatting.ts");
  const src = fs.readFileSync(srcPath, "utf8");
  const { outputText } = ts.transpileModule(src, {
    compilerOptions: {
      module: ts.ModuleKind.ESNext,
      target: ts.ScriptTarget.ES2022,
    },
  });
  const dataUrl = `data:text/javascript;base64,${Buffer.from(outputText, "utf8").toString("base64")}`;
  return import(dataUrl);
}

test("getPayrollRunActionEligibility blocks Approve and Publish for unconfirmed mid-month revisions, without blocking full-month payroll", async () => {
  const mod = await loadSalaryFormatting();

  // Mid-month revision + unconfirmed policy -> Draft Approve blocked
  const midDraft = mod.getPayrollRunActionEligibility(
    {
      month: "2027-03",
      status: "draft",
      published: false,
      locked: false,
      unconfigured_employees_count: 0,
      mid_month_revision_employees_count: 1,
      mid_month_policy_confirmed: false,
      mid_month_policy_block_required: true,
    },
    { month: "2027-03", unconfigured_employees_count: 0, mid_month_policy_block_required: true, draft_diff_gross: 0 },
    true,
  );
  assert.equal(midDraft.canApprove, false);
  assert.match(midDraft.approveReason, /mid-month salary revision/i);

  // Already-approved run with unconfirmed mid-month policy -> Publish blocked
  const midApproved = mod.getPayrollRunActionEligibility(
    {
      month: "2027-03",
      status: "approved",
      published: false,
      locked: false,
      unconfigured_employees_count: 0,
      mid_month_policy_block_required: true,
    },
    { month: "2027-03", unconfigured_employees_count: 0, mid_month_policy_block_required: true, draft_diff_gross: 0 },
    true,
  );
  assert.equal(midApproved.canPublish, false);
  assert.match(midApproved.publishReason, /mid-month salary revision/i);

  // Full-month payroll (no mid-month revision) with unconfirmed policy -> NOT blocked
  const fullMonth = mod.getPayrollRunActionEligibility(
    {
      month: "2027-02",
      status: "draft",
      published: false,
      locked: false,
      unconfigured_employees_count: 0,
      mid_month_revision_employees_count: 0,
      mid_month_policy_confirmed: false,
      mid_month_policy_block_required: false,
    },
    { month: "2027-02", unconfigured_employees_count: 0, mid_month_policy_block_required: false, draft_diff_gross: 0 },
    true,
  );
  assert.equal(fullMonth.canApprove, true);
  assert.equal(fullMonth.approveReason, null);

  // Mid-month revision with CONFIRMED policy -> Approve allowed
  const confirmedMid = mod.getPayrollRunActionEligibility(
    {
      month: "2027-03",
      status: "draft",
      published: false,
      locked: false,
      unconfigured_employees_count: 0,
      mid_month_revision_employees_count: 1,
      mid_month_policy_confirmed: true,
      mid_month_policy_block_required: false,
    },
    { month: "2027-03", unconfigured_employees_count: 0, mid_month_policy_block_required: false, draft_diff_gross: 0 },
    true,
  );
  assert.equal(confirmedMid.canApprove, true);
  assert.equal(confirmedMid.approveReason, null);
});

test("PayrollReconciliationCard renders mid-month policy blocker banner and navigation to proration settings", () => {
  const src = fs.readFileSync(path.join(root, "src/components/PayrollReconciliationCard.tsx"), "utf8");
  assert.match(src, /payroll-mid-month-policy-block-banner/);
  assert.match(src, /payroll-open-proration-settings-btn/);
  assert.match(src, /Payroll approval is blocked because this month contains a mid-month salary revision/);
});
