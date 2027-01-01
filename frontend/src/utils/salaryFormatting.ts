/**
 * Pure Indian currency formatting, paise-safe salary arithmetic,
 * canonical duplicate comparison, confirmation classification,
 * breakup template computation, payroll reconciliation, and action eligibility helpers.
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

function normalizeMoneyKey(v: string): string {
  const p = parseMoneyToPaise(v);
  return p === null ? v.trim() : paiseToDecimalString(p);
}

function normalizeAllowancesCanonical(arr: AdditionalAllowanceDraft[]): string {
  const norm = (arr ?? [])
    .map((a) => ({
      n: a.name.trim(),
      a: normalizeMoneyKey(a.amount),
      t: Boolean(a.taxable),
    }))
    .sort((x, y) => {
      if (x.n !== y.n) return x.n < y.n ? -1 : 1;
      if (x.a !== y.a) return x.a < y.a ? -1 : 1;
      return Number(x.t) - Number(y.t);
    });
  return JSON.stringify(norm);
}

/**
 * Canonical structural comparison matching Stage 12H backend rules.
 * Changing revision_reason alone returns false (prevents duplicate no-op revisions).
 * Reordered equivalent allowances and equivalent decimal strings ("5000" vs "5000.00") return false.
 */
export function hasMeaningfulSalaryChanges(current: SalaryFormDraft, baseline: SalaryFormDraft): boolean {
  return (
    normalizeMoneyKey(current.basic) !== normalizeMoneyKey(baseline.basic) ||
    normalizeMoneyKey(current.hra) !== normalizeMoneyKey(baseline.hra) ||
    normalizeMoneyKey(current.da) !== normalizeMoneyKey(baseline.da) ||
    normalizeMoneyKey(current.special_allowance) !== normalizeMoneyKey(baseline.special_allowance) ||
    normalizeMoneyKey(current.other_earnings) !== normalizeMoneyKey(baseline.other_earnings) ||
    normalizeAllowancesCanonical(current.additional_allowances) !==
      normalizeAllowancesCanonical(baseline.additional_allowances) ||
    current.effective_from.trim() !== baseline.effective_from.trim() ||
    current.epf_applicable !== baseline.epf_applicable ||
    current.esi_applicable !== baseline.esi_applicable ||
    current.pt_applicable !== baseline.pt_applicable
  );
}

export function isSalaryDraftDirty(current: SalaryFormDraft, baseline: SalaryFormDraft): boolean {
  return (
    hasMeaningfulSalaryChanges(current, baseline) ||
    current.revision_reason.trim() !== baseline.revision_reason.trim()
  );
}

export interface SalaryChangeClassification {
  changeType: "initial" | "increment" | "decrement" | "structural_revision";
  label: string;
  prevGrossPaise: number | null;
  newGrossPaise: number | null;
  diffPaise: number | null;
  pctLabel: string;
}

export interface EffectivePredecessorResult {
  predecessor: any | null;
  sameDateRevision: any | null;
  priorRevision: any | null;
  isSameDateConflict: boolean;
  predecessorGrossPaise: number | null;
  predecessorEffectiveFrom: string | null;
}

function revisionChronologyCompare(a: any, b: any): number {
  const effA = String(a?.effective_from || "");
  const effB = String(b?.effective_from || "");
  if (effA !== effB) return effA < effB ? -1 : 1;
  const tsA = String(a?.created_at || a?.updated_at || "");
  const tsB = String(b?.created_at || b?.updated_at || "");
  if (tsA !== tsB) return tsA < tsB ? -1 : 1;
  return Number(a?.version || 0) - Number(b?.version || 0);
}

/**
 * Resolve the effective-date-aware predecessor for a proposed salary revision.
 * Mirrors backend _resolve_salary_predecessor:
 * - Includes scheduled future revisions whose effective_from < proposedEffectiveFrom.
 * - Excludes revisions whose effective_from > proposedEffectiveFrom.
 * - Handles unsorted revision history deterministically.
 * - Keeps exact same-date revisions separate for same-date conflict/duplicate checks.
 */
export function resolveEffectivePredecessor(
  revisions: any[],
  currentStructure: any | null,
  proposedEffectiveFrom: string,
): EffectivePredecessorResult {
  const proposed = (proposedEffectiveFrom || "").trim();
  const candidates: any[] = [];
  for (const r of revisions || []) {
    if (r && r.effective_from && (r.basic !== undefined || r.fixed_monthly_gross != null || r.new_gross != null)) {
      candidates.push(r);
    }
  }
  if (currentStructure && currentStructure.effective_from) {
    candidates.push(currentStructure);
  }

  const sameDateList = proposed
    ? candidates.filter((c) => String(c.effective_from) === proposed)
    : [];
  const priorList = proposed
    ? candidates.filter((c) => String(c.effective_from) < proposed)
    : [];

  sameDateList.sort(revisionChronologyCompare);
  priorList.sort(revisionChronologyCompare);

  const sameDateRevision = sameDateList.length > 0 ? sameDateList[sameDateList.length - 1] : null;
  const priorRevision = priorList.length > 0 ? priorList[priorList.length - 1] : null;
  const predecessor = sameDateRevision ?? priorRevision;

  let predecessorGrossPaise: number | null = null;
  if (predecessor) {
    const rawGross =
      predecessor.fixed_monthly_gross !== undefined && predecessor.fixed_monthly_gross !== null
        ? predecessor.fixed_monthly_gross
        : predecessor.new_gross;
    if (rawGross !== undefined && rawGross !== null) {
      predecessorGrossPaise = parseMoneyToPaise(rawGross);
    }
  }

  return {
    predecessor,
    sameDateRevision,
    priorRevision,
    isSameDateConflict: Boolean(sameDateRevision),
    predecessorGrossPaise,
    predecessorEffectiveFrom: predecessor ? String(predecessor.effective_from) : null,
  };
}

