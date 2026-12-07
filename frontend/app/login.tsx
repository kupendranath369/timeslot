import { Ionicons } from "@react-native-vector-icons/ionicons";
import { useQuery } from "@tanstack/react-query";
import { LinearGradient } from "expo-linear-gradient";
import { Redirect, router } from "expo-router";
import { useState } from "react";
import { ActivityIndicator, Pressable, StyleSheet, TextInput, View } from "react-native";
import { KeyboardAwareScrollView } from "react-native-keyboard-controller";
import Animated, { FadeInDown } from "react-native-reanimated";
import { useSafeAreaInsets } from "react-native-safe-area-context";

import { api } from "@/src/api";
import { useAuth } from "@/src/auth";
import { GoogleButton } from "@/src/components/GoogleButton";
import { Avatar, T } from "@/src/components/ui";
import { font, radius, spacing, useTheme } from "@/src/theme";
import { useToast } from "@/src/toast";

type Demo = {
  email: string;
  password: string;
  role: string;
  label: string;
  name: string;
  designation: string;
};

export default function Login() {
  const { user, login, authError, googleEnabled } = useAuth();
  const { colors } = useTheme();
  const insets = useSafeAreaInsets();
  const toast = useToast();
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [showPw, setShowPw] = useState(false);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState<string | null>(null);
  const demos = useQuery({
    queryKey: ["demo-accounts"],
    queryFn: () => api<Demo[]>("/auth/demo-accounts"),
  });

  if (user) return <Redirect href={user.role === "super_admin" ? "/super-admin" : "/(tabs)"} />;

  async function signIn(e: string, p: string, key: string) {
    setError("");
    setBusy(key);
    try {
      const u = await login(e.trim(), p);
      toast(`Welcome back, ${u.name.split(" ")[0]}!`);
      router.replace(u.role === "super_admin" ? "/super-admin" : "/(tabs)");
    } catch (err: any) {
      setError(err.message);
    } finally {
      setBusy(null);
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
            Employee &amp; Faculty App
          </T>
        </Animated.View>

        {/* Login Card / Inputs */}
        <Animated.View entering={FadeInDown.delay(80).duration(350)} style={{ gap: spacing.md }}>
          <View style={[styles.inputBox, { backgroundColor: colors.surfaceSecondary, borderColor: colors.border }]}>
            <Ionicons name="person-outline" size={20} color={colors.muted} />
            <TextInput
              testID="login-email-input"
              value={email}
              onChangeText={setEmail}
              autoCapitalize="none"
              keyboardType="email-address"
              placeholder="Employee ID / Email"
              placeholderTextColor={colors.muted}
              style={[styles.input, { color: colors.onSurface }]}
            />
          </View>

          <View style={[styles.inputBox, { backgroundColor: colors.surfaceSecondary, borderColor: colors.border }]}>
            <Ionicons name="lock-closed-outline" size={20} color={colors.muted} />
            <TextInput
              testID="login-password-input"
              value={password}
              onChangeText={setPassword}
              secureTextEntry={!showPw}
              placeholder="Password"
              placeholderTextColor={colors.muted}
              onSubmitEditing={() => email && password && signIn(email, password, "form")}
              style={[styles.input, { color: colors.onSurface }]}
            />
            <Pressable onPress={() => setShowPw((v) => !v)} hitSlop={8}>
              <Ionicons name={showPw ? "eye-off-outline" : "eye-outline"} size={20} color={colors.muted} />
            </Pressable>
          </View>

          <View style={{ alignItems: "flex-end" }}>
            <Pressable onPress={() => toast("Contact HR or use Create account to reset access")}>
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

          {/* Saffron Sign In Button */}
          <Pressable
            testID="login-submit-button"
            disabled={!email || !password || busy === "form"}
            onPress={() => signIn(email, password, "form")}
            style={({ pressed }) => [
              styles.signInBtn,
              {
                backgroundColor: colors.saffron,
                opacity: !email || !password ? 0.55 : pressed ? 0.88 : 1,
              },
            ]}
          >
            {busy === "form" ? (
              <ActivityIndicator color="#FFFFFF" />
            ) : (
              <>
                <T variant="h3" color="#FFFFFF">
                  Sign In
                </T>
                <Ionicons name="arrow-forward" size={18} color="#FFFFFF" />
              </>
            )}
          </Pressable>

          {googleEnabled && (
            <>
              <View style={styles.divider}>
                <View style={[styles.line, { backgroundColor: colors.divider }]} />
                <T variant="caption" color="muted">
                  or
                </T>
                <View style={[styles.line, { backgroundColor: colors.divider }]} />
              </View>

              <GoogleButton />
            </>
          )}

          {!!authError && (
            <T variant="bodyMedium" color="error" testID="login-google-error">
              {authError}
            </T>
          )}

          <Pressable
            testID="go-signup-button"
            onPress={() => router.push("/signup")}
            style={styles.signupLink}
            hitSlop={6}
          >
            <T variant="body" color="muted">
              New to Clock-In?
            </T>
            <T variant="bodyMedium" color="brandPrimary">
              Create account / Join Org
            </T>
          </Pressable>

          <Pressable
            testID="go-register-org-button"
            onPress={() => router.push("/register-org")}
            style={styles.signupLink}
            hitSlop={6}
          >
            <T variant="body" color="muted">
              New institution or company?
            </T>
            <T variant="bodyMedium" color="brandPrimary">
              Register Organisation
            </T>
          </Pressable>

          {/* Role-Based Demo Logins (Sunrise Institute of Technology + Super Admin) */}
          {(demos.data ?? []).length > 0 && (
            <View style={{ gap: spacing.xs, marginTop: spacing.xs }}>
              <T variant="label" style={{ textAlign: "center" }}>
                Demo Accounts (Sunrise Institute of Technology)
              </T>
              {(demos.data ?? []).map((d) => (
                  <Pressable
                    key={d.email}
                    testID={`quick-login-${d.role}`}
                    onPress={() => signIn(d.email, d.password, d.role)}
                    style={({ pressed }) => [
                      styles.demo,
                      {
                        backgroundColor: colors.surfaceSecondary,
                        borderColor: colors.border,
                        opacity: pressed ? 0.85 : 1,
                      },
                    ]}
                  >
                    <Avatar name={d.name} email={d.email} size={40} />
                    <View style={{ flex: 1 }}>
                      <T variant="bodyMedium">{d.name}</T>
                      <T variant="caption" color="muted">
                        {d.designation || d.label} · {d.email}
                      </T>
                    </View>
                    {busy === d.role ? (
                      <ActivityIndicator color={colors.brandPrimary} />
                    ) : (
                      <Ionicons name="arrow-forward-circle" size={24} color={colors.brandPrimary} />
                    )}
                  </Pressable>
                ))}
            </View>
          )}
        </Animated.View>
      </KeyboardAwareScrollView>
    </View>
  );
}

const styles = StyleSheet.create({
  waveWrap: { position: "absolute", top: 0, left: 0, right: 0, height: 180, overflow: "hidden" },
  waveTop: { position: "absolute", top: -40, left: -40, width: 320, height: 150, borderRadius: 90, transform: [{ rotate: "-10deg" }] },
  waveGreen: { position: "absolute", top: -20, right: -40, width: 320, height: 160, borderRadius: 90, transform: [{ rotate: "12deg" }] },
  brandBlock: { alignItems: "center", gap: 6, marginTop: spacing.md },
  logoIcon: {
    width: 68,
    height: 68,
    borderRadius: 18,
    overflow: "hidden",
    backgroundColor: "#FFFFFF",
    borderWidth: 2,
    borderColor: "#1D8A56",
    shadowColor: "#0F2942",
    shadowOpacity: 0.08,
    shadowRadius: 10,
    shadowOffset: { width: 0, height: 4 },
    elevation: 3,
    marginBottom: 4,
  },
  logoTopBar: { height: 20, backgroundColor: "#E88C43" },
  logoBody: { flex: 1, alignItems: "center", justifyContent: "center", backgroundColor: "#FFFFFF" },
  inputBox: {
    flexDirection: "row",
    alignItems: "center",
    gap: spacing.sm,
    borderWidth: 1,
    borderRadius: radius.md,
    paddingHorizontal: spacing.md,
    minHeight: 52,
  },
  input: { flex: 1, fontFamily: font.regular, fontSize: 15, paddingVertical: 12 },
  signInBtn: {
    minHeight: 52,
    borderRadius: radius.md,
    flexDirection: "row",
    alignItems: "center",
    justifyContent: "center",
    gap: 8,
    shadowColor: "#E88C43",
    shadowOpacity: 0.28,
    shadowRadius: 8,
    shadowOffset: { width: 0, height: 4 },
    elevation: 3,
  },
  divider: { flexDirection: "row", alignItems: "center", gap: spacing.sm, marginVertical: 2 },
  line: { flex: 1, height: StyleSheet.hairlineWidth },
  signupLink: { flexDirection: "row", justifyContent: "center", gap: 6, paddingVertical: 6 },
  demo: {
    flexDirection: "row",
    alignItems: "center",
    gap: spacing.md,
    padding: spacing.md,
    borderRadius: radius.md,
    borderWidth: 1,
  },
});
