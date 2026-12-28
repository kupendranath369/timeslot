import { Ionicons } from "@react-native-vector-icons/ionicons";
import dayjs from "dayjs";
import { useState } from "react";
import { Pressable, StyleSheet, Text, TextInput, View } from "react-native";

import { T } from "@/src/components/ui";
import { font, radius, serifFont, spacing, useTheme } from "@/src/theme";

const WEEK = ["M", "T", "W", "T", "F", "S", "S"];
const WEEK_SHORT = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"];

export type DayStyle = { bg?: string; fg?: string; border?: string; dot?: string };

export function MonthGrid({
  month,
  dayStyle,
  onSelect,
  selected,
  testID,
  isDisabled,
  serif = false,
}: {
  month: string; // YYYY-MM
  dayStyle?: (d: string) => DayStyle | undefined;
  onSelect?: (d: string) => void;
  selected?: string;
  testID: string;
  isDisabled?: (d: string) => boolean;
  serif?: boolean;
}) {
  const { colors } = useTheme();
  const first = dayjs(`${month}-01`);
  const lead = (first.day() + 6) % 7; // monday-first
  const count = first.daysInMonth();
  const cells: (string | null)[] = [...Array(lead).fill(null), ...Array.from({ length: count }, (_, i) => first.date(i + 1).format("YYYY-MM-DD"))];
  while (cells.length % 7) cells.push(null);
  const today = dayjs().format("YYYY-MM-DD");
  const weekLabels = serif ? WEEK_SHORT : WEEK;
  return (
    <View testID={testID}>
      <View style={styles.row}>
        {weekLabels.map((w, i) => (
          <View key={i} style={styles.cell}>
            <Text
              style={{
                fontFamily: serif ? serifFont : font.semibold,
                fontSize: serif ? 13 : 12,
                fontWeight: "600",
                color: colors.muted,
              }}
            >
              {w}
            </Text>
          </View>
        ))}
      </View>
      {Array.from({ length: cells.length / 7 }, (_, r) => (
        <View key={r} style={styles.row}>
          {cells.slice(r * 7, r * 7 + 7).map((d, i) => {
            if (!d) return <View key={i} style={styles.cell} />;
            const st = dayStyle?.(d);
            const sel = d === selected;
            const disabled = isDisabled?.(d);
            return (
              <View key={i} style={styles.cell}>
                <Pressable
                  testID={`${testID}-day-${d}`}
                  disabled={!onSelect || disabled}
                  onPress={() => onSelect?.(d)}
                  style={[
                    styles.day,
                    serif && { width: 36, height: 36, borderRadius: 18, aspectRatio: undefined },
                    {
                      backgroundColor: sel ? colors.brandPrimary : st?.bg ?? "transparent",
                      borderColor: d === today && !sel ? colors.brandPrimary : st?.border ?? "transparent",
                      opacity: disabled ? 0.3 : 1,
                    },
                  ]}
                >
                  <Text
                    style={[
                      styles.dayText,
                      serif && { fontFamily: serifFont, fontSize: 15, fontWeight: sel ? "700" : "500" },
                      { color: sel ? "#FFFFFF" : st?.fg ?? colors.onSurface },
                    ]}
                  >
                    {Number(d.slice(8))}
                  </Text>
                </Pressable>
                {st?.dot ? (
                  <View
                    style={{
                      width: 6,
                      height: 6,
                      borderRadius: 3,
                      marginTop: 2,
                      backgroundColor: sel ? colors.brandPrimary : st.dot,
                    }}
                  />
                ) : (
                  serif && <View style={{ width: 6, height: 6, marginTop: 2 }} />
                )}
              </View>
            );
          })}
        </View>
      ))}
    </View>
  );
}

