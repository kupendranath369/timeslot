import { Ionicons } from "@react-native-vector-icons/ionicons";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import * as Location from "expo-location";
import { useState } from "react";
import { ActivityIndicator, Platform, Pressable, StyleSheet, Text, useWindowDimensions, View } from "react-native";

import { api } from "@/src/api";
import { fmtTime } from "@/src/format";
import { serifFont, spacing, useTheme } from "@/src/theme";
import { useToast } from "@/src/toast";

type Rec = {
  punch_in: string;
  punch_out?: string | null;
  mode: string;
  method?: string;
  status: string;
  hours: number;
  geo_verified?: boolean;
  gps_verified?: boolean;
  location_verified?: boolean;
  inside_geofence?: boolean;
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

export function PunchCard({
  today,
}: {
  today: Rec | null;
  office: Office | null;
  settings: Settings;
  organisation?: OrgInfo;
  employeeName?: string;
  userId?: string;
}) {
  const { colors } = useTheme();
  const { width } = useWindowDimensions();
  const toast = useToast();
  const qc = useQueryClient();
  const [pendingReqId, setPendingReqId] = useState<string | null>(null);

  const running = !!today?.punch_in && !today?.punch_out;
  const completed = !!today?.punch_in && !!today?.punch_out;

  const punchMutation = useMutation({
    mutationFn: async () => {
      const coords = await getCurrentCoords();
      const reqId = pendingReqId || makeRequestId();
      setPendingReqId(reqId);
      return api<{ action: "in" | "out"; record: Rec }>("/attendance/punch", {
        method: "POST",
        body: {
          lat: coords.lat,
          lng: coords.lng,
          wfh: false,
          accuracy_m: coords.accuracy_m,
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
        toast("Punch In recorded");
      } else {
        toast("Punch Out recorded — Attendance complete");
      }
    },
    onError: (e: any) => {
      if (e?.status === 409) {
        setPendingReqId(null);
        qc.invalidateQueries({ queryKey: ["dashboard"] });
        qc.invalidateQueries({ queryKey: ["attendance"] });
      } else if (e?.status && e.status >= 400 && e.status < 500) {
        setPendingReqId(null);
      }
      toast(e.message ?? "Punch failed", "error");
    },
  });

  const punchInText = today?.punch_in ? fmtTime(today.punch_in) : "--:--";
  const punchOutText = today?.punch_out ? fmtTime(today.punch_out) : "--:--";
  const timestampSize = width <= 350 ? 22 : width <= 385 ? 25 : 28;

  // Never display "Geo Verified" unless actual geo verification succeeded
  const isGeoVerified = Boolean(
    today?.punch_in &&
      (today.geo_verified === true ||
        today.gps_verified === true ||
        today.location_verified === true ||
        today.inside_geofence === true ||
        today.method === "geo"),
  );
  const punchInStatus = !today?.punch_in
    ? "Not punched in"
    : isGeoVerified
      ? "Geo Verified"
      : today.mode === "wfh"
        ? "Work From Home"
        : "Checked In";
  const punchInStatusColor = !today?.punch_in ? "#64748B" : "#059669";

  const punchOutStatus = completed ? "Checked Out" : running ? "On Shift" : "Pending";
  const punchOutStatusColor = completed ? "#059669" : running ? "#2563EB" : "#64748B";

  return (
    <View testID="punch-card" style={styles.outerAquaCard}>
      {/* Two Equal-Width White Rounded Timing Cards Side by Side */}
      <View style={styles.cardsRow} testID="home-checkin-checkout-timings">
        {/* LEFT CARD — PUNCH IN */}
        <View style={styles.timingCard} testID="punch-in-card">
          <View style={styles.cardTopRow}>
            <Ionicons name="log-in-outline" size={18} color="#059669" />
            <Text style={styles.cardLabel}>Punch In</Text>
          </View>
          <Text
            numberOfLines={1}
            adjustsFontSizeToFit
            style={[styles.cardTimestamp, { fontSize: timestampSize }]}
            testID="punch-in-time"
          >
            {punchInText}
          </Text>
          <View style={styles.statusRow}>
            {isGeoVerified && <Ionicons name="checkmark-circle" size={14} color="#059669" />}
            <Text
              numberOfLines={1}
              style={[styles.cardStatus, { color: punchInStatusColor }]}
              testID="punch-in-status"
            >
              {punchInStatus}
            </Text>
          </View>
        </View>

        {/* RIGHT CARD — PUNCH OUT */}
        <View style={styles.timingCard} testID="punch-out-card">
          <View style={styles.cardTopRow}>
            <Ionicons name="log-out-outline" size={18} color="#2563EB" />
            <Text style={styles.cardLabel}>Punch Out</Text>
          </View>
          <Text
            numberOfLines={1}
            adjustsFontSizeToFit
            style={[styles.cardTimestamp, { fontSize: timestampSize }]}
            testID="punch-out-time"
          >
            {punchOutText}
          </Text>
          <View style={styles.statusRow}>
            {completed && <Ionicons name="checkmark-circle" size={14} color="#059669" />}
            <Text
              numberOfLines={1}
              style={[styles.cardStatus, { color: punchOutStatusColor }]}
              testID="punch-out-status"
            >
              {punchOutStatus}
            </Text>
          </View>
        </View>
      </View>

      {/* Full-Width Crystal Blue Action Button / Completed Confirmation */}
      {completed ? (
        <View style={styles.completedPill} testID="punch-completed-badge">
          <Ionicons name="checkmark-circle" size={20} color="#059669" />
          <Text style={styles.completedText}>Attendance Completed</Text>
        </View>
      ) : (
        <Pressable
          testID="punch-button"
          accessibilityRole="button"
          disabled={punchMutation.isPending}
          onPress={() => punchMutation.mutate()}
          style={({ pressed }) => [
            styles.punchBtn,
            {
              backgroundColor: colors.brandPrimary,
              opacity: punchMutation.isPending ? 0.72 : pressed ? 0.88 : 1,
            },
          ]}
        >
          {punchMutation.isPending ? (
            <ActivityIndicator color="#FFFFFF" size="small" />
          ) : (
            <Ionicons name={running ? "log-out-outline" : "log-in-outline"} size={20} color="#FFFFFF" />
          )}
          <Text style={styles.punchBtnText}>
            {punchMutation.isPending ? "Recording..." : running ? "Punch Out" : "Punch In"}
          </Text>
        </Pressable>
      )}
    </View>
  );
}

const styles = StyleSheet.create({
  outerAquaCard: {
    backgroundColor: "#DDF8F5",
    borderColor: "#C5ECE5",
    borderWidth: 1,
    borderRadius: 20,
    padding: spacing.md,
    gap: 14,
  },
  cardsRow: {
    flexDirection: "row",
    gap: 12,
  },
  timingCard: {
    flex: 1,
    minWidth: 0,
    backgroundColor: "#FFFFFF",
    borderColor: "#E2E8F0",
    borderWidth: 1,
    borderRadius: 16,
    paddingVertical: 14,
    paddingHorizontal: 12,
    gap: 6,
  },
  cardTopRow: {
    flexDirection: "row",
    alignItems: "center",
    gap: 6,
  },
  cardLabel: {
    fontFamily: serifFont,
    fontSize: 15,
    fontWeight: "600",
    color: "#0F172A",
  },
  cardTimestamp: {
    fontFamily: serifFont,
    fontWeight: "700",
    color: "#0F172A",
    fontVariant: ["tabular-nums"],
    lineHeight: 34,
  },
  statusRow: {
    flexDirection: "row",
    alignItems: "center",
    gap: 4,
  },
  cardStatus: {
    fontFamily: serifFont,
    fontSize: 13,
    fontWeight: "600",
  },
  punchBtn: {
    minHeight: 52,
    borderRadius: 14,
    flexDirection: "row",
    alignItems: "center",
    justifyContent: "center",
    gap: 8,
    paddingHorizontal: spacing.lg,
  },
  punchBtnText: {
    fontFamily: serifFont,
    fontSize: 17,
    fontWeight: "700",
    color: "#FFFFFF",
  },
  completedPill: {
    minHeight: 50,
    borderRadius: 14,
    backgroundColor: "#FFFFFF",
    borderColor: "#A7F3D0",
    borderWidth: 1,
    flexDirection: "row",
    alignItems: "center",
    justifyContent: "center",
    gap: 8,
    paddingHorizontal: spacing.lg,
  },
  completedText: {
    fontFamily: serifFont,
    fontSize: 16,
    fontWeight: "700",
    color: "#0F172A",
  },
});
