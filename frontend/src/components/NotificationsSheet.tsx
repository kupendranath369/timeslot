import { Ionicons } from "@react-native-vector-icons/ionicons";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import dayjs from "dayjs";
import { useState } from "react";
import { Pressable, StyleSheet, Text, View } from "react-native";
import Svg, { Circle, Path, Rect } from "react-native-svg";

import { api } from "@/src/api";
import { useAuth } from "@/src/auth";
import { Sheet, T } from "@/src/components/ui";
import { POLL_INTERVAL, QUERY_STALE } from "@/src/query-client";
import { serifFont, spacing, useTheme } from "@/src/theme";

function NotificationsBannerIllustration() {
  return (
    <Svg width={68} height={54} viewBox="0 0 68 54" fill="none">
      <Circle cx={34} cy={28} r={22} fill="#C6F0E8" />
      <Path d="M24 31V24C24 18.5 28.5 14 34 14C39.5 14 44 18.5 44 24V31L47 35H21L24 31Z" fill="#9EDFD3" stroke="#0F766E" strokeWidth={1.6} strokeLinejoin="round" />
      <Path d="M31 35C31 36.7 32.3 38 34 38C35.7 38 37 36.7 37 35" stroke="#0F766E" strokeWidth={1.6} strokeLinecap="round" />
      <Rect x={44} y={12} width={10} height={10} rx={5} fill="#2563EB" />
    </Svg>
  );
}

export function NotificationBell() {
  const { user } = useAuth();
  const { colors } = useTheme();
  const qc = useQueryClient();
  const [open, setOpen] = useState(false);

  const q = useQuery({
    queryKey: ["notifications", user?.id ?? null, user?.org_id ?? null],
    queryFn: () => api<{ unread_count: number; items: any[] }>("/notifications"),
    enabled: !!user,
    staleTime: QUERY_STALE.NOTIFICATIONS,
    refetchInterval: POLL_INTERVAL.NOTIFICATIONS,
    refetchIntervalInBackground: false,
    refetchOnWindowFocus: true,
  });

  const markRead = useMutation({
    mutationFn: (id: string) => api(`/notifications/${id}/read`, { method: "POST" }),
    onSuccess: () => qc.invalidateQueries({ queryKey: ["notifications"] }),
  });

  const markAll = useMutation({
    mutationFn: () => api("/notifications/read-all", { method: "POST" }),
    onSuccess: () => qc.invalidateQueries({ queryKey: ["notifications"] }),
  });

  const unread = q.data?.unread_count ?? 0;
  const items = q.data?.items ?? [];

  return (
    <>
      <Pressable
        onPress={() => {
          setOpen(true);
          q.refetch();
        }}
        testID="notifications-bell-btn"
        style={[styles.bellBtn, { backgroundColor: "#FFFFFF", borderColor: "#E2E8F0" }]}
      >
        <Ionicons name="notifications-outline" size={20} color="#0F172A" />
        {unread > 0 && (
          <View style={[styles.badge, { backgroundColor: "#2563EB" }]}>
            <T variant="caption" color="#FFFFFF" style={{ fontSize: 10, lineHeight: 12 }}>
              {unread > 9 ? "9+" : unread}
            </T>
          </View>
        )}
      </Pressable>

      <Sheet
        visible={open}
        onClose={() => setOpen(false)}
        title="Notifications"
        testID="notifications-sheet"
        footer={
          unread > 0 ? (
            <Pressable
              testID="notifications-mark-all-btn"
              disabled={markAll.isPending}
              onPress={() => markAll.mutate()}
              style={({ pressed }) => [
                styles.outlineBtn,
                { opacity: pressed || markAll.isPending ? 0.75 : 1 },
              ]}
            >
              <Ionicons name="checkmark-done-outline" size={18} color="#2563EB" />
              <Text style={{ fontFamily: serifFont, fontSize: 15, fontWeight: "700", color: "#2563EB" }}>
                Mark All as Read
              </Text>
            </Pressable>
          ) : undefined
        }
      >
        {/* Light Aqua Illustrated Header Banner */}
        <View style={styles.aquaBanner} testID="notifications-aqua-banner">
          <View style={{ flex: 1, gap: 4 }}>
            <Text style={{ fontFamily: serifFont, fontSize: 19, fontWeight: "700", color: "#0F172A" }}>
              Alerts &amp; Updates
            </Text>
            <Text style={{ fontFamily: serifFont, fontSize: 14, color: "#475569" }}>
              {unread > 0
                ? `${unread} unread notification${unread === 1 ? "" : "s"}`
                : "You are all caught up"}
            </Text>
          </View>
          <NotificationsBannerIllustration />
        </View>

        {items.length === 0 ? (
          <View style={styles.emptyCard} testID="notifications-empty">
            <Ionicons name="notifications-off-outline" size={28} color="#2563EB" />
            <Text style={{ fontFamily: serifFont, fontSize: 16, fontWeight: "700", color: "#0F172A" }}>
              No Notifications Yet
            </Text>
            <Text style={{ fontFamily: serifFont, fontSize: 14, color: colors.muted, textAlign: "center" }}>
              Leave updates, approvals, and institutional announcements will appear here.
            </Text>
          </View>
        ) : (
          <View style={{ gap: spacing.sm }}>
            {items.map((n) => (
              <Pressable
                key={n.id}
                testID={`notification-card-${n.id}`}
                onPress={() => !n.read && markRead.mutate(n.id)}
                style={[
                  styles.item,
                  {
                    backgroundColor: "#FFFFFF",
                    borderColor: n.read ? "#E2E8F0" : "#93C5FD",
                  },
                ]}
              >
                <View style={styles.iconCircle}>
                  <Ionicons name="notifications-outline" size={18} color="#2563EB" />
                </View>
                <View style={{ flex: 1, gap: 4 }}>
                  <View style={{ flexDirection: "row", alignItems: "center", justifyContent: "space-between", gap: 8 }}>
                    <Text
                      numberOfLines={2}
                      style={{
                        fontFamily: serifFont,
                        fontSize: 15,
                        fontWeight: "700",
                        color: "#0F172A",
                        flex: 1,
                      }}
                    >
                      {n.title}
                    </Text>
                    {!n.read && <View style={styles.unreadDot} />}
                  </View>
                  <Text style={{ fontFamily: serifFont, fontSize: 14, color: "#475569", lineHeight: 20 }}>
                    {n.body}
                  </Text>
                  <Text style={{ fontFamily: serifFont, fontSize: 12, color: "#64748B" }}>
                    {n.created_at ? dayjs(n.created_at).format("DD MMM YYYY, h:mm A") : ""}
                  </Text>
                </View>
              </Pressable>
            ))}
          </View>
        )}
      </Sheet>
    </>
  );
}