export function isMidMonthEffectiveDate(effectiveFrom: string): boolean {
  const m = /^(\d{4})-(\d{2})-(\d{2})$/.exec((effectiveFrom || "").trim());
  if (!m) return false;
  const day = Number(m[3]);
  return Number.isInteger(day) && day > 1 && day <= 31;
}

export function computeChangedSalaryFields(current: SalaryFormDraft, predecessor: any | null): string[] {
  if (!predecessor) return ["Initial salary structure"];
  const base = hydrateDraftFromStructure(predecessor, current.effective_from);
  const changed: string[] = [];
  if (normalizeMoneyKey(current.basic) !== normalizeMoneyKey(base.basic)) changed.push("Basic");
  if (normalizeMoneyKey(current.hra) !== normalizeMoneyKey(base.hra)) changed.push("HRA");
  if (normalizeMoneyKey(current.da) !== normalizeMoneyKey(base.da)) changed.push("DA");
  if (normalizeMoneyKey(current.special_allowance) !== normalizeMoneyKey(base.special_allowance)) {
    changed.push("Special Allowance");
  }
  if (normalizeMoneyKey(current.other_earnings) !== normalizeMoneyKey(base.other_earnings)) {
    changed.push("Other Earnings");
  }
  if (
    normalizeAllowancesCanonical(current.additional_allowances) !==
    normalizeAllowancesCanonical(base.additional_allowances)
  ) {
    changed.push("Additional Allowances");
  }
  if (current.epf_applicable !== base.epf_applicable) changed.push("EPF");
  if (current.esi_applicable !== base.esi_applicable) changed.push("ESI");
  if (current.pt_applicable !== base.pt_applicable) changed.push("PT");
  if (current.effective_from.trim() !== base.effective_from.trim()) changed.push("Effective Date");
  return changed;
}

export function classifySalaryChange(
  isConfigured: boolean,
  prevGrossPaise: number | null,
  newGrossPaise: number | null,
): SalaryChangeClassification {
  if (!isConfigured || prevGrossPaise === null) {
    return {
      changeType: "initial",
      label: "Initial Salary Configuration",
      prevGrossPaise: null,
      newGrossPaise,
      diffPaise: null,
      pctLabel: "N/A",
    };
  }
  const diffPaise = newGrossPaise !== null ? newGrossPaise - prevGrossPaise : null;
  const pctLabel =
    prevGrossPaise === 0 || diffPaise === null
      ? "N/A"
      : `${((diffPaise / prevGrossPaise) * 100).toFixed(2)}%`;

  if (diffPaise !== null && diffPaise > 0) {
    return { changeType: "increment", label: "Salary Increment", prevGrossPaise, newGrossPaise, diffPaise, pctLabel };
  }
  if (diffPaise !== null && diffPaise < 0) {
    return { changeType: "decrement", label: "Salary Decrement", prevGrossPaise, newGrossPaise, diffPaise, pctLabel };
  }
  return {
    changeType: "structural_revision",
    label: "Structural Revision — No Gross Change",
    prevGrossPaise,
    newGrossPaise,
    diffPaise: 0,
    pctLabel: prevGrossPaise === 0 ? "N/A" : "0.00%",
  };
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
  configuredCount: number;
  excludedCount: number;
  sumBasicPaise: number;
  sumHraPaise: number;
  sumDaPaise: number;
  sumSpecialPaise: number;
  sumAddAllowPaise: number;
  sumOtherEarnPaise: number;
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
  let configuredCount = 0;
  let excludedCount = 0;
  let sumBasicPaise = 0;
  let sumHraPaise = 0;
  let sumDaPaise = 0;
  let sumSpecialPaise = 0;
  let sumAddAllowPaise = 0;
  let sumOtherEarnPaise = 0;
  let sumGrossPaise = 0;
  let sumDeductionsPaise = 0;
  let sumNetPaise = 0;
  let sumOvertimePaise = 0;
  for (const s of slips || []) {
    if (s?.salary_configured) configuredCount += 1;
    else excludedCount += 1;
    const e = s?.earnings ?? {};
    sumBasicPaise += parseMoneyToPaise(e.basic ?? 0) ?? 0;
    sumHraPaise += parseMoneyToPaise(e.hra ?? 0) ?? 0;
    sumDaPaise += parseMoneyToPaise(e.da ?? 0) ?? 0;
    sumSpecialPaise += parseMoneyToPaise(e.special_allowance ?? 0) ?? 0;
    sumAddAllowPaise += parseMoneyToPaise(e.additional_allowances_total ?? 0) ?? 0;
    sumOtherEarnPaise += parseMoneyToPaise(e.other_earnings ?? 0) ?? 0;
    sumGrossPaise += parseMoneyToPaise(s?.gross_earnings ?? s?.gross_pay ?? 0) ?? 0;
    sumDeductionsPaise += parseMoneyToPaise(s?.total_deductions ?? 0) ?? 0;
    sumNetPaise += parseMoneyToPaise(s?.net_pay_str ?? s?.net_pay ?? 0) ?? 0;
    sumOvertimePaise += parseMoneyToPaise(e.overtime_pay ?? 0) ?? 0;
  }
  const beGross = parseMoneyToPaise(backendTotalGross ?? 0) ?? 0;
  const beNet = parseMoneyToPaise(backendTotalNet ?? 0) ?? 0;
  return {
    rowCount: (slips || []).length,
    configuredCount,
    excludedCount,
    sumBasicPaise,
    sumHraPaise,
    sumDaPaise,
    sumSpecialPaise,
    sumAddAllowPaise,
    sumOtherEarnPaise,
    sumGrossPaise,
    sumDeductionsPaise,
    sumNetPaise,
    sumOvertimePaise,
    matchesBackendGross: backendTotalGross == null ? true : sumGrossPaise === beGross,
    matchesBackendNet: backendTotalNet == null ? true : sumNetPaise === beNet,
  };
}

