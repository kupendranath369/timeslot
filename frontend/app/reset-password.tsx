import { Ionicons } from "@react-native-vector-icons/ionicons";
import { router, useLocalSearchParams } from "expo-router";
import { useEffect, useRef, useState } from "react";
import { ActivityIndicator, Platform, Pressable, StyleSheet, TextInput, View } from "react-native";
import { KeyboardAwareScrollView } from "react-native-keyboard-controller";
import { useSafeAreaInsets } from "react-native-safe-area-context";

import { api } from "@/src/api";
import { AquaWave, ClockInLogo } from "@/src/components/BrandMark";
import { StackHeader } from "@/src/components/StackHeader";
import { T } from "@/src/components/ui";
import { font, radius, shadows, spacing, useBreakpoint, useTheme } from "@/src/theme";
import {
  extractResetTokenFromParams,
  MIN_PASSWORD_LENGTH,
  sanitizeAuthErrorMessage,
  stripResetTokenFromWebUrl,
  validatePasswordPair,
} from "@/src/utils/auth-flow";

export default function ResetPasswordScreen() {
  const params = useLocalSearchParams<{ token?: string }>();
  const { colors } = useTheme();
  const { isMobile } = useBreakpoint();
  const insets = useSafeAreaInsets();

  const initialDeepLinkToken = extractResetTokenFromParams(params.token);
  const [token, setToken] = useState(initialDeepLinkToken);
  const [fromDeepLink] = useState(initialDeepLinkToken.length >= 16);

  const [newPassword, setNewPassword] = useState("");
  const [confirmPassword, setConfirmPassword] = useState("");
  const [showNewPw, setShowNewPw] = useState(false);
  const [showConfirmPw, setShowConfirmPw] = useState(false);

  const [error, setError] = useState("");
  const [linkInvalid, setLinkInvalid] = useState(false);
  const [completed, setCompleted] = useState(false);
  const [busy, setBusy] = useState(false);
  const [focusedField, setFocusedField] = useState<"token" | "newPassword" | "confirmPassword" | null>(null);

  const inFlightRef = useRef(false);

  // Immediately strip ?token=... from browser URL so it never leaks to history, Referer, or breadcrumbs
  useEffect(() => {
    stripResetTokenFromWebUrl();
    return () => {
      setToken("");
      setNewPassword("");
      setConfirmPassword("");
    };
  }, []);

  const pwValidation = validatePasswordPair(newPassword, confirmPassword);
  const canSubmit = token.trim().length >= 16 && pwValidation.valid && !busy;

  async function submit() {
    if (inFlightRef.current || !canSubmit) return;
    inFlightRef.current = true;
    setError("");
    setLinkInvalid(false);
    setBusy(true);

    try {
      await api("/auth/reset-password", {
        method: "POST",
        body: {
          token: token.trim(),
          new_password: newPassword,
          confirm_password: confirmPassword,
        },
      });
      setToken("");
      setNewPassword("");
      setConfirmPassword("");
      setShowNewPw(false);
      setShowConfirmPw(false);
      setCompleted(true);
    } catch (err: unknown) {
      const msg = sanitizeAuthErrorMessage(
        err,
        "This password reset link is invalid or has expired. Please request a new reset link.",
      );
      setError(msg);
      const status = typeof (err as any)?.status === "number" ? (err as any).status : 0;
      if (status === 400 || status === 403 || /invalid|expired|already been used/i.test(msg)) {
        setLinkInvalid(true);
      }
    } finally {
      inFlightRef.current = false;
      setBusy(false);
    }
  }

  return (
    <View style={{ flex: 1, backgroundColor: colors.surface }} testID="reset-password-screen">
      <AquaWave />
      <StackHeader title="Set New Password" />

      <KeyboardAwareScrollView
        bottomOffset={24}
        keyboardShouldPersistTaps="handled"
        contentContainerStyle={{
          flexGrow: 1,
          justifyContent: isMobile ? "flex-start" : "center",
          paddingTop: isMobile ? spacing.md : spacing.xl,
          paddingHorizontal: spacing.lg,
          paddingBottom: insets.bottom + spacing.xxl,
        }}
      >
        <View
          style={[
            styles.formContainer,
            !isMobile && [
              styles.desktopCard,
              { backgroundColor: colors.surfaceSecondary, borderColor: colors.border },
            ],
            isMobile && [
              styles.mobileCard,
              { backgroundColor: colors.surfaceSecondary, borderColor: colors.border },
            ],
          ]}
        >
          <View style={styles.brandRow}>
            <ClockInLogo size={34} wordmarkSize={20} />
          </View>

          {completed ? (
            <View style={{ gap: spacing.md }} testID="reset-success-card">
              <View style={[styles.successBadge, { backgroundColor: colors.infoPanel, borderColor: colors.brandPrimary }]}>
                <Ionicons name="checkmark-circle" size={28} color={colors.brandPrimary} />
                <View style={{ flex: 1, gap: 2 }}>
                  <T variant="h3" style={{ color: colors.onSurface }}>
                    Password updated
                  </T>
                  <T variant="body" color="muted">
                    Your password has been reset successfully. Existing sessions have been signed out for your security.
                  </T>
                </View>
              </View>

              <Pressable
                testID="reset-go-login-btn"
                onPress={() => router.replace("/login")}
                style={({ pressed }) => [
                  styles.primaryBtn,
                  { backgroundColor: colors.brandPrimary, opacity: pressed ? 0.88 : 1 },
                ]}
              >
                <T variant="h3" color={colors.onBrandPrimary} style={{ fontSize: 15, fontFamily: font.semibold }}>
                  Return to sign in
                </T>
              </Pressable>
            </View>
          ) : (
            <View style={{ gap: spacing.md }}>
              <View style={{ gap: 4 }}>
                <T variant="h2" style={{ color: colors.onSurface }}>
                  Create new password
                </T>
                <T variant="body" color="muted">
                  Password reset links are single-use and valid for 15 minutes. Choose a password of at least{" "}
                  {MIN_PASSWORD_LENGTH} characters.
                </T>
              </View>

              {!fromDeepLink && (
                <View style={{ gap: 6 }}>
                  <T variant="caption" style={{ fontFamily: font.semibold, color: colors.onSurface }}>
                    Reset Token
                  </T>
                  <View
                    style={[
                      styles.inputBox,
                      {
                        backgroundColor: "#FFFFFF",
                        borderColor: focusedField === "token" ? colors.brandPrimary : colors.border,
                      },
                      focusedField === "token" && styles.inputBoxFocused,
                    ]}
                  >
                    <TextInput
                      testID="reset-token-input"
                      accessibilityLabel="Reset Token"
                      value={token}
                      onChangeText={(v) => {
                        setError("");
                        setLinkInvalid(false);
                        setToken(v);
                      }}
                      onFocus={() => setFocusedField("token")}
                      onBlur={() => setFocusedField((f) => (f === "token" ? null : f))}
                      secureTextEntry
                      placeholder="Paste reset token from your institutional email"
                      placeholderTextColor={colors.muted}
                      autoCapitalize="none"
                      autoCorrect={false}
                      style={[styles.input, { color: colors.onSurface }]}
                    />
                  </View>
                </View>
              )}

              <View style={{ gap: 6 }}>
                <T variant="caption" style={{ fontFamily: font.semibold, color: colors.onSurface }}>
                  New password
                </T>
                <View
                  style={[
                    styles.inputBox,
                    {
                      backgroundColor: "#FFFFFF",
                      borderColor: focusedField === "newPassword" ? colors.brandPrimary : colors.border,
                    },
                    focusedField === "newPassword" && styles.inputBoxFocused,
                  ]}
                >
                  <TextInput
                    testID="reset-new-password"
                    accessibilityLabel="New password"
                    value={newPassword}
                    onChangeText={(v) => {
                      setError("");
                      setNewPassword(v);
                    }}
                    onFocus={() => setFocusedField("newPassword")}
                    onBlur={() => setFocusedField((f) => (f === "newPassword" ? null : f))}
                    secureTextEntry={!showNewPw}
                    placeholder={`At least ${MIN_PASSWORD_LENGTH} characters`}
                    placeholderTextColor={colors.muted}
                    autoCapitalize="none"
                    autoCorrect={false}
                    textContentType="newPassword"
                    style={[styles.input, { color: colors.onSurface }]}
                  />
                  <Pressable
                    testID="reset-toggle-password"
                    accessibilityLabel={showNewPw ? "Hide new password" : "Show new password"}
                    onPress={() => setShowNewPw((v) => !v)}
                    hitSlop={10}
                  >
                    <Ionicons
                      name={showNewPw ? "eye-off-outline" : "eye-outline"}
                      size={20}
                      color={colors.muted}
                    />
                  </Pressable>
                </View>
                {!!pwValidation.passwordError && (
                  <T variant="caption" color="error" testID="reset-password-hint">
                    {pwValidation.passwordError}
                  </T>
                )}
              </View>

              <View style={{ gap: 6 }}>
                <T variant="caption" style={{ fontFamily: font.semibold, color: colors.onSurface }}>
                  Confirm password
                </T>
                <View
                  style={[
                    styles.inputBox,
                    {
                      backgroundColor: "#FFFFFF",
                      borderColor: focusedField === "confirmPassword" ? colors.brandPrimary : colors.border,
                    },
                    focusedField === "confirmPassword" && styles.inputBoxFocused,
                  ]}
                >
                  <TextInput
                    testID="reset-confirm-password"
                    accessibilityLabel="Confirm password"
                    value={confirmPassword}
                    onChangeText={(v) => {
                      setError("");
                      setConfirmPassword(v);
                    }}
                    onFocus={() => setFocusedField("confirmPassword")}
                    onBlur={() => setFocusedField((f) => (f === "confirmPassword" ? null : f))}
                    secureTextEntry={!showConfirmPw}
                    placeholder="Re-enter new password"
                    placeholderTextColor={colors.muted}
                    autoCapitalize="none"
                    autoCorrect={false}
                    textContentType="newPassword"
                    onSubmitEditing={submit}
                    style={[styles.input, { color: colors.onSurface }]}
                  />
                  <Pressable
                    testID="reset-toggle-confirm-password"
                    accessibilityLabel={showConfirmPw ? "Hide confirm password" : "Show confirm password"}
                    onPress={() => setShowConfirmPw((v) => !v)}
                    hitSlop={10}
                  >
                    <Ionicons
                      name={showConfirmPw ? "eye-off-outline" : "eye-outline"}
                      size={20}
                      color={colors.muted}
                    />
                  </Pressable>
                </View>
                {!!pwValidation.confirmError && (
                  <T variant="caption" color="error" testID="reset-confirm-hint">
                    {pwValidation.confirmError}
                  </T>
                )}
              </View>

              {!!error && (
                <View
                  style={[styles.errorBox, { backgroundColor: colors.errorSoft, borderColor: colors.error }]}
                  testID="reset-error"
                >
                  <Ionicons name="alert-circle-outline" size={18} color={colors.error} />
                  <T variant="body" color="error" style={{ flex: 1 }}>
                    {error}
                  </T>
                </View>
              )}

              <Pressable
                testID="reset-submit-btn"
                disabled={!canSubmit}
                onPress={submit}
                style={({ pressed }) => [
                  styles.primaryBtn,
                  {
                    backgroundColor: colors.brandPrimary,
                    opacity: !canSubmit ? 0.5 : pressed ? 0.88 : 1,
                  },
                ]}
              >
                {busy ? (
                  <ActivityIndicator color={colors.onBrandPrimary} />
                ) : (
                  <T variant="h3" color={colors.onBrandPrimary} style={{ fontSize: 15, fontFamily: font.semibold }}>
                    Reset password
                  </T>
                )}
              </Pressable>

              {(linkInvalid || !fromDeepLink) && (
                <Pressable
                  testID="reset-request-new-btn"
                  onPress={() => router.replace("/forgot-password" as any)}
                  style={({ pressed }) => [
                    styles.secondaryBtn,
                    { borderColor: colors.brandPrimary, opacity: pressed ? 0.8 : 1 },
                  ]}
                >
                  <T variant="bodyMedium" color="brandPrimary" style={{ fontFamily: font.semibold }}>
                    Request a new reset link
                  </T>
                </Pressable>
              )}

              <Pressable
                testID="reset-back-login-btn"
                onPress={() => router.replace("/login")}
                style={({ pressed }) => [
                  styles.secondaryBtn,
                  { borderColor: colors.borderStrong, opacity: pressed ? 0.8 : 1 },
                ]}
              >
                <T variant="bodyMedium" color="onSurface" style={{ fontFamily: font.medium }}>
                  Return to sign in
                </T>
              </Pressable>
            </View>
          )}
        </View>
      </KeyboardAwareScrollView>
    </View>
  );
}

