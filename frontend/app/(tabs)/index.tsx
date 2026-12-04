import { Ionicons } from "@react-native-vector-icons/ionicons";
import dayjs from "dayjs";
import { router } from "expo-router";
import { useEffect, useState } from "react";
import { RefreshControl, ScrollView, StyleSheet, View } from "react-native";
import Animated, { FadeInDown } from "react-native-reanimated";
import { useSafeAreaInsets } from "react-native-safe-area-context";

import { useDashboard } from "@/src/hooks";
import { PunchCard } from "@/src/components/PunchCard";
import {
  Card,
  ErrorCard,
  SectionTitle,
  Skeleton,
  T,
  TabHeader,
} from "@/src/components/ui";
import { fmtShort, greeting, inr, roleLabel } from "@/src/format";
import { usesNativeTabs } from "@/src/navigation";
import { radius, spacing, useTheme } from "@/src/theme";

export default function Home() {
  const { colors } = useTheme();
  const insets = useSafeAreaInsets();
  const bottomChrome = usesNativeTabs ? insets.bottom : 0;
  const q = useDashboard();
  const [clock, setClock] = useState(dayjs());
  useEffect(() => {
    const t = setInterval(() => setClock(dayjs()), 30000);
    return () => clearInterval(t);
  }, []);

  const d = q.data;
  const first = d?.user?.name?.split(" ")[0];
  const bal = d?.leave_balance ?? {};

  return (
    <View
      style={{ flex: 1, backgroundColor: colors.surface }}
      testID="home-screen"
    >
      <TabHeader
        title={first ? `${greeting()}, ${first}` : greeting()}
        subtitle={`${clock.format("dddd, D MMM · h:mm A")}${d ? ` · ${roleLabel[d.user.role]}` : ""}`}
        approvals={d?.approvals_pending}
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
            }}
            tintColor={colors.brandSecondary}
          />
        }
      >
        {q.isLoading ? (
          <View style={{ gap: spacing.lg }} testID="home-skeleton">
            <Skeleton h={380} r={radius.md} />
            <View style={{ flexDirection: "row", gap: spacing.sm }}>
              <Skeleton h={88} r={radius.md} w="31%" />
              <Skeleton h={88} r={radius.md} w="31%" />
              <Skeleton h={88} r={radius.md} w="31%" />
            </View>
            <Skeleton h={120} r={radius.md} />
          </View>
        ) : q.isError ? (
          <ErrorCard
            message="Unable to load dashboard"
            onRetry={q.refetch}
            testID="home-error"
          />
        ) : (
          <>
            <Animated.View entering={FadeInDown.duration(350)}>
              <PunchCard
                key={d.today?.id ?? "none"}
                today={d.today}
                office={d.office}
                settings={d.settings}
              />
            </Animated.View>

            <Animated.View
              entering={FadeInDown.delay(80).duration(350)}
              style={{ gap: spacing.sm }}
            >
              <SectionTitle
                title="Leave balance"
                action="Apply"
                onAction={() => router.push("/(tabs)/leaves")}
                testID="home-apply-leave-link"
              />
              <View style={styles.row}>
                {(
                  [
                    ["casual", "Casual", "sunny-outline"],
                    ["sick", "Sick", "medkit-outline"],
                    ["earned", "Earned", "trophy-outline"],
                  ] as const
                ).map(([k, label, icon]) => (
                  <Card
                    key={k}
                    style={styles.balance}
                    testID={`home-balance-${k}`}
                    onPress={() => router.push("/(tabs)/leaves")}
                  >
                    <Ionicons
                      name={icon}
                      size={18}
                      color={colors.brandSecondary}
                    />
                    <T variant="title" style={{ marginTop: spacing.sm }}>
                      {bal[k] ?? 0}
                    </T>
                    <T variant="caption">{label}</T>
                  </Card>
                ))}
              </View>
            </Animated.View>

            <Animated.View
              entering={FadeInDown.delay(140).duration(350)}
              style={styles.row}
            >
              <Card
                style={{ flex: 1, gap: 4 }}
                testID="home-pending-card"
                onPress={() => router.push("/(tabs)/leaves")}
              >
                <View
                  style={[styles.icon, { backgroundColor: colors.warningSoft }]}
                >
                  <Ionicons
                    name="hourglass-outline"
                    size={18}
                    color={colors.warning}
                  />
                </View>
                <T variant="title" testID="home-pending-count">
                  {d.my_pending}
                </T>
                <T variant="caption">My pending requests</T>
              </Card>
              <Card
                style={{ flex: 1, gap: 4 }}
                testID="home-payslip-card"
                onPress={() => router.push("/(tabs)/pay")}
              >
                <View
                  style={[
                    styles.icon,
                    { backgroundColor: colors.brandTertiary },
                  ]}
                >
                  <Ionicons
                    name="wallet-outline"
                    size={18}
                    color={colors.onBrandTertiary}
                  />
                </View>
                <T variant="h2" numberOfLines={1}>
                  {d.latest_payslip ? inr(d.latest_payslip.net_pay) : "—"}
                </T>
                <T variant="caption" numberOfLines={1}>
                  {d.latest_payslip
                    ? `Net pay · ${d.latest_payslip.month_label}`
                    : "No payslips yet"}
                </T>
              </Card>
            </Animated.View>

            {d.approvals_pending > 0 && (
              <Card
                testID="home-approvals-card"
                onPress={() => router.push("/approvals")}
                style={[
                  styles.approvals,
                  { backgroundColor: colors.brandPrimary },
                ]}
              >
                <Ionicons
                  name="checkmark-done-circle"
                  size={28}
                  color={colors.onBrandPrimary}
                />
                <View style={{ flex: 1 }}>
                  <T variant="h3" color="onBrandPrimary">
                    {d.approvals_pending} team request
                    {d.approvals_pending === 1 ? "" : "s"} waiting
                  </T>
                  <T
                    variant="caption"
                    color="onBrandPrimary"
                    style={{ opacity: 0.8 }}
                  >
                    Leaves, regularizations & claims
                  </T>
                </View>
                <Ionicons
                  name="chevron-forward"
                  size={20}
                  color={colors.onBrandPrimary}
                />
              </Card>
            )}

            {d.user.role !== "employee" && (
              <Card
                testID="home-team-card"
                onPress={() => router.push("/team")}
                style={styles.approvals}
              >
                <View
                  style={[styles.icon, { backgroundColor: colors.infoSoft, marginBottom: 0 }]}
                >
                  <Ionicons name="people" size={18} color={colors.info} />
                </View>
                <View style={{ flex: 1 }}>
                  <T variant="h3">Team today</T>
                  <T variant="caption">
                    Who&apos;s in office, WFH, late or on leave
                  </T>
                </View>
                <Ionicons name="chevron-forward" size={20} color={colors.muted} />
              </Card>
            )}

            <Animated.View
              entering={FadeInDown.delay(200).duration(350)}
              style={{ gap: spacing.sm }}
            >
              <SectionTitle title="Announcements" />
              {d.announcements.length === 0 && (
                <T variant="body" color="muted">
                  No announcements yet.
                </T>
              )}
              {d.announcements.map((a: any) => (
                <Card
                  key={a.id}
                  style={{ gap: 6 }}
                  testID={`announcement-${a.id}`}
                >
                  <View style={styles.annHead}>
                    <View
                      style={[styles.tag, { backgroundColor: colors.infoSoft }]}
                    >
                      <T variant="caption" color="info">
                        {a.tag}
                      </T>
                    </View>
                    <T variant="caption">{fmtShort(a.created_at)}</T>
                  </View>
                  <T variant="h3">{a.title}</T>
                  <T variant="body" color="onSurfaceTertiary">
                    {a.body}
                  </T>
                </Card>
              ))}
            </Animated.View>
          </>
        )}
      </ScrollView>
    </View>
  );
}

const styles = StyleSheet.create({
  row: { flexDirection: "row", gap: spacing.sm },
  balance: { flex: 1, padding: spacing.md },
  icon: {
    width: 32,
    height: 32,
    borderRadius: 16,
    alignItems: "center",
    justifyContent: "center",
    marginBottom: spacing.xs,
  },
  approvals: { flexDirection: "row", alignItems: "center", gap: spacing.md },
  annHead: {
    flexDirection: "row",
    justifyContent: "space-between",
    alignItems: "center",
  },
  tag: {
    paddingHorizontal: spacing.sm,
    height: 22,
    borderRadius: radius.pill,
    justifyContent: "center",
  },
});
