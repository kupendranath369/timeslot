/**
 * Pure Indian currency formatting, paise-safe salary arithmetic,
 * breakup template computation, validation, dirty-state tracking,
 * and payroll reconciliation helpers.
 */

export interface AdditionalAllowanceDraft {
  name: string;
  amount: string;
  taxable: boolean;
}

export interface SalaryBreakupTemplate {
  id?: string;
  name: string;
  basic_pct: string;
  hra_pct: string;
  da_pct: string;
  special_allowance_pct: string;
}

export interface SalaryFormDraft {
  basic: string;
  hra: string;
  da: string;
  special_allowance: string;
  other_earnings: string;
  additional_allowances: AdditionalAllowanceDraft[];
  effective_from: string;
  revision_reason: string;
  epf_applicable: boolean;
  esi_applicable: boolean;
  pt_applicable: boolean;
}

export const EMPTY_SALARY_DRAFT = (todayIso: string): SalaryFormDraft => ({
  basic: "",
  hra: "",
  da: "",
  special_allowance: "",
  other_earnings: "0.00",
  additional_allowances: [],
  effective_from: todayIso,
  revision_reason: "",
  epf_applicable: true,
  esi_applicable: true,
  pt_applicable: true,
});

/**
 * Parse a monetary string into integer paise (1 INR = 100 paise) for exact arithmetic.
 * Returns null if invalid or negative.
 */
export function parseMoneyToPaise(raw: string | number | null | undefined): number | null {
  if (raw === null || raw === undefined) return 0;
  const s = String(raw).trim().replace(/,/g, "");
  if (s === "") return 0;
  if (!/^\d+(\.\d{1,2})?$/.test(s)) return null;
  const [whole, frac = ""] = s.split(".");
  const wholeNum = Number(whole);
  if (!Number.isSafeInteger(wholeNum) || wholeNum > 100_000_000) return null;
  const fracNum = Number(frac.padEnd(2, "0"));
  return wholeNum * 100 + fracNum;
}

export function paiseToDecimalString(paise: number): string {
  const neg = paise < 0;
  const abs = Math.abs(Math.round(paise));
  const whole = Math.floor(abs / 100);
  const frac = String(abs % 100).padStart(2, "0");
  return `${neg ? "-" : ""}${whole}.${frac}`;
}

/**
 * Format INR using Indian numbering system (e.g., ₹2,70,000.00).
 */
export function formatINR(value: string | number | null | undefined, showDecimals = true): string {
  if (value === null || value === undefined || value === "") {
    return showDecimals ? "₹0.00" : "₹0";
  }
  const num = typeof value === "number" ? value : Number(String(value).replace(/,/g, ""));
  if (!Number.isFinite(num)) return showDecimals ? "₹0.00" : "₹0";
  const neg = num < 0;
  const abs = Math.abs(num);
  const formatted = new Intl.NumberFormat("en-IN", {
    minimumFractionDigits: showDecimals ? 2 : 0,
    maximumFractionDigits: showDecimals ? 2 : 0,
  }).format(abs);
  return `${neg ? "-" : ""}₹${formatted}`;
}

/**
 * Apply an institution-configured breakup template (sum == 100.00%) to a target monthly gross.
 * Remainder paise is absorbed into special_allowance so component sum matches gross exactly.
 */
export function applyBreakupTemplateToGross(
  grossStr: string,
  tpl: SalaryBreakupTemplate,
): { basic: string; hra: string; da: string; special_allowance: string } | null {
  const grossPaise = parseMoneyToPaise(grossStr);
  const bPct = parseMoneyToPaise(tpl.basic_pct);
  const hPct = parseMoneyToPaise(tpl.hra_pct);
  const dPct = parseMoneyToPaise(tpl.da_pct);
  const sPct = parseMoneyToPaise(tpl.special_allowance_pct);
  if (grossPaise === null || bPct === null || hPct === null || dPct === null || sPct === null) {
    return null;
  }
  if (bPct + hPct + dPct + sPct !== 10000) {
    return null;
  }
  const basicP = Math.round((grossPaise * bPct) / 10000);
  const hraP = Math.round((grossPaise * hPct) / 10000);
  const daP = Math.round((grossPaise * dPct) / 10000);
  const specialP = grossPaise - basicP - hraP - daP;
  return {
    basic: paiseToDecimalString(basicP),
    hra: paiseToDecimalString(hraP),
    da: paiseToDecimalString(daP),
    special_allowance: paiseToDecimalString(Math.max(0, specialP)),
  };
}

export function computeDraftMonthlyGrossPaise(
  draft: Pick<SalaryFormDraft, "basic" | "hra" | "da" | "special_allowance" | "other_earnings"> & {
    additional_allowances?: AdditionalAllowanceDraft[];
  },
): number | null {
  const parts = [
    parseMoneyToPaise(draft.basic),
    parseMoneyToPaise(draft.hra),
    parseMoneyToPaise(draft.da),
    parseMoneyToPaise(draft.special_allowance),
    parseMoneyToPaise(draft.other_earnings),
  ];
  for (const al of draft.additional_allowances ?? []) {
    parts.push(parseMoneyToPaise(al.amount));
  }
  if (parts.some((p) => p === null)) return null;
  return (parts as number[]).reduce((acc, v) => acc + v, 0);
}

