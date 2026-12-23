import { Ionicons } from "@react-native-vector-icons/ionicons";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import dayjs from "dayjs";
import { useState } from "react";
import { View } from "react-native";

import { api } from "@/src/api";
import { DateField, TimeField } from "@/src/components/calendar";
import { Button, ChipRow, Field, Sheet, T } from "@/src/components/ui";
import { useToast } from "@/src/toast";
import { radius, spacing, useTheme } from "@/src/theme";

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
      title="Regularize attendance"
      testID="regularize-sheet"
      footer={<Button testID="regularize-submit-button" title="Submit request" icon="send" disabled={!valid} loading={m.isPending} onPress={() => m.mutate()} />}
    >
      {(recordedCheckInLabel || assignedShiftLabel || scheduledShiftEnd) && (
        <View
          testID="regularize-context-banner"
          style={{
            backgroundColor: colors.surfaceSecondary,
            borderWidth: 1,
            borderColor: colors.border,
            borderRadius: radius.md,
            padding: spacing.md,
            gap: 4,
          }}
        >
          <View style={{ flexDirection: "row", alignItems: "center", gap: 6 }}>
            <Ionicons name="time-outline" size={16} color={colors.brandPrimary} />
            <T variant="bodyMedium" color="onSurface">Recorded Shift Context</T>
          </View>
          {!!recordedCheckInLabel && (
            <T variant="caption" color="muted" testID="regularize-original-checkin">
              Original check-in: {recordedCheckInLabel}
            </T>
          )}
          {!!assignedShiftLabel && (
            <T variant="caption" color="muted" testID="regularize-assigned-shift">
              Assigned shift: {assignedShiftLabel}
            </T>
          )}
          {kind === "missed_check_out" && !!scheduledShiftEnd && (
            <T variant="caption" color="muted" testID="regularize-scheduled-end-ref">
              Scheduled shift end (reference only): {scheduledShiftEnd}
            </T>
          )}
        </View>
      )}
      <ChipRow
        testID="regularize-kind"
        value={kind}
        onChange={handleKindChange}
        options={[
          { key: "missed_check_in", label: "Missed check-in", icon: "log-in-outline" },
          { key: "missed_check_out", label: "Missed check-out", icon: "log-out-outline" },
          { key: "incorrect_attendance", label: "Incorrect attendance", icon: "alert-circle-outline" },
          { key: "incorrect_working_hours", label: "Incorrect hours", icon: "time-outline" },
          { key: "gps_failure", label: "GPS failure", icon: "location-outline" },
          { key: "network_failure", label: "Network failure", icon: "cloud-offline-outline" },
          { key: "face_verification_failure", label: "Face verify failed", icon: "scan-outline" },
          { key: "official_external_duty", label: "External duty", icon: "briefcase-outline" },
        ]}
      />
      <DateField label="Date" value={date} onChange={setDate} testID="regularize-date" isDisabled={(d) => d > dayjs().format("YYYY-MM-DD")} />
      <View style={{ flexDirection: "row", gap: spacing.md }}>
        <TimeField label="Punch in" value={pin} onChange={setPin} testID="regularize-punch-in-input" />
        <TimeField label={kind === "missed_check_out" ? "Actual punch out *" : "Punch out"} value={pout} onChange={setPout} testID="regularize-punch-out-input" />
      </View>
      {!!validationHint && (
        <T variant="caption" color={isFutureCheckout || sameDayOrderInvalid || (pout && !poutValid) ? "error" : "warning"} testID="regularize-validation-hint">
          {validationHint}
        </T>
      )}
      <Field label="Reason" testID="regularize-reason-input" value={reason} onChangeText={setReason} placeholder="e.g. Forgot to punch out after a client call" multiline />
      {!!error && (
        <T variant="bodyMedium" color="error" testID="regularize-error">
          {error}
        </T>
      )}
    </Sheet>
  );
}
