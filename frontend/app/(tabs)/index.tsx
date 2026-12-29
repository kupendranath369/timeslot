import { Ionicons } from "@react-native-vector-icons/ionicons";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import dayjs from "dayjs";
import { router } from "expo-router";
import { useEffect, useState } from "react";
import { Modal, Pressable, RefreshControl, ScrollView, StyleSheet, Text, useWindowDimensions, View } from "react-native";
import Animated, { FadeInDown } from "react-native-reanimated";
import { useSafeAreaInsets } from "react-native-safe-area-context";

import { api } from "@/src/api";
import { Role, useAuth } from "@/src/auth";
import { AuthenticatedHeader } from "@/src/components/OrgBrandingHeader";
import { NotificationBell } from "@/src/components/NotificationsSheet";
import { PunchCard } from "@/src/components/PunchCard";
import { RegularizeSheet } from "@/src/components/RegularizeSheet";
import { Avatar, Button, Card, ErrorCard, Field, Skeleton, StatusBadge, T } from "@/src/components/ui";
import { fmtShort, greeting, roleLabel } from "@/src/format";
import { useDashboard } from "@/src/hooks";
import { POLL_INTERVAL, QUERY_STALE } from "@/src/query-client";
import { formatTime12h } from "@/src/utils/short-leave";
import { usesNativeTabs } from "@/src/navigation";
import { font, radius, serifFont, spacing, useBreakpoint, useTheme } from "@/src/theme";
import { useToast } from "@/src/toast";

