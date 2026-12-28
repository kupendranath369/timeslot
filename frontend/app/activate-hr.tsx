import { Ionicons } from "@react-native-vector-icons/ionicons";
import { router, useLocalSearchParams } from "expo-router";
import { useEffect, useState } from "react";
import { Platform, Pressable, ScrollView, StyleSheet, TextInput, View } from "react-native";
import { useSafeAreaInsets } from "react-native-safe-area-context";

import { api } from "@/src/api";
import { useAuth } from "@/src/auth";
import { AquaWave, ClockInLogo } from "@/src/components/BrandMark";
import { Button, Card, T } from "@/src/components/ui";
import { font, radius, spacing, useTheme } from "@/src/theme";
import { useToast } from "@/src/toast";
import { MIN_PASSWORD_LENGTH } from "@/src/utils/auth-flow";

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
  const [focusedField, setFocusedField] = useState<"password" | "confirmPassword" | null>(null);

  const pwValid = password.length >= MIN_PASSWORD_LENGTH;
  const confirmValid = pwValid && confirmPassword === password;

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
    if (password.length < MIN_PASSWORD_LENGTH) {
      setSubmitError(`Password must be at least ${MIN_PASSWORD_LENGTH} characters long.`);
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
      <AquaWave width={240} height={96} />
      <ScrollView
        contentContainerStyle={[
          styles.content,
          { paddingTop: insets.top + spacing.xl, paddingBottom: insets.bottom + spacing.xxl },
        ]}
        keyboardShouldPersistTaps="handled"
      >
        <View style={{ marginBottom: spacing.lg }}>
          <ClockInLogo size={34} wordmarkSize={20} />
        </View>

        <T variant="title" style={{ fontSize: 26, marginBottom: spacing.md }}>
          Activate account
        </T>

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
          <View style={{ gap: spacing.md }}>
            {/* Glacier Blue Welcome Banner matching 06-Onboarding.png */}
            <View style={[styles.welcomeBanner, { backgroundColor: colors.infoPanel, borderColor: colors.border }]}>
              <View style={[styles.welcomeIcon, { backgroundColor: colors.surfaceSecondary }]}>
                <Ionicons name="person-outline" size={22} color={colors.brandPrimary} />
              </View>
              <View style={{ flex: 1 }}>
                <T variant="h3" color="onSurface">
                  Welcome, {invite?.name?.split(" ")[0] || "HR Admin"}
                </T>
                <T variant="caption" color="muted">
                  HR Admin · {invite?.org_name}
                </T>
                <T variant="caption" color="muted">
                  {invite?.masked_email} · ID: {invite?.employee_code}
                </T>
              </View>
            </View>

            {/* Password Fields with Jade Green Checkmarks */}
            <View style={{ gap: spacing.xs }}>
              <T variant="label">Create password</T>
              <View
                style={[
                  styles.pwBox,
                  {
                    backgroundColor: "#FFFFFF",
                    borderColor: focusedField === "password" ? "#2563EB" : "#E2E8F0",
                  },
                  focusedField === "password" && styles.pwBoxFocused,
                ]}
              >
                <TextInput
                  testID="activate-hr-password"
                  value={password}
                  onChangeText={setPassword}
                  onFocus={() => setFocusedField("password")}
                  onBlur={() => setFocusedField((prev) => (prev === "password" ? null : prev))}
                  secureTextEntry={!showPw}
                  placeholder={`At least ${MIN_PASSWORD_LENGTH} characters`}
                  placeholderTextColor={colors.muted}
                  style={[styles.pwInput, { color: colors.onSurface }]}
                />
                {pwValid && <Ionicons name="checkmark" size={20} color={colors.success} />}
              </View>
            </View>

            <View style={{ gap: spacing.xs }}>
              <T variant="label">Confirm password</T>
              <View
                style={[
                  styles.pwBox,
                  {
                    backgroundColor: "#FFFFFF",
                    borderColor: focusedField === "confirmPassword" ? "#2563EB" : "#E2E8F0",
                  },
                  focusedField === "confirmPassword" && styles.pwBoxFocused,
                ]}
              >
                <TextInput
                  testID="activate-hr-confirm"
                  value={confirmPassword}
                  onChangeText={setConfirmPassword}
                  onFocus={() => setFocusedField("confirmPassword")}
                  onBlur={() => setFocusedField((prev) => (prev === "confirmPassword" ? null : prev))}
                  secureTextEntry={!showPw}
                  placeholder="Re-enter password"
                  placeholderTextColor={colors.muted}
                  style={[styles.pwInput, { color: colors.onSurface }]}
                />
                {confirmValid && <Ionicons name="checkmark" size={20} color={colors.success} />}
              </View>
            </View>

            <View style={{ flexDirection: "row", alignItems: "center", justifyContent: "space-between" }}>
              <T variant="caption" color="muted">
                At least {MIN_PASSWORD_LENGTH} characters
              </T>
              <Pressable onPress={() => setShowPw((v) => !v)} style={{ flexDirection: "row", alignItems: "center", gap: 6 }}>
                <Ionicons name={showPw ? "eye-off-outline" : "eye-outline"} size={16} color={colors.brandPrimary} />
                <T variant="caption" color="brandPrimary" style={{ fontFamily: font.semibold }}>
                  {showPw ? "Hide" : "Show"}
                </T>
              </Pressable>
            </View>

            {!!submitError && (
              <T variant="caption" color="error" testID="activate-hr-error">
                {submitError}
              </T>
            )}

            <Button
              testID="activate-hr-submit"
              title="Activate account"
              loading={busy}
              onPress={handleActivate}
            />
          </View>
        )}
      </ScrollView>
    </View>
  );
}

const styles = StyleSheet.create({
  content: {
    paddingHorizontal: spacing.xl,
    maxWidth: 460,
    width: "100%",
    alignSelf: "center",
  },
  welcomeBanner: {
    flexDirection: "row",
    alignItems: "center",
    gap: spacing.md,
    padding: spacing.lg,
    borderRadius: radius.lg,
    borderWidth: 1,
  },
  welcomeIcon: {
    width: 44,
    height: 44,
    borderRadius: 12,
    alignItems: "center",
    justifyContent: "center",
  },
  pwBox: {
    flexDirection: "row",
    alignItems: "center",
    gap: 8,
    minHeight: 50,
    borderRadius: 14,
    borderWidth: 1.5,
    paddingHorizontal: 14,
  },
  pwBoxFocused: {
    borderColor: "#2563EB",
    ...(Platform.OS === "web" ? ({ boxShadow: "0 0 0 3px rgba(37, 99, 235, 0.12)" } as any) : {}),
  },
  pwInput: {
    flex: 1,
    fontFamily: font.regular,
    fontSize: 15,
    paddingVertical: 10,
    backgroundColor: "transparent",
    ...(Platform.OS === "web" ? ({ outline: "none", outlineStyle: "none", outlineWidth: 0, boxShadow: "none", borderWidth: 0 } as any) : {}),
  },
});
