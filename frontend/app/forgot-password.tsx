import { Ionicons } from "@react-native-vector-icons/ionicons";
import { router } from "expo-router";
import { useRef, useState } from "react";
import { ActivityIndicator, Platform, Pressable, StyleSheet, TextInput, View } from "react-native";
import { KeyboardAwareScrollView } from "react-native-keyboard-controller";
import { useSafeAreaInsets } from "react-native-safe-area-context";

import { api } from "@/src/api";
import { AquaWave, ClockInLogo } from "@/src/components/BrandMark";
import { StackHeader } from "@/src/components/StackHeader";
import { T } from "@/src/components/ui";
import { font, radius, shadows, spacing, useBreakpoint, useTheme } from "@/src/theme";
import {
  FORGOT_PASSWORD_CONFIRMATION_MESSAGE,
  isValidEmailFormat,
  normalizeEmail,
  normalizeEmployeeId,
  normalizeOrgCode,
  sanitizeAuthErrorMessage,
} from "@/src/utils/auth-flow";

type RecoveryMode = "email" | "employee";

export default function ForgotPasswordScreen() {
  const { colors } = useTheme();
  const { isMobile } = useBreakpoint();
  const insets = useSafeAreaInsets();

  const [mode, setMode] = useState<RecoveryMode>("email");
  const [email, setEmail] = useState("");
  const [orgCode, setOrgCode] = useState("");
  const [employeeId, setEmployeeId] = useState("");
  const [confirmation, setConfirmation] = useState("");
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const [focusedField, setFocusedField] = useState<"email" | "orgCode" | "employeeId" | null>(null);

  const inFlightRef = useRef(false);

  const formValid =
    mode === "email"
      ? isValidEmailFormat(email)
      : normalizeOrgCode(orgCode).length >= 2 && normalizeEmployeeId(employeeId).length >= 2;

  function switchMode(next: RecoveryMode) {
    if (next === mode) return;
    setMode(next);
    setError("");
    setConfirmation("");
  }

  async function submit() {
    if (inFlightRef.current || !formValid) return;
    inFlightRef.current = true;
    setError("");
    setConfirmation("");
    setBusy(true);

    try {
      const payload =
        mode === "email"
          ? { email: normalizeEmail(email) }
          : {
              org_code: normalizeOrgCode(orgCode),
              employee_code: normalizeEmployeeId(employeeId),
            };
      await api("/auth/forgot-password", {
        method: "POST",
        body: payload,
      });
      setConfirmation(FORGOT_PASSWORD_CONFIRMATION_MESSAGE);
    } catch (err: unknown) {
      setError(
        sanitizeAuthErrorMessage(
          err,
          "Unable to process your request right now. Please try again shortly.",
        ),
      );
    } finally {
      inFlightRef.current = false;
      setBusy(false);
    }
  }

  return (
    <View style={{ flex: 1, backgroundColor: colors.surface }} testID="forgot-password-screen">
      <AquaWave />
      <StackHeader title="Forgot Password" />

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

          <View style={{ gap: 4 }}>
            <T variant="h2" style={{ color: colors.onSurface }}>
              Reset your password
            </T>
            <T variant="body" color="muted">
              Choose how you would like to locate your account. Reset links expire after 15 minutes.
            </T>
          </View>

          {/* Recovery Mode Switcher */}
          <View
            style={[styles.modeSwitch, { backgroundColor: colors.surface, borderColor: colors.border }]}
            testID="forgot-mode-switcher"
          >
            <Pressable
              testID="forgot-mode-email"
              onPress={() => switchMode("email")}
              style={[
                styles.modeTab,
                mode === "email" && { backgroundColor: colors.brandPrimary },
              ]}
            >
              <T
                variant="caption"
                style={{
                  fontFamily: font.semibold,
                  color: mode === "email" ? colors.onBrandPrimary : colors.onSurface,
                  textAlign: "center",
                }}
              >
                Institutional Email
              </T>
            </Pressable>
            <Pressable
              testID="forgot-mode-emp"
              onPress={() => switchMode("employee")}
              style={[
                styles.modeTab,
                mode === "employee" && { backgroundColor: colors.brandPrimary },
              ]}
            >
              <T
                variant="caption"
                style={{
                  fontFamily: font.semibold,
                  color: mode === "employee" ? colors.onBrandPrimary : colors.onSurface,
                  textAlign: "center",
                }}
              >
                Org Code + Employee ID
              </T>
            </Pressable>
          </View>

          {mode === "email" ? (
            <View style={{ gap: 6 }}>
              <T variant="caption" style={{ fontFamily: font.semibold, color: colors.onSurface }}>
                Institutional Email
              </T>
              <View
                style={[
                  styles.inputBox,
                  {
                    backgroundColor: "#FFFFFF",
                    borderColor: focusedField === "email" ? colors.brandPrimary : colors.border,
                  },
                  focusedField === "email" && styles.inputBoxFocused,
                ]}
              >
                <TextInput
                  testID="forgot-email-input"
                  accessibilityLabel="Institutional Email"
                  value={email}
                  onChangeText={(v) => {
                    setError("");
                    setEmail(v);
                  }}
                  onFocus={() => setFocusedField("email")}
                  onBlur={() => setFocusedField((f) => (f === "email" ? null : f))}
                  placeholder="name@institution.edu"
                  placeholderTextColor={colors.muted}
                  keyboardType="email-address"
                  autoCapitalize="none"
                  autoCorrect={false}
                  returnKeyType="done"
                  onSubmitEditing={submit}
                  style={[styles.input, { color: colors.onSurface }]}
                />
              </View>
            </View>
          ) : (
            <View style={{ gap: spacing.md }}>
              <View style={{ gap: 6 }}>
                <T variant="caption" style={{ fontFamily: font.semibold, color: colors.onSurface }}>
                  Organisation Code
                </T>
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
                    testID="forgot-org-code"
                    accessibilityLabel="Organisation Code"
                    value={orgCode}
                    onChangeText={(v) => {
                      setError("");
                      setOrgCode(v);
                    }}
                    onFocus={() => setFocusedField("orgCode")}
                    onBlur={() => setFocusedField((f) => (f === "orgCode" ? null : f))}
                    placeholder="e.g. CLOCKIN"
                    placeholderTextColor={colors.muted}
                    autoCapitalize="characters"
                    autoCorrect={false}
                    returnKeyType="next"
                    style={[styles.input, { color: colors.onSurface }]}
                  />
                </View>
              </View>

              <View style={{ gap: 6 }}>
                <T variant="caption" style={{ fontFamily: font.semibold, color: colors.onSurface }}>
                  Employee ID
                </T>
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
                    testID="forgot-employee-id"
                    accessibilityLabel="Employee ID"
                    value={employeeId}
                    onChangeText={(v) => {
                      setError("");
                      setEmployeeId(v);
                    }}
                    onFocus={() => setFocusedField("employeeId")}
                    onBlur={() => setFocusedField((f) => (f === "employeeId" ? null : f))}
                    placeholder="e.g. EMP001"
                    placeholderTextColor={colors.muted}
                    autoCapitalize="characters"
                    autoCorrect={false}
                    returnKeyType="done"
                    onSubmitEditing={submit}
                    style={[styles.input, { color: colors.onSurface }]}
                  />
                </View>
              </View>
            </View>
          )}

          {!!error && (
            <View
              style={[styles.errorBox, { backgroundColor: colors.errorSoft, borderColor: colors.error }]}
              testID="forgot-error"
            >
              <Ionicons name="alert-circle-outline" size={18} color={colors.error} />
              <T variant="body" color="error" style={{ flex: 1 }}>
                {error}
              </T>
            </View>
          )}

          {!!confirmation && (
            <View
              style={[styles.infoBox, { backgroundColor: colors.infoPanel, borderColor: colors.brandPrimary }]}
              testID="forgot-confirmation"
            >
              <Ionicons name="checkmark-circle-outline" size={18} color={colors.brandPrimary} style={{ marginTop: 1 }} />
              <T variant="body" color="onSurface" style={{ flex: 1 }}>
                {confirmation}
              </T>
            </View>
          )}

          <Pressable
            testID="forgot-submit-btn"
            disabled={!formValid || busy}
            onPress={submit}
            style={({ pressed }) => [
              styles.primaryBtn,
              {
                backgroundColor: colors.brandPrimary,
                opacity: !formValid || busy ? 0.5 : pressed ? 0.88 : 1,
              },
            ]}
          >
            {busy ? (
              <ActivityIndicator color={colors.onBrandPrimary} />
            ) : (
              <T variant="h3" color={colors.onBrandPrimary} style={{ fontSize: 15, fontFamily: font.semibold }}>
                Send reset link
              </T>
            )}
          </Pressable>

          <Pressable
            testID="forgot-go-login"
            onPress={() => router.replace("/login")}
            style={({ pressed }) => [
              styles.secondaryBtn,
              { borderColor: colors.borderStrong, opacity: pressed ? 0.8 : 1 },
            ]}
          >
            <T variant="bodyMedium" color="onSurface" style={{ fontFamily: font.medium }}>
              Back to sign in
            </T>
          </Pressable>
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
  modeSwitch: {
    flexDirection: "row",
    borderRadius: radius.md,
    borderWidth: 1,
    padding: 4,
    gap: 4,
  },
  modeTab: {
    flex: 1,
    minHeight: 38,
    borderRadius: radius.sm,
    alignItems: "center",
    justifyContent: "center",
    paddingHorizontal: 8,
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
  infoBox: {
    flexDirection: "row",
    alignItems: "flex-start",
    gap: 8,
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
  },
});
