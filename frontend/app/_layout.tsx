import { QueryClientProvider } from "@tanstack/react-query";
import { useFonts } from "expo-font";
import { Stack } from "expo-router";
import { StatusBar } from "expo-status-bar";
import { useEffect, useState } from "react";
import { LogBox, StyleSheet } from "react-native";
import { GestureHandlerRootView } from "react-native-gesture-handler";
import { KeyboardProvider } from "react-native-keyboard-controller";

import { AuthProvider, useAuth } from "@/src/auth";
import { ErrorBoundary } from "@/src/components/error-boundary";
import { OfflineBanner } from "@/src/components/OfflineBanner";
import { queryClient } from "@/src/query-client";
import { ColorScheme, setColorScheme, THEME_KEY, useTheme } from "@/src/theme";
import { ToastProvider } from "@/src/toast";
import { initFrontendSentry } from "@/src/utils/sentry";
import { storage } from "@/src/utils/storage";

// Privacy-strict, error-only frontend Sentry (disabled by default unless EXPO_PUBLIC_SENTRY_ENABLED=true)
initFrontendSentry();

// Disable logbox errors etc so that users can see the app
// and agent works as expected.
LogBox.ignoreAllLogs(true);

function AppStack() {
  const { colors, scheme } = useTheme();
  const { user } = useAuth();
  return (
    <>
      <StatusBar style={scheme === "dark" ? "light" : "dark"} />
      <OfflineBanner />
      <Stack
        key={user?.id ?? "guest"}
        screenOptions={{
          headerShown: false,
          contentStyle: { backgroundColor: colors.surface },
        }}
      >
        <Stack.Screen name="index" />
        <Stack.Screen name="login" />
        <Stack.Screen name="signup" />
        <Stack.Screen name="register-org" />
        <Stack.Screen name="(tabs)" />
        <Stack.Screen name="profile" />
        <Stack.Screen name="approvals" />
        <Stack.Screen name="admin" />
        <Stack.Screen name="org-admin" />
        <Stack.Screen name="super-admin" />
        <Stack.Screen name="activate-hr" />
        <Stack.Screen name="team" />
      </Stack>
    </>
  );
}

export default function RootLayout() {
  // Prewarm the icon font together with the app fonts so icons render on first paint (Expo Go Android).
  const [fontsLoaded, fontError] = useFonts({
    "Geist-Regular": require("../assets/fonts/Geist-Regular.ttf"),
    "Geist-Medium": require("../assets/fonts/Geist-Medium.ttf"),
    "Geist-SemiBold": require("../assets/fonts/Geist-SemiBold.ttf"),
    "Geist-Bold": require("../assets/fonts/Geist-Bold.ttf"),
    Ionicons: require("../assets/fonts/Ionicons.ttf"),
  });
  const [prefLoaded, setPrefLoaded] = useState(false);

  useEffect(() => {
    storage.getItem<string>(THEME_KEY, "system").then((p) => {
      if (p === "light" || p === "dark") setColorScheme(p as ColorScheme);
      setPrefLoaded(true);
    });
  }, []);

  const ready = (fontsLoaded || !!fontError) && prefLoaded;
  if (!ready) return null;

  return (
    <GestureHandlerRootView style={styles.root}>
      <ErrorBoundary>
        <QueryClientProvider client={queryClient}>
          <KeyboardProvider>
            <AuthProvider>
              <ToastProvider>
                <AppStack />
              </ToastProvider>
            </AuthProvider>
          </KeyboardProvider>
        </QueryClientProvider>
      </ErrorBoundary>
    </GestureHandlerRootView>
  );
}

const styles = StyleSheet.create({
  root: { flex: 1 },
});