export interface PayrollRunEligibility {
  canApprove: boolean;
  approveReason: string | null;
  canPublish: boolean;
  publishReason: string | null;
  canLock: boolean;
  lockReason: string | null;
}

export function getPayrollRunActionEligibility(
  run: any,
  previewForMonth?: any,
  reconciliationOk = true,
): PayrollRunEligibility {
  const isLocked = Boolean(run?.locked);
  const isPublished = Boolean(run?.published) || run?.status === "published";
  const isStale = Boolean(run?.stale_draft) && !isPublished;
  const unconf = Math.max(
    Number(run?.unconfigured_employees_count ?? 0),
    previewForMonth && previewForMonth.month === run?.month
      ? Number(previewForMonth?.unconfigured_employees_count ?? 0)
      : 0,
  );
  const midMonthBlocked =
    !isPublished &&
    (Boolean(run?.mid_month_policy_block_required) ||
      (previewForMonth &&
        previewForMonth.month === run?.month &&
        Boolean(previewForMonth?.mid_month_policy_block_required)) ||
      (Number(run?.mid_month_revision_employees_count ?? 0) > 0 && run?.mid_month_policy_confirmed === false));
  const liveMismatch =
    Boolean(previewForMonth && previewForMonth.month === run?.month && !isPublished) &&
    (!reconciliationOk ||
      (previewForMonth?.draft_diff_gross != null && Number(previewForMonth.draft_diff_gross) !== 0));

  let approveReason: string | null = null;
  if (isLocked) approveReason = "Locked";
  else if (run?.status !== "draft") approveReason = null;
  else if (isStale) approveReason = "Stale draft — regenerate before approving";
  else if (unconf > 0) approveReason = `${unconf} employee(s) have Salary Not Configured`;
  else if (midMonthBlocked) {
    approveReason =
      "Payroll approval is blocked because this month contains a mid-month salary revision. Confirm your salary proration policy before proceeding.";
  } else if (liveMismatch) approveReason = "Draft out of sync with live preview — regenerate first";

  let publishReason: string | null = null;
  if (isLocked || isPublished) publishReason = null;
  else if (run?.status !== "approved") publishReason = "Must be approved before publishing";
  else if (isStale) publishReason = "Stale draft — regenerate and re-approve before publishing";
  else if (unconf > 0) publishReason = `${unconf} employee(s) have Salary Not Configured`;
  else if (midMonthBlocked) {
    publishReason =
      "Payroll publication is blocked because this month contains a mid-month salary revision. Confirm your salary proration policy and regenerate before proceeding.";
  } else if (liveMismatch) publishReason = "Draft out of sync with live preview — regenerate first";

  let lockReason: string | null = null;
  if (isLocked) lockReason = "Already locked";
  else if (!isPublished) lockReason = "Only published payroll runs can be locked";
  else if (isStale) lockReason = "Cannot lock a stale payroll run";
  else if (unconf > 0) lockReason = "Cannot lock an incomplete payroll run";

  return {
    canApprove: run?.status === "draft" && !isLocked && !approveReason,
    approveReason,
    canPublish: run?.status === "approved" && !isLocked && !isPublished && !publishReason,
    publishReason,
    canLock: isPublished && !isLocked && !lockReason,
    lockReason,
  };
}
