import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import dayjs from "dayjs";
import { useState } from "react";
import { StyleSheet, Switch, View } from "react-native";

import { api } from "@/src/api";
import { useAuth } from "@/src/auth";
import { DateField } from "@/src/components/calendar";
import { Button, ChipRow, Field, Sheet, T } from "@/src/components/ui";
import { useToast } from "@/src/toast";
import { radius, spacing, useTheme } from "@/src/theme";

type LeaveType = "casual" | "sick" | "earned";

function nextWorkday() {
  let d = dayjs().add(1, "day");
  while (d.day() === 0 || d.day() === 6) d = d.add(1, "day");
  return d.format("YYYY-MM-DD");
}

export function ApplyLeaveSheet({ visible, onClose, balance }: { visible: boolean; onClose: () => void; balance: Record<LeaveType, number> }) {
  const { colors } = useTheme();
  const toast = useToast();
  const qc = useQueryClient();
  const { user } = useAuth();
  const [type, setType] = useState<LeaveType>("casual");
  const [from, setFrom] = useState(nextWorkday());
  const [to, setTo] = useState(nextWorkday());
  const [half, setHalf] = useState(false);
  const [reason, setReason] = useState("");
  const [error, setError] = useState("");

  const [prevVisible, setPrevVisible] = useState(visible);
  if (visible !== prevVisible) {
    setPrevVisible(visible);
    if (visible) {
      setError("");
      setReason("");
      setHalf(false);
      setFrom(nextWorkday());
      setTo(nextWorkday());
    }
  }

  const effectiveTo = half || to < from ? from : to;

  const preview = useQuery({
    queryKey: ["leave-preview", from, effectiveTo, half],
    queryFn: () => api<{ days: number }>(`/leaves/preview?from_date=${from}&to_date=${effectiveTo}&half_day=${half}`),
    enabled: visible && !!user,
  });
  const days = preview.data?.days ?? 0;
  const available = balance?.[type] ?? 0;
  const over = days > available;

  const m = useMutation({
    mutationFn: () => api("/workflow/leaves", { body: { leave_type: type, from_date: from, to_date: effectiveTo, half_day: half, reason } }),
    onSuccess: () => {
      toast("Leave request submitted into approval workflow");
      qc.invalidateQueries({ queryKey: ["leaves"] });
      qc.invalidateQueries({ queryKey: ["dashboard"] });
      qc.invalidateQueries({ queryKey: ["notifications"] });
      onClose();
    },
    onError: (e: Error) => setError(e.message),
  });

  return (
    <Sheet
      visible={visible}
      onClose={onClose}
      title="Apply leave"
      testID="apply-leave-sheet"
      footer={
        <Button
          testID="apply-leave-submit-button"
          title={days ? `Apply for ${days} day${days === 1 ? "" : "s"}` : "Apply"}
          icon="paper-plane"
          disabled={over || !days || reason.trim().length < 3}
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
      <DateField label="From" value={from} onChange={setFrom} testID="leave-from-date" />
      {!half && <DateField label="To" value={effectiveTo} onChange={setTo} testID="leave-to-date" isDisabled={(d) => d < from} />}
      <View style={[styles.row, { backgroundColor: colors.surfaceSecondary }]}>
        <View style={{ flex: 1 }}>
          <T variant="bodyMedium">Half day</T>
          <T variant="caption">Only for a single date</T>
        </View>
        <Switch testID="half-day-toggle" value={half} onValueChange={setHalf} trackColor={{ true: colors.brandSecondary, false: colors.surfaceTertiary }} thumbColor={colors.surface} />
      </View>
      <View style={[styles.summary, { backgroundColor: over ? colors.errorSoft : colors.brandTertiary }]} testID="leave-day-count">
        <T variant="h2" color={over ? "error" : "onBrandTertiary"}>
          {days} day{days === 1 ? "" : "s"}
        </T>
        <T variant="caption" color={over ? "error" : "onBrandTertiary"}>
          {over
            ? `Exceeds balance · only ${available} ${type} day(s) available`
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
  row: { flexDirection: "row", alignItems: "center", padding: spacing.md, borderRadius: radius.md },
  summary: { padding: spacing.lg, borderRadius: radius.md, gap: 2 },
});
