import { Ionicons } from "@react-native-vector-icons/ionicons";
import { router, useLocalSearchParams } from "expo-router";
import { useEffect, useState } from "react";
import { Pressable, ScrollView, StyleSheet, View } from "react-native";
import { useSafeAreaInsets } from "react-native-safe-area-context";

import { api } from "@/src/api";
import { useAuth } from "@/src/auth";
import { StackHeader } from "@/src/components/StackHeader";
import { Button, Card, Field, T } from "@/src/components/ui";
import { radius, spacing, useTheme } from "@/src/theme";
import { useToast } from "@/src/toast";

export default function ActivateHrAdmin() {
  const { token } = useLocalSearchParams<{ token?: string }>();
  const { colors } = useTheme();
  const insets = useSafeAreaInsets();
  const toast = useToast();
  const { applySession } = useAuth();

  const rawToken = (token || "").trim();
  const [checking, setChecking] = useState(Boolean(rawToken));
  const [invite, setInvite] = useState<any>(null);
  const [inviteError, setInviteError] = useState(
    rawToken ? "" : "Missing invitation token. Open the activation link sent to your institutional email.",
  );
  const [password, setPassword] = useState("");
  const [confirmPassword, setConfirmPassword] = useState("");
  const [showPw, setShowPw] = useState(false);
  const [submitError, setSubmitError] = useState("");
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    if (!rawToken) return;
    let active = true;
    (async () => {
      try {
        const res = await api<any>(`/auth/hr-invitation/${encodeURIComponent(rawToken)}`);
        if (active) setInvite(res);
      } catch (e: any) {
        if (active) setInviteError(e?.message ?? "This invitation link is invalid or expired.");
      } finally {
        if (active) setChecking(false);
      }
    })();
    return () => {
      active = false;
    };
  }, [rawToken]);

  async function handleActivate() {
    setSubmitError("");
    if (password.length < 12) {
      setSubmitError("Password must be at least 12 characters long.");
      return;
    }
    if (password !== confirmPassword) {
      setSubmitError("Password and Confirm Password do not match.");
      return;
    }
    setBusy(true);
    try {
      const res = await api<any>("/auth/hr-invitation/accept", {
        method: "POST",
        body: {
          token: (token || "").trim(),
          password,
          confirm_password: confirmPassword,
        },
      });
      const u = await applySession(res);
      toast(`Welcome, ${u.name}! Your HR Admin account is active.`);
      router.replace("/(tabs)");
    } catch (e: any) {
      setSubmitError(e?.message ?? "Could not activate account.");
    } finally {
      setBusy(false);
    }
  }

  return (
    <View style={{ flex: 1, backgroundColor: colors.surface }} testID="activate-hr-screen">
      <StackHeader title="Activate HR Admin Account" />
      <ScrollView
        contentContainerStyle={[
          styles.content,
          { paddingBottom: insets.bottom + spacing.xl },
        ]}
        keyboardShouldPersistTaps="handled"
      >
        {checking ? (
          <Card>
            <T variant="body" color="muted">
              Verifying your invitation link...
            </T>
          </Card>
        ) : inviteError ? (
          <Card style={{ gap: spacing.md }}>
            <View style={{ flexDirection: "row", alignItems: "center", gap: 8 }}>
              <Ionicons name="alert-circle-outline" size={22} color={colors.error} />
              <T variant="h3" color="error">
                Invitation Unavailable
              </T>
            </View>
            <T variant="body">{inviteError}</T>
            <Button title="Go to Sign In" variant="secondary" onPress={() => router.replace("/login")} />
          </Card>
        ) : (
          <Card style={{ gap: spacing.md }}>
            <View style={[styles.orgBanner, { backgroundColor: colors.brandTertiary }]}>
              <Ionicons name="business" size={20} color={colors.brandPrimary} />
              <View style={{ flex: 1 }}>
                <T variant="caption" color="brandPrimary">
                  HR ADMINISTRATOR INVITATION
                </T>
                <T variant="h3" color="onBrandTertiary">
                  {invite?.org_name}
                </T>
                <T variant="caption" color="onBrandTertiary">
                  {invite?.name} · {invite?.masked_email} · ID: {invite?.employee_code}
                </T>
              </View>
            </View>

            <T variant="body" color="muted">
              Create a strong password (minimum 12 characters) to activate your single-use HR Administrator invitation.
            </T>

            <Field
              testID="activate-hr-password"
              label="Create Password (min 12 chars)"
              value={password}
              onChangeText={setPassword}
              secureTextEntry={!showPw}
              placeholder="Enter a strong password"
            />
            <Field
              testID="activate-hr-confirm"
              label="Confirm Password"
              value={confirmPassword}
              onChangeText={setConfirmPassword}
              secureTextEntry={!showPw}
              placeholder="Re-enter password"
            />

            <Pressable onPress={() => setShowPw((v) => !v)} style={{ flexDirection: "row", alignItems: "center", gap: 6 }}>
              <Ionicons name={showPw ? "eye-off-outline" : "eye-outline"} size={16} color={colors.muted} />
              <T variant="caption" color="muted">
                {showPw ? "Hide passwords" : "Show passwords"}
              </T>
            </Pressable>

            {!!submitError && (
              <T variant="caption" color="error" testID="activate-hr-error">
                {submitError}
              </T>
            )}

            <Button
              testID="activate-hr-submit"
              title="Activate HR Admin Account"
              icon="shield-checkmark-outline"
              loading={busy}
              onPress={handleActivate}
            />
          </Card>
        )}
      </ScrollView>
    </View>
  );
}

const styles = StyleSheet.create({
  content: {
    padding: spacing.lg,
    maxWidth: 480,
    width: "100%",
    alignSelf: "center",
  },
  orgBanner: {
    flexDirection: "row",
    alignItems: "center",
    gap: spacing.sm,
    padding: spacing.md,
    borderRadius: radius.md,
  },
});
