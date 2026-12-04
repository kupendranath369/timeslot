import { Ionicons } from "@react-native-vector-icons/ionicons";
import { router } from "expo-router";
import { Pressable, ScrollView, StyleSheet, View } from "react-native";
import { useSafeAreaInsets } from "react-native-safe-area-context";

import { useAuth } from "@/src/auth";
import { StackHeader } from "@/src/components/StackHeader";
import {
  Avatar,
  Button,
  Card,
  IconName,
  Segmented,
  T,
} from "@/src/components/ui";
import { fmtDate, roleLabel } from "@/src/format";
import { useDashboard } from "@/src/hooks";
import {
  setColorScheme,
  spacing,
  THEME_KEY,
  useTheme,
  useThemePreference,
} from "@/src/theme";
import { useToast } from "@/src/toast";
import { storage } from "@/src/utils/storage";

export default function Profile() {
  const { user, logout } = useAuth();
  const { colors } = useTheme();
  const pref = useThemePreference();
  const insets = useSafeAreaInsets();
  const toast = useToast();
  const dash = useDashboard();
  if (!user) return null;
  const canApprove = user.role !== "employee";

  const rows: [IconName, string, string][] = [
    ["id-card-outline", "Employee ID", user.employee_code],
    ["briefcase-outline", "Department", user.department],
    ["mail-outline", "Email", user.email],
    ["call-outline", "Phone", user.phone || "—"],
    ["calendar-outline", "Joined", fmtDate(user.joining_date)],
    ["location-outline", "Office", dash.data?.office?.name ?? user.office_id],
  ];

  return (
    <View
      style={{ flex: 1, backgroundColor: colors.surface }}
      testID="profile-screen"
    >
      <StackHeader title="Profile" />
      <ScrollView
        contentContainerStyle={{
          padding: spacing.lg,
          gap: spacing.lg,
          paddingBottom: insets.bottom + spacing.xl,
        }}
      >
        <View style={styles.hero}>
          <Avatar name={user.name} email={user.email} size={72} />
          <View style={{ flex: 1, gap: 2 }}>
            <T variant="h2" testID="profile-name">
              {user.name}
            </T>
            <T variant="body" color="muted">
              {user.designation}
            </T>
            <View
              style={[styles.role, { backgroundColor: colors.brandTertiary }]}
            >
              <T
                variant="caption"
                color="onBrandTertiary"
                testID="profile-role"
              >
                {roleLabel[user.role]}
              </T>
            </View>
          </View>
        </View>

        {(canApprove || user.role === "hr_admin") && (
          <Card style={{ padding: 0 }}>
            {canApprove && (
              <MenuRow
                icon="checkmark-done-outline"
                label="Team approvals"
                badge={dash.data?.approvals_pending}
                onPress={() => router.push("/approvals")}
                testID="profile-approvals-link"
              />
            )}
            {canApprove && (
              <MenuRow
                icon="people-outline"
                label="Team today"
                sub="Who's in office, WFH, late or on leave"
                onPress={() => router.push("/team")}
                testID="profile-team-link"
              />
            )}
            {user.role === "hr_admin" && (
              <MenuRow
                icon="settings-outline"
                label="HR admin console"
                sub="Employees, offices, holidays, posts, payroll"
                onPress={() => router.push("/admin")}
                testID="profile-admin-link"
              />
            )}
          </Card>
        )}

        <View style={{ gap: spacing.sm }}>
          <T variant="label">Appearance</T>
          <Segmented
            testID="theme-toggle"
            value={pref ?? "system"}
            onChange={(v) => {
              setColorScheme(v === "system" ? null : v);
              storage.setItem(THEME_KEY, v);
            }}
            options={[
              { key: "system", label: "System" },
              { key: "light", label: "Light" },
              { key: "dark", label: "Dark" },
            ]}
          />
        </View>

        <Card style={{ gap: spacing.md }}>
          {rows.map(([icon, label, value]) => (
            <View key={label} style={styles.info}>
              <Ionicons name={icon} size={18} color={colors.muted} />
              <T variant="body" color="muted" style={{ width: 96 }}>
                {label}
              </T>
              <T
                variant="bodyMedium"
                style={{ flex: 1, textAlign: "right" }}
                numberOfLines={1}
              >
                {value}
              </T>
            </View>
          ))}
        </Card>

        <Button
          testID="logout-button"
          variant="danger"
          icon="log-out-outline"
          title="Sign out"
          onPress={async () => {
            await logout();
            toast("Signed out", "info");
            router.replace("/login");
          }}
        />
      </ScrollView>
    </View>
  );
}

function MenuRow({
  icon,
  label,
  sub,
  badge,
  onPress,
  testID,
}: {
  icon: IconName;
  label: string;
  sub?: string;
  badge?: number;
  onPress: () => void;
  testID: string;
}) {
  const { colors } = useTheme();
  return (
    <Pressable
      testID={testID}
      onPress={onPress}
      style={({ pressed }) => [styles.menu, { opacity: pressed ? 0.7 : 1 }]}
    >
      <View
        style={[styles.menuIcon, { backgroundColor: colors.brandTertiary }]}
      >
        <Ionicons name={icon} size={18} color={colors.onBrandTertiary} />
      </View>
      <View style={{ flex: 1 }}>
        <T variant="bodyMedium">{label}</T>
        {sub && <T variant="caption">{sub}</T>}
      </View>
      {!!badge && (
        <View style={[styles.count, { backgroundColor: colors.error }]}>
          <T variant="caption" color="onError">
            {badge}
          </T>
        </View>
      )}
      <Ionicons name="chevron-forward" size={18} color={colors.muted} />
    </Pressable>
  );
}

const styles = StyleSheet.create({
  hero: { flexDirection: "row", alignItems: "center", gap: spacing.lg },
  role: {
    alignSelf: "flex-start",
    paddingHorizontal: spacing.sm,
    height: 24,
    borderRadius: 12,
    justifyContent: "center",
    marginTop: 4,
  },
  info: { flexDirection: "row", alignItems: "center", gap: spacing.sm },
  menu: {
    flexDirection: "row",
    alignItems: "center",
    gap: spacing.md,
    padding: spacing.lg,
    minHeight: 60,
  },
  menuIcon: {
    width: 34,
    height: 34,
    borderRadius: 10,
    alignItems: "center",
    justifyContent: "center",
  },
  count: {
    minWidth: 22,
    height: 22,
    borderRadius: 11,
    alignItems: "center",
    justifyContent: "center",
    paddingHorizontal: 6,
  },
});
