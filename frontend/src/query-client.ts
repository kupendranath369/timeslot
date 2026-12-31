// One QueryClient for the whole app; the provider in app/_layout.tsx uses
// this instance. Configured in Stage 5F.2C with category-appropriate staleTime,
// gcTime, request deduplication, and background/resume focus awareness.
import { focusManager, QueryClient } from "@tanstack/react-query";
import { AppState, Platform } from "react-native";

export const QUERY_STALE = {
  DASHBOARD: 30_000, // 30s — invalidated immediately after Punch In / Punch Out
  ATTENDANCE: 30_000, // 30s — invalidated immediately after Punch / Regularization
  NOTIFICATIONS: 30_000, // 30s — deduplicated across TopNotificationBar & NotificationBell
  BRANDING: 5 * 60_000, // 5 min — invalidated on logo upload/removal & org switch
  STATIC_POLICY: 10 * 60_000, // 10 min — leave policies, weekly shift schedules
} as const;

export const POLL_INTERVAL = {
  NOTIFICATIONS: 60_000, // 60s foreground only (paused when backgrounded)
  PENDING_LEAVES: 60_000, // 60s foreground only (HOD/Principal)
} as const;

// Centralize React Query focus awareness for native AppState & web visibilitychange
// so backgrounded tabs/apps pause polling automatically and refresh key queries on resume.
let _focusWired = false;
export function wireQueryFocusManager(): void {
  if (_focusWired) return;
  _focusWired = true;
  if (Platform.OS === "web") {
    if (typeof document !== "undefined") {
      focusManager.setEventListener((handleFocus) => {
        const onVis = () => handleFocus(document.visibilityState === "visible");
        document.addEventListener("visibilitychange", onVis);
        return () => document.removeEventListener("visibilitychange", onVis);
      });
    }
    return;
  }
  focusManager.setEventListener((handleFocus) => {
    const sub = AppState.addEventListener("change", (status) => {
      handleFocus(status === "active");
    });
    return () => sub.remove();
  });
}

wireQueryFocusManager();

export const queryClient = new QueryClient({
  defaultOptions: {
    queries: {
      staleTime: 60_000,
      gcTime: 10 * 60_000,
      refetchOnWindowFocus: false,
      refetchOnReconnect: true,
      retry: (failureCount, error: any) => {
        if (failureCount >= 1) return false;
        const st = Number(error?.status ?? 0);
        // Never retry deterministic client/auth errors (400, 401, 403, 404, 409, 422, 429)
        if (st >= 400 && st < 500 && st !== 408) return false;
        if (typeof navigator !== "undefined" && navigator.onLine === false) return false;
        return true;
      },
    },
    mutations: {
      // Never auto-retry mutations (Punch In/Out, password, OTP, payroll)
      retry: false,
    },
  },
});
