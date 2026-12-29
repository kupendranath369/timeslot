import { Ionicons } from "@react-native-vector-icons/ionicons";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import * as Location from "expo-location";
import { useCallback, useEffect, useRef, useState } from "react";
import { ActivityIndicator, Platform, Pressable, StyleSheet, Text, useWindowDimensions, View } from "react-native";

import { api } from "@/src/api";
import { fmtTime } from "@/src/format";
import { serifFont, spacing, useTheme } from "@/src/theme";
import { useToast } from "@/src/toast";
import {
  PendingPunchAttempt,
  PunchAction,
  releasePunchLock,
  resolvePunchRequestId,
  shouldPreservePunchRequestId,
  shouldReconcileAttendanceAfterError,
  tryAcquirePunchLock,
} from "@/src/utils/punch-safety";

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
        (err) => {
          if (err?.code === 1) {
            reject(new Error("Location permission denied. Enable location access in your browser settings and try again."));
          } else if (err?.code === 3) {
            reject(new Error("Location request timed out. Move to an open area or check GPS and try again."));
          } else {
            reject(new Error(err.message || "Unable to read your location. Please check GPS and try again."));
          }
        },
        { enableHighAccuracy: true, timeout: 12000, maximumAge: 15000 },
      );
    });
  }
  const { status } = await Location.requestForegroundPermissionsAsync();
  if (status !== "granted") {
    throw new Error("Location permission is required for Geo Punch. Enable location in device settings and retry.");
  }
  const pos = await Promise.race([
    Location.getCurrentPositionAsync({ accuracy: Location.Accuracy.High }),
    new Promise<never>((_, reject) =>
      setTimeout(() => reject(new Error("GPS timed out. Move to an open area and try again.")), 12000),
    ),
  ]);
  return {
    lat: pos.coords.latitude,
    lng: pos.coords.longitude,
    accuracy_m: typeof pos.coords.accuracy === "number" ? Math.round(pos.coords.accuracy) : undefined,
  };
}

function makeRequestId(): string {
  return `p_${Date.now()}_${Math.random().toString(36).slice(2, 10)}`;
}

const PENDING_STORAGE_KEY = "clockin_pending_punch_attempt_v1";

function loadStoredPendingAttempt(userId?: string): PendingPunchAttempt | null {
  if (Platform.OS !== "web" || typeof window === "undefined" || !window.sessionStorage) return null;
  try {
    const raw = window.sessionStorage.getItem(`${PENDING_STORAGE_KEY}:${userId || "me"}`);
    if (!raw) return null;
    const parsed = JSON.parse(raw);
    if (
      parsed &&
      typeof parsed.requestId === "string" &&
      (parsed.action === "in" || parsed.action === "out") &&
      typeof parsed.createdAt === "number"
    ) {
      return parsed as PendingPunchAttempt;
    }
  } catch {}
  return null;
}

function saveStoredPendingAttempt(attempt: PendingPunchAttempt | null, userId?: string): void {
  if (Platform.OS !== "web" || typeof window === "undefined" || !window.sessionStorage) return;
  try {
    const key = `${PENDING_STORAGE_KEY}:${userId || "me"}`;
    if (!attempt) window.sessionStorage.removeItem(key);
    else window.sessionStorage.setItem(key, JSON.stringify(attempt));
  } catch {}
}

export function PunchCard({
  today,
  userId,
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
  const [pendingAttempt, setPendingAttempt] = useState<PendingPunchAttempt | null>(() => loadStoredPendingAttempt(userId));
  const pendingAttemptRef = useRef<PendingPunchAttempt | null>(pendingAttempt);
  const submittingRef = useRef<boolean>(false);

  const running = !!today?.punch_in && !today?.punch_out;
  const completed = !!today?.punch_in && !!today?.punch_out;
  const intendedAction: PunchAction = running ? "out" : "in";

  const updatePendingAttempt = useCallback((next: PendingPunchAttempt | null) => {
    pendingAttemptRef.current = next;
    setPendingAttempt(next);
    saveStoredPendingAttempt(next, userId);
  }, [userId]);

  // Clear stale pending attempt automatically once server state has advanced past it
  useEffect(() => {
    const cur = pendingAttemptRef.current;
    if (!cur) return;
    if ((cur.action === "in" && (running || completed)) || (cur.action === "out" && completed)) {
      updatePendingAttempt(null);
    }
  }, [running, completed, updatePendingAttempt]);

  const punchMutation = useMutation({
    mutationFn: async (action: PunchAction) => {
      const coords = await getCurrentCoords();
      const attempt = resolvePunchRequestId(pendingAttemptRef.current, action, Date.now(), makeRequestId);
      updatePendingAttempt(attempt);
      return api<{ action: "in" | "out"; record: Rec }>("/attendance/punch", {
        method: "POST",
        body: {
          action,
          lat: coords.lat,
          lng: coords.lng,
          wfh: false,
          accuracy_m: coords.accuracy_m,
          request_id: attempt.requestId,
          source: Platform.OS === "web" ? "web" : "mobile",
        },
      });
    },
    onSuccess: (res) => {
      updatePendingAttempt(null);
      qc.invalidateQueries({ queryKey: ["dashboard"] });
      qc.invalidateQueries({ queryKey: ["attendance"] });
      if (res.action === "in") {
        toast("Punch In recorded");
      } else {
        toast("Punch Out recorded — Attendance complete");
      }
    },
    onError: (e: any) => {
      const status = typeof e?.status === "number" ? e.status : undefined;
      if (!shouldPreservePunchRequestId(status)) {
        updatePendingAttempt(null);
      }
      if (shouldReconcileAttendanceAfterError(status)) {
        qc.invalidateQueries({ queryKey: ["dashboard"] });
        qc.invalidateQueries({ queryKey: ["attendance"] });
      }
      toast(e?.message ?? "Punch failed", "error");
    },
    onSettled: () => {
      releasePunchLock(submittingRef);
    },
  });

  const handlePunchPress = () => {
    if (completed || punchMutation.isPending) return;
    if (!tryAcquirePunchLock(submittingRef)) return;
    punchMutation.mutate(intendedAction);
  };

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
          onPress={handlePunchPress}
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
