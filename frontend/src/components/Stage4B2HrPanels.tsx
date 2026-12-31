import { Ionicons } from "@react-native-vector-icons/ionicons";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { Pressable, StyleSheet, Switch, View } from "react-native";

import { api } from "@/src/api";
import { TimePicker12h } from "@/src/components/TimePicker12h";
import { Button, Card, Field, StatusBadge, T } from "@/src/components/ui";
import { fmtTime } from "@/src/format";
import { font, radius, spacing, useTheme } from "@/src/theme";
import { useToast } from "@/src/toast";

const WEEKDAYS = ["mon", "tue", "wed", "thu", "fri", "sat", "sun"];
const SAT_RULES: { key: string; label: string }[] = [
  { key: "all_off", label: "All Sat Off" },
  { key: "all_working", label: "All Sat Working" },
  { key: "alternate_even_off", label: "2nd & 4th Off" },
  { key: "alternate_odd_off", label: "1st, 3rd, 5th Off" },
  { key: "custom", label: "Custom (1st–5th)" },
];
const MISSED_ACTIONS: { key: string; label: string }[] = [
  { key: "flag_for_review", label: "Flag for HR Review (Default)" },
  { key: "auto_close_shift_end", label: "Auto-Close at Shift End" },
  { key: "mark_half_day", label: "Mark Half-Day" },
];

