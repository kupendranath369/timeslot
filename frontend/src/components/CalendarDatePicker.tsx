/**
 * Stage 5F.2E.4 — Mobile-Friendly Calendar Date Picker (Aqua Crystal Design).
 * - Displays DD/MM/YYYY to HR administrators.
 * - Stores canonical YYYY-MM-DD internally.
 * - Highlights today's date in the institution's timezone.
 * - Allows clearing optional end dates.
 * - Prevents selecting dates earlier than minDate (e.g., End Date before Start Date).
 * - Allows past dates when minDate is not set (preserving authorized past-dated corrections).
 */
import { Ionicons } from "@react-native-vector-icons/ionicons";
import dayjs from "dayjs";
import { useState } from "react";
import { Modal, Pressable, StyleSheet, Text, View } from "react-native";

import { MonthGrid } from "@/src/components/calendar";
import { radius, spacing, useTheme } from "@/src/theme";
import { formatDateDDMMYYYY, todayInTimezone } from "@/src/utils/shift-helpers";

export interface CalendarDatePickerProps {
  label: string;
  value: string; // canonical YYYY-MM-DD or ""
  onChange: (isoDate: string) => void;
  minDate?: string; // canonical YYYY-MM-DD
  allowClear?: boolean;
  placeholder?: string;
  timezone?: string;
  testID?: string;
  helperText?: string;
}

