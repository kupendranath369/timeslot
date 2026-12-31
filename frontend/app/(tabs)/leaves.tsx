import { Ionicons } from "@react-native-vector-icons/ionicons";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import dayjs from "dayjs";
import { useState } from "react";
import {
  Pressable,
  RefreshControl,
  ScrollView,
  StyleSheet,
  Text,
  View,
} from "react-native";
import Animated, { FadeInDown } from "react-native-reanimated";
import { useSafeAreaInsets } from "react-native-safe-area-context";

import { api } from "@/src/api";
import { useAuth } from "@/src/auth";
import { ApplyLeaveSheet } from "@/src/components/ApplyLeaveSheet";
import { CancelRequestButton } from "@/src/components/CancelRequestButton";
import {
  Button,
  Card,
  ChipRow,
  EmptyState,
  ErrorCard,
  Skeleton,
  StatusBadge,
  T,
  TabHeader,
} from "@/src/components/ui";
import { fmtShort, leaveTypeLabel } from "@/src/format";
import { QUERY_STALE } from "@/src/query-client";
import { usesNativeTabs } from "@/src/navigation";
import { font, serifFont, spacing, useTheme } from "@/src/theme";
import { useToast } from "@/src/toast";

type Filter = "all" | "pending" | "approved" | "rejected" | "cancelled";
const DEFAULT_ANNUAL: Record<string, number> = {
  casual: 12,
  sick: 10,
  earned: 18,
  comp_off: 10,
  maternity: 180,
  paternity: 15,
};
const BALANCE_STYLES: Record<string, { bg: string; bar: string; icon: string }> = {
  casual: { bg: "#DDF0FF", bar: "#2563EB", icon: "sunny-outline" },
  sick: { bg: "#E9E5FF", bar: "#7C3AED", icon: "medkit-outline" },
  earned: { bg: "#DDF8EF", bar: "#059669", icon: "ribbon-outline" },
  comp_off: { bg: "#FFF3D6", bar: "#D97706", icon: "time-outline" },
  maternity: { bg: "#FCE7F3", bar: "#DB2777", icon: "heart-outline" },
  paternity: { bg: "#EAF5FF", bar: "#0284C7", icon: "people-outline" },
};
const PENDING_LEAVE_STATUSES = new Set(["pending", "pending_hod", "pending_hr", "pending_principal"]);

function isPendingLeaveStatus(status: unknown): boolean {
  return PENDING_LEAVE_STATUSES.has(String(status ?? "").toLowerCase());
}

function fmtTime12h(hhmm?: string | null): string {
  if (!hhmm || !/^\d{2}:\d{2}$/.test(hhmm)) return hhmm || "";
  const [h, m] = hhmm.split(":").map(Number);
  const period = h >= 12 ? "PM" : "AM";
  const h12 = h % 12 === 0 ? 12 : h % 12;
  return `${h12}:${String(m).padStart(2, "0")} ${period}`;
}

function fmtShortDuration(hours?: number | null): string {
  if (!hours || hours <= 0) return "";
  const totalMin = Math.round(hours * 60);
  const h = Math.floor(totalMin / 60);
  const m = totalMin % 60;
  if (h > 0 && m > 0) return `${h} hr ${m} min`;
  if (h > 0) return `${h} hr${h === 1 ? "" : "s"}`;
  return `${m} min`;
}

