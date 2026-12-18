import { Ionicons } from "@react-native-vector-icons/ionicons";
import { Redirect, router } from "expo-router";
import { useState } from "react";
import { ActivityIndicator, Pressable, StyleSheet, TextInput, View } from "react-native";
import { KeyboardAwareScrollView } from "react-native-keyboard-controller";
import Animated, { FadeInDown } from "react-native-reanimated";
import { useSafeAreaInsets } from "react-native-safe-area-context";

import { useAuth } from "@/src/auth";
import { AquaWave, ClockInLogo } from "@/src/components/BrandMark";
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
      {/* Signature Aqua Crystal Wave in upper-right header */}
      <AquaWave width={260} height={106} />

      <KeyboardAwareScrollView
        bottomOffset={24}
        keyboardShouldPersistTaps="handled"
        contentContainerStyle={{
          paddingTop: insets.top + spacing.xl,
          paddingHorizontal: spacing.xl,
          paddingBottom: insets.bottom + spacing.xxl,
          maxWidth: 440,
          width: "100%",
          alignSelf: "center",
          gap: spacing.xl,
        }}
      >
        {/* Top-left Clock-In Brand Mark */}
        <Animated.View entering={FadeInDown.duration(220)} style={styles.brandRow} testID="login-brand">
          <ClockInLogo size={38} wordmarkSize={22} />
        </Animated.View>

        {/* Welcome Back Heading */}
        <Animated.View entering={FadeInDown.delay(50).duration(220)} style={{ gap: 6, marginTop: spacing.md }}>
          <T variant="display" style={{ color: colors.onSurface, fontSize: 28, letterSpacing: -0.6 }}>
            Welcome back
          </T>
          <T variant="body" color="muted">
            Sign in with your Employee ID or institutional email
          </T>
        </Animated.View>

        {/* Login Form */}
        <Animated.View entering={FadeInDown.delay(90).duration(220)} style={{ gap: spacing.md }}>
          <View style={[styles.inputBox, { backgroundColor: colors.surfaceSecondary, borderColor: colors.border }]}>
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
            <Pressable testID="login-toggle-password" onPress={() => setShowPw((v) => !v)} hitSlop={10}>
              <Ionicons name={showPw ? "eye-off-outline" : "eye-outline"} size={20} color={colors.muted} />
            </Pressable>
          </View>

          <View style={{ alignItems: "flex-start" }}>
            <Pressable testID="go-forgot-password-button" onPress={() => router.push("/forgot-password" as any)} hitSlop={8}>
              <T variant="bodyMedium" color="brandPrimary" style={{ fontSize: 14 }}>
                Forgot password?
              </T>
            </Pressable>
          </View>

          {!!error && (
            <View style={[styles.errorBox, { backgroundColor: colors.errorSoft, borderColor: colors.error }]}>
              <Ionicons name="alert-circle-outline" size={18} color={colors.error} />
              <T variant="body" color="error" style={{ flex: 1 }} testID="login-error">
                {error}
              </T>
            </View>
          )}

          {/* Crystal Blue Primary Sign In Button */}
          <Pressable
            testID="login-submit-button"
            disabled={!employeeId.trim() || !password || busy}
            onPress={handleLogin}
            style={({ pressed }) => [
              styles.signInBtn,
              {
                backgroundColor: colors.brandPrimary,
                opacity: !employeeId.trim() || !password ? 0.5 : pressed ? 0.88 : 1,
                transform: [{ scale: pressed ? 0.99 : 1 }],
              },
            ]}
          >
            {busy ? (
              <ActivityIndicator color={colors.onBrandPrimary} />
            ) : (
              <T variant="h3" color={colors.onBrandPrimary} style={{ fontSize: 16, fontFamily: font.semibold }}>
                Sign in
              </T>
            )}
          </Pressable>

          {/* Outlined Activate Employee Account Button */}
          <Pressable
            testID="go-register-employee-button"
            onPress={() => router.push("/signup")}
            style={({ pressed }) => [
              styles.secondaryBtn,
              {
                borderColor: colors.borderStrong,
                backgroundColor: colors.surfaceSecondary,
                opacity: pressed ? 0.82 : 1,
              },
            ]}
          >
            <T variant="h3" color="brandPrimary" style={{ fontSize: 15, fontFamily: font.semibold }}>
              Activate employee account
            </T>
          </Pressable>
        </Animated.View>
      </KeyboardAwareScrollView>
    </View>
  );
}

const styles = StyleSheet.create({
  brandRow: {
    flexDirection: "row",
    alignItems: "center",
    marginTop: spacing.xs,
  },
  inputBox: {
    flexDirection: "row",
    alignItems: "center",
    gap: 10,
    minHeight: 52,
    borderRadius: radius.md,
    borderWidth: 1,
    paddingHorizontal: 16,
  },
  input: {
    flex: 1,
    fontFamily: font.regular,
    fontSize: 15,
    paddingVertical: 12,
  },
  errorBox: {
    flexDirection: "row",
    alignItems: "center",
    gap: 8,
    padding: 12,
    borderRadius: radius.md,
    borderWidth: 1,
  },
  signInBtn: {
    minHeight: 52,
    borderRadius: radius.md,
    flexDirection: "row",
    alignItems: "center",
    justifyContent: "center",
    gap: 8,
    marginTop: spacing.xs,
  },
  secondaryBtn: {
    minHeight: 52,
    borderRadius: radius.md,
    borderWidth: 1,
    flexDirection: "row",
    alignItems: "center",
    justifyContent: "center",
    gap: 8,
  },
});
