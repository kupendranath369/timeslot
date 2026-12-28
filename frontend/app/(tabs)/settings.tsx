import { Ionicons } from "@react-native-vector-icons/ionicons";
import { router } from "expo-router";
import { useEffect, useState } from "react";
import { Pressable, ScrollView, StyleSheet, Text, View } from "react-native";
import { useSafeAreaInsets } from "react-native-safe-area-context";
import Svg, { Circle, Path, Rect } from "react-native-svg";

import { useAuth } from "@/src/auth";
import { NotificationBell } from "@/src/components/NotificationsSheet";
import { AuthenticatedHeader } from "@/src/components/OrgBrandingHeader";
import { EmployeePrivacyCard } from "@/src/components/Stage4B3Panels";
import { Avatar, Button, Field, Segmented } from "@/src/components/ui";
import { serifFont, setColorScheme, spacing, THEME_KEY, useTheme, useThemePreference } from "@/src/theme";
import { useToast } from "@/src/toast";
import { storage } from "@/src/utils/storage";

const RATING_KEY = "clockin_app_rating";

type MenuItem = {
  id: string;
  label: string;
  subtitle?: string;
  icon: string;
  onPress: () => void;
};

function MoreBannerIllustration() {
  return (
    <Svg width={78} height={58} viewBox="0 0 78 58" fill="none">
      <Circle cx={44} cy={30} r={24} fill="#C6F0E8" />
      <Rect x={14} y={24} width={48} height={24} rx={5} fill="#A7E3D7" stroke="#0F766E" strokeWidth={1.4} />
      <Path d="M10 24L38 11L66 24H10Z" fill="#8CD7C8" stroke="#0F766E" strokeWidth={1.4} strokeLinejoin="round" />
      <Rect x={33} y={33} width={10} height={15} rx={2} fill="#DDF8F5" stroke="#0F766E" strokeWidth={1.3} />
      <Rect x={20} y={30} width={7} height={7} rx={1.5} fill="#DDF8F5" />
      <Rect x={49} y={30} width={7} height={7} rx={1.5} fill="#DDF8F5" />
    </Svg>
  );
}

function HelpBannerIllustration() {
  return (
    <Svg width={60} height={50} viewBox="0 0 60 50" fill="none">
      <Circle cx={30} cy={25} r={20} fill="#C6F0E8" />
      <Circle cx={30} cy={25} r={13} fill="#A7E3D7" stroke="#0F766E" strokeWidth={1.5} />
      <Path d="M26 21.5C26 19.3 27.8 18 30 18C32.2 18 34 19.3 34 21.3C34 23 32.7 23.8 31.3 24.7C30.4 25.3 30 26 30 27.2" stroke="#0F766E" strokeWidth={1.8} strokeLinecap="round" />
      <Circle cx={30} cy={31.5} r={1.3} fill="#0F766E" />
    </Svg>
  );
}

function AboutBannerIllustration() {
  return (
    <Svg width={60} height={50} viewBox="0 0 60 50" fill="none">
      <Circle cx={30} cy={25} r={20} fill="#C6F0E8" />
      <Circle cx={30} cy={25} r={13} fill="#FFFFFF" stroke="#2563EB" strokeWidth={1.8} />
      <Path d="M30 18V25.5L35 28.5" stroke="#2563EB" strokeWidth={2} strokeLinecap="round" strokeLinejoin="round" />
    </Svg>
  );
}

