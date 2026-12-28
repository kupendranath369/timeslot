import { Ionicons } from "@react-native-vector-icons/ionicons";
import { router } from "expo-router";
import { useEffect, useState } from "react";
import { Pressable, ScrollView, StyleSheet, Text, View } from "react-native";
import { useSafeAreaInsets } from "react-native-safe-area-context";

import { useAuth } from "@/src/auth";
import { NotificationBell } from "@/src/components/NotificationsSheet";
import { AuthenticatedHeader } from "@/src/components/OrgBrandingHeader";
import { EmployeePrivacyCard } from "@/src/components/Stage4B3Panels";
import { Button, Card, Field, Segmented } from "@/src/components/ui";
import { serifFont, setColorScheme, spacing, THEME_KEY, useTheme, useThemePreference } from "@/src/theme";
import { useToast } from "@/src/toast";
import { storage } from "@/src/utils/storage";

const RATING_KEY = "clockin_app_rating";

type MenuItem = {
  id: string;
  label: string;
  subtitle?: string;
  icon: string;
  tint: string;
  bg: string;
  onPress: () => void;
};

export default function AppSettingsScreen() {
  const { user, logout } = useAuth();
  const { colors, scheme } = useTheme();
  const pref = useThemePreference();
  const insets = useSafeAreaInsets();
  const toast = useToast();

  const isHrAdmin = user?.role === "hr_admin" || user?.role === "org_admin";
  const isHodOrPrincipal = user?.role === "hod" || user?.role === "principal";

  const [showSettingsPanel, setShowSettingsPanel] = useState(false);
  const [showHelpPanel, setShowHelpPanel] = useState(false);
  const [showPrivacyPanel, setShowPrivacyPanel] = useState(false);
  const [showAboutPanel, setShowAboutPanel] = useState(false);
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

  const personalItems: MenuItem[] = [
    {
      id: "personal-info",
      label: "Personal Information",
      subtitle: "Photo, contact & emergency details",
      icon: "person-outline",
      tint: "#2563EB",
      bg: "#DDF0FF",
      onPress: () => router.push("/profile" as any),
    },
    {
      id: "official-info",
      label: "Official Information",
      subtitle: "Employee ID, department & designation",
      icon: "id-card-outline",
      tint: "#0F766E",
      bg: "#DDF8F5",
      onPress: () => router.push("/profile" as any),
    },
    {
      id: "change-password",
      label: "Change Password",
      subtitle: "Update your account password",
      icon: "lock-closed-outline",
      tint: "#7C3AED",
      bg: "#E9E5FF",
      onPress: () => router.push("/profile" as any),
    },
  ];

  const workplaceItems: MenuItem[] = [
    {
      id: "workplace-details",
      label: "Workplace Details",
      subtitle: "Assigned office & geofence location",
      icon: "briefcase-outline",
      tint: "#2563EB",
      bg: "#DDF0FF",
      onPress: () => router.push("/workplace" as any),
    },
    {
      id: "expense-claims",
      label: "Expense Claims",
      subtitle: "Submit & track reimbursements",
      icon: "receipt-outline",
      tint: "#D97706",
      bg: "#FFF3D6",
      onPress: () => router.push("/(tabs)/pay?seg=claims" as any),
    },
    {
      id: "employee-documents",
      label: "Employee Documents",
      subtitle: "Letters, certificates & HR records",
      icon: "folder-outline",
      tint: "#059669",
      bg: "#DDF8EF",
      onPress: () => router.push("/(tabs)/pay?seg=documents" as any),
    },
    ...(isHodOrPrincipal
      ? [
          {
            id: "role-dept-dashboard",
            label: user?.role === "principal" ? "Principal Dashboard" : "Department Dashboard",
            subtitle: "Team attendance & institutional insights",
            icon: "people-outline",
            tint: "#0F766E",
            bg: "#DDF8F5",
            onPress: () => router.push("/(tabs)/department" as any),
          },
        ]
      : []),
    ...(isHodOrPrincipal || isHrAdmin
      ? [
          {
            id: "role-approvals",
            label: "Approvals",
            subtitle: "Pending leave & regularisation queue",
            icon: "checkmark-done-outline",
            tint: "#D97706",
            bg: "#FFF3D6",
            onPress: () => router.push("/(tabs)/workflow-approvals" as any),
          },
        ]
      : []),
    ...(isHrAdmin
      ? [
          {
            id: "role-hr-portal",
            label: "HR Admin Portal",
            subtitle: "Employees, payroll & organisation controls",
            icon: "business-outline",
            tint: "#7C3AED",
            bg: "#E9E5FF",
            onPress: () => router.push("/org-admin" as any),
          },
        ]
      : []),
  ];

  const applicationItems: MenuItem[] = [
    {
      id: "app-notifications",
      label: "Notifications",
      subtitle: "Alerts & approval updates",
      icon: "notifications-outline",
      tint: "#2563EB",
      bg: "#DDF0FF",
      onPress: () => router.push("/(tabs)/announcements" as any),
    },
    {
      id: "app-settings",
      label: "Settings",
      subtitle: `Theme (${pref ?? "system"}) & app feedback`,
      icon: "settings-outline",
      tint: "#0F766E",
      bg: "#DDF8F5",
      onPress: () => setShowSettingsPanel((v) => !v),
    },
    {
      id: "app-help",
      label: "Help & Support",
      subtitle: "Attendance & account assistance",
      icon: "help-circle-outline",
      tint: "#D97706",
      bg: "#FFF3D6",
      onPress: () => setShowHelpPanel((v) => !v),
    },
    {
      id: "app-privacy",
      label: "Privacy Policy",
      subtitle: "Data protection & institutional privacy",
      icon: "shield-checkmark-outline",
      tint: "#059669",
      bg: "#DDF8EF",
      onPress: () => setShowPrivacyPanel((v) => !v),
    },
    {
      id: "app-about",
      label: "About Clock-In",
      subtitle: "Version v2.0.0",
      icon: "information-circle-outline",
      tint: "#64748B",
      bg: "#F1F5F9",
      onPress: () => setShowAboutPanel((v) => !v),
    },
  ];

  const renderGroup = (title: string, items: MenuItem[], testID: string) => (
    <View style={{ gap: spacing.xs }} testID={testID}>
      <Text style={[styles.groupHeading, { color: colors.muted }]}>{title}</Text>
      <Card style={{ padding: 0, borderRadius: 16, backgroundColor: "#FFFFFF", overflow: "hidden" }}>
        {items.map((item, idx) => (
          <Pressable
            key={item.id}
            testID={`more-item-${item.id}`}
            onPress={item.onPress}
            style={({ pressed }) => [
              styles.menuRow,
              {
                backgroundColor: pressed ? "#F8FAFC" : "#FFFFFF",
                borderBottomWidth: idx === items.length - 1 ? 0 : StyleSheet.hairlineWidth,
                borderBottomColor: colors.divider,
              },
            ]}
          >
            <View style={[styles.iconBox, { backgroundColor: item.bg }]}>
              <Ionicons name={item.icon as any} size={19} color={item.tint} />
            </View>
            <View style={{ flex: 1, gap: 1 }}>
              <Text style={{ fontFamily: serifFont, fontSize: 16, fontWeight: "700", color: colors.onSurface }}>
                {item.label}
              </Text>
              {!!item.subtitle && (
                <Text style={{ fontFamily: serifFont, fontSize: 13, color: colors.muted }}>
                  {item.subtitle}
                </Text>
              )}
            </View>
            <Ionicons name="chevron-forward" size={18} color={colors.muted} />
          </Pressable>
        ))}
      </Card>
    </View>
  );

  return (
    <View style={{ flex: 1, backgroundColor: colors.surface }} testID="app-settings-screen">
      <AuthenticatedHeader title="More" right={<NotificationBell />} />

      <ScrollView
        contentContainerStyle={{
          padding: spacing.lg,
          gap: spacing.lg,
          paddingBottom: insets.bottom + spacing.xxl,
          maxWidth: 760,
          width: "100%",
          alignSelf: "center",
        }}
      >
        {renderGroup("PERSONAL", personalItems, "more-group-personal")}
        {renderGroup("WORKPLACE", workplaceItems, "more-group-workplace")}
        {renderGroup("APPLICATION", applicationItems, "more-group-application")}

        {showSettingsPanel && (
          <Card style={{ gap: spacing.md, borderRadius: 16, backgroundColor: "#FFFFFF" }} testID="more-settings-panel">
            <View style={{ flexDirection: "row", alignItems: "center", gap: spacing.sm }}>
              <View style={[styles.iconBox, { backgroundColor: "#DDF8F5" }]}>
                <Ionicons name={scheme === "dark" ? "moon" : "sunny"} size={18} color="#0F766E" />
              </View>
              <View style={{ flex: 1 }}>
                <Text style={{ fontFamily: serifFont, fontSize: 17, fontWeight: "700", color: colors.onSurface }}>
                  App Theme &amp; Feedback
                </Text>
                <Text style={{ fontFamily: serifFont, fontSize: 13, color: colors.muted }}>
                  Choose Light, Dark, or follow your device setting
                </Text>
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
                  <Ionicons name={star <= rating ? "star" : "star-outline"} size={30} color={star <= rating ? "#F59E0B" : colors.muted} />
                </Pressable>
              ))}
            </View>
            <Field
              label="Feedback (optional)"
              value={feedback}
              onChangeText={setFeedback}
              placeholder="Share suggestions to improve Clock-In..."
              multiline
            />
            <Button
              small
              title={ratedSaved ? "Update Rating" : "Submit Rating"}
              icon="heart-outline"
              disabled={rating === 0}
              onPress={submitRating}
              testID="submit-rating-button"
            />
          </Card>
        )}

        {showHelpPanel && (
          <Card style={{ gap: spacing.xs, borderRadius: 16, backgroundColor: "#DDF8F5", borderColor: "#B8E4DC" }}>
            <Text style={{ fontFamily: serifFont, fontSize: 17, fontWeight: "700", color: colors.onSurface }}>
              Help &amp; Support
            </Text>
            <Text style={{ fontFamily: serifFont, fontSize: 14, color: colors.onSurface, lineHeight: 21 }}>
              For attendance corrections, leave policy questions, or account access assistance, please contact your institution&apos;s HR Administrator or Department Head.
            </Text>
          </Card>
        )}

        {showPrivacyPanel && <EmployeePrivacyCard />}

        {showAboutPanel && (
          <Card style={{ gap: spacing.sm, borderRadius: 16, backgroundColor: "#FFFFFF" }}>
            <Text style={{ fontFamily: serifFont, fontSize: 17, fontWeight: "700", color: colors.onSurface }}>
              About Clock-In
            </Text>
            <View style={styles.aboutRow}>
              <Text style={{ fontFamily: serifFont, fontSize: 14, color: colors.muted }}>Application</Text>
              <Text style={{ fontFamily: serifFont, fontSize: 14, fontWeight: "700", color: colors.onSurface }}>
                Clock-In HRMS &amp; Attendance
              </Text>
            </View>
            <View style={styles.aboutRow}>
              <Text style={{ fontFamily: serifFont, fontSize: 14, color: colors.muted }}>Version</Text>
              <Text style={{ fontFamily: serifFont, fontSize: 14, fontWeight: "700", color: colors.onSurface }} testID="app-version-text">
                v2.0.0 (Build 2026.12)
              </Text>
            </View>
          </Card>
        )}

        <Button
          testID="more-sign-out-button"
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
  groupHeading: {
    fontFamily: serifFont,
    fontSize: 13,
    fontWeight: "700",
    letterSpacing: 1,
    paddingHorizontal: 4,
  },
  menuRow: {
    flexDirection: "row",
    alignItems: "center",
    gap: spacing.md,
    paddingHorizontal: spacing.md,
    paddingVertical: 14,
  },
  iconBox: { width: 38, height: 38, borderRadius: 12, alignItems: "center", justifyContent: "center" },
  starsRow: { flexDirection: "row", justifyContent: "center", gap: spacing.md, paddingVertical: spacing.xs },
  aboutRow: { flexDirection: "row", justifyContent: "space-between", alignItems: "center", paddingVertical: 4 },
});
