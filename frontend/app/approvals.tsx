import { Ionicons } from "@react-native-vector-icons/ionicons";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import * as Haptics from "expo-haptics";
import { Image } from "expo-image";
import { Redirect } from "expo-router";
import { useState } from "react";
import {
  Platform,
  Pressable,
  RefreshControl,
  ScrollView,
  StyleSheet,
  View,
} from "react-native";
import Animated, { FadeOut, LinearTransition } from "react-native-reanimated";
import { useSafeAreaInsets } from "react-native-safe-area-context";

import { api, authHeaders, fileUrl } from "@/src/api";
import { useAuth } from "@/src/auth";
import { StackHeader } from "@/src/components/StackHeader";
import {
  Avatar,
  Button,
  Card,
  EmptyState,
  ErrorCard,
  Field,
  Segmented,
  Skeleton,
  T,
} from "@/src/components/ui";
import { fmtDay, fmtShort, inr, leaveTypeLabel } from "@/src/format";
import { useToast } from "@/src/toast";
import { radius, spacing, useTheme } from "@/src/theme";

type Seg = "leaves" | "regularizations" | "claims" | "to_pay";

export default function Approvals() {
  const { user, ready } = useAuth();
  const { colors } = useTheme();
  const insets = useSafeAreaInsets();
  const [seg, setSeg] = useState<Seg>("leaves");
  const q = useQuery({
    queryKey: ["approvals"],
    queryFn: () => api<Record<Seg, any[]>>("/approvals"),
    enabled: !!user && user.role !== "employee",
  });
  if (!ready) return <View style={{ flex: 1, backgroundColor: colors.surface }} />;
  if (!user || user.role === "employee") return <Redirect href={user ? "/(tabs)" : "/login"} />;

  const isHr = user.role === "hr_admin";
  const opts: { key: Seg; label: string }[] = [
    {
      key: "leaves",
      label: `Leaves${q.data ? ` ${q.data.leaves.length}` : ""}`,
    },
    {
      key: "regularizations",
      label: `Attend.${q.data ? ` ${q.data.regularizations.length}` : ""}`,
    },
    {
      key: "claims",
      label: `Claims${q.data ? ` ${q.data.claims.length}` : ""}`,
    },
    ...(isHr
      ? [
          {
            key: "to_pay" as Seg,
            label: `Payouts${q.data ? ` ${q.data.to_pay.length}` : ""}`,
          },
        ]
      : []),
  ];
  const items = q.data?.[seg] ?? [];

  return (
    <View
      style={{ flex: 1, backgroundColor: colors.surface }}
      testID="approvals-screen"
    >
      <StackHeader title="Team approvals" />
      <View style={{ padding: spacing.lg, paddingBottom: spacing.sm }}>
        <Segmented
          testID="approvals-segment"
          value={seg}
          onChange={setSeg}
          options={opts}
        />
      </View>
      <ScrollView
        contentContainerStyle={{
          paddingHorizontal: spacing.lg,
          paddingTop: spacing.sm,
          gap: spacing.md,
          paddingBottom: insets.bottom + spacing.xl,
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
          [0, 1, 2].map((i) => <Skeleton key={i} h={150} r={radius.md} />)
        ) : q.isError ? (
          <ErrorCard
            message="Couldn't load approvals"
            onRetry={q.refetch}
            testID="approvals-error"
          />
        ) : items.length === 0 ? (
          <EmptyState
            icon="checkmark-done-circle-outline"
            title="You're all caught up!"
            subtitle="New team requests will show up here."
            testID="approvals-empty"
          />
        ) : (
          items.map((it) => (
            <ApprovalCard key={it.id} item={it} payout={seg === "to_pay"} />
          ))
        )}
      </ScrollView>
    </View>
  );
}

