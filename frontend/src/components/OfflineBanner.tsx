import { Ionicons } from "@react-native-vector-icons/ionicons";
import { useQueryClient } from "@tanstack/react-query";
import { useEffect, useState } from "react";
import { Platform, StyleSheet, View } from "react-native";

import { api } from "@/src/api";
import { T } from "@/src/components/ui";
import { spacing, useTheme } from "@/src/theme";
import { useToast } from "@/src/toast";
import { storage } from "@/src/utils/storage";

const OFFLINE_QUEUE_KEY = "clockin_offline_queue";

export function OfflineBanner() {
  const { colors } = useTheme();
  const toast = useToast();
  const qc = useQueryClient();
  const [offline, setOffline] = useState(
    Platform.OS === "web" && typeof navigator !== "undefined" ? !navigator.onLine : false,
  );
  const [syncing, setSyncing] = useState(false);

  useEffect(() => {
    if (Platform.OS !== "web" || typeof window === "undefined") return;

    const tryAutoSync = async () => {
      const raw = await storage.getItem<string>(OFFLINE_QUEUE_KEY, "[]");
      let queue: any[] = [];
      try {
        queue = JSON.parse(raw || "[]");
      } catch {
        queue = [];
      }
      if (!queue.length) return;
      setSyncing(true);
      try {
        const res = await api<{ synced: number }>("/attendance/offline-sync", {
          method: "POST",
          body: { records: queue },
        });
        await storage.setItem(OFFLINE_QUEUE_KEY, "[]");
        toast(`Back online — synced ${res.synced} offline punch(es) automatically.`);
        qc.invalidateQueries({ queryKey: ["dashboard"] });
        qc.invalidateQueries({ queryKey: ["attendance"] });
      } catch {
        // Keep queued for manual retry
      } finally {
        setSyncing(false);
      }
    };

    const onOffline = () => setOffline(true);
    const onOnline = () => {
      setOffline(false);
      tryAutoSync();
    };

    window.addEventListener("offline", onOffline);
    window.addEventListener("online", onOnline);
    if (navigator.onLine) tryAutoSync();
    return () => {
      window.removeEventListener("offline", onOffline);
      window.removeEventListener("online", onOnline);
    };
  }, [qc, toast]);

  if (!offline && !syncing) return null;

  return (
    <View
      style={[
        styles.bar,
        { backgroundColor: offline ? colors.warning : colors.info },
      ]}
      testID="offline-status-banner"
    >
      <Ionicons
        name={offline ? "cloud-offline-outline" : "sync-outline"}
        size={15}
        color="#FFFFFF"
      />
      <T variant="caption" color="#FFFFFF" style={{ flex: 1 }}>
        {offline
          ? "You're offline — attendance requires an active internet connection. Reconnect and retry."
          : "Back online — refreshing attendance status..."}
      </T>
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
  },
});
