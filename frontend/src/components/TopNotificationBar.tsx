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
import { radius, spacing, useTheme } from "@/src/theme";

export function TopNotificationBar() {
  const { user } = useAuth();
  const { colors } = useTheme();
  const insets = useSafeAreaInsets();
  const qc = useQueryClient();
  const [dismissedIds, setDismissedIds] = useState<string[]>([]);

  const q = useQuery({
    queryKey: ["notifications"],
    queryFn: () => api<{ unread_count: number; items: any[] }>("/notifications"),
    enabled: !!user,
    refetchInterval: 10000,
  });

  const markRead = useMutation({
    mutationFn: (id: string) => api(`/notifications/${id}/read`, { method: "POST" }),
    onSuccess: () => qc.invalidateQueries({ queryKey: ["notifications"] }),
  });

  const unreadItems = (q.data?.items ?? []).filter((n: any) => !n.read && !dismissedIds.includes(n.id));
  const latest = unreadItems[0];

  if (!user || !latest) return null;

  const handleOpen = () => {
    setDismissedIds((prev) => [...prev, latest.id]);
    markRead.mutate(latest.id);
    if (latest.kind === "leave" || latest.kind === "leave_approval") {
      router.push("/(tabs)/leaves");
    } else if (latest.kind === "announcement") {
      router.push("/(tabs)/announcements");
    }
  };

  const handleDismiss = () => {
    setDismissedIds((prev) => [...prev, latest.id]);
    markRead.mutate(latest.id);
  };

  return (
    <Animated.View
      entering={FadeInUp.duration(240)}
      exiting={FadeOutUp.duration(180)}
      style={[
        styles.wrapper,
        { paddingTop: Math.max(insets.top, spacing.xs) + 4 },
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
              {latest.body}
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
    position: "absolute",
    top: 0,
    left: 0,
    right: 0,
    zIndex: 1000,
    paddingHorizontal: spacing.md,
    pointerEvents: "box-none",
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
