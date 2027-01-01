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

const BASE_DRAFT = {
  basic: "25000.00",
  hra: "10000.00",
  da: "2000.00",
  special_allowance: "3000.00",
  other_earnings: "0.00",
  additional_allowances: [
    { name: "Transport", amount: "1500.00", taxable: true },
    { name: "Books", amount: "500.00", taxable: false },
  ],
  effective_from: "2027-01-01",
  revision_reason: "Initial setup",
  epf_applicable: true,
  esi_applicable: false,
  pt_applicable: true,
};

test("hasMeaningfulSalaryChanges ignores reason-only edits, equivalent decimals, and reordered allowances", async () => {
  const mod = await loadSalaryFormatting();

  assert.equal(mod.hasMeaningfulSalaryChanges(BASE_DRAFT, BASE_DRAFT), false);

  // Reason-only edit must NOT count as meaningful change
  assert.equal(
    mod.hasMeaningfulSalaryChanges(
      { ...BASE_DRAFT, revision_reason: "Updated note only" },
      BASE_DRAFT,
    ),
    false,
  );
  assert.equal(
    mod.isSalaryDraftDirty({ ...BASE_DRAFT, revision_reason: "Updated note only" }, BASE_DRAFT),
    true,
  );

  // Equivalent decimal formatting and reordered allowances must NOT count as meaningful change
  assert.equal(
    mod.hasMeaningfulSalaryChanges(
      {
        ...BASE_DRAFT,
        basic: "25000",
        hra: "10000.0",
        additional_allowances: [
          { name: "Books", amount: "500", taxable: false },
          { name: "Transport", amount: "1500.00", taxable: true },
        ],
      },
      BASE_DRAFT,
    ),
    false,
  );
});

test("hasMeaningfulSalaryChanges detects zero-increment structural changes, taxability, effective date, and statutory flags", async () => {
  const mod = await loadSalaryFormatting();

  // Zero-increment structural change: +1000 Basic, -1000 HRA (same gross)
  assert.equal(
    mod.hasMeaningfulSalaryChanges(
      { ...BASE_DRAFT, basic: "26000.00", hra: "9000.00" },
      BASE_DRAFT,
    ),
    true,
  );

  // Allowance taxability toggle
  assert.equal(
    mod.hasMeaningfulSalaryChanges(
      {
        ...BASE_DRAFT,
        additional_allowances: [
          { name: "Transport", amount: "1500.00", taxable: false },
          { name: "Books", amount: "500.00", taxable: false },
        ],
      },
      BASE_DRAFT,
    ),
    true,
  );

  // Effective date change
  assert.equal(
    mod.hasMeaningfulSalaryChanges({ ...BASE_DRAFT, effective_from: "2027-02-01" }, BASE_DRAFT),
    true,
  );

  // Statutory flag change
  assert.equal(
    mod.hasMeaningfulSalaryChanges({ ...BASE_DRAFT, esi_applicable: true }, BASE_DRAFT),
    true,
  );
});

test("classifySalaryChange classifies initial, increment, decrement, structural revision, and handles zero previous gross", async () => {
  const mod = await loadSalaryFormatting();

  const initial = mod.classifySalaryChange(false, null, 5000000);
  assert.equal(initial.changeType, "initial");
  assert.equal(initial.label, "Initial Salary Configuration");
  assert.equal(initial.pctLabel, "N/A");

  const inc = mod.classifySalaryChange(true, 4000000, 4400000);
  assert.equal(inc.changeType, "increment");
  assert.equal(inc.label, "Salary Increment");
  assert.equal(inc.diffPaise, 400000);
  assert.equal(inc.pctLabel, "10.00%");

  const dec = mod.classifySalaryChange(true, 4000000, 3600000);
  assert.equal(dec.changeType, "decrement");
  assert.equal(dec.label, "Salary Decrement");
  assert.equal(dec.diffPaise, -400000);
  assert.equal(dec.pctLabel, "-10.00%");

  const struct = mod.classifySalaryChange(true, 4000000, 4000000);
  assert.equal(struct.changeType, "structural_revision");
  assert.equal(struct.label, "Structural Revision — No Gross Change");
  assert.equal(struct.diffPaise, 0);
  assert.equal(struct.pctLabel, "0.00%");

  const fromZero = mod.classifySalaryChange(true, 0, 2500000);
  assert.equal(fromZero.changeType, "increment");
  assert.equal(fromZero.pctLabel, "N/A");
});

