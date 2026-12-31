import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { Pressable, StyleSheet, Switch, Text, TextInput, View } from "react-native";

import { api } from "@/src/api";
import { Button, Card, Field, T } from "@/src/components/ui";
import { radius, spacing } from "@/src/theme";
import { useToast } from "@/src/toast";

type CompMode = "record_for_review" | "comp_off" | "overtime" | "hr_decision";

const COMP_MODE_OPTIONS: { key: CompMode; label: string }[] = [
  { key: "record_for_review", label: "Record for Review" },
  { key: "comp_off", label: "Comp-Off" },
  { key: "overtime", label: "Overtime" },
  { key: "hr_decision", label: "HR Decision" },
];

const STATUS_FILTERS = [
  { key: "all", label: "All" },
  { key: "pending", label: "Pending" },
  { key: "approved", label: "Approved" },
  { key: "rejected", label: "Rejected" },
];

function asCompMode(v: unknown): CompMode {
  const s = String(v || "record_for_review");
  if (s === "comp_off" || s === "overtime" || s === "hr_decision") return s;
  return "record_for_review";
}

export function CompOffManagementPanel({ policy }: { policy?: Record<string, any> | null }) {
  const toast = useToast();
  const qc = useQueryClient();

  // Policy controls state (derived from policy prop with local edits; no setState in useEffect)
  const [enabledOverride, setEnabledOverride] = useState<boolean | null>(null);
  const [reqApprovalOverride, setReqApprovalOverride] = useState<boolean | null>(null);
  const [halfHoursOverride, setHalfHoursOverride] = useState<string | null>(null);
  const [fullHoursOverride, setFullHoursOverride] = useState<string | null>(null);
  const [expiryDaysOverride, setExpiryDaysOverride] = useState<string | null>(null);
  const [woModeOverride, setWoModeOverride] = useState<CompMode | null>(null);
  const [holModeOverride, setHolModeOverride] = useState<CompMode | null>(null);
  const [confirmOpen, setConfirmOpen] = useState(false);

  const compOffEnabled = enabledOverride ?? Boolean(policy?.comp_off_enabled ?? false);
  const requiresHrApproval =
    reqApprovalOverride ?? (typeof policy?.comp_off_requires_hr_approval === "boolean" ? policy.comp_off_requires_hr_approval : true);
  const halfHours = halfHoursOverride ?? String(policy?.comp_off_min_hours_half_day ?? 4.0);
  const fullHours = fullHoursOverride ?? String(policy?.comp_off_min_hours_full_day ?? 8.0);
  const expiryDays = expiryDaysOverride ?? String(policy?.comp_off_expiry_days ?? 90);
  const weeklyOffMode = woModeOverride ?? asCompMode(policy?.weekly_off_compensation_mode);
  const holidayMode = holModeOverride ?? asCompMode(policy?.holiday_compensation_mode);

  const hasUnsavedChanges =
    enabledOverride !== null ||
    reqApprovalOverride !== null ||
    halfHoursOverride !== null ||
    fullHoursOverride !== null ||
    expiryDaysOverride !== null ||
    woModeOverride !== null ||
    holModeOverride !== null;

  const discardPolicyChanges = () => {
    setEnabledOverride(null);
    setReqApprovalOverride(null);
    setHalfHoursOverride(null);
    setFullHoursOverride(null);
    setExpiryDaysOverride(null);
    setWoModeOverride(null);
    setHolModeOverride(null);
    setConfirmOpen(false);
  };

  const savePolicyMut = useMutation({
    mutationFn: () => {
      const h = parseFloat(halfHours);
      const f = parseFloat(fullHours);
      const exp = parseInt(expiryDays, 10);
      if (!Number.isFinite(h) || h < 1 || h > 12) {
        throw new Error("Half-day minimum hours must be between 1 and 12.");
      }
      if (!Number.isFinite(f) || f <= h || f > 16) {
        throw new Error("Full-day minimum hours must be greater than half-day hours (max 16).");
      }
      if (!Number.isFinite(exp) || exp < 7 || exp > 365) {
        throw new Error("Comp-Off expiry days must be between 7 and 365.");
      }
      return api<any>("/org-admin/attendance-policy", {
        method: "PUT",
        body: {
          comp_off_enabled: compOffEnabled,
          comp_off_requires_hr_approval: requiresHrApproval,
          comp_off_min_hours_half_day: h,
          comp_off_min_hours_full_day: f,
          comp_off_expiry_days: exp,
          weekly_off_compensation_mode: weeklyOffMode,
          holiday_compensation_mode: holidayMode,
        },
      });
    },
    onSuccess: (res: any) => {
      if (res?.attendance_policy) {
        qc.setQueryData(["org-att-policy"], res.attendance_policy);
      }
      discardPolicyChanges();
      qc.invalidateQueries({ queryKey: ["org-att-policy"] });
      qc.invalidateQueries({ queryKey: ["org-policy-history"] });
      qc.invalidateQueries({ queryKey: ["org-att-policy-history"] });
      qc.invalidateQueries({ queryKey: ["comp-off-dashboard"] });
      qc.invalidateQueries({ queryKey: ["comp-off-my-summary"] });
      qc.invalidateQueries({ queryKey: ["org-att-config"] });
      qc.invalidateQueries({ queryKey: ["org-admin-org"] });
      toast("Compensatory Leave policy saved");
    },
    onError: (e: any) => toast(e?.message || "Failed to save Comp-Off policy", "error"),
  });

  // HR Dashboard filters & decision state
  const [statusFilter, setStatusFilter] = useState("all");
  const [fromDate, setFromDate] = useState("");
  const [toDate, setToDate] = useState("");
  const [deptFilter, setDeptFilter] = useState("");
  const [search, setSearch] = useState("");
  const [remarksById, setRemarksById] = useState<Record<string, string>>({});

  const dashQ = useQuery({
    queryKey: ["comp-off-dashboard", statusFilter, fromDate, toDate, deptFilter, search],
    queryFn: () => {
      const p = new URLSearchParams();
      if (statusFilter && statusFilter !== "all") p.set("status", statusFilter);
      if (fromDate.trim()) p.set("from_date", fromDate.trim());
      if (toDate.trim()) p.set("to_date", toDate.trim());
      if (deptFilter.trim()) p.set("department", deptFilter.trim());
      if (search.trim()) p.set("search", search.trim());
      return api<any>(`/comp-off/dashboard?${p.toString()}`);
    },
  });

  const decideMut = useMutation({
    mutationFn: (vars: { attendanceId: string; action: "approve_half" | "approve_full" | "reject"; remarks?: string }) =>
      api(`/comp-off/approvals/${vars.attendanceId}/decide`, {
        method: "POST",
        body: { action: vars.action, remarks: vars.remarks },
      }),
    onSuccess: (_res, vars) => {
      qc.invalidateQueries({ queryKey: ["comp-off-dashboard"] });
      qc.invalidateQueries({ queryKey: ["overtime-approvals"] });
      qc.invalidateQueries({ queryKey: ["comp-off-my-summary"] });
      toast(
        vars.action === "approve_full"
          ? "Full-day Comp-Off credit granted (1.0 day)"
          : vars.action === "approve_half"
            ? "Half-day Comp-Off credit granted (0.5 day)"
            : "Comp-Off request rejected",
      );
    },
    onError: (e: any) => toast(e?.message || "Failed to update Comp-Off decision", "error"),
  });

  const summary = dashQ.data?.summary || {};
  const items: any[] = dashQ.data?.items || [];

  return (
    <View testID="comp-off-management-panel" style={{ gap: spacing.md }}>
      {/* Institutional Comp-Off Policy Configuration */}
      <Card testID="comp-off-policy-controls" style={{ gap: 12 }}>
        <T variant="h3">Compensatory Leave (Comp-Off) Policy</T>
        <Text style={styles.sub}>
          Configure institutional Comp-Off eligibility for Weekly-Off Work and Public Holiday Work. Credits are granted only after HR approval and never double-compensated with Overtime.
        </Text>

        <View style={styles.toggleRow}>
          <View style={{ flex: 1 }}>
            <Text style={styles.label}>Enable Compensatory Leave</Text>
            <Text style={styles.hint}>Allow verified weekly-off and holiday work to qualify for Comp-Off credits.</Text>
          </View>
          <Switch value={compOffEnabled} onValueChange={setEnabledOverride} testID="toggle-comp-off-enabled" />
        </View>

        <View style={styles.toggleRow}>
          <View style={{ flex: 1 }}>
            <Text style={styles.label}>Require HR Approval Before Crediting</Text>
            <Text style={styles.hint}>Recommended: HR reviews extra-work attendance before issuing leave credits.</Text>
          </View>
          <Switch value={requiresHrApproval} onValueChange={setReqApprovalOverride} testID="toggle-comp-off-hr-approval" />
        </View>

        <View style={styles.filterRow}>
          <View style={{ flex: 1, minWidth: 110 }}>
            <Field
              label="Half-Day Min Hours"
              value={halfHours}
              onChangeText={setHalfHoursOverride}
              keyboardType="decimal-pad"
              placeholder="4.0"
              testID="comp-off-half-hours-input"
            />
          </View>
          <View style={{ flex: 1, minWidth: 110 }}>
            <Field
              label="Full-Day Min Hours"
              value={fullHours}
              onChangeText={setFullHoursOverride}
              keyboardType="decimal-pad"
              placeholder="8.0"
              testID="comp-off-full-hours-input"
            />
          </View>
          <View style={{ flex: 1, minWidth: 110 }}>
            <Field
              label="Expiry (Days)"
              value={expiryDays}
              onChangeText={setExpiryDaysOverride}
              keyboardType="number-pad"
              placeholder="90"
              testID="comp-off-expiry-days-input"
            />
          </View>
        </View>

        <View style={{ gap: 6 }}>
          <Text style={styles.label}>Weekly-Off Compensation Mode</Text>
          <View style={styles.pillRow}>
            {COMP_MODE_OPTIONS.map((opt) => {
              const active = weeklyOffMode === opt.key;
              return (
                <Pressable
                  key={opt.key}
                  testID={`wo-comp-mode-${opt.key}`}
                  onPress={() => setWoModeOverride(opt.key)}
                  style={[styles.modePill, active && styles.modePillActive]}
                >
                  <Text style={[styles.modePillText, active && styles.modePillTextActive]}>{opt.label}</Text>
                </Pressable>
              );
            })}
          </View>
        </View>

        <View style={{ gap: 6 }}>
          <Text style={styles.label}>Public Holiday Compensation Mode</Text>
          <View style={styles.pillRow}>
            {COMP_MODE_OPTIONS.map((opt) => {
              const active = holidayMode === opt.key;
              return (
                <Pressable
                  key={opt.key}
                  testID={`hol-comp-mode-${opt.key}`}
                  onPress={() => setHolModeOverride(opt.key)}
                  style={[styles.modePill, active && styles.modePillActive]}
                >
                  <Text style={[styles.modePillText, active && styles.modePillTextActive]}>{opt.label}</Text>
                </Pressable>
              );
            })}
          </View>
        </View>

        {hasUnsavedChanges && (
          <View
            testID="comp-off-unsaved-banner"
            style={{
              backgroundColor: "#FEF3C7",
              borderColor: "#F59E0B",
              borderWidth: 1,
              borderRadius: 10,
              padding: 10,
            }}
          >
            <Text style={{ fontSize: 12, fontWeight: "700", color: "#92400E" }}>
              You have unsaved Comp-Off policy changes. Save to apply or Cancel to discard.
            </Text>
          </View>
        )}

        {confirmOpen ? (
          <View
            testID="comp-off-confirm-summary"
            style={{
              backgroundColor: "#EAF5FF",
              borderColor: "#2563EB",
              borderWidth: 1,
              borderRadius: 12,
              padding: 12,
              gap: 8,
            }}
          >
            <Text style={{ fontSize: 13, fontWeight: "700", color: "#1E3A8A" }}>
              Confirm Comp-Off Policy Update
            </Text>
            <Text style={styles.hint}>
              Comp-Off: {compOffEnabled ? "Enabled" : "Disabled"} · Thresholds: {halfHours}h (0.5d) / {fullHours}h (1.0d) · Expiry: {expiryDays} days. Existing granted credits and published payrolls remain unchanged.
            </Text>
            <View style={styles.pillRow}>
              <Button
                small
                title={savePolicyMut.isPending ? "Saving..." : "Confirm & Save Policy"}
                onPress={() => savePolicyMut.mutate()}
                disabled={savePolicyMut.isPending}
                testID="confirm-save-comp-off-policy-btn"
              />
              <Button
                small
                variant="secondary"
                title="Cancel"
                onPress={() => setConfirmOpen(false)}
                testID="cancel-confirm-comp-off-policy-btn"
              />
            </View>
          </View>
        ) : (
          <View style={styles.pillRow}>
            <Button
              title={savePolicyMut.isPending ? "Saving..." : "Save Comp-Off Policy"}
              onPress={() => setConfirmOpen(true)}
              disabled={savePolicyMut.isPending || !hasUnsavedChanges}
              testID="save-comp-off-policy-btn"
            />
            {hasUnsavedChanges && (
              <Button
                variant="secondary"
                title="Cancel Changes"
                onPress={discardPolicyChanges}
                testID="discard-comp-off-policy-btn"
              />
            )}
          </View>
        )}
      </Card>

      {/* HR Comp-Off Approval Dashboard */}
      <Card testID="comp-off-dashboard-card" style={{ gap: 12 }}>
        <T variant="h3">Comp-Off Approvals &amp; Credit Ledger</T>

        <View style={styles.summaryGrid}>
          {[
            { label: "Pending", val: summary.pending_requests ?? 0, bg: "#FEF3C7", fg: "#92400E" },
            { label: "Approved", val: summary.approved_credits ?? 0, bg: "#D1FAE5", fg: "#065F46" },
            { label: "Rejected", val: summary.rejected_requests ?? 0, bg: "#FEE2E2", fg: "#991B1B" },
            { label: "Available (d)", val: summary.available_days ?? 0, bg: "#EAF5FF", fg: "#1D4ED8" },
            { label: "Used (d)", val: summary.used_days ?? 0, bg: "#EDE9FE", fg: "#5B21B6" },
            { label: "Expiring (7d)", val: summary.expiring_soon_days ?? 0, bg: "#FFEDD5", fg: "#9A3412" },
            { label: "Expired (d)", val: summary.expired_days ?? 0, bg: "#F1F5F9", fg: "#475569" },
          ].map((c) => (
            <View key={c.label} style={[styles.summaryBox, { backgroundColor: c.bg }]}>
              <Text style={[styles.summaryVal, { color: c.fg }]}>{c.val}</Text>
              <Text style={[styles.summaryLbl, { color: c.fg }]}>{c.label}</Text>
            </View>
          ))}
        </View>

        <View style={styles.pillRow}>
          {STATUS_FILTERS.map((sf) => {
            const active = statusFilter === sf.key;
            return (
              <Pressable
                key={sf.key}
                onPress={() => setStatusFilter(sf.key)}
                style={[styles.modePill, active && styles.modePillActive]}
              >
                <Text style={[styles.modePillText, active && styles.modePillTextActive]}>{sf.label}</Text>
              </Pressable>
            );
          })}
        </View>

        <View style={styles.filterRow}>
          <TextInput
            value={search}
            onChangeText={setSearch}
            placeholder="Search employee name or ID"
            style={styles.filterInput}
            testID="comp-off-search-input"
          />
          <TextInput
            value={deptFilter}
            onChangeText={setDeptFilter}
            placeholder="Department"
            style={styles.filterInput}
          />
          <TextInput
            value={fromDate}
            onChangeText={setFromDate}
            placeholder="From YYYY-MM-DD"
            style={styles.filterInput}
          />
          <TextInput
            value={toDate}
            onChangeText={setToDate}
            placeholder="To YYYY-MM-DD"
            style={styles.filterInput}
          />
        </View>

        {items.length === 0 ? (
          <Text style={styles.hint}>No Comp-Off eligible extra-work records match the selected filters.</Text>
        ) : (
          items.map((item) => {
            const canDecide = item.approval_status === "pending" && item.overtime_approval_status !== "approved";
            const maxDays = Number(item.eligible_days || 0);
            return (
              <View key={item.attendance_id} style={styles.itemCard} testID={`comp-off-row-${item.attendance_id}`}>
                <View style={{ flexDirection: "row", justifyContent: "space-between", alignItems: "center", flexWrap: "wrap", gap: 6 }}>
                  <Text style={styles.empTitle}>
                    {item.employee_name} ({item.employee_code}) · {item.department || "General"}
                  </Text>
                  <View style={styles.statusChip}>
                    <Text style={styles.statusChipText}>{String(item.approval_status).replace(/_/g, " ").toUpperCase()}</Text>
                  </View>
                </View>

                <Text style={styles.meta}>
                  Date: {item.date} · Class: {String(item.work_classification).replace(/_/g, " ")}
                  {item.holiday_name ? ` (${item.holiday_name})` : ""} · Net Worked: {item.worked_hours ?? 0}h
                </Text>
                <Text style={styles.metaStrong}>
                  Eligible: {item.eligible_days}d · Granted: {item.granted_days ?? 0}d
                  {item.expiry_date ? ` · Expires: ${item.expiry_date}` : ""}
                </Text>

                {item.overtime_approval_status === "approved" && (
                  <Text style={styles.conflictText}>
                    Overtime already approved for this attendance record — Comp-Off blocked to prevent double compensation.
                  </Text>
                )}

                {!!item.hr_remarks && <Text style={styles.hint}>HR Remarks: {item.hr_remarks}</Text>}

                {canDecide && (
                  <View style={{ gap: 8, marginTop: 6 }}>
                    <TextInput
                      value={remarksById[item.attendance_id] ?? ""}
                      onChangeText={(v) => setRemarksById((p) => ({ ...p, [item.attendance_id]: v }))}
                      placeholder="HR remarks / rejection reason (required for reject)"
                      style={styles.filterInput}
                    />
                    <View style={styles.pillRow}>
                      {maxDays >= 0.5 && (
                        <Pressable
                          onPress={() =>
                            decideMut.mutate({
                              attendanceId: item.attendance_id,
                              action: "approve_half",
                              remarks: remarksById[item.attendance_id],
                            })
                          }
                          style={[styles.actBtn, { backgroundColor: "#2563EB" }]}
                        >
                          <Text style={styles.actBtnText}>Approve Half Day (0.5d)</Text>
                        </Pressable>
                      )}
                      {maxDays >= 1.0 && (
                        <Pressable
                          onPress={() =>
                            decideMut.mutate({
                              attendanceId: item.attendance_id,
                              action: "approve_full",
                              remarks: remarksById[item.attendance_id],
                            })
                          }
                          style={[styles.actBtn, { backgroundColor: "#059669" }]}
                        >
                          <Text style={styles.actBtnText}>Approve Full Day (1.0d)</Text>
                        </Pressable>
                      )}
                      <Pressable
                        onPress={() => {
                          const reason = (remarksById[item.attendance_id] || "").trim();
                          if (reason.length < 3) {
                            toast("Enter a rejection reason (min 3 chars)", "error");
                            return;
                          }
                          decideMut.mutate({
                            attendanceId: item.attendance_id,
                            action: "reject",
                            remarks: reason,
                          });
                        }}
                        style={[styles.actBtn, { backgroundColor: "#DC2626" }]}
                      >
                        <Text style={styles.actBtnText}>Reject</Text>
                      </Pressable>
                    </View>
                  </View>
                )}
              </View>
            );
          })
        )}
      </Card>
    </View>
  );
}

