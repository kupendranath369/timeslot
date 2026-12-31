import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { Pressable, StyleSheet, Switch, Text, TextInput, View } from "react-native";

import { api } from "@/src/api";
import { Button, Card, Field, T } from "@/src/components/ui";
import { radius, spacing } from "@/src/theme";
import { useToast } from "@/src/toast";

type PayoutMode = "disabled" | "approved_only" | "auto";

const MODE_OPTIONS: { key: PayoutMode; label: string; hint: string }[] = [
  { key: "disabled", label: "Track Only", hint: "Record overtime hours for visibility; no automatic payroll payment." },
  { key: "approved_only", label: "HR Approval Required", hint: "Only HR-approved overtime hours enter payroll (Recommended)." },
  { key: "auto", label: "Automatic Payment", hint: "All eligible recorded overtime hours automatically enter payroll." },
];

const STATUS_FILTERS = [
  { key: "all", label: "All" },
  { key: "pending", label: "Pending" },
  { key: "approved", label: "Approved" },
  { key: "partially_approved", label: "Partial" },
  { key: "rejected", label: "Rejected" },
];

export function OvertimeApprovalsPanel({ policy }: { policy?: Record<string, any> | null }) {
  const toast = useToast();
  const qc = useQueryClient();

  // Policy controls state (derived from live policy with local user edits; no setState in effect)
  const rawMode = String(policy?.overtime_payout_mode || "approved_only");
  const baseMode: PayoutMode = rawMode === "disabled" || rawMode === "auto" ? rawMode : "approved_only";
  const [payoutModeOverride, setPayoutMode] = useState<PayoutMode | null>(null);
  const [multiplierOverride, setMultiplier] = useState<string | null>(null);
  const [weeklyOffExemptOverride, setWeeklyOffExempt] = useState<boolean | null>(null);
  const [holidayExemptOverride, setHolidayExempt] = useState<boolean | null>(null);
  const [effectiveFromOverride, setEffectiveFrom] = useState<string | null>(null);
  const [legacyModeOverride, setLegacyMode] = useState<string | null>(null);
  const [confirmOpen, setConfirmOpen] = useState(false);

  const payoutMode: PayoutMode = payoutModeOverride ?? baseMode;
  const multiplier: string = multiplierOverride ?? String(policy?.overtime_hourly_multiplier || "1.50");
  const weeklyOffExempt: boolean =
    weeklyOffExemptOverride ?? (typeof policy?.weekly_off_work_exempt_penalties === "boolean" ? policy.weekly_off_work_exempt_penalties : true);
  const holidayExempt: boolean =
    holidayExemptOverride ?? (typeof policy?.holiday_work_exempt_penalties === "boolean" ? policy.holiday_work_exempt_penalties : true);
  const effectiveFrom: string = effectiveFromOverride ?? String(policy?.overtime_policy_effective_from || "");
  const legacyMode: string = legacyModeOverride ?? String(policy?.legacy_overtime_payout_mode || "");

  const hasUnsavedChanges =
    payoutModeOverride !== null ||
    multiplierOverride !== null ||
    weeklyOffExemptOverride !== null ||
    holidayExemptOverride !== null ||
    effectiveFromOverride !== null ||
    legacyModeOverride !== null;

  const discardPolicyChanges = () => {
    setPayoutMode(null);
    setMultiplier(null);
    setWeeklyOffExempt(null);
    setHolidayExempt(null);
    setEffectiveFrom(null);
    setLegacyMode(null);
    setConfirmOpen(false);
  };

  const savePolicyMut = useMutation({
    mutationFn: () => {
      const mVal = parseFloat(multiplier.trim());
      if (!Number.isFinite(mVal) || mVal < 0.5 || mVal > 5.0) {
        throw new Error("Overtime hourly multiplier must be between 0.50 and 5.00.");
      }
      if (effectiveFrom.trim() && !/^\d{4}-\d{2}-\d{2}$/.test(effectiveFrom.trim())) {
        throw new Error("Effective From date must use YYYY-MM-DD format.");
      }
      const payload: Record<string, any> = {
        overtime_payout_mode: payoutMode,
        overtime_hourly_multiplier: multiplier.trim(),
        weekly_off_work_exempt_penalties: weeklyOffExempt,
        holiday_work_exempt_penalties: holidayExempt,
        confirm_overtime_policy_change: true,
      };
      if (effectiveFrom.trim()) payload.overtime_policy_effective_from = effectiveFrom.trim();
      if (legacyMode.trim() && ["disabled", "approved_only", "auto"].includes(legacyMode.trim())) {
        payload.legacy_overtime_payout_mode = legacyMode.trim();
      }
      return api<any>("/org-admin/attendance-policy", {
        method: "PUT",
        body: payload,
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
      qc.invalidateQueries({ queryKey: ["overtime-approvals"] });
      qc.invalidateQueries({ queryKey: ["org-att-config"] });
      qc.invalidateQueries({ queryKey: ["org-admin-org"] });
      toast("Overtime & non-working-day policy saved");
    },
    onError: (e: any) => toast(e?.message || "Failed to save policy", "error"),
  });

  // Queue filters & decision state
  const [statusFilter, setStatusFilter] = useState("all");
  const [fromDate, setFromDate] = useState("");
  const [toDate, setToDate] = useState("");
  const [deptFilter, setDeptFilter] = useState("");
  const [search, setSearch] = useState("");
  const [partialHoursById, setPartialHoursById] = useState<Record<string, string>>({});
  const [remarksById, setRemarksById] = useState<Record<string, string>>({});

  const queueQ = useQuery({
    queryKey: ["overtime-approvals", statusFilter, fromDate, toDate, deptFilter, search],
    queryFn: () => {
      const p = new URLSearchParams();
      if (statusFilter && statusFilter !== "all") p.set("status", statusFilter);
      if (fromDate.trim()) p.set("from_date", fromDate.trim());
      if (toDate.trim()) p.set("to_date", toDate.trim());
      if (deptFilter.trim()) p.set("department", deptFilter.trim());
      if (search.trim()) p.set("search", search.trim());
      return api<any>(`/overtime/approvals?${p.toString()}`);
    },
  });

  const decideMut = useMutation({
    mutationFn: (vars: { attendanceId: string; action: "approve" | "partial" | "reject"; approved_hours?: number; remarks?: string }) =>
      api(`/overtime/approvals/${vars.attendanceId}/decide`, {
        method: "POST",
        body: {
          action: vars.action,
          approved_hours: vars.approved_hours,
          remarks: vars.remarks,
        },
      }),
    onSuccess: (_res, vars) => {
      qc.invalidateQueries({ queryKey: ["overtime-approvals"] });
      toast(
        vars.action === "approve"
          ? "Overtime approved"
          : vars.action === "partial"
            ? "Overtime partially approved"
            : "Overtime rejected",
      );
    },
    onError: (e: any) => toast(e?.message || "Failed to submit overtime decision", "error"),
  });

  const summary = queueQ.data?.summary || {};
  const items: any[] = queueQ.data?.items || [];

  return (
    <View testID="overtime-approvals-panel" style={{ gap: spacing.md }}>
      {/* Organisation Overtime & Non-Working-Day Policy Controls */}
      <Card testID="overtime-policy-controls" style={{ gap: 12 }}>
        <T variant="h3">Overtime &amp; Non-Working-Day Policy</T>
        <Text style={styles.sub}>
          Configure how recorded overtime enters payroll and whether weekly-off or public holiday work is exempt from regular penalties.
        </Text>

        <View style={{ gap: 6 }}>
          <Text style={styles.label}>Overtime Payout Mode</Text>
          <View style={styles.pillRow}>
            {MODE_OPTIONS.map((opt) => {
              const active = payoutMode === opt.key;
              return (
                <Pressable
                  key={opt.key}
                  testID={`ot-mode-${opt.key}`}
                  onPress={() => setPayoutMode(opt.key)}
                  style={[styles.modePill, active && styles.modePillActive]}
                >
                  <Text style={[styles.modePillText, active && styles.modePillTextActive]}>{opt.label}</Text>
                </Pressable>
              );
            })}
          </View>
          <Text style={styles.hint}>{MODE_OPTIONS.find((o) => o.key === payoutMode)?.hint}</Text>
        </View>

        <Field
          label="Overtime Hourly Multiplier (0.50 – 5.00)"
          value={multiplier}
          onChangeText={setMultiplier}
          keyboardType="decimal-pad"
          placeholder="1.50"
          testID="ot-multiplier-input"
        />

        <View style={styles.filterRow}>
          <View style={{ flex: 1, minWidth: 140 }}>
            <Field
              label="Effective From Date (Optional, YYYY-MM-DD)"
              value={effectiveFrom}
              onChangeText={setEffectiveFrom}
              placeholder="e.g. 2027-01-15"
              testID="ot-effective-from-input"
            />
          </View>
        </View>
        <Text style={styles.hint}>
          Dates before the Effective From date keep the institution&apos;s legacy overtime rule so existing pay periods are never silently altered.
        </Text>

        <View style={{ gap: 6 }}>
          <Text style={styles.label}>Legacy Mode (Before Effective Date)</Text>
          <View style={styles.pillRow}>
            {[
              { key: "", label: "Use Current Mode" },
              { key: "disabled", label: "Track Only" },
              { key: "approved_only", label: "HR Approval" },
              { key: "auto", label: "Auto Pay" },
            ].map((opt) => {
              const active = legacyMode === opt.key;
              return (
                <Pressable
                  key={opt.key || "none"}
                  onPress={() => setLegacyMode(opt.key)}
                  style={[styles.modePill, active && styles.modePillActive]}
                >
                  <Text style={[styles.modePillText, active && styles.modePillTextActive]}>{opt.label}</Text>
                </Pressable>
              );
            })}
          </View>
        </View>

        <View style={styles.toggleRow}>
          <View style={{ flex: 1 }}>
            <Text style={styles.label}>Exempt Weekly-Off Work from Penalties</Text>
            <Text style={styles.hint}>Do not apply regular late arrival, early departure, or short-hours penalties on scheduled weekly offs.</Text>
          </View>
          <Switch value={weeklyOffExempt} onValueChange={setWeeklyOffExempt} testID="toggle-weekly-off-exempt" />
        </View>

        <View style={styles.toggleRow}>
          <View style={{ flex: 1 }}>
            <Text style={styles.label}>Exempt Public Holiday Work from Penalties</Text>
            <Text style={styles.hint}>Classify public holiday punches as Holiday Work without regular attendance penalties.</Text>
          </View>
          <Switch value={holidayExempt} onValueChange={setHolidayExempt} testID="toggle-holiday-exempt" />
        </View>

        {hasUnsavedChanges && (
          <View
            testID="ot-unsaved-banner"
            style={{
              backgroundColor: "#FEF3C7",
              borderColor: "#F59E0B",
              borderWidth: 1,
              borderRadius: 10,
              padding: 10,
            }}
          >
            <Text style={{ fontSize: 12, fontWeight: "700", color: "#92400E" }}>
              You have unsaved Overtime policy changes. Save to apply or Cancel to discard.
            </Text>
          </View>
        )}

        {confirmOpen ? (
          <View
            testID="ot-confirm-summary"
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
              Confirm Payroll-Affecting Policy Change
            </Text>
            <Text style={styles.hint}>
              Mode: {MODE_OPTIONS.find((o) => o.key === payoutMode)?.label} · Multiplier: {multiplier}x
              {effectiveFrom.trim() ? ` · Effective: ${effectiveFrom.trim()}` : ""}. Unpublished draft payroll runs will be flagged for regeneration; locked/published payrolls remain unchanged.
            </Text>
            <View style={styles.pillRow}>
              <Button
                small
                title={savePolicyMut.isPending ? "Applying..." : "Confirm & Save Policy"}
                onPress={() => savePolicyMut.mutate()}
                disabled={savePolicyMut.isPending}
                testID="confirm-save-overtime-policy-btn"
              />
              <Button
                small
                variant="secondary"
                title="Cancel"
                onPress={() => setConfirmOpen(false)}
                testID="cancel-confirm-overtime-policy-btn"
              />
            </View>
          </View>
        ) : (
          <View style={styles.pillRow}>
            <Button
              title={savePolicyMut.isPending ? "Saving..." : "Save Overtime Policy"}
              onPress={() => setConfirmOpen(true)}
              disabled={savePolicyMut.isPending || !hasUnsavedChanges}
              testID="save-overtime-policy-btn"
            />
            {hasUnsavedChanges && (
              <Button
                variant="secondary"
                title="Cancel Changes"
                onPress={discardPolicyChanges}
                testID="discard-overtime-policy-btn"
              />
            )}
          </View>
        )}
      </Card>

      {/* Overtime Approvals Queue */}
      <Card style={{ gap: 12 }}>
        <T variant="h3">Overtime Approvals Queue</T>

        <View style={styles.summaryGrid}>
          {[
            { label: "Pending", val: summary.pending_count ?? 0, bg: "#FEF3C7", fg: "#92400E" },
            { label: "Approved", val: summary.approved_count ?? 0, bg: "#D1FAE5", fg: "#065F46" },
            { label: "Partial", val: summary.partially_approved_count ?? 0, bg: "#EAF5FF", fg: "#1D4ED8" },
            { label: "Rejected", val: summary.rejected_count ?? 0, bg: "#FEE2E2", fg: "#991B1B" },
          ].map((c) => (
            <View key={c.label} style={[styles.summaryBox, { backgroundColor: c.bg }]}>
              <Text style={[styles.summaryVal, { color: c.fg }]}>{c.val}</Text>
              <Text style={[styles.summaryLbl, { color: c.fg }]}>{c.label}</Text>
            </View>
          ))}
        </View>

        <Text style={styles.hint}>
          Recorded: {summary.total_recorded_hours ?? 0}h · Approved: {summary.total_approved_hours ?? 0}h · Payable: {summary.total_payable_hours ?? 0}h
        </Text>

        {/* Status Filter Pills */}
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

        {/* Search, Department & Date Range Filters */}
        <View style={styles.filterRow}>
          <TextInput
            value={search}
            onChangeText={setSearch}
            placeholder="Search employee name or ID"
            style={styles.filterInput}
            testID="ot-search-input"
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
          <Text style={styles.hint}>No overtime records match the selected filters.</Text>
        ) : (
          items.map((item) => {
            const canDecide = item.approval_status === "pending" || item.approval_status === "track_only";
            return (
              <View key={item.attendance_id} style={styles.itemCard} testID={`ot-row-${item.attendance_id}`}>
                <View style={{ flexDirection: "row", justifyContent: "space-between", alignItems: "center", flexWrap: "wrap", gap: 6 }}>
                  <Text style={styles.empTitle}>
                    {item.employee_name} ({item.employee_code}) · {item.department || "General"}
                  </Text>
                  <View style={styles.statusChip}>
                    <Text style={styles.statusChipText}>{String(item.approval_status).replace(/_/g, " ").toUpperCase()}</Text>
                  </View>
                </View>
                <Text style={styles.meta}>
                  Date: {item.date} · Shift: {item.shift_name} · Worked: {item.actual_working_hours}h · Class: {String(item.work_classification).replace(/_/g, " ")}
                </Text>
                <Text style={styles.metaStrong}>
                  Recorded OT: {item.recorded_overtime_hours}h · Approved: {item.approved_hours}h · Payable: {item.payable_hours}h
                </Text>
                {!!item.hr_remarks && <Text style={styles.hint}>HR Remarks: {item.hr_remarks}</Text>}
                {!!item.decided_by_name && (
                  <Text style={styles.hint}>
                    Decided by {item.decided_by_name} at {String(item.decided_at || "").slice(0, 16).replace("T", " ")}
                  </Text>
                )}

                {canDecide && (
                  <View style={{ gap: 8, marginTop: 6 }}>
                    <View style={styles.filterRow}>
                      <TextInput
                        value={partialHoursById[item.attendance_id] ?? ""}
                        onChangeText={(v) => setPartialHoursById((p) => ({ ...p, [item.attendance_id]: v }))}
                        placeholder={`Partial hrs (< ${item.recorded_overtime_hours})`}
                        keyboardType="decimal-pad"
                        style={styles.filterInput}
                      />
                      <TextInput
                        value={remarksById[item.attendance_id] ?? ""}
                        onChangeText={(v) => setRemarksById((p) => ({ ...p, [item.attendance_id]: v }))}
                        placeholder="HR remarks / rejection reason"
                        style={styles.filterInput}
                      />
                    </View>
                    <View style={styles.pillRow}>
                      <Pressable
                        onPress={() =>
                          decideMut.mutate({
                            attendanceId: item.attendance_id,
                            action: "approve",
                            remarks: remarksById[item.attendance_id],
                          })
                        }
                        style={[styles.actBtn, { backgroundColor: "#059669" }]}
                      >
                        <Text style={styles.actBtnText}>Approve Full ({item.recorded_overtime_hours}h)</Text>
                      </Pressable>
                      <Pressable
                        onPress={() => {
                          const hrs = parseFloat(partialHoursById[item.attendance_id] || "");
                          if (!Number.isFinite(hrs) || hrs <= 0 || hrs >= item.recorded_overtime_hours) {
                            toast(`Enter partial hours between 0 and ${item.recorded_overtime_hours}`, "error");
                            return;
                          }
                          decideMut.mutate({
                            attendanceId: item.attendance_id,
                            action: "partial",
                            approved_hours: hrs,
                            remarks: remarksById[item.attendance_id],
                          });
                        }}
                        style={[styles.actBtn, { backgroundColor: "#2563EB" }]}
                      >
                        <Text style={styles.actBtnText}>Partial Approve</Text>
                      </Pressable>
                      <Pressable
                        onPress={() => {
                          const r = (remarksById[item.attendance_id] || "").trim();
                          if (r.length < 3) {
                            toast("Enter a rejection reason (min 3 characters)", "error");
                            return;
                          }
                          decideMut.mutate({
                            attendanceId: item.attendance_id,
                            action: "reject",
                            remarks: r,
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
  label: { fontSize: 14, fontWeight: "700", color: "#0F172A" },
  hint: { fontSize: 12, color: "#64748B" },
  pillRow: { flexDirection: "row", flexWrap: "wrap", gap: 8 },
  modePill: {
    paddingHorizontal: 12,
    paddingVertical: 8,
    borderRadius: radius.md,
    borderWidth: 1,
    borderColor: "#CBD5E1",
    backgroundColor: "#FFFFFF",
  },
  modePillActive: { backgroundColor: "#EAF5FF", borderColor: "#2563EB" },
  modePillText: { fontSize: 13, fontWeight: "600", color: "#334155" },
  modePillTextActive: { color: "#1D4ED8" },
  toggleRow: {
    flexDirection: "row",
    alignItems: "center",
    justifyContent: "space-between",
    gap: 12,
    paddingVertical: 6,
    borderTopWidth: 1,
    borderTopColor: "#E2E8F0",
  },
  summaryGrid: { flexDirection: "row", flexWrap: "wrap", gap: 8 },
  summaryBox: {
    flexGrow: 1,
    minWidth: 74,
    borderRadius: radius.md,
    padding: 10,
    alignItems: "center",
  },
  summaryVal: { fontSize: 18, fontWeight: "800" },
  summaryLbl: { fontSize: 11, fontWeight: "600" },
  filterRow: { flexDirection: "row", flexWrap: "wrap", gap: 8 },
  filterInput: {
    flexGrow: 1,
    minWidth: 130,
    borderWidth: 1,
    borderColor: "#CBD5E1",
    borderRadius: radius.md,
    paddingHorizontal: 10,
    paddingVertical: 8,
    backgroundColor: "#FFFFFF",
    fontSize: 13,
    color: "#0F172A",
  },
  itemCard: {
    borderWidth: 1,
    borderColor: "#E2E8F0",
    borderRadius: radius.md,
    padding: 12,
    backgroundColor: "#F8FAFC",
    gap: 4,
  },
  empTitle: { fontSize: 14, fontWeight: "700", color: "#0F172A" },
  statusChip: { paddingHorizontal: 8, paddingVertical: 3, borderRadius: 999, backgroundColor: "#E2E8F0" },
  statusChipText: { fontSize: 11, fontWeight: "700", color: "#1E293B" },
  meta: { fontSize: 12, color: "#475569" },
  metaStrong: { fontSize: 12, fontWeight: "700", color: "#0F172A" },
  actBtn: { paddingHorizontal: 12, paddingVertical: 8, borderRadius: radius.md },
  actBtnText: { fontSize: 12, fontWeight: "700", color: "#FFFFFF" },
});
