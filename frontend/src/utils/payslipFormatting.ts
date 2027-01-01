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
  gross?: number;
  gross_earnings?: number | string;
  total_deductions?: number | string;
  net_pay: number | string;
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

function toNum(v: any): number {
  const n = Number(v);
  return Number.isFinite(n) ? n : 0;
}

export function normalizeLineItems(
  raw: PayslipLineItem[] | Record<string, any> | undefined | null,
  kind: "earnings" | "deductions",
): PayslipLineItem[] {
  if (Array.isArray(raw)) {
    return raw
      .filter((x) => x && typeof x === "object")
      .map((x) => ({ label: String(x.label ?? "Item"), amount: toNum(x.amount) }));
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
      const val = toNum(raw[k]);
      if (val > 0 || k === "basic") items.push({ label, amount: val });
    }
    if (Array.isArray(raw.additional_allowances) && raw.additional_allowances.length > 0) {
      for (const al of raw.additional_allowances) {
        const val = toNum(al?.amount);
        if (val > 0) items.push({ label: String(al?.name || "Additional Allowance"), amount: val });
      }
    } else if (toNum(raw.additional_allowances_total) > 0) {
      items.push({ label: "Additional Allowances", amount: toNum(raw.additional_allowances_total) });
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
    const val = toNum(raw[k]);
    if (val > 0) items.push({ label, amount: val });
  }
  return items;
}

export function resolvePayslipDisplay(p: Payslip) {
  const monthLabel = formatPayslipMonthLabel(p);
  const earnings = normalizeLineItems(p.earnings, "earnings");
  const deductions = normalizeLineItems(p.deductions, "deductions");
  const gross = toNum(p.gross ?? p.gross_earnings ?? 0);
  const totalDeductions = toNum(p.total_deductions ?? 0);
  const netPay = toNum(p.net_pay ?? 0);
  const paidDays = p.paid_days ?? p.payable_days ?? 0;
  const totalDays = p.total_days ?? p.standard_days ?? 30;
  return {
    monthLabel,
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
  };
}

export function safeFileSlug(s: string | undefined | null): string {
  return String(s || "document").replace(/[^A-Za-z0-9]+/g, "_");
}
