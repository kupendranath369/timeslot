import assert from "node:assert/strict";
import fs from "node:fs";
import path from "node:path";
import test from "node:test";
import { fileURLToPath } from "node:url";
import ts from "typescript";

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const root = path.resolve(__dirname, "..");

async function loadPayslipFormatting() {
  const srcPath = path.join(root, "src/utils/payslipFormatting.ts");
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

test("resolvePayslipDisplay handles canonical dict-based payslips without crashing", async () => {
  const mod = await loadPayslipFormatting();
  const canonicalSlip = {
    id: "ps_1",
    month: "2027-03",
    employee_name: "Dr. Kavya Rao",
    employee_code: "EMP5D01",
    designation: "Assistant Professor",
    department: "Computer Science",
    payable_days: 31,
    standard_days: 31,
    gross_earnings: "40000.00",
    total_deductions: "3250.00",
    net_pay: "36750.00",
    earnings: {
      basic: "20000.00",
      hra: "10000.00",
      da: "0.00",
      special_allowance: "8000.00",
      additional_allowances: [{ name: "Research Allowance", amount: "2000.00" }],
    },
    deductions: {
      epf_employee: "1800.00",
      professional_tax: "200.00",
      tds: "1250.00",
    },
  };

  const d = mod.resolvePayslipDisplay(canonicalSlip);
  assert.equal(d.monthLabel, "March 2027");
  assert.equal(d.gross, 40000);
  assert.equal(d.totalDeductions, 3250);
  assert.equal(d.netPay, 36750);
  assert.equal(d.paidDays, 31);
  assert.equal(d.totalDays, 31);
  assert.equal(d.pan, "Not Provided");
  assert.equal(d.uan, "Not Provided");
  assert.equal(d.bank, "Registered Bank Account");
  assert.ok(Array.isArray(d.earnings));
  assert.ok(Array.isArray(d.deductions));
  assert.equal(d.earnings.find((x) => x.label === "Basic Salary")?.amount, 20000);
  assert.equal(d.earnings.find((x) => x.label === "Research Allowance")?.amount, 2000);
  assert.equal(d.deductions.find((x) => x.label === "Tax Deducted at Source (TDS)")?.amount, 1250);
  assert.equal(mod.safeFileSlug(undefined), "document");
  assert.equal(mod.safeFileSlug(d.monthLabel), "March_2027");
});

test("resolvePayslipDisplay preserves legacy list-based payslips and handles empty fields safely", async () => {
  const mod = await loadPayslipFormatting();
  const legacySlip = {
    id: "ps_legacy",
    month: "2027-02",
    month_label: "February 2027",
    organisation_name: "Clock-In Test Institution",
    employee_name: "Dr. Kavya Rao",
    employee_code: "EMP5D01",
    paid_days: 28,
    total_days: 28,
    gross: 35000,
    total_deductions: 2500,
    net_pay: 32500,
    earnings: [{ label: "Basic Salary", amount: 20000 }, { label: "HRA", amount: 15000 }],
    deductions: [{ label: "EPF", amount: 1800 }, { label: "TDS", amount: 700 }],
  };

  const d = mod.resolvePayslipDisplay(legacySlip);
  assert.equal(d.monthLabel, "February 2027");
  assert.equal(d.orgName, "Clock-In Test Institution");
  assert.equal(d.earnings.length, 2);
  assert.equal(d.deductions.length, 2);
  assert.equal(d.netPay, 32500);

  // Empty/malformed payload must not throw
  const sparse = mod.resolvePayslipDisplay({
    id: "ps_sparse",
    month: "",
    employee_name: "",
    employee_code: "",
    earnings: undefined,
    deductions: undefined,
    net_pay: "invalid",
  });
  assert.equal(sparse.monthLabel, "Payslip");
  assert.deepEqual(sparse.earnings, []);
  assert.deepEqual(sparse.deductions, []);
  assert.equal(sparse.netPay, null);
  assert.equal(sparse.financialDataComplete, false);
});

test("pay.tsx lazily gates /api/documents and /api/claims by active tab so Documents failures cannot break Payslips", () => {
  const paySrc = fs.readFileSync(path.join(root, "app/(tabs)/pay.tsx"), "utf8");
  assert.match(paySrc, /queryKey:\s*\["claims"\][\s\S]*?enabled:\s*seg\s*===\s*"claims"/);
  assert.match(paySrc, /queryKey:\s*\["documents"\][\s\S]*?enabled:\s*seg\s*===\s*"documents"/);
  assert.match(paySrc, /formatPayslipMonthLabel/);
});
