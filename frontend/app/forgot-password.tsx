import { router } from "expo-router";
import { useState } from "react";
import { View } from "react-native";
import { KeyboardAwareScrollView } from "react-native-keyboard-controller";
import { useSafeAreaInsets } from "react-native-safe-area-context";

import { api } from "@/src/api";
import { ClockInLogo } from "@/src/components/BrandMark";
import { StackHeader } from "@/src/components/StackHeader";
import { Button, Card, Field, T } from "@/src/components/ui";
import { radius, spacing, useTheme } from "@/src/theme";

export default function ForgotPasswordScreen() {
  const { colors } = useTheme();
  const insets = useSafeAreaInsets();

  const [employeeId, setEmployeeId] = useState("");
  const [orgCode, setOrgCode] = useState("");
  const [needOrgCode, setNeedOrgCode] = useState(false);
  const [confirmation, setConfirmation] = useState("");
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);

  async function submit() {
    setError("");
    setConfirmation("");
    setBusy(true);
    try {
      const res = await api<any>("/auth/forgot-password", {
        method: "POST",
        body: {
          employee_code: employeeId.trim(),
          ...(needOrgCode && orgCode.trim() ? { org_code: orgCode.trim() } : {}),
        },
      });
      if (res.require_org_code) {
        setNeedOrgCode(true);
        setError(res.message);
      } else {
        setConfirmation(
          res.message ??
            "If your account is eligible, a password reset link will be sent to your registered institutional email address.",
        );
      }
    } catch (err: any) {
      setError(String(err?.message ?? "Request failed. Please try again later."));
    } finally {
      setBusy(false);
    }
  }

  return (
    <View style={{ flex: 1, backgroundColor: colors.surface }} testID="forgot-password-screen">
      <StackHeader title="Forgot Password" />
      <KeyboardAwareScrollView
        bottomOffset={24}
        keyboardShouldPersistTaps="handled"
        contentContainerStyle={{
          padding: spacing.lg,
          paddingBottom: insets.bottom + spacing.xl,
          maxWidth: 460,
          width: "100%",
          alignSelf: "center",
          gap: spacing.lg,
        }}
      >
        <View style={{ alignItems: "flex-start" }}>
          <ClockInLogo size={32} wordmarkSize={19} />
        </View>
        <Card style={{ gap: spacing.md }}>
          <T variant="h2">Reset your password</T>
          <View style={{ backgroundColor: colors.infoPanel, padding: spacing.md, borderRadius: radius.md, borderWidth: 1, borderColor: colors.border }}>
            <T variant="caption" color="onSurface">
              Enter your Employee ID. A single-use password reset link (valid for 15 minutes) will be sent only to your HR-registered institutional email address.
            </T>
          </View>

          <Field
            testID="forgot-employee-id"
            label="Employee ID"
            value={employeeId}
            onChangeText={setEmployeeId}
            placeholder="e.g. EMP001"
            autoCapitalize="characters"
          />

          {needOrgCode && (
            <Field
              testID="forgot-org-code"
              label="Organisation Code"
              value={orgCode}
              onChangeText={setOrgCode}
              placeholder="Organisation Code"
              autoCapitalize="characters"
            />
          )}

          {!!error && (
            <T variant="bodyMedium" color="error" testID="forgot-error">
              {error}
            </T>
          )}

          {!!confirmation && (
            <T variant="bodyMedium" color="brandPrimary" testID="forgot-confirmation">
              {confirmation}
            </T>
          )}

          <Button
            testID="forgot-submit-btn"
            title="Send Reset Link"
            disabled={employeeId.trim().length < 2}
            loading={busy}
            onPress={submit}
          />

          <Button
            small
            variant="secondary"
            title="Have a Reset Token? Enter Token"
            onPress={() => router.push("/reset-password" as any)}
          />
        </Card>
      </KeyboardAwareScrollView>
    </View>
  );
}
