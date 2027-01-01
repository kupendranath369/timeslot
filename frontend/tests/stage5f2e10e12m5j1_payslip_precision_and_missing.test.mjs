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

test("Stage 12M.5J.1 reference values format with exact 2-decimal Indian currency precision", async () => {
  const mod = await loadPayslipFormatting();
  const refSlip = {
    id: "ps_ref_2027_03",
    month: "2027-03",
    organisation_name: "Clock-In Test Institution",
    employee_name: "Dr. Kavya Rao",
    employee_code: "EMP5D01",
    payable_days: 31,
    standard_days: 31,
    gross_earnings: "37580.65",
    total_deductions: "2000.00",
    net_pay: "35580.65",
    earnings: {
      basic: "22580.65",
      hra: "6000.00",
      da: "3000.00",
      special_allowance: "4000.00",
      additional_allowances: [{ name: "Academic Allowance", amount: "2000.00" }],
    },
    deductions: {
      epf_employee: "1800.00",
      professional_tax: "200.00",
    },
  };

  const d = mod.resolvePayslipDisplay(refSlip);
  assert.equal(d.financialDataComplete, true);
  assert.equal(d.financialYear, "FY 2026-27");
  assert.equal(mod.formatInrExact(d.gross), "₹37,580.65");
  assert.equal(mod.formatInrExact(d.totalDeductions), "₹2,000.00");
  assert.equal(mod.formatInrExact(d.netPay), "₹35,580.65");
  assert.equal(mod.formatInrExact(d.earnings.find((x) => x.label === "Basic Salary")?.amount), "₹22,580.65");
  assert.equal(mod.formatInrExact(d.earnings.find((x) => x.label === "House Rent Allowance (HRA)")?.amount), "₹6,000.00");
  assert.equal(mod.formatInrExact(d.earnings.find((x) => x.label === "Dearness Allowance (DA)")?.amount), "₹3,000.00");
  assert.equal(mod.formatInrExact(d.earnings.find((x) => x.label === "Special Allowance")?.amount), "₹4,000.00");
  assert.equal(mod.formatInrExact(d.earnings.find((x) => x.label === "Academic Allowance")?.amount), "₹2,000.00");
});

test("Stage 12M.5J.1 distinguishes missing financial values (Unavailable) from legitimate ₹0.00", async () => {
  const mod = await loadPayslipFormatting();

  // Missing required financial fields must NEVER silently default to ₹0.00
  const incomplete = mod.resolvePayslipDisplay({
    id: "ps_inc",
    month: "2027-03",
    employee_name: "Dr. Kavya Rao",
    employee_code: "EMP5D01",
    total_deductions: "1800.00",
  });
  assert.equal(incomplete.financialDataComplete, false);
  assert.equal(incomplete.gross, null);
  assert.equal(incomplete.netPay, null);
  assert.equal(mod.formatInrExact(incomplete.gross), "Unavailable");
  assert.equal(mod.formatInrExact(incomplete.netPay), "Unavailable");
  assert.deepEqual(incomplete.missingFinancialFields, ["gross_earnings", "net_pay"]);

  // Legitimate zero values MUST be preserved as ₹0.00 and marked complete
  const legitZero = mod.resolvePayslipDisplay({
    id: "ps_zero",
    month: "2026-12",
    employee_name: "Dr. Kavya Rao",
    employee_code: "EMP5D01",
    gross_earnings: "0.00",
    total_deductions: "0.00",
    net_pay: "0.00",
    earnings: { basic: "0.00" },
    deductions: {},
  });
  assert.equal(legitZero.financialDataComplete, true);
  assert.equal(legitZero.gross, 0);
  assert.equal(legitZero.totalDeductions, 0);
  assert.equal(legitZero.netPay, 0);
  assert.equal(mod.formatInrExact(legitZero.netPay), "₹0.00");
});

test("pay.tsx and DocSheets.tsx use formatInrExact and block PDF download for incomplete records", () => {
  const paySrc = fs.readFileSync(path.join(root, "app/(tabs)/pay.tsx"), "utf8");
  const docSrc = fs.readFileSync(path.join(root, "src/components/DocSheets.tsx"), "utf8");
  assert.match(paySrc, /formatInrExact\(latestDisplay\.netPay\)/);
  assert.match(paySrc, /formatInrExact\(latestDisplay\.gross\)/);
  assert.match(paySrc, /formatInrExact\(latestDisplay\.totalDeductions\)/);
  assert.match(paySrc, /disabled=\{!latestDisplay\.financialDataComplete\}/);
  assert.match(docSrc, /payslip-incomplete-warning/);
  assert.match(docSrc, /payslip-pdf-blocked-notice/);
  assert.match(docSrc, /formatInrExact\(d\.netPay\)/);
});