const styles = StyleSheet.create({
  sub: { fontSize: 13, color: "#475569", lineHeight: 18 },
  label: { fontSize: 13, fontWeight: "700", color: "#0F172A" },
  hint: { fontSize: 12, color: "#64748B", lineHeight: 17 },
  conflictText: { fontSize: 12, fontWeight: "600", color: "#B45309", lineHeight: 17 },
  toggleRow: { flexDirection: "row", alignItems: "center", justifyContent: "space-between", gap: 12 },
  pillRow: { flexDirection: "row", flexWrap: "wrap", gap: 8 },
  modePill: {
    paddingHorizontal: 12,
    paddingVertical: 7,
    borderRadius: radius.pill,
    borderWidth: 1,
    borderColor: "#CBD5E1",
    backgroundColor: "#F8FAFC",
  },
  modePillActive: {
    backgroundColor: "#2563EB",
    borderColor: "#2563EB",
  },
  modePillText: { fontSize: 12, fontWeight: "600", color: "#334155" },
  modePillTextActive: { color: "#FFFFFF" },
  summaryGrid: { flexDirection: "row", flexWrap: "wrap", gap: 8 },
  summaryBox: { flexGrow: 1, minWidth: 88, borderRadius: 12, padding: 10, alignItems: "center" },
  summaryVal: { fontSize: 19, fontWeight: "800" },
  summaryLbl: { fontSize: 11, fontWeight: "600", textAlign: "center" },
  filterRow: { flexDirection: "row", flexWrap: "wrap", gap: 8 },
  filterInput: {
    flex: 1,
    minWidth: 130,
    borderWidth: 1,
    borderColor: "#CBD5E1",
    borderRadius: 10,
    paddingHorizontal: 10,
    paddingVertical: 8,
    fontSize: 13,
    backgroundColor: "#FFFFFF",
    color: "#0F172A",
  },
  itemCard: {
    borderWidth: 1,
    borderColor: "#E2E8F0",
    borderRadius: 12,
    padding: 12,
    backgroundColor: "#F8FAFC",
    gap: 5,
  },
  empTitle: { fontSize: 14, fontWeight: "700", color: "#0F172A" },
  meta: { fontSize: 12, color: "#475569" },
  metaStrong: { fontSize: 12, fontWeight: "700", color: "#1D4ED8" },
  statusChip: { paddingHorizontal: 8, paddingVertical: 3, borderRadius: 999, backgroundColor: "#E0F2FE" },
  statusChipText: { fontSize: 10, fontWeight: "800", color: "#0369A1" },
  actBtn: { paddingHorizontal: 12, paddingVertical: 8, borderRadius: 10 },
  actBtnText: { color: "#FFFFFF", fontSize: 12, fontWeight: "700" },
});
