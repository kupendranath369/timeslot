import { Ionicons } from "@react-native-vector-icons/ionicons";
import { router } from "expo-router";
import { useEffect, useState } from "react";
import { Pressable, ScrollView, StyleSheet, View } from "react-native";
import { useSafeAreaInsets } from "react-native-safe-area-context";

import { useAuth } from "@/src/auth";
import { AuthenticatedHeader } from "@/src/components/OrgBrandingHeader";
import { NotificationBell } from "@/src/components/NotificationsSheet";
import { EmployeePrivacyCard } from "@/src/components/Stage4B3Panels";
import { Button, Card, Field, Segmented, T } from "@/src/components/ui";
import { setColorScheme, spacing, THEME_KEY, useTheme, useThemePreference } from "@/src/theme";
import { useToast } from "@/src/toast";
import { storage } from "@/src/utils/storage";

const RATING_KEY = "clockin_app_rating";

export default function AppSettingsScreen() {
  const { user, logout } = useAuth();
  const { colors, scheme } = useTheme();
  const pref = useThemePreference();
  const insets = useSafeAreaInsets();
  const toast = useToast();

  const isHrAdmin = user?.role === "hr_admin" || user?.role === "org_admin";
  const isHodOrPrincipal = user?.role === "hod" || user?.role === "principal";

  const quickLinks: { label: string; icon: string; route: string; bg: string; tint: string }[] = [
    { label: "My Profile", icon: "person-outline", route: "/profile", bg: colors.infoPanel, tint: colors.brandPrimary },
    { label: "Payslips", icon: "document-text-outline", route: "/(tabs)/pay", bg: colors.mintPanel, tint: colors.success },
    { label: "Holidays", icon: "sunny-outline", route: "/(tabs)/events", bg: colors.amberPanel, tint: colors.warning },
    { label: "Announcements", icon: "megaphone-outline", route: "/(tabs)/announcements", bg: colors.lavenderPanel, tint: colors.purple },
    { label: "Performance", icon: "trending-up-outline", route: "/(tabs)/performance", bg: colors.attendancePanel, tint: colors.brandPrimary },
    { label: "Workplace", icon: "briefcase-outline", route: "/workplace", bg: colors.infoPanel, tint: colors.brandPrimary },
    ...(isHodOrPrincipal
      ? [{ label: user?.role === "principal" ? "Principal Dashboard" : "Department Dashboard", icon: "people-outline", route: "/(tabs)/department", bg: colors.mintPanel, tint: colors.success }]
      : []),
    ...(isHodOrPrincipal || isHrAdmin
      ? [{ label: "Approvals", icon: "checkmark-done-outline", route: "/(tabs)/workflow-approvals", bg: colors.amberPanel, tint: colors.warning }]
      : []),
    ...(isHrAdmin
      ? [{ label: "HR Admin Portal", icon: "business-outline", route: "/org-admin", bg: colors.lavenderPanel, tint: colors.purple }]
      : []),
  ];

  const [rating, setRating] = useState(0);
  const [feedback, setFeedback] = useState("");
  const [ratedSaved, setRatedSaved] = useState(false);

  useEffect(() => {
    storage.getItem<string>(RATING_KEY, "").then((raw) => {
      const n = parseInt(raw || "0", 10);
      if (n >= 1 && n <= 5) {
        setRating(n);
        setRatedSaved(true);
      }
    });
  }, []);

  async function submitRating() {
    if (!rating) return;
    await storage.setItem(RATING_KEY, String(rating));
    setRatedSaved(true);
    setFeedback("");
    toast(`Thank you for rating Clock-In ${rating}/5 stars!`);
  }

  return (
    <View style={{ flex: 1, backgroundColor: colors.surface }} testID="app-settings-screen">
      <AuthenticatedHeader
        title="More & Settings"
        right={<NotificationBell />}
      />

      <ScrollView
        contentContainerStyle={{
          padding: spacing.lg,
          gap: spacing.lg,
          paddingBottom: insets.bottom + spacing.xl,
          maxWidth: 720,
          width: "100%",
          alignSelf: "center",
        }}
      >
        {/* Quick Navigation Hub */}
        <View style={{ flexDirection: "row", flexWrap: "wrap", gap: spacing.sm }} testID="more-hub-grid">
          {quickLinks.map((item) => (
            <Pressable
              key={item.route}
              onPress={() => router.push(item.route as any)}
              style={({ pressed }) => ({
                flexBasis: "47%",
                flexGrow: 1,
                minWidth: 140,
                minHeight: 68,
                padding: spacing.md,
                borderRadius: 14,
                borderWidth: 1,
                borderColor: colors.border,
                backgroundColor: item.bg,
                flexDirection: "row",
                alignItems: "center",
                gap: spacing.sm,
                opacity: pressed ? 0.78 : 1,
              })}
            >
              <View style={[styles.iconBox, { backgroundColor: colors.surfaceSecondary }]}>
                <Ionicons name={item.icon as any} size={18} color={item.tint} />
              </View>
              <T variant="bodyMedium" color="onSurface" numberOfLines={2} style={{ flex: 1 }}>
                {item.label}
              </T>
            </Pressable>
          ))}
        </View>
        {/* Theme Selector (Light / Dark / System) */}
        <Card style={{ gap: spacing.md, borderWidth: 1, borderColor: colors.border }}>
          <View style={{ flexDirection: "row", alignItems: "center", gap: spacing.sm }}>
            <View style={[styles.iconBox, { backgroundColor: colors.brandTertiary }]}>
              <Ionicons name={scheme === "dark" ? "moon" : "sunny"} size={18} color={colors.brandPrimary} />
            </View>
            <View style={{ flex: 1 }}>
              <T variant="h3">App Theme</T>
              <T variant="caption" color="muted">
                Choose Light theme, Dark theme, or follow your device setting
              </T>
            </View>
          </View>
          <Segmented
            testID="settings-theme-toggle"
            value={pref ?? "system"}
            onChange={(v) => {
              setColorScheme(v === "system" ? null : v);
              storage.setItem(THEME_KEY, v);
              toast(`Switched to ${v === "system" ? "System" : v === "dark" ? "Dark" : "Light"} theme`);
            }}
            options={[
              { key: "light", label: "Light" },
              { key: "dark", label: "Dark" },
              { key: "system", label: "System" },
            ]}
          />
        </Card>

        {/* Rate the App */}
        <Card style={{ gap: spacing.md, borderWidth: 1, borderColor: colors.border }}>
          <View style={{ flexDirection: "row", alignItems: "center", gap: spacing.sm }}>
            <View style={[styles.iconBox, { backgroundColor: colors.saffronSoft }]}>
              <Ionicons name="star" size={18} color={colors.saffron} />
            </View>
            <View style={{ flex: 1 }}>
              <T variant="h3">Rate Clock-In</T>
              <T variant="caption" color="muted">
                {ratedSaved ? `You rated Clock-In ${rating} out of 5 stars` : "Enjoying the app? Tap a star to rate your experience"}
              </T>
            </View>
          </View>

          <View style={styles.starsRow}>
            {[1, 2, 3, 4, 5].map((star) => (
              <Pressable
                key={star}
                testID={`rate-star-${star}`}
                onPress={() => {
                  setRating(star);
                  setRatedSaved(false);
                }}
                hitSlop={6}
              >
                <Ionicons
                  name={star <= rating ? "star" : "star-outline"}
                  size={34}
                  color={star <= rating ? "#F59E0B" : colors.muted}
                />
              </Pressable>
            ))}
          </View>

          <Field
            label="Feedback (optional)"
            value={feedback}
            onChangeText={setFeedback}
            placeholder="Tell us what you like or what we can improve..."
            multiline
          />
          <Button
            title={ratedSaved ? "Update Rating" : "Submit Rating"}
            icon="heart-outline"
            disabled={rating === 0}
            onPress={submitRating}
            testID="submit-rating-button"
          />
        </Card>

        <EmployeePrivacyCard />

        {/* About App Version */}
        <Card style={{ gap: spacing.sm, borderWidth: 1, borderColor: colors.border }}>
          <View style={{ flexDirection: "row", alignItems: "center", gap: spacing.sm }}>
            <View style={[styles.iconBox, { backgroundColor: colors.infoSoft }]}>
              <Ionicons name="information-circle-outline" size={20} color={colors.info} />
            </View>
            <T variant="h3">About Clock-In</T>
          </View>
          <View style={styles.aboutRow}>
            <T variant="body" color="muted">App Name</T>
            <T variant="bodyMedium">Clock-In HRMS &amp; Attendance</T>
          </View>
          <View style={styles.aboutRow}>
            <T variant="body" color="muted">Version</T>
            <T variant="bodyMedium" testID="app-version-text">v2.0.0 (Build 2026.12)</T>
          </View>
          <View style={styles.aboutRow}>
            <T variant="body" color="muted">Platform</T>
            <T variant="bodyMedium">Multi-Tenant Workforce Suite</T>
          </View>
        </Card>

        <Button
          variant="danger"
          title="Sign Out"
          icon="log-out-outline"
          onPress={async () => {
            await logout();
            router.replace("/login");
          }}
        />
      </ScrollView>
    </View>
  );
}

const styles = StyleSheet.create({
  header: { flexDirection: "row", alignItems: "center", paddingHorizontal: spacing.lg, paddingBottom: spacing.sm, borderBottomWidth: StyleSheet.hairlineWidth },
  iconBox: { width: 38, height: 38, borderRadius: 12, alignItems: "center", justifyContent: "center" },
  starsRow: { flexDirection: "row", justifyContent: "center", gap: spacing.md, paddingVertical: spacing.xs },
  aboutRow: { flexDirection: "row", justifyContent: "space-between", alignItems: "center", paddingVertical: 4 },
});
