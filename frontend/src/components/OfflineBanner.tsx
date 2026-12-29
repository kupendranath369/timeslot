/**
 * Stage 5F.2E.5 — Compact, Non-Intrusive Aqua Crystal Connectivity Banner.
 *
 * Displays centralized connectivity states without blocking navigation or covering Punch controls:
 * - Soft Blue: Connecting / Taking longer than usual
 * - Amber: Slow connection or Server temporarily unavailable
 * - Red: Confirmed device offline
 * - Green: Connection restored (auto-dismisses after ~2s)
 *
 * Reconciles read-only attendance/dashboard queries on recovery.
 * NEVER auto-submits Punch In / Punch Out or stores offline punches.
 */
import { Ionicons } from "@react-native-vector-icons/ionicons";
import { useQueryClient } from "@tanstack/react-query";
import { useEffect, useState } from "react";
import { AppState, Platform, Pressable, StyleSheet, Text, View } from "react-native";

import { spacing } from "@/src/theme";
import { connectivity, ConnectivitySnapshot } from "@/src/utils/connectivity";

const STATE_PALETTE: Record<
  ConnectivitySnapshot["state"],
  { bg: string; border: string; fg: string; icon: any }
> = {
  INITIALIZING: { bg: "#EFF6FF", border: "#BFDBFE", fg: "#1D4ED8", icon: "sync-outline" },
  CONNECTED: { bg: "#ECFDF5", border: "#A7F3D0", fg: "#047857", icon: "checkmark-circle-outline" },
  CONNECTING: { bg: "#EFF6FF", border: "#BFDBFE", fg: "#1D4ED8", icon: "cloud-outline" },
  SLOW_CONNECTION: { bg: "#FFFBEB", border: "#FDE68A", fg: "#B45309", icon: "speedometer-outline" },
  OFFLINE: { bg: "#FEF2F2", border: "#FECACA", fg: "#B91C1C", icon: "cloud-offline-outline" },
  SERVER_UNAVAILABLE: { bg: "#FFFBEB", border: "#FDE68A", fg: "#B45309", icon: "warning-outline" },
  RECOVERING: { bg: "#ECFDF5", border: "#A7F3D0", fg: "#047857", icon: "checkmark-circle-outline" },
};

export function OfflineBanner() {
  const qc = useQueryClient();
  const [snap, setSnap] = useState<ConnectivitySnapshot>(() => connectivity.getSnapshot());

  useEffect(() => {
    const unsubState = connectivity.subscribe(setSnap);
    const unsubRecovered = connectivity.onRecovered(() => {
      // Safe read-only attendance reconciliation after reconnection (never auto-submits punches)
      qc.invalidateQueries({ queryKey: ["dashboard"] });
      qc.invalidateQueries({ queryKey: ["attendance"] });
      qc.invalidateQueries({ queryKey: ["my-today-shift"] });
    });

    if (Platform.OS === "web" && typeof window !== "undefined") {
      const onOffline = () => connectivity.setDeviceOnline(false);
      const onOnline = () => connectivity.setDeviceOnline(true);
      const onVis = () => connectivity.setBackgrounded(document.visibilityState !== "visible");
      window.addEventListener("offline", onOffline);
      window.addEventListener("online", onOnline);
      document.addEventListener("visibilitychange", onVis);
      return () => {
        unsubState();
        unsubRecovered();
        window.removeEventListener("offline", onOffline);
        window.removeEventListener("online", onOnline);
        document.removeEventListener("visibilitychange", onVis);
      };
    }

    const appSub = AppState.addEventListener("change", (next) => {
      connectivity.setBackgrounded(next !== "active");
    });
    return () => {
      unsubState();
      unsubRecovered();
      appSub.remove();
    };
  }, [qc]);

  // Keep banner hidden during normal CONNECTED or silent INITIALIZING
  if (snap.state === "CONNECTED" || snap.state === "INITIALIZING") return null;

  const pal = STATE_PALETTE[snap.state];

  return (
    <View
      testID="offline-status-banner"
      accessibilityLiveRegion="polite"
      style={[
        styles.bar,
        {
          backgroundColor: pal.bg,
          borderBottomColor: pal.border,
        },
      ]}
    >
      <Ionicons name={pal.icon} size={16} color={pal.fg} />
      <Text
        testID={`connectivity-state-${snap.state}`}
        style={[styles.msgText, { color: pal.fg }]}
        numberOfLines={2}
      >
        {snap.message || "You're offline — attendance requires an active internet connection."}
      </Text>
      {snap.canRetry && (
        <Pressable
          testID="connectivity-retry-btn"
          accessibilityRole="button"
          accessibilityLabel="Retry connection"
          onPress={() => {
            void connectivity.checkHealth({ manual: true });
          }}
          style={[styles.retryBtn, { borderColor: pal.fg }]}
        >
          <Text style={[styles.retryText, { color: pal.fg }]}>Retry</Text>
        </Pressable>
      )}
    </View>
  );
}

const styles = StyleSheet.create({
  bar: {
    flexDirection: "row",
    alignItems: "center",
    gap: spacing.xs,
    paddingHorizontal: spacing.md,
    paddingVertical: 8,
    borderBottomWidth: 1,
  },
  msgText: {
    flex: 1,
    fontSize: 12,
    fontWeight: "600",
  },
  retryBtn: {
    paddingHorizontal: 10,
    paddingVertical: 4,
    borderRadius: 8,
    borderWidth: 1,
    backgroundColor: "#FFFFFF",
  },
  retryText: {
    fontSize: 12,
    fontWeight: "700",
  },
});
