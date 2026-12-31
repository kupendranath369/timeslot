import { Ionicons } from "@react-native-vector-icons/ionicons";
import { useQuery } from "@tanstack/react-query";
import dayjs from "dayjs";
import { useLocalSearchParams, useRouter } from "expo-router";
import { useEffect, useRef, useState } from "react";
import { Linking, RefreshControl, ScrollView, StyleSheet, Text, useWindowDimensions, View } from "react-native";
import { useSafeAreaInsets } from "react-native-safe-area-context";

import { API_BASE, api, buildAuthorizedUrl } from "@/src/api";
import { MonthGrid, MonthNav } from "@/src/components/calendar";
import { CancelRequestButton } from "@/src/components/CancelRequestButton";
import { type RegKind, RegularizeSheet } from "@/src/components/RegularizeSheet";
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
import { radius, serifFont, spacing, useTheme } from "@/src/theme";
import { useToast } from "@/src/toast";

import { useDashboard } from "@/src/hooks";

const STATUS_COLORS: Record<string, string> = {
  present: "#059669", // Green
  absent: "#DC2626", // Red
  late: "#F59E0B", // Amber
  half_day: "#F59E0B", // Amber
  leave: "#F59E0B", // Amber
  holiday: "#94A3B8", // Grey
  weekly_off: "#94A3B8", // Grey
  on_duty: "#2563EB", // Blue
  wfh: "#2563EB", // Blue
  pending_verification: "#94A3B8", // Grey
};

function formatWorkedDuration(log: any): string {
  if (!log) return "—";
  if (typeof log.hours === "number" && log.hours > 0) {
    const totalMins = Math.round(log.hours * 60);
    const h = Math.floor(totalMins / 60);
    const m = totalMins % 60;
    return m > 0 ? `${h}h ${m}m` : `${h}h 0m`;
  }
  if (log.punch_in && log.punch_out) {
    const mins = Math.max(0, dayjs(log.punch_out).diff(dayjs(log.punch_in), "minute"));
    const h = Math.floor(mins / 60);
    const m = mins % 60;
    return `${h}h ${m}m`;
  }
  return "—";
}

function formatStatusLabel(status?: string | null, isFuture?: boolean): string {
  if (isFuture) return "Upcoming";
  if (!status || status === "none") return "No record";
  return status
    .replace(/_/g, " ")
    .replace(/\b\w/g, (c) => c.toUpperCase());
}

const LEGEND: { key: string; label: string }[] = [
  { key: "present", label: "Present" },
  { key: "absent", label: "Absent" },
  { key: "late", label: "Late" },
  { key: "half_day", label: "Half day" },
  { key: "leave", label: "Leave" },
  { key: "holiday", label: "Holiday" },
  { key: "weekly_off", label: "Weekly off" },
  { key: "on_duty", label: "On duty" },
  { key: "pending_verification", label: "Pending" },
];

