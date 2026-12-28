import { Ionicons } from "@react-native-vector-icons/ionicons";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import dayjs from "dayjs";
import * as Location from "expo-location";
import { useEffect, useState } from "react";
import { Platform, Pressable, StyleSheet, View } from "react-native";
import Svg, { Path, Rect } from "react-native-svg";

import { api } from "@/src/api";
import { Button, T } from "@/src/components/ui";
import { fmtTime } from "@/src/format";
import { font, radius, spacing, useTheme } from "@/src/theme";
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

async function getCurrentCoords(): Promise<{ lat: number; lng: number; accuracy_m?: number }> {
  if (Platform.OS === "web") {
    if (typeof navigator === "undefined" || !navigator.geolocation) {
      throw new Error("Location is not supported by this browser");
    }
    return new Promise((resolve, reject) => {
      navigator.geolocation.getCurrentPosition(
        (pos) =>
          resolve({
            lat: pos.coords.latitude,
            lng: pos.coords.longitude,
            accuracy_m: typeof pos.coords.accuracy === "number" ? Math.round(pos.coords.accuracy) : undefined,
          }),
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
  return {
    lat: pos.coords.latitude,
    lng: pos.coords.longitude,
    accuracy_m: typeof pos.coords.accuracy === "number" ? Math.round(pos.coords.accuracy) : undefined,
  };
}

function makeRequestId(): string {
  return `p_${Date.now()}_${Math.random().toString(36).slice(2, 10)}`;
}

function formatElapsed(punchInIso?: string | null): string {
  if (!punchInIso) return "";
  const mins = Math.max(0, dayjs().diff(dayjs(punchInIso), "minute"));
  const h = Math.floor(mins / 60);
  const m = mins % 60;
  return h > 0 ? `${h}h ${m}m elapsed` : `${m}m elapsed`;
}

export function PunchCard({
  today,
  office,
  settings,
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
  const [pendingReqId, setPendingReqId] = useState<string | null>(null);
  const [nowTick, setNowTick] = useState(() => dayjs());

  useEffect(() => {
    const id = setInterval(() => setNowTick(dayjs()), 30000);
    return () => clearInterval(id);
  }, []);

  const running = !!today?.punch_in && !today?.punch_out;
  const completed = !!today?.punch_in && !!today?.punch_out;

  const punchMutation = useMutation({
    mutationFn: async () => {
      let lat: number | null = null;
      let lng: number | null = null;
      let accuracy_m: number | undefined;
      if (!wfh) {
        setLocStatus("Verifying GPS location...");
        const coords = await getCurrentCoords();
        lat = coords.lat;
        lng = coords.lng;
        accuracy_m = coords.accuracy_m;
        setLocStatus(`GPS verified (${lat.toFixed(4)}, ${lng.toFixed(4)})`);
      } else {
        setLocStatus("Work From Home mode");
      }
      const reqId = pendingReqId || makeRequestId();
      setPendingReqId(reqId);
      return api<{ action: "in" | "out"; record: Rec }>("/attendance/punch", {
        method: "POST",
        body: {
          lat,
          lng,
          wfh,
          accuracy_m,
          request_id: reqId,
          source: Platform.OS === "web" ? "web" : "mobile",
        },
      });
    },
    onSuccess: (res) => {
      setPendingReqId(null);
      qc.invalidateQueries({ queryKey: ["dashboard"] });
      qc.invalidateQueries({ queryKey: ["attendance"] });
      if (res.action === "in") {
        toast(wfh ? "Checked in (Work From Home)" : "Punch In recorded");
      } else {
        toast("Punch Out recorded — Shift complete");
      }
    },
    onError: (e: any) => {
      setLocStatus("");
      // If 409 indicates the previous attempt already succeeded on the server after a network blip, refresh state cleanly
      if (e?.status === 409) {
        setPendingReqId(null);
        qc.invalidateQueries({ queryKey: ["dashboard"] });
        qc.invalidateQueries({ queryKey: ["attendance"] });
      } else if (e?.status && e.status >= 400 && e.status < 500) {
        // Non-network validation error (e.g. outside geofence, approved leave) -> reset request_id for next attempt
        setPendingReqId(null);
      }
      toast(e.message ?? "Punch failed", "error");
    },
  });

  return (
    <View
      testID="punch-card"
      style={[
        styles.heroPanel,
        {
          backgroundColor: colors.attendancePanel,
          borderColor: colors.border,
          position: "relative",
          overflow: "hidden",
        },
      ]}
    >
      {/* Subtle Campus / Workplace Silhouette Illustration */}
      <View pointerEvents="none" style={styles.campusArt}>
        <Svg width={132} height={74} viewBox="0 0 132 74" fill="none">
          <Rect x="10" y="28" width="28" height="46" rx="4" fill="#2563EB" opacity="0.08" />
          <Rect x="44" y="12" width="42" height="62" rx="5" fill="#0F766E" opacity="0.09" />
          <Rect x="92" y="34" width="30" height="40" rx="4" fill="#2563EB" opacity="0.07" />
          <Rect x="54" y="22" width="8" height="8" rx="1.5" fill="#FFFFFF" opacity="0.7" />
          <Rect x="68" y="22" width="8" height="8" rx="1.5" fill="#FFFFFF" opacity="0.7" />
          <Rect x="54" y="36" width="8" height="8" rx="1.5" fill="#FFFFFF" opacity="0.7" />
          <Rect x="68" y="36" width="8" height="8" rx="1.5" fill="#FFFFFF" opacity="0.7" />
          <Path d="M0 73H132" stroke="#0F766E" strokeOpacity="0.14" strokeWidth="2" />
        </Svg>
      </View>

      {/* Top Meta Row: Current Time, Shift & Optional WFH Toggle */}
      <View style={styles.metaRow} testID="geo-punch-card">
        <View style={{ flex: 1, gap: 2 }}>
          <View style={{ flexDirection: "row", alignItems: "center", gap: 6 }}>
            <Ionicons name="time-outline" size={15} color={colors.brandPrimary} />
            <T variant="bodyMedium" color="onSurface" style={{ fontVariant: ["tabular-nums"], fontFamily: font.semibold }}>
              {nowTick.format("hh:mm A")}
            </T>
            <T variant="caption" color="muted">
              · Shift {settings?.shift_start ?? "09:00"}–{settings?.shift_end ?? "17:00"}
            </T>
          </View>
          <View style={{ flexDirection: "row", alignItems: "center", gap: 6 }}>
            <Ionicons name="locate-outline" size={14} color={colors.success} />
            <T variant="caption" color="muted" numberOfLines={1} style={{ fontFamily: font.medium }}>
              {locStatus || (office ? `${office.name} · Location ready` : "Verified workplace ready")}
            </T>
          </View>
        </View>
        {!today?.punch_in && (
          <Pressable
            onPress={() => setWfh((prev) => !prev)}
            testID="geo-wfh-toggle"
            hitSlop={6}
            style={[
              styles.wfhPill,
              {
                backgroundColor: wfh ? colors.brandPrimary : colors.surfaceSecondary,
                borderColor: wfh ? colors.brandPrimary : colors.border,
              },
            ]}
          >
            <Ionicons name="home-outline" size={12} color={wfh ? colors.onBrandPrimary : colors.onSurface} />
            <T variant="caption" color={wfh ? colors.onBrandPrimary : "onSurface"} style={{ fontSize: 11, fontFamily: font.semibold }}>
              WFH
            </T>
          </Pressable>
        )}
      </View>

      {/* Check In & Check Out Timings Row */}
      <View style={styles.timingsRow} testID="home-checkin-checkout-timings">
        <View style={[styles.timingCard, { backgroundColor: colors.surfaceSecondary, borderColor: colors.border }]}>
          <View style={styles.timingHead}>
            <Ionicons name="log-in-outline" size={16} color={today?.punch_in ? colors.success : colors.brandPrimary} />
            <T variant="caption" color="muted" style={{ fontFamily: font.semibold }}>
              Check In
            </T>
          </View>
          <T variant="h2" color="onSurface" style={{ fontVariant: ["tabular-nums"] }} testID="punch-in-time">
            {fmtTime(today?.punch_in)}
          </T>
          <T variant="caption" color="muted" style={{ fontSize: 11 }}>
            {today?.punch_in ? (today.mode === "wfh" ? "WFH" : "Geo Verified") : "Not punched"}
          </T>
        </View>

        <View style={[styles.timingCard, { backgroundColor: colors.surfaceSecondary, borderColor: colors.border }]}>
          <View style={styles.timingHead}>
            <Ionicons name="log-out-outline" size={16} color={today?.punch_out ? colors.success : colors.brandPrimary} />
            <T variant="caption" color="muted" style={{ fontFamily: font.semibold }}>
              Check Out
            </T>
          </View>
          <T variant="h2" color="onSurface" style={{ fontVariant: ["tabular-nums"] }} testID="punch-out-time">
            {fmtTime(today?.punch_out)}
          </T>
          <T variant="caption" color="muted" style={{ fontSize: 11 }}>
            {today?.punch_out ? `${today.hours ?? 0}h worked` : running ? "On shift" : "Pending"}
          </T>
        </View>
      </View>

      {/* Live Elapsed / Completed Status Pill */}
      {completed ? (
        <View style={[styles.statusPill, { backgroundColor: colors.mintPanel }]}>
          <Ionicons name="checkmark-circle" size={18} color={colors.success} />
          <T variant="bodyMedium" color="onSurface">
            Shift complete · {today?.hours ?? 0}h worked
          </T>
        </View>
      ) : running ? (
        <View style={[styles.statusPill, { backgroundColor: colors.surfaceSecondary }]}>
          <Ionicons name="pulse-outline" size={16} color={colors.punchOutTeal} />
          <T variant="caption" color="onSurface" style={{ fontFamily: font.semibold }}>
            {formatElapsed(today?.punch_in)} · {today?.mode === "wfh" ? "Work From Home" : "Geo Verified"}
          </T>
        </View>
      ) : null}

      {/* Primary Action Button: Crystal Blue for Punch In, Deep Teal for Punch Out */}
      {!completed && (
        <Button
          title={running ? "Punch Out" : wfh ? "Punch In (WFH)" : "Punch In"}
          icon={running ? "log-out-outline" : "log-in-outline"}
          variant="primary"
          style={running ? { backgroundColor: colors.punchOutTeal } : undefined}
          loading={punchMutation.isPending}
          disabled={punchMutation.isPending}
          onPress={() => punchMutation.mutate()}
          testID="geo-punch-button"
        />
      )}
    </View>
  );
}

const styles = StyleSheet.create({
  heroPanel: {
    padding: spacing.xl,
    borderRadius: radius.lg,
    borderWidth: 1,
    gap: spacing.md,
  },
  metaRow: {
    flexDirection: "row",
    alignItems: "center",
    justifyContent: "space-between",
    gap: spacing.sm,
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
  statusRow: {
    flexDirection: "row",
    alignItems: "center",
    justifyContent: "center",
    gap: 6,
  },
  statusPill: {
    flexDirection: "row",
    alignItems: "center",
    justifyContent: "center",
    gap: 6,
    paddingHorizontal: 14,
    paddingVertical: 8,
    borderRadius: radius.pill,
  },
  campusArt: {
    position: "absolute",
    right: 6,
    top: 2,
    zIndex: 0,
  },
  timingsRow: {
    flexDirection: "row",
    gap: spacing.sm,
  },
  timingCard: {
    flex: 1,
    paddingHorizontal: spacing.md,
    paddingVertical: spacing.md,
    borderRadius: radius.md,
    borderWidth: 1,
    alignItems: "center",
    gap: 4,
  },
  timingHead: {
    flexDirection: "row",
    alignItems: "center",
    gap: 5,
  },
});
