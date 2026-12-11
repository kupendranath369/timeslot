import { Ionicons } from "@react-native-vector-icons/ionicons";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import * as Location from "expo-location";
import { useState } from "react";
import { Platform, Pressable, StyleSheet, View } from "react-native";

import { api } from "@/src/api";
import { Button, T } from "@/src/components/ui";
import { fmtTime } from "@/src/format";
import { radius, spacing, useTheme } from "@/src/theme";
import { useToast } from "@/src/toast";

type Rec = {
  punch_in: string;
  punch_out?: string | null;
  mode: string;
  method?: string;
  status: string;
  hours: number;
};
type Office = { id: string; name: string; lat: number; lng: number; radius_m: number };
type Settings = { shift_start: string; shift_end: string; grace_minutes: number };
type OrgInfo = { id: string; name: string; attendance_methods?: Record<string, boolean>; attendance_policy?: Record<string, any> } | null;

async function getCurrentCoords(): Promise<{ lat: number; lng: number }> {
  if (Platform.OS === "web") {
    if (typeof navigator === "undefined" || !navigator.geolocation) {
      throw new Error("Location is not supported by this browser");
    }
    return new Promise((resolve, reject) => {
      navigator.geolocation.getCurrentPosition(
        (pos) => resolve({ lat: pos.coords.latitude, lng: pos.coords.longitude }),
        (err) => reject(new Error(err.message || "Location permission denied. Please allow location access.")),
        { enableHighAccuracy: true, timeout: 12000, maximumAge: 15000 },
      );
    });
  }
  const { status } = await Location.requestForegroundPermissionsAsync();
  if (status !== "granted") {
    throw new Error("Location permission is required for Geo Punch");
  }
  const pos = await Location.getCurrentPositionAsync({ accuracy: Location.Accuracy.High });
  return { lat: pos.coords.latitude, lng: pos.coords.longitude };
}

