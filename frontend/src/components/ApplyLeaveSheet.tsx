import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import dayjs from "dayjs";
import { useState } from "react";
import { Pressable, ScrollView, StyleSheet, View } from "react-native";

import { api } from "@/src/api";
import { useAuth } from "@/src/auth";
import { DateField } from "@/src/components/calendar";
import { Button, ChipRow, Field, Segmented, Sheet, T } from "@/src/components/ui";
import { useToast } from "@/src/toast";
import { radius, spacing, useTheme } from "@/src/theme";

type LeaveType = "casual" | "sick" | "earned";
type DurationMode = "full_day" | "half_day" | "short_leave";

function nextWorkday() {
  let d = dayjs().add(1, "day");
  while (d.day() === 0 || d.day() === 6) d = d.add(1, "day");
  return d.format("YYYY-MM-DD");
}

function parseMinutes(hhmm: string): number | null {
  if (!/^\d{2}:\d{2}$/.test(hhmm)) return null;
  const [h, m] = hhmm.split(":").map(Number);
  if (h < 0 || h > 23 || m < 0 || m > 59) return null;
  return h * 60 + m;
}

const ALL_TIME_SLOTS: { value: string; label: string }[] = Array.from({ length: 48 }, (_, i) => {
  const h = Math.floor(i / 2);
  const m = (i % 2) * 30;
  const value = `${String(h).padStart(2, "0")}:${String(m).padStart(2, "0")}`;
  const period = h >= 12 ? "PM" : "AM";
  const h12 = h % 12 === 0 ? 12 : h % 12;
  const label = `${String(h12).padStart(2, "0")}:${String(m).padStart(2, "0")} ${period}`;
  return { value, label };
});

function addHours(hhmm: string, hrs: number): string {
  const mins = parseMinutes(hhmm);
  if (mins === null) return "11:00";
  const total = Math.min(23 * 60 + 59, mins + Math.round(hrs * 60));
  const h = Math.floor(total / 60);
  const m = total % 60;
  return `${String(h).padStart(2, "0")}:${String(m).padStart(2, "0")}`;
}

