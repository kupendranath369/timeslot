import { Ionicons } from "@react-native-vector-icons/ionicons";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import dayjs from "dayjs";
import * as ImagePicker from "expo-image-picker";
import { useState } from "react";
import { Modal, Platform, Pressable, ScrollView, StyleSheet, View } from "react-native";
import { useSafeAreaInsets } from "react-native-safe-area-context";

import { API_BASE, api, authHeaders } from "@/src/api";
import { useAuth } from "@/src/auth";
import { DateField } from "@/src/components/calendar";
import { Button, ChipRow, Field, Segmented, Sheet, T } from "@/src/components/ui";
import { useDashboard } from "@/src/hooks";
import { font, radius, serifFont, spacing, useTheme } from "@/src/theme";
import { useToast } from "@/src/toast";
import {
  composeTime24h,
  formatTime12h,
  minutesToTime24,
  parseTimeToMinutes,
  splitTime12h,
  validateShortLeaveRange,
} from "@/src/utils/short-leave";
import { uploadForm } from "@/src/utils/upload";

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
const DURATION_ONLY_TYPES = new Set<string>(["half_day", "short_leave"]);
const UNLIMITED_LEAVE_TYPES = new Set<string>(["lwp", "on_duty", "academic"]);
const HOURS_12 = [1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12];
const MINUTES_STEP = [0, 15, 30, 45];

function nextWorkday() {
  let d = dayjs().add(1, "day");
  while (d.day() === 0 || d.day() === 6) d = d.add(1, "day");
  return d.format("YYYY-MM-DD");
}

function addMinutes(hhmm: string, delta: number): string {
  const mins = parseTimeToMinutes(hhmm);
  if (mins === null) return "11:00";
  return minutesToTime24(mins + delta);
}

