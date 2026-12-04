import { Ionicons } from "@react-native-vector-icons/ionicons";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import * as Haptics from "expo-haptics";
import * as Location from "expo-location";
import { useEffect, useState } from "react";
import { Linking, Platform, Pressable, StyleSheet, Switch, View } from "react-native";
import Svg, { Circle } from "react-native-svg";

import { api } from "@/src/api";
import { Button, Card, Sheet, T } from "@/src/components/ui";
import { fmtDuration, fmtHours, fmtTime } from "@/src/format";
import { useToast } from "@/src/toast";
import { font, radius, spacing, useTheme } from "@/src/theme";

type Rec = { punch_in: string; punch_out?: string | null; mode: string; status: string; hours: number; in_distance_m?: number | null };
type Office = { id: string; name: string; lat: number; lng: number; radius_m: number };
type Settings = { shift_start: string; shift_end: string; grace_minutes: number };
type Coords = { lat: number; lng: number } | null;

const RING = 148;
const STROKE = 10;

function haptic(kind: "success" | "light" | "warning") {
  if (Platform.OS === "web") return;
  if (kind === "light") Haptics.impactAsync(Haptics.ImpactFeedbackStyle.Light);
  else Haptics.notificationAsync(kind === "success" ? Haptics.NotificationFeedbackType.Success : Haptics.NotificationFeedbackType.Warning);
}

