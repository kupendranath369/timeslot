import { Ionicons } from "@react-native-vector-icons/ionicons";
import { LinearGradient } from "expo-linear-gradient";
import { Redirect, router } from "expo-router";
import { useState } from "react";
import { ActivityIndicator, Pressable, StyleSheet, TextInput, View } from "react-native";
import { KeyboardAwareScrollView } from "react-native-keyboard-controller";
import Animated, { FadeInDown } from "react-native-reanimated";
import { useSafeAreaInsets } from "react-native-safe-area-context";

import { useAuth } from "@/src/auth";
import { T } from "@/src/components/ui";
import { font, radius, spacing, useTheme } from "@/src/theme";
import { useToast } from "@/src/toast";

export default function Login() {
  const { user, login } = useAuth();
  const { colors } = useTheme();
  const insets = useSafeAreaInsets();
  const toast = useToast();
  const [employeeId, setEmployeeId] = useState("");
  const [orgCode, setOrgCode] = useState("");
  const [needOrgCode, setNeedOrgCode] = useState(false);
  const [password, setPassword] = useState("");
  const [showPw, setShowPw] = useState(false);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);

  if (user) return <Redirect href={user.role === "super_admin" ? "/super-admin" : "/(tabs)"} />;

  async function handleLogin() {
    if (!employeeId.trim() || !password) return;
    setError("");
    setBusy(true);
    try {
      const u = await login(employeeId.trim(), password, needOrgCode ? orgCode.trim() : undefined);
      toast(`Welcome back, ${u.name.split(" ")[0]}!`);
      router.replace(u.role === "super_admin" ? "/super-admin" : "/(tabs)");
    } catch (err: any) {
      const msg = String(err?.message ?? "Incorrect Employee ID or password");
      if (err?.data?.require_org_code || msg.toLowerCase().includes("organisation code")) {
        setNeedOrgCode(true);
      }
      setError(msg);
    } finally {
      setBusy(false);
    }
  }

  return (
    <View style={{ flex: 1, backgroundColor: colors.surface }} testID="login-screen">
      {/* Top Tricolour Wave Accent */}
      <View style={styles.waveWrap} pointerEvents="none">
        <LinearGradient
          colors={["#F39C52", "#FDE7D2", "rgba(250,251,249,0)"]}
          start={{ x: 0, y: 0 }}
          end={{ x: 1, y: 1 }}
          style={styles.waveTop}
        />
        <LinearGradient
          colors={["rgba(29,138,86,0.22)", "rgba(29,138,86,0.04)", "rgba(250,251,249,0)"]}
          start={{ x: 1, y: 0 }}
          end={{ x: 0.2, y: 1 }}
          style={styles.waveGreen}
        />
      </View>

      <KeyboardAwareScrollView
        bottomOffset={24}
        keyboardShouldPersistTaps="handled"
        contentContainerStyle={{
          paddingTop: insets.top + spacing.xxl,
          paddingHorizontal: spacing.xl,
          paddingBottom: insets.bottom + spacing.xl,
          maxWidth: 460,
          width: "100%",
          alignSelf: "center",
          gap: spacing.lg,
        }}
      >
        {/* Brand Logo Mark */}
        <Animated.View entering={FadeInDown.duration(350)} style={styles.brandBlock}>
          <View style={styles.logoIcon}>
            <View style={styles.logoTopBar} />
            <View style={styles.logoBody}>
              <Ionicons name="checkmark" size={32} color="#1D8A56" />
            </View>
          </View>
          <T variant="display" style={{ color: colors.onSurface, fontSize: 34 }} testID="login-brand">
            Clock-In
          </T>
          <T variant="body" color="muted">
            Employee &amp; Faculty Login
          </T>
        </Animated.View>

        {/* Employee Login Form */}
        <Animated.View entering={FadeInDown.delay(80).duration(350)} style={{ gap: spacing.md }}>
          <View style={[styles.inputBox, { backgroundColor: colors.surfaceSecondary, borderColor: colors.border }]}>
            <Ionicons name="id-card-outline" size={20} color={colors.muted} />
            <TextInput
              testID="login-email-input"
              value={employeeId}
              onChangeText={setEmployeeId}
              autoCapitalize="none"
              placeholder="Employee ID"
              placeholderTextColor={colors.muted}
              style={[styles.input, { color: colors.onSurface }]}
            />
          </View>

          {needOrgCode && (
            <View style={[styles.inputBox, { backgroundColor: colors.surfaceSecondary, borderColor: colors.border }]}>
              <Ionicons name="business-outline" size={20} color={colors.muted} />
              <TextInput
                testID="login-org-code-input"
                value={orgCode}
                onChangeText={setOrgCode}
                autoCapitalize="characters"
                placeholder="Organisation Code"
                placeholderTextColor={colors.muted}
                style={[styles.input, { color: colors.onSurface }]}
              />
            </View>
          )}

          <View style={[styles.inputBox, { backgroundColor: colors.surfaceSecondary, borderColor: colors.border }]}>
            <Ionicons name="lock-closed-outline" size={20} color={colors.muted} />
            <TextInput
              testID="login-password-input"
              value={password}
              onChangeText={setPassword}
              secureTextEntry={!showPw}
              placeholder="Password"
              placeholderTextColor={colors.muted}
              onSubmitEditing={handleLogin}
              style={[styles.input, { color: colors.onSurface }]}
            />
            <Pressable testID="login-toggle-password" onPress={() => setShowPw((v) => !v)} hitSlop={8}>
              <Ionicons name={showPw ? "eye-off-outline" : "eye-outline"} size={20} color={colors.muted} />
            </Pressable>
          </View>

          <View style={{ alignItems: "flex-end" }}>
            <Pressable testID="go-forgot-password-button" onPress={() => router.push("/forgot-password" as any)}>
              <T variant="caption" color="brandPrimary" style={{ fontFamily: font.semibold }}>
                Forgot Password?
              </T>
            </Pressable>
          </View>

          {!!error && (
            <T variant="bodyMedium" color="error" testID="login-error">
              {error}
            </T>
          )}

          {/* Saffron Login Button */}
          <Pressable
            testID="login-submit-button"
            disabled={!employeeId.trim() || !password || busy}
            onPress={handleLogin}
            style={({ pressed }) => [
              styles.signInBtn,
              {
                backgroundColor: colors.saffron,
                opacity: !employeeId.trim() || !password ? 0.55 : pressed ? 0.88 : 1,
              },
            ]}
          >
            {busy ? (
              <ActivityIndicator color="#FFFFFF" />
            ) : (
              <>
                <T variant="h3" color="#FFFFFF">
                  Login
                </T>
                <Ionicons name="arrow-forward" size={18} color="#FFFFFF" />
              </>
            )}
          </Pressable>

          {/* Register Employee Button */}
          <Pressable
            testID="go-register-employee-button"
            onPress={() => router.push("/signup")}
            style={[styles.secondaryBtn, { borderColor: colors.border, backgroundColor: colors.surfaceSecondary }]}
          >
            <Ionicons name="person-add-outline" size={18} color={colors.brandPrimary} />
            <T variant="bodyMedium" color="brandPrimary">
              Register Employee
            </T>
          </Pressable>
        </Animated.View>
      </KeyboardAwareScrollView>
    </View>
  );
}

