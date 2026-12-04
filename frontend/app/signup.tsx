import { Ionicons } from "@react-native-vector-icons/ionicons";
import { Redirect, router } from "expo-router";
import { useState } from "react";
import { StyleSheet, View } from "react-native";
import { KeyboardAwareScrollView } from "react-native-keyboard-controller";
import Animated, { FadeIn } from "react-native-reanimated";
import { useSafeAreaInsets } from "react-native-safe-area-context";

import { useAuth } from "@/src/auth";
import { GoogleButton } from "@/src/components/GoogleButton";
import { StackHeader } from "@/src/components/StackHeader";
import { Button, Field, Segmented, T } from "@/src/components/ui";
import { radius, spacing, useTheme } from "@/src/theme";
import { useToast } from "@/src/toast";

type Mode = "employee_id" | "gmail";

export default function Signup() {
  const { user, activate, authError } = useAuth();
  const { colors } = useTheme();
  const insets = useSafeAreaInsets();
  const toast = useToast();
  const [mode, setMode] = useState<Mode>("employee_id");
  const [code, setCode] = useState("");
  const [email, setEmail] = useState("");
  const [pw, setPw] = useState("");
  const [pw2, setPw2] = useState("");
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);

  if (user) return <Redirect href="/(tabs)" />;

  const pwError = pw && pw.length < 8 ? "Use at least 8 characters" : "";
  const matchError = pw2 && pw !== pw2 ? "Passwords don't match" : "";
  const valid = code.trim().length >= 3 && email.includes("@") && pw.length >= 8 && pw === pw2;

  async function submit() {
    setError("");
    setBusy(true);
    try {
      const u = await activate(code.trim(), email.trim(), pw);
      toast(`Welcome to Time Mark, ${u.name.split(" ")[0]}!`);
      router.replace("/(tabs)");
    } catch (e: any) {
      setError(e.message);
    } finally {
      setBusy(false);
    }
  }

  return (
    <View style={{ flex: 1, backgroundColor: colors.surface }} testID="signup-screen">
      <StackHeader title="Create account" />
      <KeyboardAwareScrollView bottomOffset={24} keyboardShouldPersistTaps="handled" contentContainerStyle={{ padding: spacing.xl, gap: spacing.lg, paddingBottom: insets.bottom + spacing.xl }}>
        <T variant="body" color="muted">
          Your HR team has already added you. Activate your account with your employee ID, or link the Gmail HR saved on your profile.
        </T>
        <Segmented
          testID="signup-mode"
          value={mode}
          onChange={(m) => {
            setMode(m);
            setError("");
          }}
          options={[
            { key: "employee_id", label: "Employee ID" },
            { key: "gmail", label: "Gmail" },
          ]}
        />

        {mode === "employee_id" ? (
          <Animated.View key="id" entering={FadeIn.duration(200)} style={{ gap: spacing.lg }}>
            <Field label="Employee ID" testID="signup-employee-id-input" value={code} onChangeText={(v) => setCode(v.toUpperCase())} autoCapitalize="characters" placeholder="e.g. TM1011" />
            <Field label="Work email" testID="signup-email-input" value={email} onChangeText={setEmail} autoCapitalize="none" keyboardType="email-address" placeholder="you@timemark.in" />
            <Field label="Create password" testID="signup-password-input" value={pw} onChangeText={setPw} secureTextEntry placeholder="At least 8 characters" error={pwError} />
            <Field label="Confirm password" testID="signup-confirm-password-input" value={pw2} onChangeText={setPw2} secureTextEntry placeholder="Re-enter password" error={matchError} onSubmitEditing={() => valid && submit()} />
            {!!error && (
              <T variant="bodyMedium" color="error" testID="signup-error">
                {error}
              </T>
            )}
            <Button testID="signup-submit-button" title="Create account" icon="person-add-outline" disabled={!valid} loading={busy} onPress={submit} />
          </Animated.View>
        ) : (
          <Animated.View key="gmail" entering={FadeIn.duration(200)} style={{ gap: spacing.lg }}>
            <View style={[styles.info, { backgroundColor: colors.brandTertiary }]}>
              <Ionicons name="information-circle" size={20} color={colors.onBrandTertiary} />
              <T variant="body" color="onBrandTertiary" style={{ flex: 1 }}>
                Use the Gmail your HR team saved on your profile (or your work email). Your account is created the first time you continue.
              </T>
            </View>
            <GoogleButton label="Sign up with Google" testID="signup-google-button" />
            {!!authError && (
              <T variant="bodyMedium" color="error" testID="signup-google-error">
                {authError}
              </T>
            )}
          </Animated.View>
        )}

        <Button testID="signup-go-login" variant="ghost" title="Already have an account? Sign in" onPress={() => router.back()} />
      </KeyboardAwareScrollView>
    </View>
  );
}

const styles = StyleSheet.create({
  info: { flexDirection: "row", gap: spacing.sm, padding: spacing.lg, borderRadius: radius.md },
});