export function MonthNav({
  month,
  onChange,
  testID,
  serif = false,
}: {
  month: string;
  onChange: (m: string) => void;
  testID: string;
  serif?: boolean;
}) {
  const { colors } = useTheme();
  const m = dayjs(`${month}-01`);
  return (
    <View
      style={[
        styles.nav,
        serif
          ? { paddingHorizontal: spacing.xs, paddingVertical: 4 }
          : { backgroundColor: colors.infoPanel, borderRadius: radius.md, borderWidth: 1, borderColor: colors.border, paddingHorizontal: spacing.sm, paddingVertical: 6 },
      ]}
    >
      <Pressable testID={`${testID}-prev`} hitSlop={10} onPress={() => onChange(m.subtract(1, "month").format("YYYY-MM"))} style={styles.navBtn}>
        <Ionicons name="chevron-back" size={20} color={colors.brandPrimary} />
      </Pressable>
      {serif ? (
        <Text
          testID={`${testID}-label`}
          style={{ fontFamily: serifFont, fontSize: 22, fontWeight: "700", color: colors.onSurface }}
        >
          {m.format("MMMM YYYY")}
        </Text>
      ) : (
        <T variant="h3" testID={`${testID}-label`}>
          {m.format("MMMM YYYY")}
        </T>
      )}
      <Pressable testID={`${testID}-next`} hitSlop={10} onPress={() => onChange(m.add(1, "month").format("YYYY-MM"))} style={styles.navBtn}>
        <Ionicons name="chevron-forward" size={20} color={colors.brandPrimary} />
      </Pressable>
    </View>
  );
}

export function DateField({
  label,
  value,
  onChange,
  testID,
  isDisabled,
}: {
  label: string;
  value: string;
  onChange: (d: string) => void;
  testID: string;
  isDisabled?: (d: string) => boolean;
}) {
  const { colors } = useTheme();
  const [open, setOpen] = useState(false);
  const [month, setMonth] = useState(value.slice(0, 7));
  return (
    <View style={{ gap: spacing.xs }}>
      <T variant="label">{label}</T>
      <Pressable
        testID={testID}
        onPress={() => {
          setMonth(value.slice(0, 7));
          setOpen((o) => !o);
        }}
        style={[styles.field, { backgroundColor: colors.surfaceSecondary, borderColor: open ? colors.brandSecondary : colors.border }]}
      >
        <Ionicons name="calendar-outline" size={18} color={colors.muted} />
        <Text style={[styles.fieldText, { color: colors.onSurface }]}>{dayjs(value).format("ddd, D MMM YYYY")}</Text>
      </Pressable>
      {open && (
        <View style={[styles.pop, { backgroundColor: colors.surfaceSecondary, borderColor: colors.border }]}>
          <MonthNav month={month} onChange={setMonth} testID={`${testID}-nav`} />
          <MonthGrid
            month={month}
            selected={value}
            isDisabled={isDisabled}
            testID={`${testID}-grid`}
            onSelect={(d) => {
              onChange(d);
              setOpen(false);
            }}
          />
        </View>
      )}
    </View>
  );
}

export function TimeField({ label, value, onChange, testID }: { label: string; value: string; onChange: (v: string) => void; testID: string }) {
  const { colors } = useTheme();
  return (
    <View style={{ gap: spacing.xs, flex: 1 }}>
      <T variant="label">{label}</T>
      <View style={[styles.field, { backgroundColor: colors.surfaceSecondary, borderColor: colors.border }]}>
        <Ionicons name="time-outline" size={18} color={colors.muted} />
        <TextInput
          testID={testID}
          value={value}
          keyboardType="number-pad"
          maxLength={5}
          placeholder="HH:MM"
          placeholderTextColor={colors.muted}
          onChangeText={(t) => {
            const digits = t.replace(/\D/g, "").slice(0, 4);
            onChange(digits.length > 2 ? `${digits.slice(0, 2)}:${digits.slice(2)}` : digits);
          }}
          style={[styles.fieldText, { color: colors.onSurface, flex: 1, paddingVertical: 0 }]}
        />
      </View>
    </View>
  );
}

const styles = StyleSheet.create({
  row: { flexDirection: "row" },
  cell: { width: `${100 / 7}%`, alignItems: "center", justifyContent: "center", paddingVertical: 3 },
  day: { width: 38, height: 38, borderRadius: 19, alignItems: "center", justifyContent: "center", borderWidth: 1.5 },
  dayText: { fontFamily: font.semibold, fontSize: 14, fontVariant: ["tabular-nums"] },
  nav: { flexDirection: "row", alignItems: "center", justifyContent: "space-between", marginBottom: spacing.sm },
  navBtn: { width: 36, height: 36, borderRadius: 18, alignItems: "center", justifyContent: "center" },
  field: { minHeight: 50, borderRadius: radius.md, borderWidth: StyleSheet.hairlineWidth, paddingHorizontal: spacing.md, flexDirection: "row", alignItems: "center", gap: spacing.sm },
  fieldText: { fontFamily: font.medium, fontSize: 15 },
  pop: { borderRadius: radius.md, borderWidth: StyleSheet.hairlineWidth, padding: spacing.md, marginTop: spacing.xs },
});
