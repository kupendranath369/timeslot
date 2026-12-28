import { Ionicons } from "@react-native-vector-icons/ionicons";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import dayjs from "dayjs";
import { router } from "expo-router";
import { useEffect, useState } from "react";
import { Modal, Pressable, RefreshControl, ScrollView, StyleSheet, View } from "react-native";
import Animated, { FadeInDown } from "react-native-reanimated";
import { useSafeAreaInsets } from "react-native-safe-area-context";

import { api } from "@/src/api";
import { Role, useAuth } from "@/src/auth";
import { AuthenticatedHeader } from "@/src/components/OrgBrandingHeader";
import { NotificationBell } from "@/src/components/NotificationsSheet";
import { PunchCard } from "@/src/components/PunchCard";
import { RegularizeSheet } from "@/src/components/RegularizeSheet";
import { Avatar, Button, Card, ErrorCard, Field, SectionTitle, Skeleton, StatusBadge, T } from "@/src/components/ui";
import { fmtShort, greeting, roleLabel } from "@/src/format";
import { useDashboard } from "@/src/hooks";
import { usesNativeTabs } from "@/src/navigation";
import { font, radius, spacing, useBreakpoint, useTheme } from "@/src/theme";
import { useToast } from "@/src/toast";

export default function Home() {
  const { user, switchRole } = useAuth();
  const { colors } = useTheme();
  const { isDesktop } = useBreakpoint();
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
  const monthLogs: any[] = monthQ.data?.logs ?? [];
  const monthPresent = monthQ.data?.summary?.present ?? monthLogs.filter((l: any) => ["present", "late", "wfh", "half_day"].includes(String(l.status ?? "").toLowerCase())).length;
  const monthLeave = monthQ.data?.summary?.leave ?? monthLogs.filter((l: any) => String(l.status ?? "").toLowerCase().includes("leave")).length;
  const monthAbsent = monthQ.data?.summary?.absent ?? monthLogs.filter((l: any) => String(l.status ?? "").toLowerCase() === "absent").length;

  const PASTEL_QUICK_ACTIONS: { label: string; subtitle: string; icon: string; bg: string; tint: string; onPress: () => void }[] = [
    { label: "Apply Leave", subtitle: "Casual, sick & earned", icon: "calendar-outline", bg: colors.infoPanel, tint: colors.brandPrimary, onPress: () => router.push("/(tabs)/leaves") },
    { label: "Short Leave", subtitle: "Quick hourly pass", icon: "time-outline", bg: colors.lavenderPanel, tint: colors.purple, onPress: () => router.push("/(tabs)/leaves") },
    { label: "Payslips", subtitle: "Monthly salary slips", icon: "document-text-outline", bg: colors.mintPanel, tint: colors.success, onPress: () => router.push("/(tabs)/pay") },
    { label: "Holidays", subtitle: "Calendar & events", icon: "sunny-outline", bg: colors.amberPanel, tint: colors.warning, onPress: () => router.push("/(tabs)/events") },
  ];
  const MORE_SERVICES: { label: string; icon: string; onPress: () => void }[] = [
    { label: "Regularise", icon: "create-outline", onPress: () => { setRegDate(undefined); setRegOpen(true); } },
    { label: "Performance", icon: "trending-up-outline", onPress: () => router.push("/(tabs)/performance") },
    { label: "Workplace", icon: "briefcase-outline", onPress: () => router.push("/workplace") },
    ...(d?.organisation?.education_mode
      ? [{ label: "Academic", icon: "school-outline", onPress: () => router.push("/academic") }]
      : [{ label: "Profile", icon: "person-outline", onPress: () => router.push("/profile") }]),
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
        {/* Greeting + Date + Work Location (matching 01-Punch.png) */}
        <View style={{ gap: 6 }}>
          <T variant="title" numberOfLines={1} testID="screen-title" style={{ color: colors.onSurface, fontSize: 24 }}>
            {greeting()},{" "}
            {(d?.user?.name ?? user?.name)
              ? (d?.user?.name ?? user?.name)!.split(" ")[0]
              : "Welcome"}
          </T>
          <View style={{ gap: 4 }}>
            <View style={{ flexDirection: "row", alignItems: "center", gap: 8 }}>
              <Ionicons name="calendar-outline" size={16} color={colors.muted} />
              <T variant="body" color="onSurface">{clock.format("ddd, D MMM")}</T>
            </View>
            <View style={{ flexDirection: "row", alignItems: "center", gap: 8 }}>
              <Ionicons name="location-outline" size={16} color={colors.muted} />
              <T variant="body" color="onSurface" numberOfLines={1}>
                {d?.office?.name ?? d?.organisation?.name ?? "Main Campus"}
              </T>
            </View>
          </View>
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

            {/* Four Pastel Quick Action Cards: Apply Leave, Short Leave, Payslips, Holidays */}
            <Animated.View entering={FadeInDown.delay(60).duration(220)} style={styles.pastelGrid} testID="home-quick-actions">
              {PASTEL_QUICK_ACTIONS.map((t) => (
                <Pressable
                  key={t.label}
                  onPress={t.onPress}
                  style={({ pressed }) => [
                    styles.pastelCard,
                    {
                      backgroundColor: t.bg,
                      borderColor: colors.border,
                      opacity: pressed ? 0.8 : 1,
                      flexBasis: isDesktop ? "23%" : "47%",
                    },
                  ]}
                >
                  <View style={[styles.pastelIconWrap, { backgroundColor: colors.surfaceSecondary }]}>
                    <Ionicons name={t.icon as any} size={20} color={t.tint} />
                  </View>
                  <T variant="bodyMedium" color="onSurface" style={{ fontFamily: font.semibold }} numberOfLines={1}>
                    {t.label}
                  </T>
                  <T variant="caption" color="muted" numberOfLines={1} style={{ fontSize: 11 }}>
                    {t.subtitle}
                  </T>
                </Pressable>
              ))}
            </Animated.View>

            {/* Secondary Utilities Strip */}
            <Animated.View entering={FadeInDown.delay(80).duration(220)} style={[styles.quickStrip, { borderBottomColor: colors.divider }]}>
              {MORE_SERVICES.map((t, idx) => (
                <Pressable
                  key={t.label}
                  onPress={t.onPress}
                  style={({ pressed }) => [
                    styles.quickItem,
                    idx < MORE_SERVICES.length - 1 && { borderRightWidth: 1, borderRightColor: colors.divider },
                    { opacity: pressed ? 0.72 : 1 },
                  ]}
                >
                  <Ionicons name={t.icon as any} size={22} color={colors.brandPrimary} />
                  <T variant="caption" color="onSurface" style={{ fontFamily: font.medium, fontSize: 12 }} numberOfLines={1}>
                    {t.label}
                  </T>
                </Pressable>
              ))}
            </Animated.View>

            {/* Monthly Attendance Summary (Present / Leave / Absent — real monthQ data) */}
            <Animated.View entering={FadeInDown.delay(90).duration(220)} style={{ gap: spacing.sm }} testID="home-monthly-summary">
              <SectionTitle
                title={`${clock.format("MMMM")} Summary`}
                action="Attendance"
                onAction={() => router.push("/(tabs)/attendance")}
              />
              <View style={styles.summaryRow}>
                <Card style={[styles.summaryCard, { backgroundColor: colors.mintPanel, borderColor: colors.border }]}>
                  <T variant="display" style={{ color: colors.success, fontSize: 26 }}>
                    {monthPresent}
                  </T>
                  <T variant="caption" color="onSurface" style={{ fontFamily: font.medium }}>
                    Present
                  </T>
                </Card>
                <Card style={[styles.summaryCard, { backgroundColor: colors.amberPanel, borderColor: colors.border }]}>
                  <T variant="display" style={{ color: colors.warning, fontSize: 26 }}>
                    {monthLeave}
                  </T>
                  <T variant="caption" color="onSurface" style={{ fontFamily: font.medium }}>
                    Leave
                  </T>
                </Card>
                <Card style={[styles.summaryCard, { backgroundColor: colors.errorSoft, borderColor: colors.border }]}>
                  <T variant="display" style={{ color: colors.error, fontSize: 26 }}>
                    {monthAbsent}
                  </T>
                  <T variant="caption" color="onSurface" style={{ fontFamily: font.medium }}>
                    Absent
                  </T>
                </Card>
              </View>
            </Animated.View>

            {/* Announcements Card with View All */}
            <Animated.View entering={FadeInDown.delay(100).duration(220)} style={{ gap: spacing.sm }} testID="home-announcements-section">
              <SectionTitle
                title="Announcements"
                action="View All"
                onAction={() => router.push("/(tabs)/announcements")}
              />
              <Card style={{ gap: 0, paddingVertical: spacing.xs }}>
                {(d.announcements ?? []).length === 0 ? (
                  <View style={{ paddingVertical: spacing.sm }}>
                    <T variant="caption" color="muted">No recent institutional notices.</T>
                  </View>
                ) : (
                  (d.announcements ?? []).slice(0, 3).map((a: any, i: number) => (
                    <Pressable
                      key={a.id}
                      onPress={() => router.push("/(tabs)/announcements")}
                      style={[
                        styles.dayRow,
                        i < Math.min(3, (d.announcements ?? []).length) - 1 && { borderBottomColor: colors.divider, borderBottomWidth: 1 },
                      ]}
                    >
                      <View style={{ flex: 1, gap: 2 }}>
                        <T variant="bodyMedium" color="onSurface" numberOfLines={1}>
                          {a.title}
                        </T>
                        <T variant="caption" color="muted" style={{ fontSize: 11 }}>
                          {a.created_at ? dayjs(a.created_at).format("DD MMM, hh:mm A") : "Notice"}
                        </T>
                      </View>
                      <Ionicons name="chevron-forward" size={16} color={colors.muted} />
                    </Pressable>
                  ))
                )}
              </Card>
            </Animated.View>

            {/* Weekly Shift Schedule */}
            {(schedQ.data?.days ?? []).length > 0 && (
              <Animated.View entering={FadeInDown.delay(110).duration(220)} style={{ gap: spacing.sm }} testID="weekly-shift-schedule">
                <SectionTitle title="Upcoming shifts" />
                <Card style={{ gap: spacing.xs }}>
                  {(schedQ.data.days as any[]).map((day: any) => (
                    <View key={day.date} style={{ flexDirection: "row", justifyContent: "space-between", alignItems: "center", paddingVertical: 6, borderBottomWidth: StyleSheet.hairlineWidth, borderBottomColor: colors.divider }}>
                      <View style={{ backgroundColor: colors.attendancePanel, paddingHorizontal: 10, paddingVertical: 4, borderRadius: radius.sm }}>
                        <T variant="caption" color="onSurface" style={{ fontFamily: font.semibold }}>{dayjs(day.date).format("DD MMM")}</T>
                      </View>
                      <T variant="bodyMedium">{day.shift_name ?? "General Shift"}</T>
                      <T variant="caption" color="brandPrimary" style={{ fontFamily: font.semibold }}>{day.shift_start ?? "09:30"} – {day.shift_end ?? "18:30"}</T>
                    </View>
                  ))}
                </Card>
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
  pastelGrid: {
    flexDirection: "row",
    flexWrap: "wrap",
    gap: spacing.sm,
  },
  pastelCard: {
    flexGrow: 1,
    minWidth: 140,
    minHeight: 92,
    padding: spacing.md,
    borderRadius: radius.lg,
    borderWidth: 1,
    gap: 6,
  },
  pastelIconWrap: {
    width: 36,
    height: 36,
    borderRadius: radius.md,
    alignItems: "center",
    justifyContent: "center",
    marginBottom: 2,
  },
  summaryRow: {
    flexDirection: "row",
    gap: spacing.sm,
  },
  summaryCard: {
    flex: 1,
    alignItems: "center",
    paddingVertical: spacing.md,
    gap: 2,
  },
});
