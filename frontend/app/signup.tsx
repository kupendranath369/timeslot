import { Ionicons } from "@react-native-vector-icons/ionicons";
import { router } from "expo-router";
import { useState } from "react";
import { Pressable, StyleSheet, View } from "react-native";
import { KeyboardAwareScrollView } from "react-native-keyboard-controller";
import { useSafeAreaInsets } from "react-native-safe-area-context";

import { api } from "@/src/api";
import { useAuth } from "@/src/auth";
import { StackHeader } from "@/src/components/StackHeader";
import { Button, Card, Field, T } from "@/src/components/ui";
import { spacing, useTheme } from "@/src/theme";
import { useToast } from "@/src/toast";

export default function RegisterEmployeeScreen() {
  const { applySession } = useAuth();
  const { colors } = useTheme();
  const insets = useSafeAreaInsets();
  const toast = useToast();

  const [step, setStep] = useState<"verify" | "complete">("verify");
  const [employeeId, setEmployeeId] = useState("");
  const [orgCode, setOrgCode] = useState("");
  const [needOrgCode, setNeedOrgCode] = useState(false);
  const [alreadyActivated, setAlreadyActivated] = useState(false);
  const [maskedEmail, setMaskedEmail] = useState("");

  const [verificationCode, setVerificationCode] = useState("");
  const [password, setPassword] = useState("");
  const [confirmPassword, setConfirmPassword] = useState("");
  const [showPw, setShowPw] = useState(false);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);

  async function initiateVerification() {
    setError("");
    setAlreadyActivated(false);
    setBusy(true);
    try {
      const res = await api<any>("/auth/register-employee/initiate", {
        method: "POST",
        body: {
          employee_code: employeeId.trim(),
          ...(needOrgCode && orgCode.trim() ? { org_code: orgCode.trim() } : {}),
        },
      });
      setMaskedEmail(res.masked_email ?? "");
      setStep("complete");
      toast(res.message ?? "Verification code sent to your institutional email");
    } catch (err: any) {
      const msg = String(err?.message ?? "Unable to verify your employee details. Please contact your HR administrator.");
      if (err?.data?.require_org_code || msg.toLowerCase().includes("organisation code")) setNeedOrgCode(true);
      if (msg.toLowerCase().includes("already activated")) setAlreadyActivated(true);
      setError(msg);
    } finally {
      setBusy(false);
    }
  }

  async function completeRegistration() {
    setError("");
    if (password.length < 12) {
      setError("Password must be at least 12 characters long.");
      return;
    }
    if (password !== confirmPassword) {
      setError("Password and Confirm Password do not match.");
      return;
    }
    setBusy(true);
    try {
      const res = await api<any>("/auth/register-employee/complete", {
        method: "POST",
        body: {
          employee_code: employeeId.trim(),
          ...(needOrgCode && orgCode.trim() ? { org_code: orgCode.trim() } : {}),
          verification_code: verificationCode.trim(),
          password,
          confirm_password: confirmPassword,
        },
      });
      const u = await applySession(res);
      toast(`Account activated! Welcome, ${u.name}`);
      router.replace("/(tabs)");
    } catch (err: any) {
      setError(String(err?.message ?? "Could not complete registration"));
    } finally {
      setBusy(false);
    }
  }

  return (
    <View style={{ flex: 1, backgroundColor: colors.surface }} testID="register-employee-screen">
      <StackHeader title="Register Employee" />
      <KeyboardAwareScrollView
        bottomOffset={24}
        keyboardShouldPersistTaps="handled"
        contentContainerStyle={{
          padding: spacing.lg,
          paddingBottom: insets.bottom + spacing.xl,
          maxWidth: 480,
          width: "100%",
          alignSelf: "center",
          gap: spacing.lg,
        }}
      >
        <Card style={{ gap: spacing.md }}>
          <T variant="h3">
            {step === "verify" ? "Verify Your Employee ID" : "Verify Email & Set Password"}
          </T>
          <T variant="caption" color="muted">
            {step === "verify"
              ? "Enter the Employee ID assigned by your HR administrator. A single-use verification code will be sent to your registered institutional email."
              : `Enter the verification code sent to ${maskedEmail || "your registered institutional email"} and create a secure password (minimum 12 characters).`}
          </T>

          <Field
            testID="reg-employee-id"
            label="Employee ID"
            value={employeeId}
            onChangeText={setEmployeeId}
            placeholder="e.g. SIT005"
            autoCapitalize="characters"
            editable={step === "verify"}
          />

          {needOrgCode && (
            <Field
              testID="reg-org-code"
              label="Organisation Code"
              value={orgCode}
              onChangeText={setOrgCode}
              placeholder="Enter your institution/company code"
              autoCapitalize="characters"
              editable={step === "verify"}
            />
          )}

          {step === "complete" && (
            <>
              <Field
                testID="reg-verification-code"
                label="Institutional Email Verification Code"
                value={verificationCode}
                onChangeText={setVerificationCode}
                placeholder="6-digit code from institutional email"
                keyboardType="number-pad"
              />
              <View style={{ gap: 4 }}>
                <Field
                  testID="reg-password"
                  label="Password (min 12 characters)"
                  value={password}
                  onChangeText={setPassword}
                  secureTextEntry={!showPw}
                  placeholder="At least 12 characters"
                />
                <Field
                  testID="reg-confirm-password"
                  label="Confirm Password"
                  value={confirmPassword}
                  onChangeText={setConfirmPassword}
                  secureTextEntry={!showPw}
                  placeholder="Re-enter password"
                />
                <Pressable onPress={() => setShowPw((v) => !v)} style={styles.toggleRow}>
                  <Ionicons name={showPw ? "eye-off-outline" : "eye-outline"} size={18} color={colors.muted} />
                  <T variant="caption" color="muted">{showPw ? "Hide passwords" : "Show passwords"}</T>
                </Pressable>
              </View>
            </>
          )}

          {!!error && (
            <T variant="bodyMedium" color="error" testID="reg-error">
              {error}
            </T>
          )}

          {alreadyActivated && (
            <View style={{ flexDirection: "row", gap: spacing.sm }}>
              <View style={{ flex: 1 }}>
                <Button small title="Go to Login" onPress={() => router.replace("/login")} />
              </View>
              <View style={{ flex: 1 }}>
                <Button small variant="secondary" title="Forgot Password" onPress={() => router.push("/forgot-password" as any)} />
              </View>
            </View>
          )}

          {step === "verify" ? (
            <Button
              testID="reg-initiate-btn"
              title="Verify & Send Code"
              disabled={employeeId.trim().length < 2}
              loading={busy}
              onPress={initiateVerification}
            />
          ) : (
            <View style={{ gap: spacing.sm }}>
              <Button
                testID="reg-complete-btn"
                title="Activate Account"
                disabled={verificationCode.trim().length < 6 || password.length < 12 || password !== confirmPassword}
                loading={busy}
                onPress={completeRegistration}
              />
              <Button
                small
                variant="secondary"
                title="Back / Resend Code"
                onPress={() => {
                  setStep("verify");
                  setError("");
                }}
              />
            </View>
          )}
        </Card>
      </KeyboardAwareScrollView>
    </View>
  );
}

const styles = StyleSheet.create({
  toggleRow: { flexDirection: "row", alignItems: "center", gap: 6, marginTop: 4 },
});
