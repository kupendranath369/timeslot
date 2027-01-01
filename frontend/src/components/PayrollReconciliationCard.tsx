import React, { useMemo, useState } from "react";
import { Pressable, ScrollView, StyleSheet, View, useWindowDimensions } from "react-native";
import { radius, spacing, useTheme } from "@/src/theme";
import { Button, Card, Field, T } from "./ui";
import {
  formatINR,
  getPayrollRunActionEligibility,
  paiseToDecimalString,
  reconcilePreviewTotals,
} from "../utils/salaryFormatting";

export interface ProrationPolicyPayload {
  proration_method: "calendar_days" | "working_days" | "fixed_divisor";
  fixed_divisor_days: number;
  mid_month_revision_confirmed: boolean;
}

interface Props {
  payMonth: string;
  setPayMonth: (m: string) => void;
  statCfg: any;
  prorationPolicy?: any;
  payrollPreview: any;
  payrollRuns: any[];
  genPayrollPending: boolean;
  runAccrualPending: boolean;
  validateStatutoryPending: boolean;
  regeneratePending: boolean;
  saveProrationPending?: boolean;
  onGenerateDraft: () => void;
  onRunAccrual: () => void;
  onValidateStatutory: () => void;
  onRegenerateRun: (runId: string) => void;
  onSaveProrationPolicy?: (payload: ProrationPolicyPayload) => void;
  onRunAction: (id: string, act: "approve" | "publish" | "lock") => void;
  onOpenMissedCheckouts: () => void;
}

const METHOD_LABELS: Record<string, string> = {
  calendar_days: "Calendar Days",
  working_days: "Working Days",
  fixed_divisor: "Fixed Divisor",
};

