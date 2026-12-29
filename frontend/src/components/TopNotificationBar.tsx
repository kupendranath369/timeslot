import { Ionicons } from "@react-native-vector-icons/ionicons";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { router } from "expo-router";
import { useState } from "react";
import { Pressable, StyleSheet, View } from "react-native";
import Animated, { FadeInUp, FadeOutUp } from "react-native-reanimated";
import { useSafeAreaInsets } from "react-native-safe-area-context";

import { api } from "@/src/api";
import { useAuth } from "@/src/auth";
import { T } from "@/src/components/ui";
import { POLL_INTERVAL, QUERY_STALE } from "@/src/query-client";
import { radius, spacing, useTheme } from "@/src/theme";
import { useToastVisible } from "@/src/toast";

export function TopNotificationBar() {
  const { user } = useAuth();
  const { colors } = useTheme();
  const insets = useSafeAreaInsets();
  const qc = useQueryClient();
  const toastVisible = useToastVisible();
  const [dismissedByUser, setDismissedByUser] = useState<{ userId: string | null; ids: string[] }>({
    userId: user?.id ?? null,
    ids: [],
  });
  const dismissedIds = dismissedByUser.userId === (user?.id ?? null) ? dismissedByUser.ids : [];
  const addDismissed = (id: string) => {
    const uid = user?.id ?? null;
    setDismissedByUser((prev) => ({
      userId: uid,
      ids: prev.userId === uid ? [...prev.ids, id] : [id],
    }));
  };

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

  const unreadItems = (q.data?.items ?? []).filter((n: any) => !n.read && !dismissedIds.includes(n.id));
  const latest = unreadItems[0];

  // Queue behind active welcome/status toast so notifications never overlap simultaneously
  if (!user || !latest || toastVisible) return null;

  const handleOpen = () => {
    addDismissed(latest.id);
    markRead.mutate(latest.id);
    if (latest.kind === "leave" || latest.kind === "leave_approval") {
      router.push("/(tabs)/leaves");
    } else if (latest.kind === "announcement") {
      router.push("/(tabs)/announcements");
    } else if (latest.kind === "missed_checkout") {
      router.push((latest.action_link as any) || "/(tabs)/attendance");
    } else if (latest.kind === "shift_change" || latest.kind === "roster_assigned") {
      router.push("/(tabs)?open_shifts=1" as any);
    }
  };

  const handleDismiss = () => {
    addDismissed(latest.id);
    markRead.mutate(latest.id);
  };

  return (
    <Animated.View
      entering={FadeInUp.duration(240)}
      exiting={FadeOutUp.duration(180)}
      style={[
        styles.wrapper,
        {
          backgroundColor: colors.surface,
          paddingTop: Math.max(insets.top, spacing.xs) + 4,
        },
      ]}
      testID="top-notification-bar"
    >
      <View
        style={[
          styles.bar,
          {
            backgroundColor: colors.brandPrimary,
            shadowColor: "#000",
          },
        ]}
      >
        <Pressable onPress={handleOpen} style={styles.contentBtn}>
          <View style={styles.iconCircle}>
            <Ionicons name="notifications" size={16} color={colors.brandPrimary} />
          </View>
          <View style={{ flex: 1, gap: 1 }}>
            <View style={{ flexDirection: "row", alignItems: "center", gap: 6 }}>
              <T variant="bodyMedium" color="#FFFFFF" numberOfLines={1} style={{ flexShrink: 1 }}>
                {latest.title}
              </T>
              {unreadItems.length > 1 && (
                <View style={styles.moreBadge}>
                  <T variant="caption" color="#FFFFFF" style={{ fontSize: 10 }}>
                    +{unreadItems.length - 1}
                  </T>
                </View>
              )}
            </View>
            <T variant="caption" color="rgba(255,255,255,0.9)" numberOfLines={2}>
              {latest.body || latest.message}
            </T>
          </View>
        </Pressable>

        <Pressable
          onPress={handleDismiss}
          hitSlop={10}
          testID="top-notification-dismiss"
          style={styles.closeBtn}
        >
          <Ionicons name="close" size={18} color="#FFFFFF" />
        </Pressable>
      </View>
    </Animated.View>
  );
}

const styles = StyleSheet.create({
  wrapper: {
    width: "100%",
    paddingHorizontal: spacing.md,
    paddingBottom: spacing.xs,
    zIndex: 20,
  },
  bar: {
    maxWidth: 560,
    width: "100%",
    alignSelf: "center",
    borderRadius: radius.lg,
    paddingVertical: 10,
    paddingHorizontal: 12,
    flexDirection: "row",
    alignItems: "center",
    gap: spacing.sm,
    shadowOpacity: 0.22,
    shadowRadius: 10,
    shadowOffset: { width: 0, height: 4 },
    elevation: 8,
  },
  contentBtn: {
    flex: 1,
    flexDirection: "row",
    alignItems: "center",
    gap: spacing.sm,
  },
  iconCircle: {
    width: 30,
    height: 30,
    borderRadius: 15,
    backgroundColor: "#FFFFFF",
    alignItems: "center",
    justifyContent: "center",
  },
  moreBadge: {
    backgroundColor: "rgba(255,255,255,0.25)",
    paddingHorizontal: 6,
    paddingVertical: 1,
    borderRadius: radius.pill,
  },
  closeBtn: {
    padding: 4,
  },
});
