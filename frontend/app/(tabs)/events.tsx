import { Ionicons } from "@react-native-vector-icons/ionicons";
import { useQuery } from "@tanstack/react-query";
import dayjs from "dayjs";
import { RefreshControl, ScrollView, StyleSheet, View } from "react-native";
import { useSafeAreaInsets } from "react-native-safe-area-context";

import { api } from "@/src/api";
import { AquaWave, ClockInLogo } from "@/src/components/BrandMark";
import { NotificationBell } from "@/src/components/NotificationsSheet";
import { Card, EmptyState, Skeleton, StatusBadge, T } from "@/src/components/ui";
import { fmtDate } from "@/src/format";
import { radius, spacing, useTheme } from "@/src/theme";

export default function EventsScreen() {
  const { colors } = useTheme();
  const insets = useSafeAreaInsets();
  const year = dayjs().year();
  const today = dayjs().format("YYYY-MM-DD");

  const holidaysQ = useQuery({
    queryKey: ["holidays", year],
    queryFn: () => api<any[]>(`/holidays?year=${year}`),
  });
  const annsQ = useQuery({
    queryKey: ["announcements"],
    queryFn: () => api<any[]>("/announcements"),
  });

  const upcomingHolidays = (holidaysQ.data ?? []).filter((h) => h.date >= today);
  const pastHolidays = (holidaysQ.data ?? []).filter((h) => h.date < today);
  const eventAnns = (annsQ.data ?? []).filter((a) => (a.tag || "").toLowerCase() === "event");

  return (
    <View style={{ flex: 1, backgroundColor: colors.surface }} testID="events-screen">
      <View style={[styles.header, { paddingTop: insets.top + spacing.sm, borderBottomColor: colors.divider, position: "relative", overflow: "hidden" }]}>
        <AquaWave width={210} height={82} />
        <View style={{ flex: 1, gap: 4, zIndex: 2 }}>
          <ClockInLogo size={26} wordmarkSize={16} />
          <T variant="title">Holidays</T>
        </View>
        <View style={{ zIndex: 2 }}>
          <NotificationBell />
        </View>
      </View>

      <ScrollView
        contentContainerStyle={{
          padding: spacing.lg,
          gap: spacing.lg,
          paddingBottom: insets.bottom + spacing.xl,
          maxWidth: 720,
          width: "100%",
          alignSelf: "center",
        }}
        refreshControl={
          <RefreshControl
            refreshing={holidaysQ.isRefetching || annsQ.isRefetching}
            onRefresh={() => {
              holidaysQ.refetch();
              annsQ.refetch();
            }}
          />
        }
      >
        {eventAnns.length > 0 && (
          <View style={{ gap: spacing.sm }}>
            <T variant="h3">Campus &amp; Organisation Events</T>
            {eventAnns.map((ev) => (
              <Card key={ev.id} style={{ gap: 6, borderWidth: 1, borderColor: colors.border }}>
                <View style={styles.rowBetween}>
                  <View style={{ flexDirection: "row", alignItems: "center", gap: 8, flex: 1 }}>
                    <View style={[styles.iconPill, { backgroundColor: colors.brandTertiary }]}>
                      <Ionicons name="sparkles" size={16} color={colors.brandPrimary} />
                    </View>
                    <T variant="bodyMedium" style={{ flex: 1 }}>{ev.title}</T>
                  </View>
                  <StatusBadge status="Event" />
                </View>
                <T variant="body" color="onSurfaceTertiary">{ev.body}</T>
                <T variant="caption" color="muted">Posted by {ev.posted_by} · {fmtDate(ev.created_at)}</T>
              </Card>
            ))}
          </View>
        )}

        <View style={{ gap: spacing.sm }}>
          <T variant="h3">Upcoming Holidays ({year})</T>
          {holidaysQ.isLoading ? (
            <Skeleton h={100} r={radius.md} />
          ) : upcomingHolidays.length === 0 ? (
            <EmptyState icon="calendar-outline" title="No upcoming holidays" subtitle="Check back later for next year's holiday schedule." />
          ) : (
            upcomingHolidays.map((h) => (
              <Card key={h.id} style={styles.holidayRow}>
                <View style={[styles.dateBox, { backgroundColor: colors.attendancePanel }]}>
                  <T variant="h3" style={{ color: colors.onSurface }}>{dayjs(h.date).format("DD")}</T>
                  <T variant="caption" style={{ color: colors.onSurface }}>{dayjs(h.date).format("MMM")}</T>
                </View>
                <View style={{ flex: 1 }}>
                  <T variant="bodyMedium">{h.name}</T>
                  <T variant="caption" color="muted">{dayjs(h.date).format("dddd, D MMM YYYY")}</T>
                </View>
                <Ionicons name="checkmark" size={20} color={colors.success} />
              </Card>
            ))
          )}
        </View>

        {pastHolidays.length > 0 && (
          <View style={{ gap: spacing.xs }}>
            <T variant="label">Earlier This Year ({pastHolidays.length})</T>
            {pastHolidays.slice(-6).reverse().map((h) => (
              <Card key={h.id} style={[styles.holidayRow, { opacity: 0.7 }]}>
                <T variant="caption" color="muted" style={{ width: 68 }}>{dayjs(h.date).format("D MMM")}</T>
                <T variant="body" style={{ flex: 1 }}>{h.name}</T>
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
  rowBetween: { flexDirection: "row", alignItems: "center", justifyContent: "space-between", gap: spacing.sm },
  iconPill: { width: 32, height: 32, borderRadius: 16, alignItems: "center", justifyContent: "center" },
  holidayRow: { flexDirection: "row", alignItems: "center", gap: spacing.md },
  dateBox: { width: 48, height: 48, borderRadius: radius.md, alignItems: "center", justifyContent: "center" },
});
