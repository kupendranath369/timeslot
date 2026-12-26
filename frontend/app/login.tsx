import { Ionicons } from "@react-native-vector-icons/ionicons";
import { Redirect, router } from "expo-router";
import { useState } from "react";
import { ActivityIndicator, Platform, Pressable, StyleSheet, TextInput, View } from "react-native";
import { KeyboardAwareScrollView } from "react-native-keyboard-controller";
import Animated, { FadeInDown } from "react-native-reanimated";
import { useSafeAreaInsets } from "react-native-safe-area-context";

import { useAuth } from "@/src/auth";
import { AquaWave, ClockInLogo } from "@/src/components/BrandMark";
import { T } from "@/src/components/ui";
import { font, radius, shadows, spacing, useBreakpoint, useTheme } from "@/src/theme";
import { useToast } from "@/src/toast";

export default function Login() {
  const { user, login } = useAuth();
  const { colors } = useTheme();
  const { isMobile } = useBreakpoint();
  const insets = useSafeAreaInsets();
  const toast = useToast();
  const [employeeId, setEmployeeId] = useState("");
  const [orgCode, setOrgCode] = useState("");
  const [needOrgCode, setNeedOrgCode] = useState(false);
  const [password, setPassword] = useState("");
  const [showPw, setShowPw] = useState(false);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const [focusedField, setFocusedField] = useState<"employeeId" | "orgCode" | "password" | null>(null);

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
      {/* Responsive Aqua Crystal Wave anchored cleanly in upper-right */}
      <AquaWave />

      <KeyboardAwareScrollView
        bottomOffset={24}
        keyboardShouldPersistTaps="handled"
        contentContainerStyle={{
          flexGrow: 1,
          justifyContent: isMobile ? "flex-start" : "center",
          paddingTop: isMobile ? insets.top + spacing.xl : spacing.xxl,
          paddingHorizontal: spacing.xl,
          paddingBottom: insets.bottom + spacing.xxl,
        }}
      >
        <View
          style={[
            styles.formContainer,
            !isMobile && [
              styles.desktopCard,
              {
                backgroundColor: colors.surfaceSecondary,
                borderColor: colors.border,
              },
            ],
          ]}
        >
          {/* Clock-In Brand Logo Mark (slightly enlarged for clear identity) */}
          <Animated.View entering={FadeInDown.duration(200)} style={styles.brandRow} testID="login-brand">
            <ClockInLogo size={isMobile ? 42 : 46} wordmarkSize={isMobile ? 24 : 26} />
          </Animated.View>

          {/* Welcome Back Heading */}
          <Animated.View entering={FadeInDown.delay(40).duration(200)} style={{ gap: 6 }}>
            <T variant="display" style={{ color: colors.onSurface, fontSize: 28, letterSpacing: -0.6 }}>
              Welcome back
            </T>
            <T variant="body" color="muted">
              Sign in with your Employee ID or institutional email
            </T>
          </Animated.View>

          {/* Login Form */}
          <Animated.View entering={FadeInDown.delay(80).duration(200)} style={{ gap: spacing.md }}>
            <View
              style={[
                styles.inputBox,
                {
                  backgroundColor: "#FFFFFF",
                  borderColor: focusedField === "employeeId" ? colors.brandPrimary : colors.border,
                },
                focusedField === "employeeId" && styles.inputBoxFocused,
              ]}
            >
              <TextInput
                testID="login-email-input"
                value={employeeId}
                onChangeText={setEmployeeId}
                onFocus={() => setFocusedField("employeeId")}
                onBlur={() => setFocusedField((f) => (f === "employeeId" ? null : f))}
                autoCapitalize="none"
                placeholder="Employee ID"
                placeholderTextColor={colors.muted}
                style={[styles.input, { color: colors.onSurface }]}
              />
            </View>

            {needOrgCode && (
              <View
                style={[
                  styles.inputBox,
                  {
                    backgroundColor: "#FFFFFF",
                    borderColor: focusedField === "orgCode" ? colors.brandPrimary : colors.border,
                  },
                  focusedField === "orgCode" && styles.inputBoxFocused,
                ]}
              >
                <TextInput
                  testID="login-org-code-input"
                  value={orgCode}
                  onChangeText={setOrgCode}
                  onFocus={() => setFocusedField("orgCode")}
                  onBlur={() => setFocusedField((f) => (f === "orgCode" ? null : f))}
                  autoCapitalize="characters"
                  placeholder="Organisation Code"
                  placeholderTextColor={colors.muted}
                  style={[styles.input, { color: colors.onSurface }]}
                />
              </View>
            )}

            <View
              style={[
                styles.inputBox,
                {
                  backgroundColor: "#FFFFFF",
                  borderColor: focusedField === "password" ? colors.brandPrimary : colors.border,
                },
                focusedField === "password" && styles.inputBoxFocused,
              ]}
            >
              <TextInput
                testID="login-password-input"
                value={password}
                onChangeText={setPassword}
                onFocus={() => setFocusedField("password")}
                onBlur={() => setFocusedField((f) => (f === "password" ? null : f))}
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
        </View>
      </KeyboardAwareScrollView>
    </View>
  );
}

const styles = StyleSheet.create({
  formContainer: {
    maxWidth: 440,
    width: "100%",
    alignSelf: "center",
    gap: spacing.xl,
  },
  desktopCard: {
    padding: spacing.xxl,
    borderRadius: radius.xl,
    borderWidth: 1,
    ...shadows.elevated,
  },
  brandRow: {
    flexDirection: "row",
    alignItems: "center",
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
  inputBoxFocused: {
    ...(Platform.OS === "web" ? ({ boxShadow: "0 0 0 2px rgba(2, 132, 199, 0.16)" } as any) : {}),
  },
  input: {
    flex: 1,
    fontFamily: font.regular,
    fontSize: 15,
    paddingVertical: 12,
    backgroundColor: "transparent",
    ...(Platform.OS === "web" ? ({ outline: "none", outlineStyle: "none", outlineWidth: 0, boxShadow: "none", borderWidth: 0 } as any) : {}),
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
