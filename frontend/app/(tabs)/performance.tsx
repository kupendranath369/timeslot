import { Ionicons } from "@react-native-vector-icons/ionicons";
import { useQuery } from "@tanstack/react-query";
import dayjs from "dayjs";
import { useState } from "react";
import { RefreshControl, ScrollView, StyleSheet, Text, View } from "react-native";
import { useSafeAreaInsets } from "react-native-safe-area-context";

import { api } from "@/src/api";
import { MonthNav } from "@/src/components/calendar";
import { NotificationBell } from "@/src/components/NotificationsSheet";
import { AuthenticatedHeader } from "@/src/components/OrgBrandingHeader";
import { Card, EmptyState, Skeleton } from "@/src/components/ui";
import { useDashboard } from "@/src/hooks";
import { serifFont, spacing, useTheme } from "@/src/theme";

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

  const leaveList: any[] = Array.isArray(leavesQ.data) ? leavesQ.data : (leavesQ.data?.items ?? []);
  const paidLeavesTaken = leaveList
    .filter((lv) => lv.status === "approved" && (lv.from_date || "").startsWith(month))
    .reduce((sum, lv) => sum + Number(lv.days || 0), 0);

  const oodDays = Number(counts.on_duty ?? 0);
  const otHours = Number(stats?.overtime_hours ?? 0);
  const compOffDays = Number((otHours / 8).toFixed(1));

  const presentDays = Number(stats?.present_days ?? 0);
  const workingDays = Number(stats?.total_working_days ?? 0);
  const lateArrivals = Number(stats?.late_arrivals ?? 0);
  const attendancePct = Number(stats?.attendance_percentage ?? 0);
  const punctualityPct = presentDays > 0 ? Math.max(0, Math.round(((presentDays - lateArrivals) / presentDays) * 100)) : 0;
  const avgHours = presentDays > 0 ? Number((Number(stats?.total_working_hours ?? 0) / presentDays).toFixed(1)) : 0;

  const hasData = !!stats && (presentDays > 0 || workingDays > 0 || (monthQ.data?.logs?.length ?? 0) > 0);

  const primaryCards = [
    {
      label: "Working Days",
      value: `${presentDays} / ${workingDays}`,
      sub: `${attendancePct}% attendance`,
      icon: "calendar-outline",
      tint: "#2563EB",
      bg: "#DDF0FF",
    },
    {
      label: "Paid Leaves",
      value: `${paidLeavesTaken}d used`,
      sub: `${totalPaidBalance}d balance left`,
      icon: "leaf-outline",
      tint: "#7C3AED",
      bg: "#E9E5FF",
    },
    {
      label: "On Official Duty",
      value: `${oodDays} day${oodDays === 1 ? "" : "s"}`,
      sub: "Approved external duty",
      icon: "briefcase-outline",
      tint: "#059669",
      bg: "#DDF8EF",
    },
    {
      label: "Compensatory Off",
      value: `${compOffDays}d`,
      sub: `${otHours}h overtime logged`,
      icon: "ribbon-outline",
      tint: "#D97706",
      bg: "#FFF3D6",
    },
  ];

  const extraMetrics = [
    { label: "Total Working Hours", value: `${stats?.total_working_hours ?? 0} hrs`, icon: "time-outline", color: "#2563EB" },
    { label: "Average Hours / Day", value: `${avgHours} hrs`, icon: "speedometer-outline", color: "#0F766E" },
    { label: "Late Arrivals", value: `${lateArrivals}`, icon: "alert-circle-outline", color: "#D97706" },
    { label: "Early Departures", value: `${stats?.early_departures ?? 0}`, icon: "log-out-outline", color: "#D97706" },
    { label: "Absent Days", value: `${stats?.absent_days ?? 0}`, icon: "close-circle-outline", color: "#DC2626" },
  ];

  return (
    <View style={{ flex: 1, backgroundColor: colors.surface }} testID="performance-screen">
      <AuthenticatedHeader title="Performance" right={<NotificationBell />} />

      <ScrollView
        contentContainerStyle={{
          padding: spacing.lg,
          gap: spacing.lg,
          paddingBottom: insets.bottom + spacing.xxl,
          maxWidth: 760,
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
        <Card style={{ backgroundColor: "#FFFFFF", borderRadius: 18 }}>
          <MonthNav month={month} serif onChange={setMonth} testID="performance-month" />
        </Card>

        {monthQ.isLoading ? (
          <View style={{ gap: spacing.md }}>
            <Skeleton h={148} r={18} />
            <Skeleton h={180} r={18} />
          </View>
        ) : !hasData ? (
          <EmptyState
            icon="trending-up-outline"
            title="No performance data for this month"
            subtitle={`Attendance and punctuality metrics for ${dayjs(`${month}-01`).format("MMMM YYYY")} will appear once records are logged.`}
            testID="performance-empty"
          />
        ) : (
          <>
            {/* Light Aqua Monthly Attendance & Punctuality Card with Simple Progress Bars */}
            <View
              testID="performance-summary-card"
              style={{
                backgroundColor: "#DDF8F5",
                borderColor: "#B8E4DC",
                borderWidth: 1,
                borderRadius: 18,
                padding: spacing.lg,
                gap: spacing.md,
              }}
            >
              <View style={{ flexDirection: "row", alignItems: "center", justifyContent: "space-between" }}>
                <Text style={{ fontFamily: serifFont, fontSize: 19, fontWeight: "700", color: colors.onSurface }}>
                  Monthly Attendance &amp; Punctuality
                </Text>
                <Ionicons name="trending-up-outline" size={22} color="#0F766E" />
              </View>

              <View style={{ gap: 6 }}>
                <View style={styles.rowBetween}>
                  <Text style={{ fontFamily: serifFont, fontSize: 15, color: colors.onSurface }}>Attendance Rate</Text>
                  <Text style={{ fontFamily: serifFont, fontSize: 17, fontWeight: "700", color: "#2563EB" }}>
                    {attendancePct}%
                  </Text>
                </View>
                <View style={styles.barTrack}>
                  <View style={[styles.barFill, { width: `${Math.min(100, Math.max(0, attendancePct))}%`, backgroundColor: "#2563EB" }]} />
                </View>
              </View>

              <View style={{ gap: 6 }}>
                <View style={styles.rowBetween}>
                  <Text style={{ fontFamily: serifFont, fontSize: 15, color: colors.onSurface }}>Punctuality</Text>
                  <Text style={{ fontFamily: serifFont, fontSize: 17, fontWeight: "700", color: "#059669" }}>
                    {punctualityPct}%
                  </Text>
                </View>
                <View style={styles.barTrack}>
                  <View style={[styles.barFill, { width: `${Math.min(100, Math.max(0, punctualityPct))}%`, backgroundColor: "#059669" }]} />
                </View>
              </View>
            </View>

            {/* Core 4 Pastel Metric Cards */}
            <View style={styles.grid}>
              {primaryCards.map((c) => (
                <View
                  key={c.label}
                  style={[styles.metricCard, { backgroundColor: c.bg, borderColor: "rgba(15,23,42,0.06)" }]}
                >
                  <Ionicons name={c.icon as any} size={22} color={c.tint} />
                  <Text style={{ fontFamily: serifFont, fontSize: 13, color: colors.muted }}>{c.label}</Text>
                  <Text style={{ fontFamily: serifFont, fontSize: 21, fontWeight: "700", color: colors.onSurface }}>
                    {c.value}
                  </Text>
                  <Text style={{ fontFamily: serifFont, fontSize: 12, color: colors.muted }}>{c.sub}</Text>
                </View>
              ))}
            </View>

            {/* Detailed Insights */}
            <Card style={{ gap: spacing.xs, borderRadius: 18, backgroundColor: "#FFFFFF" }}>
              <Text style={{ fontFamily: serifFont, fontSize: 19, fontWeight: "700", color: colors.onSurface, marginBottom: 4 }}>
                Attendance Breakdown
              </Text>
              {extraMetrics.map((m, idx) => (
                <View
                  key={m.label}
                  style={[
                    styles.detailRow,
                    {
                      borderBottomColor: colors.divider,
                      borderBottomWidth: idx === extraMetrics.length - 1 ? 0 : StyleSheet.hairlineWidth,
                    },
                  ]}
                >
                  <View style={{ flexDirection: "row", alignItems: "center", gap: 10 }}>
                    <Ionicons name={m.icon as any} size={18} color={m.color} />
                    <Text style={{ fontFamily: serifFont, fontSize: 15, color: colors.onSurface }}>{m.label}</Text>
                  </View>
                  <Text style={{ fontFamily: serifFont, fontSize: 16, fontWeight: "700", color: colors.onSurface }}>
                    {m.value}
                  </Text>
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
  rowBetween: { flexDirection: "row", alignItems: "center", justifyContent: "space-between" },
  barTrack: { height: 8, borderRadius: 4, backgroundColor: "rgba(255,255,255,0.85)", overflow: "hidden" },
  barFill: { height: 8, borderRadius: 4 },
  grid: { flexDirection: "row", flexWrap: "wrap", gap: spacing.sm },
  metricCard: {
    flexBasis: "47%",
    flexGrow: 1,
    minWidth: 135,
    borderRadius: 16,
    borderWidth: 1,
    padding: spacing.md,
    gap: 4,
  },
  detailRow: {
    flexDirection: "row",
    justifyContent: "space-between",
    alignItems: "center",
    paddingVertical: 11,
  },
});