export function PunchCard({ today, office, settings }: { today: Rec | null; office: Office | null; settings: Settings }) {
  const { colors } = useTheme();
  const toast = useToast();
  const qc = useQueryClient();
  const [wfh, setWfh] = useState(today?.mode === "wfh");
  const [now, setNow] = useState(Date.now());
  const [perm, setPerm] = useState<null | "ask" | "denied" | "blocked">(null);
  const [locating, setLocating] = useState(false);
  const [lastError, setLastError] = useState<string | null>(null);

  const running = !!today?.punch_in && !today?.punch_out;
  const done = !!today?.punch_out;

  useEffect(() => {
    if (!running) return;
    const t = setInterval(() => setNow(Date.now()), 1000);
    return () => clearInterval(t);
  }, [running]);

  const [sh, sm] = settings.shift_start.split(":").map(Number);
  const [eh, em] = settings.shift_end.split(":").map(Number);
  const shiftMs = (eh * 60 + em - (sh * 60 + sm)) * 60000;
  const elapsed = running ? now - new Date(today!.punch_in).getTime() : done ? today!.hours * 3600000 : 0;
  const progress = Math.min(1, elapsed / shiftMs);
  const circ = (RING - STROKE) * Math.PI;

  const mutation = useMutation({
    mutationFn: (coords: Coords) => api<{ action: "in" | "out" }>("/attendance/punch", { body: { wfh, lat: coords?.lat ?? null, lng: coords?.lng ?? null } }),
    onSuccess: (r) => {
      haptic("success");
      setLastError(null);
      toast(r.action === "in" ? `Punched in${wfh ? " · WFH" : ""}. Have a great day!` : "Punched out. See you tomorrow!");
      qc.invalidateQueries({ queryKey: ["dashboard"] });
      qc.invalidateQueries({ queryKey: ["attendance"] });
    },
    onError: (e: Error) => {
      haptic("warning");
      setLastError(e.message);
      toast(e.message, "error");
    },
  });

  async function readCoords(): Promise<Coords> {
    setLocating(true);
    try {
      const pos = await Location.getCurrentPositionAsync({ accuracy: Location.Accuracy.Balanced });
      return { lat: pos.coords.latitude, lng: pos.coords.longitude };
    } catch {
      return null;
    } finally {
      setLocating(false);
    }
  }

  async function punch() {
    const isWfh = running ? today?.mode === "wfh" : wfh;
    const p = await Location.getForegroundPermissionsAsync();
    if (p.granted) return mutation.mutate(await readCoords());
    if (isWfh) return mutation.mutate(null); // location optional when working from home
    setPerm(p.canAskAgain ? "ask" : "blocked");
  }

  async function allowLocation() {
    const r = await Location.requestForegroundPermissionsAsync();
    if (r.granted) {
      setPerm(null);
      mutation.mutate(await readCoords());
    } else setPerm(r.canAskAgain && perm === "ask" ? "denied" : "blocked");
  }

  function simulateOffice() {
    setPerm(null);
    if (office) mutation.mutate({ lat: office.lat, lng: office.lng });
  }

  const busy = mutation.isPending || locating;
  const statusLabel = done ? "Shift completed" : running ? (today?.mode === "wfh" ? "Working from home" : "On shift · Office") : "Not punched in";

  return (
    <Card testID="punch-card" style={{ gap: spacing.lg }}>
      <View style={styles.top}>
        <View style={{ flex: 1, gap: 2 }}>
          <T variant="label">Today&apos;s shift</T>
          <T variant="h3">
            {settings.shift_start} – {settings.shift_end}
          </T>
          <View style={styles.statusRow}>
            <View style={[styles.liveDot, { backgroundColor: running ? colors.success : done ? colors.info : colors.muted }]} />
            <T variant="caption" color="onSurfaceTertiary" testID="punch-status">
              {statusLabel}
            </T>
          </View>
        </View>
        {!running && !done && (
          <View style={styles.wfh}>
            <T variant="bodyMedium">WFH</T>
            <Switch
              testID="wfh-toggle"
              value={wfh}
              onValueChange={(v) => {
                haptic("light");
                setWfh(v);
              }}
              trackColor={{ true: colors.wfh, false: colors.surfaceTertiary }}
              thumbColor={colors.surface}
            />
          </View>
        )}
      </View>

      <View style={styles.ringWrap}>
        <Svg width={RING} height={RING} style={{ transform: [{ rotate: "-90deg" }] }}>
          <Circle cx={RING / 2} cy={RING / 2} r={(RING - STROKE) / 2} stroke={colors.surfaceTertiary} strokeWidth={STROKE} fill="none" />
          <Circle
            cx={RING / 2}
            cy={RING / 2}
            r={(RING - STROKE) / 2}
            stroke={today?.mode === "wfh" || (!today && wfh) ? colors.wfh : colors.brandSecondary}
            strokeWidth={STROKE}
            fill="none"
            strokeDasharray={`${circ} ${circ}`}
            strokeDashoffset={circ * (1 - progress)}
            strokeLinecap="round"
          />
        </Svg>
        <View style={styles.ringCenter}>
          <T variant="mono" style={{ fontSize: 24, letterSpacing: -0.5 }} testID="shift-timer">
            {done ? fmtHours(today!.hours) : fmtDuration(elapsed)}
          </T>
          <T variant="caption">{done ? "worked" : `${Math.round(progress * 100)}% of shift`}</T>
        </View>
      </View>

      <View style={styles.times}>
        <View style={{ flex: 1 }}>
          <T variant="caption">Punch in</T>
          <T variant="mono" testID="punch-in-time">
            {fmtTime(today?.punch_in)}
          </T>
        </View>
        <View style={{ flex: 1, alignItems: "center" }}>
          <T variant="caption">Status</T>
          <T variant="bodyMedium" color={today?.status === "late" ? "late" : today?.status === "wfh" ? "wfh" : today ? "present" : "muted"}>
            {today ? today.status.toUpperCase() : "—"}
          </T>
        </View>
        <View style={{ flex: 1, alignItems: "flex-end" }}>
          <T variant="caption">Punch out</T>
          <T variant="mono" testID="punch-out-time">
            {fmtTime(today?.punch_out)}
          </T>
        </View>
      </View>

      {!done && (
        <Button
          testID="punch-button"
          title={running ? "Punch Out" : "Punch In"}
          icon={running ? "log-out-outline" : "finger-print"}
          variant={running ? "danger" : "primary"}
          loading={busy}
          onPress={punch}
          style={{ minHeight: 56 }}
        />
      )}
      {!!lastError && !running && !wfh && (
        <Pressable testID="simulate-office-button" onPress={simulateOffice} style={[styles.sim, { borderColor: colors.border }]}>
          <Ionicons name="navigate-circle-outline" size={18} color={colors.brandSecondary} />
          <T variant="caption" color="onSurfaceTertiary" style={{ flex: 1 }}>
            Demo: simulate being at {office?.name ?? "the office"}
          </T>
        </Pressable>
      )}
      {office && (
        <View style={styles.statusRow}>
          <Ionicons name="location-outline" size={14} color={colors.muted} />
          <T variant="caption" numberOfLines={1} style={{ flex: 1 }}>
            {office.name} · {office.radius_m} m geofence
          </T>
        </View>
      )}

      <Sheet visible={!!perm} onClose={() => setPerm(null)} title="Verify your location" testID="location-permission-sheet">
        <View style={[styles.permIcon, { backgroundColor: colors.brandTertiary }]}>
          <Ionicons name="location" size={30} color={colors.onBrandTertiary} />
        </View>
        <T variant="body" color="onSurfaceTertiary">
          {perm === "blocked"
            ? "Location access is turned off for Time Mark. Enable it in Settings to punch from the office, or switch to WFH."
            : perm === "denied"
              ? "We only use your location at punch time to confirm you're inside the office geofence. Please allow it to continue."
              : "Time Mark checks your location once when you punch, to confirm you're inside the office geofence. It's never tracked in the background."}
        </T>
        {perm === "blocked" ? (
          Platform.OS !== "web" && <Button testID="open-settings-button" title="Open Settings" icon="settings-outline" onPress={() => Linking.openSettings()} />
        ) : (
          <Button testID="allow-location-button" title="Allow location" icon="location-outline" onPress={allowLocation} />
        )}
        <Button
          testID="switch-wfh-button"
          variant="secondary"
          title="Switch to WFH instead"
          icon="home-outline"
          onPress={() => {
            setWfh(true);
            setPerm(null);
          }}
        />
        <Button testID="sheet-simulate-office-button" variant="ghost" title="Demo: simulate office location" onPress={simulateOffice} />
      </Sheet>
    </Card>
  );
}

const styles = StyleSheet.create({
  top: { flexDirection: "row", alignItems: "flex-start" },
  statusRow: { flexDirection: "row", alignItems: "center", gap: 6, marginTop: 2 },
  liveDot: { width: 8, height: 8, borderRadius: 4 },
  wfh: { flexDirection: "row", alignItems: "center", gap: spacing.sm },
  ringWrap: { alignItems: "center", justifyContent: "center" },
  ringCenter: { position: "absolute", alignItems: "center" },
  times: { flexDirection: "row" },
  sim: { flexDirection: "row", alignItems: "center", gap: spacing.sm, borderWidth: StyleSheet.hairlineWidth, borderRadius: radius.md, padding: spacing.md, borderStyle: "dashed" },
  permIcon: { width: 64, height: 64, borderRadius: 32, alignItems: "center", justifyContent: "center", alignSelf: "center" },
  _f: { fontFamily: font.regular },
});