export default function Leaves() {
  const { user } = useAuth();
  const { colors } = useTheme();
  const insets = useSafeAreaInsets();
  const qc = useQueryClient();
  const toast = useToast();
  const bottomChrome = usesNativeTabs ? insets.bottom : 0;
  const [filter, setFilter] = useState<Filter>("all");
  const [open, setOpen] = useState(false);
  const [sheetMode, setSheetMode] = useState<"full_day" | "short_leave">("full_day");
  const canApprove =
    user?.role === "hod" ||
    user?.role === "manager" ||
    user?.role === "principal" ||
    user?.role === "hr_admin" ||
    user?.role === "org_admin";

  const q = useQuery({
    queryKey: ["leaves", user?.id ?? null, user?.org_id ?? null],
    queryFn: () => api<any>("/leaves"),
    enabled: !!user,
    staleTime: QUERY_STALE.DASHBOARD,
  });
  const policiesQ = useQuery({
    queryKey: ["hr-leave-policies", user?.org_id ?? null],
    queryFn: () => api<Record<string, { label?: string; enabled?: boolean; annual_allocation?: number }>>("/hr/leave-policies"),
    enabled: !!user,
    staleTime: QUERY_STALE.STATIC_POLICY,
  });
  const pendingApprovalsQ = useQuery({
    queryKey: ["workflow-pending-leaves", user?.id ?? null, user?.org_id ?? null, user?.role],
    queryFn: () => api<any[]>("/workflow/leaves/pending"),
    enabled: canApprove,
    staleTime: QUERY_STALE.NOTIFICATIONS,
  });
  const compOffQ = useQuery({
    queryKey: ["comp-off-my-summary", user?.id ?? null, user?.org_id ?? null],
    queryFn: () => api<any>("/comp-off/my-summary"),
    enabled: !!user,
    staleTime: QUERY_STALE.DASHBOARD,
  });

  const decideLeave = useMutation({
    mutationFn: ({ id, action }: { id: string; action: "approve" | "reject" }) =>
      api<any>(`/workflow/leaves/${id}/decide`, {
        method: "POST",
        body: { action, remarks: "" },
      }),
    onSuccess: (_res, vars) => {
      qc.invalidateQueries({ queryKey: ["workflow-pending-leaves"] });
      qc.invalidateQueries({ queryKey: ["wf-leaves-pending"] });
      qc.invalidateQueries({ queryKey: ["approvals"] });
      qc.invalidateQueries({ queryKey: ["leaves"] });
      qc.invalidateQueries({ queryKey: ["comp-off-my-summary"] });
      qc.invalidateQueries({ queryKey: ["dashboard"] });
      qc.invalidateQueries({ queryKey: ["hod-dash"] });
      qc.invalidateQueries({ queryKey: ["hr-dash"] });
      qc.invalidateQueries({ queryKey: ["principal-dash"] });
      toast(vars.action === "approve" ? "Leave request approved" : "Leave request rejected");
    },
    onError: (e: any) => toast(e?.message ?? "Could not update leave request", "error"),
  });

  const pendingApprovals = pendingApprovalsQ.data ?? [];
  const allItems = q.data?.items ?? [];
  const pendingCount = allItems.filter((l: any) => isPendingLeaveStatus(l.status)).length;
  const cancelledCount = allItems.filter((l: any) => String(l.status ?? "").toLowerCase() === "cancelled").length;
  const items = allItems.filter((l: any) =>
    filter === "all"
      ? true
      : filter === "pending"
        ? isPendingLeaveStatus(l.status)
        : String(l.status ?? "").toLowerCase() === filter,
  );
  const bal: Record<string, number> = q.data?.balance ?? {};
  const compOffSummary = compOffQ.data;
  const availableBal: Record<string, number> = {
    ...(q.data?.available_balance ?? bal),
    ...(typeof compOffSummary?.available_days === "number" ? { comp_off: compOffSummary.available_days } : {}),
  };
  const policies = policiesQ.data ?? {};

  // Build balance cards from actual balance keys (always include casual, sick, earned plus any extra institution categories with numeric balances)
  const balanceKeys = Array.from(
    new Set([
      "casual",
      "sick",
      "earned",
      ...Object.keys(bal).filter((k) => typeof bal[k] === "number" && !["lwp", "on_duty", "academic"].includes(k)),
    ]),
  ).filter((k) => policies[k]?.enabled !== false);

  const openLeaveModal = (mode: "full_day" | "short_leave") => {
    setSheetMode(mode);
    setOpen(true);
  };

  return (
    <View style={{ flex: 1, backgroundColor: colors.surface }} testID="leaves-screen">
      <TabHeader
        title="Leaves"
        subtitle="Balances & requests"
      />
      <ScrollView
        contentContainerStyle={{
          padding: spacing.lg,
          gap: spacing.lg,
          paddingBottom: bottomChrome + spacing.xxl,
          maxWidth: 880,
          width: "100%",
          alignSelf: "center",
        }}
        refreshControl={
          <RefreshControl
            refreshing={q.isRefetching || pendingApprovalsQ.isRefetching || compOffQ.isRefetching}
            onRefresh={() => {
              q.refetch();
              compOffQ.refetch();
              if (canApprove) pendingApprovalsQ.refetch();
            }}
            tintColor={colors.brandSecondary}
          />
        }
      >
        {q.isLoading ? (
          <View style={{ gap: spacing.md }} testID="leaves-skeleton">
            <Skeleton h={108} r={16} />
            <Skeleton h={54} r={14} />
            <Skeleton h={92} r={16} />
          </View>
        ) : q.isError ? (
          <ErrorCard message="Couldn't load leaves" onRetry={q.refetch} testID="leaves-error" />
        ) : (
          <>
            {/* Pending Leave Approvals Queue for Principal, HOD, and HR Admin */}
            {canApprove && pendingApprovals.length > 0 && (
              <View style={{ gap: spacing.sm }} testID="leaves-pending-approvals">
                <View style={styles.between}>
                  <Text style={[styles.sectionTitle, { color: colors.onSurface }]}>
                    Pending Approvals ({pendingApprovals.length})
                  </Text>
                  <T variant="caption" color="brandPrimary" style={{ fontFamily: font.semibold }}>
                    Action required
                  </T>
                </View>
                {pendingApprovals.map((lv: any) => (
                  <Card
                    key={lv.id}
                    style={{ gap: spacing.sm, backgroundColor: colors.infoPanel, borderColor: colors.border, borderRadius: 16 }}
                    testID={`approval-leave-${lv.id}`}
                  >
                    <View style={styles.between}>
                      <View style={{ flex: 1 }}>
                        <Text style={{ fontFamily: serifFont, fontSize: 17, fontWeight: "700", color: colors.onSurface }}>
                          {lv.employee?.name ?? "Employee"}
                          {lv.employee?.employee_code ? ` (${lv.employee.employee_code})` : ""}
                        </Text>
                        <Text style={{ fontFamily: serifFont, fontSize: 13, color: colors.muted }}>
                          {lv.employee?.department ?? lv.department ?? ""} · {leaveTypeLabel[lv.leave_type] ?? lv.leave_type} ·{" "}
                          {lv.short_leave && lv.short_hours ? `${lv.short_hours}h` : `${lv.days}d`}
                        </Text>
                      </View>
                      <StatusBadge status={lv.status} />
                    </View>
                    <Text style={{ fontFamily: serifFont, fontSize: 14, color: colors.onSurface }}>
                      {lv.from_date === lv.to_date ? fmtShort(lv.from_date) : `${fmtShort(lv.from_date)} → ${fmtShort(lv.to_date)}`}
                    </Text>
                    {!!lv.reason && (
                      <Text style={{ fontFamily: serifFont, fontSize: 14, color: colors.onSurfaceTertiary }}>
                        {lv.reason}
                      </Text>
                    )}
                    <View style={{ flexDirection: "row", gap: spacing.sm, marginTop: 4 }}>
                      <View style={{ flex: 1 }}>
                        <Button
                          small
                          title="Approve"
                          icon="checkmark-circle-outline"
                          loading={decideLeave.isPending}
                          onPress={() => decideLeave.mutate({ id: lv.id, action: "approve" })}
                          testID={`approve-leave-${lv.id}`}
                        />
                      </View>
                      <View style={{ flex: 1 }}>
                        <Button
                          small
                          variant="danger"
                          title="Reject"
                          icon="close-circle-outline"
                          loading={decideLeave.isPending}
                          onPress={() => decideLeave.mutate({ id: lv.id, action: "reject" })}
                          testID={`reject-leave-${lv.id}`}
                        />
                      </View>
                    </View>
                  </Card>
                ))}
              </View>
            )}

            {/* TOP SECTION — LEAVE BALANCES (Pastel Cards) */}
            <View style={{ gap: spacing.sm }} testID="leave-balances-section">
              <Text style={[styles.sectionTitle, { color: colors.onSurface }]}>Leave Balances</Text>
              <View style={styles.balanceGrid}>
                {balanceKeys.map((k, i) => {
                  const allocated = policies[k]?.annual_allocation ?? DEFAULT_ANNUAL[k] ?? Math.max(bal[k] ?? 0, 1);
                  const remaining = bal[k] ?? 0;
                  const pct = Math.min(1, Math.max(0, allocated > 0 ? remaining / allocated : 0));
                  const st = BALANCE_STYLES[k] ?? { bg: "#EAF5FF", bar: "#2563EB", icon: "calendar-outline" };
                  const label = policies[k]?.label || leaveTypeLabel[k] || k.replace(/_/g, " ");
                  return (
                    <Animated.View
                      key={k}
                      entering={FadeInDown.delay(i * 50).duration(260)}
                      style={styles.balanceCell}
                    >
                      <View
                        testID={`leave-balance-${k}`}
                        style={[
                          styles.balanceCard,
                          { backgroundColor: st.bg, borderColor: "rgba(15,23,42,0.06)" },
                        ]}
                      >
                        <View style={styles.between}>
                          <Text
                            numberOfLines={1}
                            style={{ fontFamily: serifFont, fontSize: 14, fontWeight: "700", color: colors.onSurface, flex: 1 }}
                          >
                            {label}
                          </Text>
                          <Ionicons name={st.icon as any} size={17} color={st.bar} />
                        </View>
                        <View style={{ flexDirection: "row", alignItems: "baseline", gap: 4 }}>
                          <Text style={{ fontFamily: serifFont, fontSize: 28, fontWeight: "700", color: colors.onSurface }}>
                            {remaining}
                          </Text>
                          <Text style={{ fontFamily: serifFont, fontSize: 13, color: colors.muted }}>
                            / {allocated}
                          </Text>
                        </View>
                        <View style={[styles.track, { backgroundColor: "rgba(255,255,255,0.75)" }]}>
                          <View style={[styles.fill, { width: `${pct * 100}%`, backgroundColor: st.bar }]} />
                        </View>
                      </View>
                    </Animated.View>
                  );
                })}
              </View>
            </View>

            {/* COMP-OFF BALANCE, EXPIRY & HISTORY */}
            {compOffSummary &&
              (compOffSummary.comp_off_enabled ||
                (compOffSummary.available_days ?? 0) > 0 ||
                (compOffSummary.pending_approval_count ?? 0) > 0 ||
                (compOffSummary.credits ?? []).length > 0) && (
                <Card
                  style={{ gap: spacing.sm, borderRadius: 16, backgroundColor: "#FFFFFF" }}
                  testID="employee-comp-off-section"
                >
                  <View style={styles.between}>
                    <Text style={[styles.sectionTitle, { color: colors.onSurface, fontSize: 18 }]}>
                      Compensatory Off (Comp-Off)
                    </Text>
                    <Text style={{ fontFamily: serifFont, fontSize: 13, color: "#1D4ED8", fontWeight: "700" }}>
                      {compOffSummary.available_days ?? 0}d available
                    </Text>
                  </View>

                  {(compOffSummary.expiring_soon_days ?? 0) > 0 && (
                    <View
                      testID="comp-off-expiry-warning"
                      style={{
                        backgroundColor: "#FEF3C7",
                        borderRadius: 12,
                        padding: 10,
                        borderWidth: 1,
                        borderColor: "#F59E0B",
                      }}
                    >
                      <Text style={{ fontFamily: serifFont, fontSize: 13, fontWeight: "700", color: "#92400E" }}>
                        Expiring Soon: {compOffSummary.expiring_soon_days} day(s) will expire within 7 days.
                      </Text>
                    </View>
                  )}

                  <View style={{ flexDirection: "row", flexWrap: "wrap", gap: 8 }}>
                    {[
                      { label: "Available", val: `${compOffSummary.available_days ?? 0}d`, bg: "#EAF5FF", fg: "#1D4ED8" },
                      { label: "Pending HR", val: `${compOffSummary.pending_approval_count ?? 0}`, bg: "#FEF3C7", fg: "#92400E" },
                      { label: "Reserved", val: `${compOffSummary.reserved_days ?? 0}d`, bg: "#DDF8F5", fg: "#0F766E" },
                      { label: "Used", val: `${compOffSummary.used_days ?? 0}d`, bg: "#EDE9FE", fg: "#5B21B6" },
                      { label: "Expired", val: `${compOffSummary.expired_days ?? 0}d`, bg: "#F1F5F9", fg: "#475569" },
                    ].map((m) => (
                      <View
                        key={m.label}
                        style={{
                          flexGrow: 1,
                          minWidth: 74,
                          backgroundColor: m.bg,
                          borderRadius: 12,
                          paddingVertical: 8,
                          paddingHorizontal: 10,
                          alignItems: "center",
                        }}
                      >
                        <Text style={{ fontFamily: serifFont, fontSize: 17, fontWeight: "700", color: m.fg }}>{m.val}</Text>
                        <Text style={{ fontFamily: serifFont, fontSize: 11, color: m.fg }}>{m.label}</Text>
                      </View>
                    ))}
                  </View>

                  {(compOffSummary.credits ?? []).slice(0, 4).map((c: any) => (
                    <View
                      key={c.id}
                      style={{
                        borderTopWidth: StyleSheet.hairlineWidth,
                        borderTopColor: colors.divider,
                        paddingTop: 8,
                        flexDirection: "row",
                        justifyContent: "space-between",
                        alignItems: "center",
                        gap: 8,
                      }}
                    >
                      <View style={{ flex: 1 }}>
                        <Text style={{ fontFamily: serifFont, fontSize: 14, fontWeight: "700", color: colors.onSurface }}>
                          {c.source_work_date || c.source_date} · {String(c.work_classification || c.source_classification || "extra_work").replace(/_/g, " ")}
                        </Text>
                        <Text style={{ fontFamily: serifFont, fontSize: 12, color: colors.muted }}>
                          Granted: {c.credit_amount ?? c.granted_days ?? 0}d · Available: {c.available_balance ?? 0}d · Expires: {c.expiry_date}
                        </Text>
                      </View>
                      <StatusBadge
                        status={
                          (c.available_balance ?? 0) > 0
                            ? "approved"
                            : (c.reserved_balance ?? 0) > 0
                              ? "pending"
                              : (c.expired_balance ?? 0) > 0
                                ? "rejected"
                                : "approved"
                        }
                      />
                    </View>
                  ))}
                </Card>
              )}

            {/* SECOND SECTION — TWO EQUALLY PROMINENT ACTION BUTTONS */}
            <View style={styles.actionRow} testID="leave-application-actions">
              <Pressable
                testID="apply-leave-button"
                accessibilityRole="button"
                onPress={() => openLeaveModal("full_day")}
                style={({ pressed }) => [
                  styles.primaryActionBtn,
                  { backgroundColor: "#2563EB", opacity: pressed ? 0.9 : 1 },
                ]}
              >
                <Ionicons name="calendar-outline" size={20} color="#FFFFFF" />
                <Text style={{ fontFamily: serifFont, fontSize: 16, fontWeight: "700", color: "#FFFFFF" }}>
                  Apply Leave
                </Text>
              </Pressable>

              <Pressable
                testID="apply-short-leave-button"
                accessibilityRole="button"
                onPress={() => openLeaveModal("short_leave")}
                style={({ pressed }) => [
                  styles.secondaryActionBtn,
                  {
                    backgroundColor: "#DDF8F5",
                    borderColor: "#99E2D8",
                    opacity: pressed ? 0.88 : 1,
                  },
                ]}
              >
                <Ionicons name="time-outline" size={20} color="#0F766E" />
                <Text style={{ fontFamily: serifFont, fontSize: 16, fontWeight: "700", color: "#0F172A" }}>
                  Short Leave
                </Text>
              </Pressable>
            </View>

            {/* THIRD SECTION — LEAVE REQUESTS */}
            <View style={{ gap: spacing.sm }} testID="leave-requests-section">
              <Text style={[styles.sectionTitle, { color: colors.onSurface }]}>Leave Requests</Text>
              <ChipRow
                testID="leave-filter"
                value={filter}
                onChange={setFilter}
                options={[
                  { key: "all", label: `All (${allItems.length})` },
                  { key: "pending", label: pendingCount > 0 ? `Pending (${pendingCount})` : "Pending" },
                  { key: "approved", label: "Approved" },
                  { key: "rejected", label: "Rejected" },
                  ...(cancelledCount > 0 ? [{ key: "cancelled" as Filter, label: "Cancelled" }] : []),
                ]}
              />

              {items.length === 0 ? (
                <EmptyState
                  icon="calendar-clear-outline"
                  title={filter === "pending" ? "No pending leave requests" : "No leave requests yet"}
                  subtitle={
                    filter === "pending"
                      ? "Submitted requests awaiting approval will appear here."
                      : "Use Apply Leave or Short Leave above to submit a request."
                  }
                  testID="leaves-empty"
                />
              ) : (
                <View style={{ gap: spacing.sm }}>
                  {items.map((l: any) => {
                    const pending = isPendingLeaveStatus(l.status);
                    const typeName =
                      leaveTypeLabel[l.leave_type] ??
                      (l.leave_type ? String(l.leave_type).replace(/_/g, " ") : "Leave");
                    const durationText =
                      l.short_leave && l.short_hours
                        ? fmtShortDuration(l.short_hours)
                        : `${l.days} day${l.days === 1 ? "" : "s"}`;
                    const appliedAtText = l.created_at ? dayjs(l.created_at).format("DD MMM YYYY, h:mm A") : "";
                    return (
                      <Card
                        key={l.id}
                        style={{ gap: 8, borderRadius: 16, backgroundColor: "#FFFFFF" }}
                        testID={`leave-item-${l.id}`}
                      >
                        <View style={styles.between}>
                          <Text
                            style={{
                              fontFamily: serifFont,
                              fontSize: 17,
                              fontWeight: "700",
                              color: colors.onSurface,
                              flex: 1,
                            }}
                          >
                            {typeName} · {durationText}
                          </Text>
                          <StatusBadge
                            status={l.status}
                            label={l.status_label}
                            testID={`leave-status-${l.id}`}
                          />
                        </View>
                        <View style={{ flexDirection: "row", alignItems: "center", gap: 6 }}>
                          <Ionicons name="calendar-outline" size={14} color={colors.muted} />
                          <Text style={{ fontFamily: serifFont, fontSize: 14, color: colors.onSurface }}>
                            {l.from_date === l.to_date
                              ? fmtShort(l.from_date)
                              : `${fmtShort(l.from_date)} → ${fmtShort(l.to_date)}`}
                            {l.short_leave && l.start_time && l.end_time
                              ? ` · ${fmtTime12h(l.start_time)} – ${fmtTime12h(l.end_time)}`
                              : l.half_day
                                ? " · Half day"
                                : ""}
                          </Text>
                        </View>
                        {pending && !!l.current_approver_name && (
                          <Text
                            style={{ fontFamily: serifFont, fontSize: 13, color: colors.muted }}
                            testID={`leave-approver-${l.id}`}
                          >
                            Current Approver: {l.current_approver_name}
                          </Text>
                        )}
                        {!!l.reason && (
                          <Text style={{ fontFamily: serifFont, fontSize: 14, color: colors.onSurfaceTertiary }}>
                            {l.reason}
                          </Text>
                        )}
                        {!!appliedAtText && (
                          <Text style={{ fontFamily: serifFont, fontSize: 12, color: colors.muted }}>
                            Applied {appliedAtText}
                          </Text>
                        )}
                        {!!l.comment && (
                          <View style={styles.comment}>
                            <Ionicons name="chatbubble-ellipses-outline" size={14} color={colors.muted} />
                            <Text style={{ fontFamily: serifFont, fontSize: 13, color: colors.muted, flex: 1 }}>
                              {l.comment}
                            </Text>
                          </View>
                        )}
                        {pending && <CancelRequestButton kind="leave" id={l.id} />}
                      </Card>
                    );
                  })}
                </View>
              )}
            </View>
          </>
        )}
      </ScrollView>

      <ApplyLeaveSheet
        visible={open}
        initialMode={sheetMode}
        onClose={() => setOpen(false)}
        balance={availableBal}
      />
    </View>
  );
}