export function PunchCard({
  today,
  office,
}: {
  today: Rec | null;
  office: Office | null;
  settings: Settings;
  organisation?: OrgInfo;
  employeeName?: string;
  userId?: string;
}) {
  const { colors } = useTheme();
  const toast = useToast();
  const qc = useQueryClient();
  const [wfh, setWfh] = useState(false);
  const [locStatus, setLocStatus] = useState<string>("");

  const running = !!today?.punch_in && !today?.punch_out;
  const completed = !!today?.punch_in && !!today?.punch_out;

  const punchMutation = useMutation({
    mutationFn: async () => {
      let lat: number | null = null;
      let lng: number | null = null;
      if (!wfh) {
        setLocStatus("Fetching GPS location...");
        const coords = await getCurrentCoords();
        lat = coords.lat;
        lng = coords.lng;
        setLocStatus(`GPS verified (${lat.toFixed(4)}, ${lng.toFixed(4)})`);
      } else {
        setLocStatus("Work From Home mode");
      }
      return api<{ action: "in" | "out"; record: Rec }>("/attendance/punch", {
        method: "POST",
        body: { lat, lng, wfh },
      });
    },
    onSuccess: (res) => {
      qc.invalidateQueries({ queryKey: ["dashboard"] });
      qc.invalidateQueries({ queryKey: ["attendance"] });
      if (res.action === "in") {
        toast(wfh ? "Checked in (Work From Home)" : "Geo Punch In recorded");
      } else {
        toast("Geo Punch Out recorded");
      }
    },
    onError: (e: any) => {
      setLocStatus("");
      toast(e.message ?? "Geo Punch failed", "error");
    },
  });

  return (
    <View testID="punch-card" style={{ gap: spacing.sm }}>
      <View style={styles.timingsRow}>
        <View
          style={[
            styles.timingBox,
            { backgroundColor: colors.brandTertiary, borderColor: "#C5E8D5" },
          ]}
        >
          <View style={styles.timingHead}>
            <Ionicons name="log-in-outline" size={18} color={colors.brandPrimary} />
            <T variant="caption" style={{ color: colors.onBrandTertiary }}>
              Check In
            </T>
          </View>
          <T variant="h2" style={{ color: colors.onSurface }} testID="punch-in-time">
            {fmtTime(today?.punch_in)}
          </T>
          <T variant="caption" color="muted">
            {today?.punch_in ? (today.mode === "wfh" ? "Work From Home" : "Geo Verified") : "Pending"}
          </T>
        </View>

        <View
          style={[
            styles.timingBox,
            { backgroundColor: colors.saffronSoft, borderColor: "#F5D0B0" },
          ]}
        >
          <View style={styles.timingHead}>
            <Ionicons name="log-out-outline" size={18} color={colors.onSaffronSoft} />
            <T variant="caption" style={{ color: colors.onSaffronSoft }}>
              Check Out
            </T>
          </View>
          <T variant="h2" style={{ color: colors.onSurface }} testID="punch-out-time">
            {fmtTime(today?.punch_out)}
          </T>
          <T variant="caption" color="muted">
            {today?.punch_out ? "Recorded" : running ? "On shift" : "Pending"}
          </T>
        </View>
      </View>

      {/* Geo Punch Action Card */}
      <View
        style={[
          styles.geoBar,
          { backgroundColor: colors.surfaceSecondary, borderColor: colors.border },
        ]}
        testID="geo-punch-card"
      >
        <View style={styles.geoTopRow}>
          <View style={{ flexDirection: "row", alignItems: "center", gap: 8, flex: 1 }}>
            <View style={[styles.geoIconWrap, { backgroundColor: colors.brandTertiary }]}>
              <Ionicons name="locate-outline" size={18} color={colors.brandPrimary} />
            </View>
            <View style={{ flex: 1 }}>
              <T variant="bodyMedium" numberOfLines={1}>
                Geo Punching
              </T>
              <T variant="caption" color="muted" numberOfLines={1}>
                {locStatus || (office ? `${office.name} · ${office.radius_m}m geofence` : "GPS verified attendance")}
              </T>
            </View>
          </View>

          {!today?.punch_in && (
            <Pressable
              onPress={() => setWfh((prev) => !prev)}
              testID="geo-wfh-toggle"
              style={[
                styles.wfhPill,
                {
                  backgroundColor: wfh ? colors.brandPrimary : colors.surfaceTertiary,
                  borderColor: wfh ? colors.brandPrimary : colors.border,
                },
              ]}
            >
              <Ionicons name="home-outline" size={13} color={wfh ? "#FFFFFF" : colors.onSurface} />
              <T variant="caption" color={wfh ? "#FFFFFF" : "onSurface"} style={{ fontSize: 11 }}>
                WFH
              </T>
            </Pressable>
          )}
        </View>

        {completed ? (
          <View style={[styles.doneRow, { backgroundColor: colors.brandTertiary }]}>
            <Ionicons name="checkmark-circle" size={18} color={colors.brandPrimary} />
            <T variant="caption" color="brandPrimary">
              Today&apos;s shift completed ({today?.hours ?? 0} hrs)
            </T>
          </View>
        ) : (
          <Button
            title={running ? "Geo Punch Out" : wfh ? "Punch In (WFH)" : "Geo Punch In"}
            icon={running ? "log-out-outline" : "locate-outline"}
            variant={running ? "secondary" : "primary"}
            loading={punchMutation.isPending}
            onPress={() => punchMutation.mutate()}
            testID="geo-punch-button"
          />
        )}
      </View>
    </View>
  );
}

const styles = StyleSheet.create({
  timingsRow: { flexDirection: "row", gap: spacing.md },
  timingBox: {
    flex: 1,
    padding: spacing.md,
    borderRadius: radius.lg,
    borderWidth: 1,
    gap: 4,
    alignItems: "flex-start",
  },
  timingHead: { flexDirection: "row", alignItems: "center", gap: 6 },
  geoBar: {
    padding: spacing.md,
    borderRadius: radius.lg,
    borderWidth: 1,
    gap: spacing.sm,
  },
  geoTopRow: {
    flexDirection: "row",
    alignItems: "center",
    justifyContent: "space-between",
    gap: spacing.sm,
  },
  geoIconWrap: {
    width: 34,
    height: 34,
    borderRadius: 10,
    alignItems: "center",
    justifyContent: "center",
  },
  wfhPill: {
    flexDirection: "row",
    alignItems: "center",
    gap: 4,
    paddingHorizontal: 10,
    paddingVertical: 5,
    borderRadius: radius.pill,
    borderWidth: 1,
  },
  doneRow: {
    flexDirection: "row",
    alignItems: "center",
    justifyContent: "center",
    gap: 6,
    paddingVertical: 8,
    borderRadius: radius.md,
  },
});
