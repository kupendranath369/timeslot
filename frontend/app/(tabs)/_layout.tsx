import { Ionicons } from "@react-native-vector-icons/ionicons";
import * as Haptics from "expo-haptics";
import { Redirect, Tabs } from "expo-router";
import { Platform, View } from "react-native";

import { useAuth } from "@/src/auth";
import { OfflineBanner } from "@/src/components/OfflineBanner";
import { TopNotificationBar } from "@/src/components/TopNotificationBar";
import { font, useTheme } from "@/src/theme";

export default function TabsLayout() {
  const { user, ready } = useAuth();
  const { colors, scheme } = useTheme();
  if (!ready) return null;
  if (!user) return <Redirect href="/login" />;
  if (user.role === "super_admin") return <Redirect href="/super-admin" />;

  const active = scheme === "dark" ? colors.brandSecondary : colors.brandPrimary;

  return (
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
          tabBarStyle: {
            backgroundColor: colors.surfaceSecondary,
            borderTopColor: colors.divider,
            ...(Platform.OS === "web" ? { height: 64 } : {}),
          },
          tabBarItemStyle: { alignSelf: "center" },
          tabBarLabelStyle: { fontFamily: font.semibold, fontSize: 10 },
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

        {/* 2. EVENTS */}
        <Tabs.Screen
          name="events"
          options={{
            title: "Events",
            tabBarButtonTestID: "tab-events",
            tabBarIcon: ({ color, focused }) => (
              <Ionicons name={focused ? "calendar" : "calendar-outline"} size={22} color={color} />
            ),
          }}
        />

        {/* 3. ANNOUNCEMENTS */}
        <Tabs.Screen
          name="announcements"
          options={{
            title: "Announcements",
            tabBarButtonTestID: "tab-announcements",
            tabBarIcon: ({ color, focused }) => (
              <Ionicons name={focused ? "megaphone" : "megaphone-outline"} size={22} color={color} />
            ),
          }}
        />

        {/* 4. APP SETTINGS */}
        <Tabs.Screen
          name="settings"
          options={{
            title: "Settings",
            tabBarButtonTestID: "tab-settings",
            tabBarIcon: ({ color, focused }) => (
              <Ionicons name={focused ? "settings" : "settings-outline"} size={22} color={color} />
            ),
          }}
        />

        {/* Hidden tab routes: omitted from bottom bar via tabBarButton: () => null, but 100% navigable */}
        <Tabs.Screen name="performance" options={{ tabBarButton: () => null, tabBarItemStyle: { display: "none" } }} />
        <Tabs.Screen name="leaves" options={{ tabBarButton: () => null, tabBarItemStyle: { display: "none" } }} />
        <Tabs.Screen name="attendance" options={{ tabBarButton: () => null, tabBarItemStyle: { display: "none" } }} />
        <Tabs.Screen name="pay" options={{ tabBarButton: () => null, tabBarItemStyle: { display: "none" } }} />
        <Tabs.Screen name="department" options={{ tabBarButton: () => null, tabBarItemStyle: { display: "none" } }} />
        <Tabs.Screen name="workflow-approvals" options={{ tabBarButton: () => null, tabBarItemStyle: { display: "none" } }} />
      </Tabs>
    </View>
  );
}
