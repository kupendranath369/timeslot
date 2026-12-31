/**
 * Stage 5F.2E.3C — Shared Reusable AM/PM Time Picker (Aqua Crystal Design).
 * - Displays 12-hour AM/PM format to users.
 * - Converts accurately to canonical 24-hour HH:MM for backend storage (including 12:00 AM -> 00:00 and 12:00 PM -> 12:00).
 * - Touch-friendly hour/minute grid + exact +/- minute adjustment + keyboard-accessible controls.
 */
import { Ionicons } from "@react-native-vector-icons/ionicons";
import { useState } from "react";
import { Modal, Pressable, ScrollView, StyleSheet, Text, View } from "react-native";

import { composeTime24h, formatTime12h, splitTime12h } from "@/src/utils/shift-helpers";
import { radius, spacing, useTheme } from "@/src/theme";

const HOURS_12 = [1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12];
const MINUTE_PRESETS = [0, 5, 10, 15, 20, 25, 30, 35, 40, 45, 50, 55];

export interface TimePicker12hProps {
  label?: string;
  value: string; // 24-hour HH:MM
  onChange: (hhmm24: string) => void;
  disabled?: boolean;
  testID?: string;
  helperText?: string;
}

export function TimePicker12h({
  label,
  value,
  onChange,
  disabled = false,
  testID,
  helperText,
}: TimePicker12hProps) {
  const { colors } = useTheme();
  const [open, setOpen] = useState(false);
  const initial = splitTime12h(value || "09:00");
  const [hour12, setHour12] = useState<number>(initial.hour12);
  const [minute, setMinute] = useState<number>(initial.minute);
  const [period, setPeriod] = useState<"AM" | "PM">(initial.period);

  const handleOpen = () => {
    const parsed = splitTime12h(value || "09:00");
    setHour12(parsed.hour12);
    setMinute(parsed.minute);
    setPeriod(parsed.period);
    setOpen(true);
  };

  const preview24 = composeTime24h(hour12, minute, period);
  const preview12 = formatTime12h(preview24);

  const stepMinute = (delta: number) => {
    setMinute((prev) => (prev + delta + 60) % 60);
  };

  const handleConfirm = () => {
    onChange(preview24);
    setOpen(false);
  };

  return (
    <View style={{ gap: 4, flex: 1 }}>
      {!!label && (
        <Text style={[styles.fieldLabel, { color: colors.onSurface }]}>{label}</Text>
      )}
      <Pressable
        testID={testID}
        disabled={disabled}
        accessibilityRole="button"
        accessibilityLabel={`${label || "Time"}: ${formatTime12h(value || "09:00")}`}
        onPress={handleOpen}
        style={({ pressed }) => [
          styles.trigger,
          {
            backgroundColor: disabled ? colors.surfaceSecondary : "#FFFFFF",
            borderColor: pressed ? "#2563EB" : "#CBD5E1",
            opacity: disabled ? 0.6 : 1,
          },
        ]}
      >
        <View style={{ flexDirection: "row", alignItems: "center", gap: 8 }}>
          <Ionicons name="time-outline" size={18} color="#2563EB" />
          <Text style={[styles.triggerText, { color: colors.onSurface }]}>
            {formatTime12h(value || "09:00")}
          </Text>
        </View>
        <Ionicons name="chevron-down" size={16} color={colors.muted} />
      </Pressable>
      {!!helperText && (
        <Text style={{ fontSize: 11, color: colors.muted }}>{helperText}</Text>
      )}

      <Modal
        visible={open}
        transparent
        animationType="fade"
        onRequestClose={() => setOpen(false)}
      >
        <View style={styles.backdrop}>
          <View
            testID={testID ? `${testID}-modal` : "time-picker-12h-modal"}
            style={[styles.modalCard, { backgroundColor: "#FFFFFF", borderColor: colors.border }]}
          >
            <View style={styles.modalHeader}>
              <View>
                <Text style={[styles.modalTitle, { color: colors.onSurface }]}>
                  {label ? `Select ${label}` : "Select Time"}
                </Text>
                <Text style={{ fontSize: 12, color: colors.muted }}>
                  12-hour AM/PM selection · stored in 24h format
                </Text>
              </View>
              <Pressable
                onPress={() => setOpen(false)}
                accessibilityRole="button"
                accessibilityLabel="Close time picker"
                hitSlop={8}
              >
                <Ionicons name="close" size={22} color={colors.muted} />
              </Pressable>
            </View>

            {/* Live Selected Time Banner */}
            <View style={styles.previewBanner}>
              <Text testID="time-picker-preview-12h" style={styles.previewTime}>
                {preview12}
              </Text>
              <View style={styles.periodToggle}>
                {(["AM", "PM"] as const).map((p) => {
                  const active = period === p;
                  return (
                    <Pressable
                      key={p}
                      testID={`time-picker-period-${p}`}
                      accessibilityRole="button"
                      accessibilityState={{ selected: active }}
                      onPress={() => setPeriod(p)}
                      style={[
                        styles.periodBtn,
                        { backgroundColor: active ? "#2563EB" : "#FFFFFF", borderColor: active ? "#2563EB" : "#CBD5E1" },
                      ]}
                    >
                      <Text style={{ fontSize: 14, fontWeight: "700", color: active ? "#FFFFFF" : "#0F172A" }}>
                        {p}
                      </Text>
                    </Pressable>
                  );
                })}
              </View>
            </View>

            <ScrollView style={{ maxHeight: 320 }} contentContainerStyle={{ gap: spacing.md }}>
              {/* Hour Selection (1 - 12) */}
              <View style={{ gap: 6 }}>
                <Text style={[styles.groupTitle, { color: colors.muted }]}>Hour (1–12)</Text>
                <View style={styles.grid}>
                  {HOURS_12.map((h) => {
                    const active = hour12 === h;
                    return (
                      <Pressable
                        key={h}
                        testID={`time-picker-hour-${h}`}
                        accessibilityRole="button"
                        accessibilityState={{ selected: active }}
                        onPress={() => setHour12(h)}
                        style={[
                          styles.cell,
                          {
                            backgroundColor: active ? "#2563EB" : "#F8FAFC",
                            borderColor: active ? "#2563EB" : "#E2E8F0",
                          },
                        ]}
                      >
                        <Text style={{ fontSize: 14, fontWeight: active ? "700" : "600", color: active ? "#FFFFFF" : "#0F172A" }}>
                          {h}
                        </Text>
                      </Pressable>
                    );
                  })}
                </View>
              </View>

              {/* Minute Selection */}
              <View style={{ gap: 6 }}>
                <View style={{ flexDirection: "row", alignItems: "center", justifyContent: "space-between" }}>
                  <Text style={[styles.groupTitle, { color: colors.muted }]}>Minute (00–59)</Text>
                  <View style={{ flexDirection: "row", alignItems: "center", gap: 6 }}>
                    <Pressable
                      testID="time-picker-min-dec"
                      accessibilityRole="button"
                      accessibilityLabel="Decrease minute by 1"
                      onPress={() => stepMinute(-1)}
                      style={styles.stepBtn}
                    >
                      <Ionicons name="remove" size={16} color="#2563EB" />
                    </Pressable>
                    <Text style={{ fontSize: 13, fontWeight: "700", color: "#0F172A", minWidth: 26, textAlign: "center" }}>
                      :{String(minute).padStart(2, "0")}
                    </Text>
                    <Pressable
                      testID="time-picker-min-inc"
                      accessibilityRole="button"
                      accessibilityLabel="Increase minute by 1"
                      onPress={() => stepMinute(1)}
                      style={styles.stepBtn}
                    >
                      <Ionicons name="add" size={16} color="#2563EB" />
                    </Pressable>
                  </View>
                </View>
                <View style={styles.grid}>
                  {MINUTE_PRESETS.map((m) => {
                    const active = minute === m;
                    return (
                      <Pressable
                        key={m}
                        testID={`time-picker-min-${String(m).padStart(2, "0")}`}
                        accessibilityRole="button"
                        accessibilityState={{ selected: active }}
                        onPress={() => setMinute(m)}
                        style={[
                          styles.cell,
                          {
                            backgroundColor: active ? "#2563EB" : "#F8FAFC",
                            borderColor: active ? "#2563EB" : "#E2E8F0",
                          },
                        ]}
                      >
                        <Text style={{ fontSize: 13, fontWeight: active ? "700" : "600", color: active ? "#FFFFFF" : "#0F172A" }}>
                          :{String(m).padStart(2, "0")}
                        </Text>
                      </Pressable>
                    );
                  })}
                </View>
              </View>
            </ScrollView>

            <View style={styles.footer}>
              <Text style={{ fontSize: 12, color: colors.muted }}>24h value: {preview24}</Text>
              <View style={{ flexDirection: "row", gap: 8 }}>
                <Pressable
                  onPress={() => setOpen(false)}
                  style={[styles.footerBtn, { backgroundColor: "#F1F5F9" }]}
                >
                  <Text style={{ fontSize: 14, fontWeight: "600", color: "#334155" }}>Cancel</Text>
                </Pressable>
                <Pressable
                  testID="time-picker-confirm-btn"
                  onPress={handleConfirm}
                  style={[styles.footerBtn, { backgroundColor: "#2563EB" }]}
                >
                  <Text style={{ fontSize: 14, fontWeight: "700", color: "#FFFFFF" }}>Apply</Text>
                </Pressable>
              </View>
            </View>
          </View>
        </View>
      </Modal>
    </View>
  );
}

