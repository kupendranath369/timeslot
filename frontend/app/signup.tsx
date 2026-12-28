import { Ionicons } from "@react-native-vector-icons/ionicons";
import { router } from "expo-router";
import { ComponentRef, useEffect, useRef, useState } from "react";
import { ActivityIndicator, Platform, Pressable, StyleSheet, TextInput, View } from "react-native";
import { KeyboardAwareScrollView } from "react-native-keyboard-controller";
import { useSafeAreaInsets } from "react-native-safe-area-context";

import { api } from "@/src/api";
import { useAuth } from "@/src/auth";
import { AquaWave, ClockInLogo } from "@/src/components/BrandMark";
import { StackHeader } from "@/src/components/StackHeader";
import { T } from "@/src/components/ui";
import { font, radius, shadows, spacing, useBreakpoint, useTheme } from "@/src/theme";
import { useToast } from "@/src/toast";
import {
  applyOtpChange,
  classifyOtpError,
  formatCountdown,
  isValidOtpFormat,
  MIN_PASSWORD_LENGTH,
  normalizeEmployeeId,
  normalizeOrgCode,
  OTP_EXPIRY_SECONDS,
  OTP_LENGTH,
  OTP_RESEND_COOLDOWN_SECONDS,
  REGISTER_CONFIRMATION_MESSAGE,
  sanitizeAuthErrorMessage,
  validatePasswordPair,
} from "@/src/utils/auth-flow";

type RegStep = 1 | 2 | 3;

const EMPTY_OTP = Array.from({ length: OTP_LENGTH }, () => "");

