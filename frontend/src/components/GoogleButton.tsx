import { Ionicons } from "@react-native-vector-icons/ionicons";
import { ActivityIndicator, Pressable, StyleSheet, Text } from "react-native";

import { useAuth } from "@/src/auth";
import { font, radius, spacing, useTheme } from "@/src/theme";

export function GoogleButton({ label = "Continue with Google", testID = "google-signin-button" }: { label?: string; testID?: string }) {
  const { googleSignIn, googleBusy, googleEnabled } = useAuth();
  const { colors } = useTheme();
  if (!googleEnabled) return null;
  return (
    <Pressable
      testID={testID}
      onPress={googleSignIn}
      disabled={googleBusy}
      style={({ pressed }) => [styles.btn, { backgroundColor: colors.surface, borderColor: colors.border, opacity: pressed ? 0.8 : 1 }]}
    >
      {googleBusy ? (
        <ActivityIndicator color={colors.onSurface} />
      ) : (
        <>
          {/* Google brand colour stays the same in light and dark */}
          <Ionicons name="logo-google" size={18} color="#EA4335" />
          <Text style={[styles.text, { color: colors.onSurface }]}>{label}</Text>
        </>
      )}
    </Pressable>
  );
}

const styles = StyleSheet.create({
  btn: { minHeight: 50, borderRadius: radius.md, borderWidth: 1, flexDirection: "row", alignItems: "center", justifyContent: "center", gap: spacing.sm },
  text: { fontFamily: font.semibold, fontSize: 15 },
});
