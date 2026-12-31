import React, { useMemo, useState } from "react";
import { ActivityIndicator, Pressable, StyleSheet, View } from "react-native";
import { Ionicons } from "@react-native-vector-icons/ionicons";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { api } from "@/src/api";
import { useAuth } from "@/src/auth";
import { radius, spacing, useTheme } from "@/src/theme";
import { Button, Card, Field, T } from "./ui";
import {
  EMPTY_SALARY_DRAFT,
  SalaryFormDraft,
  computeAnnualisedGrossPaise,
  computeDraftMonthlyGrossPaise,
  formatINR,
  hydrateDraftFromStructure,
  isSalaryDraftDirty,
  paiseToDecimalString,
  validateSalaryDraft,
} from "../utils/salaryFormatting";

interface Props {
  employees: any[];
  allowed: boolean;
  toast: (msg: string, tone?: "info" | "error") => void;
}

interface EditOverlay {
  empId: string;
  serverKey: string;
  draft: SalaryFormDraft;
}

export function SalaryStructureCard({ employees, allowed, toast }: Props) {
  const { colors } = useTheme();
  const { user } = useAuth();
  const qc = useQueryClient();
  const orgId = user?.org_id ?? "unknown";
  const todayIso = useMemo(() => new Date().toISOString().slice(0, 10), []);

  const [explicitEmpId, setExplicitEmpId] = useState<string>("");
  const [pendingSwitchEmpId, setPendingSwitchEmpId] = useState<string | null>(null);
  const [editOverlay, setEditOverlay] = useState<EditOverlay | null>(null);
  const [configuringForEmpId, setConfiguringForEmpId] = useState<string | null>(null);
  const [formError, setFormError] = useState<string | null>(null);

  const selectedEmpId = explicitEmpId || employees[0]?.id || "";

  const allStructuresQ = useQuery({
    queryKey: ["hr-sal-structures-all", orgId],
    queryFn: () => api<any>("/payroll/structures"),
    enabled: allowed,
  });

  const salStructQ = useQuery({
    queryKey: ["hr-sal-struct", orgId, selectedEmpId],
    queryFn: () => api<any>(`/payroll/structures/${selectedEmpId}`),
    enabled: allowed && !!selectedEmpId,
    staleTime: 0,
  });

  // Strict match guard: NEVER display or hydrate a response belonging to a different employee
  const dataReady = !!selectedEmpId && salStructQ.data?.user_id === selectedEmpId && !salStructQ.isFetching;
  const isConfigured = dataReady && salStructQ.data?.configured === true;
  const serverKey = dataReady
    ? `${selectedEmpId}:${salStructQ.data?.version ?? 0}:${salStructQ.data?.structure?.updated_at ?? "none"}`
    : "";

  const baseline = useMemo(
    () => (dataReady ? hydrateDraftFromStructure(salStructQ.data?.structure, todayIso) : EMPTY_SALARY_DRAFT(todayIso)),
    [dataReady, salStructQ.data?.structure, todayIso],
  );

  const draft = useMemo(() => {
    if (editOverlay && editOverlay.empId === selectedEmpId && editOverlay.serverKey === serverKey) {
      return editOverlay.draft;
    }
    return baseline;
  }, [editOverlay, selectedEmpId, serverKey, baseline]);

  const updateDraft = (updater: (prev: SalaryFormDraft) => SalaryFormDraft) => {
    if (!dataReady) return;
    setEditOverlay({
      empId: selectedEmpId,
      serverKey,
      draft: updater(draft),
    });
  };

  const isDirty = useMemo(
    () => dataReady && isSalaryDraftDirty(draft, baseline),
    [dataReady, draft, baseline],
  );

  const selectedEmp = useMemo(
    () => employees.find((e) => e.id === selectedEmpId) ?? null,
    [employees, selectedEmpId],
  );

  const summaryByEmpId = useMemo(() => {
    const map: Record<string, any> = {};
    for (const item of allStructuresQ.data?.items ?? []) {
      map[item.user_id] = item;
    }
    return map;
  }, [allStructuresQ.data]);

  function handleSelectEmployee(empId: string) {
    if (empId === selectedEmpId) return;
    if (isDirty) {
      setPendingSwitchEmpId(empId);
      return;
    }
    commitSwitchEmployee(empId);
  }

  function commitSwitchEmployee(empId: string) {
    setPendingSwitchEmpId(null);
    setEditOverlay(null);
    setConfiguringForEmpId(null);
    setFormError(null);
    setExplicitEmpId(empId);
  }

  const saveSalaryStructure = useMutation({
    mutationFn: async () => {
      const targetEmpId = selectedEmpId;
      if (!targetEmpId) throw new Error("Select an employee first");
      const err = validateSalaryDraft(draft);
      if (err) throw new Error(err);
      const expectedVersion =
        salStructQ.data?.user_id === targetEmpId ? Number(salStructQ.data?.version ?? 0) : undefined;
      return api<any>(`/payroll/structures/${targetEmpId}`, {
        method: "PUT",
        body: {
          effective_from: draft.effective_from.trim(),
          basic: draft.basic.trim() || "0.00",
          hra: draft.hra.trim() || "0.00",
          da: draft.da.trim() || "0.00",
          special_allowance: draft.special_allowance.trim() || "0.00",
          other_earnings: draft.other_earnings.trim() || "0.00",
          epf_applicable: draft.epf_applicable,
          esi_applicable: draft.esi_applicable,
          pt_applicable: draft.pt_applicable,
          revision_reason: draft.revision_reason.trim() || "Salary structure update",
          expected_version: expectedVersion,
        },
      });
    },
    onSuccess: (res) => {
      setFormError(null);
      setEditOverlay(null);
      setConfiguringForEmpId(null);
      qc.invalidateQueries({ queryKey: ["hr-sal-struct", orgId, selectedEmpId] });
      qc.invalidateQueries({ queryKey: ["hr-sal-structures-all", orgId] });
      qc.invalidateQueries({ queryKey: ["hr-payroll-preview"] });
      qc.invalidateQueries({ queryKey: ["hr-payroll-runs"] });
      qc.invalidateQueries({ queryKey: ["org-admin-emps"] });
      if (res?.stale_drafts_flagged > 0) {
        toast(`Salary saved. ${res.stale_drafts_flagged} unlocked payroll draft(s) flagged for regeneration.`);
      } else if (res?.future_scheduled) {
        toast(`Future salary revision scheduled for ${draft.effective_from}`);
      } else {
        toast("Employee salary structure saved");
      }
    },
    onError: (e: any) => {
      const msg = e?.message ?? "Could not save salary structure";
      setFormError(msg);
      toast(msg, "error");
    },
  });

  const configuringNew = configuringForEmpId === selectedEmpId;
  const showEditor = dataReady && (isConfigured || configuringNew);

  const liveMonthlyGrossPaise = useMemo(() => computeDraftMonthlyGrossPaise(draft), [draft]);
  const liveAnnualisedGrossPaise =
    liveMonthlyGrossPaise !== null ? computeAnnualisedGrossPaise(liveMonthlyGrossPaise) : null;

  const revisions: any[] = dataReady ? salStructQ.data?.revisions ?? [] : [];
  const upcomingRevisions: any[] = dataReady ? salStructQ.data?.upcoming_revisions ?? [] : [];

  return (
    <Card style={{ gap: spacing.md }} testID="salary-structure-card">
      <View style={styles.headerRow}>
        <View style={{ flex: 1 }}>
          <T variant="h3">Individual Employee Salary Structure</T>
          <T variant="caption" color="muted">
            Organisation-scoped employee salary structures, effective dates, and revision history.
          </T>
        </View>
        {allStructuresQ.data && (
          <View
            testID="org-configured-gross-badge"
            style={[styles.summaryBadge, { backgroundColor: colors.brandTertiary, borderColor: colors.border }]}
          >
            <T variant="caption" color="muted">Combined Configured Gross</T>
            <T variant="bodyMedium" color="brandPrimary">
              {formatINR(allStructuresQ.data.configured_monthly_gross_total)} / mo
            </T>
            <T variant="caption" color="muted">
              {allStructuresQ.data.configured_count}/{allStructuresQ.data.employee_count} configured
            </T>
          </View>
        )}
      </View>

      <T variant="label">Select Employee</T>
      <View style={styles.pillRow}>
        {employees.map((e: any) => {
          const sel = selectedEmpId === e.id;
          const meta = summaryByEmpId[e.id];
          const subLabel = meta
            ? meta.configured
              ? formatINR(meta.fixed_monthly_gross, false)
              : "Not configured"
            : "";
          return (
            <Pressable
              key={e.id}
              testID={`sal-emp-pill-${e.employee_code}`}
              onPress={() => handleSelectEmployee(e.id)}
              style={[
                styles.empPill,
                {
                  backgroundColor: sel ? colors.brandPrimary : colors.surfaceSecondary,
                  borderColor: sel ? colors.brandPrimary : colors.border,
                },
              ]}
            >
              <T variant="caption" color={sel ? "#FFFFFF" : "onSurface"} style={{ fontWeight: "600" }}>
                {e.name} ({e.employee_code})
              </T>
              {!!subLabel && (
                <T variant="caption" color={sel ? "#E0F2FE" : "muted"} style={{ fontSize: 11 }}>
                  {e.designation} · {subLabel}
                </T>
              )}
            </Pressable>
          );
        })}
      </View>

      {/* Unsaved changes protection banner */}
      {pendingSwitchEmpId && (
        <View
          testID="salary-unsaved-warning"
          style={[styles.banner, { backgroundColor: colors.warningSoft, borderColor: colors.warning }]}
        >
          <View style={{ flex: 1, gap: 2 }}>
            <T variant="bodyMedium" color="warning">Unsaved Salary Changes</T>
            <T variant="caption" color="onSurfaceSecondary">
              You have unsaved edits for {selectedEmp?.name ?? "the current employee"}. Discard changes and switch?
            </T>
          </View>
          <View style={{ flexDirection: "row", gap: 8 }}>
            <Button
              small
              variant="secondary"
              title="Stay & Edit"
              testID="salary-stay-btn"
              onPress={() => setPendingSwitchEmpId(null)}
            />
            <Button
              small
              variant="danger"
              title="Discard & Switch"
              testID="salary-discard-switch-btn"
              onPress={() => commitSwitchEmployee(pendingSwitchEmpId)}
            />
          </View>
        </View>
      )}

      {/* Loading state — immediately clears previous employee values */}
      {(!dataReady && !!selectedEmpId) && (
        <View testID="salary-loading-indicator" style={styles.loadingBox}>
          <ActivityIndicator size="small" color={colors.brandPrimary} />
          <T variant="caption" color="muted">
            Loading salary structure for {selectedEmp?.name ?? "employee"}...
          </T>
        </View>
      )}

      {/* Not Configured state — never shows fabricated default values */}
      {dataReady && !isConfigured && !configuringNew && (
        <View
          testID="salary-not-configured-banner"
          style={[styles.notConfiguredBox, { backgroundColor: colors.surfaceSecondary, borderColor: colors.border }]}
        >
          <Ionicons name="document-text-outline" size={24} color={colors.brandPrimary} />
          <T variant="bodyMedium" color="onSurface">Salary Structure Not Configured</T>
          <T variant="caption" color="muted" style={{ textAlign: "center" }}>
            {salStructQ.data?.employee_name} ({salStructQ.data?.employee_code}) · {salStructQ.data?.designation} does not have a saved salary structure yet.
          </T>
          <Button
            small
            title="Configure Salary Structure"
            icon="add-circle-outline"
            testID="salary-configure-new-btn"
            onPress={() => {
              setEditOverlay({ empId: selectedEmpId, serverKey, draft: EMPTY_SALARY_DRAFT(todayIso) });
              setConfiguringForEmpId(selectedEmpId);
            }}
          />
        </View>
      )}

      {/* Salary Summary & Editor */}
      {showEditor && (
        <View style={{ gap: spacing.md }}>
          {/* Aqua Crystal Salary Summary Panel */}
          <View
            testID="salary-summary-panel"
            style={[styles.summaryPanel, { backgroundColor: colors.brandTertiary, borderColor: colors.border }]}
          >
            <View style={styles.summaryTopRow}>
              <View>
                <T variant="bodyMedium" color="onSurface">
                  {salStructQ.data?.employee_name} ({salStructQ.data?.employee_code})
                </T>
                <T variant="caption" color="muted">
                  {salStructQ.data?.department} · {salStructQ.data?.designation}
                </T>
              </View>
              <View
                testID="salary-config-status-badge"
                style={[
                  styles.statusChip,
                  { backgroundColor: isConfigured ? colors.successSoft : colors.warningSoft },
                ]}
              >
                <T variant="caption" color={isConfigured ? "success" : "warning"} style={{ fontWeight: "600" }}>
                  {isConfigured ? "Configured" : "New Structure"}
                </T>
              </View>
            </View>

            <View style={styles.metricsGrid}>
              <View style={[styles.metricBox, { backgroundColor: colors.surface }]}>
                <T variant="caption" color="muted">Monthly Gross Salary</T>
                <T variant="h3" color="brandPrimary" testID="salary-monthly-gross-display">
                  {liveMonthlyGrossPaise !== null ? formatINR(paiseToDecimalString(liveMonthlyGrossPaise)) : "Invalid"}
                </T>
              </View>
              <View style={[styles.metricBox, { backgroundColor: colors.surface }]}>
                <T variant="caption" color="muted">Annualised Gross Salary</T>
                <T variant="h3" color="onSurface" testID="salary-annualised-gross-display">
                  {liveAnnualisedGrossPaise !== null ? formatINR(paiseToDecimalString(liveAnnualisedGrossPaise)) : "Invalid"}
                </T>
              </View>
              <View style={[styles.metricBox, { backgroundColor: colors.surface }]}>
                <T variant="caption" color="muted">Effective From</T>
                <T variant="bodyMedium" color="onSurface" testID="salary-effective-from-display">
                  {draft.effective_from || "—"}
                </T>
              </View>
            </View>

            <T variant="caption" color="muted">
              Note: Annualised Gross reflects 12 × monthly gross earnings and excludes employer-side statutory contributions (not CTC).
            </T>

            {upcomingRevisions.length > 0 && (
              <View style={[styles.upcomingNote, { backgroundColor: colors.surface, borderColor: colors.border }]}>
                <T variant="caption" color="brandPrimary" style={{ fontWeight: "600" }}>
                  Scheduled Future Revision: {formatINR(upcomingRevisions[0].new_gross)} effective {upcomingRevisions[0].effective_from} ({upcomingRevisions[0].reason})
                </T>
              </View>
            )}
          </View>

          {/* Editable Components */}
          <View style={styles.pillRow}>
            <View style={{ flex: 1, minWidth: 110 }}>
              <Field
                label="Basic (₹)"
                testID="sal-input-basic"
                value={draft.basic}
                onChangeText={(v) => updateDraft((d) => ({ ...d, basic: v }))}
                placeholder="0.00"
              />
            </View>
            <View style={{ flex: 1, minWidth: 110 }}>
              <Field
                label="HRA (₹)"
                testID="sal-input-hra"
                value={draft.hra}
                onChangeText={(v) => updateDraft((d) => ({ ...d, hra: v }))}
                placeholder="0.00"
              />
            </View>
            <View style={{ flex: 1, minWidth: 110 }}>
              <Field
                label="DA (₹)"
                testID="sal-input-da"
                value={draft.da}
                onChangeText={(v) => updateDraft((d) => ({ ...d, da: v }))}
                placeholder="0.00"
              />
            </View>
            <View style={{ flex: 1, minWidth: 110 }}>
              <Field
                label="Special Allow (₹)"
                testID="sal-input-special"
                value={draft.special_allowance}
                onChangeText={(v) => updateDraft((d) => ({ ...d, special_allowance: v }))}
                placeholder="0.00"
              />
            </View>
          </View>

          <View style={styles.pillRow}>
            <View style={{ flex: 1, minWidth: 130 }}>
              <Field
                label="Effective From (YYYY-MM-DD)"
                testID="sal-input-effective-from"
                value={draft.effective_from}
                onChangeText={(v) => updateDraft((d) => ({ ...d, effective_from: v }))}
              />
            </View>
            <View style={{ flex: 2, minWidth: 160 }}>
              <Field
                label="Revision Reason"
                testID="sal-input-reason"
                value={draft.revision_reason}
                onChangeText={(v) => updateDraft((d) => ({ ...d, revision_reason: v }))}
                placeholder="e.g. Annual increment or initial setup"
              />
            </View>
          </View>

          <View style={styles.pillRow}>
            {(
              [
                ["epf_applicable", "EPF"],
                ["esi_applicable", "ESI"],
                ["pt_applicable", "PT"],
              ] as const
            ).map(([field, label]) => {
              const on = draft[field];
              return (
                <Pressable
                  key={field}
                  testID={`sal-toggle-${label.toLowerCase()}`}
                  onPress={() => updateDraft((d) => ({ ...d, [field]: !d[field] }))}
                  style={[
                    styles.flagPill,
                    { backgroundColor: on ? colors.brandPrimary : colors.surfaceSecondary },
                  ]}
                >
                  <T variant="caption" color={on ? "#FFFFFF" : "muted"}>
                    {label}: {on ? "Enabled" : "Disabled"}
                  </T>
                </Pressable>
              );
            })}
          </View>

          {formError && (
            <T variant="caption" color="error" testID="salary-form-error">
              {formError}
            </T>
          )}

          <View style={styles.pillRow}>
            <Button
              small
              title="Save Salary Structure"
              icon="save-outline"
              testID="save-salary-structure-btn"
              loading={saveSalaryStructure.isPending}
              onPress={() => saveSalaryStructure.mutate()}
            />
            {isDirty && (
              <Button
                small
                variant="secondary"
                title="Reset Changes"
                onPress={() => {
                  setEditOverlay(null);
                  setFormError(null);
                }}
              />
            )}
          </View>

          {/* Salary Revision History */}
          <View style={{ gap: spacing.xs }} testID="salary-revision-history">
            <T variant="label">Salary Revision History ({revisions.length})</T>
            {revisions.length === 0 ? (
              <T variant="caption" color="muted">No saved salary revisions yet.</T>
            ) : (
              revisions.slice(0, 6).map((rev: any) => (
                <View
                  key={rev.id}
                  style={[styles.revRow, { borderColor: colors.divider, backgroundColor: colors.surfaceSecondary }]}
                >
                  <View style={{ flex: 1 }}>
                    <T variant="caption" color="onSurface" style={{ fontWeight: "600" }}>
                      Effective {rev.effective_from} · {formatINR(rev.new_gross)}/mo
                      {rev.previous_gross ? ` (from ${formatINR(rev.previous_gross)})` : " (Initial)"}
                    </T>
                    <T variant="caption" color="muted">
                      {rev.reason || "Salary structure update"} · Basic {formatINR(rev.basic ?? 0, false)}, HRA {formatINR(rev.hra ?? 0, false)}, DA {formatINR(rev.da ?? 0, false)}, Spl {formatINR(rev.special_allowance ?? 0, false)}
                    </T>
                  </View>
                </View>
              ))
            )}
          </View>
        </View>
      )}
    </Card>
  );
}