const styles = StyleSheet.create({
  fieldLabel: { fontSize: 13, fontWeight: "600" },
  trigger: {
    minHeight: 46,
    borderWidth: 1,
    borderRadius: 12,
    paddingHorizontal: 12,
    flexDirection: "row",
    alignItems: "center",
    justifyContent: "space-between",
  },
  triggerText: { fontSize: 15, fontWeight: "600" },
  backdrop: {
    flex: 1,
    backgroundColor: "rgba(15, 23, 42, 0.45)",
    justifyContent: "center",
    alignItems: "center",
    padding: 16,
  },
  modalCard: {
    width: "100%",
    maxWidth: 420,
    borderRadius: radius.lg,
    borderWidth: 1,
    padding: spacing.lg,
    gap: spacing.md,
  },
  modalHeader: {
    flexDirection: "row",
    justifyContent: "space-between",
    alignItems: "flex-start",
    gap: 12,
  },
  modalTitle: { fontSize: 17, fontWeight: "700" },
  previewBanner: {
    backgroundColor: "#DDF8F5",
    borderColor: "#B8E4DC",
    borderWidth: 1,
    borderRadius: 14,
    paddingHorizontal: 14,
    paddingVertical: 12,
    flexDirection: "row",
    alignItems: "center",
    justifyContent: "space-between",
  },
  previewTime: { fontSize: 22, fontWeight: "800", color: "#0F172A" },
  periodToggle: { flexDirection: "row", gap: 6 },
  periodBtn: {
    paddingHorizontal: 14,
    paddingVertical: 8,
    borderRadius: 10,
    borderWidth: 1,
  },
  groupTitle: { fontSize: 12, fontWeight: "700", textTransform: "uppercase", letterSpacing: 0.4 },
  grid: {
    flexDirection: "row",
    flexWrap: "wrap",
    gap: 8,
  },
  cell: {
    width: "14.5%",
    minWidth: 44,
    minHeight: 38,
    borderRadius: 10,
    borderWidth: 1,
    alignItems: "center",
    justifyContent: "center",
  },
  stepBtn: {
    width: 30,
    height: 30,
    borderRadius: 8,
    borderWidth: 1,
    borderColor: "#BFDBFE",
    backgroundColor: "#EFF6FF",
    alignItems: "center",
    justifyContent: "center",
  },
  footer: {
    flexDirection: "row",
    alignItems: "center",
    justifyContent: "space-between",
    paddingTop: 8,
    borderTopWidth: StyleSheet.hairlineWidth,
    borderTopColor: "#E2E8F0",
  },
  footerBtn: {
    paddingHorizontal: 16,
    paddingVertical: 10,
    borderRadius: 10,
  },
});
