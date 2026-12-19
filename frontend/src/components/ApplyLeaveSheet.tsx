import { Ionicons } from "@react-native-vector-icons/ionicons";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import dayjs from "dayjs";
import { useState } from "react";
import { Modal, Pressable, ScrollView, StyleSheet, View } from "react-native";

import { api } from "@/src/api";
import { useAuth } from "@/src/auth";
import { DateField } from "@/src/components/calendar";
import { Button, ChipRow, Field, Segmented, Sheet, T } from "@/src/components/ui";
import { useToast } from "@/src/toast";
import { radius, spacing, useTheme } from "@/src/theme";

type LeaveType =
  | "casual"
  | "sick"
  | "earned"
  | "maternity"
  | "paternity"
  | "comp_off"
  | "lwp"
  | "half_day"
  | "short_leave"
  | "on_duty"
  | "academic";
type DurationMode = "full_day" | "half_day" | "short_leave";

const DEFAULT_LEAVE_LABELS: Record<LeaveType, string> = {
  casual: "Casual Leave",
  sick: "Sick Leave",
  earned: "Earned Leave",
  maternity: "Maternity Leave",
  paternity: "Paternity Leave",
  comp_off: "Compensatory Off",
  lwp: "Leave Without Pay",
  half_day: "Half-Day Leave",
  short_leave: "Short Leave",
  on_duty: "On Duty",
  academic: "Academic Leave",
};
const UNLIMITED_LEAVE_TYPES = new Set<string>(["lwp", "on_duty", "academic"]);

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

function formatTime12h(hhmm: string): string {
  const mins = parseMinutes(hhmm);
  if (mins === null) return hhmm;
  const h = Math.floor(mins / 60);
  const m = mins % 60;
  const period = h >= 12 ? "PM" : "AM";
  const h12 = h % 12 === 0 ? 12 : h % 12;
  return `${String(h12).padStart(2, "0")}:${String(m).padStart(2, "0")} ${period}`;
}

const TIME_CHART_GROUPS: { title: string; icon: "sunny-outline" | "partly-sunny-outline" | "moon-outline"; slots: { value: string; label: string }[] }[] = [
  {
    title: "Morning (06:00 AM – 11:30 AM)",
    icon: "sunny-outline",
    slots: ALL_TIME_SLOTS.filter((s) => {
      const m = parseMinutes(s.value) ?? 0;
      return m >= 360 && m < 720;
    }),
  },
  {
    title: "Afternoon (12:00 PM – 05:30 PM)",
    icon: "partly-sunny-outline",
    slots: ALL_TIME_SLOTS.filter((s) => {
      const m = parseMinutes(s.value) ?? 0;
      return m >= 720 && m < 1080;
    }),
  },
  {
    title: "Evening & Night (06:00 PM – 05:30 AM)",
    icon: "moon-outline",
    slots: [
      ...ALL_TIME_SLOTS.filter((s) => (parseMinutes(s.value) ?? 0) >= 1080),
      ...ALL_TIME_SLOTS.filter((s) => (parseMinutes(s.value) ?? 0) < 360),
    ],
  },
];

function addHours(hhmm: string, hrs: number): string {
  const mins = parseMinutes(hhmm);
  if (mins === null) return "11:00";
  const total = Math.min(23 * 60 + 59, mins + Math.round(hrs * 60));
  const h = Math.floor(total / 60);
  const m = total % 60;
  return `${String(h).padStart(2, "0")}:${String(m).padStart(2, "0")}`;
}

