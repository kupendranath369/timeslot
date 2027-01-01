import React, { useMemo, useState } from "react";
import { ActivityIndicator, Pressable, ScrollView, StyleSheet, View } from "react-native";
import { Ionicons } from "@react-native-vector-icons/ionicons";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { api } from "@/src/api";
import { useAuth } from "@/src/auth";
import { radius, spacing, useTheme } from "@/src/theme";
import { Button, Card, Field, T } from "./ui";
import {
  EMPTY_SALARY_DRAFT,
  SalaryBreakupTemplate,
  SalaryFormDraft,
  applyBreakupTemplateToGross,
  classifySalaryChange,
  computeAnnualisedGrossPaise,
  computeChangedSalaryFields,
  computeDraftMonthlyGrossPaise,
  formatINR,
  hasMeaningfulSalaryChanges,
  hydrateDraftFromStructure,
  isMidMonthEffectiveDate,
  isSalaryDraftDirty,
  paiseToDecimalString,
  resolveEffectivePredecessor,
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

type StatusFilter = "all" | "configured" | "not_configured" | "pending_revision";
type EntryMode = "detailed" | "gross_template";

export function SalaryStructureCard({ employees, allowed, toast }: Props) {
  const { colors } = useTheme();
  const { user } = useAuth();
  const qc = useQueryClient();
  const orgId = user?.org_id ?? "unknown";
  const todayIso = useMemo(() => new Date().toISOString().slice(0, 10), []);

  // Dashboard filters
  const [searchText, setSearchText] = useState("");
  const [statusFilter, setStatusFilter] = useState<StatusFilter>("all");
  const [deptFilter, setDeptFilter] = useState<string>("all");
  const [desigFilter, setDesigFilter] = useState<string>("all");

  // Selection & editor state
  const [explicitEmpId, setExplicitEmpId] = useState<string>("");
  const [pendingSwitchEmpId, setPendingSwitchEmpId] = useState<string | null>(null);
  const [editOverlay, setEditOverlay] = useState<EditOverlay | null>(null);
  const [configuringForEmpId, setConfiguringForEmpId] = useState<string | null>(null);
  const [entryMode, setEntryMode] = useState<EntryMode>("detailed");
  const [grossInput, setGrossInput] = useState<string>("");
  const [selectedTemplateId, setSelectedTemplateId] = useState<string>("");
  const [showTplBuilder, setShowTplBuilder] = useState(false);
  const [newTplName, setNewTplName] = useState("");
  const [newTplBasic, setNewTplBasic] = useState("50");
  const [newTplHra, setNewTplHra] = useState("25");
  const [newTplDa, setNewTplDa] = useState("10");
  const [newTplSpl, setNewTplSpl] = useState("15");
  const [confirmingSave, setConfirmingSave] = useState(false);
  const [showAllHistory, setShowAllHistory] = useState(false);
  const [formError, setFormError] = useState<string | null>(null);

  const selectedEmpId = explicitEmpId || employees[0]?.id || "";

  const allStructuresQ = useQuery({
    queryKey: ["hr-sal-structures-all", orgId],
    queryFn: () => api<any>("/payroll/structures"),
    enabled: allowed,
  });

  const templatesQ = useQuery({
    queryKey: ["hr-sal-templates", orgId],
    queryFn: () => api<{ templates: SalaryBreakupTemplate[] }>("/payroll/salary-templates"),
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
    setConfirmingSave(false);
    setEditOverlay({
      empId: selectedEmpId,
      serverKey,
      draft: updater(draft),
    });
  };

  const revisions: any[] = dataReady ? salStructQ.data?.revisions ?? [] : [];
  const predecessorInfo = dataReady
    ? resolveEffectivePredecessor(revisions, salStructQ.data?.structure ?? null, draft.effective_from)
    : {
        predecessor: null,
        sameDateRevision: null,
        priorRevision: null,
        isSameDateConflict: false,
        predecessorGrossPaise: null,
        predecessorEffectiveFrom: null,
      };
  const duplicateCompareDraft =
    predecessorInfo.sameDateRevision
      ? hydrateDraftFromStructure(predecessorInfo.sameDateRevision, todayIso)
      : baseline;

  const isDirty = useMemo(
    () => dataReady && isSalaryDraftDirty(draft, baseline),
    [dataReady, draft, baseline],
  );
  const hasMeaningfulChanges = dataReady
    ? !isConfigured || hasMeaningfulSalaryChanges(draft, duplicateCompareDraft)
    : false;

  const selectedEmp = useMemo(
    () => employees.find((e) => e.id === selectedEmpId) ?? null,
    [employees, selectedEmpId],
  );

  const dashboardItems: any[] = useMemo(() => allStructuresQ.data?.items ?? [], [allStructuresQ.data]);
  const summaryByEmpId = useMemo(() => {
    const map: Record<string, any> = {};
    for (const item of dashboardItems) {
      map[item.user_id] = item;
    }
    return map;
  }, [dashboardItems]);

  const filteredDashboardItems = useMemo(() => {
    const q = searchText.trim().toLowerCase();
    return dashboardItems.filter((item) => {
      if (statusFilter === "configured" && !item.configured) return false;
      if (statusFilter === "not_configured" && item.configured) return false;
      if (statusFilter === "pending_revision" && !item.pending_revision) return false;
      if (deptFilter !== "all" && item.department !== deptFilter) return false;
      if (desigFilter !== "all" && item.designation !== desigFilter) return false;
      if (q) {
        const hay = `${item.employee_name ?? ""} ${item.employee_code ?? ""} ${item.department ?? ""} ${item.designation ?? ""}`.toLowerCase();
        if (!hay.includes(q)) return false;
      }
      return true;
    });
  }, [dashboardItems, searchText, statusFilter, deptFilter, desigFilter]);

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
    setConfirmingSave(false);
    setShowAllHistory(false);
    setFormError(null);
    setExplicitEmpId(empId);
  }

  const templates: SalaryBreakupTemplate[] = useMemo(() => templatesQ.data?.templates ?? [], [templatesQ.data]);
  const activeTemplate = useMemo(
    () => templates.find((t) => t.id === selectedTemplateId) ?? templates[0] ?? null,
    [templates, selectedTemplateId],
  );

  const saveTemplateMut = useMutation({
    mutationFn: async () => {
      if (!newTplName.trim()) throw new Error("Template name is required");
      const nextList: SalaryBreakupTemplate[] = [
        ...templates,
        {
          name: newTplName.trim(),
          basic_pct: newTplBasic.trim() || "0",
          hra_pct: newTplHra.trim() || "0",
          da_pct: newTplDa.trim() || "0",
          special_allowance_pct: newTplSpl.trim() || "0",
        },
      ];
      return api<any>("/payroll/salary-templates", { method: "PUT", body: nextList });
    },
    onSuccess: (res) => {
      setNewTplName("");
      setShowTplBuilder(false);
      if (res?.templates?.length) {
        setSelectedTemplateId(res.templates[res.templates.length - 1].id ?? "");
      }
      qc.invalidateQueries({ queryKey: ["hr-sal-templates", orgId] });
      toast("Salary breakup template saved");
    },
    onError: (e: any) => toast(e?.message ?? "Could not save template", "error"),
  });

  function applySelectedTemplate() {
    if (!activeTemplate) {
      setFormError("Configure an institutional salary breakup template first.");
      return;
    }
    const split = applyBreakupTemplateToGross(grossInput, activeTemplate);
    if (!split) {
      setFormError("Enter a valid non-negative monthly gross salary.");
      return;
    }
    setFormError(null);
    updateDraft((d) => ({
      ...d,
      basic: split.basic,
      hra: split.hra,
      da: split.da,
      special_allowance: split.special_allowance,
    }));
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
          additional_allowances: draft.additional_allowances.map((a) => ({
            name: a.name.trim(),
            amount: a.amount.trim() || "0.00",
            taxable: a.taxable,
          })),
          epf_applicable: draft.epf_applicable,
          esi_applicable: draft.esi_applicable,
          pt_applicable: draft.pt_applicable,
          revision_reason: draft.revision_reason.trim() || "Salary structure update",
          entry_mode: entryMode,
          template_name: entryMode === "gross_template" ? activeTemplate?.name ?? null : null,
          expected_version: expectedVersion,
        },
      });
    },
    onSuccess: (res) => {
      setFormError(null);
      setEditOverlay(null);
      setConfiguringForEmpId(null);
      setConfirmingSave(false);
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
      setConfirmingSave(false);
      // Refresh structure metadata on version conflict while preserving form input in editOverlay
      if (/concurrently/i.test(msg)) {
        qc.invalidateQueries({ queryKey: ["hr-sal-struct", orgId, selectedEmpId] });
      }
      toast(msg, "error");
    },
  });

  const configuringNew = configuringForEmpId === selectedEmpId;
  const showEditor = dataReady && (isConfigured || configuringNew);

  const liveMonthlyGrossPaise = useMemo(() => computeDraftMonthlyGrossPaise(draft), [draft]);
  const liveAnnualisedGrossPaise =
    liveMonthlyGrossPaise !== null ? computeAnnualisedGrossPaise(liveMonthlyGrossPaise) : null;

  const prevGrossPaise = predecessorInfo.predecessorGrossPaise;
  const prevAnnualisedPaise = prevGrossPaise !== null ? computeAnnualisedGrossPaise(prevGrossPaise) : null;
  const annualDiffPaise =
    prevAnnualisedPaise !== null && liveAnnualisedGrossPaise !== null
      ? liveAnnualisedGrossPaise - prevAnnualisedPaise
      : null;
  const changeInfo = classifySalaryChange(
    predecessorInfo.predecessor !== null,
    prevGrossPaise,
    liveMonthlyGrossPaise,
  );
  const changedComponentLabels = computeChangedSalaryFields(draft, predecessorInfo.predecessor);
  const isMidMonthRevision = isMidMonthEffectiveDate(draft.effective_from);
  const prorationPolicy = dataReady ? salStructQ.data?.proration_policy ?? null : null;
  const prorationMethodLabel =
    prorationPolicy?.proration_method === "working_days"
      ? "Working Days"
      : prorationPolicy?.proration_method === "fixed_divisor"
        ? `Fixed Divisor (${prorationPolicy?.fixed_divisor_days ?? 30} days)`
        : "Calendar Days";
  const midMonthPolicyConfirmed = Boolean(prorationPolicy?.mid_month_revision_confirmed);

  const visibleRevisions = showAllHistory ? revisions : revisions.slice(0, 6);
  const upcomingRevisions: any[] = dataReady ? salStructQ.data?.upcoming_revisions ?? [] : [];
  const selectedDashboardMeta = summaryByEmpId[selectedEmpId];

  return (
    <Card style={{ gap: spacing.md }} testID="salary-structure-card">
      <View style={styles.headerRow}>
        <View style={{ flex: 1 }}>
          <T variant="h3">Employee Salary Management Dashboard</T>
          <T variant="caption" color="muted">
            Manual salary configuration (optional for registration, attendance &amp; leave; required before payroll finalisation).
          </T>
        </View>
      </View>

      {/* 4 Summary Cards */}
      {allStructuresQ.data && (
        <View style={styles.summaryGrid} testID="salary-dashboard-summary-cards">
          <View style={[styles.kpiCard, { backgroundColor: colors.surfaceSecondary, borderColor: colors.border }]}>
            <T variant="caption" color="muted">Total Employees</T>
            <T variant="h3" color="onSurface">{allStructuresQ.data.employee_count}</T>
          </View>
          <View style={[styles.kpiCard, { backgroundColor: colors.successSoft, borderColor: colors.border }]}>
            <T variant="caption" color="muted">Salary Configured</T>
            <T variant="h3" color="success">{allStructuresQ.data.configured_count}</T>
          </View>
          <View
            style={[
              styles.kpiCard,
              {
                backgroundColor: allStructuresQ.data.unconfigured_count > 0 ? colors.warningSoft : colors.surfaceSecondary,
                borderColor: allStructuresQ.data.unconfigured_count > 0 ? colors.warning : colors.border,
              },
            ]}
          >
            <T variant="caption" color="muted">Salary Not Configured</T>
            <T variant="h3" color={allStructuresQ.data.unconfigured_count > 0 ? "warning" : "onSurface"}>
              {allStructuresQ.data.unconfigured_count}
            </T>
          </View>
          <View
            testID="org-configured-gross-badge"
            style={[styles.kpiCard, { backgroundColor: colors.brandTertiary, borderColor: colors.border }]}
          >
            <T variant="caption" color="muted">Combined Configured Gross</T>
            <T variant="h3" color="brandPrimary">
              {formatINR(allStructuresQ.data.configured_monthly_gross_total)} / mo
            </T>
            <T variant="caption" color="muted">
              {allStructuresQ.data.configured_count}/{allStructuresQ.data.employee_count} configured
            </T>
          </View>
        </View>
      )}

      {/* Search & Filter Controls */}
      <View style={{ gap: spacing.xs }} testID="salary-dashboard-filters">
        <Field
          label="Search Employee (Name, ID, Department, Designation)"
          testID="salary-dashboard-search"
          value={searchText}
          onChangeText={setSearchText}
          placeholder="Search EMP5D01, Assistant Professor..."
        />
        <View style={styles.pillRow}>
          {(
            [
              ["all", "All"],
              ["configured", "Configured"],
              ["not_configured", "Not Configured"],
              ["pending_revision", "Pending Revision"],
            ] as const
          ).map(([key, label]) => (
            <Pressable
              key={key}
              testID={`sal-filter-${key}`}
              onPress={() => setStatusFilter(key)}
              style={[
                styles.filterPill,
                {
                  backgroundColor: statusFilter === key ? colors.brandPrimary : colors.surfaceSecondary,
                  borderColor: colors.border,
                },
              ]}
            >
              <T variant="caption" color={statusFilter === key ? "#FFFFFF" : "onSurface"}>{label}</T>
            </Pressable>
          ))}
          {(allStructuresQ.data?.departments ?? []).length > 1 && (
            <Pressable
              onPress={() => {
                const depts: string[] = ["all", ...(allStructuresQ.data?.departments ?? [])];
                setDeptFilter(depts[(depts.indexOf(deptFilter) + 1) % depts.length]);
              }}
              style={[styles.filterPill, { backgroundColor: colors.surfaceSecondary, borderColor: colors.border }]}
            >
              <T variant="caption" color="onSurface">Dept: {deptFilter === "all" ? "All" : deptFilter}</T>
            </Pressable>
          )}
          {(allStructuresQ.data?.designations ?? []).length > 1 && (
            <Pressable
              onPress={() => {
                const desigs: string[] = ["all", ...(allStructuresQ.data?.designations ?? [])];
                setDesigFilter(desigs[(desigs.indexOf(desigFilter) + 1) % desigs.length]);
              }}
              style={[styles.filterPill, { backgroundColor: colors.surfaceSecondary, borderColor: colors.border }]}
            >
              <T variant="caption" color="onSurface">Role: {desigFilter === "all" ? "All" : desigFilter}</T>
            </Pressable>
          )}
        </View>
      </View>

      {/* Employee-Wise Salary Table */}
      {filteredDashboardItems.length > 0 && (
        <ScrollView horizontal showsHorizontalScrollIndicator testID="salary-dashboard-table">
          <View style={[styles.table, { borderColor: colors.border }]}>
            <View style={[styles.tRow, styles.tHeader, { backgroundColor: colors.brandTertiary, borderBottomColor: colors.border }]}>
              <T variant="caption" style={[styles.colEmp, styles.th]}>Employee</T>
              <T variant="caption" style={[styles.colDept, styles.th]}>Department / Role</T>
              <T variant="caption" style={[styles.colNum, styles.th]}>Monthly Gross</T>
              <T variant="caption" style={[styles.colNum, styles.th]}>Annualised Gross</T>
              <T variant="caption" style={[styles.colDate, styles.th]}>Effective</T>
              <T variant="caption" style={[styles.colStatus, styles.th]}>Status</T>
              <T variant="caption" style={[styles.colAct, styles.th]}>Action</T>
            </View>
            {filteredDashboardItems.map((item: any) => {
              const sel = selectedEmpId === item.user_id;
              return (
                <View
                  key={item.user_id}
                  testID={`sal-dash-row-${item.employee_code}`}
                  style={[
                    styles.tRow,
                    {
                      borderBottomColor: colors.divider,
                      backgroundColor: sel ? colors.surfaceSecondary : colors.surface,
                    },
                  ]}
                >
                  <View style={styles.colEmp}>
                    <T variant="caption" color="onSurface" style={{ fontWeight: "600" }}>{item.employee_name}</T>
                    <T variant="caption" color="muted">{item.employee_code}</T>
                  </View>
                  <View style={styles.colDept}>
                    <T variant="caption" color="onSurface">{item.department}</T>
                    <T variant="caption" color="muted">{item.designation}</T>
                  </View>
                  <T variant="caption" style={styles.colNum}>
                    {item.configured ? formatINR(item.fixed_monthly_gross) : "—"}
                  </T>
                  <T variant="caption" style={styles.colNum}>
                    {item.configured ? formatINR(item.annualised_gross) : "—"}
                  </T>
                  <T variant="caption" style={styles.colDate}>
                    {item.effective_from || "—"}
                  </T>
                  <View style={styles.colStatus}>
                    <T variant="caption" color={item.configured ? "success" : "warning"} style={{ fontWeight: "600" }}>
                      {item.configured ? "Configured" : "Salary Not Configured"}
                    </T>
                    {item.pending_revision && (
                      <T variant="caption" color="brandPrimary" style={{ fontSize: 11 }}>
                        Rev {item.next_revision_effective_from}
                      </T>
                    )}
                  </View>
                  <View style={styles.colAct}>
                    <Button
                      small
                      variant={sel ? "primary" : "secondary"}
                      title={item.configured ? "Edit Salary" : "Configure Salary"}
                      testID={`sal-emp-pill-${item.employee_code}`}
                      onPress={() => handleSelectEmployee(item.user_id)}
                    />
                  </View>
                </View>
              );
            })}
          </View>
        </ScrollView>
      )}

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
            <Button small variant="secondary" title="Stay & Edit" testID="salary-stay-btn" onPress={() => setPendingSwitchEmpId(null)} />
            <Button small variant="danger" title="Discard & Switch" testID="salary-discard-switch-btn" onPress={() => commitSwitchEmployee(pendingSwitchEmpId)} />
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

      {/* Not Configured state — never fabricates salary */}
      {dataReady && !isConfigured && !configuringNew && (
        <View
          testID="salary-not-configured-banner"
          style={[styles.notConfiguredBox, { backgroundColor: colors.surfaceSecondary, borderColor: colors.border }]}
        >
          <Ionicons name="document-text-outline" size={24} color={colors.brandPrimary} />
          <T variant="bodyMedium" color="onSurface">Salary Not Configured</T>
          <T variant="caption" color="muted" style={{ textAlign: "center" }}>
            {salStructQ.data?.employee_name} ({salStructQ.data?.employee_code}) · {salStructQ.data?.designation} has no verified salary structure. Excluded from payroll totals until configured.
          </T>
          {selectedDashboardMeta?.legacy_profile_monthly_gross && (
            <T variant="caption" color="warning" style={{ textAlign: "center" }}>
              Legacy profile salary on record: {formatINR(selectedDashboardMeta.legacy_profile_monthly_gross)} (not used in payroll until reviewed and confirmed).
            </T>
          )}
          <View style={styles.pillRow}>
            <Button
              small
              title="Configure Salary Structure"
              icon="add-circle-outline"
              testID="salary-configure-new-btn"
              onPress={() => {
                setEditOverlay({ empId: selectedEmpId, serverKey, draft: EMPTY_SALARY_DRAFT(todayIso) });
                setConfiguringForEmpId(selectedEmpId);
                setEntryMode("detailed");
              }}
            />
            {selectedDashboardMeta?.legacy_profile_monthly_gross && (
              <Button
                small
                variant="secondary"
                title="Review & Adopt Legacy Gross"
                testID="salary-adopt-legacy-btn"
                onPress={() => {
                  setEditOverlay({
                    empId: selectedEmpId,
                    serverKey,
                    draft: {
                      ...EMPTY_SALARY_DRAFT(todayIso),
                      revision_reason: "Adopted from legacy profile salary after HR review",
                    },
                  });
                  setGrossInput(String(selectedDashboardMeta.legacy_profile_monthly_gross));
                  setConfiguringForEmpId(selectedEmpId);
                  setEntryMode("gross_template");
                }}
              />
            )}
          </View>
        </View>
      )}

      {/* Salary Summary & Dual-Mode Editor */}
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
                style={[styles.statusChip, { backgroundColor: isConfigured ? colors.successSoft : colors.warningSoft }]}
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

          {/* Dual Entry Mode Selector */}
          <View style={styles.pillRow} testID="salary-entry-mode-selector">
            <Pressable
              testID="entry-mode-gross-template"
              onPress={() => setEntryMode("gross_template")}
              style={[
                styles.filterPill,
                { backgroundColor: entryMode === "gross_template" ? colors.brandPrimary : colors.surfaceSecondary, borderColor: colors.border },
              ]}
            >
              <T variant="caption" color={entryMode === "gross_template" ? "#FFFFFF" : "onSurface"}>
                Mode A: Monthly Gross + Template
              </T>
            </Pressable>
            <Pressable
              testID="entry-mode-detailed"
              onPress={() => setEntryMode("detailed")}
              style={[
                styles.filterPill,
                { backgroundColor: entryMode === "detailed" ? colors.brandPrimary : colors.surfaceSecondary, borderColor: colors.border },
              ]}
            >
              <T variant="caption" color={entryMode === "detailed" ? "#FFFFFF" : "onSurface"}>
                Mode B: Detailed Structure
              </T>
            </Pressable>
          </View>

          {/* Mode A Panel — Institution-Configured Breakup Templates */}
          {entryMode === "gross_template" && (
            <View
              testID="salary-mode-a-panel"
              style={[styles.modeAPanel, { backgroundColor: colors.surfaceSecondary, borderColor: colors.border }]}
            >
              <View style={styles.pillRow}>
                <View style={{ flex: 1, minWidth: 160 }}>
                  <Field
                    label="Target Monthly Gross (₹)"
                    testID="sal-mode-a-gross-input"
                    value={grossInput}
                    onChangeText={setGrossInput}
                    placeholder="e.g. 60000.00"
                  />
                </View>
                <Button
                  small
                  title="Apply Template"
                  testID="sal-apply-template-btn"
                  onPress={applySelectedTemplate}
                />
                <Button
                  small
                  variant="secondary"
                  title={showTplBuilder ? "Close Template Form" : "New Template"}
                  testID="sal-new-template-toggle"
                  onPress={() => setShowTplBuilder((v) => !v)}
                />
              </View>

              {templates.length === 0 ? (
                <T variant="caption" color="warning">
                  No institutional breakup templates configured yet. Create a template (percentages must sum to 100%) or switch to Mode B for manual entry.
                </T>
              ) : (
                <View style={styles.pillRow}>
                  {templates.map((t) => {
                    const sel = activeTemplate?.id === t.id;
                    return (
                      <Pressable
                        key={t.id || t.name}
                        testID={`sal-template-pill-${t.name}`}
                        onPress={() => setSelectedTemplateId(t.id || "")}
                        style={[
                          styles.filterPill,
                          { backgroundColor: sel ? colors.brandPrimary : colors.surface, borderColor: colors.border },
                        ]}
                      >
                        <T variant="caption" color={sel ? "#FFFFFF" : "onSurface"}>
                          {t.name} ({t.basic_pct}/{t.hra_pct}/{t.da_pct}/{t.special_allowance_pct}%)
                        </T>
                      </Pressable>
                    );
                  })}
                </View>
              )}

              {showTplBuilder && (
                <View style={{ gap: spacing.xs, paddingTop: spacing.xs }} testID="sal-template-builder">
                  <Field label="Template Name" testID="tpl-name-input" value={newTplName} onChangeText={setNewTplName} placeholder="e.g. Faculty Standard" />
                  <View style={styles.pillRow}>
                    <View style={{ flex: 1, minWidth: 80 }}><Field label="Basic %" testID="tpl-basic-input" value={newTplBasic} onChangeText={setNewTplBasic} /></View>
                    <View style={{ flex: 1, minWidth: 80 }}><Field label="HRA %" testID="tpl-hra-input" value={newTplHra} onChangeText={setNewTplHra} /></View>
                    <View style={{ flex: 1, minWidth: 80 }}><Field label="DA %" testID="tpl-da-input" value={newTplDa} onChangeText={setNewTplDa} /></View>
                    <View style={{ flex: 1, minWidth: 80 }}><Field label="Special %" testID="tpl-spl-input" value={newTplSpl} onChangeText={setNewTplSpl} /></View>
                  </View>
                  <View style={{ alignSelf: "flex-start" }}>
                    <Button
                      small
                      title="Save Institutional Template"
                      testID="save-template-btn"
                      loading={saveTemplateMut.isPending}
                      onPress={() => saveTemplateMut.mutate()}
                    />
                  </View>
                </View>
              )}
            </View>
          )}

          {/* Editable Core Components (Always reviewable/adjustable before confirmation) */}
          <View style={styles.pillRow}>
            <View style={{ flex: 1, minWidth: 110 }}>
              <Field label="Basic (₹)" testID="sal-input-basic" value={draft.basic} onChangeText={(v) => updateDraft((d) => ({ ...d, basic: v }))} placeholder="0.00" />
            </View>
            <View style={{ flex: 1, minWidth: 110 }}>
              <Field label="HRA (₹)" testID="sal-input-hra" value={draft.hra} onChangeText={(v) => updateDraft((d) => ({ ...d, hra: v }))} placeholder="0.00" />
            </View>
            <View style={{ flex: 1, minWidth: 110 }}>
              <Field label="DA (₹)" testID="sal-input-da" value={draft.da} onChangeText={(v) => updateDraft((d) => ({ ...d, da: v }))} placeholder="0.00" />
            </View>
            <View style={{ flex: 1, minWidth: 110 }}>
              <Field label="Special Allow (₹)" testID="sal-input-special" value={draft.special_allowance} onChangeText={(v) => updateDraft((d) => ({ ...d, special_allowance: v }))} placeholder="0.00" />
            </View>
          </View>

          {/* Additional Named Allowances */}
          <View style={{ gap: spacing.xs }} testID="additional-allowances-section">
            <View style={styles.summaryTopRow}>
              <T variant="label">Additional Named Allowances ({draft.additional_allowances.length})</T>
              <Button
                small
                variant="secondary"
                title="Add Allowance"
                icon="add-outline"
                testID="add-allowance-btn"
                onPress={() =>
                  updateDraft((d) => ({
                    ...d,
                    additional_allowances: [...d.additional_allowances, { name: "", amount: "0.00", taxable: true }],
                  }))
                }
              />
            </View>
            {draft.additional_allowances.map((al, idx) => (
              <View key={`al-${idx}`} style={styles.pillRow}>
                <View style={{ flex: 2, minWidth: 140 }}>
                  <Field
                    label="Allowance Name"
                    testID={`allowance-name-${idx}`}
                    value={al.name}
                    onChangeText={(v) =>
                      updateDraft((d) => ({
                        ...d,
                        additional_allowances: d.additional_allowances.map((x, i) => (i === idx ? { ...x, name: v } : x)),
                      }))
                    }
                    placeholder="e.g. Academic Allowance"
                  />
                </View>
                <View style={{ flex: 1, minWidth: 100 }}>
                  <Field
                    label="Amount (₹)"
                    testID={`allowance-amount-${idx}`}
                    value={al.amount}
                    onChangeText={(v) =>
                      updateDraft((d) => ({
                        ...d,
                        additional_allowances: d.additional_allowances.map((x, i) => (i === idx ? { ...x, amount: v } : x)),
                      }))
                    }
                  />
                </View>
                <Pressable
                  onPress={() =>
                    updateDraft((d) => ({
                      ...d,
                      additional_allowances: d.additional_allowances.map((x, i) => (i === idx ? { ...x, taxable: !x.taxable } : x)),
                    }))
                  }
                  style={[styles.filterPill, { backgroundColor: colors.surfaceSecondary, borderColor: colors.border }]}
                >
                  <T variant="caption" color="onSurface">{al.taxable ? "Taxable" : "Non-Taxable"}</T>
                </Pressable>
                <Button
                  small
                  variant="danger"
                  title="Remove"
                  onPress={() =>
                    updateDraft((d) => ({
                      ...d,
                      additional_allowances: d.additional_allowances.filter((_, i) => i !== idx),
                    }))
                  }
                />
              </View>
            ))}
          </View>

          <View style={styles.pillRow}>
            <View style={{ flex: 1, minWidth: 130 }}>
              <Field label="Effective From (YYYY-MM-DD)" testID="sal-input-effective-from" value={draft.effective_from} onChangeText={(v) => updateDraft((d) => ({ ...d, effective_from: v }))} />
            </View>
            <View style={{ flex: 2, minWidth: 160 }}>
              <Field label="Revision Reason" testID="sal-input-reason" value={draft.revision_reason} onChangeText={(v) => updateDraft((d) => ({ ...d, revision_reason: v }))} placeholder="e.g. Annual increment or initial setup" />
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
                  style={[styles.flagPill, { backgroundColor: on ? colors.brandPrimary : colors.surfaceSecondary }]}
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

          {/* Rich Responsive Save Confirmation Summary */}
          {confirmingSave ? (
            <View
              testID="salary-save-confirmation-box"
              style={[styles.confirmPanel, { backgroundColor: colors.brandTertiary, borderColor: colors.brandPrimary }]}
            >
              <View style={styles.summaryTopRow}>
                <T variant="bodyMedium" color="brandPrimary" style={{ fontWeight: "700" }}>
                  Confirm Salary Structure Save
                </T>
                <View style={[styles.statusChip, { backgroundColor: colors.surface }]}>
                  <T variant="caption" color="brandPrimary" style={{ fontWeight: "600" }} testID="confirm-change-type-label">
                    {changeInfo.label}
                  </T>
                </View>
              </View>

              <T variant="caption" color="onSurface" style={{ fontWeight: "600" }}>
                {salStructQ.data?.employee_name} ({salStructQ.data?.employee_code}) · {salStructQ.data?.department} · {salStructQ.data?.designation}
              </T>
              <T variant="caption" color="onSurfaceSecondary" testID="confirm-prev-effective-date">
                {predecessorInfo.predecessorEffectiveFrom
                  ? `Previous Applicable Salary: ${prevGrossPaise !== null ? formatINR(paiseToDecimalString(prevGrossPaise)) : "—"} (effective ${predecessorInfo.predecessorEffectiveFrom})`
                  : "Previous Applicable Salary: None (Initial Assignment)"}
              </T>
              <T variant="caption" color="onSurfaceSecondary" testID="confirm-proposed-effective-date">
                Proposed Effective From: {draft.effective_from} · Reason: {draft.revision_reason.trim() || "Salary structure update"}
              </T>

              {predecessorInfo.isSameDateConflict && (
                <View
                  testID="confirm-same-date-notice"
                  style={[styles.warnBox, { backgroundColor: colors.warningSoft, borderColor: colors.warning }]}
                >
                  <T variant="caption" color="warning" style={{ fontWeight: "600" }}>
                    Same-date revision notice: An existing salary revision already starts on {draft.effective_from}. Saving will supersede that date&apos;s structure.
                  </T>
                </View>
              )}

              {isMidMonthRevision && (
                <View
                  testID="confirm-mid-month-proration-box"
                  style={[
                    styles.warnBox,
                    {
                      backgroundColor: midMonthPolicyConfirmed ? colors.surface : colors.warningSoft,
                      borderColor: midMonthPolicyConfirmed ? colors.border : colors.warning,
                    },
                  ]}
                >
                  <T
                    variant="caption"
                    color={midMonthPolicyConfirmed ? "onSurface" : "warning"}
                    style={{ fontWeight: "600" }}
                  >
                    Mid-Month Revision ({draft.effective_from}) · Proration Method: {prorationMethodLabel} · Policy:{" "}
                    {midMonthPolicyConfirmed ? "Confirmed" : "Unconfirmed"}
                  </T>
                  {!midMonthPolicyConfirmed && (
                    <T variant="caption" color="warning">
                      Warning: Mid-month proration policy is not yet confirmed. Confirm the proration policy under Payroll Reconciliation before approving payroll for this month.
                    </T>
                  )}
                </View>
              )}

              <View style={styles.metricsGrid}>
                <View style={[styles.metricBox, { backgroundColor: colors.surface }]}>
                  <T variant="caption" color="muted">Monthly Gross</T>
                  <T variant="bodyMedium" color="brandPrimary" testID="confirm-monthly-gross">
                    {prevGrossPaise !== null ? `${formatINR(paiseToDecimalString(prevGrossPaise))} → ` : ""}
                    {liveMonthlyGrossPaise !== null ? formatINR(paiseToDecimalString(liveMonthlyGrossPaise)) : "—"}
                  </T>
                  {changeInfo.diffPaise !== null && (
                    <T variant="caption" color={changeInfo.diffPaise >= 0 ? "success" : "warning"} testID="confirm-monthly-diff">
                      Δ {changeInfo.diffPaise >= 0 ? "+" : ""}{formatINR(paiseToDecimalString(changeInfo.diffPaise))} ({changeInfo.pctLabel})
                    </T>
                  )}
                </View>
                <View style={[styles.metricBox, { backgroundColor: colors.surface }]}>
                  <T variant="caption" color="muted">Annualised Gross (not CTC)</T>
                  <T variant="bodyMedium" color="onSurface" testID="confirm-annual-gross">
                    {prevAnnualisedPaise !== null ? `${formatINR(paiseToDecimalString(prevAnnualisedPaise))} → ` : ""}
                    {liveAnnualisedGrossPaise !== null ? formatINR(paiseToDecimalString(liveAnnualisedGrossPaise)) : "—"}
                  </T>
                  {annualDiffPaise !== null && (
                    <T variant="caption" color={annualDiffPaise >= 0 ? "success" : "warning"} testID="confirm-annual-diff">
                      Δ {annualDiffPaise >= 0 ? "+" : ""}{formatINR(paiseToDecimalString(annualDiffPaise))} / yr
                    </T>
                  )}
                </View>
              </View>

              <T variant="caption" color="onSurface" testID="confirm-changed-components">
                Changed Components: {changedComponentLabels.length > 0 ? changedComponentLabels.join(", ") : "None"}
              </T>

              <T variant="caption" color="onSurface">
                Components: Basic {formatINR(draft.basic || 0)} · HRA {formatINR(draft.hra || 0)} · DA {formatINR(draft.da || 0)} · Special {formatINR(draft.special_allowance || 0)}
                {Number(draft.other_earnings || 0) > 0 ? ` · Other ${formatINR(draft.other_earnings)}` : ""}
              </T>
              {draft.additional_allowances.length > 0 && (
                <T variant="caption" color="onSurface">
                  Additional Allowances:{" "}
                  {draft.additional_allowances
                    .map((a) => `${a.name.trim() || "Unnamed"} ${formatINR(a.amount || 0)} (${a.taxable ? "Taxable" : "Non-Taxable"})`)
                    .join(" · ")}
                </T>
              )}
              <T variant="caption" color="muted">
                Statutory: EPF {draft.epf_applicable ? "Enabled" : "Disabled"} · ESI {draft.esi_applicable ? "Enabled" : "Disabled"} · PT {draft.pt_applicable ? "Enabled" : "Disabled"}
              </T>

              <View style={{ flexDirection: "row", gap: 8, flexWrap: "wrap" }}>
                <Button
                  small
                  variant="secondary"
                  title="Cancel"
                  testID="cancel-confirm-salary-btn"
                  disabled={saveSalaryStructure.isPending}
                  onPress={() => setConfirmingSave(false)}
                />
                <Button
                  small
                  title="Confirm & Save"
                  icon="checkmark-circle-outline"
                  testID="confirm-save-salary-btn"
                  loading={saveSalaryStructure.isPending}
                  disabled={saveSalaryStructure.isPending}
                  onPress={() => {
                    if (!saveSalaryStructure.isPending) saveSalaryStructure.mutate();
                  }}
                />
              </View>
            </View>
          ) : (
            <View style={styles.pillRow}>
              <Button
                small
                title="Save Salary Structure"
                icon="save-outline"
                testID="save-salary-structure-btn"
                disabled={saveSalaryStructure.isPending || (isConfigured && !hasMeaningfulChanges)}
                onPress={() => {
                  if (isConfigured && !hasMeaningfulChanges) return;
                  const err = validateSalaryDraft(draft);
                  if (err) {
                    setFormError(err);
                    return;
                  }
                  setFormError(null);
                  setConfirmingSave(true);
                }}
              />
              {isConfigured && !hasMeaningfulChanges && (
                <T variant="caption" color="muted" testID="salary-no-changes-hint">
                  No unsaved changes
                </T>
              )}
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
          )}

          {/* Salary Revision History */}
          <View style={{ gap: spacing.xs }} testID="salary-revision-history">
            <View style={styles.summaryTopRow}>
              <T variant="label">Salary Revision History ({revisions.length})</T>
              {revisions.length > 6 && (
                <Pressable
                  testID="salary-history-toggle-btn"
                  onPress={() => setShowAllHistory((v) => !v)}
                >
                  <T variant="caption" color="brandPrimary" style={{ fontWeight: "600" }}>
                    {showAllHistory ? "Show Less" : `Show All (${revisions.length})`}
                  </T>
                </Pressable>
              )}
            </View>
            {revisions.length === 0 ? (
              <T variant="caption" color="muted">No saved salary revisions yet.</T>
            ) : (
              visibleRevisions.map((rev: any) => {
                const rawType = rev.change_type;
                const typeLabel =
                  rawType === "initial"
                    ? "Initial"
                    : rawType === "increment"
                    ? "Increment"
                    : rawType === "decrement"
                    ? "Decrement"
                    : rawType === "structural_revision"
                    ? "Structural Revision"
                    : !rev.previous_gross
                    ? "Initial"
                    : Number(rev.new_gross) > Number(rev.previous_gross)
                    ? "Increment"
                    : Number(rev.new_gross) < Number(rev.previous_gross)
                    ? "Decrement"
                    : "Revision";
                const changedFields: string[] = Array.isArray(rev.changed_fields) ? rev.changed_fields : [];
                const hasStatFlags =
                  typeof rev.epf_applicable === "boolean" ||
                  typeof rev.esi_applicable === "boolean" ||
                  typeof rev.pt_applicable === "boolean";
                return (
                  <View
                    key={rev.id}
                    testID={`sal-rev-item-${rev.id}`}
                    style={[styles.revRow, { borderColor: colors.divider, backgroundColor: colors.surfaceSecondary }]}
                  >
                    <View style={{ flex: 1, gap: 2 }}>
                      <T variant="caption" color="onSurface" style={{ fontWeight: "600" }}>
                        [{typeLabel}] Effective {rev.effective_from} · {formatINR(rev.new_gross)}/mo
                        {rev.previous_gross
                          ? ` (from ${formatINR(rev.previous_gross)}${rev.increment_amount ? `, Δ ${formatINR(rev.increment_amount)}${rev.increment_pct ? ` / ${rev.increment_pct}%` : " / N/A"}` : ""})`
                          : ""}
                      </T>
                      <T variant="caption" color="muted">
                        {rev.reason || "Salary structure update"}
                        {rev.revised_by_name ? ` · By ${rev.revised_by_name}` : ""}
                        {rev.template_name ? ` · Template: ${rev.template_name}` : rev.entry_mode ? ` · Mode: ${rev.entry_mode}` : ""}
                      </T>
                      {"basic" in rev && (
                        <T variant="caption" color="muted">
                          Basic {formatINR(rev.basic ?? 0, false)}, HRA {formatINR(rev.hra ?? 0, false)}, DA {formatINR(rev.da ?? 0, false)}, Spl {formatINR(rev.special_allowance ?? 0, false)}
                          {Number(rev.additional_allowances_total || 0) > 0 ? `, Add. Allow ${formatINR(rev.additional_allowances_total, false)}` : ""}
                        </T>
                      )}
                      {changedFields.length > 0 && (
                        <T variant="caption" color="brandPrimary">
                          Changed: {changedFields.join(", ")}
                        </T>
                      )}
                      {hasStatFlags && (
                        <T variant="caption" color="muted">
                          Statutory: EPF {rev.epf_applicable !== false ? "ON" : "OFF"} · ESI {rev.esi_applicable !== false ? "ON" : "OFF"} · PT {rev.pt_applicable !== false ? "ON" : "OFF"}
                        </T>
                      )}
                    </View>
                  </View>
                );
              })
            )}
          </View>
        </View>
      )}
    </Card>
  );
}

