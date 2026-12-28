import { Ionicons } from "@react-native-vector-icons/ionicons";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import * as Location from "expo-location";
import { useState } from "react";
import { ActivityIndicator, Platform, Pressable, StyleSheet, Text, useWindowDimensions, View } from "react-native";
import Svg, { Circle, Ellipse, Path, Polygon, Rect } from "react-native-svg";

import { api } from "@/src/api";
import { fmtTime } from "@/src/format";
import { radius, serifFont, spacing, useTheme } from "@/src/theme";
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

/**
 * Detailed scalable mint-toned institutional campus SVG illustration.
 * Positioned centered below the punch timestamps and above the punch button.
 */
function CampusIllustration({ width }: { width: number }) {
  const svgW = Math.min(300, Math.max(210, width - 88));
  const svgH = Math.round((svgW / 300) * 102);
  return (
    <View style={styles.campusWrap} pointerEvents="none" testID="punch-campus-illustration">
      <Svg width={svgW} height={svgH} viewBox="0 0 300 102" fill="none">
        {/* Soft horizon ground shadow */}
        <Ellipse cx="150" cy="96" rx="134" ry="5" fill="#99DFD3" opacity="0.45" />

        {/* Left decorative trees */}
        <Rect x="22" y="76" width="5" height="18" rx="2" fill="#5FAEA2" opacity="0.7" />
        <Circle cx="24.5" cy="66" r="14" fill="#8CD8CB" opacity="0.75" />
        <Circle cx="16" cy="72" r="9" fill="#A5E3D8" opacity="0.8" />
        <Rect x="44" y="80" width="4" height="14" rx="2" fill="#5FAEA2" opacity="0.65" />
        <Circle cx="46" cy="73" r="10" fill="#7ACFC1" opacity="0.7" />

        {/* Right decorative trees */}
        <Rect x="273" y="76" width="5" height="18" rx="2" fill="#5FAEA2" opacity="0.7" />
        <Circle cx="275.5" cy="66" r="14" fill="#8CD8CB" opacity="0.75" />
        <Circle cx="284" cy="72" r="9" fill="#A5E3D8" opacity="0.8" />
        <Rect x="252" y="80" width="4" height="14" rx="2" fill="#5FAEA2" opacity="0.65" />
        <Circle cx="254" cy="73" r="10" fill="#7ACFC1" opacity="0.7" />

        {/* Left wing */}
        <Rect x="56" y="48" width="52" height="46" rx="3" fill="#B2E7DE" stroke="#6ABDB0" strokeWidth="1.2" />
        <Rect x="52" y="44" width="60" height="5" rx="2" fill="#7ACFC1" />
        <Rect x="64" y="56" width="9" height="11" rx="1.5" fill="#E6FAF7" />
        <Rect x="78" y="56" width="9" height="11" rx="1.5" fill="#E6FAF7" />
        <Rect x="92" y="56" width="9" height="11" rx="1.5" fill="#E6FAF7" />
        <Rect x="64" y="73" width="9" height="11" rx="1.5" fill="#E6FAF7" />
        <Rect x="78" y="73" width="9" height="11" rx="1.5" fill="#E6FAF7" />
        <Rect x="92" y="73" width="9" height="11" rx="1.5" fill="#E6FAF7" />

        {/* Right wing */}
        <Rect x="192" y="48" width="52" height="46" rx="3" fill="#B2E7DE" stroke="#6ABDB0" strokeWidth="1.2" />
        <Rect x="188" y="44" width="60" height="5" rx="2" fill="#7ACFC1" />
        <Rect x="199" y="56" width="9" height="11" rx="1.5" fill="#E6FAF7" />
        <Rect x="213" y="56" width="9" height="11" rx="1.5" fill="#E6FAF7" />
        <Rect x="227" y="56" width="9" height="11" rx="1.5" fill="#E6FAF7" />
        <Rect x="199" y="73" width="9" height="11" rx="1.5" fill="#E6FAF7" />
        <Rect x="213" y="73" width="9" height="11" rx="1.5" fill="#E6FAF7" />
        <Rect x="227" y="73" width="9" height="11" rx="1.5" fill="#E6FAF7" />

        {/* Central classical building */}
        <Rect x="104" y="34" width="92" height="60" rx="3" fill="#C2EFE7" stroke="#5EB4A7" strokeWidth="1.3" />
        {/* Roof pediment & cupola */}
        <Polygon points="150,12 96,35 204,35" fill="#89D6C8" stroke="#5EB4A7" strokeWidth="1.2" />
        <Circle cx="150" cy="25" r="4.5" fill="#E6FAF7" stroke="#5EB4A7" strokeWidth="1" />
        <Rect x="148.5" y="4" width="3" height="9" rx="1.5" fill="#5EB4A7" />

        {/* Classical portico columns */}
        <Rect x="114" y="42" width="6" height="44" rx="1.5" fill="#E6FAF7" stroke="#7ACFC1" strokeWidth="0.9" />
        <Rect x="128" y="42" width="6" height="44" rx="1.5" fill="#E6FAF7" stroke="#7ACFC1" strokeWidth="0.9" />
        <Rect x="166" y="42" width="6" height="44" rx="1.5" fill="#E6FAF7" stroke="#7ACFC1" strokeWidth="0.9" />
        <Rect x="180" y="42" width="6" height="44" rx="1.5" fill="#E6FAF7" stroke="#7ACFC1" strokeWidth="0.9" />

        {/* Arched central entrance */}
        <Path d="M139 94 V64 C139 57 161 57 161 64 V94 Z" fill="#5EB4A7" opacity="0.85" />
        <Path d="M142 94 V66 C142 61 158 61 158 66 V94 Z" fill="#E6FAF7" opacity="0.65" />

        {/* Entrance steps */}
        <Rect x="126" y="88" width="48" height="3.5" rx="1" fill="#9CE0D4" />
        <Rect x="120" y="91.5" width="60" height="3.5" rx="1" fill="#84D4C6" />
      </Svg>
    </View>
  );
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

  const punchInText = today?.punch_in ? fmtTime(today.punch_in) : "—";
  const punchOutText = today?.punch_out ? fmtTime(today.punch_out) : "—";
  const timestampSize = width <= 350 ? 24 : width <= 380 ? 27 : 30;

  return (
    <View
      testID="punch-card"
      style={[
        styles.heroPanel,
        {
          backgroundColor: colors.attendancePanel,
          borderColor: "#C7ECE5",
        },
      ]}
    >
      {/* Top 2-Column Punch Timestamps with Vertical Divider */}
      <View style={styles.timingsRow} testID="home-checkin-checkout-timings">
        <View style={styles.timingCol}>
          <Text style={[styles.timingLabel, { color: colors.onSurface }]}>Punch In</Text>
          <Text
            numberOfLines={1}
            adjustsFontSizeToFit
            style={[styles.timingValue, { color: colors.onSurface, fontSize: timestampSize }]}
            testID="punch-in-time"
          >
            {punchInText}
          </Text>
        </View>

        <View style={styles.verticalDivider} />

        <View style={styles.timingCol}>
          <Text style={[styles.timingLabel, { color: colors.onSurface }]}>Punch Out</Text>
          <Text
            numberOfLines={1}
            adjustsFontSizeToFit
            style={[styles.timingValue, { color: colors.onSurface, fontSize: timestampSize }]}
            testID="punch-out-time"
          >
            {punchOutText}
          </Text>
        </View>
      </View>

      {/* Detailed Mint Campus Illustration (Below Timestamps, Above Button) */}
      <CampusIllustration width={width} />

      {/* Action Button / Completed Status */}
      {completed ? (
        <View style={[styles.completedPill, { backgroundColor: colors.mintPanel }]} testID="punch-completed-status">
          <Ionicons name="checkmark-circle" size={20} color={colors.success} />
          <Text style={[styles.completedText, { color: colors.onSurface }]}>
            Attendance Completed
          </Text>
        </View>
      ) : (
        <Pressable
          testID="geo-punch-button"
          disabled={punchMutation.isPending}
          onPress={() => punchMutation.mutate()}
          style={({ pressed }) => [
            styles.punchBtn,
            {
              backgroundColor: running ? colors.punchOutTeal : colors.brandPrimary,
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
            {running ? "Punch Out" : "Punch In"}
          </Text>
        </Pressable>
      )}
    </View>
  );
}

const styles = StyleSheet.create({
  heroPanel: {
    paddingHorizontal: spacing.lg,
    paddingTop: spacing.lg,
    paddingBottom: spacing.lg,
    borderRadius: 20,
    borderWidth: 1,
    gap: spacing.md,
  },
  timingsRow: {
    flexDirection: "row",
    alignItems: "center",
    justifyContent: "space-between",
  },
  timingCol: {
    flex: 1,
    alignItems: "center",
    gap: 4,
    paddingHorizontal: 4,
  },
  verticalDivider: {
    width: 1,
    height: 52,
    backgroundColor: "#B8E4DC",
  },
  timingLabel: {
    fontFamily: serifFont,
    fontSize: 17,
    fontWeight: "500",
  },
  timingValue: {
    fontFamily: serifFont,
    fontWeight: "700",
    fontVariant: ["tabular-nums"],
    letterSpacing: -0.3,
  },
  campusWrap: {
    alignItems: "center",
    justifyContent: "center",
    paddingVertical: 2,
  },
  punchBtn: {
    minHeight: 50,
    borderRadius: radius.md,
    flexDirection: "row",
    alignItems: "center",
    justifyContent: "center",
    gap: 8,
    paddingHorizontal: spacing.lg,
  },
  punchBtnText: {
    fontFamily: serifFont,
    fontSize: 18,
    fontWeight: "700",
    color: "#FFFFFF",
  },
  completedPill: {
    minHeight: 48,
    borderRadius: radius.md,
    flexDirection: "row",
    alignItems: "center",
    justifyContent: "center",
    gap: 8,
    paddingHorizontal: spacing.md,
  },
  completedText: {
    fontFamily: serifFont,
    fontSize: 17,
    fontWeight: "700",
  },
});