function ApprovalCard({ item, payout }: { item: any; payout: boolean }) {
  const { colors } = useTheme();
  const toast = useToast();
  const qc = useQueryClient();
  const [comment, setComment] = useState("");
  const [showComment, setShowComment] = useState(false);

  const m = useMutation({
    mutationFn: (action: "approve" | "reject" | "pay") =>
      action === "pay"
        ? api(`/claims/${item.id}/pay`, { method: "POST" })
        : api(`/approvals/${item.type}/${item.id}`, {
            body: { action, comment },
          }),
    onSuccess: (_r, action) => {
      if (Platform.OS !== "web") {
        if (action === "reject")
          Haptics.notificationAsync(Haptics.NotificationFeedbackType.Warning);
        else Haptics.impactAsync(Haptics.ImpactFeedbackStyle.Medium);
      }
      toast(
        action === "pay"
          ? "Claim marked as paid"
          : action === "approve"
            ? "Request approved"
            : "Request rejected",
        action === "reject" ? "info" : "success",
      );
      qc.invalidateQueries({ queryKey: ["approvals"] });
      qc.invalidateQueries({ queryKey: ["dashboard"] });
    },
    onError: (e: Error) =>
      toast(e.message || "Unable to process approval", "error"),
  });

  let title = "";
  let detail = "";
  if (item.type === "leave") {
    title = `${leaveTypeLabel[item.leave_type]} leave · ${item.days} day${item.days === 1 ? "" : "s"}`;
    detail =
      item.from_date === item.to_date
        ? fmtDay(item.from_date) + (item.half_day ? " · Half day" : "")
        : `${fmtShort(item.from_date)} → ${fmtShort(item.to_date)}`;
  } else if (item.type === "regularization") {
    title = item.kind === "missed_punch" ? "Missed punch" : "Time correction";
    detail = `${fmtDay(item.date)} · ${item.punch_in} – ${item.punch_out}`;
  } else {
    title = `${item.category} · ${inr(item.amount)}`;
    detail = `${fmtDay(item.date)}${item.description ? ` · ${item.description}` : ""}`;
  }

  return (
    <Animated.View layout={LinearTransition} exiting={FadeOut.duration(200)}>
      <Card style={{ gap: spacing.md }} testID={`approval-card-${item.id}`}>
        <View style={styles.head}>
          <Avatar name={item.employee?.name} size={40} />
          <View style={{ flex: 1 }}>
            <T variant="bodyMedium">{item.employee?.name ?? "Employee"}</T>
            <T variant="caption">{item.employee?.designation}</T>
          </View>
          <T variant="caption">{fmtShort(item.created_at)}</T>
        </View>
        <View style={{ gap: 4 }}>
          <T variant="h3">{title}</T>
          <T variant="caption">{detail}</T>
          {!!item.reason && (
            <T variant="body" color="onSurfaceTertiary">
              “{item.reason}”
            </T>
          )}
        </View>
        {item.receipt_path && (
          <Image
            source={{ uri: fileUrl(item.receipt_path), headers: authHeaders() }}
            style={styles.receipt}
            contentFit="cover"
            testID={`approval-receipt-${item.id}`}
          />
        )}
        {payout ? (
          <Button
            testID={`approval-pay-${item.id}`}
            title={`Mark ${inr(item.amount)} as paid`}
            icon="cash-outline"
            loading={m.isPending}
            onPress={() => m.mutate("pay")}
          />
        ) : (
          <>
            {showComment ? (
              <Field
                label="Comment (optional)"
                testID={`approval-comment-${item.id}`}
                value={comment}
                onChangeText={setComment}
                placeholder="Add a note for the employee"
              />
            ) : (
              <Pressable
                testID={`approval-add-comment-${item.id}`}
                onPress={() => setShowComment(true)}
                style={styles.addComment}
                hitSlop={6}
              >
                <Ionicons
                  name="chatbubble-outline"
                  size={15}
                  color={colors.brandSecondary}
                />
                <T variant="bodyMedium" color="brandSecondary">
                  Add comment
                </T>
              </Pressable>
            )}
            <View style={styles.actions}>
              <Button
                testID={`approval-reject-${item.id}`}
                variant="danger"
                icon="close"
                title="Reject"
                disabled={m.isPending}
                onPress={() => m.mutate("reject")}
                style={{ flex: 1 }}
              />
              <Button
                testID={`approval-approve-${item.id}`}
                icon="checkmark"
                title="Approve"
                loading={m.isPending && m.variables === "approve"}
                disabled={m.isPending}
                onPress={() => m.mutate("approve")}
                style={{ flex: 1 }}
              />
            </View>
          </>
        )}
      </Card>
    </Animated.View>
  );
}

const styles = StyleSheet.create({
  head: { flexDirection: "row", alignItems: "center", gap: spacing.md },
  actions: { flexDirection: "row", gap: spacing.sm },
  addComment: {
    flexDirection: "row",
    alignItems: "center",
    gap: 6,
    alignSelf: "flex-start",
  },
  receipt: { height: 140, borderRadius: radius.md },
});
