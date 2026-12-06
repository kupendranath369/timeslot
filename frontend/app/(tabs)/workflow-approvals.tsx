import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { RefreshControl, ScrollView, StyleSheet, View } from "react-native";
import { useSafeAreaInsets } from "react-native-safe-area-context";

import { api } from "@/src/api";
import { useAuth } from "@/src/auth";
import { NotificationBell } from "@/src/components/NotificationsSheet";
import { Button, Card, EmptyState, Field, StatusBadge, T } from "@/src/components/ui";
import { fmtShort, roleLabel } from "@/src/format";
import { spacing, useTheme } from "@/src/theme";
import { useToast } from "@/src/toast";

export default function WorkflowApprovalsScreen() {
  const { user } = useAuth();
  const { colors } = useTheme();
  const insets = useSafeAreaInsets();
  const qc = useQueryClient();
  const toast = useToast();
  const [remarksById, setRemarksById] = useState<Record<string, string>>({});

  const role = user?.role ?? "employee";
  const leavesQ = useQuery({
    queryKey: ["wf-leaves-pending", role],
    queryFn: () => api<any[]>("/workflow/leaves/pending"),
  });
  const legacyApprovalsQ = useQuery({
    queryKey: ["legacy-approvals"],
    queryFn: () => api<any>("/approvals"),
    enabled: role === "hod" || role === "manager" || role === "hr_admin" || role === "org_admin",
  });

  const decideLeave = useMutation({
    mutationFn: ({ id, action, remarks }: { id: string; action: "approve" | "recommend" | "reject"; remarks: string }) =>
      api(`/workflow/leaves/${id}/decide`, { method: "POST", body: { action, remarks } }),
    onSuccess: (res: any) => {
      qc.invalidateQueries({ queryKey: ["wf-leaves-pending"] });
      qc.invalidateQueries({ queryKey: ["hod-dash"] });
      qc.invalidateQueries({ queryKey: ["hr-dash"] });
      qc.invalidateQueries({ queryKey: ["principal-dash"] });
      toast(`Updated: ${res.status_label ?? res.status}`);
    },
    onError: (e: any) => toast(e.message ?? "Action failed", "error"),
  });

  const decideReg = useMutation({
    mutationFn: ({ id, action }: { id: string; action: "approve" | "reject" }) =>
      api(`/approvals/regularization/${id}`, { method: "POST", body: { action, comment: "" } }),
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ["legacy-approvals"] });
      toast("Regularisation updated");
    },
    onError: (e: any) => toast(e.message ?? "Action failed", "error"),
  });

  const primaryActionLabel =
    role === "hod" || role === "manager"
      ? "Recommend / Approve"
      : role === "principal"
        ? "Final Approve"
        : "Verify & Approve";
  const primaryActionKey: "recommend" | "approve" = role === "hod" || role === "manager" ? "recommend" : "approve";

  const leaves = leavesQ.data ?? [];
  const regs = legacyApprovalsQ.data?.regularizations ?? [];

  return (
    <View style={{ flex: 1, backgroundColor: colors.surface }} testID="workflow-approvals-screen">
      <View style={[styles.header, { paddingTop: insets.top + spacing.sm, borderBottomColor: colors.divider }]}>
        <View style={{ flex: 1 }}>
          <T variant="caption" color="muted">{roleLabel[role]}</T>
          <T variant="title">Approvals</T>
        </View>
        <NotificationBell />
      </View>

      <ScrollView
        contentContainerStyle={{
          padding: spacing.lg,
          gap: spacing.lg,
          paddingBottom: insets.bottom + spacing.xl,
          maxWidth: 820,
          width: "100%",
          alignSelf: "center",
        }}
        refreshControl={
          <RefreshControl
            refreshing={leavesQ.isRefetching}
            onRefresh={() => {
              leavesQ.refetch();
              legacyApprovalsQ.refetch();
            }}
          />
        }
      >
        <View style={{ gap: spacing.md }}>
          <T variant="h3">Pending Leave Applications ({leaves.length})</T>
          {leaves.length === 0 ? (
            <EmptyState icon="checkmark-done-outline" title="All caught up" subtitle="No leave applications pending your review." />
          ) : (
            leaves.map((lv) => (
              <Card key={lv.id} style={{ gap: spacing.sm }}>
                <View style={styles.rowBetween}>
                  <View style={{ flex: 1 }}>
                    <T variant="bodyMedium">{lv.employee?.name ?? "Employee"} ({lv.employee?.employee_code})</T>
                    <T variant="caption" color="muted">
                      {lv.department} · {lv.leave_type.toUpperCase()} · {lv.days}d ({fmtShort(lv.from_date)} – {fmtShort(lv.to_date)})
                    </T>
                  </View>
                  <StatusBadge status={lv.status_label || lv.status} />
                </View>

                <T variant="body" color="onSurfaceTertiary">{lv.reason}</T>

                {(lv.approval_history ?? []).length > 0 && (
                  <View style={{ gap: 2 }}>
                    <T variant="label">Approval Trail</T>
                    {lv.approval_history.map((h: any, idx: number) => (
                      <T key={idx} variant="caption" color="muted">
                        • {h.actor_name} ({h.actor_role}): {h.action} {h.remarks ? `— "${h.remarks}"` : ""}
                      </T>
                    ))}
                  </View>
                )}

                <Field
                  label="Remarks (optional)"
                  value={remarksById[lv.id] ?? ""}
                  onChangeText={(t) => setRemarksById((prev) => ({ ...prev, [lv.id]: t }))}
                  placeholder="Add review remarks..."
                />
                <View style={{ flexDirection: "row", gap: spacing.sm }}>
                  <Button
                    small
                    title={primaryActionLabel}
                    icon="checkmark-circle-outline"
                    loading={decideLeave.isPending}
                    onPress={() => decideLeave.mutate({ id: lv.id, action: primaryActionKey, remarks: remarksById[lv.id] ?? "" })}
                    style={{ flex: 1 }}
                  />
                  <Button
                    small
                    variant="danger"
                    title="Reject"
                    icon="close-circle-outline"
                    loading={decideLeave.isPending}
                    onPress={() => decideLeave.mutate({ id: lv.id, action: "reject", remarks: remarksById[lv.id] ?? "" })}
                  />
                </View>
              </Card>
            ))
          )}
        </View>

        {regs.length > 0 && (
          <View style={{ gap: spacing.md }}>
            <T variant="h3">Attendance Correction Requests ({regs.length})</T>
            {regs.map((r: any) => (
              <Card key={r.id} style={{ gap: spacing.sm }}>
                <T variant="bodyMedium">{r.employee?.name} · {fmtShort(r.date)}</T>
                <T variant="caption" color="muted">{r.kind} · {r.punch_in} – {r.punch_out}</T>
                <T variant="body" color="onSurfaceTertiary">{r.reason}</T>
                <View style={{ flexDirection: "row", gap: spacing.sm }}>
                  <Button small title="Approve" onPress={() => decideReg.mutate({ id: r.id, action: "approve" })} style={{ flex: 1 }} />
                  <Button small variant="danger" title="Reject" onPress={() => decideReg.mutate({ id: r.id, action: "reject" })} />
                </View>
              </Card>
            ))}
          </View>
        )}
      </ScrollView>
    </View>
  );
}

const styles = StyleSheet.create({
  header: { flexDirection: "row", alignItems: "center", paddingHorizontal: spacing.lg, paddingBottom: spacing.sm, borderBottomWidth: StyleSheet.hairlineWidth },
  rowBetween: { flexDirection: "row", justifyContent: "space-between", alignItems: "flex-start", gap: spacing.sm },
});