export function AttendancePoliciesPanel() {
  const { colors } = useTheme();
  const qc = useQueryClient();
  const toast = useToast();

  const polQ = useQuery({ queryKey: ["org-att-policy"], queryFn: () => api<any>("/org-admin/attendance-policy") });
  const histQ = useQuery({ queryKey: ["org-att-policy-history"], queryFn: () => api<any[]>("/org-admin/attendance-policy/history") });

  const [draft, setDraft] = useState<any>(null);

  const saveMut = useMutation({
    mutationFn: () => api("/org-admin/attendance-policy", { method: "PUT", body: draft || polQ.data || {} }),
    onSuccess: (res: any) => {
      if (res?.attendance_policy) {
        qc.setQueryData(["org-att-policy"], res.attendance_policy);
        setDraft({ ...res.attendance_policy });
      }
      qc.invalidateQueries({ queryKey: ["org-att-policy"] });
      qc.invalidateQueries({ queryKey: ["org-policy-history"] });
      qc.invalidateQueries({ queryKey: ["org-att-policy-history"] });
      qc.invalidateQueries({ queryKey: ["org-admin-org"] });
      toast("Attendance policy saved & versioned");
    },
    onError: (e: any) => toast(e.message ?? "Failed to save policy", "error"),
  });

  const p = draft || polQ.data || {};
  const workingDays: string[] = p.working_days || ["mon", "tue", "wed", "thu", "fri"];
  const offSats: number[] = p.off_saturdays || [];

  const toggleDay = (d: string) => {
    const next = workingDays.includes(d) ? workingDays.filter((x) => x !== d) : [...workingDays, d];
    const weekly_holidays = WEEKDAYS.filter((x) => !next.includes(x));
    setDraft({ ...p, working_days: next, weekly_holidays });
  };

  const toggleOffSat = (n: number) => {
    const next = offSats.includes(n) ? offSats.filter((x) => x !== n) : [...offSats, n].sort();
    setDraft({ ...p, off_saturdays: next, working_saturdays: [1, 2, 3, 4, 5].filter((x) => !next.includes(x)) });
  };

  return (
    <View style={{ gap: spacing.md }} testID="attendance-policies-panel">
      <Card style={{ gap: spacing.sm, backgroundColor: colors.attendancePanel }}>
        <View style={styles.rowBetween}>
          <T variant="h3">Attendance Policy Summary</T>
          <StatusBadge status={`Effective: ${p.effective_from || "Immediate"}`} />
        </View>
        <T variant="caption" color="muted">
          TZ: {p.timezone || "Asia/Kolkata"} · Shift: {p.shift_start || "09:30"}–{p.shift_end || "18:30"} · Grace: {p.grace_minutes ?? 15}m · Half-day: {p.half_day_hours ?? 4.5}h · Full-day: {p.min_working_hours ?? 8}h · Saturday: {p.saturday_rule || "all_off"} · Missed checkout: {p.missed_checkout_action || "flag_for_review"}
        </T>
        <T variant="caption" color="muted">
          Policy changes apply prospectively and never silently recalculate previously approved attendance or locked payroll.
        </T>
      </Card>

      <Card style={{ gap: spacing.md }}>
        <T variant="h3">Working Days &amp; Saturday Rules</T>
        <View style={styles.chipWrap}>
          {WEEKDAYS.map((d) => {
            const on = workingDays.includes(d);
            return (
              <Pressable
                key={d}
                onPress={() => toggleDay(d)}
                style={[styles.chip, { backgroundColor: on ? colors.brandPrimary : colors.surfaceSecondary, borderColor: on ? colors.brandPrimary : colors.border }]}
              >
                <T variant="caption" color={on ? colors.onBrandPrimary : "onSurface"} style={{ fontFamily: font.semibold }}>
                  {d.toUpperCase()}
                </T>
              </Pressable>
            );
          })}
        </View>

        <T variant="label">Saturday Working Policy</T>
        <View style={styles.chipWrap}>
          {SAT_RULES.map((r) => {
            const on = (p.saturday_rule || "all_off") === r.key;
            return (
              <Pressable
                key={r.key}
                onPress={() => setDraft({ ...p, saturday_rule: r.key })}
                style={[styles.chip, { backgroundColor: on ? colors.brandPrimary : colors.surfaceSecondary, borderColor: on ? colors.brandPrimary : colors.border }]}
              >
                <T variant="caption" color={on ? colors.onBrandPrimary : "onSurface"} style={{ fontFamily: font.medium }}>
                  {r.label}
                </T>
              </Pressable>
            );
          })}
        </View>

        {p.saturday_rule === "custom" && (
          <View style={{ gap: 6 }}>
            <T variant="caption" color="muted">Select OFF Saturdays (1st–5th):</T>
            <View style={styles.chipWrap}>
              {[1, 2, 3, 4, 5].map((n) => {
                const isOff = offSats.includes(n);
                return (
                  <Pressable
                    key={n}
                    onPress={() => toggleOffSat(n)}
                    style={[styles.chip, { backgroundColor: colors.surfaceSecondary, borderColor: isOff ? colors.error : colors.border }]}
                  >
                    <T variant="caption" color={isOff ? "error" : "onSurface"}>
                      {n}{n === 1 ? "st" : n === 2 ? "nd" : n === 3 ? "rd" : "th"} Sat {isOff ? "(Off)" : "(Work)"}
                    </T>
                  </Pressable>
                );
              })}
            </View>
          </View>
        )}

        <T variant="h3" style={{ marginTop: 4 }}>Shift, Grace, Break &amp; Thresholds</T>
        <View style={styles.gridRow}>
          <View style={styles.gridCol}><TimePicker12h label="Shift Start" value={String(p.shift_start ?? "09:30")} onChange={(v) => setDraft({ ...p, shift_start: v })} /></View>
          <View style={styles.gridCol}><TimePicker12h label="Shift End" value={String(p.shift_end ?? "18:30")} onChange={(v) => setDraft({ ...p, shift_end: v })} /></View>
          <View style={styles.gridCol}><Field label="Grace Period (min)" value={String(p.grace_minutes ?? 15)} onChangeText={(v) => setDraft({ ...p, grace_minutes: parseInt(v, 10) || 0 })} /></View>
          <View style={styles.gridCol}><Field label="Early Exit Grace (min)" value={String(p.early_departure_grace_min ?? 15)} onChangeText={(v) => setDraft({ ...p, early_departure_grace_min: parseInt(v, 10) || 0 })} /></View>
          <View style={styles.gridCol}><Field label="Full-Day Hours" value={String(p.min_working_hours ?? 8)} onChangeText={(v) => setDraft({ ...p, min_working_hours: parseFloat(v) || 8 })} /></View>
          <View style={styles.gridCol}><Field label="Half-Day Hours" value={String(p.half_day_hours ?? 4.5)} onChangeText={(v) => setDraft({ ...p, half_day_hours: parseFloat(v) || 4.5 })} /></View>
          <View style={styles.gridCol}><Field label="Break Duration (min)" value={String(p.break_minutes ?? 60)} onChangeText={(v) => setDraft({ ...p, break_minutes: parseInt(v, 10) || 0 })} /></View>
          <View style={styles.gridCol}><Field label="Missed Checkout Grace (m)" value={String(p.missed_checkout_grace_minutes ?? (Number(p.policy_version ?? 1) >= 2 ? 60 : 120))} onChangeText={(v) => setDraft({ ...p, missed_checkout_grace_minutes: parseInt(v, 10) || (Number(p.policy_version ?? 1) >= 2 ? 60 : 120) })} /></View>
          <View style={styles.gridCol}><Field label="Effective Date (YYYY-MM-DD)" value={String(p.effective_from ?? "")} onChangeText={(v) => setDraft({ ...p, effective_from: v })} placeholder="2026-12-20" /></View>
        </View>

        <T variant="label">Missed Checkout Action</T>
        <View style={styles.chipWrap}>
          {MISSED_ACTIONS.map((a) => {
            const on = (p.missed_checkout_action || "flag_for_review") === a.key;
            return (
              <Pressable
                key={a.key}
                onPress={() => setDraft({ ...p, missed_checkout_action: a.key })}
                style={[styles.chip, { backgroundColor: on ? colors.brandPrimary : colors.surfaceSecondary, borderColor: on ? colors.brandPrimary : colors.border }]}
              >
                <T variant="caption" color={on ? colors.onBrandPrimary : "onSurface"}>{a.label}</T>
              </Pressable>
            );
          })}
        </View>

        {[
          { key: "break_deduction_enabled", label: "Deduct Unpaid Break Automatically", desc: "Only deducts when enabled AND Paid Break is OFF" },
          { key: "break_paid", label: "Break Is Paid", desc: "Keep ON so breaks are not subtracted from working hours" },
          { key: "allow_overnight_shifts", label: "Allow Overnight Shifts", desc: "Supports cross-midnight shifts (e.g. 22:00 – 06:00)" },
          { key: "enforce_assigned_campus", label: "Restrict to Assigned Campuses", desc: "Employees may punch only inside assigned campus geofences" },
          { key: "geofence_on_checkout", label: "Verify Campus Location on Check-Out", desc: "Require GPS geofence validation at punch-out as well" },
          { key: "block_holiday_punch", label: "Block Attendance on Public Holidays", desc: "Prevent regular check-ins on organisation holidays" },
        ].map((sw) => (
          <View key={sw.key} style={[styles.toggleRow, { borderBottomColor: colors.divider }]}>
            <View style={{ flex: 1 }}>
              <T variant="bodyMedium">{sw.label}</T>
              <T variant="caption" color="muted">{sw.desc}</T>
            </View>
            <Switch value={Boolean(p[sw.key])} onValueChange={(v) => setDraft({ ...p, [sw.key]: v })} />
          </View>
        ))}

        <View style={styles.chipWrap}>
          <Button small title="Save Policy" icon="checkmark-outline" loading={saveMut.isPending} onPress={() => saveMut.mutate()} testID="save-att-policy-btn" />
          <Button small variant="secondary" title="Cancel" onPress={() => polQ.data && setDraft({ ...polQ.data })} />
          <Button
            small
            variant="secondary"
            title="Reset Defaults"
            onPress={() =>
              setDraft({
                ...p,
                working_days: ["mon", "tue", "wed", "thu", "fri"],
                weekly_holidays: ["sat", "sun"],
                saturday_rule: "all_off",
                shift_start: "09:30",
                shift_end: "18:30",
                grace_minutes: 15,
                half_day_hours: 4.5,
                min_working_hours: 8.0,
                break_deduction_enabled: false,
                break_paid: true,
                missed_checkout_action: "flag_for_review",
                missed_checkout_grace_minutes: 60,
              })
            }
          />
        </View>
      </Card>

      {(histQ.data ?? []).length > 0 && (
        <Card style={{ gap: spacing.sm }}>
          <T variant="h3">Policy Change History</T>
          {(histQ.data ?? []).slice(0, 8).map((h: any) => (
            <View key={h.id} style={[styles.toggleRow, { borderBottomColor: colors.divider }]}>
              <View style={{ flex: 1 }}>
                <T variant="bodyMedium">{h.actor_name || h.actor_id} · Effective {h.effective_from}</T>
                <T variant="caption" color="muted">
                  Changed: {Object.keys(h.changes || {}).join(", ") || "policy"} · {(h.at || "").slice(0, 16).replace("T", " ")}
                </T>
              </View>
            </View>
          ))}
        </Card>
      )}
    </View>
  );
}

