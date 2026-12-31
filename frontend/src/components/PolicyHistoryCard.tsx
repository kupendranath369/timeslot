import { useQuery } from "@tanstack/react-query";
import { StyleSheet, Text, View } from "react-native";

import { api } from "@/src/api";
import { Card, T } from "@/src/components/ui";
import { spacing } from "@/src/theme";

const FIELD_LABELS: Record<string, string> = {
  overtime_payout_mode: "Overtime Payout Mode",
  overtime_hourly_multiplier: "Overtime Multiplier",
  overtime_policy_effective_from: "Overtime Effective Date",
  legacy_overtime_payout_mode: "Legacy Overtime Mode",
  weekly_off_work_exempt_penalties: "Weekly-Off Penalty Exemption",
  holiday_work_exempt_penalties: "Holiday Penalty Exemption",
  comp_off_enabled: "Compensatory Leave Enabled",
  comp_off_requires_hr_approval: "Comp-Off Requires HR Approval",
  comp_off_min_hours_half_day: "Comp-Off Half-Day Min Hours",
  comp_off_min_hours_full_day: "Comp-Off Full-Day Min Hours",
  comp_off_expiry_days: "Comp-Off Expiry (Days)",
  weekly_off_compensation_mode: "Weekly-Off Compensation",
  holiday_compensation_mode: "Public Holiday Compensation",
  geofence: "Campus Geofencing",
  reject_mock_gps: "Reject Mock GPS",
  reject_low_gps_accuracy: "Reject Low GPS Accuracy",
  max_gps_accuracy_m: "Max GPS Accuracy (m)",
  block_punch_without_campus: "Block Punch Without Campus",
};

function fmtMode(v: unknown): string {
  const s = String(v ?? "");
  if (s === "approved_only") return "HR Approval Required";
  if (s === "disabled") return "Track Only";
  if (s === "auto") return "Automatic Payment";
  if (s === "hr_decision") return "HR Decision";
  if (s === "record_for_review") return "Record for Review";
  if (s === "comp_off") return "Comp-Off";
  if (s === "overtime") return "Overtime";
  return s;
}

export function PolicyHistoryCard({ policy }: { policy?: Record<string, any> | null }) {
  const histQ = useQuery({
    queryKey: ["org-policy-history"],
    queryFn: () => api<any[]>("/org-admin/attendance-policy/history?limit=15"),
  });

  const rows = histQ.data ?? [];
  const effFrom = policy?.overtime_policy_effective_from || "Not set (applies to all dates)";
  const legacyMode = policy?.legacy_overtime_payout_mode
    ? fmtMode(policy.legacy_overtime_payout_mode)
    : "Same as current policy";

  return (
    <Card testID="policy-history-card" style={{ gap: 12 }}>
      <T variant="h3">Policy History &amp; Effective Dates</T>
      <Text style={styles.sub}>
        Track every institutional attendance, overtime, and Comp-Off policy change along with who approved it and when it takes effect.
      </Text>

      <View style={styles.metaBanner} testID="policy-effective-summary">
        <Text style={styles.metaLine}>
          <Text style={styles.bold}>Current Overtime Mode: </Text>
          {fmtMode(policy?.overtime_payout_mode || "approved_only")}
        </Text>
        <Text style={styles.metaLine}>
          <Text style={styles.bold}>Effective From: </Text>
          {effFrom}
        </Text>
        <Text style={styles.metaLine}>
          <Text style={styles.bold}>Before Effective Date (Legacy): </Text>
          {legacyMode}
        </Text>
      </View>

      {histQ.isLoading ? (
        <Text style={styles.hint}>Loading policy history…</Text>
      ) : histQ.isError ? (
        <Text style={styles.err}>Unable to load policy history right now.</Text>
      ) : rows.length === 0 ? (
        <Text style={styles.hint} testID="policy-history-empty">
          No policy updates recorded yet. Changes saved above will appear here automatically.
        </Text>
      ) : (
        <View style={{ gap: spacing.xs }}>
          {rows.map((row: any, idx: number) => {
            const changes = row.changes || {};
            const keys = Object.keys(changes).filter(
              (k) => !["overtime_policy_confirmed_at", "overtime_policy_confirmed_by"].includes(k),
            );
            return (
              <View key={row.id || idx} style={styles.entry} testID={`policy-history-row-${idx}`}>
                <View style={styles.entryHeader}>
                  <Text style={styles.actor}>{row.actor_name || row.actor_id || "HR Administrator"}</Text>
                  <Text style={styles.dateText}>{String(row.at || "").slice(0, 16).replace("T", " ")}</Text>
                </View>
                <Text style={styles.effText}>Effective from: {row.effective_from || "Immediate"}</Text>
                <View style={{ gap: 2, marginTop: 4 }}>
                  {keys.length === 0 ? (
                    <Text style={styles.hint}>Policy confirmed</Text>
                  ) : (
                    keys.slice(0, 6).map((k) => (
                      <Text key={k} style={styles.changeItem}>
                        • {FIELD_LABELS[k] || k.replace(/_/g, " ")}: {fmtMode(changes[k])}
                      </Text>
                    ))
                  )}
                </View>
              </View>
            );
          })}
        </View>
      )}
    </Card>
  );
}

const styles = StyleSheet.create({
  sub: { fontSize: 13, color: "#475569", lineHeight: 18 },
  hint: { fontSize: 12, color: "#64748B", lineHeight: 17 },
  err: { fontSize: 12, color: "#DC2626" },
  metaBanner: {
    backgroundColor: "#EAF5FF",
    borderColor: "#BFDBFE",
    borderWidth: 1,
    borderRadius: 12,
    padding: 12,
    gap: 4,
  },
  metaLine: { fontSize: 12, color: "#1E3A8A" },
  bold: { fontWeight: "700" },
  entry: {
    borderWidth: 1,
    borderColor: "#E2E8F0",
    borderRadius: 12,
    padding: 10,
    backgroundColor: "#F8FAFC",
  },
  entryHeader: {
    flexDirection: "row",
    justifyContent: "space-between",
    alignItems: "center",
    flexWrap: "wrap",
    gap: 6,
  },
  actor: { fontSize: 13, fontWeight: "700", color: "#0F172A" },
  dateText: { fontSize: 11, color: "#64748B" },
  effText: { fontSize: 11, fontWeight: "600", color: "#2563EB", marginTop: 2 },
  changeItem: { fontSize: 12, color: "#334155" },
});
