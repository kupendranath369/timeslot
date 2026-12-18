import { Ionicons } from "@react-native-vector-icons/ionicons";
import { router } from "expo-router";
import { ReactNode } from "react";
import { Pressable, StyleSheet, View } from "react-native";
import { useSafeAreaInsets } from "react-native-safe-area-context";

import { AquaWave } from "@/src/components/BrandMark";
import { T } from "@/src/components/ui";
import { spacing, useTheme } from "@/src/theme";

export function StackHeader({ title, right }: { title: string; right?: ReactNode }) {
  const insets = useSafeAreaInsets();
  const { colors } = useTheme();
  return (
    <View style={[styles.h, { paddingTop: insets.top + spacing.sm, backgroundColor: colors.surface, borderBottomColor: colors.divider }]}>
      <AquaWave width={180} height={68} />
      <Pressable
        testID="back-button"
        hitSlop={10}
        onPress={() => (router.canGoBack() ? router.back() : router.replace("/(tabs)"))}
        style={[styles.back, { backgroundColor: colors.surfaceSecondary, borderColor: colors.border }]}
      >
        <Ionicons name="chevron-back" size={20} color={colors.onSurface} />
      </Pressable>
      <T variant="h2" style={{ flex: 1, zIndex: 2 }} numberOfLines={1} testID="screen-title">
        {title}
      </T>
      <View style={{ zIndex: 2 }}>{right}</View>
    </View>
  );
}

const styles = StyleSheet.create({
  h: { position: "relative", overflow: "hidden", flexDirection: "row", alignItems: "center", gap: spacing.md, paddingHorizontal: spacing.lg, paddingBottom: spacing.md, borderBottomWidth: 1 },
  back: { width: 40, height: 40, borderRadius: 20, borderWidth: 1, alignItems: "center", justifyContent: "center", zIndex: 2 },
});