export function ApplyLeaveSheet({ visible, onClose, balance }: { visible: boolean; onClose: () => void; balance: Record<string, number> }) {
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
  const [timeChartOpen, setTimeChartOpen] = useState(false);
  const [timePickerTarget, setTimePickerTarget] = useState<"start" | "end">("start");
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
      setTimeChartOpen(false);
      setTimePickerTarget("start");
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

  const policiesQ = useQuery({
    queryKey: ["hr-leave-policies"],
    queryFn: () => api<Record<string, { label?: string; enabled?: boolean; paid?: boolean; annual_allocation?: number }>>("/hr/leave-policies"),
    enabled: visible && !!user,
  });

  const leaveOptions: { value: LeaveType; label: string }[] = (() => {
    const pol = policiesQ.data;
    if (!pol) {
      return [
        { value: "casual", label: `Casual (${balance?.casual ?? 0})` },
        { value: "sick", label: `Sick (${balance?.sick ?? 0})` },
        { value: "earned", label: `Earned (${balance?.earned ?? 0})` },
      ];
    }
    return (Object.keys(DEFAULT_LEAVE_LABELS) as LeaveType[])
      .filter((k) => pol[k]?.enabled !== false)
      .map((k) => {
        const lbl = pol[k]?.label || DEFAULT_LEAVE_LABELS[k];
        return {
          value: k,
          label: UNLIMITED_LEAVE_TYPES.has(k) ? lbl : `${lbl} (${balance?.[k] ?? pol[k]?.annual_allocation ?? 0})`,
        };
      });
  })();

  const preview = useQuery({
    queryKey: ["leave-preview", from, effectiveTo, half],
    queryFn: () => api<{ days: number }>(`/leaves/preview?from_date=${from}&to_date=${effectiveTo}&half_day=${half}`),
    enabled: visible && !!user && !isShort,
  });

  const days = isShort ? (shortHours > 0 ? Math.round((shortHours / 8) * 100) / 100 : 0) : (preview.data?.days ?? 0);
  const available = balance?.[type] ?? policiesQ.data?.[type]?.annual_allocation ?? 0;
  const over = !UNLIMITED_LEAVE_TYPES.has(type) && days > available;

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
        options={leaveOptions.map((o) => ({ key: o.value, label: o.label }))}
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
          <View style={styles.timeTriggerRow}>
            <Pressable
              testID="short-leave-start-time"
              onPress={() => {
                setTimePickerTarget("start");
                setTimeChartOpen(true);
              }}
              style={[styles.timeTriggerCard, { backgroundColor: colors.surfaceSecondary, borderColor: colors.border }]}
            >
              <View style={{ flexDirection: "row", alignItems: "center", justifyContent: "space-between" }}>
                <T variant="caption" color="muted">
                  From Time
                </T>
                <Ionicons name="time-outline" size={14} color={colors.brandPrimary} />
              </View>
              <T variant="h3" color="brandPrimary">
                {formatTime12h(startTime)}
              </T>
              <T variant="caption" color="muted" style={{ fontSize: 10 }}>
                Tap to pick
              </T>
            </Pressable>

            <View style={styles.timeArrowWrap}>
              <Ionicons name="arrow-forward" size={16} color={colors.muted} />
            </View>

            <Pressable
              testID="short-leave-end-time"
              onPress={() => {
                setTimePickerTarget("end");
                setTimeChartOpen(true);
              }}
              style={[styles.timeTriggerCard, { backgroundColor: colors.surfaceSecondary, borderColor: colors.border }]}
            >
              <View style={{ flexDirection: "row", alignItems: "center", justifyContent: "space-between" }}>
                <T variant="caption" color="muted">
                  To Time
                </T>
                <Ionicons name="time-outline" size={14} color={colors.brandPrimary} />
              </View>
              <T variant="h3" color="brandPrimary">
                {formatTime12h(endTime)}
              </T>
              <T variant="caption" color="muted" style={{ fontSize: 10 }}>
                Tap to pick
              </T>
            </Pressable>
          </View>

          <View style={styles.presetRow}>
            {[
              { hrs: 1, label: "1 hr" },
              { hrs: 2, label: "2 hrs" },
              { hrs: 3, label: "3 hrs" },
              { hrs: 4, label: "4 hrs (Half day)" },
            ].map((p) => {
              const activePreset = diffMin === p.hrs * 60;
              return (
                <Pressable
                  key={p.hrs}
                  onPress={() => setEndTime(addHours(startTime, p.hrs))}
                  style={[
                    styles.presetPill,
                    {
                      backgroundColor: activePreset ? colors.brandPrimary : colors.surfaceSecondary,
                      borderColor: activePreset ? colors.brandPrimary : colors.border,
                    },
                  ]}
                >
                  <T variant="caption" color={activePreset ? "#FFFFFF" : "onSurface"}>
                    {p.label}
                  </T>
                </Pressable>
              );
            })}
          </View>
          {!!shortTimeError && (
            <T variant="caption" color="error" testID="short-leave-time-error">
              {shortTimeError}
            </T>
          )}

          <Modal
            visible={timeChartOpen}
            transparent
            animationType="fade"
            onRequestClose={() => setTimeChartOpen(false)}
          >
            <View style={styles.floatingBackdrop}>
              <Pressable style={StyleSheet.absoluteFill} onPress={() => setTimeChartOpen(false)} />
              <View style={[styles.floatingCard, { backgroundColor: colors.surface, borderColor: colors.border }]} testID="short-leave-time-chart-modal">
                <View style={[styles.floatingHeader, { borderBottomColor: colors.divider }]}>
                  <View style={{ flexDirection: "row", alignItems: "center", gap: 8 }}>
                    <Ionicons name="time" size={18} color={colors.brandPrimary} />
                    <T variant="h3">Select Short Leave Timings</T>
                  </View>
                  <Pressable onPress={() => setTimeChartOpen(false)} hitSlop={8} style={styles.closeBtn}>
                    <Ionicons name="close" size={20} color={colors.muted} />
                  </Pressable>
                </View>

                <View style={[styles.targetBar, { backgroundColor: colors.surfaceSecondary, borderColor: colors.border }]}>
                  <Pressable
                    onPress={() => setTimePickerTarget("start")}
                    style={[
                      styles.targetTab,
                      timePickerTarget === "start" && { backgroundColor: colors.brandPrimary },
                    ]}
                  >
                    <T variant="caption" color={timePickerTarget === "start" ? "#FFFFFF" : "muted"} style={{ fontSize: 10 }}>
                      FROM
                    </T>
                    <T variant="bodyMedium" color={timePickerTarget === "start" ? "#FFFFFF" : "onSurface"}>
                      {formatTime12h(startTime)}
                    </T>
                  </Pressable>

                  <Ionicons name="arrow-forward" size={16} color={colors.muted} />

                  <Pressable
                    onPress={() => setTimePickerTarget("end")}
                    style={[
                      styles.targetTab,
                      timePickerTarget === "end" && { backgroundColor: colors.brandPrimary },
                    ]}
                  >
                    <T variant="caption" color={timePickerTarget === "end" ? "#FFFFFF" : "muted"} style={{ fontSize: 10 }}>
                      TO
                    </T>
                    <T variant="bodyMedium" color={timePickerTarget === "end" ? "#FFFFFF" : "onSurface"}>
                      {formatTime12h(endTime)}
                    </T>
                  </Pressable>
                </View>

                <T variant="caption" color="muted" style={{ paddingHorizontal: spacing.md, paddingTop: spacing.xs }}>
                  {timePickerTarget === "start"
                    ? "Step 1: Tap a start time on the chart"
                    : "Step 2: Tap an end time (30 min – 4 hrs after start)"}
                </T>

                <ScrollView
                  style={styles.floatingScroll}
                  contentContainerStyle={styles.floatingScrollContent}
                  showsVerticalScrollIndicator
                >
                  {TIME_CHART_GROUPS.map((group) => (
                    <View key={group.title} style={{ gap: 6 }}>
                      <View style={{ flexDirection: "row", alignItems: "center", gap: 6 }}>
                        <Ionicons name={group.icon} size={14} color={colors.brandPrimary} />
                        <T variant="caption" color="muted" style={{ fontWeight: "600" }}>
                          {group.title}
                        </T>
                      </View>
                      <View style={styles.chartGrid}>
                        {group.slots.map((slot) => {
                          const slotMin = parseMinutes(slot.value) ?? 0;
                          const isStart = startTime === slot.value;
                          const isEnd = endTime === slot.value;
                          const inRange =
                            startMin !== null &&
                            endMin !== null &&
                            endMin > startMin &&
                            slotMin > startMin &&
                            slotMin < endMin;
                          const disabled =
                            timePickerTarget === "end" &&
                            startMin !== null &&
                            (slotMin <= startMin || slotMin - startMin > 240);

                          return (
                            <Pressable
                              key={`chart-${slot.value}`}
                              disabled={disabled}
                              onPress={() => {
                                if (timePickerTarget === "start") {
                                  setStartTime(slot.value);
                                  const sMin = parseMinutes(slot.value);
                                  const eMin = parseMinutes(endTime);
                                  if (sMin !== null && (eMin === null || eMin <= sMin || eMin - sMin > 240)) {
                                    setEndTime(addHours(slot.value, 1));
                                  }
                                  setTimePickerTarget("end");
                                } else {
                                  setEndTime(slot.value);
                                }
                              }}
                              style={[
                                styles.chartCell,
                                {
                                  backgroundColor:
                                    isStart || isEnd
                                      ? colors.brandPrimary
                                      : inRange
                                        ? colors.brandTertiary
                                        : colors.surfaceSecondary,
                                  borderColor:
                                    isStart || isEnd || inRange ? colors.brandPrimary : colors.border,
                                  opacity: disabled ? 0.3 : 1,
                                },
                              ]}
                            >
                              <T
                                variant="caption"
                                color={isStart || isEnd ? "#FFFFFF" : inRange ? "onBrandTertiary" : "onSurface"}
                                style={{ fontSize: 11, fontWeight: isStart || isEnd ? "700" : "500" }}
                              >
                                {slot.label}
                              </T>
                            </Pressable>
                          );
                        })}
                      </View>
                    </View>
                  ))}
                </ScrollView>

                <View style={[styles.floatingFooter, { borderTopColor: colors.divider }]}>
                  <View style={{ flex: 1 }}>
                    <T variant="bodyMedium" color={shortTimeError ? "error" : "onSurface"}>
                      {shortHours > 0
                        ? `${formatTime12h(startTime)} – ${formatTime12h(endTime)} (${shortHours} hr${shortHours === 1 ? "" : "s"})`
                        : shortTimeError || "Select valid range"}
                    </T>
                  </View>
                  <Button
                    small
                    title="Done"
                    icon="checkmark"
                    disabled={!!shortTimeError}
                    onPress={() => setTimeChartOpen(false)}
                  />
                </View>
              </View>
            </View>
          </Modal>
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
  timeTriggerRow: { flexDirection: "row", alignItems: "center", gap: spacing.xs },
  timeTriggerCard: { flex: 1, padding: spacing.sm + 2, borderRadius: radius.md, borderWidth: 1, gap: 2 },
  timeArrowWrap: { paddingHorizontal: 2, alignItems: "center", justifyContent: "center" },
  presetRow: { flexDirection: "row", flexWrap: "wrap", gap: spacing.xs },
  presetPill: { paddingHorizontal: spacing.sm + 2, paddingVertical: 6, borderRadius: radius.pill, borderWidth: 1 },
  floatingBackdrop: {
    flex: 1,
    backgroundColor: "rgba(0,0,0,0.5)",
    justifyContent: "center",
    alignItems: "center",
    padding: spacing.md,
  },
  floatingCard: {
    width: "100%",
    maxWidth: 440,
    maxHeight: "82%",
    borderRadius: radius.lg,
    borderWidth: 1,
    overflow: "hidden",
    shadowColor: "#000",
    shadowOffset: { width: 0, height: 10 },
    shadowOpacity: 0.25,
    shadowRadius: 20,
    elevation: 12,
  },
  floatingHeader: {
    flexDirection: "row",
    alignItems: "center",
    justifyContent: "space-between",
    paddingHorizontal: spacing.md,
    paddingVertical: spacing.sm + 2,
    borderBottomWidth: 1,
  },
  closeBtn: { padding: 4 },
  targetBar: {
    flexDirection: "row",
    alignItems: "center",
    gap: spacing.xs,
    marginHorizontal: spacing.md,
    marginTop: spacing.sm,
    padding: 4,
    borderRadius: radius.md,
    borderWidth: 1,
  },
  targetTab: {
    flex: 1,
    alignItems: "center",
    paddingVertical: 6,
    paddingHorizontal: spacing.sm,
    borderRadius: radius.sm,
  },
  floatingScroll: { flexGrow: 0 },
  floatingScrollContent: { padding: spacing.md, gap: spacing.md },
  chartGrid: { flexDirection: "row", flexWrap: "wrap", gap: 6 },
  chartCell: {
    paddingHorizontal: 8,
    paddingVertical: 8,
    borderRadius: radius.sm,
    borderWidth: 1,
    minWidth: 78,
    flexGrow: 1,
    alignItems: "center",
  },
  floatingFooter: {
    flexDirection: "row",
    alignItems: "center",
    gap: spacing.sm,
    paddingHorizontal: spacing.md,
    paddingVertical: spacing.sm + 2,
    borderTopWidth: 1,
  },
  summary: { padding: spacing.lg, borderRadius: radius.md, gap: 2 },
});