export function MissedCheckoutsPanel() {
  const { colors } = useTheme();
  const qc = useQueryClient();
  const toast = useToast();
  const [outTimes, setOutTimes] = useState<Record<string, string>>({});
  const [remarks, setRemarks] = useState<Record<string, string>>({});

  const mcQ = useQuery({ queryKey: ["org-missed-checkouts"], queryFn: () => api<any[]>("/org-admin/missed-checkouts") });
  const runMut = useMutation({
    mutationFn: () => api<any>("/org-admin/missed-checkouts/run", { method: "POST" }),
    onSuccess: (res) => {
      qc.invalidateQueries({ queryKey: ["org-missed-checkouts"] });
      toast(`Scheduler complete: ${res.processed} flagged, ${res.skipped_active_shift} active skipped`);
    },
    onError: (e: any) => toast(e.message ?? "Scheduler run failed", "error"),
  });

  const actMut = useMutation({
    mutationFn: (payload: { id: string; action: string; punch_out_time?: string; remarks?: string }) =>
      api(`/org-admin/missed-checkouts/${payload.id}/action`, {
        method: "POST",
        body: { action: payload.action, punch_out_time: payload.punch_out_time, remarks: payload.remarks || "" },
      }),
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ["org-missed-checkouts"] });
      toast("Missed checkout review updated");
    },
    onError: (e: any) => toast(e.message ?? "Action failed", "error"),
  });

  return (
    <Card style={{ gap: spacing.md }} testID="missed-checkouts-panel">
      <View style={styles.rowBetween}>
        <View style={{ flex: 1 }}>
          <T variant="h3">Missed Checkout HR Review</T>
          <T variant="caption" color="muted">Original punch records are preserved with full audit history. Self-approval is blocked.</T>
        </View>
        <Button small variant="secondary" title="Run Scan" icon="refresh-outline" loading={runMut.isPending} onPress={() => runMut.mutate()} />
      </View>

      {(mcQ.data ?? []).length === 0 ? (
        <T variant="caption" color="muted">No pending missed checkouts requiring review.</T>
      ) : (
        (mcQ.data ?? []).map((r: any) => (
          <View key={r.id} style={[styles.mcCard, { borderColor: colors.border, backgroundColor: colors.surfaceSecondary }]}>
            <View style={styles.rowBetween}>
              <View style={{ flex: 1 }}>
                <T variant="bodyMedium">{r.employee?.name || r.user_id} ({r.employee?.employee_code || "—"})</T>
                <T variant="caption" color="muted">
                  {r.employee?.department || "General"} · {r.date} · Shift {r.shift_snapshot?.shift_start || "09:30"}–{r.shift_snapshot?.shift_end || "18:30"} · In: {fmtTime(r.punch_in)}
                </T>
              </View>
              <StatusBadge status={r.verification_status || "needs_hr_review"} />
            </View>
            <View style={styles.gridRow}>
              <View style={styles.gridCol}>
                <Field label="Corrected Check-Out (HH:MM)" value={outTimes[r.id] ?? "18:30"} onChangeText={(v) => setOutTimes({ ...outTimes, [r.id]: v })} placeholder="18:30" />
              </View>
              <View style={styles.gridCol}>
                <Field label="Remarks / Clarification" value={remarks[r.id] ?? ""} onChangeText={(v) => setRemarks({ ...remarks, [r.id]: v })} placeholder="Add HR note" />
              </View>
            </View>
            <View style={styles.chipWrap}>
              <Button small title="Correct & Approve" onPress={() => actMut.mutate({ id: r.id, action: "correct_and_approve", punch_out_time: outTimes[r.id] ?? "18:30", remarks: remarks[r.id] })} />
              <Button small variant="secondary" title="Request Clarification" onPress={() => actMut.mutate({ id: r.id, action: "request_clarification", remarks: remarks[r.id] })} />
              <Button small variant="secondary" title="Flag Review" onPress={() => actMut.mutate({ id: r.id, action: "flag_further_review", remarks: remarks[r.id] })} />
              <Button small variant="danger" title="Reject" onPress={() => actMut.mutate({ id: r.id, action: "reject", remarks: remarks[r.id] })} />
            </View>
          </View>
        ))
      )}
    </Card>
  );
}