test("reconcilePreviewTotals sums additional allowances, configured/excluded counts, and matches backend totals without double counting", async () => {
  const mod = await loadSalaryFormatting();

  const slips = [
    {
      salary_configured: true,
      earnings: {
        basic: "30000.00",
        hra: "12000.00",
        da: "3000.00",
        special_allowance: "5000.00",
        additional_allowances_total: "2500.00",
        other_earnings: "0.00",
        overtime_pay: "0.00",
      },
      gross_earnings: "52500.00",
      total_deductions: "2000.00",
      net_pay_str: "50500.00",
    },
    {
      salary_configured: false,
      earnings: {
        basic: "0.00",
        hra: "0.00",
        da: "0.00",
        special_allowance: "0.00",
        additional_allowances_total: "0.00",
        other_earnings: "0.00",
        overtime_pay: "0.00",
      },
      gross_earnings: "0.00",
      total_deductions: "0.00",
      net_pay_str: "0.00",
    },
  ];

  const tot = mod.reconcilePreviewTotals(slips, "52500.00", "50500.00");
  assert.equal(tot.rowCount, 2);
  assert.equal(tot.configuredCount, 1);
  assert.equal(tot.excludedCount, 1);
  assert.equal(tot.sumAddAllowPaise, 250000);
  assert.equal(tot.sumGrossPaise, 5250000);
  assert.equal(tot.sumNetPaise, 5050000);
  assert.equal(tot.matchesBackendGross, true);
  assert.equal(tot.matchesBackendNet, true);
});

test("getPayrollRunActionEligibility enforces incomplete, stale, and published-only lock rules", async () => {
  const mod = await loadSalaryFormatting();

  // Draft with unconfigured employees -> Approve blocked, Lock blocked
  const incompleteDraft = mod.getPayrollRunActionEligibility(
    { month: "2027-01", status: "draft", published: false, locked: false, unconfigured_employees_count: 1 },
    { month: "2027-01", unconfigured_employees_count: 1, draft_diff_gross: 0 },
    true,
  );
  assert.equal(incompleteDraft.canApprove, false);
  assert.match(incompleteDraft.approveReason, /Salary Not Configured/);
  assert.equal(incompleteDraft.canLock, false);
  assert.match(incompleteDraft.lockReason, /Only published payroll runs can be locked/);

  // Stale approved run -> Publish blocked
  const staleApproved = mod.getPayrollRunActionEligibility(
    { month: "2027-01", status: "approved", published: false, locked: false, stale_draft: true, unconfigured_employees_count: 0 },
    { month: "2027-01", unconfigured_employees_count: 0, draft_diff_gross: 0 },
    true,
  );
  assert.equal(staleApproved.canPublish, false);
  assert.match(staleApproved.publishReason, /Stale draft/);
  assert.equal(staleApproved.canLock, false);

  // Clean published run -> Lock allowed
  const cleanPublished = mod.getPayrollRunActionEligibility(
    { month: "2027-01", status: "published", published: true, locked: false, stale_draft: false, unconfigured_employees_count: 0 },
    { month: "2027-01", unconfigured_employees_count: 0, draft_diff_gross: 0 },
    true,
  );
  assert.equal(cleanPublished.canLock, true);
  assert.equal(cleanPublished.lockReason, null);
});

test("Stage 12I UI components enforce duplicate prevention, confirmation, honest status labels, Add. Allow, history expand, and mobile cards", () => {
  const salCard = fs.readFileSync(path.join(root, "src/components/SalaryStructureCard.tsx"), "utf8");
  const payCard = fs.readFileSync(path.join(root, "src/components/PayrollReconciliationCard.tsx"), "utf8");
  const orgAdmin = fs.readFileSync(path.join(root, "app/org-admin.tsx"), "utf8");

  // SalaryStructureCard checks
  assert.match(salCard, /hasMeaningfulSalaryChanges/);
  assert.match(salCard, /classifySalaryChange/);
  assert.match(salCard, /No unsaved changes/);
  assert.match(salCard, /salary-no-changes-hint/);
  assert.match(salCard, /confirm-change-type-label/);
  assert.match(salCard, /cancel-confirm-salary-btn/);
  assert.match(salCard, /confirm-save-salary-btn/);
  assert.match(salCard, /salary-history-toggle-btn/);
  assert.match(salCard, /preserving form input in editOverlay/);

  // PayrollReconciliationCard checks
  assert.doesNotMatch(payCard, /"Fallback"/);
  assert.match(payCard, /Salary Not Configured/);
  assert.match(payCard, /Excluded from Payroll/);
  assert.match(payCard, /Incomplete —/);
  assert.match(payCard, /Totals mismatch detected/);
  assert.match(payCard, /Add\. Allow/);
  assert.match(payCard, /payroll-horizontal-scroll-hint/);
  assert.match(payCard, /payroll-mobile-cards-list/);
  assert.match(payCard, /getPayrollRunActionEligibility/);
  assert.match(payCard, /payroll-run-block-reason-/);

  // org-admin.tsx refreshes payroll runs + preview on error (e.g. 409)
  assert.match(orgAdmin, /payrollRunAction/);
  assert.match(orgAdmin, /onError:\s*\(e:\s*any\)\s*=>\s*\{[\s\S]*?hr-payroll-runs/);
});