const styles = StyleSheet.create({
  sectionTitle: { fontFamily: serifFont, fontSize: 20, fontWeight: "700" },
  balanceGrid: { flexDirection: "row", flexWrap: "wrap", gap: spacing.sm },
  balanceCell: { flexBasis: "30%", flexGrow: 1, minWidth: 100 },
  balanceCard: {
    borderRadius: 16,
    borderWidth: 1,
    padding: spacing.md,
    gap: 8,
  },
  track: { height: 5, borderRadius: 3, overflow: "hidden" },
  fill: { height: 5, borderRadius: 3 },
  actionRow: { flexDirection: "row", gap: spacing.sm },
  primaryActionBtn: {
    flex: 1,
    minHeight: 52,
    borderRadius: 14,
    flexDirection: "row",
    alignItems: "center",
    justifyContent: "center",
    gap: 8,
    paddingHorizontal: spacing.md,
  },
  secondaryActionBtn: {
    flex: 1,
    minHeight: 52,
    borderRadius: 14,
    borderWidth: 1,
    flexDirection: "row",
    alignItems: "center",
    justifyContent: "center",
    gap: 8,
    paddingHorizontal: spacing.md,
  },
  between: {
    flexDirection: "row",
    alignItems: "center",
    justifyContent: "space-between",
    gap: spacing.sm,
  },
  comment: { flexDirection: "row", gap: 6, alignItems: "center" },
});
