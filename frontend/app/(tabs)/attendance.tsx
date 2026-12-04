import { Ionicons } from "@react-native-vector-icons/ionicons";
import { useQuery } from "@tanstack/react-query";
import dayjs from "dayjs";
import { useState } from "react";
import { RefreshControl, ScrollView, StyleSheet, View } from "react-native";
import { useSafeAreaInsets } from "react-native-safe-area-context";

import { api } from "@/src/api";
import { MonthGrid, MonthNav } from "@/src/components/calendar";
import { CancelRequestButton } from "@/src/components/CancelRequestButton";
import { RegularizeSheet } from "@/src/components/RegularizeSheet";
import {
  Button,
  Card,
  EmptyState,
  ErrorCard,
  Segmented,
  Skeleton,
  StatusBadge,
  T,
  TabHeader,
} from "@/src/components/ui";
import { fmtDay, fmtHours, fmtTime } from "@/src/format";
import { usesNativeTabs } from "@/src/navigation";
import { radius, spacing, ThemeColors, useTheme } from "@/src/theme";

import { useDashboard } from "@/src/hooks";

const LEGEND: { key: keyof ThemeColors; label: string }[] = [
  { key: "present", label: "Present" },
  { key: "late", label: "Late" },
  { key: "wfh", label: "WFH" },
  { key: "absent", label: "Absent" },
  { key: "leave", label: "Leave" },
  { key: "holiday", label: "Off" },
];