export function AuditLogsPanel() {
  const { colors } = useTheme();
  const [search, setSearch] = useState("");
  const [action, setAction] = useState("");
  const [dept, setDept] = useState("");

  const qParams = new URLSearchParams();
  if (search.trim()) qParams.set("search", search.trim());
  if (action.trim()) qParams.set("action", action.trim());
  if (dept.trim()) qParams.set("department", dept.trim());

  const logsQ = useQuery({
    queryKey: ["org-audit-logs", search, action, dept],
    queryFn: () => api<any[]>(`/org-admin/audit-logs?${qParams.toString()}`),
  });

  return (
    <Card style={{ gap: spacing.md }} testID="audit-logs-panel">
      <View style={styles.rowBetween}>
        <View style={{ flex: 1 }}>
          <T variant="h3">Organisation Audit Logs</T>
          <T variant="caption" color="muted">Read-only immutable trail. Passwords, tokens, and sensitive fields are automatically redacted.</T>
        </View>
        <Ionicons name="shield-checkmark-outline" size={20} color={colors.brandPrimary} />
      </View>

      <View style={styles.gridRow}>
        <View style={styles.gridCol}><Field label="Search" value={search} onChangeText={setSearch} placeholder="Action, entity, actor..." /></View>
        <View style={styles.gridCol}><Field label="Action Type" value={action} onChangeText={setAction} placeholder="e.g. update_attendance_policy" /></View>
        <View style={styles.gridCol}><Field label="Department" value={dept} onChangeText={setDept} placeholder="e.g. Computer Science" /></View>
      </View>

      {(logsQ.data ?? []).slice(0, 40).map((log: any, idx: number) => (
        <View key={log.id || idx} style={[styles.toggleRow, { borderBottomColor: colors.divider }]}>
          <View style={{ flex: 1 }}>
            <T variant="bodyMedium">{log.action} · {log.entity_type || "system"}</T>
            <T variant="caption" color="muted">
              Actor: {log.actor_id || "system"} · Target: {log.entity_id || "—"} · {(log.at || log.created_at || "").slice(0, 19).replace("T", " ")}
            </T>
          </View>
        </View>
      ))}
      {(logsQ.data ?? []).length === 0 && <T variant="caption" color="muted">No audit records matched your filters.</T>}
    </Card>
  );
}

