import { Ionicons } from "@react-native-vector-icons/ionicons";
import { useQuery } from "@tanstack/react-query";
import dayjs from "dayjs";
import { Redirect } from "expo-router";
import { useState } from "react";
import { RefreshControl, ScrollView, StyleSheet, View } from "react-native";
import Animated, { FadeInDown } from "react-native-reanimated";
import { useSafeAreaInsets } from "react-native-safe-area-context";

import { api } from "@/src/api";
import { useAuth } from "@/src/auth";
import { StackHeader } from "@/src/components/StackHeader";
import { Avatar, Card, ChipRow, EmptyState, ErrorCard, IconName, Skeleton, T } from "@/src/components/ui";
import { fmtShort, fmtTime, leaveTypeLabel } from "@/src/format";
import { radius, spacing, ThemeColors, useTheme } from "@/src/theme";

type Status = "in_office" | "wfh" | "late" | "on_leave" | "not_in" | "off";
type Member = {
  id: string;
  name: string;
  email: string;
  designation: string;
  office: string;
  status: Status;
  punch_in: string | null;
  punch_out: string | null;
  leave_type: string | null;
  leave_to: string | null;
  holiday: string | null;
};
type Board = { date: string; counts: Record<Status, number>; members: Member[] };

const META: Record<Status, { label: string; color: keyof ThemeColors; icon: IconName }> = {
  in_office: { label: "In office", color: "present", icon: "business" },
  wfh: { label: "WFH", color: "wfh", icon: "home" },
  late: { label: "Late", color: "late", icon: "alarm" },
  on_leave: { label: "On leave", color: "leave", icon: "airplane" },
  not_in: { label: "Not in", color: "absent", icon: "time" },
  off: { label: "Holiday", color: "muted", icon: "sunny" },
};

type Filter = "all" | Status;

export default function Team() {
  const { user, ready } = useAuth();
  const { colors } = useTheme();
  const insets = useSafeAreaInsets();
  const [filter, setFilter] = useState<Filter>("all");
  const q = useQuery({
    queryKey: ["team-today"],
    queryFn: () => api<Board>("/team/today"),
    enabled: !!user && user.role !== "employee",
    refetchInterval: 60000,
  });
  if (!ready) return <View style={{ flex: 1, backgroundColor: colors.surface }} />;
  if (!user || user.role === "employee") return <Redirect href={user ? "/(tabs)" : "/login"} />;

  const members = (q.data?.members ?? []).filter((m) => filter === "all" || m.status === filter);
  const c = q.data?.counts;

  return (
    <View style={{ flex: 1, backgroundColor: colors.surface }} testID="team-screen">
      <StackHeader title="Team today" />
      <View style={styles.chips}>
        <ChipRow
          testID="team-filter"
          value={filter}
          onChange={setFilter}
          options={[
            { key: "all", label: `All${q.data ? ` ${q.data.members.length}` : ""}` },
            ...(["in_office", "wfh", "late", "on_leave", "not_in", "off"] as Status[]).map((s) => ({
              key: s,
              label: `${META[s].label}${c ? ` ${c[s]}` : ""}`,
            })),
          ]}
        />
      </View>
      <ScrollView
        contentContainerStyle={{ padding: spacing.lg, paddingTop: spacing.sm, gap: spacing.sm, paddingBottom: insets.bottom + spacing.xl }}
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
          <>
            <Skeleton h={88} r={radius.md} />
            {[0, 1, 2].map((i) => (
              <Skeleton key={i} h={68} r={radius.md} />
            ))}
          </>
        ) : q.isError ? (
          <ErrorCard message="Couldn't load your team" onRetry={() => q.refetch()} testID="team-error" />
        ) : (
          <>
            <Card style={{ gap: spacing.md }} testID="team-summary">
              <T variant="caption">{dayjs(q.data!.date).format("dddd, D MMM")} · updates every minute</T>
              <View style={styles.summary}>
                {(["in_office", "wfh", "late", "on_leave", "not_in", "off"] as Status[]).map((s) => (
                  <View key={s} style={styles.sumItem} testID={`team-count-${s}`}>
                    <T variant="title" color={META[s].color}>
                      {c?.[s] ?? 0}
                    </T>
                    <T variant="caption" numberOfLines={1}>
                      {META[s].label}
                    </T>
                  </View>
                ))}
              </View>
            </Card>
            {members.length === 0 ? (
              <EmptyState
                icon="people-outline"
                title={filter === "all" ? "No team members yet" : `No one is ${META[filter as Status].label.toLowerCase()}`}
                subtitle={filter === "all" ? "People reporting to you will appear here." : undefined}
                testID="team-empty"
              />
            ) : (
              members.map((m, i) => <MemberRow key={m.id} m={m} index={i} />)
            )}
          </>
        )}
      </ScrollView>
    </View>
  );
}

function MemberRow({ m, index }: { m: Member; index: number }) {
  const { colors } = useTheme();
  const meta = META[m.status];
  const tint = colors[meta.color] as string;
  let detail = "";
  if (m.status === "on_leave") detail = `${leaveTypeLabel[m.leave_type ?? ""] ?? ""} leave · back after ${fmtShort(m.leave_to)}`;
  else if (m.status === "off") detail = m.holiday ?? "Weekly off";
  else if (m.punch_in) detail = `In ${fmtTime(m.punch_in)}${m.punch_out ? ` · Out ${fmtTime(m.punch_out)}` : " · on shift"}`;
  else detail = "No punch yet";
  return (
    <Animated.View entering={FadeInDown.delay(Math.min(index, 8) * 40).duration(250)}>
      <Card style={styles.row} testID={`team-member-${m.id}`}>
        <Avatar name={m.name} email={m.email} size={44} />
        <View style={{ flex: 1, gap: 2 }}>
          <T variant="bodyMedium" numberOfLines={1}>
            {m.name}
          </T>
          <T variant="caption" numberOfLines={1}>
            {m.designation} · {m.office}
          </T>
          <T variant="caption" color="onSurfaceTertiary" numberOfLines={1}>
            {detail}
          </T>
        </View>
        <View style={[styles.pill, { borderColor: tint }]} testID={`team-status-${m.id}`}>
          <Ionicons name={meta.icon} size={12} color={tint} />
          <T variant="caption" color={tint}>
            {meta.label}
          </T>
        </View>
      </Card>
    </Animated.View>
  );
}

const styles = StyleSheet.create({
  chips: { height: 56, justifyContent: "center", paddingHorizontal: spacing.lg },
  summary: { flexDirection: "row", justifyContent: "space-between" },
  sumItem: { alignItems: "center", flex: 1 },
  row: { flexDirection: "row", alignItems: "center", gap: spacing.md, paddingVertical: spacing.md },
  pill: { flexDirection: "row", alignItems: "center", gap: 4, paddingHorizontal: spacing.sm, height: 26, borderRadius: radius.pill, borderWidth: 1 },
});