export default function Attendance() {
  const { colors } = useTheme();
  const insets = useSafeAreaInsets();
  const bottomChrome = usesNativeTabs ? insets.bottom : 0;
  const [month, setMonth] = useState(dayjs().format("YYYY-MM"));
  const [tab, setTab] = useState<"log" | "requests">("log");
  const [regDate, setRegDate] = useState<string | null>(null);
  const dash = useDashboard();
  const q = useQuery({
    queryKey: ["attendance", month],
    queryFn: () => api<any>(`/attendance/month?month=${month}`),
  });
  const regs = useQuery({
    queryKey: ["regs"],
    queryFn: () => api<any[]>("/attendance/regularizations"),
  });

  const statusByDate: Record<string, string> = {};
  q.data?.days.forEach((d: any) => (statusByDate[d.date] = d.status));
  const holidays = (q.data?.days ?? []).filter((d: any) => d.holiday);

  const dayStyle = (d: string) => {
    const s = statusByDate[d];
    if (!s || s === "none") return undefined;
    const c = (colors as any)[s] as string;
    if (s === "holiday")
      return { bg: colors.surfaceTertiary, fg: colors.muted };
    return {
      bg: c,
      fg:
        s === "late" || s === "present" || s === "absent"
          ? "#FFFFFF"
          : "#FFFFFF",
    };
  };

  return (
    <View
      style={{ flex: 1, backgroundColor: colors.surface }}
      testID="attendance-screen"
    >
      <TabHeader
        title="Attendance"
        subtitle={
          q.data
            ? `${fmtHours(q.data.total_hours)} logged this month`
            : "Your monthly record"
        }
        approvals={dash.data?.approvals_pending}
      />
      <ScrollView
        contentContainerStyle={{
          padding: spacing.lg,
          gap: spacing.lg,
          paddingBottom: bottomChrome + spacing.xl,
        }}
        refreshControl={
          <RefreshControl
            refreshing={q.isRefetching}
            onRefresh={() => {
              q.refetch();
              regs.refetch();
            }}
            tintColor={colors.brandSecondary}
          />
        }
      >
        <Card style={{ gap: spacing.md }} testID="attendance-calendar-card">
          <MonthNav
            month={month}
            onChange={setMonth}
            testID="attendance-month"
          />
          {q.isLoading ? (
            <Skeleton h={260} r={radius.md} />
          ) : q.isError ? (
            <ErrorCard
              message="Error loading calendar"
              onRetry={q.refetch}
              testID="attendance-error"
            />
          ) : (
            <MonthGrid
              month={month}
              testID="attendance-calendar"
              dayStyle={dayStyle}
              onSelect={(d) => {
                if (
                  d <= dayjs().format("YYYY-MM-DD") &&
                  statusByDate[d] !== "holiday"
                )
                  setRegDate(d);
              }}
            />
          )}
          <View style={styles.legend}>
            {LEGEND.map((l) => (
              <View key={l.key} style={styles.legendItem}>
                <View
                  style={[
                    styles.legendDot,
                    {
                      backgroundColor:
                        l.key === "holiday"
                          ? colors.surfaceTertiary
                          : (colors[l.key] as string),
                    },
                  ]}
                />
                <T variant="caption" color="onSurfaceTertiary">
                  {l.label}
                </T>
              </View>
            ))}
          </View>
          {holidays.length > 0 && (
            <T variant="caption">
              Holidays:{" "}
              {holidays
                .map(
                  (h: any) => `${h.holiday} (${dayjs(h.date).format("D MMM")})`,
                )
                .join(", ")}
            </T>
          )}
        </Card>

        {q.data && (
          <View style={styles.stats} testID="attendance-stats">
            {(["present", "late", "wfh", "absent"] as const).map((k) => (
              <View
                key={k}
                style={[
                  styles.stat,
                  { backgroundColor: colors.surfaceSecondary },
                ]}
              >
                <T variant="h2" color={k}>
                  {q.data.counts[k]}
                </T>
                <T variant="caption">
                  {k === "wfh" ? "WFH" : k[0].toUpperCase() + k.slice(1)}
                </T>
              </View>
            ))}
          </View>
        )}

        <Button
          testID="open-regularize-button"
          variant="secondary"
          icon="create-outline"
          title="Regularize attendance"
          onPress={() =>
            setRegDate(dayjs().subtract(1, "day").format("YYYY-MM-DD"))
          }
        />

        <Segmented
          testID="attendance-segment"
          value={tab}
          onChange={setTab}
          options={[
            { key: "log", label: "Daily log" },
            {
              key: "requests",
              label: `My requests${regs.data?.filter((r) => r.status === "pending").length ? ` (${regs.data.filter((r) => r.status === "pending").length})` : ""}`,
            },
          ]}
        />

        {tab === "log" ? (
          q.isLoading ? (
            <View style={{ gap: spacing.sm }}>
              {[0, 1, 2].map((i) => (
                <Skeleton key={i} h={64} r={radius.md} />
              ))}
            </View>
          ) : q.data?.logs.length ? (
            <View style={{ gap: spacing.sm }}>
              {q.data.logs.map((l: any) => (
                <Card
                  key={l.id ?? l.date}
                  style={styles.log}
                  testID={`attendance-log-${l.date}`}
                >
                  <View
                    style={[
                      styles.bar,
                      {
                        backgroundColor:
                          (colors as any)[l.status] ?? colors.muted,
                      },
                    ]}
                  />
                  <View style={{ flex: 1, gap: 2 }}>
                    <T variant="bodyMedium">{fmtDay(l.date)}</T>
                    <T variant="caption">
                      {fmtTime(l.punch_in)} →{" "}
                      {l.punch_out ? fmtTime(l.punch_out) : "in progress"}
                      {l.regularized ? " · regularized" : ""}
                    </T>
                  </View>
                  <View style={{ alignItems: "flex-end", gap: 2 }}>
                    <T variant="mono">{fmtHours(l.hours)}</T>
                    <T variant="caption" color={l.status}>
                      {l.status.toUpperCase()}
                    </T>
                  </View>
                </Card>
              ))}
            </View>
          ) : (
            <EmptyState
              icon="calendar-clear-outline"
              title="No attendance records"
              subtitle="No punches found for this month."
              testID="attendance-empty"
            />
          )
        ) : regs.data?.length ? (
          <View style={{ gap: spacing.sm }}>
            {regs.data.map((r) => (
              <Card
                key={r.id}
                style={{ gap: 6 }}
                testID={`regularization-${r.id}`}
              >
                <View style={styles.between}>
                  <T variant="bodyMedium">{fmtDay(r.date)}</T>
                  <StatusBadge status={r.status} />
                </View>
                <T variant="caption">
                  {r.kind === "missed_punch"
                    ? "Missed punch"
                    : "Time correction"}{" "}
                  · {r.punch_in} – {r.punch_out}
                </T>
                <T variant="body" color="onSurfaceTertiary">
                  {r.reason}
                </T>
                {!!r.comment && (
                  <View style={styles.comment}>
                    <Ionicons
                      name="chatbubble-ellipses-outline"
                      size={14}
                      color={colors.muted}
                    />
                    <T variant="caption" style={{ flex: 1 }}>
                      {r.comment}
                    </T>
                  </View>
                )}
                {r.status === "pending" && (
                  <CancelRequestButton kind="regularization" id={r.id} />
                )}
              </Card>
            ))}
          </View>
        ) : (
          <EmptyState
            icon="document-text-outline"
            title="No regularization requests"
            subtitle="Tap a day on the calendar to fix a missed punch."
            testID="regularizations-empty"
          />
        )}
      </ScrollView>
      <RegularizeSheet
        visible={!!regDate}
        initialDate={regDate ?? undefined}
        onClose={() => setRegDate(null)}
      />
    </View>
  );
}

const styles = StyleSheet.create({
  legend: { flexDirection: "row", flexWrap: "wrap", gap: spacing.md },
  legendItem: { flexDirection: "row", alignItems: "center", gap: 6 },
  legendDot: { width: 10, height: 10, borderRadius: 5 },
  stats: { flexDirection: "row", gap: spacing.sm },
  stat: {
    flex: 1,
    borderRadius: radius.md,
    padding: spacing.md,
    alignItems: "center",
  },
  log: {
    flexDirection: "row",
    alignItems: "center",
    gap: spacing.md,
    paddingVertical: spacing.md,
  },
  bar: { width: 4, alignSelf: "stretch", borderRadius: 2 },
  between: {
    flexDirection: "row",
    alignItems: "center",
    justifyContent: "space-between",
  },
  comment: { flexDirection: "row", gap: 6, alignItems: "center" },
});