export default function AppSettingsScreen() {
  const { user, logout } = useAuth();
  const { colors } = useTheme();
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
      label: "Personal Profile",
      subtitle: "Photo, personal details & emergency contact",
      icon: "person-outline",
      onPress: () => router.push("/profile?tab=personal" as any),
    },
    {
      id: "official-info",
      label: "Official Profile",
      subtitle: "Employee ID, department & designation",
      icon: "id-card-outline",
      onPress: () => router.push("/profile?tab=official" as any),
    },
    {
      id: "change-password",
      label: "Change Password",
      subtitle: "Update your account password",
      icon: "lock-closed-outline",
      onPress: () => router.push("/profile?tab=personal" as any),
    },
  ];

  const workplaceItems: MenuItem[] = [
    {
      id: "workplace-announcements",
      label: "Announcements",
      subtitle: "Institutional & department notices",
      icon: "megaphone-outline",
      onPress: () => router.push("/(tabs)/announcements" as any),
    },
    {
      id: "workplace-details",
      label: "Workplace Details",
      subtitle: "Assigned office & geofence location",
      icon: "briefcase-outline",
      onPress: () => router.push("/workplace" as any),
    },
    {
      id: "expense-claims",
      label: "Expense Claims",
      subtitle: "Submit & track reimbursements",
      icon: "receipt-outline",
      onPress: () => router.push("/(tabs)/pay?seg=claims" as any),
    },
    {
      id: "employee-documents",
      label: "Employee Documents",
      subtitle: "Letters, certificates & HR records",
      icon: "folder-outline",
      onPress: () => router.push("/(tabs)/pay?seg=documents" as any),
    },
    ...(isHodOrPrincipal
      ? [
          {
            id: "role-dept-dashboard",
            label: user?.role === "principal" ? "Principal Dashboard" : "Department Dashboard",
            subtitle: "Team attendance & institutional insights",
            icon: "people-outline",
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
      onPress: () => router.push("/(tabs)/announcements" as any),
    },
    {
      id: "app-settings",
      label: "Settings",
      subtitle: `Theme (${pref ?? "system"}) & app feedback`,
      icon: "settings-outline",
      onPress: () => setShowSettingsPanel((v) => !v),
    },
    {
      id: "app-help",
      label: "Help & Support",
      subtitle: "Attendance & account assistance",
      icon: "help-circle-outline",
      onPress: () => setShowHelpPanel((v) => !v),
    },
    {
      id: "app-privacy",
      label: "Privacy Policy",
      subtitle: "Data protection & institutional privacy",
      icon: "shield-checkmark-outline",
      onPress: () => setShowPrivacyPanel((v) => !v),
    },
    {
      id: "app-about",
      label: "About Clock-In",
      subtitle: "Version v2.0.0",
      icon: "information-circle-outline",
      onPress: () => setShowAboutPanel((v) => !v),
    },
  ];

  const renderGroup = (title: string, items: MenuItem[], testID: string) => (
    <View style={{ gap: spacing.xs }} testID={testID}>
      <Text style={styles.groupHeading}>{title}</Text>
      <View style={styles.whiteCard}>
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
                borderBottomColor: "#E2E8F0",
              },
            ]}
          >
            <View style={styles.blueIconBox}>
              <Ionicons name={item.icon as any} size={19} color="#2563EB" />
            </View>
            <View style={{ flex: 1, gap: 1 }}>
              <Text style={{ fontFamily: serifFont, fontSize: 16, fontWeight: "700", color: "#0F172A" }}>
                {item.label}
              </Text>
              {!!item.subtitle && (
                <Text style={{ fontFamily: serifFont, fontSize: 13, color: "#64748B" }}>
                  {item.subtitle}
                </Text>
              )}
            </View>
            <Ionicons name="chevron-forward" size={18} color="#94A3B8" />
          </Pressable>
        ))}
      </View>
    </View>
  );

  return (
    <View style={{ flex: 1, backgroundColor: "#F8FAFC" }} testID="app-settings-screen">
      <AuthenticatedHeader
        title="More"
        right={
          <View style={{ flexDirection: "row", alignItems: "center", gap: 8 }}>
            <NotificationBell />
            <Pressable onPress={() => router.push("/profile?tab=personal" as any)} hitSlop={6}>
              <Avatar name={user?.name} email={user?.email} photoUrl={user?.profile_photo_url} size={36} />
            </Pressable>
          </View>
        }
      />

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
        {/* Light Aqua Illustrated Header Banner */}
        <View style={styles.aquaBanner} testID="more-aqua-banner">
          <View style={{ flex: 1, gap: 3 }}>
            <Text style={{ fontFamily: serifFont, fontSize: 21, fontWeight: "700", color: "#0F172A" }}>
              {user?.name || "Account & Services"}
            </Text>
            <Text style={{ fontFamily: serifFont, fontSize: 14, color: "#475569" }}>
              {[user?.designation, user?.department].filter(Boolean).join(" · ") || "More & Settings"}
            </Text>
          </View>
          <MoreBannerIllustration />
        </View>

        {renderGroup("PERSONAL", personalItems, "more-group-personal")}
        {renderGroup("WORKPLACE", workplaceItems, "more-group-workplace")}
        {renderGroup("APPLICATION", applicationItems, "more-group-application")}

        {showSettingsPanel && (
          <View style={[styles.whiteCard, { padding: spacing.md, gap: spacing.md }]} testID="more-settings-panel">
            <View style={{ flexDirection: "row", alignItems: "center", gap: spacing.sm }}>
              <View style={styles.blueIconBox}>
                <Ionicons name="settings-outline" size={19} color="#2563EB" />
              </View>
              <View style={{ flex: 1 }}>
                <Text style={{ fontFamily: serifFont, fontSize: 17, fontWeight: "700", color: "#0F172A" }}>
                  Settings &amp; Feedback
                </Text>
                <Text style={{ fontFamily: serifFont, fontSize: 13, color: "#64748B" }}>
                  Display preference and app rating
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
                  <Ionicons name={star <= rating ? "star" : "star-outline"} size={28} color={star <= rating ? "#2563EB" : colors.muted} />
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
              icon="checkmark-outline"
              disabled={rating === 0}
              onPress={submitRating}
              testID="submit-rating-button"
            />
          </View>
        )}

        {showHelpPanel && (
          <View style={[styles.whiteCard, { overflow: "hidden" }]} testID="help-support-panel">
            <View style={[styles.aquaBanner, { borderRadius: 0, borderWidth: 0, borderBottomWidth: 1, borderBottomColor: "#E2E8F0" }]}>
              <View style={{ flex: 1, gap: 2 }}>
                <Text style={{ fontFamily: serifFont, fontSize: 18, fontWeight: "700", color: "#0F172A" }}>
                  Help &amp; Support
                </Text>
                <Text style={{ fontFamily: serifFont, fontSize: 13, color: "#475569" }}>
                  Institutional HR &amp; Attendance Support
                </Text>
              </View>
              <HelpBannerIllustration />
            </View>
            <View style={{ padding: spacing.md, gap: spacing.sm }}>
              <View style={styles.infoLine}>
                <Ionicons name="time-outline" size={18} color="#2563EB" />
                <Text style={{ fontFamily: serifFont, fontSize: 14, color: "#0F172A", flex: 1, lineHeight: 20 }}>
                  For missed punches or attendance corrections, submit a Regularise request from the Home dashboard.
                </Text>
              </View>
              <View style={styles.divider} />
              <View style={styles.infoLine}>
                <Ionicons name="calendar-outline" size={18} color="#2563EB" />
                <Text style={{ fontFamily: serifFont, fontSize: 14, color: "#0F172A", flex: 1, lineHeight: 20 }}>
                  For leave balance or policy queries, contact your institution&apos;s HR Administrator or Department Head.
                </Text>
              </View>
              <View style={styles.divider} />
              <View style={styles.infoLine}>
                <Ionicons name="lock-closed-outline" size={18} color="#2563EB" />
                <Text style={{ fontFamily: serifFont, fontSize: 14, color: "#0F172A", flex: 1, lineHeight: 20 }}>
                  For password recovery or account activation issues, use Forgot Password on the login screen.
                </Text>
              </View>
            </View>
          </View>
        )}

        {showPrivacyPanel && <EmployeePrivacyCard />}

        {showAboutPanel && (
          <View style={[styles.whiteCard, { overflow: "hidden" }]} testID="about-clockin-panel">
            <View style={[styles.aquaBanner, { borderRadius: 0, borderWidth: 0, borderBottomWidth: 1, borderBottomColor: "#E2E8F0" }]}>
              <View style={{ flex: 1, gap: 2 }}>
                <Text style={{ fontFamily: serifFont, fontSize: 18, fontWeight: "700", color: "#0F172A" }}>
                  About Clock-In
                </Text>
                <Text style={{ fontFamily: serifFont, fontSize: 13, color: "#475569" }}>
                  Institutional HRMS &amp; Attendance Suite
                </Text>
              </View>
              <AboutBannerIllustration />
            </View>
            <View style={{ padding: spacing.md }}>
              <View style={styles.aboutRow}>
                <Text style={{ fontFamily: serifFont, fontSize: 14, color: "#64748B" }}>Application</Text>
                <Text style={{ fontFamily: serifFont, fontSize: 14, fontWeight: "700", color: "#0F172A" }}>
                  Clock-In HRMS &amp; Attendance
                </Text>
              </View>
              <View style={styles.divider} />
              <View style={styles.aboutRow}>
                <Text style={{ fontFamily: serifFont, fontSize: 14, color: "#64748B" }}>Version</Text>
                <Text style={{ fontFamily: serifFont, fontSize: 14, fontWeight: "700", color: "#0F172A" }} testID="app-version-text">
                  v2.0.0 (Build 2026.12)
                </Text>
              </View>
              <View style={styles.divider} />
              <View style={styles.aboutRow}>
                <Text style={{ fontFamily: serifFont, fontSize: 14, color: "#64748B" }}>Platform</Text>
                <Text style={{ fontFamily: serifFont, fontSize: 14, fontWeight: "700", color: "#0F172A" }}>
                  Multi-Tenant Workforce Suite
                </Text>
              </View>
            </View>
          </View>
        )}

        {/* Blue Outlined Sign Out Button */}
        <Pressable
          testID="more-sign-out-button"
          accessibilityRole="button"
          onPress={async () => {
            await logout();
            router.replace("/login");
          }}
          style={({ pressed }) => [
            styles.signOutBtn,
            { opacity: pressed ? 0.8 : 1 },
          ]}
        >
          <Ionicons name="log-out-outline" size={20} color="#2563EB" />
          <Text style={{ fontFamily: serifFont, fontSize: 16, fontWeight: "700", color: "#2563EB" }}>
            Sign Out
          </Text>
        </Pressable>
      </ScrollView>
    </View>
  );
}