export function CalendarDatePicker({
  label,
  value,
  onChange,
  minDate,
  allowClear = false,
  placeholder = "DD/MM/YYYY",
  timezone = "Asia/Kolkata",
  testID,
  helperText,
}: CalendarDatePickerProps) {
  const { colors } = useTheme();
  const todayIso = todayInTimezone(timezone);
  const [open, setOpen] = useState(false);
  const [viewMonth, setViewMonth] = useState<string>(() => (value || todayIso).slice(0, 7));

  const handleOpen = () => {
    setViewMonth((value || minDate || todayIso).slice(0, 7));
    setOpen(true);
  };

  const handleSelect = (isoDate: string) => {
    if (minDate && isoDate < minDate) return;
    onChange(isoDate);
    setOpen(false);
  };

  const shiftMonth = (delta: number) => {
    setViewMonth((prev) => dayjs(`${prev}-01`).add(delta, "month").format("YYYY-MM"));
  };

  const displayLabel = value ? formatDateDDMMYYYY(value) : "";

  return (
    <View style={{ gap: 4, flex: 1 }}>
      <Text style={[styles.label, { color: colors.onSurface }]}>{label}</Text>
      <View style={styles.triggerRow}>
        <Pressable
          testID={testID}
          accessibilityRole="button"
          accessibilityLabel={`${label}: ${displayLabel || placeholder}`}
          onPress={handleOpen}
          style={({ pressed }) => [
            styles.trigger,
            {
              backgroundColor: "#FFFFFF",
              borderColor: pressed ? "#2563EB" : "#CBD5E1",
            },
          ]}
        >
          <View style={{ flexDirection: "row", alignItems: "center", gap: 8 }}>
            <Ionicons name="calendar-outline" size={18} color="#2563EB" />
            <Text style={{ fontSize: 14, fontWeight: displayLabel ? "600" : "400", color: displayLabel ? "#0F172A" : "#94A3B8" }}>
              {displayLabel || placeholder}
            </Text>
          </View>
          <Ionicons name="chevron-down" size={16} color={colors.muted} />
        </Pressable>
        {allowClear && !!value && (
          <Pressable
            testID={testID ? `${testID}-clear` : "calendar-picker-clear"}
            accessibilityRole="button"
            accessibilityLabel={`Clear ${label}`}
            onPress={() => onChange("")}
            style={styles.clearBtn}
          >
            <Ionicons name="close-circle" size={20} color="#64748B" />
          </Pressable>
        )}
      </View>
      {!!helperText && <Text style={{ fontSize: 11, color: colors.muted }}>{helperText}</Text>}

      <Modal visible={open} transparent animationType="fade" onRequestClose={() => setOpen(false)}>
        <View style={styles.backdrop}>
          <View
            testID={testID ? `${testID}-modal` : "calendar-date-picker-modal"}
            style={[styles.modalCard, { backgroundColor: "#FFFFFF", borderColor: colors.border }]}
          >
            <View style={styles.modalHeader}>
              <View>
                <Text style={styles.modalTitle}>{label}</Text>
                <Text style={{ fontSize: 12, color: colors.muted }}>
                  Today: {formatDateDDMMYYYY(todayIso)} ({timezone})
                </Text>
              </View>
              <Pressable onPress={() => setOpen(false)} hitSlop={8}>
                <Ionicons name="close" size={22} color={colors.muted} />
              </Pressable>
            </View>

            {/* Month Navigation */}
            <View style={styles.monthNav}>
              <Pressable
                accessibilityRole="button"
                accessibilityLabel="Previous month"
                onPress={() => shiftMonth(-1)}
                style={styles.navBtn}
              >
                <Ionicons name="chevron-back" size={18} color="#2563EB" />
              </Pressable>
              <Text style={styles.monthTitle}>
                {dayjs(`${viewMonth}-01`).format("MMMM YYYY")}
              </Text>
              <Pressable
                accessibilityRole="button"
                accessibilityLabel="Next month"
                onPress={() => shiftMonth(1)}
                style={styles.navBtn}
              >
                <Ionicons name="chevron-forward" size={18} color="#2563EB" />
              </Pressable>
            </View>

            <MonthGrid
              month={viewMonth}
              selected={value || undefined}
              testID={testID ? `${testID}-grid` : "calendar-picker-grid"}
              isDisabled={(d) => Boolean(minDate && d < minDate)}
              dayStyle={(d) =>
                d === todayIso
                  ? { bg: "#EFF6FF", fg: "#1D4ED8", border: "#2563EB" }
                  : undefined
              }
              onSelect={handleSelect}
            />

            <View style={styles.footer}>
              <Pressable
                onPress={() => {
                  if (!minDate || todayIso >= minDate) {
                    handleSelect(todayIso);
                  } else {
                    setViewMonth(todayIso.slice(0, 7));
                  }
                }}
                style={[styles.footerBtn, { backgroundColor: "#EFF6FF" }]}
              >
                <Text style={{ fontSize: 13, fontWeight: "700", color: "#2563EB" }}>Today</Text>
              </Pressable>

              <View style={{ flexDirection: "row", gap: 8 }}>
                {allowClear && (
                  <Pressable
                    onPress={() => {
                      onChange("");
                      setOpen(false);
                    }}
                    style={[styles.footerBtn, { backgroundColor: "#FEF2F2" }]}
                  >
                    <Text style={{ fontSize: 13, fontWeight: "700", color: "#DC2626" }}>Clear</Text>
                  </Pressable>
                )}
                <Pressable
                  onPress={() => setOpen(false)}
                  style={[styles.footerBtn, { backgroundColor: "#F1F5F9" }]}
                >
                  <Text style={{ fontSize: 13, fontWeight: "600", color: "#334155" }}>Cancel</Text>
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
  label: { fontSize: 13, fontWeight: "600" },
  triggerRow: { flexDirection: "row", alignItems: "center", gap: 6 },
  trigger: {
    flex: 1,
    minHeight: 46,
    borderWidth: 1,
    borderRadius: 12,
    paddingHorizontal: 12,
    flexDirection: "row",
    alignItems: "center",
    justifyContent: "space-between",
  },
  clearBtn: {
    width: 34,
    height: 34,
    alignItems: "center",
    justifyContent: "center",
  },
  backdrop: {
    flex: 1,
    backgroundColor: "rgba(15, 23, 42, 0.45)",
    justifyContent: "center",
    alignItems: "center",
    padding: 16,
  },
  modalCard: {
    width: "100%",
    maxWidth: 400,
    borderRadius: radius.lg,
    borderWidth: 1,
    padding: spacing.lg,
    gap: spacing.md,
  },
  modalHeader: {
    flexDirection: "row",
    justifyContent: "space-between",
    alignItems: "flex-start",
  },
  modalTitle: { fontSize: 17, fontWeight: "700", color: "#0F172A" },
  monthNav: {
    flexDirection: "row",
    alignItems: "center",
    justifyContent: "space-between",
  },
  navBtn: {
    width: 34,
    height: 34,
    borderRadius: 10,
    backgroundColor: "#EFF6FF",
    alignItems: "center",
    justifyContent: "center",
  },
  monthTitle: { fontSize: 15, fontWeight: "700", color: "#0F172A" },
  footer: {
    flexDirection: "row",
    alignItems: "center",
    justifyContent: "space-between",
    paddingTop: 8,
    borderTopWidth: StyleSheet.hairlineWidth,
    borderTopColor: "#E2E8F0",
  },
  footerBtn: {
    paddingHorizontal: 14,
    paddingVertical: 9,
    borderRadius: 10,
  },
});