export function computeAnnualisedGrossPaise(monthlyGrossPaise: number): number {
  return monthlyGrossPaise * 12;
}

export function hydrateDraftFromStructure(structure: any, todayIso: string): SalaryFormDraft {
  if (!structure) return EMPTY_SALARY_DRAFT(todayIso);
  const allowances: AdditionalAllowanceDraft[] = Array.isArray(structure.additional_allowances)
    ? structure.additional_allowances.map((a: any) => ({
        name: String(a?.name ?? ""),
        amount: String(a?.amount ?? "0.00"),
        taxable: a?.taxable !== false,
      }))
    : [];
  return {
    basic: String(structure.basic ?? "0.00"),
    hra: String(structure.hra ?? "0.00"),
    da: String(structure.da ?? "0.00"),
    special_allowance: String(structure.special_allowance ?? "0.00"),
    other_earnings: String(structure.other_earnings ?? "0.00"),
    additional_allowances: allowances,
    effective_from: String(structure.effective_from || todayIso),
    revision_reason: String(structure.revision_reason || ""),
    epf_applicable: structure.epf_applicable !== false,
    esi_applicable: structure.esi_applicable !== false,
    pt_applicable: structure.pt_applicable !== false,
  };
}

export function isSalaryDraftDirty(current: SalaryFormDraft, baseline: SalaryFormDraft): boolean {
  const normMoney = (v: string) => {
    const p = parseMoneyToPaise(v);
    return p === null ? v.trim() : paiseToDecimalString(p);
  };
  const normAllow = (arr: AdditionalAllowanceDraft[]) =>
    JSON.stringify(arr.map((a) => ({ n: a.name.trim(), a: normMoney(a.amount), t: a.taxable })));
  return (
    normMoney(current.basic) !== normMoney(baseline.basic) ||
    normMoney(current.hra) !== normMoney(baseline.hra) ||
    normMoney(current.da) !== normMoney(baseline.da) ||
    normMoney(current.special_allowance) !== normMoney(baseline.special_allowance) ||
    normMoney(current.other_earnings) !== normMoney(baseline.other_earnings) ||
    normAllow(current.additional_allowances) !== normAllow(baseline.additional_allowances) ||
    current.effective_from.trim() !== baseline.effective_from.trim() ||
    current.revision_reason.trim() !== baseline.revision_reason.trim() ||
    current.epf_applicable !== baseline.epf_applicable ||
    current.esi_applicable !== baseline.esi_applicable ||
    current.pt_applicable !== baseline.pt_applicable
  );
}

export function validateSalaryDraft(draft: SalaryFormDraft): string | null {
  if (!/^\d{4}-\d{2}-\d{2}$/.test(draft.effective_from.trim())) {
    return "Effective From date must be in YYYY-MM-DD format.";
  }
  const fields: [string, string][] = [
    ["Basic", draft.basic],
    ["HRA", draft.hra],
    ["DA", draft.da],
    ["Special Allowance", draft.special_allowance],
    ["Other Earnings", draft.other_earnings],
  ];
  for (const [label, val] of fields) {
    if (parseMoneyToPaise(val) === null) {
      return `${label} must be a valid non-negative amount (up to 2 decimal places).`;
    }
  }
  for (let i = 0; i < (draft.additional_allowances ?? []).length; i += 1) {
    const al = draft.additional_allowances[i];
    if (!al.name.trim()) return `Additional allowance #${i + 1} requires a name.`;
    if (parseMoneyToPaise(al.amount) === null) {
      return `Allowance '${al.name}' must have a valid non-negative amount.`;
    }
  }
  return null;
}

export interface ReconciledTotals {
  rowCount: number;
  sumGrossPaise: number;
  sumDeductionsPaise: number;
  sumNetPaise: number;
  sumOvertimePaise: number;
  matchesBackendGross: boolean;
  matchesBackendNet: boolean;
}

export function reconcilePreviewTotals(
  slips: any[],
  backendTotalGross?: string | number | null,
  backendTotalNet?: string | number | null,
): ReconciledTotals {
  let sumGrossPaise = 0;
  let sumDeductionsPaise = 0;
  let sumNetPaise = 0;
  let sumOvertimePaise = 0;
  for (const s of slips || []) {
    sumGrossPaise += parseMoneyToPaise(s?.gross_earnings ?? s?.gross_pay ?? 0) ?? 0;
    sumDeductionsPaise += parseMoneyToPaise(s?.total_deductions ?? 0) ?? 0;
    sumNetPaise += parseMoneyToPaise(s?.net_pay_str ?? s?.net_pay ?? 0) ?? 0;
    sumOvertimePaise += parseMoneyToPaise(s?.earnings?.overtime_pay ?? 0) ?? 0;
  }
  const beGross = parseMoneyToPaise(backendTotalGross ?? 0) ?? 0;
  const beNet = parseMoneyToPaise(backendTotalNet ?? 0) ?? 0;
  return {
    rowCount: (slips || []).length,
    sumGrossPaise,
    sumDeductionsPaise,
    sumNetPaise,
    sumOvertimePaise,
    matchesBackendGross: backendTotalGross == null ? true : sumGrossPaise === beGross,
    matchesBackendNet: backendTotalNet == null ? true : sumNetPaise === beNet,
  };
}