const styles = StyleSheet.create({
  headerRow: { flexDirection: "row", flexWrap: "wrap", alignItems: "center", justifyContent: "space-between", gap: spacing.sm },
  summaryBadge: { paddingHorizontal: spacing.md, paddingVertical: spacing.xs, borderRadius: radius.md, borderWidth: 1, alignItems: "flex-end" },
  pillRow: { flexDirection: "row", flexWrap: "wrap", gap: spacing.sm, alignItems: "center" },
  empPill: { paddingHorizontal: 12, paddingVertical: 8, borderRadius: radius.md, borderWidth: 1 },
  flagPill: { paddingHorizontal: 12, paddingVertical: 7, borderRadius: radius.pill },
  banner: { flexDirection: "row", flexWrap: "wrap", alignItems: "center", gap: spacing.sm, padding: spacing.md, borderRadius: radius.md, borderWidth: 1 },
  loadingBox: { flexDirection: "row", alignItems: "center", gap: spacing.sm, paddingVertical: spacing.lg, justifyContent: "center" },
  notConfiguredBox: { alignItems: "center", gap: spacing.sm, padding: spacing.lg, borderRadius: radius.md, borderWidth: 1 },
  summaryPanel: { padding: spacing.md, borderRadius: radius.md, borderWidth: 1, gap: spacing.sm },
  summaryTopRow: { flexDirection: "row", justifyContent: "space-between", alignItems: "center", gap: spacing.sm },
  statusChip: { paddingHorizontal: 10, paddingVertical: 4, borderRadius: radius.pill },
  metricsGrid: { flexDirection: "row", flexWrap: "wrap", gap: spacing.sm },
  metricBox: { flex: 1, minWidth: 140, padding: spacing.sm, borderRadius: radius.sm },
  upcomingNote: { padding: spacing.sm, borderRadius: radius.sm, borderWidth: 1 },
  revRow: { padding: spacing.sm, borderRadius: radius.sm, borderWidth: 1 },
});
