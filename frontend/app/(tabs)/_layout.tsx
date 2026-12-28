import { Ionicons } from "@react-native-vector-icons/ionicons";
import * as Haptics from "expo-haptics";
import { Redirect, router, Tabs, usePathname } from "expo-router";
import { useState } from "react";
import { Platform, Pressable, ScrollView, StyleSheet, Text, View } from "react-native";

import { useAuth } from "@/src/auth";
import { ClockInLogo } from "@/src/components/BrandMark";
import { OrgLogoMark } from "@/src/components/OrgBrandingHeader";
import { OfflineBanner } from "@/src/components/OfflineBanner";
import { TopNotificationBar } from "@/src/components/TopNotificationBar";
import { font, radius, spacing, useBreakpoint, useTheme } from "@/src/theme";

type NavItem = { label: string; route: string; icon: string; activeIcon: string };

export default function TabsLayout() {
  const { user, ready } = useAuth();
  const { colors, scheme } = useTheme();
  const { isDesktop } = useBreakpoint();
  const pathname = usePathname();
  const [collapsed, setCollapsed] = useState(false);

  if (!ready) return null;
  if (!user) return <Redirect href="/login" />;
  if (user.role === "super_admin") return <Redirect href="/super-admin" />;

  const active = scheme === "dark" ? colors.brandSecondary : colors.brandPrimary;
  const isHrAdmin = user.role === "hr_admin" || user.role === "org_admin";
  const isHodOrPrincipal = user.role === "hod" || user.role === "principal";

  const sidebarItems: NavItem[] = [
    { label: "Home", route: "/(tabs)", icon: "home-outline", activeIcon: "home" },
    { label: "Attendance", route: "/(tabs)/attendance", icon: "calendar-outline", activeIcon: "calendar" },
    { label: "Leave", route: "/(tabs)/leaves", icon: "briefcase-outline", activeIcon: "briefcase" },
    { label: "Payslips", route: "/(tabs)/pay", icon: "document-text-outline", activeIcon: "document-text" },
    { label: "Holidays", route: "/(tabs)/events", icon: "sunny-outline", activeIcon: "sunny" },
    { label: "Announcements", route: "/(tabs)/announcements", icon: "megaphone-outline", activeIcon: "megaphone" },
    ...(isHodOrPrincipal
      ? [{ label: "Department", route: "/(tabs)/department", icon: "people-outline", activeIcon: "people" }]
      : []),
    ...(isHrAdmin
      ? [{ label: "HR Admin", route: "/org-admin", icon: "business-outline", activeIcon: "business" }]
      : []),
    { label: "Profile", route: "/profile", icon: "person-outline", activeIcon: "person" },
    { label: "Settings", route: "/(tabs)/settings", icon: "settings-outline", activeIcon: "settings" },
  ];

  return (
    <View style={{ flex: 1, flexDirection: isDesktop ? "row" : "column", backgroundColor: colors.surface }}>
      {/* Collapsible Light Aqua Crystal Sidebar on Desktop (>= 1100px) */}
      {isDesktop && (
        <View
          testID="desktop-sidebar"
          style={[
            styles.sidebar,
            {
              width: collapsed ? 76 : 236,
              backgroundColor: colors.surfaceSecondary,
              borderRightColor: colors.border,
            },
          ]}
        >
          <View style={[styles.sidebarTop, { borderBottomColor: colors.divider }]}>
            <View style={{ flexDirection: "row", alignItems: "center", gap: 8, flex: 1, overflow: "hidden" }}>
              <ClockInLogo size={32} showWordmark={false} />
              {!collapsed && <OrgLogoMark maxWidth={128} maxHeight={34} testID="sidebar-org-branding" />}
            </View>
            <Pressable
              onPress={() => setCollapsed((v) => !v)}
              hitSlop={8}
              testID="sidebar-toggle"
              style={[styles.collapseBtn, { backgroundColor: colors.infoPanel }]}
            >
              <Ionicons name={collapsed ? "chevron-forward" : "chevron-back"} size={16} color={colors.brandPrimary} />
            </Pressable>
          </View>
          <ScrollView contentContainerStyle={{ padding: spacing.sm, gap: 4 }}>
            {sidebarItems.map((item) => {
              const targetPath = item.route.replace("/(tabs)", "") || "/";
              const isActive = pathname === targetPath || (targetPath === "/" && (pathname === "/" || pathname === "/index"));
              return (
                <Pressable
                  key={item.route}
                  onPress={() => router.push(item.route as any)}
                  style={({ pressed }) => [
                    styles.sideItem,
                    {
                      backgroundColor: isActive ? colors.infoPanel : "transparent",
                      justifyContent: collapsed ? "center" : "flex-start",
                      opacity: pressed ? 0.78 : 1,
                    },
                  ]}
                >
                  <Ionicons
                    name={(isActive ? item.activeIcon : item.icon) as any}
                    size={20}
                    color={isActive ? active : colors.muted}
                  />
                  {!collapsed && (
                    <Text
                      style={{
                        fontFamily: isActive ? font.semibold : font.medium,
                        fontSize: 14,
                        color: isActive ? active : colors.onSurface,
                      }}
                    >
                      {item.label}
                    </Text>
                  )}
                </Pressable>
              );
            })}
          </ScrollView>
        </View>
      )}

      <View style={{ flex: 1 }}>
        <TopNotificationBar />
        <OfflineBanner />
        <Tabs
          screenListeners={{
            tabPress: () => {
              if (Platform.OS !== "web") Haptics.selectionAsync();
            },
          }}
          screenOptions={{
            headerShown: false,
            tabBarActiveTintColor: active,
            tabBarInactiveTintColor: colors.muted,
            tabBarStyle: isDesktop
              ? { display: "none" }
              : {
                  backgroundColor: colors.surfaceSecondary,
                  borderTopColor: colors.border,
                  borderTopWidth: 1,
                  ...(Platform.OS === "web" ? { height: 66, paddingTop: 6, paddingBottom: 8 } : {}),
                },
            tabBarItemStyle: { alignSelf: "center" },
            tabBarLabelStyle: { fontFamily: font.semibold, fontSize: 11 },
          }}
        >
          {/* 1. HOME */}
          <Tabs.Screen
            name="index"
            options={{
              title: "Home",
              tabBarButtonTestID: "tab-home",
              tabBarIcon: ({ color, focused }) => (
                <Ionicons name={focused ? "home" : "home-outline"} size={22} color={color} />
              ),
            }}
          />

          {/* 2. ATTENDANCE */}
          <Tabs.Screen
            name="attendance"
            options={{
              title: "Attendance",
              tabBarButtonTestID: "tab-attendance",
              tabBarIcon: ({ color, focused }) => (
                <Ionicons name={focused ? "calendar" : "calendar-outline"} size={22} color={color} />
              ),
            }}
          />

          {/* 3. LEAVE */}
          <Tabs.Screen
            name="leaves"
            options={{
              title: "Leave",
              tabBarButtonTestID: "tab-leaves",
              tabBarIcon: ({ color, focused }) => (
                <Ionicons name={focused ? "briefcase" : "briefcase-outline"} size={22} color={color} />
              ),
            }}
          />

          {/* 4. MORE (Profile, Payslips, Holidays, Announcements, Role Dashboards, Settings) */}
          <Tabs.Screen
            name="settings"
            options={{
              title: "More",
              tabBarButtonTestID: "tab-more",
              tabBarIcon: ({ color, focused }) => (
                <Ionicons name={focused ? "grid" : "grid-outline"} size={22} color={color} />
              ),
            }}
          />

          {/* Hidden tab routes: 100% navigable via Quick Actions, Sidebar, Header, More Hub, and Role Dashboards */}
          <Tabs.Screen name="announcements" options={{ tabBarButton: () => null, tabBarItemStyle: { display: "none" } }} />
          <Tabs.Screen name="events" options={{ tabBarButton: () => null, tabBarItemStyle: { display: "none" } }} />
          <Tabs.Screen name="performance" options={{ tabBarButton: () => null, tabBarItemStyle: { display: "none" } }} />
          <Tabs.Screen name="pay" options={{ tabBarButton: () => null, tabBarItemStyle: { display: "none" } }} />
          <Tabs.Screen name="department" options={{ tabBarButton: () => null, tabBarItemStyle: { display: "none" } }} />
          <Tabs.Screen name="workflow-approvals" options={{ tabBarButton: () => null, tabBarItemStyle: { display: "none" } }} />
        </Tabs>
      </View>
    </View>
  );
}

const styles = StyleSheet.create({
  sidebar: {
    borderRightWidth: 1,
    height: "100%",
  },
  sidebarTop: {
    flexDirection: "row",
    alignItems: "center",
    justifyContent: "space-between",
    paddingHorizontal: spacing.md,
    paddingVertical: spacing.lg,
    borderBottomWidth: 1,
  },
  collapseBtn: {
    width: 30,
    height: 30,
    borderRadius: 8,
    alignItems: "center",
    justifyContent: "center",
  },
  sideItem: {
    flexDirection: "row",
    alignItems: "center",
    gap: spacing.md,
    paddingHorizontal: spacing.md,
    minHeight: 44,
    borderRadius: radius.md,
  },
});
