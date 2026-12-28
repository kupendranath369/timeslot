import { Ionicons } from "@react-native-vector-icons/ionicons";
import { useQuery } from "@tanstack/react-query";
import dayjs from "dayjs";
import { useMemo, useState } from "react";
import { RefreshControl, ScrollView, StyleSheet, Text, View } from "react-native";
import { useSafeAreaInsets } from "react-native-safe-area-context";

import { api } from "@/src/api";
import { MonthGrid, MonthNav } from "@/src/components/calendar";
import { NotificationBell } from "@/src/components/NotificationsSheet";
import { AuthenticatedHeader } from "@/src/components/OrgBrandingHeader";
import { Card, EmptyState, Skeleton, StatusBadge } from "@/src/components/ui";
import { fmtDate } from "@/src/format";
import { radius, serifFont, spacing, useTheme } from "@/src/theme";

export default function EventsScreen() {
  const { colors } = useTheme();
  const insets = useSafeAreaInsets();
  const today = dayjs().format("YYYY-MM-DD");
  const [month, setMonth] = useState(() => dayjs().format("YYYY-MM"));
  const [selectedDate, setSelectedDate] = useState<string>(() => today);
  const year = Number(month.slice(0, 4));

  const holidaysQ = useQuery({
    queryKey: ["holidays", year],
    queryFn: () => api<any[]>(`/holidays?year=${year}`),
  });
  const annsQ = useQuery({
    queryKey: ["announcements"],
    queryFn: () => api<any[]>("/announcements"),
  });

  const allHolidays = useMemo(() => holidaysQ.data ?? [], [holidaysQ.data]);
  const holidayByDate = useMemo(() => {
    const map: Record<string, any> = {};
    allHolidays.forEach((h) => {
      if (h?.date) map[h.date] = h;
    });
    return map;
  }, [allHolidays]);

  const upcomingHolidays = allHolidays.filter((h) => h.date >= today);
  const pastHolidays = allHolidays.filter((h) => h.date < today);
  const eventAnns = (annsQ.data ?? []).filter((a) => (a.tag || "").toLowerCase() === "event");

  const activeSelectedDate = selectedDate.startsWith(month)
    ? selectedDate
    : month === today.slice(0, 7)
      ? today
      : `${month}-01`;
  const selectedHoliday = holidayByDate[activeSelectedDate] ?? null;
  const selectedIsWeeklyOff = dayjs(activeSelectedDate).day() === 0;

  const dayStyle = (d: string) => {
    if (holidayByDate[d]) {
      return { bg: "#FEF3C7", fg: "#92400E", dot: "#F59E0B" };
    }
    if (dayjs(d).day() === 0) {
      return { bg: "#F1F5F9", fg: "#64748B", dot: "#94A3B8" };
    }
    return undefined;
  };

  return (
    <View style={{ flex: 1, backgroundColor: colors.surface }} testID="events-screen">
      <AuthenticatedHeader title="Holidays" right={<NotificationBell />} />

      <ScrollView
        contentContainerStyle={{
          padding: spacing.lg,
          gap: spacing.lg,
          paddingBottom: insets.bottom + spacing.xxl,
          maxWidth: 760,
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
        {/* Dedicated Holiday Calendar */}
        <Card
          style={{ gap: spacing.md, backgroundColor: "#FFFFFF", borderRadius: 18 }}
          testID="holiday-calendar-card"
        >
          <MonthNav
            month={month}
            serif
            onChange={(nextM) => {
              setMonth(nextM);
              setSelectedDate(nextM === today.slice(0, 7) ? today : `${nextM}-01`);
            }}
            testID="holiday-month"
          />
          {holidaysQ.isLoading ? (
            <Skeleton h={240} r={radius.md} />
          ) : (
            <MonthGrid
              month={month}
              serif
              selected={activeSelectedDate}
              dayStyle={dayStyle}
              onSelect={setSelectedDate}
              testID="holiday-calendar"
            />
          )}
          <View style={styles.legend}>
            <View style={styles.legendItem}>
              <View style={[styles.legendDot, { backgroundColor: "#F59E0B" }]} />
              <Text style={{ fontFamily: serifFont, fontSize: 13, color: colors.muted }}>Holiday</Text>
            </View>
            <View style={styles.legendItem}>
              <View style={[styles.legendDot, { backgroundColor: "#2563EB" }]} />
              <Text style={{ fontFamily: serifFont, fontSize: 13, color: colors.muted }}>Selected</Text>
            </View>
            <View style={styles.legendItem}>
              <View style={[styles.legendDot, { backgroundColor: "#94A3B8" }]} />
              <Text style={{ fontFamily: serifFont, fontSize: 13, color: colors.muted }}>Weekly Off</Text>
            </View>
          </View>
        </Card>

        {/* Selected Date Detail Card */}
        <View
          testID="holiday-selected-detail"
          style={{
            backgroundColor: selectedHoliday ? "#FEF3C7" : "#DDF8F5",
            borderColor: selectedHoliday ? "#FDE68A" : "#B8E4DC",
            borderWidth: 1,
            borderRadius: 16,
            padding: spacing.md,
            flexDirection: "row",
            alignItems: "center",
            gap: spacing.md,
          }}
        >
          <View
            style={{
              width: 44,
              height: 44,
              borderRadius: 12,
              backgroundColor: "#FFFFFF",
              alignItems: "center",
              justifyContent: "center",
            }}
          >
            <Ionicons
              name={selectedHoliday ? "sunny-outline" : selectedIsWeeklyOff ? "moon-outline" : "calendar-outline"}
              size={22}
              color={selectedHoliday ? "#D97706" : selectedIsWeeklyOff ? "#64748B" : "#2563EB"}
            />
          </View>
          <View style={{ flex: 1, gap: 2 }}>
            <Text style={{ fontFamily: serifFont, fontSize: 16, fontWeight: "700", color: colors.onSurface }}>
              {selectedHoliday
                ? selectedHoliday.name
                : selectedIsWeeklyOff
                  ? "Weekly Off"
                  : "Working Day"}
            </Text>
            <Text style={{ fontFamily: serifFont, fontSize: 13, color: colors.muted }}>
              {dayjs(activeSelectedDate).format("dddd, D MMMM YYYY")}
              {selectedHoliday?.category || selectedHoliday?.type
                ? ` · ${selectedHoliday.category || selectedHoliday.type}`
                : ""}
            </Text>
          </View>
        </View>

        {/* Upcoming Holidays */}
        <View style={{ gap: spacing.sm }} testID="upcoming-holidays-section">
          <Text style={{ fontFamily: serifFont, fontSize: 20, fontWeight: "700", color: colors.onSurface }}>
            Upcoming Holidays ({year})
          </Text>
          {holidaysQ.isLoading ? (
            <Skeleton h={96} r={16} />
          ) : upcomingHolidays.length === 0 ? (
            <EmptyState
              icon="sunny-outline"
              title="No upcoming holidays"
              subtitle={`No remaining holidays listed for ${year}.`}
            />
          ) : (
            upcomingHolidays.map((h) => (
              <Card
                key={h.id ?? h.date}
                style={[styles.holidayRow, { borderRadius: 16, backgroundColor: "#FFFFFF" }]}
                testID={`holiday-item-${h.date}`}
              >
                <View style={[styles.dateBox, { backgroundColor: "#FEF3C7" }]}>
                  <Text style={{ fontFamily: serifFont, fontSize: 18, fontWeight: "700", color: "#92400E" }}>
                    {dayjs(h.date).format("DD")}
                  </Text>
                  <Text style={{ fontFamily: serifFont, fontSize: 11, fontWeight: "700", color: "#B45309" }}>
                    {dayjs(h.date).format("MMM")}
                  </Text>
                </View>
                <View style={{ flex: 1, gap: 2 }}>
                  <Text style={{ fontFamily: serifFont, fontSize: 16, fontWeight: "700", color: colors.onSurface }}>
                    {h.name}
                  </Text>
                  <Text style={{ fontFamily: serifFont, fontSize: 13, color: colors.muted }}>
                    {dayjs(h.date).format("dddd, D MMMM YYYY")}
                  </Text>
                </View>
                {(h.category || h.type) ? (
                  <View style={{ backgroundColor: "#FFF3D6", paddingHorizontal: 10, paddingVertical: 4, borderRadius: 999 }}>
                    <Text style={{ fontFamily: serifFont, fontSize: 12, fontWeight: "700", color: "#B45309" }}>
                      {h.category || h.type}
                    </Text>
                  </View>
                ) : (
                  <Ionicons name="sunny-outline" size={20} color="#D97706" />
                )}
              </Card>
            ))
          )}
        </View>

        {pastHolidays.length > 0 && (
          <View style={{ gap: spacing.xs }}>
            <Text style={{ fontFamily: serifFont, fontSize: 16, fontWeight: "700", color: colors.muted }}>
              Earlier in {year} ({pastHolidays.length})
            </Text>
            {pastHolidays.slice(-6).reverse().map((h) => (
              <Card key={h.id ?? h.date} style={[styles.holidayRow, { opacity: 0.75, borderRadius: 14 }]}>
                <Text style={{ fontFamily: serifFont, fontSize: 13, color: colors.muted, width: 72 }}>
                  {dayjs(h.date).format("D MMM")}
                </Text>
                <Text style={{ fontFamily: serifFont, fontSize: 15, color: colors.onSurface, flex: 1 }}>
                  {h.name}
                </Text>
              </Card>
            ))}
          </View>
        )}

        {eventAnns.length > 0 && (
          <View style={{ gap: spacing.sm }}>
            <Text style={{ fontFamily: serifFont, fontSize: 20, fontWeight: "700", color: colors.onSurface }}>
              Campus &amp; Organisation Events
            </Text>
            {eventAnns.map((ev) => (
              <Card key={ev.id} style={{ gap: 6, borderRadius: 16, backgroundColor: "#FFFFFF" }}>
                <View style={styles.rowBetween}>
                  <View style={{ flexDirection: "row", alignItems: "center", gap: 8, flex: 1 }}>
                    <View style={[styles.iconPill, { backgroundColor: "#DDF0FF" }]}>
                      <Ionicons name="sparkles-outline" size={16} color={colors.brandPrimary} />
                    </View>
                    <Text style={{ fontFamily: serifFont, fontSize: 16, fontWeight: "700", color: colors.onSurface, flex: 1 }}>
                      {ev.title}
                    </Text>
                  </View>
                  <StatusBadge status="Event" />
                </View>
                <Text style={{ fontFamily: serifFont, fontSize: 14, color: colors.onSurfaceTertiary }}>{ev.body}</Text>
                <Text style={{ fontFamily: serifFont, fontSize: 12, color: colors.muted }}>
                  {ev.posted_by ? `Posted by ${ev.posted_by} · ` : ""}
                  {fmtDate(ev.created_at)}
                </Text>
              </Card>
            ))}
          </View>
        )}
      </ScrollView>
    </View>
  );
}

const styles = StyleSheet.create({
  legend: { flexDirection: "row", flexWrap: "wrap", gap: spacing.md },
  legendItem: { flexDirection: "row", alignItems: "center", gap: 6 },
  legendDot: { width: 10, height: 10, borderRadius: 5 },
  rowBetween: { flexDirection: "row", alignItems: "center", justifyContent: "space-between", gap: spacing.sm },
  iconPill: { width: 32, height: 32, borderRadius: 16, alignItems: "center", justifyContent: "center" },
  holidayRow: { flexDirection: "row", alignItems: "center", gap: spacing.md },
  dateBox: { width: 48, height: 48, borderRadius: 12, alignItems: "center", justifyContent: "center" },
});
