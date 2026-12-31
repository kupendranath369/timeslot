import React, { useMemo, useState } from "react";
import { Pressable, ScrollView, StyleSheet, View } from "react-native";
import { radius, spacing, useTheme } from "@/src/theme";
import { Button, Card, Field, T } from "./ui";
import { formatINR, paiseToDecimalString, reconcilePreviewTotals } from "../utils/salaryFormatting";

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

  const setPolField = (patch: Partial<{ method: "calendar_days" | "working_days" | "fixed_divisor"; divisor: string; confirmed: boolean }>) => {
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

  const hasDraftDiff =
    existingRun &&
    !existingRun.published &&
    (existingRun.stale_draft ||
      (payrollPreview?.draft_diff_gross && Number(payrollPreview.draft_diff_gross) !== 0));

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
              {payrollPreview.configured_employees_count}/{payrollPreview.employee_count} configured ·{" "}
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

      {/* Missing Salary Configuration Warning (Blocks Final Approval & Publication) */}
      {payrollPreview?.unconfigured_employees_count > 0 && (
        <View
          testID="payroll-missing-salary-warning"
          style={[styles.alertBox, { backgroundColor: colors.warningSoft, borderColor: colors.warning, flexDirection: "column", alignItems: "stretch" }]}
        >
          <T variant="bodyMedium" color="warning">
            Incomplete Salary Data — {payrollPreview.unconfigured_employees_count} Employee(s) Excluded
          </T>
          <T variant="caption" color="onSurfaceSecondary">
            {payrollPreview.missing_salary_warning}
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

      {/* Employee-Wise Payroll Preview & Expandable Calculation Breakdown Table */}
      {slips.length > 0 && (
        <View style={{ gap: spacing.xs }} testID="payroll-preview-table-wrapper">
          <View style={styles.tableTitleRow}>
            <T variant="label">Employee-Wise Payroll Breakdown ({payMonth})</T>
            <T
              variant="caption"
              color={reconciliation.matchesBackendGross && reconciliation.matchesBackendNet ? "success" : "error"}
              testID="payroll-reconciliation-status"
            >
              {reconciliation.matchesBackendGross && reconciliation.matchesBackendNet
                ? `Reconciled (${reconciliation.rowCount} employees)`
                : "Totals mismatch detected"}
            </T>
          </View>
          <ScrollView horizontal showsHorizontalScrollIndicator>
            <View style={[styles.table, { borderColor: colors.border }]}>
              <View style={[styles.tRow, styles.tHeader, { backgroundColor: colors.brandTertiary, borderBottomColor: colors.border }]}>
                <T variant="caption" style={[styles.colEmp, styles.th]}>Employee</T>
                <T variant="caption" style={[styles.colRev, styles.th]}>Revision / Method</T>
                <T variant="caption" style={[styles.colSm, styles.th]}>Elig / Pay</T>
                <T variant="caption" style={[styles.colNum, styles.th]}>Basic</T>
                <T variant="caption" style={[styles.colNum, styles.th]}>HRA</T>
                <T variant="caption" style={[styles.colNum, styles.th]}>DA</T>
                <T variant="caption" style={[styles.colNum, styles.th]}>Spl Allow</T>
                <T variant="caption" style={[styles.colNum, styles.th]}>OT (h / ₹)</T>
                <T variant="caption" style={[styles.colNum, styles.th]}>LOP</T>
                <T variant="caption" style={[styles.colNum, styles.th]}>Gross</T>
                <T variant="caption" style={[styles.colNum, styles.th]}>EPF / ESI / PT</T>
                <T variant="caption" style={[styles.colNum, styles.th]}>Net Pay</T>
                <T variant="caption" style={[styles.colWarn, styles.th]}>Warnings</T>
              </View>

              {slips.map((s: any) => {
                const ded = s.deductions ?? {};
                const earn = s.earnings ?? {};
                const periods: any[] = s.salary_periods ?? [];
                const isExpanded = Boolean(expandedMap[s.user_id]);
                const warns: string[] = s.calculation_warnings ?? [];
                return (
                  <View key={s.user_id}>
                    <View
                      testID={`payroll-preview-row-${s.employee_code}`}
                      style={[styles.tRow, { borderBottomColor: colors.divider, backgroundColor: colors.surface }]}
                    >
                      <View style={styles.colEmp}>
                        <T variant="caption" color="onSurface" style={{ fontWeight: "600" }}>{s.employee_name}</T>
                        <T variant="caption" color="muted">{s.employee_code} · {s.designation || "—"}</T>
                        {periods.length > 0 && (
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
                        <T variant="caption" color={s.salary_configured ? "onSurface" : "warning"}>
                          {periods.length > 1
                            ? `${periods.length} revisions`
                            : s.salary_configured
                            ? (s.applicable_effective_from || "Configured")
                            : "Fallback"}
                        </T>
                        <T variant="caption" color="muted">
                          {METHOD_LABELS[s.proration_method ?? "calendar_days"]}
                        </T>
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

                    {/* Expandable Multi-Revision / Period Breakdown */}
                    {isExpanded && periods.length > 0 && (
                      <View
                        testID={`breakdown-panel-${s.employee_code}`}
                        style={[styles.breakdownPanel, { backgroundColor: colors.surfaceSecondary, borderBottomColor: colors.divider }]}
                      >
                        <T variant="caption" color="brandPrimary" style={{ fontWeight: "700" }}>
                          Period-by-Period Calculation Breakdown ({METHOD_LABELS[s.proration_method ?? "calendar_days"]}, {s.rounding_mode ?? "ROUND_HALF_UP"})
                        </T>
                        {periods.map((p: any, idx: number) => (
                          <View key={`${s.user_id}-p-${idx}`} style={styles.breakdownRow}>
                            <T variant="caption" color="onSurface" style={{ fontWeight: "600" }}>
                              {p.start_date} → {p.end_date} ({p.eligible_days}/{p.denominator_days} days, Pay {p.payable_days}d)
                            </T>
                            <T variant="caption" color="muted">
                              Base {formatINR(p.monthly_gross)}/mo · Basic {formatINR(p.basic)} · HRA {formatINR(p.hra)} · DA {formatINR(p.da)} · Spl {formatINR(p.special_allowance)} · LOP -{formatINR(p.lop_deduction)} · OT +{formatINR(p.overtime_pay)} → Period Gross {formatINR(p.period_gross)}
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
                  {formatINR(payrollPreview.configured_monthly_gross_total, false)}
                </T>
                <View style={styles.colSm} />
                <View style={styles.colNum} />
                <View style={styles.colNum} />
                <View style={styles.colNum} />
                <View style={styles.colNum} />
                <T variant="caption" style={[styles.colNum, styles.th]}>
                  {formatINR(paiseToDecimalString(reconciliation.sumOvertimePaise))}
                </T>
                <T variant="caption" style={[styles.colNum, styles.th]}>
                  {formatINR(payrollPreview.total_lop_deduction ?? 0)}
                </T>
                <T variant="caption" style={[styles.colNum, styles.th]}>
                  {formatINR(paiseToDecimalString(reconciliation.sumGrossPaise))}
                </T>
                <T variant="caption" style={[styles.colNum, styles.th]}>
                  {formatINR(payrollPreview.total_deductions ?? 0)}
                </T>
                <T variant="caption" style={[styles.colNum, styles.th]} color="brandPrimary">
                  {formatINR(paiseToDecimalString(reconciliation.sumNetPaise))}
                </T>
                <View style={styles.colWarn} />
              </View>
            </View>
          </ScrollView>
        </View>
      )}

      {/* Existing Payroll Runs List */}
      {payrollRuns.map((run: any) => (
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
          </View>
          <View style={{ flexDirection: "row", gap: 6, flexWrap: "wrap" }}>
            {!run.published && !run.locked && (
              <Button
                small
                variant="secondary"
                title="Regenerate"
                loading={regeneratePending}
                onPress={() => onRegenerateRun(run.id)}
              />
            )}
            {run.status === "draft" && !run.stale_draft && (
              <Button small variant="secondary" title="Approve" onPress={() => onRunAction(run.id, "approve")} />
            )}
            {run.status === "approved" && !run.stale_draft && (
              <Button small title="Publish" onPress={() => onRunAction(run.id, "publish")} />
            )}
            {!run.locked && (
              <Button small variant="danger" title="Lock" onPress={() => onRunAction(run.id, "lock")} />
            )}
          </View>
        </View>
      ))}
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
  tableTitleRow: { flexDirection: "row", justifyContent: "space-between", alignItems: "center" },
  table: { borderWidth: 1, borderRadius: radius.md, overflow: "hidden" },
  tRow: { flexDirection: "row", alignItems: "center", paddingHorizontal: 10, paddingVertical: 8, borderBottomWidth: 1, gap: 8 },
  tHeader: { paddingVertical: 10 },
  th: { fontWeight: "700" },
  colEmp: { width: 155 },
  colRev: { width: 115 },
  colSm: { width: 70 },
  colNum: { width: 92, textAlign: "right" },
  colWarn: { width: 175 },
  breakdownPanel: { paddingHorizontal: 14, paddingVertical: 10, borderBottomWidth: 1, gap: 6 },
  breakdownRow: { gap: 2 },
  runRow: { flexDirection: "row", flexWrap: "wrap", alignItems: "center", justifyContent: "space-between", paddingVertical: spacing.sm, borderBottomWidth: 1, gap: spacing.xs },
});