export function PayrollReconciliationCard({
  payMonth,
  setPayMonth,
  statCfg,
  prorationPolicy,
  payrollPreview,
  payrollRuns,
  genPayrollPending,
  runAccrualPending,
  validateStatutoryPending,
  regeneratePending,
  saveProrationPending,
  onGenerateDraft,
  onRunAccrual,
  onValidateStatutory,
  onRegenerateRun,
  onSaveProrationPolicy,
  onRunAction,
  onOpenMissedCheckouts,
}: Props) {
  const { colors } = useTheme();
  const { width: winWidth } = useWindowDimensions();
  const isCompactMobile = winWidth < 768;

  const slips: any[] = useMemo(() => payrollPreview?.slips ?? [], [payrollPreview?.slips]);
  const existingRun = payrollPreview?.existing_run ?? null;

  const [expandedMap, setExpandedMap] = useState<Record<string, boolean>>({});
  const [polOverride, setPolOverride] = useState<{
    version: number;
    method: "calendar_days" | "working_days" | "fixed_divisor";
    divisor: string;
    confirmed: boolean;
  } | null>(null);

  const serverPolVersion = Number(prorationPolicy?.policy_version ?? 1);
  const activeMethod: "calendar_days" | "working_days" | "fixed_divisor" =
    polOverride && polOverride.version === serverPolVersion
      ? polOverride.method
      : (prorationPolicy?.proration_method ?? "calendar_days");
  const activeDivisor =
    polOverride && polOverride.version === serverPolVersion
      ? polOverride.divisor
      : String(prorationPolicy?.fixed_divisor_days ?? 30);
  const activeConfirmed =
    polOverride && polOverride.version === serverPolVersion
      ? polOverride.confirmed
      : Boolean(prorationPolicy?.mid_month_revision_confirmed ?? false);

  const setPolField = (
    patch: Partial<{ method: "calendar_days" | "working_days" | "fixed_divisor"; divisor: string; confirmed: boolean }>,
  ) => {
    setPolOverride({
      version: serverPolVersion,
      method: patch.method ?? activeMethod,
      divisor: patch.divisor ?? activeDivisor,
      confirmed: patch.confirmed ?? activeConfirmed,
    });
  };

  const reconciliation = useMemo(
    () => reconcilePreviewTotals(slips, payrollPreview?.total_gross, payrollPreview?.total_net),
    [slips, payrollPreview?.total_gross, payrollPreview?.total_net],
  );
  const arithmeticOk = reconciliation.matchesBackendGross && reconciliation.matchesBackendNet;
  const unconfCount = Number(payrollPreview?.unconfigured_employees_count ?? reconciliation.excludedCount ?? 0);
  const confCount = Number(payrollPreview?.configured_employees_count ?? reconciliation.configuredCount ?? 0);

  const hasDraftDiff =
    existingRun &&
    !existingRun.published &&
    (existingRun.stale_draft ||
      (payrollPreview?.draft_diff_gross && Number(payrollPreview.draft_diff_gross) !== 0));

  const statusTone: "success" | "warning" | "error" = !arithmeticOk
    ? "error"
    : unconfCount > 0 || hasDraftDiff
    ? "warning"
    : "success";

  const statusLabel = !arithmeticOk
    ? "Totals mismatch detected"
    : unconfCount > 0
    ? `Incomplete — ${confCount}/${reconciliation.rowCount} configured · ${unconfCount} excluded`
    : hasDraftDiff
    ? `Preview reconciled · Saved draft is stale`
    : `Reconciled (${reconciliation.rowCount} employees)`;

  return (
    <Card style={{ gap: spacing.md }} testID="payroll-reconciliation-card">
      <T variant="h3">Configurable Indian Payroll &amp; Reconciliation</T>
      <T variant="caption" color="muted">
        EPF {statCfg?.epf_employee_pct ?? "12.00"}% (ceiling ₹{statCfg?.epf_wage_ceiling ?? "15000.00"}) · ESI{" "}
        {statCfg?.esi_employee_pct ?? "0.75"}% (ceiling ₹{statCfg?.esi_wage_ceiling ?? "21000.00"}) · OT{" "}
        {statCfg?.overtime_hourly_multiplier ?? "1.50"}x · Statutory Status:{" "}
        {statCfg?.statutory_validated ? "VALIDATED" : "UNVALIDATED (Demo Publish Only)"}
      </T>

      {/* Institutional Salary Proration Policy */}
      {onSaveProrationPolicy && (
        <View
          testID="payroll-proration-policy-box"
          style={[styles.prorationBox, { backgroundColor: colors.surfaceSecondary, borderColor: colors.border }]}
        >
          <T variant="label">Salary Proration Method</T>
          <View style={styles.actionRow}>
            {(["calendar_days", "working_days", "fixed_divisor"] as const).map((m) => {
              const sel = activeMethod === m;
              return (
                <Pressable
                  key={m}
                  testID={`proration-method-${m}`}
                  onPress={() => setPolField({ method: m })}
                  style={[
                    styles.pill,
                    { backgroundColor: sel ? colors.brandPrimary : colors.surface, borderColor: colors.border },
                  ]}
                >
                  <T variant="caption" color={sel ? "#FFFFFF" : "onSurface"}>
                    {METHOD_LABELS[m]}
                  </T>
                </Pressable>
              );
            })}
            <Pressable
              testID="proration-midmonth-confirm-toggle"
              onPress={() => setPolField({ confirmed: !activeConfirmed })}
              style={[
                styles.pill,
                { backgroundColor: activeConfirmed ? colors.successSoft : colors.surface, borderColor: colors.border },
              ]}
            >
              <T variant="caption" color={activeConfirmed ? "success" : "muted"}>
                Mid-Month Policy Confirmed: {activeConfirmed ? "YES" : "NO"}
              </T>
            </Pressable>
          </View>
          {activeMethod === "fixed_divisor" && (
            <View style={{ maxWidth: 220 }}>
              <Field
                label="Fixed Divisor Days (20-31)"
                testID="proration-fixed-divisor-input"
                value={activeDivisor}
                onChangeText={(v) => setPolField({ divisor: v })}
              />
            </View>
          )}
          <View style={{ alignSelf: "flex-start" }}>
            <Button
              small
              variant="secondary"
              title="Save Proration Policy"
              icon="options-outline"
              testID="save-proration-policy-btn"
              loading={Boolean(saveProrationPending)}
              onPress={() => {
                const divNum = Math.max(20, Math.min(31, Number(activeDivisor) || 30));
                onSaveProrationPolicy({
                  proration_method: activeMethod,
                  fixed_divisor_days: divNum,
                  mid_month_revision_confirmed: activeConfirmed,
                });
                setPolOverride(null);
              }}
            />
          </View>
        </View>
      )}

      <Field
        label="Payroll / Accrual Month (YYYY-MM)"
        testID="payroll-month-input"
        value={payMonth}
        onChangeText={setPayMonth}
        placeholder="2026-12"
      />

      {/* 4-Way State Distinction Summary */}
      {payrollPreview && (
        <View style={styles.summaryGrid} testID="payroll-reconciliation-summary">
          <View style={[styles.summaryBox, { backgroundColor: colors.surfaceSecondary, borderColor: colors.border }]}>
            <T variant="caption" color="muted">Applicable Monthly Salary Base ({payMonth})</T>
            <T variant="h3" color="onSurface" testID="payroll-applicable-base">
              {formatINR(payrollPreview.configured_monthly_gross_total)}
            </T>
            <T variant="caption" color="muted">
              {confCount}/{payrollPreview.employee_count} configured ·{" "}
              {METHOD_LABELS[payrollPreview.proration_policy?.proration_method ?? "calendar_days"]}
            </T>
          </View>

          <View style={[styles.summaryBox, { backgroundColor: colors.brandTertiary, borderColor: colors.border }]}>
            <T variant="caption" color="muted">Live Preview Gross / Net ({payMonth})</T>
            <T variant="h3" color="brandPrimary" testID="payroll-preview-gross-net">
              {formatINR(payrollPreview.total_gross)}
            </T>
            <T variant="caption" color="onSurfaceSecondary">
              Net: {formatINR(payrollPreview.total_net)} · Ded: {formatINR(payrollPreview.total_deductions)}
            </T>
          </View>

          <View
            style={[
              styles.summaryBox,
              {
                backgroundColor: existingRun?.published
                  ? colors.successSoft
                  : hasDraftDiff
                  ? colors.warningSoft
                  : colors.surfaceSecondary,
                borderColor: hasDraftDiff ? colors.warning : colors.border,
              },
            ]}
          >
            <T variant="caption" color="muted">
              {existingRun?.published ? "Published Payroll Snapshot" : "Saved Draft Payroll"} ({payMonth})
            </T>
            {existingRun ? (
              <>
                <T variant="h3" color="onSurface" testID="payroll-existing-run-gross">
                  {formatINR(existingRun.total_gross)}
                </T>
                <T variant="caption" color={hasDraftDiff ? "warning" : "muted"}>
                  {existingRun.published
                    ? `PUBLISHED (${existingRun.locked ? "LOCKED" : "Immutable"}) · Net ${formatINR(existingRun.total_net)}`
                    : hasDraftDiff
                    ? `OUTDATED DRAFT (Diff ${formatINR(payrollPreview.draft_diff_gross)}) — Regenerate required`
                    : `In sync · Status: ${existingRun.status} · Net ${formatINR(existingRun.total_net)}`}
                </T>
              </>
            ) : (
              <T variant="caption" color="muted">No draft generated for {payMonth} yet.</T>
            )}
          </View>
        </View>
      )}

      {/* Mid-Month Proration Policy Unconfirmed Blocker (Blocks Approval & Publication) */}
      {payrollPreview?.mid_month_policy_block_required && (
        <View
          testID="payroll-mid-month-policy-block-banner"
          style={[styles.alertBox, { backgroundColor: colors.warningSoft, borderColor: colors.warning }]}
        >
          <View style={{ flex: 1, gap: 2 }}>
            <T variant="bodyMedium" color="warning">
              Mid-Month Salary Revision — Proration Policy Confirmation Required ({payMonth})
            </T>
            <T variant="caption" color="onSurfaceSecondary">
              Payroll approval is blocked because this month contains a mid-month salary revision (
              {payrollPreview.mid_month_revision_employees_count} employee(s):{" "}
              {(payrollPreview.mid_month_revision_employee_codes ?? []).slice(0, 5).join(", ")}). Confirm your salary
              proration policy before proceeding.
            </T>
          </View>
          {onSaveProrationPolicy && (
            <Button
              small
              variant="secondary"
              title="Proration Settings ↑"
              icon="options-outline"
              testID="payroll-open-proration-settings-btn"
              onPress={() => {
                if (typeof document !== "undefined") {
                  const el = document.querySelector('[data-testid="payroll-proration-policy-box"]');
                  if (el && typeof (el as any).scrollIntoView === "function") {
                    (el as any).scrollIntoView({ behavior: "smooth", block: "center" });
                  }
                }
              }}
            />
          )}
        </View>
      )}

      {/* Missing Salary Configuration Warning (Blocks Final Approval & Publication) */}
      {unconfCount > 0 && (
        <View
          testID="payroll-missing-salary-warning"
          style={[styles.alertBox, { backgroundColor: colors.warningSoft, borderColor: colors.warning, flexDirection: "column", alignItems: "stretch" }]}
        >
          <T variant="bodyMedium" color="warning">
            Incomplete Salary Data — {unconfCount} Employee(s) Excluded
          </T>
          <T variant="caption" color="onSurfaceSecondary">
            {payrollPreview?.missing_salary_warning}
          </T>
        </View>
      )}

      {/* Stale / Outdated Draft Warning */}
      {hasDraftDiff && existingRun && (
        <View
          testID="payroll-stale-draft-banner"
          style={[styles.alertBox, { backgroundColor: colors.warningSoft, borderColor: colors.warning }]}
        >
          <View style={{ flex: 1, gap: 2 }}>
            <T variant="bodyMedium" color="warning">Payroll Draft Out of Sync</T>
            <T variant="caption" color="onSurfaceSecondary">
              The saved draft for {payMonth} (Gross {formatINR(existingRun.total_gross)}) differs from current salary/policy data (Preview Gross {formatINR(payrollPreview.total_gross)}). Regenerate the draft before approving or publishing.
            </T>
          </View>
          <Button
            small
            title="Regenerate Draft"
            icon="refresh-outline"
            testID="payroll-regenerate-draft-btn"
            loading={regeneratePending}
            onPress={() => onRegenerateRun(existingRun.id)}
          />
        </View>
      )}

      {/* Existing HR Review / Missed Checkout Warning */}
      {payrollPreview?.hr_review_required && (
        <View
          testID="payroll-missed-checkout-warning"
          style={[styles.alertBox, { backgroundColor: colors.warningSoft, borderColor: colors.warning, flexDirection: "column", alignItems: "stretch" }]}
        >
          <T variant="bodyMedium" color="warning">
            HR Review Required — {payrollPreview.unresolved_missed_checkouts_total} Unresolved Missed Checkout(s)
          </T>
          <T variant="caption" color="onSurfaceSecondary">
            {payrollPreview.hr_review_warning} No salary is deducted automatically.
          </T>
          {slips
            .filter((s: any) => s.needs_hr_review)
            .slice(0, 5)
            .map((s: any) => (
              <T key={s.user_id} variant="caption" color="onSurface">
                • {s.employee_name} ({s.employee_code}): {s.unresolved_missed_checkouts_count} unresolved (
                {(s.unresolved_missed_checkout_dates ?? []).join(", ")})
              </T>
            ))}
          <View style={{ alignSelf: "flex-start", marginTop: 4 }}>
            <Button
              small
              variant="secondary"
              title="Review Missed Checkouts"
              icon="alert-circle-outline"
              onPress={onOpenMissedCheckouts}
            />
          </View>
        </View>
      )}

      {/* Action Buttons */}
      <View style={styles.actionRow}>
        <Button
          small
          title="Generate Draft Payroll"
          icon="calculator-outline"
          testID="generate-draft-payroll-btn"
          loading={genPayrollPending}
          onPress={onGenerateDraft}
        />
        <Button
          small
          variant="secondary"
          title="Run Monthly Leave Accrual"
          icon="calendar-outline"
          loading={runAccrualPending}
          onPress={onRunAccrual}
        />
        {!statCfg?.statutory_validated && (
          <Button
            small
            variant="secondary"
            title="Authorise Statutory Config"
            icon="shield-checkmark-outline"
            loading={validateStatutoryPending}
            onPress={onValidateStatutory}
          />
        )}
      </View>

      {/* Employee-Wise Payroll Preview & Responsive Breakdown */}
      {slips.length > 0 && (
        <View style={{ gap: spacing.xs }} testID="payroll-preview-table-wrapper">
          <View style={styles.tableTitleRow}>
            <T variant="label">Employee-Wise Payroll Breakdown ({payMonth})</T>
            <T
              variant="caption"
              color={statusTone}
              style={{ fontWeight: "600" }}
              testID="payroll-reconciliation-status"
            >
              {statusLabel}
            </T>
          </View>

          {isCompactMobile ? (
            /* Compact Mobile Vertical Cards — full deduction inspection without horizontal scrolling */
            <View style={{ gap: spacing.sm }} testID="payroll-mobile-cards-list">
              {slips.map((s: any) => {
                const ded = s.deductions ?? {};
                const earn = s.earnings ?? {};
                const periods: any[] = s.salary_periods ?? [];
                const addAllowList: any[] = Array.isArray(earn.additional_allowances) ? earn.additional_allowances : [];
                const otherDed = (
                  Number(ded.tds || 0) +
                  Number(ded.salary_advance || 0) +
                  Number(ded.other_deductions || 0)
                ).toFixed(2);
                const isExpanded = Boolean(expandedMap[s.user_id]);
                const warns: string[] = s.calculation_warnings ?? [];
                return (
                  <View
                    key={s.user_id}
                    testID={`payroll-preview-row-${s.employee_code}`}
                    style={[styles.mobileCard, { backgroundColor: colors.surface, borderColor: colors.border }]}
                  >
                    <View style={styles.tableTitleRow}>
                      <View style={{ flex: 1 }}>
                        <T variant="bodyMedium" color="onSurface">{s.employee_name}</T>
                        <T variant="caption" color="muted">{s.employee_code} · {s.designation || "—"}</T>
                      </View>
                      {!s.salary_configured && (
                        <View
                          testID={`excluded-from-payroll-badge-${s.employee_code}`}
                          style={[styles.badgeChip, { backgroundColor: colors.warningSoft }]}
                        >
                          <T variant="caption" color="warning" style={{ fontWeight: "600" }}>Excluded from Payroll</T>
                        </View>
                      )}
                    </View>

                    <View style={styles.mobileMetricsRow}>
                      <View style={{ flex: 1 }}>
                        <T variant="caption" color="muted">Gross</T>
                        <T variant="bodyMedium">{formatINR(s.gross_earnings)}</T>
                      </View>
                      <View style={{ flex: 1 }}>
                        <T variant="caption" color="muted">Deductions</T>
                        <T variant="bodyMedium">{formatINR(s.total_deductions ?? 0)}</T>
                      </View>
                      <View style={{ flex: 1 }}>
                        <T variant="caption" color="muted">Net Payable</T>
                        <T variant="bodyMedium" color="brandPrimary" style={{ fontWeight: "700" }}>
                          {formatINR(s.net_pay_str ?? s.net_pay)}
                        </T>
                      </View>
                    </View>

                    {!s.salary_configured && (
                      <T variant="caption" color="warning">Salary Not Configured</T>
                    )}

                    <Pressable
                      testID={`expand-breakdown-${s.employee_code}`}
                      onPress={() => setExpandedMap((prev) => ({ ...prev, [s.user_id]: !prev[s.user_id] }))}
                    >
                      <T variant="caption" color="brandPrimary" style={{ fontWeight: "600" }}>
                        {isExpanded ? "▾ Hide Full Breakdown" : "▸ View Full Breakdown"}
                      </T>
                    </Pressable>

                    {isExpanded && (
                      <View
                        testID={`breakdown-panel-${s.employee_code}`}
                        style={[styles.mobileBreakdown, { backgroundColor: colors.surfaceSecondary, borderColor: colors.divider }]}
                      >
                        <T variant="caption" color="brandPrimary" style={{ fontWeight: "700" }}>
                          Earnings ({METHOD_LABELS[s.proration_method ?? "calendar_days"]} · {s.eligible_days ?? s.standard_days}/{s.standard_days}d · Pay {s.payable_days}d)
                        </T>
                        <T variant="caption">Basic: {formatINR(earn.basic ?? 0)} · HRA: {formatINR(earn.hra ?? 0)} · DA: {formatINR(earn.da ?? 0)}</T>
                        <T variant="caption">
                          Special Allow: {formatINR(earn.special_allowance ?? 0)} · Add. Allow: {formatINR(earn.additional_allowances_total ?? 0)}
                          {Number(earn.other_earnings || 0) > 0 ? ` · Other: ${formatINR(earn.other_earnings)}` : ""}
                        </T>
                        {addAllowList.length > 0 && (
                          <T variant="caption" color="muted">
                            Itemised Allowances: {addAllowList.map((a: any) => `${a.name} ${formatINR(a.amount)} (${a.taxable === false ? "Non-Taxable" : "Taxable"})`).join(" · ")}
                          </T>
                        )}
                        <T variant="caption">Overtime: {s.payable_overtime_hours ?? 0}h ({formatINR(earn.overtime_pay ?? 0)}) · LOP: {s.lop_days ?? 0}d (-{formatINR(ded.lop_deduction ?? 0)})</T>
                        <T variant="caption" color="brandPrimary" style={{ fontWeight: "700", marginTop: 4 }}>Deductions</T>
                        <T variant="caption">
                          EPF: {formatINR(ded.epf_employee ?? 0)} · ESI: {formatINR(ded.esi_employee ?? 0)} · PT: {formatINR(ded.professional_tax ?? 0)} · Other: {formatINR(otherDed)} · Total: {formatINR(s.total_deductions ?? 0)}
                        </T>
                        {periods.length > 0 && (
                          <View style={{ gap: 4, marginTop: 4 }}>
                            <T variant="caption" color="brandPrimary" style={{ fontWeight: "700" }}>
                              Period-by-Period Calculation Breakdown
                            </T>
                            {periods.map((p: any, idx: number) => (
                              <T key={`${s.user_id}-mp-${idx}`} variant="caption" color="muted">
                                {p.start_date} → {p.end_date} ({p.eligible_days}/{p.denominator_days}d): Base {formatINR(p.monthly_gross)}/mo
                                {Number(p.additional_allowances_total || 0) > 0 ? ` · Add.Allow ${formatINR(p.additional_allowances_total)}` : ""} → {formatINR(p.period_gross)}
                              </T>
                            ))}
                          </View>
                        )}
                        {warns.length > 0 && (
                          <T variant="caption" color="warning">Warnings: {warns.join(" · ")}</T>
                        )}
                      </View>
                    )}
                  </View>
                );
              })}

              {/* Mobile Totals Summary Card */}
              <View
                testID="payroll-preview-totals-row"
                style={[styles.mobileCard, { backgroundColor: colors.surfaceSecondary, borderColor: colors.border }]}
              >
                <T variant="caption" style={{ fontWeight: "700" }}>
                  TOTAL ({reconciliation.rowCount} employees · {confCount} configured{unconfCount > 0 ? ` · ${unconfCount} excluded` : ""})
                </T>
                <T variant="caption">
                  Gross: {formatINR(paiseToDecimalString(reconciliation.sumGrossPaise))} · Add. Allow: {formatINR(paiseToDecimalString(reconciliation.sumAddAllowPaise))} · Ded: {formatINR(payrollPreview?.total_deductions ?? 0)} · Net: {formatINR(paiseToDecimalString(reconciliation.sumNetPaise))}
                </T>
              </View>
            </View>
          ) : (
            /* Desktop Full Table with Scroll Hint & Additional Allowances Column */
            <View style={{ gap: 4 }}>
              <T variant="caption" color="muted" testID="payroll-horizontal-scroll-hint">
                Scroll horizontally for full earnings, additional allowances &amp; deductions →
              </T>
              <ScrollView horizontal showsHorizontalScrollIndicator>
                <View style={[styles.table, { borderColor: colors.border }]}>
                  <View style={[styles.tRow, styles.tHeader, { backgroundColor: colors.brandTertiary, borderBottomColor: colors.border }]}>
                    <T variant="caption" style={[styles.colEmp, styles.th]}>Employee</T>
                    <T variant="caption" style={[styles.colRev, styles.th]}>Status / Method</T>
                    <T variant="caption" style={[styles.colSm, styles.th]}>Elig / Pay</T>
                    <T variant="caption" style={[styles.colNum, styles.th]}>Basic</T>
                    <T variant="caption" style={[styles.colNum, styles.th]}>HRA</T>
                    <T variant="caption" style={[styles.colNum, styles.th]}>DA</T>
                    <T variant="caption" style={[styles.colNum, styles.th]}>Spl Allow</T>
                    <T variant="caption" style={[styles.colNum, styles.th]}>Add. Allow</T>
                    <T variant="caption" style={[styles.colNum, styles.th]}>OT (h / ₹)</T>
                    <T variant="caption" style={[styles.colNum, styles.th]}>LOP</T>
                    <T variant="caption" style={[styles.colNum, styles.th]}>Gross</T>
                    <T variant="caption" style={[styles.colNum, styles.th]}>EPF / ESI / PT</T>
                    <T variant="caption" style={[styles.colNum, styles.th]}>Other Ded</T>
                    <T variant="caption" style={[styles.colNum, styles.th]}>Total Ded</T>
                    <T variant="caption" style={[styles.colNum, styles.th]}>Net Pay</T>
                    <T variant="caption" style={[styles.colWarn, styles.th]}>Warnings</T>
                  </View>

                  {slips.map((s: any) => {
                    const ded = s.deductions ?? {};
                    const earn = s.earnings ?? {};
                    const periods: any[] = s.salary_periods ?? [];
                    const addAllowList: any[] = Array.isArray(earn.additional_allowances) ? earn.additional_allowances : [];
                    const otherDed = (
                      Number(ded.tds || 0) +
                      Number(ded.salary_advance || 0) +
                      Number(ded.other_deductions || 0)
                    ).toFixed(2);
                    const isExpanded = Boolean(expandedMap[s.user_id]);
                    const warns: string[] = s.calculation_warnings ?? [];
                    const canExpand = periods.length > 0 || addAllowList.length > 0;
                    return (
                      <View key={s.user_id}>
                        <View
                          testID={`payroll-preview-row-${s.employee_code}`}
                          style={[styles.tRow, { borderBottomColor: colors.divider, backgroundColor: colors.surface }]}
                        >
                          <View style={styles.colEmp}>
                            <T variant="caption" color="onSurface" style={{ fontWeight: "600" }}>{s.employee_name}</T>
                            <T variant="caption" color="muted">{s.employee_code} · {s.designation || "—"}</T>
                            {canExpand && (
                              <Pressable
                                testID={`expand-breakdown-${s.employee_code}`}
                                onPress={() => setExpandedMap((prev) => ({ ...prev, [s.user_id]: !prev[s.user_id] }))}
                                style={{ marginTop: 2 }}
                              >
                                <T variant="caption" color="brandPrimary" style={{ fontWeight: "600" }}>
                                  {isExpanded ? "▾ Hide" : "▸ Breakdown"} ({periods.length} {periods.length === 1 ? "period" : "periods"})
                                </T>
                              </Pressable>
                            )}
                          </View>
                          <View style={styles.colRev}>
                            <T variant="caption" color={s.salary_configured ? "onSurface" : "warning"} style={{ fontWeight: s.salary_configured ? "400" : "600" }}>
                              {periods.length > 1
                                ? `${periods.length} revisions`
                                : s.salary_configured
                                ? (s.applicable_effective_from || "Configured")
                                : "Salary Not Configured"}
                            </T>
                            {!s.salary_configured ? (
                              <T variant="caption" color="warning" testID={`excluded-from-payroll-badge-${s.employee_code}`}>
                                Excluded from Payroll
                              </T>
                            ) : (
                              <T variant="caption" color="muted">
                                {METHOD_LABELS[s.proration_method ?? "calendar_days"]}
                              </T>
                            )}
                          </View>
                          <View style={styles.colSm}>
                            <T variant="caption" style={{ textAlign: "right" }}>
                              {s.eligible_days ?? s.standard_days}/{s.standard_days}
                            </T>
                            <T variant="caption" color="muted" style={{ textAlign: "right" }}>
                              Pay {s.payable_days}
                            </T>
                          </View>
                          <T variant="caption" style={styles.colNum}>{formatINR(earn.basic ?? 0)}</T>
                          <T variant="caption" style={styles.colNum}>{formatINR(earn.hra ?? 0)}</T>
                          <T variant="caption" style={styles.colNum}>{formatINR(earn.da ?? 0)}</T>
                          <T variant="caption" style={styles.colNum}>{formatINR(earn.special_allowance ?? 0)}</T>
                          <T variant="caption" style={styles.colNum}>{formatINR(earn.additional_allowances_total ?? 0)}</T>
                          <View style={styles.colNum}>
                            <T variant="caption" style={{ textAlign: "right" }}>{s.payable_overtime_hours ?? 0}h</T>
                            <T variant="caption" color="muted" style={{ textAlign: "right" }}>{formatINR(earn.overtime_pay ?? 0)}</T>
                          </View>
                          <View style={styles.colNum}>
                            <T variant="caption" style={{ textAlign: "right" }}>{s.lop_days ?? 0}d</T>
                            <T variant="caption" color="muted" style={{ textAlign: "right" }}>{formatINR(ded.lop_deduction ?? 0)}</T>
                          </View>
                          <T variant="caption" style={[styles.colNum, { fontWeight: "600" }]}>{formatINR(s.gross_earnings)}</T>
                          <View style={styles.colNum}>
                            <T variant="caption" style={{ textAlign: "right" }}>EPF {formatINR(ded.epf_employee ?? 0, false)}</T>
                            <T variant="caption" color="muted" style={{ textAlign: "right" }}>
                              ESI {formatINR(ded.esi_employee ?? 0, false)} · PT {formatINR(ded.professional_tax ?? 0, false)}
                            </T>
                          </View>
                          <T variant="caption" style={styles.colNum}>{formatINR(otherDed)}</T>
                          <T variant="caption" style={styles.colNum}>{formatINR(s.total_deductions ?? 0)}</T>
                          <T variant="caption" style={[styles.colNum, { fontWeight: "700" }]} color="brandPrimary">
                            {formatINR(s.net_pay_str ?? s.net_pay)}
                          </T>
                          <View style={styles.colWarn}>
                            {warns.length === 0 ? (
                              <T variant="caption" color="success">OK</T>
                            ) : (
                              <T variant="caption" color="warning">{warns.join(" · ")}</T>
                            )}
                          </View>
                        </View>

                        {/* Expandable Multi-Revision & Itemised Additional Allowances Breakdown */}
                        {isExpanded && canExpand && (
                          <View
                            testID={`breakdown-panel-${s.employee_code}`}
                            style={[styles.breakdownPanel, { backgroundColor: colors.surfaceSecondary, borderBottomColor: colors.divider }]}
                          >
                            <T variant="caption" color="brandPrimary" style={{ fontWeight: "700" }}>
                              Period-by-Period Calculation Breakdown ({METHOD_LABELS[s.proration_method ?? "calendar_days"]}, {s.rounding_mode ?? "ROUND_HALF_UP"})
                            </T>
                            {addAllowList.length > 0 && (
                              <T variant="caption" color="onSurface">
                                Itemised Additional Allowances:{" "}
                                {addAllowList
                                  .map((a: any) => `${a.name} ${formatINR(a.amount)} (${a.taxable === false ? "Non-Taxable" : "Taxable"})`)
                                  .join(" · ")}
                              </T>
                            )}
                            {periods.map((p: any, idx: number) => (
                              <View key={`${s.user_id}-p-${idx}`} style={styles.breakdownRow}>
                                <T variant="caption" color="onSurface" style={{ fontWeight: "600" }}>
                                  {p.start_date} → {p.end_date} ({p.eligible_days}/{p.denominator_days} days, Pay {p.payable_days}d)
                                </T>
                                <T variant="caption" color="muted">
                                  Base {formatINR(p.monthly_gross)}/mo · Basic {formatINR(p.basic)} · HRA {formatINR(p.hra)} · DA {formatINR(p.da)} · Spl {formatINR(p.special_allowance)}
                                  {Number(p.additional_allowances_total || 0) > 0 ? ` · Add.Allow ${formatINR(p.additional_allowances_total)}` : ""}
                                  {Number(p.other_earnings || 0) > 0 ? ` · Other ${formatINR(p.other_earnings)}` : ""} · LOP -{formatINR(p.lop_deduction)} · OT +{formatINR(p.overtime_pay)} → Period Gross {formatINR(p.period_gross)}
                                </T>
                              </View>
                            ))}
                          </View>
                        )}
                      </View>
                    );
                  })}

                  {/* Reconciled Aggregate Footer Row */}
                  <View
                    testID="payroll-preview-totals-row"
                    style={[styles.tRow, { backgroundColor: colors.surfaceSecondary, borderBottomWidth: 0 }]}
                  >
                    <T variant="caption" style={[styles.colEmp, styles.th]}>TOTAL ({reconciliation.rowCount})</T>
                    <T variant="caption" style={[styles.colRev, styles.th]}>
                      {formatINR(payrollPreview?.configured_monthly_gross_total, false)}
                    </T>
                    <View style={styles.colSm} />
                    <T variant="caption" style={[styles.colNum, styles.th]}>{formatINR(paiseToDecimalString(reconciliation.sumBasicPaise))}</T>
                    <T variant="caption" style={[styles.colNum, styles.th]}>{formatINR(paiseToDecimalString(reconciliation.sumHraPaise))}</T>
                    <T variant="caption" style={[styles.colNum, styles.th]}>{formatINR(paiseToDecimalString(reconciliation.sumDaPaise))}</T>
                    <T variant="caption" style={[styles.colNum, styles.th]}>{formatINR(paiseToDecimalString(reconciliation.sumSpecialPaise))}</T>
                    <T variant="caption" style={[styles.colNum, styles.th]}>{formatINR(paiseToDecimalString(reconciliation.sumAddAllowPaise))}</T>
                    <T variant="caption" style={[styles.colNum, styles.th]}>{formatINR(paiseToDecimalString(reconciliation.sumOvertimePaise))}</T>
                    <T variant="caption" style={[styles.colNum, styles.th]}>{formatINR(payrollPreview?.total_lop_deduction ?? 0)}</T>
                    <T variant="caption" style={[styles.colNum, styles.th]}>{formatINR(paiseToDecimalString(reconciliation.sumGrossPaise))}</T>
                    <T variant="caption" style={[styles.colNum, styles.th]}>
                      {formatINR(
                        Number(payrollPreview?.total_epf_employee ?? 0) +
                          Number(payrollPreview?.total_esi_employee ?? 0) +
                          Number(payrollPreview?.total_pt ?? 0),
                      )}
                    </T>
                    <T variant="caption" style={[styles.colNum, styles.th]}>{formatINR(payrollPreview?.total_other_deductions ?? 0)}</T>
                    <T variant="caption" style={[styles.colNum, styles.th]}>{formatINR(payrollPreview?.total_deductions ?? 0)}</T>
                    <T variant="caption" style={[styles.colNum, styles.th]} color="brandPrimary">
                      {formatINR(paiseToDecimalString(reconciliation.sumNetPaise))}
                    </T>
                    <View style={styles.colWarn} />
                  </View>
                </View>
              </ScrollView>
            </View>
          )}
        </View>
      )}

      {/* Existing Payroll Runs List — Aligned with Stage 12H Backend Safeguards */}
      {payrollRuns.map((run: any) => {
        const elig = getPayrollRunActionEligibility(run, payrollPreview, arithmeticOk);
        const blockHint = elig.approveReason || elig.publishReason || (!run.locked && run.published ? elig.lockReason : null);
        return (
          <View
            key={run.id}
            testID={`payroll-run-item-${run.month}`}
            style={[styles.runRow, { borderBottomColor: colors.divider }]}
          >
            <View style={{ flex: 1, minWidth: 180 }}>
              <T variant="bodyMedium">
                {run.month} · {run.employee_count} employees · Net {formatINR(run.total_net)}
              </T>
              <T variant="caption" color={run.stale_draft && !run.published ? "warning" : "muted"}>
                Status: {run.status}
                {run.stale_draft && !run.published ? " (STALE — Regenerate required)" : ""} ·{" "}
                {run.locked ? "LOCKED" : "Unlocked"} · Gross {formatINR(run.total_gross)}
              </T>
              {blockHint && !run.locked && (
                <T variant="caption" color="warning" testID={`payroll-run-block-reason-${run.month}`}>
                  Action blocked: {blockHint}
                </T>
              )}
            </View>
            <View style={{ flexDirection: "row", gap: 6, flexWrap: "wrap" }}>
              {!run.published && !run.locked && (
                <Button
                  small
                  variant="secondary"
                  title="Regenerate"
                  testID={`payroll-regen-${run.month}`}
                  loading={regeneratePending}
                  onPress={() => onRegenerateRun(run.id)}
                />
              )}
              {run.status === "draft" && !run.locked && (
                <Button
                  small
                  variant="secondary"
                  title="Approve"
                  testID={`payroll-approve-${run.month}`}
                  disabled={!elig.canApprove}
                  onPress={() => elig.canApprove && onRunAction(run.id, "approve")}
                />
              )}
              {run.status === "approved" && !run.locked && (
                <Button
                  small
                  title="Publish"
                  testID={`payroll-publish-${run.month}`}
                  disabled={!elig.canPublish}
                  onPress={() => elig.canPublish && onRunAction(run.id, "publish")}
                />
              )}
              {!run.locked && (
                <Button
                  small
                  variant="danger"
                  title="Lock"
                  testID={`payroll-lock-${run.month}`}
                  disabled={!elig.canLock}
                  onPress={() => elig.canLock && onRunAction(run.id, "lock")}
                />
              )}
            </View>
          </View>
        );
      })}
    </Card>
  );
}

