import { Ionicons } from "@react-native-vector-icons/ionicons";
import { useQuery } from "@tanstack/react-query";
import { Image } from "expo-image";
import { LinearGradient } from "expo-linear-gradient";
import { Redirect, router } from "expo-router";
import { useState } from "react";
import { ActivityIndicator, Pressable, StyleSheet, View } from "react-native";
import { KeyboardAwareScrollView } from "react-native-keyboard-controller";
import Animated, { FadeInDown } from "react-native-reanimated";
import { useSafeAreaInsets } from "react-native-safe-area-context";

import { api } from "@/src/api";
import { useAuth } from "@/src/auth";
import { GoogleButton } from "@/src/components/GoogleButton";
import { Avatar, Button, Field, T } from "@/src/components/ui";
import { radius, spacing, useTheme } from "@/src/theme";
import { useToast } from "@/src/toast";

type Demo = {
  email: string;
  password: string;
  role: string;
  label: string;
  name: string;
  designation: string;
};

const HERO =
  "https://images.unsplash.com/photo-1576731753569-3e93a228048c?w=1200&q=70";
const ROLE_ICON: Record<
  string,
  "person-outline" | "people-outline" | "shield-checkmark-outline"
> = {
  employee: "person-outline",
  manager: "people-outline",
  hr_admin: "shield-checkmark-outline",
};

export default function Login() {
  const { user, login, authError } = useAuth();
  const { colors } = useTheme();
  const insets = useSafeAreaInsets();
  const toast = useToast();
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [error, setError] = useState("");
  const [busy, setBusy] = useState<string | null>(null);
  const demos = useQuery({
    queryKey: ["demo-accounts"],
    queryFn: () => api<Demo[]>("/auth/demo-accounts"),
  });

  if (user) return <Redirect href="/(tabs)" />;

  async function signIn(e: string, p: string, key: string) {
    setError("");
    setBusy(key);
    try {
      const u = await login(e.trim(), p);
      toast(`Welcome back, ${u.name.split(" ")[0]}!`);
      router.replace("/(tabs)");
    } catch (err: any) {
      setError(err.message);
    } finally {
      setBusy(null);
    }
  }

  return (
    <View style={{ flex: 1, backgroundColor: colors.surface }}>
      <KeyboardAwareScrollView
        bottomOffset={24}
        keyboardShouldPersistTaps="handled"
        contentContainerStyle={{ paddingBottom: insets.bottom + spacing.xl }}
      >
        <View style={styles.hero}>
          <Image
            source={{ uri: HERO }}
            style={StyleSheet.absoluteFill}
            contentFit="cover"
            transition={300}
          />
          <LinearGradient
            colors={["rgba(8,28,21,0.15)", "rgba(8,28,21,0.92)"]}
            style={StyleSheet.absoluteFill}
          />
          <View
            style={[
              styles.heroContent,
              { paddingTop: insets.top + spacing.xl },
            ]}
          >
            <View
              style={[styles.logo, { backgroundColor: colors.brandTertiary }]}
            >
              <Ionicons name="time" size={24} color={colors.brandPrimary} />
            </View>
            <T variant="display" color="#FFFFFF" testID="login-brand">
              Time Mark
            </T>
            <T variant="body" color="#FFFFFF" style={{ opacity: 0.85 }}>
              Attendance, leaves and pay — all in one tap.
            </T>
          </View>
        </View>

        <Animated.View
          entering={FadeInDown.duration(400)}
          style={[styles.form, { backgroundColor: colors.surface }]}
        >
          <T variant="title">Sign in</T>
          <Field
            label="Work email or employee ID"
            testID="login-email-input"
            value={email}
            onChangeText={setEmail}
            autoCapitalize="none"
            keyboardType="email-address"
            placeholder="you@timemark.in or TM1003"
          />
          <Field
            label="Password"
            testID="login-password-input"
            value={password}
            onChangeText={setPassword}
            secureTextEntry
            placeholder="••••••••"
            onSubmitEditing={() => signIn(email, password, "form")}
          />
          {!!error && (
            <T variant="bodyMedium" color="error" testID="login-error">
              {error}
            </T>
          )}
          <Button
            testID="login-submit-button"
            title="Sign in"
            loading={busy === "form"}
            disabled={!email || !password}
            onPress={() => signIn(email, password, "form")}
          />
          <GoogleButton />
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
              New to Time Mark?
            </T>
            <T variant="bodyMedium" color="brandSecondary">
              Create account
            </T>
          </Pressable>

          <View style={styles.divider}>
            <View style={[styles.line, { backgroundColor: colors.divider }]} />
            <T variant="label">Quick demo login</T>
            <View style={[styles.line, { backgroundColor: colors.divider }]} />
          </View>

          <View style={{ gap: spacing.sm }}>
            {(demos.data ?? []).map((d) => (
              <Pressable
                key={d.email}
                testID={`quick-login-${d.role}`}
                onPress={() => signIn(d.email, d.password, d.role)}
                style={({ pressed }) => [
                  styles.demo,
                  {
                    backgroundColor: colors.surfaceSecondary,
                    opacity: pressed ? 0.8 : 1,
                  },
                ]}
              >
                <Avatar name={d.name} email={d.email} size={44} />
                <View style={{ flex: 1 }}>
                  <T variant="bodyMedium">{d.name}</T>
                  <T variant="caption">{d.designation}</T>
                </View>
                <View
                  style={[
                    styles.rolePill,
                    { backgroundColor: colors.brandTertiary },
                  ]}
                >
                  <Ionicons
                    name={ROLE_ICON[d.role]}
                    size={13}
                    color={colors.onBrandTertiary}
                  />
                  <T variant="caption" color="onBrandTertiary">
                    {d.label}
                  </T>
                </View>
                {busy === d.role ? (
                  <ActivityIndicator color={colors.brandSecondary} />
                ) : (
                  <Ionicons
                    name="chevron-forward"
                    size={18}
                    color={colors.muted}
                  />
                )}
              </Pressable>
            ))}
            {demos.isLoading && (
              <ActivityIndicator color={colors.brandSecondary} />
            )}
          </View>
        </Animated.View>
      </KeyboardAwareScrollView>
    </View>
  );
}

const styles = StyleSheet.create({
  hero: { height: 300, overflow: "hidden" },
  heroContent: {
    flex: 1,
    justifyContent: "flex-end",
    padding: spacing.xl,
    gap: spacing.xs,
  },
  logo: {
    width: 48,
    height: 48,
    borderRadius: radius.md,
    alignItems: "center",
    justifyContent: "center",
    marginBottom: spacing.sm,
  },
  form: {
    marginTop: -spacing.xl,
    borderTopLeftRadius: radius.lg,
    borderTopRightRadius: radius.lg,
    padding: spacing.xl,
    gap: spacing.lg,
  },
  signupLink: {
    flexDirection: "row",
    justifyContent: "center",
    gap: 6,
    minHeight: 44,
    alignItems: "center",
  },
  divider: {
    flexDirection: "row",
    alignItems: "center",
    gap: spacing.sm,
    marginTop: spacing.sm,
  },
  line: { flex: 1, height: StyleSheet.hairlineWidth },
  demo: {
    flexDirection: "row",
    alignItems: "center",
    gap: spacing.md,
    padding: spacing.md,
    borderRadius: radius.md,
  },
  rolePill: {
    flexDirection: "row",
    alignItems: "center",
    gap: 4,
    paddingHorizontal: spacing.sm,
    height: 24,
    borderRadius: radius.pill,
  },
});
