import { Ionicons } from "@react-native-vector-icons/ionicons";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import dayjs from "dayjs";
import { useState } from "react";
import { Pressable, StyleSheet, View } from "react-native";

import { api } from "@/src/api";
import { DateField } from "@/src/components/calendar";
import { Button, Card, EmptyState, Field, Sheet, Skeleton, T } from "@/src/components/ui";
import { useToast } from "@/src/toast";
import { radius, spacing, useTheme } from "@/src/theme";

type Holiday = { id: string; date: string; name: string; office_ids: string[] };
type Office = { id: string; city: string };
function useOffices() {
  const q = useQuery({ queryKey: ["offices"], queryFn: () => api<Office[]>("/offices") });
  return (q.data ?? []).map((o) => ({ id: o.id, label: o.city }));
}

const INVALIDATE = ["holidays", "attendance", "leave-preview", "team-today"];

export function HolidaysAdmin() {
  const { colors } = useTheme();
  const [year, setYear] = useState(dayjs().year());
  const [edit, setEdit] = useState<Holiday | "new" | null>(null);
  const OFFICES = useOffices();
  const q = useQuery({
    queryKey: ["holidays", "all", year],
    queryFn: () => api<Holiday[]>(`/holidays?year=${year}&all_offices=true`),
  });
  return (
    <>
      <View style={styles.yearRow}>
        <Pressable testID="holiday-year-prev" hitSlop={8} onPress={() => setYear(year - 1)} style={[styles.yearBtn, { backgroundColor: colors.surfaceTertiary }]}>
          <Ionicons name="chevron-back" size={18} color={colors.onSurface} />
        </Pressable>
        <T variant="h3" testID="holiday-year-label">
          Holidays {year}
        </T>
        <Pressable testID="holiday-year-next" hitSlop={8} onPress={() => setYear(year + 1)} style={[styles.yearBtn, { backgroundColor: colors.surfaceTertiary }]}>
          <Ionicons name="chevron-forward" size={18} color={colors.onSurface} />
        </Pressable>
      </View>
      <Button testID="add-holiday-button" icon="add-circle-outline" title="Add holiday" onPress={() => setEdit("new")} />
      <T variant="caption">Holidays are skipped in leave day counts and shown in grey on attendance calendars for the selected offices.</T>
      {q.isLoading ? (
        [0, 1, 2].map((i) => <Skeleton key={i} h={60} r={radius.md} />)
      ) : !q.data?.length ? (
        <EmptyState icon="sunny-outline" title={`No holidays in ${year}`} subtitle="Add your company holidays for the year." testID="holidays-empty" />
      ) : (
        q.data.map((h) => (
          <Card key={h.id} onPress={() => setEdit(h)} style={styles.row} testID={`holiday-${h.id}`}>
            <View style={[styles.date, { backgroundColor: colors.brandTertiary }]}>
              <T variant="caption" color="onBrandTertiary">
                {dayjs(h.date).format("MMM")}
              </T>
              <T variant="h3" color="onBrandTertiary">
                {dayjs(h.date).format("D")}
              </T>
            </View>
            <View style={{ flex: 1, gap: 2 }}>
              <T variant="bodyMedium">{h.name}</T>
              <T variant="caption">
                {dayjs(h.date).format("dddd")} · {h.office_ids.length ? OFFICES.filter((o) => h.office_ids.includes(o.id)).map((o) => o.label).join(", ") : "All offices"}
              </T>
            </View>
            <Ionicons name="create-outline" size={18} color={colors.muted} />
          </Card>
        ))
      )}
      <HolidaySheet value={edit} onClose={() => setEdit(null)} defaultYear={year} />
    </>
  );
}