const styles = StyleSheet.create({
  prorationBox: { padding: spacing.md, borderRadius: radius.md, borderWidth: 1, gap: spacing.sm },
  pill: { paddingHorizontal: 10, paddingVertical: 6, borderRadius: radius.pill, borderWidth: 1 },
  summaryGrid: { flexDirection: "row", flexWrap: "wrap", gap: spacing.sm },
  summaryBox: { flex: 1, minWidth: 190, padding: spacing.md, borderRadius: radius.md, borderWidth: 1, gap: 2 },
  alertBox: { flexDirection: "row", flexWrap: "wrap", alignItems: "center", gap: spacing.sm, padding: spacing.md, borderRadius: radius.md, borderWidth: 1 },
  actionRow: { flexDirection: "row", flexWrap: "wrap", gap: spacing.sm },
  tableTitleRow: { flexDirection: "row", flexWrap: "wrap", justifyContent: "space-between", alignItems: "center", gap: spacing.xs },
  table: { borderWidth: 1, borderRadius: radius.md, overflow: "hidden" },
  tRow: { flexDirection: "row", alignItems: "center", paddingHorizontal: 10, paddingVertical: 8, borderBottomWidth: 1, gap: 8 },
  tHeader: { paddingVertical: 10 },
  th: { fontWeight: "700" },
  colEmp: { width: 155 },
  colRev: { width: 145 },
  colSm: { width: 70 },
  colNum: { width: 92, textAlign: "right" },
  colWarn: { width: 175 },
  breakdownPanel: { paddingHorizontal: 14, paddingVertical: 10, borderBottomWidth: 1, gap: 6 },
  breakdownRow: { gap: 2 },
  mobileCard: { padding: spacing.md, borderRadius: radius.md, borderWidth: 1, gap: spacing.xs },
  mobileMetricsRow: { flexDirection: "row", gap: spacing.sm, paddingVertical: 4 },
  mobileBreakdown: { padding: spacing.sm, borderRadius: radius.sm, borderWidth: 1, gap: 4, marginTop: 4 },
  badgeChip: { paddingHorizontal: 8, paddingVertical: 3, borderRadius: radius.pill },
  runRow: { flexDirection: "row", flexWrap: "wrap", alignItems: "center", justifyContent: "space-between", paddingVertical: spacing.sm, borderBottomWidth: 1, gap: spacing.xs },
});