export function DesignationsAndCampusPanel() {
  const { colors } = useTheme();
  const qc = useQueryClient();
  const toast = useToast();
  const [desigName, setDesigName] = useState("");
  const [desigGrade, setDesigGrade] = useState("");

  const desigQ = useQuery({ queryKey: ["org-designations"], queryFn: () => api<any[]>("/org-admin/designations") });
  const campusAttQ = useQuery({ queryKey: ["org-campus-att"], queryFn: () => api<any>("/org-admin/campus-attendance") });

  const addDesig = useMutation({
    mutationFn: () => api("/org-admin/designations", { method: "POST", body: { name: desigName, grade: desigGrade } }),
    onSuccess: () => {
      setDesigName("");
      setDesigGrade("");
      qc.invalidateQueries({ queryKey: ["org-designations"] });
      toast("Designation added");
    },
    onError: (e: any) => toast(e.message ?? "Failed to add designation", "error"),
  });

  const delDesig = useMutation({
    mutationFn: (id: string) => api(`/org-admin/designations/${id}`, { method: "DELETE" }),
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ["org-designations"] });
      toast("Designation removed");
    },
  });

  return (
    <View style={{ gap: spacing.md }}>
      <Card style={{ gap: spacing.md }} testID="designations-master-card">
        <T variant="h3">Designation Master</T>
        <View style={styles.gridRow}>
          <View style={styles.gridCol}><Field label="Designation Name" value={desigName} onChangeText={setDesigName} placeholder="e.g. Assistant Professor" /></View>
          <View style={styles.gridCol}><Field label="Grade / Cadre" value={desigGrade} onChangeText={setDesigGrade} placeholder="e.g. Level 10" /></View>
        </View>
        <Button small title="Add Designation" icon="add-outline" disabled={!desigName.trim()} loading={addDesig.isPending} onPress={() => addDesig.mutate()} />
        {(desigQ.data ?? []).map((d: any) => (
          <View key={d.id} style={[styles.toggleRow, { borderBottomColor: colors.divider }]}>
            <T variant="bodyMedium" style={{ flex: 1 }}>{d.name}{d.grade ? ` · ${d.grade}` : ""}</T>
            <Button small variant="danger" title="Remove" onPress={() => delDesig.mutate(d.id)} />
          </View>
        ))}
      </Card>

      <Card style={{ gap: spacing.sm }} testID="campus-attendance-card">
        <T variant="h3">Campus-Wise Attendance ({campusAttQ.data?.date || "Today"})</T>
        {(campusAttQ.data?.campuses ?? []).map((c: any) => (
          <View key={c.campus} style={[styles.toggleRow, { borderBottomColor: colors.divider }]}>
            <T variant="bodyMedium" style={{ flex: 1 }}>{c.campus}</T>
            <T variant="caption" color="muted">Total {c.total} · Present {c.present} · Late {c.late} · WFH {c.wfh}</T>
          </View>
        ))}
      </Card>
    </View>
  );
}

const styles = StyleSheet.create({
  rowBetween: { flexDirection: "row", alignItems: "center", justifyContent: "space-between", gap: spacing.sm, flexWrap: "wrap" },
  chipWrap: { flexDirection: "row", flexWrap: "wrap", gap: spacing.xs },
  chip: { paddingHorizontal: 12, paddingVertical: 7, borderRadius: radius.pill, borderWidth: 1 },
  gridRow: { flexDirection: "row", flexWrap: "wrap", gap: spacing.sm },
  gridCol: { flex: 1, minWidth: 150 },
  toggleRow: { flexDirection: "row", alignItems: "center", justifyContent: "space-between", paddingVertical: spacing.xs, borderBottomWidth: 1, gap: spacing.sm },
  mcCard: { padding: spacing.md, borderRadius: radius.md, borderWidth: 1, gap: spacing.sm },
});
