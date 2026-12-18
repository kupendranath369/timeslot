import { Ionicons } from "@react-native-vector-icons/ionicons";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import {
  Pressable,
  RefreshControl,
  ScrollView,
  StyleSheet,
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
import { usesNativeTabs } from "@/src/navigation";
import { font, radius, spacing, useTheme } from "@/src/theme";
import { useToast } from "@/src/toast";

import { useDashboard } from "@/src/hooks";

type Filter = "all" | "pending" | "approved" | "rejected" | "cancelled";
const ANNUAL = { casual: 12, sick: 10, earned: 18 };

export default function Leaves() {
  const { user } = useAuth();
  const { colors } = useTheme();
  const insets = useSafeAreaInsets();
  const qc = useQueryClient();
  const toast = useToast();
  const bottomChrome = usesNativeTabs ? insets.bottom : 0;
  const [filter, setFilter] = useState<Filter>("all");
  const [open, setOpen] = useState(false);
  const dash = useDashboard();
  const canApprove =
    user?.role === "hod" ||
    user?.role === "manager" ||
    user?.role === "principal" ||
    user?.role === "hr_admin" ||
    user?.role === "org_admin";

  const q = useQuery({
    queryKey: ["leaves"],
    queryFn: () => api<any>("/leaves"),
  });
  const pendingApprovalsQ = useQuery({
    queryKey: ["workflow-pending-leaves", user?.role],
    queryFn: () => api<any[]>("/workflow/leaves/pending"),
    enabled: canApprove,
  });
  const decideLeave = useMutation({
    mutationFn: ({ id, action }: { id: string; action: "approve" | "reject" }) =>
      api<any>(`/workflow/leaves/${id}/decide`, {
        method: "POST",
        body: { action, remarks: "" },
      }),
    onSuccess: (_res, vars) => {
      qc.invalidateQueries({ queryKey: ["workflow-pending-leaves"] });
      qc.invalidateQueries({ queryKey: ["leaves"] });
      qc.invalidateQueries({ queryKey: ["dashboard"] });
      toast(vars.action === "approve" ? "Leave request approved" : "Leave request rejected");
    },
    onError: (e: any) => toast(e?.message ?? "Could not update leave request", "error"),
  });
  const pendingApprovals = pendingApprovalsQ.data ?? [];
  const items = (q.data?.items ?? []).filter(
    (l: any) => filter === "all" || l.status === filter,
  );
  const bal = q.data?.balance ?? {};

  return (
    <View
      style={{ flex: 1, backgroundColor: colors.surface }}
      testID="leaves-screen"
    >
      <TabHeader
        title="Leaves"
        subtitle="Balances & history"
        approvals={dash.data?.approvals_pending}
      />
      <ScrollView
        contentContainerStyle={{
          padding: spacing.lg,
          gap: spacing.lg,
          paddingBottom: bottomChrome + 96,
          maxWidth: 880,
          width: "100%",
          alignSelf: "center",
        }}
        refreshControl={
          <RefreshControl
            refreshing={q.isRefetching}
            onRefresh={() => {
              q.refetch();
            }}
            tintColor={colors.brandSecondary}
          />
        }
      >
        {q.isLoading ? (
          <View style={{ gap: spacing.md }} testID="leaves-skeleton">
            <Skeleton h={104} r={radius.md} />
            <Skeleton h={80} r={radius.md} />
            <Skeleton h={80} r={radius.md} />
          </View>
        ) : q.isError ? (
          <ErrorCard
            message="Couldn't load leaves"
            onRetry={q.refetch}
            testID="leaves-error"
          />
        ) : (
          <>
            {/* Pending Leave Approvals Queue for Principal, HOD, and HR Admin */}
            {canApprove && pendingApprovals.length > 0 && (
              <View style={{ gap: spacing.sm }} testID="leaves-pending-approvals">
                <View style={styles.between}>
                  <T variant="h3">Pending approvals ({pendingApprovals.length})</T>
                  <T variant="caption" color="brandPrimary" style={{ fontFamily: font.semibold }}>
                    Action required
                  </T>
                </View>
                {pendingApprovals.map((lv: any) => (
                  <Card
                    key={lv.id}
                    style={{ gap: spacing.sm, backgroundColor: colors.infoPanel, borderColor: colors.border }}
                    testID={`approval-leave-${lv.id}`}
                  >
                    <View style={styles.between}>
                      <View style={{ flex: 1 }}>
                        <T variant="h3" color="onSurface">
                          {lv.employee?.name ?? "Employee"}
                          {lv.employee?.employee_code ? ` (${lv.employee.employee_code})` : ""}
                        </T>
                        <T variant="caption" color="muted">
                          {lv.employee?.department ?? lv.department ?? ""} · {leaveTypeLabel[lv.leave_type] ?? lv.leave_type} leave ·{" "}
                          {lv.short_leave && lv.short_hours ? `${lv.short_hours}h` : `${lv.days}d`}
                        </T>
                      </View>
                      <StatusBadge status={lv.status} />
                    </View>
                    <T variant="caption" color="onSurface">
                      {lv.from_date === lv.to_date ? fmtShort(lv.from_date) : `${fmtShort(lv.from_date)} → ${fmtShort(lv.to_date)}`}
                    </T>
                    {!!lv.reason && (
                      <T variant="body" color="onSurfaceTertiary">
                        {lv.reason}
                      </T>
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

            {/* Aqua Mint Total Available Days Banner matching 02-Attendance-Leave-Payslips.png */}
            <View style={{ flexDirection: "row", alignItems: "center", gap: spacing.md, backgroundColor: colors.attendancePanel, paddingHorizontal: spacing.lg, paddingVertical: spacing.md, borderRadius: radius.lg, borderWidth: 1, borderColor: colors.border }}>
              <T variant="display" style={{ color: colors.brandPrimary, fontSize: 32 }}>
                {(bal.casual ?? 0) + (bal.sick ?? 0) + (bal.earned ?? 0)}
              </T>
              <T variant="h3" color="onSurface">
                days available
              </T>
            </View>
            <View style={styles.row}>
              {(["casual", "sick", "earned"] as const).map((k, i) => {
                const pct = Math.min(1, (bal[k] ?? 0) / ANNUAL[k]);
                return (
                  <Animated.View
                    key={k}
                    entering={FadeInDown.delay(i * 60).duration(300)}
                    style={{ flex: 1 }}
                  >
                    <Card
                      style={{ padding: spacing.md, gap: spacing.xs }}
                      testID={`leave-balance-${k}`}
                    >
                      <T variant="caption">{leaveTypeLabel[k]}</T>
                      <T variant="title">{bal[k] ?? 0}</T>
                      <View
                        style={[
                          styles.track,
                          { backgroundColor: colors.surfaceTertiary },
                        ]}
                      >
                        <View
                          style={[
                            styles.fill,
                            {
                              width: `${pct * 100}%`,
                              backgroundColor:
                                k === "sick"
                                  ? colors.info
                                  : k === "earned"
                                    ? colors.brandSecondary
                                    : colors.warning,
                            },
                          ]}
                        />
                      </View>
                      <T variant="caption">of {ANNUAL[k]} / yr</T>
                    </Card>
                  </Animated.View>
                );
              })}
            </View>

            <ChipRow
              testID="leave-filter"
              value={filter}
              onChange={setFilter}
              options={[
                { key: "all", label: "All" },
                { key: "pending", label: "Pending" },
                { key: "approved", label: "Approved" },
                { key: "rejected", label: "Rejected" },
                { key: "cancelled", label: "Cancelled" },
              ]}
            />

            {items.length === 0 ? (
              <EmptyState
                icon="airplane-outline"
                title="No leave requests yet"
                subtitle="Apply for a leave to see it here."
                testID="leaves-empty"
              />
            ) : (
              <View style={{ gap: spacing.sm }}>
                {items.map((l: any) => (
                  <Card
                    key={l.id}
                    style={{ gap: 6 }}
                    testID={`leave-item-${l.id}`}
                  >
                    <View style={styles.between}>
                      <T variant="h3">
                        {leaveTypeLabel[l.leave_type]} leave · {l.short_leave && l.short_hours ? `${l.short_hours}h` : `${l.days}d`}
                      </T>
                      <StatusBadge
                        status={l.status}
                        testID={`leave-status-${l.id}`}
                      />
                    </View>
                    <T variant="caption">
                      {l.from_date === l.to_date
                        ? fmtShort(l.from_date)
                        : `${fmtShort(l.from_date)} → ${fmtShort(l.to_date)}`}
                      {l.short_leave && l.start_time && l.end_time
                        ? ` · Short leave (${l.start_time} – ${l.end_time})`
                        : l.half_day
                          ? " · Half day"
                          : ""}
                    </T>
                    <T variant="body" color="onSurfaceTertiary">
                      {l.reason}
                    </T>
                    {!!l.comment && (
                      <View style={styles.comment}>
                        <Ionicons
                          name="chatbubble-ellipses-outline"
                          size={14}
                          color={colors.muted}
                        />
                        <T variant="caption" style={{ flex: 1 }}>
                          {l.comment}
                        </T>
                      </View>
                    )}
                    {l.status === "pending" && (
                      <CancelRequestButton kind="leave" id={l.id} />
                    )}
                  </Card>
                ))}
              </View>
            )}
          </>
        )}
      </ScrollView>
      <Pressable
        testID="apply-leave-button"
        onPress={() => setOpen(true)}
        style={({ pressed }) => [
          styles.fab,
          {
            bottom: bottomChrome + spacing.lg,
            backgroundColor: colors.brandPrimary,
            transform: [{ scale: pressed ? 0.96 : 1 }],
          },
        ]}
      >
        <Ionicons name="add" size={22} color={colors.onBrandPrimary} />
        <T
          variant="bodyMedium"
          color="onBrandPrimary"
          style={{ fontFamily: font.semibold }}
        >
          Apply leave
        </T>
      </Pressable>
      <ApplyLeaveSheet
        visible={open}
        onClose={() => setOpen(false)}
        balance={bal}
      />
    </View>
  );
}

const styles = StyleSheet.create({
  row: { flexDirection: "row", gap: spacing.sm },
  track: { height: 4, borderRadius: 2, overflow: "hidden" },
  fill: { height: 4, borderRadius: 2 },
  between: {
    flexDirection: "row",
    alignItems: "center",
    justifyContent: "space-between",
    gap: spacing.sm,
  },
  comment: { flexDirection: "row", gap: 6, alignItems: "center" },
  fab: {
    position: "absolute",
    right: spacing.lg,
    height: 52,
    paddingHorizontal: spacing.xl,
    borderRadius: radius.pill,
    flexDirection: "row",
    alignItems: "center",
    gap: spacing.sm,
    shadowColor: "#000",
    shadowOpacity: 0.2,
    shadowRadius: 12,
    shadowOffset: { width: 0, height: 4 },
    elevation: 5,
  },
});