const styles = StyleSheet.create({
  formContainer: {
    maxWidth: 460,
    width: "100%",
    alignSelf: "center",
    gap: spacing.lg,
  },
  desktopCard: {
    padding: spacing.xxl,
    borderRadius: radius.xl,
    borderWidth: 1,
    ...shadows.elevated,
  },
  mobileCard: {
    padding: spacing.lg,
    borderRadius: radius.lg,
    borderWidth: 1,
  },
  brandRow: {
    flexDirection: "row",
    alignItems: "center",
  },
  inputBox: {
    flexDirection: "row",
    alignItems: "center",
    gap: 10,
    minHeight: 50,
    borderRadius: 14,
    borderWidth: 1.5,
    backgroundColor: "#FFFFFF",
    paddingHorizontal: 14,
  },
  inputBoxFocused: {
    borderColor: "#2563EB",
    ...(Platform.OS === "web" ? ({ boxShadow: "0 0 0 3px rgba(37, 99, 235, 0.12)" } as any) : {}),
  },
  input: {
    flex: 1,
    fontFamily: font.regular,
    fontSize: 15,
    paddingVertical: 11,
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
  successBadge: {
    flexDirection: "row",
    alignItems: "flex-start",
    gap: 12,
    padding: spacing.md,
    borderRadius: radius.md,
    borderWidth: 1,
  },
  primaryBtn: {
    minHeight: 50,
    borderRadius: radius.md,
    flexDirection: "row",
    alignItems: "center",
    justifyContent: "center",
    gap: 8,
  },
  secondaryBtn: {
    minHeight: 46,
    borderRadius: radius.md,
    borderWidth: 1,
    flexDirection: "row",
    alignItems: "center",
    justifyContent: "center",
    paddingHorizontal: spacing.md,
  },
});