const styles = StyleSheet.create({
  aquaBanner: {
    backgroundColor: "#DDF8F5",
    borderColor: "#C5ECE5",
    borderWidth: 1,
    borderRadius: 16,
    paddingHorizontal: spacing.md,
    paddingVertical: 14,
    flexDirection: "row",
    alignItems: "center",
    gap: spacing.md,
  },
  groupHeading: {
    fontFamily: serifFont,
    fontSize: 13,
    fontWeight: "700",
    letterSpacing: 1,
    color: "#64748B",
    paddingHorizontal: 4,
  },
  whiteCard: {
    backgroundColor: "#FFFFFF",
    borderColor: "#E2E8F0",
    borderWidth: 1,
    borderRadius: 16,
    overflow: "hidden",
  },
  menuRow: {
    flexDirection: "row",
    alignItems: "center",
    gap: spacing.md,
    paddingHorizontal: spacing.md,
    paddingVertical: 14,
  },
  blueIconBox: {
    width: 36,
    height: 36,
    borderRadius: 10,
    backgroundColor: "#EFF6FF",
    alignItems: "center",
    justifyContent: "center",
  },
  infoLine: {
    flexDirection: "row",
    alignItems: "flex-start",
    gap: 10,
    paddingVertical: 4,
  },
  divider: {
    height: StyleSheet.hairlineWidth,
    backgroundColor: "#E2E8F0",
  },
  starsRow: { flexDirection: "row", justifyContent: "center", gap: spacing.md, paddingVertical: spacing.xs },
  aboutRow: { flexDirection: "row", justifyContent: "space-between", alignItems: "center", paddingVertical: 10 },
  signOutBtn: {
    minHeight: 50,
    borderRadius: 14,
    borderWidth: 1.5,
    borderColor: "#2563EB",
    backgroundColor: "#FFFFFF",
    flexDirection: "row",
    alignItems: "center",
    justifyContent: "center",
    gap: 8,
  },
});
