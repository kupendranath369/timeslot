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

test("resolveEffectivePredecessor resolves Scenarios A, B (35k->40k = +5k / 14.29%), C, D, F, H, I, J (unsorted), and O (zero gross)", async () => {
  const mod = await loadSalaryFormatting();

  const currentJan = {
    effective_from: "2027-01-01",
    basic: "30000.00",
    hra: "0.00",
    da: "0.00",
    special_allowance: "0.00",
    other_earnings: "0.00",
    fixed_monthly_gross: "30000.00",
    created_at: "2027-01-01T00:00:00Z",
    version: 1,
  };
  const futFeb = {
    effective_from: "2027-02-01",
    basic: "35000.00",
    hra: "0.00",
    da: "0.00",
    special_allowance: "0.00",
    other_earnings: "0.00",
    fixed_monthly_gross: "35000.00",
    created_at: "2027-01-01T01:00:00Z",
    version: 2,
  };
  const futApr = {
    effective_from: "2027-04-01",
    basic: "45000.00",
    hra: "0.00",
    da: "0.00",
    special_allowance: "0.00",
    other_earnings: "0.00",
    fixed_monthly_gross: "45000.00",
    created_at: "2027-01-01T02:00:00Z",
    version: 3,
  };

  // Deliberately UNSORTED revision list (Scenario J)
  const unsortedRevs = [futApr, currentJan, futFeb];

  // Scenario B (owner staging defect): proposing 2027-03-16 at ₹40,000 must compare against 2027-02-01 ₹35,000 (NOT 2027-01-01 ₹30,000, NOT 2027-04-01 ₹45,000!)
  const predMar16 = mod.resolveEffectivePredecessor(unsortedRevs, currentJan, "2027-03-16");
  assert.equal(predMar16.predecessorEffectiveFrom, "2027-02-01");
  assert.equal(predMar16.predecessorGrossPaise, 3500000);
  assert.equal(predMar16.isSameDateConflict, false);

  const clsMar16 = mod.classifySalaryChange(true, predMar16.predecessorGrossPaise, 4000000);
  assert.equal(clsMar16.changeType, "increment");
  assert.equal(clsMar16.diffPaise, 500000);
  assert.equal(clsMar16.pctLabel, "14.29%");
  assert.equal(mod.computeAnnualisedGrossPaise(predMar16.predecessorGrossPaise), 42000000);
  assert.equal(mod.computeAnnualisedGrossPaise(4000000), 48000000);

  // Scenario A: proposing 2027-02-01 against only Jan ₹30,000 -> +₹5,000 / 16.67%
  const predFeb = mod.resolveEffectivePredecessor([currentJan], currentJan, "2027-02-01");
  assert.equal(predFeb.predecessorEffectiveFrom, "2027-01-01");
  assert.equal(mod.classifySalaryChange(true, predFeb.predecessorGrossPaise, 3500000).pctLabel, "16.67%");

  // Scenario C & D: proposing 2027-05-01 at ₹42,000 against Apr ₹45,000 -> decrement -₹3,000 / -6.67%
  const predMay = mod.resolveEffectivePredecessor(unsortedRevs, currentJan, "2027-05-01");
  assert.equal(predMay.predecessorEffectiveFrom, "2027-04-01");
  const clsDec = mod.classifySalaryChange(true, predMay.predecessorGrossPaise, 4200000);
  assert.equal(clsDec.changeType, "decrement");
  assert.equal(clsDec.diffPaise, -300000);
  assert.equal(clsDec.pctLabel, "-6.67%");

  // Scenario H: same effective date (2027-02-01) flagged as same-date conflict
  const predSame = mod.resolveEffectivePredecessor(unsortedRevs, currentJan, "2027-02-01");
  assert.equal(predSame.isSameDateConflict, true);
  assert.equal(predSame.predecessorEffectiveFrom, "2027-02-01");

  // Scenario I: initial assignment (no revisions)
  const predInit = mod.resolveEffectivePredecessor([], null, "2027-01-01");
  assert.equal(predInit.predecessor, null);
  assert.equal(mod.classifySalaryChange(false, null, 3000000).changeType, "initial");

  // Scenario O: zero predecessor gross -> pctLabel "N/A"
  const clsZero = mod.classifySalaryChange(true, 0, 2500000);
  assert.equal(clsZero.pctLabel, "N/A");

  // Mid-month date detector
  assert.equal(mod.isMidMonthEffectiveDate("2027-03-16"), true);
  assert.equal(mod.isMidMonthEffectiveDate("2027-03-01"), false);
});

test("SalaryStructureCard displays predecessor effective date, annual diff, changed components, same-date & mid-month proration warnings", () => {
  const src = fs.readFileSync(path.join(root, "src/components/SalaryStructureCard.tsx"), "utf8");
  assert.match(src, /resolveEffectivePredecessor/);
  assert.match(src, /computeChangedSalaryFields/);
  assert.match(src, /isMidMonthEffectiveDate/);
  assert.match(src, /confirm-prev-effective-date/);
  assert.match(src, /confirm-proposed-effective-date/);
  assert.match(src, /confirm-annual-diff/);
  assert.match(src, /confirm-changed-components/);
  assert.match(src, /confirm-same-date-notice/);
  assert.match(src, /confirm-mid-month-proration-box/);
});
