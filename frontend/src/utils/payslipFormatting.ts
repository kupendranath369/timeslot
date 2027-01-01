export type PayslipLineItem = { label: string; amount: number };

export type Payslip = {
  id: string;
  month: string;
  month_label?: string;
  organisation_name?: string;
  employee_name: string;
  employee_code: string;
  designation?: string;
  department?: string;
  pan?: string;
  uan?: string;
  bank?: string;
  paid_days?: number;
  total_days?: number;
  payable_days?: number;
  standard_days?: number;
  earnings?: PayslipLineItem[] | Record<string, any>;
  deductions?: PayslipLineItem[] | Record<string, any>;
  gross?: number | null;
  gross_earnings?: number | string | null;
  total_deductions?: number | string | null;
  net_pay?: number | string | null;
  financial_data_complete?: boolean;
  missing_financial_fields?: string[];
};

const MONTH_NAMES = [
  "January", "February", "March", "April", "May", "June",
  "July", "August", "September", "October", "November", "December",
];

export function formatPayslipMonthLabel(p: Pick<Payslip, "month" | "month_label">): string {
  if (p.month_label && String(p.month_label).trim()) return String(p.month_label);
  const m = /^(\d{4})-(\d{2})/.exec(String(p.month || ""));
  if (m) {
    const idx = Number(m[2]) - 1;
    if (idx >= 0 && idx < 12) return `${MONTH_NAMES[idx]} ${m[1]}`;
  }
  return String(p.month || "Payslip");
}

export function formatFinancialYear(ym: string | undefined | null): string {
  const m = /^(\d{4})-(\d{2})/.exec(String(ym || ""));
  if (!m) return "FY —";
  const year = Number(m[1]);
  const month = Number(m[2]);
  const startYr = month >= 4 ? year : year - 1;
  return `FY ${startYr}-${String(startYr + 1).slice(-2)}`;
}

/**
 * Parse an optional monetary value while strictly distinguishing legitimate zero (0 / "0.00")
 * from missing or invalid values (undefined / null / "" / NaN -> null).
 */
export function parseOptionalAmount(v: any): number | null {
  if (v === undefined || v === null || typeof v === "boolean") return null;
  if (typeof v === "string" && !v.trim()) return null;
  const n = Number(v);
  if (!Number.isFinite(n)) return null;
  return Math.round(n * 100) / 100;
}

/**
 * Format an authoritative monetary amount using Indian digit grouping with exactly 2 decimal places.
 * Never silently represents a missing (null) value as ₹0.00.
 */
export function formatInrExact(v: number | null | undefined): string {
  if (v === null || v === undefined || !Number.isFinite(v)) return "Unavailable";
  const neg = v < 0;
  const [intPart, decPart] = Math.abs(v).toFixed(2).split(".");
  const last3 = intPart.slice(-3);
  const rest = intPart.slice(0, -3).replace(/\B(?=(\d{2})+(?!\d))/g, ",");
  const grouped = rest ? `${rest},${last3}` : last3;
  return `${neg ? "-" : ""}₹${grouped}.${decPart}`;
}

export function normalizeLineItems(
  raw: PayslipLineItem[] | Record<string, any> | undefined | null,
  kind: "earnings" | "deductions",
): PayslipLineItem[] {
  if (Array.isArray(raw)) {
    const out: PayslipLineItem[] = [];
    for (const x of raw) {
      if (!x || typeof x !== "object") continue;
      const amt = parseOptionalAmount(x.amount);
      if (amt !== null) out.push({ label: String(x.label ?? "Item"), amount: amt });
    }
    return out;
  }
  if (!raw || typeof raw !== "object") return [];
  const items: PayslipLineItem[] = [];
  if (kind === "earnings") {
    const map: [string, string][] = [
      ["basic", "Basic Salary"],
      ["hra", "House Rent Allowance (HRA)"],
      ["da", "Dearness Allowance (DA)"],
      ["special_allowance", "Special Allowance"],
      ["other_earnings", "Other Earnings"],
      ["overtime_pay", "Overtime Pay"],
      ["bonus", "Bonus"],
      ["incentives", "Incentives"],
    ];
    for (const [k, label] of map) {
      const val = parseOptionalAmount(raw[k]);
      if (val !== null && (val > 0 || k === "basic")) items.push({ label, amount: val });
    }
    if (Array.isArray(raw.additional_allowances) && raw.additional_allowances.length > 0) {
      for (const al of raw.additional_allowances) {
        const val = parseOptionalAmount(al?.amount);
        if (val !== null && val > 0) items.push({ label: String(al?.name || "Additional Allowance"), amount: val });
      }
    } else {
      const addTot = parseOptionalAmount(raw.additional_allowances_total);
      if (addTot !== null && addTot > 0) {
        items.push({ label: "Additional Allowances", amount: addTot });
      }
    }
    return items;
  }
  const dMap: [string, string][] = [
    ["epf_employee", "Employee Provident Fund (EPF)"],
    ["esi_employee", "Employee State Insurance (ESI)"],
    ["professional_tax", "Professional Tax (PT)"],
    ["tds", "Tax Deducted at Source (TDS)"],
    ["lop_deduction", "Loss of Pay (LOP)"],
    ["salary_advance", "Salary Advance"],
    ["other_deductions", "Other Deductions"],
  ];
  for (const [k, label] of dMap) {
    const val = parseOptionalAmount(raw[k]);
    if (val !== null && val > 0) items.push({ label, amount: val });
  }
  return items;
}

export function resolvePayslipDisplay(p: Payslip) {
  const monthLabel = formatPayslipMonthLabel(p);
  const financialYear = formatFinancialYear(p.month);
  const earnings = normalizeLineItems(p.earnings, "earnings");
  const deductions = normalizeLineItems(p.deductions, "deductions");
  const gross = parseOptionalAmount(p.gross !== undefined ? p.gross : p.gross_earnings);
  const totalDeductions = parseOptionalAmount(p.total_deductions);
  const netPay = parseOptionalAmount(p.net_pay);

  const missingFinancialFields: string[] = [];
  if (gross === null) missingFinancialFields.push("gross_earnings");
  if (totalDeductions === null) missingFinancialFields.push("total_deductions");
  if (netPay === null) missingFinancialFields.push("net_pay");
  const financialDataComplete =
    p.financial_data_complete === false ? false : missingFinancialFields.length === 0;

  const paidDays = p.paid_days ?? p.payable_days ?? 0;
  const totalDays = p.total_days ?? p.standard_days ?? 30;
  return {
    monthLabel,
    financialYear,
    orgName: p.organisation_name || "Clock-In",
    employeeName: p.employee_name || "Employee",
    employeeCode: p.employee_code || "EMP",
    designation: p.designation || "—",
    department: p.department || "—",
    pan: p.pan || "Not Provided",
    uan: p.uan || "Not Provided",
    bank: p.bank || "Registered Bank Account",
    paidDays,
    totalDays,
    earnings,
    deductions,
    gross,
    totalDeductions,
    netPay,
    financialDataComplete,
    missingFinancialFields:
      Array.isArray(p.missing_financial_fields) && p.missing_financial_fields.length > 0
        ? p.missing_financial_fields
        : missingFinancialFields,
  };
}

export function safeFileSlug(s: string | undefined | null): string {
  return String(s || "document").replace(/[^A-Za-z0-9]+/g, "_");
}