export default function Home() {
  const { user, switchRole } = useAuth();
  const { colors } = useTheme();
  const { isDesktop } = useBreakpoint();
  const { width } = useWindowDimensions();
  const qaLabelSize = width <= 360 ? 12 : width <= 400 ? 13 : 14;
  const insets = useSafeAreaInsets();
  const toast = useToast();
  const qc = useQueryClient();
  const bottomChrome = usesNativeTabs ? insets.bottom : 0;
  const q = useDashboard();
  const isHodOrPrincipal = user?.role === "hod" || user?.role === "principal";
  const pendingLeavesQ = useQuery({
    queryKey: ["workflow-pending-leaves", user?.id ?? null, user?.org_id ?? null, user?.role],
    queryFn: () => api<any[]>("/workflow/leaves/pending"),
    enabled: isHodOrPrincipal,
    staleTime: QUERY_STALE.NOTIFICATIONS,
    refetchInterval: POLL_INTERVAL.PENDING_LEAVES,
    refetchIntervalInBackground: false,
    refetchOnWindowFocus: true,
  });
  const [popupForceOpen, setPopupForceOpen] = useState(false);
  const [dismissedIds, setDismissedIds] = useState<string[]>([]);
  const [decisionRemarks, setDecisionRemarks] = useState("");
  const pendingLeaves = pendingLeavesQ.data ?? [];
  const activeLeavePopup = pendingLeaves.find((lv: any) => !dismissedIds.includes(lv.id)) ?? pendingLeaves[0] ?? null;
  const hasUndismissed = pendingLeaves.some((lv: any) => !dismissedIds.includes(lv.id));
  const showLeavePopup = isHodOrPrincipal && !!activeLeavePopup && (popupForceOpen || hasUndismissed);

  const decideLeave = useMutation({
    mutationFn: ({ id, action }: { id: string; action: "approve" | "reject" }) =>
      api<any>(`/workflow/leaves/${id}/decide`, {
        method: "POST",
        body: { action, remarks: decisionRemarks.trim() },
      }),
    onSuccess: (res, vars) => {
      setDecisionRemarks("");
      qc.invalidateQueries({ queryKey: ["workflow-pending-leaves"] });
      qc.invalidateQueries({ queryKey: ["dashboard"] });
      if (vars.action === "approve") {
        toast(
          user?.role === "hod" && res?.status === "pending_principal"
            ? "Leave approved & forwarded to Principal"
            : "Leave approved",
        );
      } else {
        toast("Leave request cancelled / rejected");
      }
    },
    onError: (e: any) => toast(e.message ?? "Could not process leave decision", "error"),
  });
  const monthKey = dayjs().format("YYYY-MM");
  const [regOpen, setRegOpen] = useState(false);
  const [regDate, setRegDate] = useState<string | undefined>(undefined);
  const [shiftModalOpen, setShiftModalOpen] = useState(false);
  const monthQ = useQuery({
    queryKey: ["attendance", monthKey, user?.id ?? null, user?.org_id ?? null],
    queryFn: () => api<any>(`/attendance/month?month=${monthKey}`),
    enabled: !!user,
    staleTime: QUERY_STALE.ATTENDANCE,
  });
  const schedQ = useQuery({
    queryKey: ["my-weekly-shift", user?.id ?? null, user?.org_id ?? null],
    queryFn: () => api<any>("/rosters/schedule?period=weekly"),
    enabled: !!user && shiftModalOpen,
    staleTime: QUERY_STALE.STATIC_POLICY,
  });
  const [clock, setClock] = useState(() => dayjs());

  // Schedule a single midnight rollover timer instead of a 30s full-screen re-render interval
  useEffect(() => {
    const now = dayjs();
    const msUntilMidnight = Math.max(1000, now.add(1, "day").startOf("day").diff(now) + 1000);
    const t = setTimeout(() => setClock(dayjs()), msUntilMidnight);
    return () => clearTimeout(t);
  }, [clock]);

  const d = q.data;
  const todayIso = dayjs().format("YYYY-MM-DD");
  const missedCheckout = (monthQ.data?.logs ?? []).find(
    (l: any) => l.date < todayIso && l.punch_in && !l.punch_out,
  );
  const monthLogs: any[] = monthQ.data?.logs ?? [];
  const monthPresent = monthQ.data?.counts?.present ?? monthQ.data?.summary?.present ?? monthLogs.filter((l: any) => ["present", "late", "wfh", "half_day"].includes(String(l.status ?? "").toLowerCase())).length;
  const monthLeave = monthQ.data?.counts?.leave ?? monthQ.data?.summary?.leave ?? monthLogs.filter((l: any) => String(l.status ?? "").toLowerCase().includes("leave")).length;
  const monthAbsent = monthQ.data?.counts?.absent ?? monthQ.data?.summary?.absent ?? monthLogs.filter((l: any) => String(l.status ?? "").toLowerCase() === "absent").length;

  const QUICK_ROW_1: { label: string; icon: string; onPress: () => void }[] = [
    { label: "Leave", icon: "calendar-outline", onPress: () => router.push("/(tabs)/leaves") },
    { label: "Payslips", icon: "document-text-outline", onPress: () => router.push("/(tabs)/pay") },
    { label: "Shifts", icon: "time-outline", onPress: () => setShiftModalOpen(true) },
    { label: "Holidays", icon: "sunny-outline", onPress: () => router.push("/(tabs)/events") },
  ];
  const QUICK_ROW_2: { label: string; icon: string; onPress: () => void }[] = [
    { label: "Regularise", icon: "create-outline", onPress: () => { setRegDate(undefined); setRegOpen(true); } },
    { label: "Performance", icon: "trending-up-outline", onPress: () => router.push("/(tabs)/performance") },
    { label: "Workplace", icon: "briefcase-outline", onPress: () => router.push("/workplace") },
    { label: "Profile", icon: "person-outline", onPress: () => router.push("/profile?tab=personal" as any) },
  ];

  const isHrAdmin = user?.role === "hr_admin" || user?.role === "org_admin";

  return (
    <View style={{ flex: 1, backgroundColor: colors.surface }} testID="home-screen">
      {/* Redesigned White Authenticated Header: 32x32 Clock-In symbol left, Org Logo centered, Bell + 36x36 Avatar right */}
      <AuthenticatedHeader
        maxWidth={isDesktop ? 920 : 620}
        right={
          <View style={styles.headerActions}>
            <NotificationBell />
            <Pressable
              onPress={() => router.push("/profile")}
              testID="header-profile-button"
              style={styles.profileCircleBtn}
            >
              <Avatar
                name={d?.user?.name ?? user?.name}
                email={d?.user?.email ?? user?.email}
                photoUrl={user?.profile_photo_url ?? d?.user?.profile_photo_url}
                size={36}
              />
            </Pressable>
          </View>
        }
      />

      {/* Multi-Role Switcher Bar (only shown if user has multiple backend-authorized roles) */}
      {(user?.roles?.length ?? 0) > 1 && (
        <View style={{ flexDirection: "row", flexWrap: "wrap", gap: 6, paddingHorizontal: spacing.lg, paddingBottom: spacing.xs, maxWidth: isDesktop ? 920 : 620, width: "100%", alignSelf: "center" }}>
          {(user?.roles ?? []).map((r: Role) => {
            const active = user?.role === r;
            return (
              <Pressable
                key={r}
                onPress={async () => {
                  if (active) return;
                  try {
                    await switchRole(r);
                    toast(`Switched to ${roleLabel[r] ?? r}`);
                  } catch (e: any) {
                    toast(e.message ?? "Cannot switch role", "error");
                  }
                }}
                style={{
                  paddingHorizontal: 12,
                  paddingVertical: 6,
                  borderRadius: radius.pill,
                  backgroundColor: active ? colors.brandPrimary : colors.infoPanel,
                }}
              >
                <T variant="caption" color={active ? colors.onBrandPrimary : "onSurface"} style={{ fontFamily: font.semibold }}>
                  {roleLabel[r] ?? r}
                </T>
              </Pressable>
            );
          })}
        </View>
      )}

      <ScrollView
        contentContainerStyle={{
          paddingHorizontal: spacing.lg,
          paddingTop: spacing.xs,
          gap: spacing.lg,
          paddingBottom: bottomChrome + spacing.xl,
          maxWidth: isDesktop ? 920 : 620,
          width: "100%",
          alignSelf: "center",
        }}
        refreshControl={
          <RefreshControl
            refreshing={q.isRefetching}
            onRefresh={() => {
              q.refetch();
              monthQ.refetch();
            }}
            tintColor={colors.brandPrimary}
          />
        }
      >
        {/* Greeting + Current Date (Times New Roman) */}
        <View style={{ gap: 4, paddingTop: 2 }}>
          <Text
            numberOfLines={1}
            testID="screen-title"
            style={[styles.serifGreeting, { color: colors.onSurface }]}
          >
            {greeting()},{" "}
            {(d?.user?.name ?? user?.name)
              ? (d?.user?.name ?? user?.name)!.split(" ")[0]
              : "Welcome"}
          </Text>
          <Text style={[styles.serifDate, { color: colors.muted }]}>
            {clock.format("dddd, D MMMM YYYY")}
          </Text>
        </View>

        {/* Role Management Portal Quick Entry (HR Admin / HOD / Principal) */}
        {(isHrAdmin || isHodOrPrincipal) && (
          <View style={{ flexDirection: "row", gap: spacing.sm, flexWrap: "wrap" }}>
            {isHrAdmin && (
              <Button
                small
                variant="secondary"
                icon="business-outline"
                title="HR Admin Dashboard"
                onPress={() => router.push("/org-admin")}
              />
            )}
            {isHodOrPrincipal && (
              <Button
                small
                variant="secondary"
                icon="people-outline"
                title={user?.role === "principal" ? "Principal Dashboard" : "Department Dashboard"}
                onPress={() => router.push("/(tabs)/department")}
              />
            )}
          </View>
        )}

        {q.isLoading ? (
          <View style={{ gap: spacing.md }} testID="home-skeleton">
            <Skeleton h={82} r={radius.lg} />
            <Skeleton h={80} r={radius.lg} />
            <Skeleton h={220} r={radius.lg} />
          </View>
        ) : q.isError ? (
          <ErrorCard message="Unable to load dashboard" onRetry={q.refetch} testID="home-error" />
        ) : (
          <>
            {isHodOrPrincipal && pendingLeaves.length > 0 && (
              <Card
                style={{ gap: spacing.sm, borderWidth: 1.5, borderColor: colors.brandPrimary, backgroundColor: colors.brandTertiary }}
                testID="pending-leave-banner"
              >
                <View style={{ flexDirection: "row", alignItems: "center", justifyContent: "space-between", gap: spacing.sm }}>
                  <View style={{ flex: 1 }}>
                    <T variant="bodyMedium" color="brandPrimary">
                      {pendingLeaves.length} Pending Leave Request{pendingLeaves.length > 1 ? "s" : ""} for{" "}
                      {user?.role === "principal" ? "Principal" : "HOD"} Approval
                    </T>
                    <T variant="caption" color="muted">
                      {pendingLeaves[0]?.employee?.name ?? "Employee"} · {pendingLeaves[0]?.leave_type} ({pendingLeaves[0]?.from_date}
                      {pendingLeaves[0]?.to_date && pendingLeaves[0]?.to_date !== pendingLeaves[0]?.from_date ? ` → ${pendingLeaves[0]?.to_date}` : ""})
                    </T>
                  </View>
                  <Button
                    small
                    title="Review"
                    icon="checkmark-circle-outline"
                    onPress={() => setPopupForceOpen(true)}
                  />
                </View>
              </Card>
            )}

            {missedCheckout && (
              <Card
                style={{ flexDirection: "row", alignItems: "center", gap: spacing.sm, backgroundColor: colors.warningSoft }}
                onPress={() => {
                  setRegDate(missedCheckout.date);
                  setRegOpen(true);
                }}
                testID="home-missed-checkout-nudge"
              >
                <Ionicons name="alert-circle" size={20} color={colors.warning} />
                <View style={{ flex: 1 }}>
                  <T variant="bodyMedium">Missed check-out on {fmtShort(missedCheckout.date)}</T>
                  <T variant="caption" color="muted">Tap to submit a quick correction</T>
                </View>
                <Ionicons name="chevron-forward" size={16} color={colors.muted} />
              </Card>
            )}

            {/* Status Banner + Big Check In / Check Out Buttons (hidden in hardware-only / mobile-disabled mode) */}
            <Animated.View entering={FadeInDown.duration(300)}>
              {(d.attendance_config?.hardware_only || (d.attendance_config?.mobile_gps === false && d.attendance_config?.hybrid === false)) ? (
                <Card style={{ gap: spacing.sm, borderWidth: 1, borderColor: colors.border }} testID="hardware-only-banner">
                  <View style={{ flexDirection: "row", alignItems: "center", gap: spacing.sm }}>
                    <Ionicons name="hardware-chip-outline" size={22} color={colors.brandPrimary} />
                    <View style={{ flex: 1 }}>
                      <T variant="h3">
                        {d.attendance_config?.hardware_only ? "Hardware Biometric Attendance Active" : "Mobile Attendance Disabled"}
                      </T>
                      <T variant="caption" color="muted">
                        Please use your authorised workplace biometric terminal. Attendance syncs automatically below.
                      </T>
                    </View>
                  </View>
                  <View style={{ flexDirection: "row", justifyContent: "space-between", paddingTop: spacing.xs }}>
                    <View>
                      <T variant="caption" color="muted">Today&apos;s Status</T>
                      <T variant="bodyMedium">{d.today?.status ? String(d.today.status).toUpperCase() : "Not Punched Yet"}</T>
                    </View>
                    <View>
                      <T variant="caption" color="muted">Shift</T>
                      <T variant="bodyMedium">{d.settings?.shift_start ?? "09:30"} – {d.settings?.shift_end ?? "18:30"}</T>
                    </View>
                    <View>
                      <T variant="caption" color="muted">Hours</T>
                      <T variant="bodyMedium">{d.today?.hours ?? 0}h</T>
                    </View>
                  </View>
                  <Button
                    small
                    variant="secondary"
                    icon="calendar-outline"
                    title="View Attendance History"
                    onPress={() => router.push("/(tabs)/attendance")}
                  />
                </Card>
              ) : (
                <PunchCard
                  key={d.today?.id ?? "none"}
                  today={d.today}
                  office={d.office}
                  settings={d.settings}
                  organisation={d.organisation}
                  employeeName={d.user?.name}
                  userId={d.user?.id}
                />
              )}
            </Animated.View>

            {/* Quick Actions — Clean White 4x2 Grid with Thin Internal Dividers (No Heading, No Coloured Cards) */}
            <Animated.View entering={FadeInDown.delay(60).duration(220)} testID="home-quick-actions">
              <View style={styles.qaGridContainer}>
                <View style={styles.qaRow}>
                  {QUICK_ROW_1.map((t, idx) => (
                    <Pressable
                      key={t.label}
                      onPress={t.onPress}
                      accessibilityRole="button"
                      testID={`qa-${t.label.toLowerCase().replace(/\s+/g, "-")}`}
                      style={({ pressed }) => [
                        styles.qaCell,
                        idx < QUICK_ROW_1.length - 1 && styles.qaCellBorderRight,
                        { backgroundColor: pressed ? "#F8FAFC" : "#FFFFFF" },
                      ]}
                    >
                      <Ionicons name={t.icon as any} size={28} color="#2563EB" />
                      <Text
                        style={[styles.qaLabel, { fontSize: qaLabelSize }]}
                        numberOfLines={1}
                        adjustsFontSizeToFit
                      >
                        {t.label}
                      </Text>
                    </Pressable>
                  ))}
                </View>
                <View style={styles.qaRowDivider} />
                <View style={styles.qaRow}>
                  {QUICK_ROW_2.map((t, idx) => (
                    <Pressable
                      key={t.label}
                      onPress={t.onPress}
                      accessibilityRole="button"
                      testID={`qa-${t.label.toLowerCase().replace(/\s+/g, "-")}`}
                      style={({ pressed }) => [
                        styles.qaCell,
                        idx < QUICK_ROW_2.length - 1 && styles.qaCellBorderRight,
                        { backgroundColor: pressed ? "#F8FAFC" : "#FFFFFF" },
                      ]}
                    >
                      <Ionicons name={t.icon as any} size={28} color="#2563EB" />
                      <Text
                        style={[styles.qaLabel, { fontSize: qaLabelSize }]}
                        numberOfLines={1}
                        adjustsFontSizeToFit
                      >
                        {t.label}
                      </Text>
                    </Pressable>
                  ))}
                </View>
              </View>
            </Animated.View>

            {/* Monthly Attendance Summary — Clean White Card with Right Navigation Arrow */}
            <Animated.View entering={FadeInDown.delay(90).duration(220)} testID="home-monthly-summary">
              <Pressable onPress={() => router.push("/(tabs)/attendance")} testID="monthly-attendance-card">
                <View style={[styles.monthlyCard, { backgroundColor: "#FFFFFF", borderColor: "#E2E8F0" }]}>
                  <View style={styles.monthlyHeader}>
                    <Text style={[styles.serifSectionTitle, { color: "#0F172A" }]}>
                      {clock.format("MMMM")} Attendance
                    </Text>
                    <Ionicons name="chevron-forward" size={20} color="#64748B" />
                  </View>
                  <View style={styles.monthlyRow}>
                    <View style={styles.monthlyCol}>
                      <Text style={[styles.monthlyCount, { color: "#0F172A" }]}>{monthPresent}</Text>
                      <View style={styles.monthlyLabelRow}>
                        <View style={[styles.statusDot, { backgroundColor: "#059669" }]} />
                        <Text style={[styles.monthlyLabel, { color: "#64748B" }]}>Present</Text>
                      </View>
                    </View>
                    <View style={[styles.monthlyDivider, { backgroundColor: "#E2E8F0" }]} />
                    <View style={styles.monthlyCol}>
                      <Text style={[styles.monthlyCount, { color: "#0F172A" }]}>{monthLeave}</Text>
                      <View style={styles.monthlyLabelRow}>
                        <View style={[styles.statusDot, { backgroundColor: "#F59E0B" }]} />
                        <Text style={[styles.monthlyLabel, { color: "#64748B" }]}>Leave</Text>
                      </View>
                    </View>
                    <View style={[styles.monthlyDivider, { backgroundColor: "#E2E8F0" }]} />
                    <View style={styles.monthlyCol}>
                      <Text style={[styles.monthlyCount, { color: "#0F172A" }]}>{monthAbsent}</Text>
                      <View style={styles.monthlyLabelRow}>
                        <View style={[styles.statusDot, { backgroundColor: "#DC2626" }]} />
                        <Text style={[styles.monthlyLabel, { color: "#64748B" }]}>Absent</Text>
                      </View>
                    </View>
                  </View>
                </View>
              </Pressable>
            </Animated.View>

            {/* General Shift Assigned Schedule Modal */}
            <Modal visible={shiftModalOpen} transparent animationType="fade" onRequestClose={() => setShiftModalOpen(false)}>
              <View style={styles.modalBackdrop}>
                <Card
                  testID="general-shift-modal-card"
                  style={[styles.modalCard, { backgroundColor: "#FFFFFF", borderColor: colors.border, borderRadius: 20 }]}
                >
                  {(() => {
                    const shiftObj = d?.shift ?? schedQ.data?.shift ?? {};
                    const todaySched = (schedQ.data?.days ?? []).find((x: any) => x.date === todayIso) ?? (schedQ.data?.days ?? [])[0];
                    const shiftName = todaySched?.shift_name ?? shiftObj.name ?? "General Shift";
                    const startRaw = todaySched?.shift_start ?? shiftObj.start_time ?? d?.settings?.shift_start ?? "09:00";
                    const endRaw = todaySched?.shift_end ?? shiftObj.end_time ?? d?.settings?.shift_end ?? "17:00";
                    const grace = shiftObj.grace_minutes ?? d?.settings?.grace_minutes;
                    const weeklyOffs: string[] = Array.isArray(shiftObj.weekly_off) && shiftObj.weekly_off.length
                      ? shiftObj.weekly_off
                      : Array.isArray(d?.settings?.weekly_off) && d.settings.weekly_off.length
                        ? d.settings.weekly_off
                        : ["Sunday"];
                    const breakLabel =
                      shiftObj.break_start && shiftObj.break_end
                        ? `${formatTime12h(shiftObj.break_start)} – ${formatTime12h(shiftObj.break_end)}`
                        : typeof shiftObj.break_minutes === "number" && shiftObj.break_minutes > 0
                          ? `${shiftObj.break_minutes} minutes`
                          : null;
                    const upcomingDays: any[] = schedQ.data?.days ?? [];
                    return (
                      <>
                        <View style={{ flexDirection: "row", alignItems: "center", justifyContent: "space-between" }}>
                          <Text style={[styles.serifSectionTitle, { color: colors.onSurface }]}>
                            Assigned Shift
                          </Text>
                          <Pressable onPress={() => setShiftModalOpen(false)} hitSlop={8}>
                            <Ionicons name="close" size={22} color={colors.muted} />
                          </Pressable>
                        </View>

                        {/* Light Aqua Today's Shift Card */}
                        <View
                          testID="general-shift-today-card"
                          style={{
                            backgroundColor: "#DDF8F5",
                            borderColor: "#B8E4DC",
                            borderWidth: 1,
                            borderRadius: 16,
                            padding: spacing.md,
                            gap: 8,
                          }}
                        >
                          <View style={{ flexDirection: "row", alignItems: "center", justifyContent: "space-between" }}>
                            <Text style={{ fontFamily: serifFont, fontSize: 18, fontWeight: "700", color: colors.onSurface }}>
                              {shiftName}
                            </Text>
                            {shiftObj.is_overnight && (
                              <View style={{ backgroundColor: "#EDE9FE", paddingHorizontal: 8, paddingVertical: 2, borderRadius: 999 }}>
                                <Text style={{ fontFamily: serifFont, fontSize: 11, fontWeight: "700", color: "#6D28D9" }}>
                                  Overnight
                                </Text>
                              </View>
                            )}
                          </View>

                          <View style={{ flexDirection: "row", alignItems: "center", gap: 8 }}>
                            <Ionicons name="time-outline" size={18} color="#0F766E" />
                            <Text style={{ fontFamily: serifFont, fontSize: 17, fontWeight: "700", color: colors.brandPrimary }}>
                              {formatTime12h(startRaw)} – {formatTime12h(endRaw)}
                            </Text>
                          </View>

                          <View style={{ height: 1, backgroundColor: "#B8E4DC" }} />

                          <View style={{ gap: 4 }}>
                            <Text style={{ fontFamily: serifFont, fontSize: 14, color: colors.onSurface }}>
                              Weekly Off: {weeklyOffs.join(", ")}
                            </Text>
                            {typeof grace === "number" && (
                              <Text style={{ fontFamily: serifFont, fontSize: 14, color: colors.muted }}>
                                Grace Period: {grace} minutes
                              </Text>
                            )}
                            {!!breakLabel && (
                              <Text style={{ fontFamily: serifFont, fontSize: 14, color: colors.muted }}>
                                Break Timings: {breakLabel}
                              </Text>
                            )}
                          </View>
                        </View>

                        {/* Date-wise Upcoming Schedule */}
                        <View style={{ gap: 6 }}>
                          <Text style={{ fontFamily: serifFont, fontSize: 16, fontWeight: "700", color: colors.onSurface }}>
                            Upcoming Schedule
                          </Text>
                          {upcomingDays.length > 0 ? (
                            <View style={{ gap: 2 }}>
                              {upcomingDays.slice(0, 7).map((day: any) => (
                                <View
                                  key={day.date}
                                  style={{
                                    flexDirection: "row",
                                    justifyContent: "space-between",
                                    alignItems: "center",
                                    paddingVertical: 7,
                                    borderBottomWidth: StyleSheet.hairlineWidth,
                                    borderBottomColor: colors.divider,
                                  }}
                                >
                                  <View>
                                    <Text style={{ fontFamily: serifFont, fontSize: 14, fontWeight: "600", color: colors.onSurface }}>
                                      {dayjs(day.date).format("ddd, DD MMM")}
                                    </Text>
                                    {!!day.shift_name && day.shift_name !== shiftName && (
                                      <Text style={{ fontFamily: serifFont, fontSize: 12, color: colors.muted }}>
                                        {day.shift_name}
                                      </Text>
                                    )}
                                  </View>
                                  <Text style={{ fontFamily: serifFont, fontSize: 14, color: colors.brandPrimary, fontWeight: "700" }}>
                                    {day.is_weekly_off
                                      ? "Weekly Off"
                                      : `${formatTime12h(day.shift_start ?? startRaw)} – ${formatTime12h(day.shift_end ?? endRaw)}`}
                                  </Text>
                                </View>
                              ))}
                            </View>
                          ) : (
                            <Text style={{ fontFamily: serifFont, fontSize: 14, color: colors.muted }}>
                              Your standard shift schedule applies for all working days.
                            </Text>
                          )}
                        </View>

                        <Button title="Close" variant="secondary" onPress={() => setShiftModalOpen(false)} />
                      </>
                    );
                  })()}
                </Card>
              </View>
            </Modal>

            <RegularizeSheet
              visible={regOpen}
              initialDate={regDate}
              onClose={() => {
                setRegOpen(false);
                setRegDate(undefined);
              }}
            />

            {/* HOD & Principal Automatic Leave Approval Pop-Up Modal */}
            <Modal
              visible={showLeavePopup}
              transparent
              animationType="fade"
              onRequestClose={() => {
                if (activeLeavePopup?.id) setDismissedIds((prev) => [...prev, activeLeavePopup.id]);
                setPopupForceOpen(false);
              }}
            >
              <View style={styles.modalBackdrop} testID="leave-approval-popup">
                <Card style={[styles.modalCard, { backgroundColor: colors.surfaceSecondary, borderColor: colors.border }]}>
                  <View style={{ flexDirection: "row", alignItems: "center", justifyContent: "space-between" }}>
                    <T variant="h3">
                      {user?.role === "principal" ? "Principal Leave Approval" : "HOD Leave Approval"}
                    </T>
                    <Pressable
                      onPress={() => {
                        if (activeLeavePopup?.id) setDismissedIds((prev) => [...prev, activeLeavePopup.id]);
                        setPopupForceOpen(false);
                      }}
                      style={{ padding: 4 }}
                    >
                      <Ionicons name="close" size={22} color={colors.muted} />
                    </Pressable>
                  </View>

                  {activeLeavePopup && (
                    <View style={{ gap: spacing.sm }}>
                      <View style={{ flexDirection: "row", alignItems: "center", justifyContent: "space-between", gap: spacing.xs }}>
                        <View style={{ flex: 1 }}>
                          <T variant="bodyMedium">
                            {activeLeavePopup.employee?.name ?? "Employee"} ({activeLeavePopup.employee?.employee_code ?? ""})
                          </T>
                          <T variant="caption" color="muted">
                            {activeLeavePopup.employee?.department ?? activeLeavePopup.department ?? ""} ·{" "}
                            {activeLeavePopup.employee?.designation ?? ""}
                          </T>
                        </View>
                        <StatusBadge status={activeLeavePopup.status_label ?? activeLeavePopup.status ?? "pending"} />
                      </View>

                      <View style={{ padding: spacing.sm, borderRadius: radius.md, backgroundColor: colors.surfaceTertiary, gap: 4 }}>
                        <T variant="bodyMedium">
                          {String(activeLeavePopup.leave_type ?? "Leave").toUpperCase()} ·{" "}
                          {activeLeavePopup.short_leave
                            ? `Short Leave (${activeLeavePopup.start_time ?? ""}–${activeLeavePopup.end_time ?? ""})`
                            : `${activeLeavePopup.days ?? 1} day(s)`}
                        </T>
                        <T variant="caption" color="muted">
                          Date: {activeLeavePopup.from_date}
                          {activeLeavePopup.to_date && activeLeavePopup.to_date !== activeLeavePopup.from_date
                            ? ` to ${activeLeavePopup.to_date}`
                            : ""}
                        </T>
                        {!!activeLeavePopup.reason && (
                          <T variant="caption">Reason: {activeLeavePopup.reason}</T>
                        )}
                      </View>

                      <Field
                        label="Remarks (Optional)"
                        value={decisionRemarks}
                        onChangeText={setDecisionRemarks}
                        placeholder="Add approval or cancellation remarks..."
                      />

                      <View style={{ flexDirection: "row", gap: spacing.sm, marginTop: spacing.xs }}>
                        <View style={{ flex: 1 }}>
                          <Button
                            title={user?.role === "principal" ? "Approve" : "Approve & Forward"}
                            icon="checkmark-circle-outline"
                            loading={decideLeave.isPending}
                            onPress={() => decideLeave.mutate({ id: activeLeavePopup.id, action: "approve" })}
                          />
                        </View>
                        <View style={{ flex: 1 }}>
                          <Button
                            title="Cancel Leave"
                            variant="danger"
                            icon="close-circle-outline"
                            loading={decideLeave.isPending}
                            onPress={() => decideLeave.mutate({ id: activeLeavePopup.id, action: "reject" })}
                          />
                        </View>
                      </View>

                      {pendingLeaves.length > 1 && (
                        <T variant="caption" color="muted" style={{ textAlign: "center" }}>
                          +{pendingLeaves.length - 1} more pending leave request{pendingLeaves.length - 1 > 1 ? "s" : ""} in queue
                        </T>
                      )}
                    </View>
                  )}
                </Card>
              </View>
            </Modal>
          </>
        )}
      </ScrollView>
    </View>
  );
}

