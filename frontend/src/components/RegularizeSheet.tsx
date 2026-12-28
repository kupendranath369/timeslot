import { Ionicons } from "@react-native-vector-icons/ionicons";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import dayjs from "dayjs";
import { useState } from "react";
import { Text, View } from "react-native";

import { api } from "@/src/api";
import { DateField, TimeField } from "@/src/components/calendar";
import { Button, ChipRow, Field, Sheet, T } from "@/src/components/ui";
import { radius, serifFont, spacing, useTheme } from "@/src/theme";
import { useToast } from "@/src/toast";
import { formatTime12h } from "@/src/utils/short-leave";

export type RegKind =
  | "missed_check_in"
  | "missed_check_out"
  | "incorrect_attendance"
  | "incorrect_working_hours"
  | "gps_failure"
  | "network_failure"
  | "face_verification_failure"
  | "official_external_duty";

const VALID_HHMM = /^([01]\d|2[0-3]):[0-5]\d$/;

export function RegularizeSheet({
  visible,
  onClose,
  initialDate,
  initialIn,
  initialOut,
  initialKind,
  recordedCheckInLabel,
  assignedShiftLabel,
  scheduledShiftEnd,
  isOvernightShift,
}: {
  visible: boolean;
  onClose: () => void;
  initialDate?: string;
  initialIn?: string;
  initialOut?: string;
  initialKind?: RegKind;
  recordedCheckInLabel?: string;
  assignedShiftLabel?: string;
  scheduledShiftEnd?: string;
  isOvernightShift?: boolean;
}) {
  const { colors } = useTheme();
  const toast = useToast();
  const qc = useQueryClient();
  const resolvedInitKind: RegKind = initialKind ?? "missed_check_in";
  const [date, setDate] = useState(initialDate ?? dayjs().subtract(1, "day").format("YYYY-MM-DD"));
  const [kind, setKind] = useState<RegKind>(resolvedInitKind);
  const [pin, setPin] = useState(initialIn || "09:30");
  // Stage 5C.1F: For missed_check_out, NEVER prefill a fabricated or shift-end checkout time.
  const [pout, setPout] = useState(
    resolvedInitKind === "missed_check_out" ? (initialOut || "") : (initialOut || "18:30"),
  );
  const [reason, setReason] = useState("");
  const [error, setError] = useState("");

  const [prevVisible, setPrevVisible] = useState(visible);
  if (visible !== prevVisible) {
    setPrevVisible(visible);
    if (visible) {
      const nextKind: RegKind = initialKind ?? "missed_check_in";
      setDate(initialDate ?? dayjs().subtract(1, "day").format("YYYY-MM-DD"));
      setKind(nextKind);
      setPin(initialIn || "09:30");
      setPout(nextKind === "missed_check_out" ? (initialOut || "") : (initialOut || "18:30"));
      setError("");
      setReason("");
    }
  }

  const handleKindChange = (nextKind: RegKind) => {
    setKind(nextKind);
    setError("");
    if (nextKind === "missed_check_out" && !initialOut) {
      setPout("");
    } else if (nextKind !== "missed_check_out" && !pout) {
      setPout(initialOut || "18:30");
    }
  };

  const m = useMutation({
    mutationFn: () => api("/attendance/regularize", { body: { date, kind, punch_in: pin, punch_out: pout, reason } }),
    onSuccess: () => {
      toast("Regularization sent to your manager");
      qc.invalidateQueries({ queryKey: ["regs"] });
      qc.invalidateQueries({ queryKey: ["dashboard"] });
      onClose();
    },
    onError: (e: Error) => setError(e.message),
  });

  const pinValid = VALID_HHMM.test(pin);
  const poutValid = VALID_HHMM.test(pout);
  const isToday = date === dayjs().format("YYYY-MM-DD");
  const isFutureCheckout =
    poutValid && isToday && !isOvernightShift && pout > dayjs().format("HH:mm");
  const sameDayOrderInvalid =
    pinValid && poutValid && !isOvernightShift && pout <= pin;
  const validationHint =
    kind === "missed_check_out" && !pout
      ? "Enter your actual check-out time (HH:MM) before submitting."
      : pout && !poutValid
        ? "Enter a valid 24-hour check-out time (00:00–23:59)."
        : isFutureCheckout
          ? "Check-out time cannot be in the future."
          : sameDayOrderInvalid
            ? "Check-out time must be after check-in time for same-day shifts."
            : "";

  const valid =
    pinValid &&
    poutValid &&
    !isFutureCheckout &&
    !sameDayOrderInvalid &&
    reason.trim().length >= 3;

  return (
    <Sheet
      visible={visible}
      onClose={onClose}
      title="Regularise Attendance"
      testID="regularize-sheet"
      footer={
        <Button
          testID="regularize-submit-button"
          title="Submit Request"
          icon="send"
          disabled={!valid || m.isPending}
          loading={m.isPending}
          onPress={() => {
            if (!m.isPending) m.mutate();
          }}
        />
      }
    >
      {(recordedCheckInLabel || assignedShiftLabel || scheduledShiftEnd) && (
        <View
          testID="regularize-context-banner"
          style={{
            backgroundColor: "#DDF8F5",
            borderWidth: 1,
            borderColor: "#B8E4DC",
            borderRadius: 14,
            padding: spacing.md,
            gap: 4,
          }}
        >
          <View style={{ flexDirection: "row", alignItems: "center", gap: 6 }}>
            <Ionicons name="time-outline" size={16} color="#0F766E" />
            <Text style={{ fontFamily: serifFont, fontSize: 15, fontWeight: "700", color: colors.onSurface }}>
              Existing Punch &amp; Shift Context
            </Text>
          </View>
          {!!recordedCheckInLabel && (
            <Text style={{ fontFamily: serifFont, fontSize: 13, color: colors.muted }} testID="regularize-original-checkin">
              Original check-in: {recordedCheckInLabel}
            </Text>
          )}
          {!!assignedShiftLabel && (
            <Text style={{ fontFamily: serifFont, fontSize: 13, color: colors.muted }} testID="regularize-assigned-shift">
              Assigned shift: {assignedShiftLabel}
            </Text>
          )}
          {kind === "missed_check_out" && !!scheduledShiftEnd && (
            <Text style={{ fontFamily: serifFont, fontSize: 13, color: colors.muted }} testID="regularize-scheduled-end-ref">
              Scheduled shift end (reference only): {scheduledShiftEnd}
            </Text>
          )}
        </View>
      )}
      <ChipRow
        testID="regularize-kind"
        value={kind}
        onChange={handleKindChange}
        options={[
          { key: "missed_check_in", label: "Missed Punch In", icon: "log-in-outline" },
          { key: "missed_check_out", label: "Missed Punch Out", icon: "log-out-outline" },
          { key: "incorrect_attendance", label: "Attendance Correction", icon: "alert-circle-outline" },
          { key: "incorrect_working_hours", label: "Incorrect Hours", icon: "time-outline" },
          { key: "gps_failure", label: "GPS Failure", icon: "location-outline" },
          { key: "network_failure", label: "Network Failure", icon: "cloud-offline-outline" },
          { key: "face_verification_failure", label: "Face Verification", icon: "scan-outline" },
          { key: "official_external_duty", label: "Official Duty", icon: "briefcase-outline" },
        ]}
      />
      <DateField label="Attendance Date" value={date} onChange={setDate} testID="regularize-date" isDisabled={(d) => d > dayjs().format("YYYY-MM-DD")} />
      <View style={{ flexDirection: "row", gap: spacing.md }}>
        <TimeField label="Requested Punch In" value={pin} onChange={setPin} testID="regularize-punch-in-input" />
        <TimeField label={kind === "missed_check_out" ? "Actual Punch Out *" : "Requested Punch Out"} value={pout} onChange={setPout} testID="regularize-punch-out-input" />
      </View>
      {pinValid && poutValid && !validationHint && (
        <View
          style={{
            flexDirection: "row",
            alignItems: "center",
            justifyContent: "space-between",
            backgroundColor: "#F8FAFC",
            borderWidth: 1,
            borderColor: colors.border,
            borderRadius: radius.md,
            paddingHorizontal: spacing.md,
            paddingVertical: 8,
          }}
        >
          <Text style={{ fontFamily: serifFont, fontSize: 13, color: colors.muted }}>Requested Timings</Text>
          <Text style={{ fontFamily: serifFont, fontSize: 14, fontWeight: "700", color: colors.brandPrimary }}>
            {formatTime12h(pin)} – {formatTime12h(pout)}
          </Text>
        </View>
      )}
      {!!validationHint && (
        <T variant="caption" color={isFutureCheckout || sameDayOrderInvalid || (pout && !poutValid) ? "error" : "warning"} testID="regularize-validation-hint">
          {validationHint}
        </T>
      )}
      <Field label="Reason" testID="regularize-reason-input" value={reason} onChangeText={setReason} placeholder="e.g. Forgot to punch out after department meeting" multiline />
      {!!error && (
        <T variant="bodyMedium" color="error" testID="regularize-error">
          {error}
        </T>
      )}
    </Sheet>
  );
}