const styles = StyleSheet.create({
  bellBtn: {
    width: 40,
    height: 40,
    borderRadius: 20,
    borderWidth: 1,
    alignItems: "center",
    justifyContent: "center",
  },
  badge: {
    position: "absolute",
    top: -2,
    right: -2,
    minWidth: 18,
    height: 18,
    borderRadius: 9,
    alignItems: "center",
    justifyContent: "center",
    paddingHorizontal: 4,
  },
  aquaBanner: {
    backgroundColor: "#DDF8F5",
    borderColor: "#C5ECE5",
    borderWidth: 1,
    borderRadius: 16,
    paddingHorizontal: spacing.md,
    paddingVertical: 14,
    flexDirection: "row",
    alignItems: "center",
    gap: spacing.md,
  },
  emptyCard: {
    backgroundColor: "#FFFFFF",
    borderColor: "#E2E8F0",
    borderWidth: 1,
    borderRadius: 16,
    padding: spacing.xl,
    alignItems: "center",
    gap: 8,
  },
  item: {
    padding: spacing.md,
    borderRadius: 14,
    borderWidth: 1,
    flexDirection: "row",
    alignItems: "flex-start",
    gap: spacing.sm + 2,
  },
  iconCircle: {
    width: 36,
    height: 36,
    borderRadius: 10,
    backgroundColor: "#EFF6FF",
    alignItems: "center",
    justifyContent: "center",
    marginTop: 2,
  },
  unreadDot: {
    width: 8,
    height: 8,
    borderRadius: 4,
    backgroundColor: "#2563EB",
  },
  outlineBtn: {
    minHeight: 46,
    borderRadius: 12,
    borderWidth: 1.5,
    borderColor: "#2563EB",
    backgroundColor: "#FFFFFF",
    flexDirection: "row",
    alignItems: "center",
    justifyContent: "center",
    gap: 8,
  },
});