export function ApplyLeaveSheet({
  visible,
  onClose,
  balance,
  initialMode = "full_day",
}: {
  visible: boolean;
  onClose: () => void;
  balance: Record<string, number>;
  initialMode?: DurationMode;
}) {
  const { colors } = useTheme();
  const insets = useSafeAreaInsets();
  const toast = useToast();
  const qc = useQueryClient();
  const { user } = useAuth();
  const dash = useDashboard();

  const shiftStart: string | null = dash.data?.settings?.shift_start ?? null;
  const shiftEnd: string | null = dash.data?.settings?.shift_end ?? null;
  const orgPolicy = dash.data?.organisation?.attendance_policy ?? {};
  const minShortMin = typeof orgPolicy.short_leave_min_minutes === "number" ? orgPolicy.short_leave_min_minutes : 30;
  const maxShortMin = typeof orgPolicy.short_leave_max_minutes === "number" ? orgPolicy.short_leave_max_minutes : 240;

  const [type, setType] = useState<LeaveType>("casual");
  const [mode, setMode] = useState<DurationMode>(initialMode);
  const [from, setFrom] = useState(nextWorkday());
  const [to, setTo] = useState(nextWorkday());
  const [startTime, setStartTime] = useState("10:00");
  const [endTime, setEndTime] = useState("11:00");

  // Compact Short Leave Timings modal state (draft values committed on "Confirm Time")
  const [timingModalOpen, setTimingModalOpen] = useState(false);
  const [draftStart, setDraftStart] = useState("10:00");
  const [draftEnd, setDraftEnd] = useState("11:00");
  const [activeField, setActiveField] = useState<"start" | "end">("start");

  const [reason, setReason] = useState("");
  const [attachment, setAttachment] = useState<ImagePicker.ImagePickerAsset | null>(null);
  const [error, setError] = useState("");

  const [prevVisible, setPrevVisible] = useState(visible);
  if (visible !== prevVisible) {
    setPrevVisible(visible);
    if (visible) {
      setError("");
      setReason("");
      setAttachment(null);
      setType("casual");
      setMode(initialMode);
      setFrom(nextWorkday());
      setTo(nextWorkday());
      setStartTime("10:00");
      setEndTime("11:00");
      setDraftStart("10:00");
      setDraftEnd("11:00");
      setTimingModalOpen(false);
      setActiveField("start");
    }
  }

  const isSingleDay = mode !== "full_day";
  const effectiveTo = isSingleDay || to < from ? from : to;
  const half = mode === "half_day";
  const isShort = mode === "short_leave";

  const policyBounds = {
    minMinutes: minShortMin,
    maxMinutes: maxShortMin,
    shiftStart,
    shiftEnd,
  };

  const confirmedShort = validateShortLeaveRange(startTime, endTime, policyBounds);
  const draftShort = validateShortLeaveRange(draftStart, draftEnd, policyBounds);

  const openTimingModal = (target: "start" | "end") => {
    setDraftStart(startTime);
    setDraftEnd(endTime);
    setActiveField(target);
    setTimingModalOpen(true);
  };

  const handleConfirmTime = () => {
    if (!draftShort.valid) return;
    setStartTime(draftStart);
    setEndTime(draftEnd);
    setTimingModalOpen(false);
  };

  const activeDraftValue = activeField === "start" ? draftStart : draftEnd;
  const activeParts = splitTime12h(activeDraftValue);

  const updateActiveTime = (nextHour12: number, nextMinute: number, nextPeriod: "AM" | "PM") => {
    const next24 = composeTime24h(nextHour12, nextMinute, nextPeriod);
    if (activeField === "start") {
      setDraftStart(next24);
      const sMin = parseTimeToMinutes(next24);
      const eMin = parseTimeToMinutes(draftEnd);
      if (sMin !== null && (eMin === null || eMin <= sMin)) {
        setDraftEnd(addMinutes(next24, 60));
      }
    } else {
      setDraftEnd(next24);
    }
  };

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
      .filter((k) => !DURATION_ONLY_TYPES.has(k) && pol[k]?.enabled !== false)
      .filter((k) => UNLIMITED_LEAVE_TYPES.has(k) || k in (balance ?? {}) || ["casual", "sick", "earned"].includes(k))
      .map((k) => {
        const lbl = pol[k]?.label || DEFAULT_LEAVE_LABELS[k];
        return {
          value: k,
          label: UNLIMITED_LEAVE_TYPES.has(k) ? lbl : `${lbl} (${balance?.[k] ?? 0})`,
        };
      });
  })();

  const preview = useQuery({
    queryKey: ["leave-preview", from, effectiveTo, half],
    queryFn: () => api<{ days: number }>(`/leaves/preview?from_date=${from}&to_date=${effectiveTo}&half_day=${half}`),
    enabled: visible && !!user && !isShort,
  });

  const localFallbackDays = (() => {
    if (isShort) return confirmedShort.valid ? Math.round((confirmedShort.shortHours / 8) * 100) / 100 : 0;
    if (half) return dayjs(from).day() === 0 ? 0 : 0.5;
    let count = 0;
    let cur = dayjs(from);
    const end = dayjs(effectiveTo);
    let guard = 0;
    while ((cur.isBefore(end, "day") || cur.isSame(end, "day")) && guard < 366) {
      if (cur.day() !== 0) count += 1;
      cur = cur.add(1, "day");
      guard += 1;
    }
    return count;
  })();

  const days = isShort
    ? (confirmedShort.valid ? Math.round((confirmedShort.shortHours / 8) * 100) / 100 : 0)
    : (preview.data?.days ?? localFallbackDays);
  const available = balance?.[type] ?? 0;
  const over = !UNLIMITED_LEAVE_TYPES.has(type) && days > available;

  const pickAttachment = async () => {
    if (Platform.OS !== "web") {
      const p = await ImagePicker.requestMediaLibraryPermissionsAsync();
      if (!p.granted) {
        setError("Media permission is required to attach a supporting document.");
        return;
      }
    }
    const r = await ImagePicker.launchImageLibraryAsync({ mediaTypes: ["images"], quality: 0.7 });
    if (!r.canceled && r.assets[0]) {
      setAttachment(r.assets[0]);
      setError("");
    }
  };

  const m = useMutation({
    mutationFn: async () => {
      let attachment_url: string | null = null;
      if (attachment) {
        const nativeFile = (attachment as any).file as Blob | undefined;
        const upRes = await uploadForm(`${API_BASE}/upload`, {
          headers: authHeaders(),
          files: {
            file: {
              uri: attachment.uri,
              name: attachment.fileName ?? (nativeFile as any)?.name ?? "leave-doc.jpg",
              mimeType: attachment.mimeType ?? nativeFile?.type ?? "image/jpeg",
              file: nativeFile ?? null,
            },
          },
        });
        const upBody = await upRes.json().catch(() => ({}));
        if (!upRes.ok) throw new Error(upBody?.detail ?? "Supporting document upload failed");
        attachment_url = upBody.path ?? null;
      }
      return api("/workflow/leaves", {
        body: {
          leave_type: type,
          from_date: from,
          to_date: effectiveTo,
          half_day: half,
          short_leave: isShort,
          ...(isShort ? { start_time: startTime, end_time: endTime } : {}),
          ...(attachment_url ? { attachment_url } : {}),
          reason: reason.trim(),
        },
      });
    },
    onSuccess: () => {
      toast(
        isShort
          ? `Short leave (${formatTime12h(startTime)} – ${formatTime12h(endTime)}) submitted`
          : "Leave request submitted into approval workflow",
      );
      qc.invalidateQueries({ queryKey: ["leaves"] });
      qc.invalidateQueries({ queryKey: ["workflow-pending-leaves"] });
      qc.invalidateQueries({ queryKey: ["wf-leaves-pending"] });
      qc.invalidateQueries({ queryKey: ["approvals"] });
      qc.invalidateQueries({ queryKey: ["dashboard"] });
      qc.invalidateQueries({ queryKey: ["hod-dash"] });
      qc.invalidateQueries({ queryKey: ["hr-dash"] });
      qc.invalidateQueries({ queryKey: ["principal-dash"] });
      qc.invalidateQueries({ queryKey: ["notifications"] });
      qc.invalidateQueries({ queryKey: ["comp-off-my-summary"] });
      onClose();
    },
    onError: (e: Error) => {
      const raw = e?.message || "Could not submit leave request. Please try again.";
      const msg = raw.replace(/\bcomp_off\b/gi, "Comp-Off");
      setError(msg);
    },
  });

  const handleSubmit = () => {
    if (m.isPending) return;
    if (isShort && !confirmedShort.valid) {
      const msg = confirmedShort.error || "Please select a valid short leave time range.";
      setError(msg);
      toast(msg, "error");
      return;
    }
    if (!days || days <= 0) {
      const msg = "Selected dates fall on a weekly off or holiday. Please choose a working day.";
      setError(msg);
      toast(msg, "error");
      return;
    }
    if (over) {
      const msg = `Insufficient ${DEFAULT_LEAVE_LABELS[type] ?? type} balance. Available: ${available} day(s).`;
      setError(msg);
      toast(msg, "error");
      return;
    }
    if (reason.trim().length < 3) {
      const msg = "Please enter a reason (at least 3 characters) before submitting.";
      setError(msg);
      toast(msg, "error");
      return;
    }
    setError("");
    m.mutate();
  };

  const submitLabel = isShort
    ? confirmedShort.valid
      ? `Apply Short Leave (${confirmedShort.buttonDurationLabel})`
      : "Apply Short Leave"
    : days
      ? `Submit Request (${days} day${days === 1 ? "" : "s"})`
      : "Submit Request";

  const formattedSelectedDate = dayjs(from).isValid() ? dayjs(from).format("ddd, DD MMM YYYY") : from;

  return (
    <Sheet
      visible={visible}
      onClose={onClose}
      title={isShort ? "Short Leave" : "Apply Leave"}
      testID="apply-leave-sheet"
      footer={
        <View style={{ gap: spacing.xs }}>
          {!!error && (
            <View
              testID="apply-leave-footer-error"
              style={{
                backgroundColor: "#FEF2F2",
                borderColor: "#FECACA",
                borderWidth: 1,
                borderRadius: 10,
                paddingHorizontal: spacing.sm + 2,
                paddingVertical: 8,
                flexDirection: "row",
                alignItems: "center",
                gap: 6,
              }}
            >
              <Ionicons name="alert-circle-outline" size={16} color="#DC2626" />
              <T variant="caption" color="error" style={{ flex: 1 }}>
                {error}
              </T>
            </View>
          )}
          <Button
            testID="apply-leave-submit-button"
            title={submitLabel}
            icon="paper-plane"
            disabled={m.isPending}
            loading={m.isPending}
            onPress={handleSubmit}
          />
        </View>
      }
    >
      <ChipRow
        testID="leave-type"
        value={type}
        onChange={setType}
        options={leaveOptions.map((o) => ({ key: o.value, label: o.label }))}
      />

      {/* Compact Available Balance & Calculated Duration Summary (Light Aqua) */}
      <View
        testID="leave-balance-summary-pill"
        style={{
          flexDirection: "row",
          alignItems: "center",
          justifyContent: "space-between",
          backgroundColor: "#DDF8F5",
          borderColor: "#B8E4DC",
          borderWidth: 1,
          borderRadius: 14,
          paddingHorizontal: spacing.md,
          paddingVertical: 10,
        }}
      >
        <View style={{ gap: 2 }}>
          <T variant="caption" color="muted" style={{ fontFamily: serifFont }}>
            Available Balance
          </T>
          <T variant="h3" style={{ fontFamily: serifFont, color: "#0F172A" }}>
            {UNLIMITED_LEAVE_TYPES.has(type) ? "Policy-based" : `${available} day${available === 1 ? "" : "s"}`}
          </T>
        </View>
        <View style={{ alignItems: "flex-end", gap: 2 }}>
          <T variant="caption" color="muted" style={{ fontFamily: serifFont }}>
            {isShort ? "Calculated Duration" : "Calculated Days"}
          </T>
          <T variant="h3" style={{ fontFamily: serifFont, color: over ? colors.error : "#2563EB" }}>
            {isShort
              ? confirmedShort.valid
                ? confirmedShort.durationLabel
                : "—"
              : `${days} day${days === 1 ? "" : "s"}`}
          </T>
        </View>
      </View>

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

      <DateField
        label={isSingleDay ? "Date" : "From"}
        value={from}
        onChange={(nextFrom) => {
          setFrom(nextFrom);
          if (to < nextFrom) setTo(nextFrom);
          setError("");
        }}
        testID="leave-from-date"
      />
      {!isSingleDay && (
        <DateField
          label="To"
          value={effectiveTo}
          onChange={(nextTo) => {
            setTo(nextTo);
            setError("");
          }}
          testID="leave-to-date"
          isDisabled={(d) => d < from}
        />
      )}
      {!isShort && preview.isError && (
        <View style={{ flexDirection: "row", alignItems: "center", justifyContent: "space-between", gap: spacing.sm }}>
          <T variant="caption" color="error" style={{ flex: 1 }}>
            Could not calculate working days. Please retry.
          </T>
          <Button small variant="secondary" title="Retry" onPress={() => preview.refetch()} />
        </View>
      )}
      {!isShort && !preview.isLoading && !preview.isError && days === 0 && (
        <T variant="caption" color="error" testID="leave-zero-days-hint">
          Selected dates fall on a weekly off or holiday. Please choose a working day.
        </T>
      )}

      {isShort && (
        <View style={{ gap: spacing.sm }}>
          <View style={styles.timeTriggerRow}>
            <Pressable
              testID="short-leave-start-time"
              accessibilityRole="button"
              accessibilityLabel={`From Time ${formatTime12h(startTime)}`}
              onPress={() => openTimingModal("start")}
              style={({ pressed }) => [
                styles.timeTriggerCard,
                {
                  backgroundColor: "#FFFFFF",
                  borderColor: pressed ? "#2563EB" : colors.border,
                },
              ]}
            >
              <T variant="caption" color="muted" style={styles.fieldEyebrow}>
                FROM TIME
              </T>
              <View style={styles.timeValueRow}>
                <Ionicons name="time-outline" size={18} color="#2563EB" />
                <T variant="h3" style={{ color: "#0F172A", fontFamily: font.semibold }}>
                  {formatTime12h(startTime)}
                </T>
              </View>
            </Pressable>

            <Pressable
              testID="short-leave-end-time"
              accessibilityRole="button"
              accessibilityLabel={`To Time ${formatTime12h(endTime)}`}
              onPress={() => openTimingModal("end")}
              style={({ pressed }) => [
                styles.timeTriggerCard,
                {
                  backgroundColor: "#FFFFFF",
                  borderColor: pressed ? "#2563EB" : colors.border,
                },
              ]}
            >
              <T variant="caption" color="muted" style={styles.fieldEyebrow}>
                TO TIME
              </T>
              <View style={styles.timeValueRow}>
                <Ionicons name="time-outline" size={18} color="#2563EB" />
                <T variant="h3" style={{ color: "#0F172A", fontFamily: font.semibold }}>
                  {formatTime12h(endTime)}
                </T>
              </View>
            </Pressable>
          </View>

          {!confirmedShort.valid && !!confirmedShort.error && (
            <T variant="caption" color="error" testID="short-leave-time-error">
              {confirmedShort.error}
            </T>
          )}

          {/* Compact Short Leave Timings Modal */}
          <Modal
            visible={timingModalOpen}
            transparent
            animationType="fade"
            onRequestClose={() => setTimingModalOpen(false)}
          >
            <View style={[styles.modalBackdrop, { paddingBottom: Math.max(spacing.md, insets.bottom) }]}>
              <Pressable style={StyleSheet.absoluteFill} onPress={() => setTimingModalOpen(false)} />
              <View
                style={[styles.modalCard, { backgroundColor: "#FFFFFF", borderColor: colors.border }]}
                testID="short-leave-timings-modal"
              >
                {/* Header */}
                <View style={[styles.modalHeader, { borderBottomColor: colors.divider }]}>
                  <T variant="h3" style={{ color: "#0F172A", fontFamily: font.semibold }}>
                    Short Leave Timings
                  </T>
                  <Pressable
                    onPress={() => setTimingModalOpen(false)}
                    hitSlop={10}
                    accessibilityRole="button"
                    accessibilityLabel="Close Short Leave Timings"
                    style={styles.closeBtn}
                  >
                    <Ionicons name="close" size={20} color="#64748B" />
                  </Pressable>
                </View>

                <View style={styles.modalBody}>
                  {/* Selected Date Row */}
                  <View style={styles.datePill}>
                    <Ionicons name="calendar-outline" size={16} color="#2563EB" />
                    <T variant="bodyMedium" style={{ color: "#0F172A", fontFamily: font.medium }}>
                      {formattedSelectedDate}
                    </T>
                  </View>

                  {/* Two Side-by-Side Time Fields */}
                  <View style={styles.timeTriggerRow}>
                    <Pressable
                      testID="modal-from-time-field"
                      accessibilityRole="button"
                      accessibilityState={{ selected: activeField === "start" }}
                      onPress={() => setActiveField("start")}
                      style={[
                        styles.modalTimeField,
                        {
                          borderColor: activeField === "start" ? "#2563EB" : "#E2E8F0",
                          backgroundColor: activeField === "start" ? "#EFF6FF" : "#F8FAFC",
                        },
                      ]}
                    >
                      <T variant="caption" style={[styles.fieldEyebrow, { color: activeField === "start" ? "#2563EB" : "#64748B" }]}>
                        FROM TIME
                      </T>
                      <View style={styles.timeValueRow}>
                        <Ionicons name="time-outline" size={17} color="#2563EB" />
                        <T variant="bodyMedium" style={{ color: "#0F172A", fontFamily: font.semibold }}>
                          {formatTime12h(draftStart)}
                        </T>
                      </View>
                    </Pressable>

                    <Pressable
                      testID="modal-to-time-field"
                      accessibilityRole="button"
                      accessibilityState={{ selected: activeField === "end" }}
                      onPress={() => setActiveField("end")}
                      style={[
                        styles.modalTimeField,
                        {
                          borderColor: activeField === "end" ? "#2563EB" : "#E2E8F0",
                          backgroundColor: activeField === "end" ? "#EFF6FF" : "#F8FAFC",
                        },
                      ]}
                    >
                      <T variant="caption" style={[styles.fieldEyebrow, { color: activeField === "end" ? "#2563EB" : "#64748B" }]}>
                        TO TIME
                      </T>
                      <View style={styles.timeValueRow}>
                        <Ionicons name="time-outline" size={17} color="#2563EB" />
                        <T variant="bodyMedium" style={{ color: "#0F172A", fontFamily: font.semibold }}>
                          {formatTime12h(draftEnd)}
                        </T>
                      </View>
                    </Pressable>
                  </View>

                  {/* Compact Wheel-Style Time Selector */}
                  <View style={styles.wheelBox} testID="short-leave-wheel-picker">
                    {/* Hour column */}
                    <View style={styles.wheelCol}>
                      <T variant="caption" style={styles.wheelColLabel}>
                        HR
                      </T>
                      <ScrollView style={styles.wheelScroll} showsVerticalScrollIndicator={false} nestedScrollEnabled>
                        {HOURS_12.map((h) => {
                          const selected = activeParts.hour12 === h;
                          return (
                            <Pressable
                              key={`hr-${h}`}
                              testID={`wheel-hour-${h}`}
                              onPress={() => updateActiveTime(h, activeParts.minute, activeParts.period)}
                              style={[
                                styles.wheelItem,
                                selected && styles.wheelItemSelected,
                              ]}
                            >
                              <T
                                variant="bodyMedium"
                                style={{
                                  color: selected ? "#FFFFFF" : "#0F172A",
                                  fontFamily: selected ? font.semibold : font.regular,
                                }}
                              >
                                {String(h).padStart(2, "0")}
                              </T>
                            </Pressable>
                          );
                        })}
                      </ScrollView>
                    </View>

                    <T variant="h3" style={{ color: "#64748B", marginTop: 18 }}>:</T>

                    {/* Minute column */}
                    <View style={styles.wheelCol}>
                      <T variant="caption" style={styles.wheelColLabel}>
                        MIN
                      </T>
                      <View style={styles.wheelMinuteList}>
                        {MINUTES_STEP.map((min) => {
                          const selected = activeParts.minute === min;
                          return (
                            <Pressable
                              key={`min-${min}`}
                              testID={`wheel-min-${min}`}
                              onPress={() => updateActiveTime(activeParts.hour12, min, activeParts.period)}
                              style={[
                                styles.wheelItem,
                                selected && styles.wheelItemSelected,
                              ]}
                            >
                              <T
                                variant="bodyMedium"
                                style={{
                                  color: selected ? "#FFFFFF" : "#0F172A",
                                  fontFamily: selected ? font.semibold : font.regular,
                                }}
                              >
                                {String(min).padStart(2, "0")}
                              </T>
                            </Pressable>
                          );
                        })}
                      </View>
                    </View>

                    {/* AM / PM column */}
                    <View style={styles.wheelCol}>
                      <T variant="caption" style={styles.wheelColLabel}>
                        AM / PM
                      </T>
                      <View style={styles.wheelPeriodList}>
                        {(["AM", "PM"] as const).map((p) => {
                          const selected = activeParts.period === p;
                          return (
                            <Pressable
                              key={p}
                              testID={`wheel-period-${p}`}
                              onPress={() => updateActiveTime(activeParts.hour12, activeParts.minute, p)}
                              style={[
                                styles.wheelItem,
                                styles.wheelPeriodItem,
                                selected && styles.wheelItemSelected,
                              ]}
                            >
                              <T
                                variant="bodyMedium"
                                style={{
                                  color: selected ? "#FFFFFF" : "#0F172A",
                                  fontFamily: selected ? font.semibold : font.regular,
                                }}
                              >
                                {p}
                              </T>
                            </Pressable>
                          );
                        })}
                      </View>
                    </View>
                  </View>

                  {/* Total Duration Card */}
                  <View
                    style={[
                      styles.durationSummary,
                      {
                        backgroundColor: draftShort.valid ? "#F8FAFC" : "#FEF2F2",
                        borderColor: draftShort.valid ? "#E2E8F0" : "#FECACA",
                      },
                    ]}
                    testID="modal-total-duration"
                  >
                    <T variant="caption" style={{ color: "#64748B", fontFamily: font.medium }}>
                      Total Duration
                    </T>
                    <T
                      variant="h3"
                      style={{
                        color: draftShort.valid ? "#0F172A" : "#EF4444",
                        fontFamily: font.semibold,
                      }}
                    >
                      {draftShort.durationLabel}
                    </T>
                  </View>

                  {!draftShort.valid && !!draftShort.error && (
                    <T variant="caption" style={{ color: "#EF4444" }} testID="modal-time-error">
                      {draftShort.error}
                    </T>
                  )}
                </View>

                {/* Bottom Actions */}
                <View style={[styles.modalFooter, { borderTopColor: colors.divider }]}>
                  <View style={{ flex: 1 }}>
                    <Button
                      small
                      variant="secondary"
                      title="Cancel"
                      onPress={() => setTimingModalOpen(false)}
                      testID="short-leave-cancel-time"
                    />
                  </View>
                  <View style={{ flex: 1 }}>
                    <Button
                      small
                      title="Confirm Time"
                      disabled={!draftShort.valid}
                      onPress={handleConfirmTime}
                      testID="short-leave-confirm-time"
                    />
                  </View>
                </View>
              </View>
            </View>
          </Modal>
        </View>
      )}

      <View
        style={[styles.summary, { backgroundColor: over || (isShort && !confirmedShort.valid) ? colors.errorSoft : colors.brandTertiary }]}
        testID="leave-day-count"
      >
        <T variant="h2" color={over || (isShort && !confirmedShort.valid) ? "error" : "onBrandTertiary"}>
          {isShort
            ? confirmedShort.valid
              ? `${confirmedShort.durationLabel} (${formatTime12h(startTime)} – ${formatTime12h(endTime)})`
              : "Select valid timing"
            : `${days} day${days === 1 ? "" : "s"}`}
        </T>
        <T variant="caption" color={over || (isShort && !confirmedShort.valid) ? "error" : "onBrandTertiary"}>
          {over
            ? `Exceeds balance · only ${available} ${type} day(s) available`
            : isShort
              ? `Deducts ${days}d · Available: ${available}d → Remaining: ${Math.max(0, Math.round((available - days) * 100) / 100)}d`
              : `Available: ${available}d → Remaining after request: ${Math.max(0, available - days)}d (weekends & holidays excluded)`}
        </T>
      </View>

      <Field label="Reason" testID="leave-reason-input" value={reason} onChangeText={(v) => { setReason(v); setError(""); }} placeholder="Briefly tell your manager why (min 3 characters)" multiline />
      {reason.length > 0 && reason.trim().length < 3 && (
        <T variant="caption" color="warning" testID="leave-reason-hint">
          Please enter at least 3 characters for the reason.
        </T>
      )}

      {/* Optional Supporting Document Upload (CSP-safe via shared uploadForm) */}
      <View style={{ flexDirection: "row", alignItems: "center", justifyContent: "space-between", gap: spacing.sm }}>
        <Pressable
          testID="leave-attach-doc-button"
          onPress={pickAttachment}
          style={({ pressed }) => ({
            flex: 1,
            flexDirection: "row",
            alignItems: "center",
            gap: 8,
            paddingHorizontal: spacing.md,
            paddingVertical: 10,
            borderRadius: 12,
            borderWidth: 1,
            borderColor: colors.border,
            backgroundColor: "#F8FAFC",
            opacity: pressed ? 0.8 : 1,
          })}
        >
          <Ionicons name="attach-outline" size={18} color={colors.brandPrimary} />
          <T variant="caption" color="onSurface" numberOfLines={1} style={{ flex: 1 }}>
            {attachment ? (attachment.fileName ?? "Supporting document attached") : "Attach supporting document (optional)"}
          </T>
        </Pressable>
        {attachment && (
          <Pressable onPress={() => setAttachment(null)} hitSlop={8} accessibilityLabel="Remove attachment">
            <Ionicons name="close-circle" size={20} color={colors.muted} />
          </Pressable>
        )}
      </View>

      {!!error && (
        <T variant="bodyMedium" color="error" testID="apply-leave-error">
          {error}
        </T>
      )}
    </Sheet>
  );
}

