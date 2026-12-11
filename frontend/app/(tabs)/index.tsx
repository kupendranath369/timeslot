import { Ionicons } from "@react-native-vector-icons/ionicons";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import dayjs from "dayjs";
import { router } from "expo-router";
import { useEffect, useState } from "react";
import { Image, Modal, Pressable, RefreshControl, ScrollView, StyleSheet, View } from "react-native";
import Animated, { FadeInDown } from "react-native-reanimated";
import { useSafeAreaInsets } from "react-native-safe-area-context";

import { api } from "@/src/api";
import { Role, useAuth } from "@/src/auth";
import { NotificationBell } from "@/src/components/NotificationsSheet";
import { PunchCard } from "@/src/components/PunchCard";
import { RegularizeSheet } from "@/src/components/RegularizeSheet";
import { Avatar, Button, Card, ErrorCard, Field, SectionTitle, Skeleton, StatusBadge, T } from "@/src/components/ui";
import { fmtShort, greeting, roleLabel } from "@/src/format";
import { useDashboard } from "@/src/hooks";
import { usesNativeTabs } from "@/src/navigation";
import { font, radius, spacing, useTheme } from "@/src/theme";
import { useToast } from "@/src/toast";

export default function Home() {
  const { user, switchRole } = useAuth();
  const { colors } = useTheme();
  const insets = useSafeAreaInsets();
  const toast = useToast();
  const qc = useQueryClient();
  const bottomChrome = usesNativeTabs ? insets.bottom : 0;
  const q = useDashboard();
  const isHodOrPrincipal = user?.role === "hod" || user?.role === "principal";
  const pendingLeavesQ = useQuery({
    queryKey: ["workflow-pending-leaves", user?.role],
    queryFn: () => api<any[]>("/workflow/leaves/pending"),
    enabled: isHodOrPrincipal,
    refetchInterval: 15000,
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
  const monthQ = useQuery({
    queryKey: ["attendance", monthKey],
    queryFn: () => api<any>(`/attendance/month?month=${monthKey}`),
  });
  const schedQ = useQuery({
    queryKey: ["my-weekly-shift"],
    queryFn: () => api<any>("/rosters/schedule?period=weekly"),
    enabled: !!user,
  });
  const [regOpen, setRegOpen] = useState(false);
  const [regDate, setRegDate] = useState<string | undefined>(undefined);
  const [clock, setClock] = useState(dayjs());

  useEffect(() => {
    const t = setInterval(() => setClock(dayjs()), 30000);
    return () => clearInterval(t);
  }, []);

  const d = q.data;
  const todayIso = dayjs().format("YYYY-MM-DD");
  const missedCheckout = (monthQ.data?.logs ?? []).find(
    (l: any) => l.date < todayIso && l.punch_in && !l.punch_out,
  );
  const LEAVE_ICON = require("../../assets/images/leave-icon.png");
  const TILES: { label: string; icon?: string; image?: any; color: string; onPress: () => void }[] = [
    { label: "Attendance", icon: "calendar-outline", color: "#1D8A56", onPress: () => router.push("/(tabs)/attendance") },
    { label: "Leave", image: LEAVE_ICON, color: "#1D8A56", onPress: () => router.push("/(tabs)/leaves") },
    { label: "On Duty", icon: "briefcase-outline", color: "#E88C43", onPress: () => router.push(d?.organisation?.education_mode ? "/academic" : "/(tabs)/attendance") },
    { label: "Performance", icon: "trending-up-outline", color: "#1D8A56", onPress: () => router.push("/(tabs)/performance") },
    { label: "Regularise", icon: "clipboard-outline", color: "#E88C43", onPress: () => { setRegDate(undefined); setRegOpen(true); } },
    { label: "Reports", icon: "bar-chart-outline", color: "#1D8A56", onPress: () => router.push("/(tabs)/attendance") },
    { label: "Payslip", icon: "wallet-outline", color: "#E88C43", onPress: () => router.push("/(tabs)/pay") },
    { label: "Workplace", icon: "briefcase-outline", color: "#1D8A56", onPress: () => router.push("/workplace") },
    ...(d?.organisation?.education_mode
      ? [{ label: "Academic", icon: "school-outline", color: "#2563EB", onPress: () => router.push("/academic") }]
      : [{ label: "More", icon: "grid-outline", color: "#1D8A56", onPress: () => router.push("/profile") }]),
  ];

  return (
    <View style={{ flex: 1, backgroundColor: colors.surface }} testID="home-screen">
      {/* Header Card Matching Attached Design */}
      <View
        style={[
          styles.headerWrap,
          { paddingTop: insets.top + spacing.sm },
        ]}
      >
        <View style={[styles.headerCard, { backgroundColor: colors.surfaceSecondary, borderColor: colors.border }]}>
          <View style={styles.headerTopRow}>
            <View style={styles.brandRow}>
              <Ionicons name="time-outline" size={26} color="#2563EB" />
              <T variant="h2" style={{ color: colors.onSurface, letterSpacing: -0.3 }}>
                Clock-In
              </T>
            </View>
            <View style={styles.headerActions}>
              <NotificationBell />
              <Pressable
                onPress={() => router.push("/profile")}
                testID="header-profile-button"
                style={styles.profileCircleBtn}
              >
                {user?.profile_photo_url || d?.user?.profile_photo_url ? (
                  <Avatar
                    name={d?.user?.name ?? user?.name}
                    email={d?.user?.email ?? user?.email}
                    photoUrl={user?.profile_photo_url ?? d?.user?.profile_photo_url}
                    size={40}
                  />
                ) : (
                  <Ionicons name="person-outline" size={20} color="#2563EB" />
                )}
              </Pressable>
            </View>
          </View>

          <View style={{ gap: 2, marginTop: spacing.xs }}>
            <T variant="caption" color="muted">
              {d?.organisation?.name ?? "Clock-In"}
            </T>
            <T variant="h2" numberOfLines={1} testID="screen-title" style={{ color: colors.onSurface }}>
              {greeting()},{" "}
              {(d?.user?.name ?? user?.name)
                ? (d?.user?.name ?? user?.name)!.split(" ").slice(0, 2).join(" ")
                : "Welcome"}
            </T>
            <T variant="caption" color="muted" numberOfLines={1}>
              {d?.user?.designation ?? user?.designation ?? "Employee"}
              {(d?.user?.department ?? user?.department) ? ` · ${d?.user?.department ?? user?.department}` : ""}
            </T>
          </View>
        </View>
      </View>

      {/* Multi-Role Switcher Bar (only shown if user has multiple backend-authorized roles) */}
      {(user?.roles?.length ?? 0) > 1 && (
        <View style={{ flexDirection: "row", flexWrap: "wrap", gap: 6, paddingHorizontal: spacing.lg, paddingBottom: spacing.xs }}>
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
                  paddingHorizontal: 10,
                  paddingVertical: 5,
                  borderRadius: radius.pill,
                  backgroundColor: active ? colors.brandPrimary : colors.surfaceTertiary,
                }}
              >
                <T variant="caption" color={active ? "#FFFFFF" : "onSurface"}>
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
          paddingTop: spacing.sm,
          gap: spacing.md,
          paddingBottom: bottomChrome + spacing.xl,
          maxWidth: 560,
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
        {/* Date Pill Bar */}
        <View style={[styles.datePill, { backgroundColor: colors.surfaceTertiary }]}>
          <Ionicons name="calendar-outline" size={16} color={colors.onSurface} />
          <T variant="bodyMedium">{clock.format("ddd, D MMM YYYY")}</T>
          <T variant="caption" color="muted" style={{ marginLeft: "auto" }}>
            {clock.format("h:mm A")}
          </T>
        </View>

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

            {/* Mockup Screen 2: 3x3 Clean White Tile Grid */}
            <Animated.View entering={FadeInDown.delay(60).duration(300)} style={styles.grid}>
              {TILES.map((t) => (
                <Pressable
                  key={t.label}
                  onPress={t.onPress}
                  style={({ pressed }) => [
                    styles.tile,
                    {
                      backgroundColor: colors.surfaceSecondary,
                      borderColor: colors.border,
                      opacity: pressed ? 0.82 : 1,
                    },
                  ]}
                >
                  {t.image ? (
                    <Image source={t.image} style={{ width: 28, height: 28 }} resizeMode="contain" />
                  ) : (
                    <Ionicons name={t.icon as any} size={24} color={t.color} />
                  )}
                  <T variant="caption" color="onSurface" style={{ fontFamily: font.semibold }}>
                    {t.label}
                  </T>
                </Pressable>
              ))}
            </Animated.View>

            {/* Weekly Shift Schedule */}
            {(schedQ.data?.days ?? []).length > 0 && (
              <Animated.View entering={FadeInDown.delay(90).duration(300)} style={{ gap: spacing.sm }} testID="weekly-shift-schedule">
                <SectionTitle title="My Weekly Shift Schedule" />
                <Card style={{ gap: spacing.xs, borderWidth: 1, borderColor: colors.border }}>
                  {(schedQ.data.days as any[]).map((day: any) => (
                    <View key={day.date} style={{ flexDirection: "row", justifyContent: "space-between", alignItems: "center", paddingVertical: 4, borderBottomWidth: StyleSheet.hairlineWidth, borderBottomColor: colors.divider }}>
                      <T variant="caption" color="muted">{dayjs(day.date).format("ddd, D MMM")}</T>
                      <T variant="bodyMedium">{day.shift_name ?? "General Shift"}</T>
                      <T variant="caption" color="brandPrimary">{day.shift_start ?? "09:30"} – {day.shift_end ?? "18:30"}</T>
                    </View>
                  ))}
                </Card>
              </Animated.View>
            )}

            {/* Announcements */}
            {(d.announcements ?? []).length > 0 && (
              <Animated.View entering={FadeInDown.delay(120).duration(300)} style={{ gap: spacing.sm }}>
                <SectionTitle title="Updates & Notices" />
                {d.announcements.slice(0, 2).map((a: any) => (
                  <Card key={a.id} style={{ gap: 4, borderWidth: 1, borderColor: colors.border }}>
                    <T variant="bodyMedium">{a.title}</T>
                    <T variant="caption" color="muted" numberOfLines={2}>
                      {a.body}
                    </T>
                  </Card>
                ))}
              </Animated.View>
            )}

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
    paddingHorizontal: spacing.lg,
    paddingBottom: spacing.xs,
    maxWidth: 560,
    width: "100%",
    alignSelf: "center",
  },
  headerCard: {
    borderRadius: radius.lg,
    borderWidth: 1,
    padding: spacing.md,
    gap: 4,
    shadowColor: "#0F2942",
    shadowOpacity: 0.05,
    shadowRadius: 8,
    shadowOffset: { width: 0, height: 2 },
    elevation: 2,
  },
  headerTopRow: {
    flexDirection: "row",
    alignItems: "center",
    justifyContent: "space-between",
  },
  brandRow: {
    flexDirection: "row",
    alignItems: "center",
    gap: 8,
  },
  headerActions: {
    flexDirection: "row",
    alignItems: "center",
    gap: 8,
  },
  profileCircleBtn: {
    width: 40,
    height: 40,
    borderRadius: 20,
    backgroundColor: "#EBF2FF",
    alignItems: "center",
    justifyContent: "center",
  },
  datePill: {
    flexDirection: "row",
    alignItems: "center",
    gap: spacing.sm,
    paddingHorizontal: spacing.md,
    paddingVertical: 10,
    borderRadius: radius.md,
  },
  grid: {
    flexDirection: "row",
    flexWrap: "wrap",
    gap: spacing.sm,
  },
  tile: {
    width: "31%",
    flexGrow: 1,
    minHeight: 82,
    borderRadius: radius.lg,
    borderWidth: 1,
    alignItems: "center",
    justifyContent: "center",
    gap: 6,
    shadowColor: "#0F2942",
    shadowOpacity: 0.04,
    shadowRadius: 6,
    shadowOffset: { width: 0, height: 2 },
    elevation: 1,
  },
  modalBackdrop: {
    flex: 1,
    backgroundColor: "rgba(15, 23, 42, 0.55)",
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
});