const styles = StyleSheet.create({
  headerRow: { flexDirection: "row", flexWrap: "wrap", alignItems: "center", justifyContent: "space-between", gap: spacing.sm },
  summaryGrid: { flexDirection: "row", flexWrap: "wrap", gap: spacing.sm },
  kpiCard: { flex: 1, minWidth: 145, padding: spacing.md, borderRadius: radius.md, borderWidth: 1, gap: 2 },
  pillRow: { flexDirection: "row", flexWrap: "wrap", gap: spacing.sm, alignItems: "center" },
  filterPill: { paddingHorizontal: 10, paddingVertical: 6, borderRadius: radius.pill, borderWidth: 1 },
  flagPill: { paddingHorizontal: 12, paddingVertical: 7, borderRadius: radius.pill },
  table: { borderWidth: 1, borderRadius: radius.md, overflow: "hidden" },
  tRow: { flexDirection: "row", alignItems: "center", paddingHorizontal: 10, paddingVertical: 8, borderBottomWidth: 1, gap: 8 },
  tHeader: { paddingVertical: 10 },
  th: { fontWeight: "700" },
  colEmp: { width: 145 },
  colDept: { width: 135 },
  colNum: { width: 105, textAlign: "right" },
  colDate: { width: 92 },
  colStatus: { width: 135 },
  colAct: { width: 135 },
  banner: { flexDirection: "row", flexWrap: "wrap", alignItems: "center", gap: spacing.sm, padding: spacing.md, borderRadius: radius.md, borderWidth: 1 },
  confirmPanel: { gap: spacing.sm, padding: spacing.md, borderRadius: radius.md, borderWidth: 1 },
  warnBox: { gap: 4, padding: spacing.sm, borderRadius: radius.sm, borderWidth: 1 },
  loadingBox: { flexDirection: "row", alignItems: "center", gap: spacing.sm, paddingVertical: spacing.lg, justifyContent: "center" },
  notConfiguredBox: { alignItems: "center", gap: spacing.sm, padding: spacing.lg, borderRadius: radius.md, borderWidth: 1 },
  summaryPanel: { padding: spacing.md, borderRadius: radius.md, borderWidth: 1, gap: spacing.sm },
  summaryTopRow: { flexDirection: "row", justifyContent: "space-between", alignItems: "center", gap: spacing.sm },
  statusChip: { paddingHorizontal: 10, paddingVertical: 4, borderRadius: radius.pill },
  metricsGrid: { flexDirection: "row", flexWrap: "wrap", gap: spacing.sm },
  metricBox: { flex: 1, minWidth: 140, padding: spacing.sm, borderRadius: radius.sm },
  modeAPanel: { padding: spacing.md, borderRadius: radius.md, borderWidth: 1, gap: spacing.sm },
  upcomingNote: { padding: spacing.sm, borderRadius: radius.sm, borderWidth: 1 },
  revRow: { padding: spacing.sm, borderRadius: radius.sm, borderWidth: 1 },
});