export function ApplyLeaveSheet({ visible, onClose, balance }: { visible: boolean; onClose: () => void; balance: Record<LeaveType, number> }) {
  const { colors } = useTheme();
  const toast = useToast();
  const qc = useQueryClient();
  const { user } = useAuth();
  const [type, setType] = useState<LeaveType>("casual");
  const [mode, setMode] = useState<DurationMode>("full_day");
  const [from, setFrom] = useState(nextWorkday());
  const [to, setTo] = useState(nextWorkday());
  const [startTime, setStartTime] = useState("10:00");
  const [endTime, setEndTime] = useState("11:00");
  const [reason, setReason] = useState("");
  const [error, setError] = useState("");

  const [prevVisible, setPrevVisible] = useState(visible);
  if (visible !== prevVisible) {
    setPrevVisible(visible);
    if (visible) {
      setError("");
      setReason("");
      setMode("full_day");
      setFrom(nextWorkday());
      setTo(nextWorkday());
      setStartTime("10:00");
      setEndTime("11:00");
    }
  }

  const isSingleDay = mode !== "full_day";
  const effectiveTo = isSingleDay || to < from ? from : to;
  const half = mode === "half_day";
  const isShort = mode === "short_leave";

  // Short leave duration calculation (HH:MM to HH:MM)
  const startMin = parseMinutes(startTime);
  const endMin = parseMinutes(endTime);
  const diffMin = startMin !== null && endMin !== null ? endMin - startMin : -1;
  const shortHours = isShort && diffMin >= 30 && diffMin <= 240 ? Math.round((diffMin / 60) * 100) / 100 : 0;
  const shortTimeError = isShort
    ? diffMin <= 0
      ? "End time must be after start time"
      : diffMin < 30
        ? "Minimum short leave is 30 minutes"
        : diffMin > 240
          ? "Maximum short leave is 4 hours (use Half day or Full day for longer)"
          : ""
    : "";

  const preview = useQuery({
    queryKey: ["leave-preview", from, effectiveTo, half],
    queryFn: () => api<{ days: number }>(`/leaves/preview?from_date=${from}&to_date=${effectiveTo}&half_day=${half}`),
    enabled: visible && !!user && !isShort,
  });

  const days = isShort ? (shortHours > 0 ? Math.round((shortHours / 8) * 100) / 100 : 0) : (preview.data?.days ?? 0);
  const available = balance?.[type] ?? 0;
  const over = days > available;

  const m = useMutation({
    mutationFn: () =>
      api("/workflow/leaves", {
        body: {
          leave_type: type,
          from_date: from,
          to_date: effectiveTo,
          half_day: half,
          short_leave: isShort,
          ...(isShort ? { start_time: startTime, end_time: endTime } : {}),
          reason,
        },
      }),
    onSuccess: () => {
      toast(isShort ? `Short leave (${startTime}–${endTime}) submitted` : "Leave request submitted into approval workflow");
      qc.invalidateQueries({ queryKey: ["leaves"] });
      qc.invalidateQueries({ queryKey: ["dashboard"] });
      qc.invalidateQueries({ queryKey: ["notifications"] });
      onClose();
    },
    onError: (e: Error) => setError(e.message),
  });

  const submitLabel = isShort
    ? shortHours > 0
      ? `Apply Short Leave (${shortHours} hr${shortHours === 1 ? "" : "s"})`
      : "Apply Short Leave"
    : days
      ? `Apply for ${days} day${days === 1 ? "" : "s"}`
      : "Apply";

  return (
    <Sheet
      visible={visible}
      onClose={onClose}
      title="Apply leave"
      testID="apply-leave-sheet"
      footer={
        <Button
          testID="apply-leave-submit-button"
          title={submitLabel}
          icon="paper-plane"
          disabled={over || !days || !!shortTimeError || reason.trim().length < 3}
          loading={m.isPending}
          onPress={() => m.mutate()}
        />
      }
    >
      <ChipRow
        testID="leave-type"
        value={type}
        onChange={setType}
        options={[
          { key: "casual", label: `Casual · ${balance?.casual ?? 0}` },
          { key: "sick", label: `Sick · ${balance?.sick ?? 0}` },
          { key: "earned", label: `Earned · ${balance?.earned ?? 0}` },
        ]}
      />

      <Segmented
        testID="leave-duration-mode"
        value={mode}
        onChange={setMode}
        options={[
          { key: "full_day", label: "Full day" },
          { key: "half_day", label: "Half day" },
          { key: "short_leave", label: "Short leave" },
        ]}
      />

      <DateField label={isSingleDay ? "Date" : "From"} value={from} onChange={setFrom} testID="leave-from-date" />
      {!isSingleDay && <DateField label="To" value={effectiveTo} onChange={setTo} testID="leave-to-date" isDisabled={(d) => d < from} />}

      {isShort && (
        <View style={{ gap: spacing.sm }}>
          <View style={{ gap: 6 }}>
            <View style={{ flexDirection: "row", justifyContent: "space-between", alignItems: "center" }}>
              <T variant="caption" color="muted">
                From Time
              </T>
              <T variant="caption" color="brandPrimary">
                {startTime}
              </T>
            </View>
            <ScrollView
              nestedScrollEnabled
              style={[styles.timeGridBox, { backgroundColor: colors.surfaceSecondary, borderColor: colors.border }]}
              contentContainerStyle={styles.timeGridContent}
              testID="short-leave-start-time"
            >
              {ALL_TIME_SLOTS.map((slot) => {
                const active = startTime === slot.value;
                return (
                  <Pressable
                    key={`from-${slot.value}`}
                    onPress={() => {
                      setStartTime(slot.value);
                      const sMin = parseMinutes(slot.value);
                      const eMin = parseMinutes(endTime);
                      if (sMin !== null && (eMin === null || eMin <= sMin || eMin - sMin > 240)) {
                        setEndTime(addHours(slot.value, 1));
                      }
                    }}
                    style={[
                      styles.timeChip,
                      {
                        backgroundColor: active ? colors.brandPrimary : colors.surface,
                        borderColor: active ? colors.brandPrimary : colors.border,
                      },
                    ]}
                  >
                    <T variant="caption" color={active ? "#FFFFFF" : "onSurface"} style={{ fontSize: 11 }}>
                      {slot.label}
                    </T>
                  </Pressable>
                );
              })}
            </ScrollView>
          </View>

          <View style={{ gap: 6 }}>
            <View style={{ flexDirection: "row", justifyContent: "space-between", alignItems: "center" }}>
              <T variant="caption" color="muted">
                To Time
              </T>
              <T variant="caption" color="brandPrimary">
                {endTime}
              </T>
            </View>
            <ScrollView
              nestedScrollEnabled
              style={[styles.timeGridBox, { backgroundColor: colors.surfaceSecondary, borderColor: colors.border }]}
              contentContainerStyle={styles.timeGridContent}
              testID="short-leave-end-time"
            >
              {ALL_TIME_SLOTS.map((slot) => {
                const active = endTime === slot.value;
                const slotMin = parseMinutes(slot.value) ?? 0;
                const disabled = startMin !== null && slotMin <= startMin;
                return (
                  <Pressable
                    key={`to-${slot.value}`}
                    disabled={disabled}
                    onPress={() => setEndTime(slot.value)}
                    style={[
                      styles.timeChip,
                      {
                        backgroundColor: active ? colors.brandPrimary : colors.surface,
                        borderColor: active ? colors.brandPrimary : colors.border,
                        opacity: disabled ? 0.35 : 1,
                      },
                    ]}
                  >
                    <T variant="caption" color={active ? "#FFFFFF" : "onSurface"} style={{ fontSize: 11 }}>
                      {slot.label}
                    </T>
                  </Pressable>
                );
              })}
            </ScrollView>
          </View>

          <View style={styles.presetRow}>
            {[
              { hrs: 1, label: "1 hr" },
              { hrs: 2, label: "2 hrs" },
              { hrs: 3, label: "3 hrs" },
              { hrs: 4, label: "4 hrs (Half day)" },
            ].map((p) => (
              <Pressable
                key={p.hrs}
                onPress={() => setEndTime(addHours(startTime, p.hrs))}
                style={[styles.presetPill, { backgroundColor: colors.surfaceSecondary, borderColor: colors.border }]}
              >
                <T variant="caption" color="onSurface">
                  {p.label}
                </T>
              </Pressable>
            ))}
          </View>
          {!!shortTimeError && (
            <T variant="caption" color="error" testID="short-leave-time-error">
              {shortTimeError}
            </T>
          )}
        </View>
      )}

      <View style={[styles.summary, { backgroundColor: over || shortTimeError ? colors.errorSoft : colors.brandTertiary }]} testID="leave-day-count">
        <T variant="h2" color={over || shortTimeError ? "error" : "onBrandTertiary"}>
          {isShort
            ? shortHours > 0
              ? `${shortHours} hr${shortHours === 1 ? "" : "s"} (${startTime} – ${endTime})`
              : "Select time range"
            : `${days} day${days === 1 ? "" : "s"}`}
        </T>
        <T variant="caption" color={over || shortTimeError ? "error" : "onBrandTertiary"}>
          {over
            ? `Exceeds balance · only ${available} ${type} day(s) available`
            : isShort
              ? `Deducts ${days}d · Available: ${available}d → Remaining: ${Math.max(0, Math.round((available - days) * 100) / 100)}d`
              : `Available: ${available}d → Remaining after request: ${Math.max(0, available - days)}d (weekends & holidays excluded)`}
        </T>
      </View>

      <Field label="Reason" testID="leave-reason-input" value={reason} onChangeText={setReason} placeholder="Briefly tell your manager why" multiline />
      {!!error && (
        <T variant="bodyMedium" color="error" testID="apply-leave-error">
          {error}
        </T>
      )}
    </Sheet>
  );
}

const styles = StyleSheet.create({
  timeGridBox: { maxHeight: 132, borderRadius: radius.md, borderWidth: 1 },
  timeGridContent: { flexDirection: "row", flexWrap: "wrap", gap: 6, padding: spacing.xs },
  timeChip: { paddingHorizontal: 8, paddingVertical: 6, borderRadius: radius.sm, borderWidth: 1, minWidth: 74, alignItems: "center" },
  presetRow: { flexDirection: "row", flexWrap: "wrap", gap: spacing.xs },
  presetPill: { paddingHorizontal: spacing.sm + 2, paddingVertical: 6, borderRadius: radius.pill, borderWidth: 1 },
  summary: { padding: spacing.lg, borderRadius: radius.md, gap: 2 },
});