const styles = StyleSheet.create({
  waveWrap: {
    position: "absolute",
    top: 0,
    left: 0,
    right: 0,
    height: 220,
    overflow: "hidden",
  },
  waveTop: {
    position: "absolute",
    top: -60,
    left: -40,
    right: -40,
    height: 180,
    borderBottomLeftRadius: 160,
    borderBottomRightRadius: 220,
    transform: [{ rotate: "-4deg" }],
  },
  waveGreen: {
    position: "absolute",
    top: -30,
    right: -60,
    width: "85%",
    height: 170,
    borderBottomLeftRadius: 180,
    transform: [{ rotate: "6deg" }],
  },
  brandBlock: {
    alignItems: "center",
    gap: 8,
    marginTop: spacing.xl,
    marginBottom: spacing.md,
  },
  logoIcon: {
    width: 68,
    height: 68,
    borderRadius: 18,
    backgroundColor: "#FFFFFF",
    overflow: "hidden",
    borderWidth: 1,
    borderColor: "#E2E8F0",
    shadowColor: "#0F2942",
    shadowOpacity: 0.08,
    shadowRadius: 12,
    shadowOffset: { width: 0, height: 4 },
    elevation: 3,
    marginBottom: 4,
  },
  logoTopBar: {
    height: 14,
    backgroundColor: "#E88C43",
  },
  logoBody: {
    flex: 1,
    alignItems: "center",
    justifyContent: "center",
  },
  inputBox: {
    flexDirection: "row",
    alignItems: "center",
    gap: spacing.sm,
    borderWidth: 1,
    borderRadius: radius.md,
    paddingHorizontal: spacing.md,
    minHeight: 54,
  },
  input: {
    flex: 1,
    fontSize: 15,
    fontFamily: font.regular,
    paddingVertical: 12,
  },
  signInBtn: {
    flexDirection: "row",
    alignItems: "center",
    justifyContent: "center",
    gap: spacing.sm,
    minHeight: 54,
    borderRadius: radius.md,
    shadowColor: "#E88C43",
    shadowOpacity: 0.25,
    shadowRadius: 10,
    shadowOffset: { width: 0, height: 4 },
    elevation: 2,
  },
  secondaryBtn: {
    flexDirection: "row",
    alignItems: "center",
    justifyContent: "center",
    gap: spacing.sm,
    minHeight: 48,
    borderRadius: radius.md,
    borderWidth: 1,
    marginTop: spacing.xs,
  },
});