export default function RegisterEmployeeScreen() {
  const { applySession } = useAuth();
  const { colors } = useTheme();
  const { isMobile } = useBreakpoint();
  const insets = useSafeAreaInsets();
  const toast = useToast();

  const [step, setStep] = useState<RegStep>(1);
  const [orgCode, setOrgCode] = useState("");
  const [employeeId, setEmployeeId] = useState("");

  const [otpDigits, setOtpDigits] = useState<string[]>(EMPTY_OTP);
  const [expirySec, setExpirySec] = useState(0);
  const [resendSec, setResendSec] = useState(0);

  const [password, setPassword] = useState("");
  const [confirmPassword, setConfirmPassword] = useState("");
  const [showPassword, setShowPassword] = useState(false);
  const [showConfirmPassword, setShowConfirmPassword] = useState(false);

  const [error, setError] = useState("");
  const [needsNewCode, setNeedsNewCode] = useState(false);
  const [busy, setBusy] = useState(false);
  const [resending, setResending] = useState(false);
  const [focusedField, setFocusedField] = useState<"orgCode" | "employeeId" | "password" | "confirmPassword" | null>(null);
  const [focusedOtpIdx, setFocusedOtpIdx] = useState<number | null>(null);

  const inFlightRef = useRef(false);
  const otpRefs = useRef<(ComponentRef<typeof TextInput> | null)[]>([]);
  const timersActive = expirySec > 0 || resendSec > 0;

  // Countdown timer for 10-minute OTP expiry and 60-second resend cooldown
  useEffect(() => {
    if (step === 1 || !timersActive) return;
    const id = setInterval(() => {
      setExpirySec((prev) => (prev > 0 ? prev - 1 : 0));
      setResendSec((prev) => (prev > 0 ? prev - 1 : 0));
    }, 1000);
    return () => clearInterval(id);
  }, [step, timersActive]);

  // Clear sensitive temporary state on unmount/abandonment
  useEffect(() => {
    return () => {
      setOtpDigits(EMPTY_OTP);
      setPassword("");
      setConfirmPassword("");
    };
  }, []);

  const otpCode = otpDigits.join("");
  const otpComplete = isValidOtpFormat(otpCode);
  const pwValidation = validatePasswordPair(password, confirmPassword);
  const step1Valid = normalizeOrgCode(orgCode).length >= 2 && normalizeEmployeeId(employeeId).length >= 2;

  function clearSensitiveFields() {
    setOtpDigits(EMPTY_OTP);
    setPassword("");
    setConfirmPassword("");
    setShowPassword(false);
    setShowConfirmPassword(false);
  }

  async function requestVerificationCode(isResend: boolean) {
    if (inFlightRef.current) return;
    const normOrg = normalizeOrgCode(orgCode);
    const normEmp = normalizeEmployeeId(employeeId);
    if (normOrg.length < 2 || normEmp.length < 2) {
      setError("Please enter both your Organisation Code and Employee ID.");
      return;
    }

    inFlightRef.current = true;
    setError("");
    setNeedsNewCode(false);
    if (isResend) setResending(true);
    else setBusy(true);

    try {
      const res = await api<{
        ok?: boolean;
        expires_in_minutes?: number;
        cooldown_seconds?: number;
      }>("/auth/register-employee/initiate", {
        method: "POST",
        body: {
          org_code: normOrg,
          employee_code: normEmp,
          is_resend: isResend,
        },
      });
      const expSeconds =
        typeof res?.expires_in_minutes === "number" && res.expires_in_minutes > 0
          ? res.expires_in_minutes * 60
          : OTP_EXPIRY_SECONDS;
      const cdSeconds =
        typeof res?.cooldown_seconds === "number" && res.cooldown_seconds > 0
          ? res.cooldown_seconds
          : OTP_RESEND_COOLDOWN_SECONDS;

      setOtpDigits(EMPTY_OTP);
      setExpirySec(expSeconds);
      setResendSec(cdSeconds);
      setStep(2);
      setTimeout(() => otpRefs.current[0]?.focus(), 80);
    } catch (err: unknown) {
      setError(
        sanitizeAuthErrorMessage(
          err,
          "Unable to send a verification code right now. Please try again in a moment.",
        ),
      );
    } finally {
      inFlightRef.current = false;
      setBusy(false);
      setResending(false);
    }
  }

  function handleOtpChange(index: number, raw: string) {
    setError("");
    setNeedsNewCode(false);
    const { digits, nextIndex } = applyOtpChange(otpDigits, index, raw);
    setOtpDigits(digits);
    if (raw.length > 0 && nextIndex !== index) {
      otpRefs.current[nextIndex]?.focus();
    }
  }

  function handleOtpKeyPress(index: number, key: string) {
    if (key === "Backspace" && !otpDigits[index] && index > 0) {
      const next = [...otpDigits];
      next[index - 1] = "";
      setOtpDigits(next);
      otpRefs.current[index - 1]?.focus();
    }
  }

  function handleContinueToPassword() {
    setError("");
    if (expirySec <= 0) {
      setNeedsNewCode(true);
      setError("This verification code has expired. Please request a new code.");
      return;
    }
    if (!otpComplete) {
      setError("Please enter all 6 digits of your verification code.");
      return;
    }
    setStep(3);
  }

  function handleBackToStep1() {
    clearSensitiveFields();
    setError("");
    setNeedsNewCode(false);
    setExpirySec(0);
    setResendSec(0);
    setStep(1);
  }

  function handleReturnToOtpStep() {
    setError("");
    setNeedsNewCode(false);
    setOtpDigits(EMPTY_OTP);
    setStep(2);
    setTimeout(() => otpRefs.current[0]?.focus(), 80);
  }

  async function completeRegistration() {
    if (inFlightRef.current) return;
    setError("");
    setNeedsNewCode(false);

    if (!otpComplete) {
      setNeedsNewCode(true);
      setError("Please enter a valid 6-digit verification code.");
      return;
    }
    if (!pwValidation.valid) {
      setError(
        pwValidation.passwordError ??
          pwValidation.confirmError ??
          `Password must be at least ${MIN_PASSWORD_LENGTH} characters and match.`,
      );
      return;
    }

    inFlightRef.current = true;
    setBusy(true);
    try {
      const res = await api<any>("/auth/register-employee/complete", {
        method: "POST",
        body: {
          org_code: normalizeOrgCode(orgCode),
          employee_code: normalizeEmployeeId(employeeId),
          verification_code: otpCode,
          password,
          confirm_password: confirmPassword,
        },
      });
      clearSensitiveFields();
      const u = await applySession(res);
      toast(`Account activated! Welcome, ${u.name.split(" ")[0]}.`);
      router.replace(u.role === "super_admin" ? "/super-admin" : "/(tabs)");
    } catch (err: unknown) {
      const classified = classifyOtpError(err);
      setError(classified.message);
      if (classified.kind === "expired" || classified.kind === "exhausted" || classified.kind === "invalid") {
        setNeedsNewCode(true);
      }
    } finally {
      inFlightRef.current = false;
      setBusy(false);
    }
  }

  const stepsMeta: { num: RegStep; label: string }[] = [
    { num: 1, label: "Account" },
    { num: 2, label: "Verify" },
    { num: 3, label: "Password" },
  ];

  return (
    <View style={{ flex: 1, backgroundColor: colors.surface }} testID="register-employee-screen">
      <AquaWave />
      <StackHeader title="Activate Account" />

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

          {/* 3-Step Indicator */}
          <View style={styles.stepperRow} testID="reg-stepper">
            {stepsMeta.map((item, idx) => {
              const active = step === item.num;
              const completed = step > item.num;
              return (
                <View key={item.num} style={styles.stepItem}>
                  <View
                    style={[
                      styles.stepDot,
                      {
                        backgroundColor: active || completed ? colors.brandPrimary : colors.surface,
                        borderColor: active || completed ? colors.brandPrimary : colors.borderStrong,
                      },
                    ]}
                  >
                    {completed ? (
                      <Ionicons name="checkmark" size={13} color={colors.onBrandPrimary} />
                    ) : (
                      <T
                        variant="caption"
                        style={{
                          fontFamily: font.semibold,
                          color: active ? colors.onBrandPrimary : colors.muted,
                          fontSize: 11,
                        }}
                      >
                        {item.num}
                      </T>
                    )}
                  </View>
                  <T
                    variant="caption"
                    style={{
                      fontFamily: active ? font.semibold : font.regular,
                      color: active ? colors.onSurface : colors.muted,
                    }}
                  >
                    {item.label}
                  </T>
                  {idx < stepsMeta.length - 1 && (
                    <View
                      style={[
                        styles.stepConnector,
                        { backgroundColor: completed ? colors.brandPrimary : colors.border },
                      ]}
                    />
                  )}
                </View>
              );
            })}
          </View>

          {/* STEP 1 — Activate your account */}
          {step === 1 && (
            <View style={{ gap: spacing.md }} testID="reg-step-1">
              <View style={{ gap: 4 }}>
                <T variant="h2" style={{ color: colors.onSurface }}>
                  Activate your account
                </T>
                <T variant="body" color="muted">
                  Enter your Organisation Code and Employee ID assigned by HR.
                </T>
              </View>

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
                    testID="reg-org-code"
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
                    testID="reg-employee-id"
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
                    onSubmitEditing={() => {
                      if (step1Valid && !busy) requestVerificationCode(false);
                    }}
                    style={[styles.input, { color: colors.onSurface }]}
                  />
                </View>
              </View>

              {!!error && (
                <View
                  style={[styles.errorBox, { backgroundColor: colors.errorSoft, borderColor: colors.error }]}
                  testID="reg-error"
                >
                  <Ionicons name="alert-circle-outline" size={18} color={colors.error} />
                  <T variant="body" color="error" style={{ flex: 1 }}>
                    {error}
                  </T>
                </View>
              )}

              <Pressable
                testID="reg-initiate-btn"
                disabled={!step1Valid || busy}
                onPress={() => requestVerificationCode(false)}
                style={({ pressed }) => [
                  styles.primaryBtn,
                  {
                    backgroundColor: colors.brandPrimary,
                    opacity: !step1Valid || busy ? 0.5 : pressed ? 0.88 : 1,
                  },
                ]}
              >
                {busy ? (
                  <ActivityIndicator color={colors.onBrandPrimary} />
                ) : (
                  <T variant="h3" color={colors.onBrandPrimary} style={{ fontSize: 15, fontFamily: font.semibold }}>
                    Send verification code
                  </T>
                )}
              </Pressable>

              <View style={styles.footerRow}>
                <T variant="body" color="muted">
                  Already registered?{" "}
                </T>
                <Pressable testID="reg-go-login" onPress={() => router.replace("/login")} hitSlop={8}>
                  <T variant="bodyMedium" color="brandPrimary" style={{ fontFamily: font.semibold }}>
                    Sign in
                  </T>
                </Pressable>
              </View>
            </View>
          )}

          {/* STEP 2 — Verify your email */}
          {step === 2 && (
            <View style={{ gap: spacing.md }} testID="reg-step-2">
              <View style={{ gap: 4 }}>
                <T variant="h2" style={{ color: colors.onSurface }}>
                  Verify your email
                </T>
                <View
                  style={[styles.infoBox, { backgroundColor: colors.infoPanel, borderColor: colors.border }]}
                  testID="reg-generic-message"
                >
                  <Ionicons name="mail-outline" size={18} color={colors.brandPrimary} style={{ marginTop: 1 }} />
                  <T variant="caption" color="onSurface" style={{ flex: 1, lineHeight: 19 }}>
                    {REGISTER_CONFIRMATION_MESSAGE}
                  </T>
                </View>
              </View>

              <View style={{ gap: 8 }}>
                <T variant="caption" style={{ fontFamily: font.semibold, color: colors.onSurface }}>
                  6-digit verification code
                </T>
                <View style={styles.otpRow} testID="reg-otp-container">
                  {otpDigits.map((digit, idx) => (
                    <TextInput
                      key={idx}
                      ref={(el) => {
                        otpRefs.current[idx] = el;
                      }}
                      testID={`reg-otp-${idx}`}
                      accessibilityLabel={`Verification code digit ${idx + 1} of ${OTP_LENGTH}`}
                      value={digit}
                      onChangeText={(txt) => handleOtpChange(idx, txt)}
                      onKeyPress={(e) => handleOtpKeyPress(idx, e.nativeEvent.key)}
                      keyboardType="number-pad"
                      inputMode="numeric"
                      textContentType={idx === 0 ? "oneTimeCode" : "none"}
                      autoComplete={idx === 0 ? "one-time-code" : "off"}
                      maxLength={OTP_LENGTH}
                      selectTextOnFocus
                      onFocus={() => setFocusedOtpIdx(idx)}
                      onBlur={() => setFocusedOtpIdx((prev) => (prev === idx ? null : prev))}
                      style={[
                        styles.otpBox,
                        {
                          backgroundColor: "#FFFFFF",
                          borderColor: focusedOtpIdx === idx || digit ? "#2563EB" : "#E2E8F0",
                          color: colors.onSurface,
                        },
                        focusedOtpIdx === idx && styles.inputBoxFocused,
                      ]}
                    />
                  ))}
                </View>
                <T variant="caption" color="muted">
                  Your code will be verified by the server when you set your password in the next step.
                </T>
              </View>

              {/* Expiry & Resend Timers */}
              <View style={[styles.timerPanel, { backgroundColor: colors.surface, borderColor: colors.border }]}>
                <View style={styles.timerRow}>
                  <Ionicons
                    name="time-outline"
                    size={16}
                    color={expirySec > 0 ? colors.brandPrimary : colors.error}
                  />
                  <T
                    variant="caption"
                    testID="reg-expiry-timer"
                    style={{
                      color: expirySec > 0 ? colors.onSurface : colors.error,
                      fontFamily: font.medium,
                    }}
                  >
                    {expirySec > 0
                      ? `Code expires in ${formatCountdown(expirySec)}`
                      : "Code expired — request a new verification code"}
                  </T>
                </View>

                <Pressable
                  testID="reg-resend-btn"
                  disabled={resendSec > 0 || resending}
                  onPress={() => requestVerificationCode(true)}
                  style={({ pressed }) => [
                    styles.resendBtn,
                    {
                      borderColor: resendSec > 0 ? colors.border : colors.brandPrimary,
                      opacity: resendSec > 0 || resending ? 0.55 : pressed ? 0.8 : 1,
                    },
                  ]}
                >
                  {resending ? (
                    <ActivityIndicator size="small" color={colors.brandPrimary} />
                  ) : (
                    <T
                      variant="caption"
                      style={{
                        color: resendSec > 0 ? colors.muted : colors.brandPrimary,
                        fontFamily: font.semibold,
                      }}
                    >
                      {resendSec > 0 ? `Resend code in ${resendSec}s` : "Resend verification code"}
                    </T>
                  )}
                </Pressable>
              </View>

              {!!error && (
                <View
                  style={[styles.errorBox, { backgroundColor: colors.errorSoft, borderColor: colors.error }]}
                  testID="reg-error"
                >
                  <Ionicons name="alert-circle-outline" size={18} color={colors.error} />
                  <T variant="body" color="error" style={{ flex: 1 }}>
                    {error}
                  </T>
                </View>
              )}

              <Pressable
                testID="reg-otp-continue-btn"
                disabled={!otpComplete || expirySec <= 0 || resending}
                onPress={handleContinueToPassword}
                style={({ pressed }) => [
                  styles.primaryBtn,
                  {
                    backgroundColor: colors.brandPrimary,
                    opacity: !otpComplete || expirySec <= 0 || resending ? 0.5 : pressed ? 0.88 : 1,
                  },
                ]}
              >
                <T variant="h3" color={colors.onBrandPrimary} style={{ fontSize: 15, fontFamily: font.semibold }}>
                  Continue
                </T>
              </Pressable>

              <Pressable
                testID="reg-back-step1-btn"
                onPress={handleBackToStep1}
                style={({ pressed }) => [
                  styles.secondaryBtn,
                  { borderColor: colors.borderStrong, opacity: pressed ? 0.8 : 1 },
                ]}
              >
                <T variant="bodyMedium" color="onSurface" style={{ fontFamily: font.medium }}>
                  Change organisation or employee ID
                </T>
              </Pressable>
            </View>
          )}

          {/* STEP 3 — Create password */}
          {step === 3 && (
            <View style={{ gap: spacing.md }} testID="reg-step-3">
              <View style={{ gap: 4 }}>
                <T variant="h2" style={{ color: colors.onSurface }}>
                  Create password
                </T>
                <T variant="body" color="muted">
                  Choose a strong password of at least {MIN_PASSWORD_LENGTH} characters to activate your account.
                </T>
              </View>

              <View style={{ gap: 6 }}>
                <T variant="caption" style={{ fontFamily: font.semibold, color: colors.onSurface }}>
                  New password
                </T>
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
                    testID="reg-password"
                    accessibilityLabel="New password"
                    value={password}
                    onChangeText={(v) => {
                      setError("");
                      setPassword(v);
                    }}
                    onFocus={() => setFocusedField("password")}
                    onBlur={() => setFocusedField((f) => (f === "password" ? null : f))}
                    secureTextEntry={!showPassword}
                    placeholder={`At least ${MIN_PASSWORD_LENGTH} characters`}
                    placeholderTextColor={colors.muted}
                    autoCapitalize="none"
                    autoCorrect={false}
                    textContentType="newPassword"
                    style={[styles.input, { color: colors.onSurface }]}
                  />
                  <Pressable
                    testID="reg-toggle-password"
                    accessibilityLabel={showPassword ? "Hide new password" : "Show new password"}
                    onPress={() => setShowPassword((v) => !v)}
                    hitSlop={10}
                  >
                    <Ionicons
                      name={showPassword ? "eye-off-outline" : "eye-outline"}
                      size={20}
                      color={colors.muted}
                    />
                  </Pressable>
                </View>
                {!!pwValidation.passwordError && (
                  <T variant="caption" color="error" testID="reg-password-hint">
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
                    testID="reg-confirm-password"
                    accessibilityLabel="Confirm password"
                    value={confirmPassword}
                    onChangeText={(v) => {
                      setError("");
                      setConfirmPassword(v);
                    }}
                    onFocus={() => setFocusedField("confirmPassword")}
                    onBlur={() => setFocusedField((f) => (f === "confirmPassword" ? null : f))}
                    secureTextEntry={!showConfirmPassword}
                    placeholder="Re-enter your password"
                    placeholderTextColor={colors.muted}
                    autoCapitalize="none"
                    autoCorrect={false}
                    textContentType="newPassword"
                    onSubmitEditing={() => {
                      if (pwValidation.valid && !busy) completeRegistration();
                    }}
                    style={[styles.input, { color: colors.onSurface }]}
                  />
                  <Pressable
                    testID="reg-toggle-confirm-password"
                    accessibilityLabel={showConfirmPassword ? "Hide confirm password" : "Show confirm password"}
                    onPress={() => setShowConfirmPassword((v) => !v)}
                    hitSlop={10}
                  >
                    <Ionicons
                      name={showConfirmPassword ? "eye-off-outline" : "eye-outline"}
                      size={20}
                      color={colors.muted}
                    />
                  </Pressable>
                </View>
                {!!pwValidation.confirmError && (
                  <T variant="caption" color="error" testID="reg-confirm-hint">
                    {pwValidation.confirmError}
                  </T>
                )}
              </View>

              {!!error && (
                <View
                  style={[styles.errorBox, { backgroundColor: colors.errorSoft, borderColor: colors.error }]}
                  testID="reg-error"
                >
                  <Ionicons name="alert-circle-outline" size={18} color={colors.error} />
                  <T variant="body" color="error" style={{ flex: 1 }}>
                    {error}
                  </T>
                </View>
              )}

              <Pressable
                testID="reg-complete-btn"
                disabled={!pwValidation.valid || busy}
                onPress={completeRegistration}
                style={({ pressed }) => [
                  styles.primaryBtn,
                  {
                    backgroundColor: colors.brandPrimary,
                    opacity: !pwValidation.valid || busy ? 0.5 : pressed ? 0.88 : 1,
                  },
                ]}
              >
                {busy ? (
                  <ActivityIndicator color={colors.onBrandPrimary} />
                ) : (
                  <T variant="h3" color={colors.onBrandPrimary} style={{ fontSize: 15, fontFamily: font.semibold }}>
                    Activate account
                  </T>
                )}
              </Pressable>

              <Pressable
                testID="reg-retry-otp-btn"
                onPress={handleReturnToOtpStep}
                style={({ pressed }) => [
                  styles.secondaryBtn,
                  {
                    borderColor: needsNewCode ? colors.brandPrimary : colors.borderStrong,
                    opacity: pressed ? 0.8 : 1,
                  },
                ]}
              >
                <T
                  variant="bodyMedium"
                  style={{
                    color: needsNewCode ? colors.brandPrimary : colors.onSurface,
                    fontFamily: font.medium,
                  }}
                >
                  {needsNewCode ? "Enter or request a new verification code" : "Back to verification code"}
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
  stepperRow: {
    flexDirection: "row",
    alignItems: "center",
    justifyContent: "space-between",
    gap: 6,
  },
  stepItem: {
    flexDirection: "row",
    alignItems: "center",
    gap: 6,
    flex: 1,
  },
  stepDot: {
    width: 24,
    height: 24,
    borderRadius: 12,
    borderWidth: 1.5,
    alignItems: "center",
    justifyContent: "center",
  },
  stepConnector: {
    flex: 1,
    height: 2,
    borderRadius: 1,
    marginHorizontal: 2,
  },
  infoBox: {
    flexDirection: "row",
    alignItems: "flex-start",
    gap: 8,
    padding: spacing.md,
    borderRadius: radius.md,
    borderWidth: 1,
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
  otpRow: {
    flexDirection: "row",
    justifyContent: "space-between",
    gap: 8,
  },
  otpBox: {
    flex: 1,
    minWidth: 40,
    maxWidth: 58,
    height: 54,
    borderRadius: 14,
    borderWidth: 1.5,
    textAlign: "center",
    fontFamily: font.semibold,
    fontSize: 20,
    ...(Platform.OS === "web" ? ({ outline: "none", outlineStyle: "none", outlineWidth: 0 } as any) : {}),
  },
  timerPanel: {
    padding: spacing.md,
    borderRadius: radius.md,
    borderWidth: 1,
    gap: spacing.sm,
  },
  timerRow: {
    flexDirection: "row",
    alignItems: "center",
    gap: 6,
  },
  resendBtn: {
    minHeight: 38,
    borderRadius: radius.sm,
    borderWidth: 1,
    alignItems: "center",
    justifyContent: "center",
    paddingHorizontal: spacing.md,
  },
  errorBox: {
    flexDirection: "row",
    alignItems: "center",
    gap: 8,
    padding: 12,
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
  footerRow: {
    flexDirection: "row",
    justifyContent: "center",
    alignItems: "center",
    paddingTop: spacing.xs,
  },
});