const styles = StyleSheet.create({
  headerWrap: {
    position: "relative",
    overflow: "hidden",
    paddingHorizontal: spacing.lg,
    paddingBottom: spacing.sm,
  },
  headerTopRow: {
    flexDirection: "row",
    alignItems: "center",
    justifyContent: "space-between",
    minHeight: 44,
    zIndex: 2,
  },
  headerActions: {
    flexDirection: "row",
    alignItems: "center",
    gap: 10,
  },
  profileCircleBtn: {
    width: 40,
    height: 40,
    borderRadius: 20,
    alignItems: "center",
    justifyContent: "center",
  },
  quickStrip: {
    flexDirection: "row",
    alignItems: "center",
    paddingVertical: spacing.sm,
    borderBottomWidth: 1,
  },
  quickItem: {
    flex: 1,
    alignItems: "center",
    justifyContent: "center",
    gap: 6,
    paddingVertical: 6,
  },
  moreRow: {
    flexDirection: "row",
    flexWrap: "wrap",
    gap: spacing.sm,
  },
  moreChip: {
    flexDirection: "row",
    alignItems: "center",
    gap: 6,
    paddingHorizontal: 12,
    paddingVertical: 8,
    borderRadius: radius.pill,
    borderWidth: 1,
  },
  dayRow: {
    flexDirection: "row",
    alignItems: "center",
    gap: spacing.md,
    paddingVertical: spacing.md,
    borderBottomWidth: 1,
  },
  dayDivider: {
    width: 1,
    height: 20,
  },
  modalBackdrop: {
    flex: 1,
    backgroundColor: "rgba(16, 35, 72, 0.45)",
    justifyContent: "center",
    alignItems: "center",
    padding: spacing.lg,
  },
  modalCard: {
    width: "100%",
    maxWidth: 440,
    borderWidth: 1,
    gap: spacing.md,
  },
  serifGreeting: {
    fontFamily: serifFont,
    fontSize: 25,
    fontWeight: "700",
    lineHeight: 30,
  },
  serifDate: {
    fontFamily: serifFont,
    fontSize: 15,
  },
  serifSectionTitle: {
    fontFamily: serifFont,
    fontSize: 21,
    fontWeight: "700",
  },
  qaGridContainer: {
    backgroundColor: "#FFFFFF",
    borderColor: "#E2E8F0",
    borderWidth: 1,
    borderRadius: 16,
    overflow: "hidden",
  },
  qaRow: {
    flexDirection: "row",
  },
  qaRowDivider: {
    height: StyleSheet.hairlineWidth,
    backgroundColor: "#E2E8F0",
  },
  qaCell: {
    flex: 1,
    minWidth: 0,
    minHeight: 86,
    alignItems: "center",
    justifyContent: "center",
    paddingVertical: 14,
    paddingHorizontal: 4,
    gap: 8,
  },
  qaCellBorderRight: {
    borderRightWidth: StyleSheet.hairlineWidth,
    borderRightColor: "#E2E8F0",
  },
  qaLabel: {
    fontFamily: serifFont,
    fontSize: 13,
    fontWeight: "700",
    color: "#0F172A",
    textAlign: "center",
  },
  monthlyCard: {
    borderRadius: 18,
    borderWidth: 1,
    padding: spacing.lg,
    gap: spacing.sm,
  },
  monthlyHeader: {
    flexDirection: "row",
    alignItems: "center",
    justifyContent: "space-between",
  },
  monthlyRow: {
    flexDirection: "row",
    alignItems: "center",
    paddingTop: 4,
  },
  monthlyCol: {
    flex: 1,
    alignItems: "center",
    gap: 4,
  },
  monthlyLabelRow: {
    flexDirection: "row",
    alignItems: "center",
    gap: 6,
  },
  statusDot: {
    width: 9,
    height: 9,
    borderRadius: 5,
  },
  monthlyLabel: {
    fontFamily: serifFont,
    fontSize: 15,
  },
  monthlyCount: {
    fontFamily: serifFont,
    fontSize: 26,
    fontWeight: "700",
  },
  monthlyDivider: {
    width: 1,
    height: 44,
  },
});