export default function Attendance() {
  const { colors } = useTheme();
  const { width } = useWindowDimensions();
  const toast = useToast();
  const router = useRouter();
  const params = useLocalSearchParams<{ regularize_date?: string; attendance_id?: string }>();
  const insets = useSafeAreaInsets();
  const bottomChrome = usesNativeTabs ? insets.bottom : 0;
  const todayIso = dayjs().format("YYYY-MM-DD");
  const [month, setMonth] = useState(() => {
    const rd = typeof params.regularize_date === "string" ? params.regularize_date : "";
    return /^\d{4}-\d{2}-\d{2}$/.test(rd) ? rd.slice(0, 7) : dayjs().format("YYYY-MM");
  });
  const [tab, setTab] = useState<"log" | "requests">("log");
  const [selectedDay, setSelectedDay] = useState<string | null>(() => todayIso);
  const [regDate, setRegDate] = useState<string | null>(null);
  const [regKind, setRegKind] = useState<RegKind | undefined>(undefined);
  const [regRecordOverride, setRegRecordOverride] = useState<any | null>(null);
  const handledDeepLinkRef = useRef<string | null>(null);
  const dash = useDashboard();
  const q = useQuery({
    queryKey: ["attendance", month],
    queryFn: () => api<any>(`/attendance/month?month=${month}`),
  });
  const regs = useQuery({
    queryKey: ["regs"],
    queryFn: () => api<any[]>("/attendance/regularizations"),
  });

  // Stage 5C.1D D-2: Direct deep-link from Missed Checkout notification into prefilled RegularizeSheet
  const paramRegDate = typeof params.regularize_date === "string" ? params.regularize_date : "";
  const paramAttId = typeof params.attendance_id === "string" ? params.attendance_id : "";
  const linkKey = paramRegDate && /^\d{4}-\d{2}-\d{2}$/.test(paramRegDate) ? `${paramRegDate}:${paramAttId}` : "";

  useEffect(() => {
    if (!linkKey || handledDeepLinkRef.current === linkKey) return;
    const targetMonth = paramRegDate.slice(0, 7);
    if (month !== targetMonth) {
      const id = setTimeout(() => setMonth(targetMonth), 0);
      return () => clearTimeout(id);
    }
    if (q.isLoading || !q.data) return;

    handledDeepLinkRef.current = linkKey;
    const logs: any[] = q.data?.logs ?? [];
    const matched =
      (paramAttId ? logs.find((l: any) => l.id === paramAttId) : null) ??
      logs.find((l: any) => l.date === paramRegDate) ??
      null;

    if (matched && matched.punch_out && !matched.missed_checkout) {
      toast(`Attendance for ${fmtDay(paramRegDate)} is already resolved.`);
      router.setParams({ regularize_date: undefined, attendance_id: undefined });
      return;
    }

    const id = setTimeout(() => {
      setRegRecordOverride(matched);
      setRegKind("missed_check_out");
      setRegDate(paramRegDate);
      router.setParams({ regularize_date: undefined, attendance_id: undefined });
    }, 0);
    return () => clearTimeout(id);
  }, [linkKey, paramRegDate, paramAttId, month, q.isLoading, q.data, router, toast]);

  const statusByDate: Record<string, string> = {};
  const holidayByDate: Record<string, string> = {};
  q.data?.days.forEach((d: any) => {
    statusByDate[d.date] = d.status;
    if (d.holiday) holidayByDate[d.date] = d.holiday;
  });
  const logByDate: Record<string, any> = {};
  (q.data?.logs ?? []).forEach((l: any) => {
    logByDate[l.date] = l;
  });
  const holidays = (q.data?.days ?? []).filter((d: any) => d.holiday);
  const activeSelectedDate =
    selectedDay && selectedDay.startsWith(month)
      ? selectedDay
      : month === todayIso.slice(0, 7)
        ? todayIso
        : `${month}-01`;
  const selLog = logByDate[activeSelectedDate] ?? null;
  const selStatusRaw = statusByDate[activeSelectedDate] ?? selLog?.status ?? null;
  const selIsFuture = activeSelectedDate > todayIso;
  const selEffectiveStatus = selIsFuture && selStatusRaw === "absent" ? null : selStatusRaw;
  const selStatusColor =
    selEffectiveStatus && STATUS_COLORS[selEffectiveStatus]
      ? STATUS_COLORS[selEffectiveStatus]
      : colors.muted;
  const regLog = regRecordOverride ?? (regDate ? logByDate[regDate] : null);
  const regShiftSnap = regLog?.shift_snapshot ?? dash.data?.shift;
  const regShiftLabel = regShiftSnap
    ? `${regShiftSnap.name || "Assigned Shift"} (${regShiftSnap.shift_start || regShiftSnap.start_time || "09:30"} – ${regShiftSnap.shift_end || regShiftSnap.end_time || "18:30"})`
    : undefined;

  const dayStyle = (d: string) => {
    const s = statusByDate[d];
    if (!s || s === "none") return undefined;
    // Never mark future dates as absent
    if (d > todayIso && s === "absent") return undefined;
    const dot = STATUS_COLORS[s] ?? (colors as any)[s] ?? colors.muted;
    return { dot };
  };

  const detailTsSize = width <= 350 ? 24 : width <= 380 ? 27 : 30;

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
          maxWidth: 880,
          width: "100%",
          alignSelf: "center",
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
        <Card style={{ gap: spacing.md, backgroundColor: "#FFFFFF", borderRadius: 20 }} testID="attendance-calendar-card">
          <MonthNav
            month={month}
            serif
            onChange={(nextM) => {
              setMonth(nextM);
              setSelectedDay(nextM === todayIso.slice(0, 7) ? todayIso : `${nextM}-01`);
            }}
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
              serif
              selected={activeSelectedDate}
              testID="attendance-calendar"
              dayStyle={dayStyle}
              onSelect={(d) => {
                setSelectedDay(d);
              }}
            />
          )}
          <View style={styles.legend}>
            {LEGEND.map((l) => (
              <View key={l.key} style={styles.legendItem}>
                <View
                  style={[
                    styles.legendDot,
                    { backgroundColor: STATUS_COLORS[l.key] ?? colors.surfaceTertiary },
                  ]}
                />
                <Text style={{ fontFamily: serifFont, fontSize: 13, color: colors.muted }}>
                  {l.label}
                </Text>
              </View>
            ))}
          </View>
        </Card>

        {/* Selected Date Attendance Details — Light Aqua Rounded Card (ONLY place Time worked is shown) */}
        <View
          testID="selected-date-attendance-card"
          style={{
            backgroundColor: colors.attendancePanel,
            borderColor: "#C7ECE5",
            borderWidth: 1,
            borderRadius: 20,
            padding: spacing.lg,
            gap: spacing.md,
          }}
        >
          <View style={{ flexDirection: "row", alignItems: "center", justifyContent: "space-between", gap: spacing.sm }}>
            <Text style={{ fontFamily: serifFont, fontSize: 19, fontWeight: "700", color: colors.onSurface, flex: 1 }}>
              {dayjs(activeSelectedDate).format("dddd, D MMMM")}
            </Text>
            <Text style={{ fontFamily: serifFont, fontSize: 16, fontWeight: "700", color: selStatusColor }} testID="selected-date-status">
              {selLog?.attendance_classification === "holiday_work"
                ? `Holiday Work${selLog?.holiday_name ? ` · ${selLog.holiday_name}` : holidayByDate[activeSelectedDate] ? ` · ${holidayByDate[activeSelectedDate]}` : ""}`
                : selLog?.attendance_classification === "weekly_off_work"
                  ? "Weekly Off Work"
                  : holidayByDate[activeSelectedDate]
                    ? `Holiday · ${holidayByDate[activeSelectedDate]}`
                    : formatStatusLabel(selEffectiveStatus, selIsFuture)}
            </Text>
          </View>

          <View style={{ flexDirection: "row", alignItems: "center" }}>
            <View style={{ flex: 1, alignItems: "center", gap: 4 }}>
              <Text style={{ fontFamily: serifFont, fontSize: 16, color: colors.onSurface }}>Punch In</Text>
              <Text
                numberOfLines={1}
                adjustsFontSizeToFit
                style={{ fontFamily: serifFont, fontSize: detailTsSize, fontWeight: "700", color: colors.onSurface, fontVariant: ["tabular-nums"] }}
                testID="selected-date-punch-in"
              >
                {selLog?.punch_in ? fmtTime(selLog.punch_in) : "—"}
              </Text>
            </View>
            <View style={{ width: 1, height: 50, backgroundColor: "#B8E4DC" }} />
            <View style={{ flex: 1, alignItems: "center", gap: 4 }}>
              <Text style={{ fontFamily: serifFont, fontSize: 16, color: colors.onSurface }}>Punch Out</Text>
              <Text
                numberOfLines={1}
                adjustsFontSizeToFit
                style={{ fontFamily: serifFont, fontSize: detailTsSize, fontWeight: "700", color: colors.onSurface, fontVariant: ["tabular-nums"] }}
                testID="selected-date-punch-out"
              >
                {selLog?.punch_out ? fmtTime(selLog.punch_out) : "—"}
              </Text>
            </View>
          </View>

          <View style={{ height: 1, backgroundColor: "#B8E4DC" }} />

          <View style={{ flexDirection: "row", alignItems: "center", justifyContent: "space-between" }}>
            <Text style={{ fontFamily: serifFont, fontSize: 16, color: colors.onSurface }}>Time worked</Text>
            <Text style={{ fontFamily: serifFont, fontSize: 18, fontWeight: "700", color: colors.onSurface }} testID="selected-date-time-worked">
              {formatWorkedDuration(selLog)}
            </Text>
          </View>
          {Number(selLog?.overtime_hours || 0) > 0 && (
            <View
              testID="selected-date-overtime"
              style={{ gap: 4, paddingTop: 4, borderTopWidth: 1, borderTopColor: "#C7ECE5" }}
            >
              <View style={{ flexDirection: "row", alignItems: "center", justifyContent: "space-between" }}>
                <Text style={{ fontFamily: serifFont, fontSize: 15, fontWeight: "700", color: colors.onSurface }}>
                  Overtime (Recorded)
                </Text>
                <Text style={{ fontFamily: serifFont, fontSize: 17, fontWeight: "700", color: "#047857" }}>
                  {selLog.overtime_hours} hrs
                </Text>
              </View>
              <View style={{ flexDirection: "row", alignItems: "center", justifyContent: "space-between", flexWrap: "wrap", gap: 6 }}>
                <Text style={{ fontFamily: serifFont, fontSize: 12, color: colors.muted }} testID="selected-date-overtime-status">
                  Status: {formatStatusLabel(selLog.overtime_approval_status || "pending")}
                </Text>
                <Text style={{ fontFamily: serifFont, fontSize: 12, color: colors.onSurface }}>
                  Approved: {selLog.overtime_approved_hours ?? 0}h · Payable: {selLog.overtime_payable_hours ?? 0}h
                </Text>
              </View>
              {selLog.overtime_approval_status === "rejected" && !!selLog.overtime_remarks && (
                <Text style={{ fontFamily: serifFont, fontSize: 12, color: "#DC2626" }} testID="selected-date-overtime-rejection">
                  Rejection reason: {selLog.overtime_remarks}
                </Text>
              )}
              {(!selLog.overtime_approval_status || selLog.overtime_approval_status === "pending" || selLog.overtime_approval_status === "track_only") && (
                <Text style={{ fontFamily: serifFont, fontSize: 11, color: colors.muted }}>
                  Recorded overtime is not guaranteed payment until approved under institutional policy.
                </Text>
              )}
            </View>
          )}
        </View>

        <Card style={{ gap: spacing.sm }}>
          {q.data?.stats && (
            <View style={{ gap: spacing.sm, marginTop: spacing.xs }}>
              <View style={{ flexDirection: "row", flexWrap: "wrap", gap: spacing.xs }}>
                {[
                  ["Working", `${q.data.stats.total_working_days}d`],
                  ["Present", `${q.data.stats.present_days}d`],
                  ["Absent", `${q.data.stats.absent_days}d`],
                  ["Leaves", `${q.data.stats.leave_days}d`],
                  ["Late", `${q.data.stats.late_arrivals}`],
                  ["Early Out", `${q.data.stats.early_departures}`],
                  ["Overtime", `${q.data.stats.overtime_hours}h`],
                  ["Total Hrs", `${q.data.stats.total_working_hours}h`],
                  ["Attendance", `${q.data.stats.attendance_percentage}%`],
                ].map(([label, val]) => (
                  <View
                    key={label}
                    style={{
                      backgroundColor: colors.surfaceSecondary,
                      paddingHorizontal: 10,
                      paddingVertical: 6,
                      borderRadius: radius.sm,
                      minWidth: 92,
                      flex: 1,
                    }}
                  >
                    <T variant="caption" color="muted">{label}</T>
                    <T variant="bodyMedium">{val}</T>
                  </View>
                ))}
              </View>
              <Button
                title="Download Monthly Report (CSV)"
                small
                variant="secondary"
                icon="download-outline"
                onPress={async () => {
                  const url = await buildAuthorizedUrl(`${API_BASE}/attendance/report?month=${month}`, "attendance_report");
                  if (url) Linking.openURL(url);
                }}
                testID="download-attendance-report"
              />
            </View>
          )}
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
            setRegDate(
              activeSelectedDate <= todayIso
                ? activeSelectedDate
                : dayjs().subtract(1, "day").format("YYYY-MM-DD"),
            )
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
              <T variant="h3">Recent punches</T>
              {q.data.logs.map((l: any) => (
                <Card
                  key={l.id ?? l.date}
                  style={styles.log}
                  testID={`attendance-log-${l.date}`}
                >
                  <View
                    style={{
                      width: 48,
                      height: 48,
                      borderRadius: radius.md,
                      backgroundColor: colors.attendancePanel,
                      alignItems: "center",
                      justifyContent: "center",
                    }}
                  >
                    <T variant="h3" color="onSurface" style={{ lineHeight: 18 }}>
                      {dayjs(l.date).format("DD")}
                    </T>
                    <T variant="caption" color="onSurface" style={{ fontSize: 11, lineHeight: 13 }}>
                      {dayjs(l.date).format("MMM")}
                    </T>
                  </View>
                  <View style={{ flex: 1, flexDirection: "row", alignItems: "center", gap: spacing.md }}>
                    <View style={{ flex: 1 }}>
                      <T variant="caption" color="muted">In</T>
                      <T variant="bodyMedium" color="onSurface">{fmtTime(l.punch_in)}</T>
                    </View>
                    <View style={{ width: 1, height: 28, backgroundColor: colors.divider }} />
                    <View style={{ flex: 1 }}>
                      <T variant="caption" color="muted">Out</T>
                      <T variant="bodyMedium" color={l.missed_checkout && !l.punch_out ? "warning" : "onSurface"}>
                        {l.punch_out ? fmtTime(l.punch_out) : l.missed_checkout ? "Missed Checkout" : "On shift"}
                      </T>
                    </View>
                  </View>
                  <View style={{ alignItems: "flex-end", gap: 2 }}>
                    <Ionicons
                      name={
                        l.status === "absent"
                          ? "close-circle-outline"
                          : l.missed_checkout && !l.punch_out
                            ? "alert-circle-outline"
                            : "checkmark"
                      }
                      size={20}
                      color={
                        l.status === "absent"
                          ? colors.error
                          : l.missed_checkout && !l.punch_out
                            ? colors.warning
                            : colors.success
                      }
                    />
                    <T variant="caption" color={l.missed_checkout && !l.punch_out ? "warning" : "muted"} style={{ fontSize: 10 }}>
                      {l.missed_checkout && !l.punch_out ? "Needs review" : fmtHours(l.hours)}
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
        initialKind={regKind ?? (regLog?.missed_checkout && !regLog?.punch_out ? "missed_check_out" : "missed_check_in")}
        initialIn={regLog?.punch_in ? dayjs(regLog.punch_in).format("HH:mm") : undefined}
        initialOut={regLog?.punch_out ? dayjs(regLog.punch_out).format("HH:mm") : undefined}
        recordedCheckInLabel={regLog?.punch_in ? fmtTime(regLog.punch_in) : undefined}
        assignedShiftLabel={regLog?.missed_checkout || regKind === "missed_check_out" ? regShiftLabel : undefined}
        scheduledShiftEnd={regShiftSnap?.shift_end || regShiftSnap?.end_time || undefined}
        isOvernightShift={Boolean(regShiftSnap?.is_overnight)}
        onClose={() => {
          setRegDate(null);
          setRegKind(undefined);
          setRegRecordOverride(null);
        }}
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