const styles = StyleSheet.create({
  timeTriggerRow: { flexDirection: "row", alignItems: "stretch", gap: spacing.sm },
  timeTriggerCard: {
    flex: 1,
    paddingHorizontal: spacing.md,
    paddingVertical: spacing.sm + 4,
    borderRadius: radius.md,
    borderWidth: 1,
    gap: 4,
    minHeight: 62,
    justifyContent: "center",
  },
  fieldEyebrow: { fontSize: 10, fontWeight: "700", letterSpacing: 0.6 },
  timeValueRow: { flexDirection: "row", alignItems: "center", gap: 6 },
  modalBackdrop: {
    flex: 1,
    backgroundColor: "rgba(15,23,42,0.48)",
    justifyContent: "center",
    alignItems: "center",
    padding: spacing.md,
  },
  modalCard: {
    width: "100%",
    maxWidth: 380,
    borderRadius: 20,
    borderWidth: 1,
    overflow: "hidden",
    shadowColor: "#0F172A",
    shadowOffset: { width: 0, height: 12 },
    shadowOpacity: 0.18,
    shadowRadius: 24,
    elevation: 12,
  },
  modalHeader: {
    flexDirection: "row",
    alignItems: "center",
    justifyContent: "space-between",
    paddingHorizontal: spacing.lg,
    paddingVertical: spacing.md,
    borderBottomWidth: 1,
  },
  closeBtn: { padding: 4 },
  modalBody: { padding: spacing.lg, gap: spacing.md },
  datePill: {
    flexDirection: "row",
    alignItems: "center",
    gap: 8,
    backgroundColor: "#F8FAFC",
    borderColor: "#E2E8F0",
    borderWidth: 1,
    borderRadius: radius.md,
    paddingHorizontal: spacing.md,
    paddingVertical: spacing.sm + 2,
  },
  modalTimeField: {
    flex: 1,
    borderRadius: radius.md,
    borderWidth: 1.5,
    paddingHorizontal: spacing.sm + 4,
    paddingVertical: spacing.sm + 2,
    gap: 4,
    minHeight: 60,
    justifyContent: "center",
  },
  wheelBox: {
    flexDirection: "row",
    alignItems: "flex-start",
    justifyContent: "space-between",
    gap: spacing.xs,
    backgroundColor: "#F8FAFC",
    borderColor: "#E2E8F0",
    borderWidth: 1,
    borderRadius: radius.md,
    padding: spacing.sm + 2,
  },
  wheelCol: { flex: 1, alignItems: "center", gap: 4 },
  wheelColLabel: { fontSize: 10, fontWeight: "700", color: "#64748B", letterSpacing: 0.5 },
  wheelScroll: { maxHeight: 144, width: "100%" },
  wheelMinuteList: { width: "100%", gap: 4 },
  wheelPeriodList: { width: "100%", gap: 6, paddingTop: 18 },
  wheelItem: {
    height: 34,
    borderRadius: radius.sm,
    alignItems: "center",
    justifyContent: "center",
    marginVertical: 1,
  },
  wheelPeriodItem: { height: 42 },
  wheelItemSelected: { backgroundColor: "#2563EB" },
  durationSummary: {
    flexDirection: "row",
    alignItems: "center",
    justifyContent: "space-between",
    paddingHorizontal: spacing.md,
    paddingVertical: spacing.sm + 4,
    borderRadius: radius.md,
    borderWidth: 1,
  },
  modalFooter: {
    flexDirection: "row",
    alignItems: "center",
    gap: spacing.sm,
    paddingHorizontal: spacing.lg,
    paddingVertical: spacing.md,
    borderTopWidth: 1,
  },
  summary: { padding: spacing.lg, borderRadius: radius.md, gap: 2 },
});
