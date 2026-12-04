import { useMutation, useQueryClient } from "@tanstack/react-query";
import dayjs from "dayjs";
import { useEffect, useState } from "react";
import { View } from "react-native";

import { api } from "@/src/api";
import { DateField, TimeField } from "@/src/components/calendar";
import { Button, ChipRow, Field, Sheet, T } from "@/src/components/ui";
import { useToast } from "@/src/toast";
import { spacing } from "@/src/theme";

export function RegularizeSheet({ visible, onClose, initialDate }: { visible: boolean; onClose: () => void; initialDate?: string }) {
  const toast = useToast();
  const qc = useQueryClient();
  const [date, setDate] = useState(initialDate ?? dayjs().subtract(1, "day").format("YYYY-MM-DD"));
  const [kind, setKind] = useState<"missed_punch" | "time_correction">("missed_punch");
  const [pin, setPin] = useState("09:30");
  const [pout, setPout] = useState("18:30");
  const [reason, setReason] = useState("");
  const [error, setError] = useState("");

  useEffect(() => {
    if (visible) {
      setDate(initialDate ?? dayjs().subtract(1, "day").format("YYYY-MM-DD"));
      setError("");
      setReason("");
    }
  }, [visible, initialDate]);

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

  const valid = /^\d{2}:\d{2}$/.test(pin) && /^\d{2}:\d{2}$/.test(pout) && reason.trim().length >= 3;

  return (
    <Sheet
      visible={visible}
      onClose={onClose}
      title="Regularize attendance"
      testID="regularize-sheet"
      footer={<Button testID="regularize-submit-button" title="Submit request" icon="send" disabled={!valid} loading={m.isPending} onPress={() => m.mutate()} />}
    >
      <ChipRow
        testID="regularize-kind"
        value={kind}
        onChange={setKind}
        options={[
          { key: "missed_punch", label: "Missed punch", icon: "finger-print-outline" },
          { key: "time_correction", label: "Time correction", icon: "time-outline" },
        ]}
      />
      <DateField label="Date" value={date} onChange={setDate} testID="regularize-date" isDisabled={(d) => d > dayjs().format("YYYY-MM-DD")} />
      <View style={{ flexDirection: "row", gap: spacing.md }}>
        <TimeField label="Punch in" value={pin} onChange={setPin} testID="regularize-punch-in-input" />
        <TimeField label="Punch out" value={pout} onChange={setPout} testID="regularize-punch-out-input" />
      </View>
      <Field label="Reason" testID="regularize-reason-input" value={reason} onChangeText={setReason} placeholder="e.g. Forgot to punch out after a client call" multiline />
      {!!error && (
        <T variant="bodyMedium" color="error" testID="regularize-error">
          {error}
        </T>
      )}
    </Sheet>
  );
}
