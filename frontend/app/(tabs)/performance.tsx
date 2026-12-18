import { Ionicons } from "@react-native-vector-icons/ionicons";
import { useQuery } from "@tanstack/react-query";
import dayjs from "dayjs";
import { useState } from "react";
import { RefreshControl, ScrollView, StyleSheet, View } from "react-native";
import { useSafeAreaInsets } from "react-native-safe-area-context";

import { api } from "@/src/api";
import { MonthNav } from "@/src/components/calendar";
import { StackHeader } from "@/src/components/StackHeader";
import { Card, Skeleton, T } from "@/src/components/ui";
import { useDashboard } from "@/src/hooks";
import { radius, spacing, useTheme } from "@/src/theme";

export default function PerformanceScreen() {
  const { colors } = useTheme();
  const insets = useSafeAreaInsets();
  const [month, setMonth] = useState(dayjs().format("YYYY-MM"));

  const dashQ = useDashboard();
  const monthQ = useQuery({
    queryKey: ["attendance", month],
    queryFn: () => api<any>(`/attendance/month?month=${month}`),
  });
  const leavesQ = useQuery({
    queryKey: ["leaves"],
    queryFn: () => api<any>("/leaves"),
  });

  const stats = monthQ.data?.stats;
  const counts = monthQ.data?.counts ?? {};
  const bal = leavesQ.data?.balance ?? dashQ.data?.leave_balance ?? {};
  const totalPaidBalance = Number(((bal.casual ?? 0) + (bal.sick ?? 0) + (bal.earned ?? 0)).toFixed(1));

  // Paid leaves taken in the selected month
  const leaveList: any[] = Array.isArray(leavesQ.data) ? leavesQ.data : (leavesQ.data?.items ?? []);
  const paidLeavesTaken = leaveList
    .filter((lv) => lv.status === "approved" && (lv.from_date || "").startsWith(month))
    .reduce((sum, lv) => sum + Number(lv.days || 0), 0);

  // OOD (On Official Duty) days in selected month
  const oodDays = Number(counts.on_duty ?? 0);

  // Compensatory Off (Comp-Off) earned from overtime (1 Comp-Off per 8h overtime)
  const otHours = Number(stats?.overtime_hours ?? 0);
  const compOffDays = Number((otHours / 8).toFixed(1));

  // Recommended extra metrics: Punctuality % and Avg hours/day
  const presentDays = Number(stats?.present_days ?? 0);
  const lateArrivals = Number(stats?.late_arrivals ?? 0);
  const punctualityPct = presentDays > 0 ? Math.max(0, Math.round(((presentDays - lateArrivals) / presentDays) * 100)) : 100;
  const avgHours = presentDays > 0 ? Number((Number(stats?.total_working_hours ?? 0) / presentDays).toFixed(1)) : 0;

  const primaryCards = [
    {
      label: "Working Days",
      value: `${presentDays} / ${stats?.total_working_days ?? 0}`,
      sub: `${stats?.attendance_percentage ?? 0}% attendance`,
      icon: "calendar-outline",
      tint: colors.brandPrimary,
      bg: colors.attendancePanel,
    },
    {
      label: "Paid Leaves",
      value: `${paidLeavesTaken}d used`,
      sub: `${totalPaidBalance}d balance left`,
      icon: "leaf-outline",
      tint: colors.purple,
      bg: colors.purpleSoft,
    },
    {
      label: "OOD (On Duty)",
      value: `${oodDays} day${oodDays === 1 ? "" : "s"}`,
      sub: "Official external duty",
      icon: "briefcase-outline",
      tint: colors.brandPrimary,
      bg: colors.infoPanel,
    },
    {
      label: "Compensatory Off",
      value: `${compOffDays}d`,
      sub: `${otHours}h overtime logged`,
      icon: "ribbon-outline",
      tint: colors.warning,
      bg: colors.warningSoft,
    },
  ];

  const extraMetrics = [
    { label: "Punctuality Score", value: `${punctualityPct}%`, icon: "checkmark-circle-outline", color: colors.success },
    { label: "Total Working Hours", value: `${stats?.total_working_hours ?? 0} hrs`, icon: "time-outline", color: colors.brandPrimary },
    { label: "Average Hours / Day", value: `${avgHours} hrs`, icon: "speedometer-outline", color: colors.brandPrimary },
    { label: "Late Arrivals", value: `${lateArrivals}`, icon: "alert-circle-outline", color: colors.warning },
    { label: "Early Departures", value: `${stats?.early_departures ?? 0}`, icon: "log-out-outline", color: colors.warning },
    { label: "Absent Days", value: `${stats?.absent_days ?? 0}`, icon: "close-circle-outline", color: colors.error },
  ];

  return (
    <View style={{ flex: 1, backgroundColor: colors.surface }} testID="performance-screen">
      <StackHeader title="My Performance" />
      <ScrollView
        contentContainerStyle={{
          padding: spacing.lg,
          gap: spacing.lg,
          paddingBottom: insets.bottom + spacing.xl,
          maxWidth: 720,
          width: "100%",
          alignSelf: "center",
        }}
        refreshControl={
          <RefreshControl
            refreshing={monthQ.isRefetching}
            onRefresh={() => {
              monthQ.refetch();
              leavesQ.refetch();
              dashQ.refetch();
            }}
          />
        }
      >
        <MonthNav month={month} onChange={setMonth} testID="performance-month" />

        {monthQ.isLoading ? (
          <View style={{ gap: spacing.md }}>
            <Skeleton h={120} r={radius.lg} />
            <Skeleton h={180} r={radius.lg} />
          </View>
        ) : (
          <>
            {/* Overall Performance Summary Card */}
            <Card style={[styles.heroCard, { backgroundColor: colors.brandPrimary }]}>
              <View style={{ flex: 1, gap: 4 }}>
                <T variant="caption" color="#FFFFFF" style={{ opacity: 0.85 }}>
                  MONTHLY ATTENDANCE &amp; PUNCTUALITY
                </T>
                <T variant="display" color="#FFFFFF">
                  {stats?.attendance_percentage ?? 0}%
                </T>
                <T variant="caption" color="#FFFFFF" style={{ opacity: 0.9 }}>
                  Punctuality: {punctualityPct}% · Avg {avgHours} hrs/day
                </T>
              </View>
              <View style={styles.heroBadge}>
                <Ionicons name="trending-up" size={30} color="#FFFFFF" />
              </View>
            </Card>

            {/* Core 4 Metrics: Working Days, Paid Leaves, OOD, Compensatory Off */}
            <View style={styles.grid}>
              {primaryCards.map((c) => (
                <Card key={c.label} style={[styles.metricCard, { borderWidth: 1, borderColor: colors.border }]}>
                  <View style={[styles.iconCircle, { backgroundColor: c.bg }]}>
                    <Ionicons name={c.icon as any} size={20} color={c.tint} />
                  </View>
                  <T variant="caption" color="muted">{c.label}</T>
                  <T variant="h3" style={{ color: colors.onSurface }}>{c.value}</T>
                  <T variant="caption" color="muted">{c.sub}</T>
                </Card>
              ))}
            </View>

            {/* Paid Leave Breakdown */}
            <Card style={{ gap: spacing.sm, borderWidth: 1, borderColor: colors.border }}>
              <T variant="h3">Paid Leave Balance Breakdown</T>
              <View style={styles.leaveRow}>
                {[
                  ["Casual", bal.casual ?? 0],
                  ["Sick", bal.sick ?? 0],
                  ["Earned", bal.earned ?? 0],
                ].map(([lbl, val]) => (
                  <View key={lbl as string} style={[styles.leavePill, { backgroundColor: colors.surfaceTertiary }]}>
                    <T variant="h3" style={{ color: colors.brandPrimary }}>{val}</T>
                    <T variant="caption" color="muted">{lbl}</T>
                  </View>
                ))}
              </View>
            </Card>

            {/* Detailed Insights */}
            <Card style={{ gap: spacing.xs, borderWidth: 1, borderColor: colors.border }}>
              <T variant="h3" style={{ marginBottom: 4 }}>Detailed Insights</T>
              {extraMetrics.map((m) => (
                <View key={m.label} style={[styles.detailRow, { borderBottomColor: colors.divider }]}>
                  <View style={{ flexDirection: "row", alignItems: "center", gap: 10 }}>
                    <Ionicons name={m.icon as any} size={18} color={m.color} />
                    <T variant="body">{m.label}</T>
                  </View>
                  <T variant="bodyMedium">{m.value}</T>
                </View>
              ))}
            </Card>
          </>
        )}
      </ScrollView>
    </View>
  );
}

const styles = StyleSheet.create({
  heroCard: { flexDirection: "row", alignItems: "center", padding: spacing.lg, borderRadius: radius.lg },
  heroBadge: { width: 56, height: 56, borderRadius: 28, backgroundColor: "rgba(255,255,255,0.18)", alignItems: "center", justifyContent: "center" },
  grid: { flexDirection: "row", flexWrap: "wrap", gap: spacing.sm },
  metricCard: { width: "48%", flexGrow: 1, gap: 4, padding: spacing.md },
  iconCircle: { width: 38, height: 38, borderRadius: 19, alignItems: "center", justifyContent: "center", marginBottom: 4 },
  leaveRow: { flexDirection: "row", gap: spacing.sm },
  leavePill: { flex: 1, padding: spacing.sm, borderRadius: radius.md, alignItems: "center", gap: 2 },
  detailRow: { flexDirection: "row", justifyContent: "space-between", alignItems: "center", paddingVertical: 10, borderBottomWidth: StyleSheet.hairlineWidth },
});
