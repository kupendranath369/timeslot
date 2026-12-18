import { Ionicons } from "@react-native-vector-icons/ionicons";
import { router } from "expo-router";
import { ReactNode } from "react";
import { Pressable, StyleSheet, Text, View } from "react-native";
import { useSafeAreaInsets } from "react-native-safe-area-context";

import { useAuth } from "@/src/auth";
import { AquaWave, ClockInLogo } from "@/src/components/BrandMark";
import { Avatar } from "@/src/components/ui";
import { font, spacing, useTheme } from "@/src/theme";

export { AquaWave, ClockInLogo };

/**
 * Shared Aqua Crystal top brand header matching all 6 reference screens:
 * Clock-In logo left · subtle AquaWave upper-right · optional notification bell & circular avatar right.
 */
export function AquaBrandHeader({
  showAvatar = true,
  showNotifications = false,
  unreadCount = 0,
  onPressNotifications,
  rightSlot,
}: {
  showAvatar?: boolean;
  showNotifications?: boolean;
  unreadCount?: number;
  onPressNotifications?: () => void;
  rightSlot?: ReactNode;
}) {
  const { user } = useAuth();
  const { colors } = useTheme();
  const insets = useSafeAreaInsets();

  return (
    <View
      style={[
        styles.headerWrap,
        {
          paddingTop: insets.top + spacing.sm,
          backgroundColor: colors.surface,
        },
      ]}
    >
      <AquaWave />
      <View style={styles.headerInner}>
        <ClockInLogo size={32} wordmarkSize={19} />
        <View style={styles.headerRight}>
          {showNotifications && onPressNotifications && (
            <Pressable
              testID="header-notifications-button"
              onPress={onPressNotifications}
              hitSlop={8}
              style={({ pressed }) => [
                styles.bellBtn,
                {
                  backgroundColor: colors.surfaceSecondary,
                  borderColor: colors.border,
                  opacity: pressed ? 0.75 : 1,
                },
              ]}
            >
              <Ionicons name="notifications-outline" size={20} color={colors.onSurface} />
              {unreadCount > 0 && (
                <View style={[styles.bellDot, { backgroundColor: colors.error, borderColor: colors.surface }]}>
                  <Text style={styles.bellDotText}>{unreadCount > 9 ? "9+" : unreadCount}</Text>
                </View>
              )}
            </Pressable>
          )}
          {rightSlot}
          {showAvatar && user && (
            <Pressable
              testID="header-profile-button"
              onPress={() => router.push("/profile")}
              hitSlop={6}
              style={styles.avatarRing}
            >
              <Avatar name={user.name} email={user.email} photoUrl={user.profile_photo_url} size={38} />
            </Pressable>
          )}
        </View>
      </View>
    </View>
  );
}

const styles = StyleSheet.create({
  headerWrap: {
    position: "relative",
    overflow: "hidden",
    paddingHorizontal: spacing.lg,
    paddingBottom: spacing.sm,
  },
  headerInner: {
    flexDirection: "row",
    alignItems: "center",
    justifyContent: "space-between",
    minHeight: 44,
    zIndex: 2,
  },
  headerRight: {
    flexDirection: "row",
    alignItems: "center",
    gap: spacing.sm,
  },
  bellBtn: {
    width: 40,
    height: 40,
    borderRadius: 20,
    borderWidth: 1,
    alignItems: "center",
    justifyContent: "center",
  },
  bellDot: {
    position: "absolute",
    top: -2,
    right: -2,
    minWidth: 17,
    height: 17,
    borderRadius: 9,
    paddingHorizontal: 3,
    alignItems: "center",
    justifyContent: "center",
    borderWidth: 1.5,
  },
  bellDotText: {
    color: "#FFFFFF",
    fontFamily: font.bold,
    fontSize: 9,
  },
  avatarRing: {
    borderRadius: 999,
    padding: 1.5,
    backgroundColor: "#FFFFFF",
  },
});
