import { router, useLocalSearchParams } from "expo-router";
import { useState } from "react";
import { View } from "react-native";
import { KeyboardAwareScrollView } from "react-native-keyboard-controller";
import { useSafeAreaInsets } from "react-native-safe-area-context";

import { api } from "@/src/api";
import { ClockInLogo } from "@/src/components/BrandMark";
import { StackHeader } from "@/src/components/StackHeader";
import { Button, Card, Field, T } from "@/src/components/ui";
import { radius, spacing, useTheme } from "@/src/theme";
import { useToast } from "@/src/toast";

export default function ResetPasswordScreen() {
  const params = useLocalSearchParams<{ token?: string }>();
  const { colors } = useTheme();
  const insets = useSafeAreaInsets();
  const toast = useToast();

  const [token, setToken] = useState(typeof params.token === "string" ? params.token : "");
  const [newPassword, setNewPassword] = useState("");
  const [confirmPassword, setConfirmPassword] = useState("");
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);

  async function submit() {
    setError("");
    if (newPassword.length < 12) {
      setError("Password must be at least 12 characters long.");
      return;
    }
    if (newPassword !== confirmPassword) {
      setError("New Password and Confirm Password do not match.");
      return;
    }
    setBusy(true);
    try {
      await api("/auth/reset-password", {
        method: "POST",
        body: { token: token.trim(), new_password: newPassword, confirm_password: confirmPassword },
      });
      toast("Password reset successfully — please log in");
      router.replace("/login");
    } catch (err: any) {
      setError(String(err?.message ?? "Invalid or expired reset link"));
    } finally {
      setBusy(false);
    }
  }

  return (
    <View style={{ flex: 1, backgroundColor: colors.surface }} testID="reset-password-screen">
      <StackHeader title="Set New Password" />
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
          <T variant="h2">Create new password</T>
          <View style={{ backgroundColor: colors.infoPanel, padding: spacing.md, borderRadius: radius.md, borderWidth: 1, borderColor: colors.border }}>
            <T variant="caption" color="onSurface">
              Password reset links are single-use and expire after 15 minutes. Your new password must be at least 12 characters long.
            </T>
          </View>

          <Field
            testID="reset-token-input"
            label="Reset Token"
            value={token}
            onChangeText={setToken}
            placeholder="Paste reset token from your institutional email"
            autoCapitalize="none"
          />
          <Field
            testID="reset-new-password"
            label="New Password (min 12 characters)"
            value={newPassword}
            onChangeText={setNewPassword}
            secureTextEntry
            placeholder="At least 12 characters"
          />
          <Field
            testID="reset-confirm-password"
            label="Confirm New Password"
            value={confirmPassword}
            onChangeText={setConfirmPassword}
            secureTextEntry
            placeholder="Re-enter new password"
          />

          {!!error && (
            <T variant="bodyMedium" color="error" testID="reset-error">
              {error}
            </T>
          )}

          <Button
            testID="reset-submit-btn"
            title="Reset Password"
            disabled={token.trim().length < 16 || newPassword.length < 12 || newPassword !== confirmPassword}
            loading={busy}
            onPress={submit}
          />
        </Card>
      </KeyboardAwareScrollView>
    </View>
  );
}
