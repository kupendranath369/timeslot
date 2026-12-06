import { Ionicons } from "@react-native-vector-icons/ionicons";
import { StyleSheet, View } from "react-native";

import { T } from "@/src/components/ui";
import { fmtTime } from "@/src/format";
import { radius, spacing, useTheme } from "@/src/theme";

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
  const running = !!today?.punch_in && !today?.punch_out;

  return (
    <View testID="punch-card" style={styles.timingsRow}>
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
          {today?.punch_in ? (today.mode === "wfh" ? "Work From Home" : "Verified") : "Pending"}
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
});