function HolidaySheet({ value, onClose, defaultYear }: { value: Holiday | "new" | null; onClose: () => void; defaultYear: number }) {
  const { colors } = useTheme();
  const toast = useToast();
  const qc = useQueryClient();
  const isNew = value === "new";
  const OFFICES = useOffices();
  const h = value && value !== "new" ? value : null;
  const [date, setDate] = useState(dayjs().format("YYYY-MM-DD"));
  const [name, setName] = useState("");
  const [offices, setOffices] = useState<string[]>([]);
  const [error, setError] = useState("");

  const [prevValue, setPrevValue] = useState(value);
  if (value !== prevValue) {
    setPrevValue(value);
    setError("");
    if (h) {
      setDate(h.date);
      setName(h.name);
      setOffices(h.office_ids);
    } else if (isNew) {
      const base = defaultYear === dayjs().year() ? dayjs() : dayjs(`${defaultYear}-01-01`);
      setDate(base.format("YYYY-MM-DD"));
      setName("");
      setOffices([]);
    }
  }

  const done = (msg: string) => {
    toast(msg);
    INVALIDATE.forEach((k) => qc.invalidateQueries({ queryKey: [k] }));
    onClose();
  };
  const save = useMutation({
    mutationFn: () => {
      const body = { date, name: name.trim(), office_ids: offices };
      return isNew ? api("/admin/holidays", { body }) : api(`/admin/holidays/${h!.id}`, { method: "PUT", body });
    },
    onSuccess: () => done(isNew ? "Holiday added" : "Holiday updated"),
    onError: (e: Error) => setError(e.message),
  });
  const del = useMutation({
    mutationFn: () => api(`/admin/holidays/${h!.id}`, { method: "DELETE" }),
    onSuccess: () => done("Holiday removed"),
    onError: (e: Error) => setError(e.message),
  });

  const toggle = (id: string) => setOffices((o) => (o.includes(id) ? o.filter((x) => x !== id) : [...o, id]));

  return (
    <Sheet
      visible={!!value}
      onClose={onClose}
      title={isNew ? "Add holiday" : "Edit holiday"}
      testID="holiday-sheet"
      footer={
        <View style={{ gap: spacing.sm }}>
          <Button testID="holiday-save-button" title={isNew ? "Add holiday" : "Save changes"} disabled={name.trim().length < 2} loading={save.isPending} onPress={() => save.mutate()} />
          {!isNew && <Button testID="holiday-delete-button" variant="danger" icon="trash-outline" title="Delete holiday" loading={del.isPending} onPress={() => del.mutate()} />}
        </View>
      }
    >
      <Field label="Holiday name" testID="holiday-name-input" value={name} onChangeText={setName} placeholder="e.g. Ugadi" />
      <DateField label="Date" value={date} onChange={setDate} testID="holiday-date" />
      <View style={{ gap: spacing.xs }}>
        <T variant="label">Applies to</T>
        <View style={styles.offices}>
          <OfficeToggle label="All offices" on={offices.length === 0} onPress={() => setOffices([])} testID="holiday-office-all" />
          {OFFICES.map((o) => (
            <OfficeToggle key={o.id} label={o.label} on={offices.includes(o.id)} onPress={() => toggle(o.id)} testID={`holiday-office-${o.id}`} />
          ))}
        </View>
        <T variant="caption" color={colors.muted}>
          Pick one or more offices, or keep “All offices”.
        </T>
      </View>
      {!!error && (
        <T variant="bodyMedium" color="error" testID="holiday-error">
          {error}
        </T>
      )}
    </Sheet>
  );
}

function OfficeToggle({ label, on, onPress, testID }: { label: string; on: boolean; onPress: () => void; testID: string }) {
  const { colors } = useTheme();
  return (
    <Pressable
      testID={testID}
      onPress={onPress}
      style={[styles.toggle, { backgroundColor: on ? colors.brandTertiary : colors.surfaceSecondary, borderColor: on ? colors.brandSecondary : colors.border }]}
    >
      <Ionicons name={on ? "checkbox" : "square-outline"} size={16} color={on ? colors.onBrandTertiary : colors.muted} />
      <T variant="bodyMedium" color={on ? "onBrandTertiary" : "onSurfaceTertiary"}>
        {label}
      </T>
    </Pressable>
  );
}

const styles = StyleSheet.create({
  yearRow: { flexDirection: "row", alignItems: "center", justifyContent: "space-between" },
  yearBtn: { width: 36, height: 36, borderRadius: 18, alignItems: "center", justifyContent: "center" },
  row: { flexDirection: "row", alignItems: "center", gap: spacing.md, paddingVertical: spacing.md },
  date: { width: 48, height: 48, borderRadius: radius.md - 2, alignItems: "center", justifyContent: "center" },
  offices: { flexDirection: "row", flexWrap: "wrap", gap: spacing.sm },
  toggle: { flexDirection: "row", alignItems: "center", gap: 6, height: 40, paddingHorizontal: spacing.md, borderRadius: radius.md, borderWidth: 1 },
});
