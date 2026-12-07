import { Ionicons } from "@react-native-vector-icons/ionicons";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import dayjs from "dayjs";
import { Redirect } from "expo-router";
import { useEffect, useState } from "react";
import { StyleSheet, Switch, View } from "react-native";
import { KeyboardAwareScrollView } from "react-native-keyboard-controller";
import { useSafeAreaInsets } from "react-native-safe-area-context";

import { api } from "@/src/api";
import { useAuth, User } from "@/src/auth";
import { HolidaysAdmin } from "@/src/components/HolidaysAdmin";
import { StackHeader } from "@/src/components/StackHeader";
import {
  Avatar,
  Button,
  Card,
  ChipRow,
  Field,
  Segmented,
  Sheet,
  Skeleton,
  StatusBadge,
  T,
} from "@/src/components/ui";
import { fmtShort, inr, roleLabel } from "@/src/format";
import { useToast } from "@/src/toast";
import { radius, spacing, useTheme } from "@/src/theme";

type Seg = "people" | "offices" | "holidays" | "posts" | "payroll";

export default function Admin() {
  const { user, ready } = useAuth();
  const { colors } = useTheme();
  const insets = useSafeAreaInsets();
  const [seg, setSeg] = useState<Seg>("people");
  if (!ready) return <View style={{ flex: 1, backgroundColor: colors.surface }} />;
  if (!user || user.role !== "hr_admin") return <Redirect href={user ? "/(tabs)" : "/login"} />;
  return (
    <View
      style={{ flex: 1, backgroundColor: colors.surface }}
      testID="admin-screen"
    >
      <StackHeader title="HR admin" />
      <View style={{ padding: spacing.lg, paddingBottom: spacing.sm }}>
        <Segmented
          testID="admin-segment"
          value={seg}
          onChange={setSeg}
          options={[
            { key: "people", label: "People" },
            { key: "offices", label: "Offices" },
            { key: "holidays", label: "Holidays" },
            { key: "posts", label: "Posts" },
            { key: "payroll", label: "Payroll" },
          ]}
        />
      </View>
      <KeyboardAwareScrollView
        bottomOffset={24}
        keyboardShouldPersistTaps="handled"
        contentContainerStyle={{
          padding: spacing.lg,
          paddingTop: spacing.sm,
          gap: spacing.md,
          paddingBottom: insets.bottom + spacing.xl,
        }}
      >
        {seg === "people" && <People />}
        {seg === "offices" && <Offices />}
        {seg === "holidays" && <HolidaysAdmin />}
        {seg === "posts" && <Posts />}
        {seg === "payroll" && <Payroll />}
      </KeyboardAwareScrollView>
    </View>
  );
}

// ---------------------------------------------------------------- People
function People() {
  const { colors } = useTheme();
  const q = useQuery({
    queryKey: ["employees"],
    queryFn: () => api<User[]>("/admin/employees"),
  });
  const [edit, setEdit] = useState<User | "new" | null>(null);
  return (
    <>
      <Button
        testID="add-employee-button"
        icon="person-add-outline"
        title="Add employee"
        onPress={() => setEdit("new")}
      />
      {q.isLoading
        ? [0, 1, 2].map((i) => <Skeleton key={i} h={64} r={radius.md} />)
        : q.data?.map((e) => (
            <Card
              key={e.id}
              onPress={() => setEdit(e)}
              style={styles.row}
              testID={`employee-${e.employee_code}`}
            >
              <Avatar name={e.name} email={e.email} size={40} />
              <View style={{ flex: 1 }}>
                <T variant="bodyMedium">
                  {e.name}
                  {e.active === false ? " (inactive)" : ""}
                </T>
                <T variant="caption" numberOfLines={1}>
                  {e.employee_code} · {e.designation} · {roleLabel[e.role]}
                </T>
              </View>
              <Ionicons name="create-outline" size={18} color={colors.muted} />
            </Card>
          ))}
      <EmployeeSheet
        value={edit}
        employees={q.data ?? []}
        onClose={() => setEdit(null)}
      />
    </>
  );
}

function EmployeeSheet({
  value,
  employees,
  onClose,
}: {
  value: User | "new" | null;
  employees: User[];
  onClose: () => void;
}) {
  const toast = useToast();
  const qc = useQueryClient();
  const isNew = value === "new";
  const e = value && value !== "new" ? value : null;
  const [form, setForm] = useState({
    name: "",
    email: "",
    designation: "",
    department: "",
    role: "employee",
    office_id: "blr",
    manager_id: "",
    monthly_gross: "50000",
    active: true,
    google_email: "",
  });
  const [error, setError] = useState("");
  const { colors } = useTheme();

  const [prevValue, setPrevValue] = useState(value);
  if (value !== prevValue) {
    setPrevValue(value);
    setError("");
    if (e)
      setForm({
        name: e.name,
        email: e.email,
        designation: e.designation,
        department: e.department,
        role: e.role,
        office_id: e.office_id,
        manager_id: e.manager_id ?? "",
        monthly_gross: String(e.monthly_gross ?? ""),
        active: e.active !== false,
        google_email: (e as any).google_email ?? "",
      });
    else if (isNew)
      setForm({
        name: "",
        email: "",
        designation: "Associate",
        department: "Engineering",
        role: "employee",
        office_id: "blr",
        manager_id: "",
        monthly_gross: "50000",
        active: true,
        google_email: "",
      });
  }

  const set = (k: string, v: any) => setForm((f) => ({ ...f, [k]: v }));
  const managers = employees.filter(
    (x) => x.role !== "employee" && x.id !== e?.id,
  );

  const m = useMutation({
    mutationFn: () => {
      const body: any = {
        designation: form.designation,
        department: form.department,
        role: form.role,
        office_id: form.office_id,
        manager_id: form.manager_id || null,
        monthly_gross: Number(form.monthly_gross),
      };
      if (isNew)
        return api("/admin/employees", {
          body: {
            ...body,
            name: form.name,
            email: form.email,
            google_email: form.google_email.trim() || null,
          },
        });
      return api(`/admin/employees/${e!.id}`, {
        method: "PATCH",
        body: { ...body, active: form.active, google_email: form.google_email.trim() },
      });
    },
    onSuccess: (r: any) => {
      toast(
        isNew
          ? `Added ${r.employee_code} · they can now create their account`
          : "Employee updated",
      );
      qc.invalidateQueries({ queryKey: ["employees"] });
      onClose();
    },
    onError: (err: Error) => setError(err.message),
  });

  return (
    <Sheet
      visible={!!value}
      onClose={onClose}
      title={isNew ? "Add employee" : (e?.name ?? "")}
      testID="employee-sheet"
      footer={
        <Button
          testID="employee-save-button"
          title={isNew ? "Add employee" : "Save changes"}
          loading={m.isPending}
          disabled={isNew && (!form.name || !form.email)}
          onPress={() => m.mutate()}
        />
      }
    >
      {isNew && (
        <>
          <Field
            label="Full name"
            testID="employee-name-input"
            value={form.name}
            onChangeText={(v) => set("name", v)}
            placeholder="e.g. Neha Gupta"
          />
          <Field
            label="Work email"
            testID="employee-email-input"
            value={form.email}
            onChangeText={(v) => set("email", v)}
            autoCapitalize="none"
            keyboardType="email-address"
            placeholder="name@timemark.in"
          />
        </>
      )}
      {!isNew && (
        <View
          testID="employee-account-status"
          style={[styles.switchRow, { backgroundColor: colors.surfaceSecondary, gap: spacing.sm }]}
        >
          <Ionicons
            name={(e as any)?.has_password || (e as any)?.google_linked ? "shield-checkmark" : "hourglass-outline"}
            size={18}
            color={(e as any)?.has_password || (e as any)?.google_linked ? colors.success : colors.warning}
          />
          <T variant="caption" color="onSurfaceTertiary" style={{ flex: 1 }}>
            {e?.employee_code} ·{" "}
            {(e as any)?.has_password || (e as any)?.google_linked
              ? `Account active${(e as any)?.google_linked ? " · Google linked" : ""}`
              : "Not activated yet — share the employee ID so they can create their account"}
          </T>
        </View>
      )}
      <Field
        label="Gmail for Google sign-in (optional)"
        testID="employee-gmail-input"
        value={form.google_email}
        onChangeText={(v) => set("google_email", v)}
        autoCapitalize="none"
        keyboardType="email-address"
        placeholder="name@gmail.com"
      />
      <Field
        label="Designation"
        testID="employee-designation-input"
        value={form.designation}
        onChangeText={(v) => set("designation", v)}
      />
      <Field
        label="Department"
        testID="employee-department-input"
        value={form.department}
        onChangeText={(v) => set("department", v)}
      />
      <Field
        label="Monthly gross (₹)"
        testID="employee-gross-input"
        value={form.monthly_gross}
        onChangeText={(v) => set("monthly_gross", v.replace(/[^0-9]/g, ""))}
        keyboardType="number-pad"
      />
      <View style={{ gap: spacing.xs }}>
        <T variant="label">Role</T>
        <ChipRow
          testID="employee-role"
          value={form.role}
          onChange={(v) => set("role", v)}
          options={[
            { key: "employee", label: "Employee" },
            { key: "manager", label: "Manager" },
            { key: "hr_admin", label: "HR Admin" },
          ]}
        />
      </View>
      <View style={{ gap: spacing.xs }}>
        <T variant="label">Office</T>
        <ChipRow
          testID="employee-office"
          value={form.office_id}
          onChange={(v) => set("office_id", v)}
          options={[
            { key: "blr", label: "Bengaluru" },
            { key: "bom", label: "Mumbai" },
            { key: "del", label: "Delhi NCR" },
          ]}
        />
      </View>
      <View style={{ gap: spacing.xs }}>
        <T variant="label">Reporting manager</T>
        <ChipRow
          testID="employee-manager"
          value={form.manager_id}
          onChange={(v) => set("manager_id", v)}
          options={[
            { key: "", label: "None" },
            ...managers.map((x) => ({ key: x.id, label: x.name })),
          ]}
        />
      </View>
      {!isNew && (
        <View
          style={[
            styles.switchRow,
            { backgroundColor: colors.surfaceSecondary },
          ]}
        >
          <T variant="bodyMedium" style={{ flex: 1 }}>
            Active
          </T>
          <Switch
            testID="employee-active-toggle"
            value={form.active}
            onValueChange={(v) => set("active", v)}
            trackColor={{
              true: colors.brandSecondary,
              false: colors.surfaceTertiary,
            }}
            thumbColor={colors.surface}
          />
        </View>
      )}
      {!!error && (
        <T variant="bodyMedium" color="error" testID="employee-error">
          {error}
        </T>
      )}
    </Sheet>
  );
}

// ---------------------------------------------------------------- Offices & shift
function Offices() {
  const q = useQuery({
    queryKey: ["offices"],
    queryFn: () => api<any[]>("/offices"),
  });
  return (
    <>
      <ShiftCard />
      <T variant="label" style={{ marginTop: spacing.sm }}>
        Office geofences
      </T>
      {q.isLoading
        ? [0, 1].map((i) => <Skeleton key={i} h={200} r={radius.md} />)
        : q.data?.map((o) => <OfficeCard key={o.id} office={o} />)}
    </>
  );
}

function ShiftCard() {
  const toast = useToast();
  const qc = useQueryClient();
  const q = useQuery({
    queryKey: ["shift"],
    queryFn: () => api<any>("/admin/shift"),
  });
  const [s, setS] = useState({
    shift_start: "",
    shift_end: "",
    grace_minutes: "",
  });
  const [prevData, setPrevData] = useState<any>(null);
  if (q.data && q.data !== prevData) {
    setPrevData(q.data);
    setS({
      shift_start: q.data.shift_start,
      shift_end: q.data.shift_end,
      grace_minutes: String(q.data.grace_minutes),
    });
  }
  const m = useMutation({
    mutationFn: () =>
      api("/admin/shift", {
        method: "PUT",
        body: { ...s, grace_minutes: Number(s.grace_minutes) },
      }),
    onSuccess: () => {
      toast("Shift timings saved");
      qc.invalidateQueries({ queryKey: ["shift"] });
      qc.invalidateQueries({ queryKey: ["dashboard"] });
    },
    onError: (e: Error) => toast(e.message, "error"),
  });
  return (
    <Card style={{ gap: spacing.md }} testID="shift-card">
      <T variant="h3">General shift</T>
      <View style={styles.inline}>
        <View style={{ flex: 1 }}>
          <Field
            label="Start"
            testID="shift-start-input"
            value={s.shift_start}
            onChangeText={(v) => setS({ ...s, shift_start: v })}
            placeholder="09:30"
            maxLength={5}
          />
        </View>
        <View style={{ flex: 1 }}>
          <Field
            label="End"
            testID="shift-end-input"
            value={s.shift_end}
            onChangeText={(v) => setS({ ...s, shift_end: v })}
            placeholder="18:30"
            maxLength={5}
          />
        </View>
        <View style={{ flex: 1 }}>
          <Field
            label="Grace (min)"
            testID="shift-grace-input"
            value={s.grace_minutes}
            onChangeText={(v) =>
              setS({ ...s, grace_minutes: v.replace(/\D/g, "") })
            }
            keyboardType="number-pad"
          />
        </View>
      </View>
      <Button
        small
        testID="shift-save-button"
        title="Save shift"
        loading={m.isPending}
        onPress={() => m.mutate()}
      />
    </Card>
  );
}

function OfficeCard({ office }: { office: any }) {
  const toast = useToast();
  const qc = useQueryClient();
  const [f, setF] = useState({
    lat: String(office.lat),
    lng: String(office.lng),
    radius_m: String(office.radius_m),
  });
  const m = useMutation({
    mutationFn: () =>
      api(`/admin/offices/${office.id}`, {
        method: "PUT",
        body: {
          lat: Number(f.lat),
          lng: Number(f.lng),
          radius_m: Number(f.radius_m),
        },
      }),
    onSuccess: () => {
      toast(`${office.city} geofence updated`);
      qc.invalidateQueries({ queryKey: ["offices"] });
      qc.invalidateQueries({ queryKey: ["dashboard"] });
    },
    onError: (e: Error) => toast(e.message, "error"),
  });
  return (
    <Card style={{ gap: spacing.md }} testID={`office-card-${office.id}`}>
      <View style={styles.row}>
        <Ionicons
          name="business-outline"
          size={20}
          color={useTheme().colors.brandSecondary}
        />
        <T variant="h3" style={{ flex: 1 }}>
          {office.name}
        </T>
      </View>
      <View style={styles.inline}>
        <View style={{ flex: 1 }}>
          <Field
            label="Latitude"
            testID={`office-${office.id}-lat-input`}
            value={f.lat}
            onChangeText={(v) => setF({ ...f, lat: v })}
            keyboardType="numbers-and-punctuation"
          />
        </View>
        <View style={{ flex: 1 }}>
          <Field
            label="Longitude"
            testID={`office-${office.id}-lng-input`}
            value={f.lng}
            onChangeText={(v) => setF({ ...f, lng: v })}
            keyboardType="numbers-and-punctuation"
          />
        </View>
      </View>
      <Field
        label="Radius (metres)"
        testID={`office-${office.id}-radius-input`}
        value={f.radius_m}
        onChangeText={(v) => setF({ ...f, radius_m: v.replace(/\D/g, "") })}
        keyboardType="number-pad"
      />
      <Button
        small
        variant="secondary"
        testID={`office-${office.id}-save-button`}
        title="Save geofence"
        loading={m.isPending}
        onPress={() => m.mutate()}
      />
    </Card>
  );
}

// ---------------------------------------------------------------- Posts
function Posts() {
  const toast = useToast();
  const qc = useQueryClient();
  const q = useQuery({
    queryKey: ["announcements"],
    queryFn: () => api<any[]>("/announcements"),
  });
  const [title, setTitle] = useState("");
  const [body, setBody] = useState("");
  const [tag, setTag] = useState("General");
  const m = useMutation({
    mutationFn: () => api("/announcements", { body: { title, body, tag } }),
    onSuccess: () => {
      toast("Announcement posted");
      setTitle("");
      setBody("");
      qc.invalidateQueries({ queryKey: ["announcements"] });
      qc.invalidateQueries({ queryKey: ["dashboard"] });
    },
    onError: (e: Error) => toast(e.message, "error"),
  });
  return (
    <>
      <Card style={{ gap: spacing.md }} testID="announcement-form">
        <T variant="h3">New announcement</T>
        <ChipRow
          testID="announcement-tag"
          value={tag}
          onChange={setTag}
          options={["General", "Policy", "Event", "Payroll"].map((k) => ({
            key: k,
            label: k,
          }))}
        />
        <Field
          label="Title"
          testID="announcement-title-input"
          value={title}
          onChangeText={setTitle}
          placeholder="e.g. Office closed on Friday"
        />
        <Field
          label="Message"
          testID="announcement-body-input"
          value={body}
          onChangeText={setBody}
          multiline
          placeholder="Write the details for everyone"
        />
        <Button
          testID="announcement-post-button"
          icon="megaphone-outline"
          title="Post to everyone"
          disabled={title.length < 3 || body.length < 3}
          loading={m.isPending}
          onPress={() => m.mutate()}
        />
      </Card>
      {q.data?.map((a) => (
        <Card
          key={a.id}
          style={{ gap: 4 }}
          testID={`admin-announcement-${a.id}`}
        >
          <T variant="caption">
            {a.tag} · {fmtShort(a.created_at)} · {a.posted_by}
          </T>
          <T variant="bodyMedium">{a.title}</T>
          <T variant="body" color="onSurfaceTertiary" numberOfLines={2}>
            {a.body}
          </T>
        </Card>
      ))}
    </>
  );
}

// ---------------------------------------------------------------- Payroll
function Payroll() {
  const toast = useToast();
  const qc = useQueryClient();
  const { colors } = useTheme();
  const q = useQuery({
    queryKey: ["payroll"],
    queryFn: () => api<any[]>("/admin/payroll"),
  });
  const months = [0, 1, 2].map((i) =>
    dayjs().subtract(i, "month").format("YYYY-MM"),
  );
  const [month, setMonth] = useState(months[0]);
  const [publish, setPublish] = useState(true);
  const gen = useMutation({
    mutationFn: () =>
      api<any>("/admin/payroll/generate", { body: { month, publish } }),
    onSuccess: (r) => {
      toast(
        `${r.count} payslips ${publish ? "published" : "generated as draft"} for ${r.month_label}`,
      );
      qc.invalidateQueries({ queryKey: ["payroll"] });
      qc.invalidateQueries({ queryKey: ["payslips"] });
      qc.invalidateQueries({ queryKey: ["dashboard"] });
    },
    onError: (e: Error) => toast(e.message, "error"),
  });
  const pub = useMutation({
    mutationFn: (v: { month: string; publish: boolean }) =>
      api("/admin/payroll/publish", { body: v }),
    onSuccess: (_r, v) => {
      toast(
        v.publish
          ? "Payslips published to employees"
          : "Payslips moved to draft",
      );
      qc.invalidateQueries({ queryKey: ["payroll"] });
      qc.invalidateQueries({ queryKey: ["payslips"] });
    },
  });
  return (
    <>
      <Card style={{ gap: spacing.md }} testID="payroll-generate-card">
        <T variant="h3">Run payroll</T>
        <T variant="caption">
          Calculates Basic, HRA, Special Allowance, PF, Professional Tax and TDS
          from each employee&apos;s monthly gross.
        </T>
        <ChipRow
          testID="payroll-month"
          value={month}
          onChange={setMonth}
          options={months.map((m) => ({
            key: m,
            label: dayjs(`${m}-01`).format("MMM YYYY"),
          }))}
        />
        <View style={[styles.switchRow, { backgroundColor: colors.surface }]}>
          <T variant="bodyMedium" style={{ flex: 1 }}>
            Publish immediately
          </T>
          <Switch
            testID="payroll-publish-toggle"
            value={publish}
            onValueChange={setPublish}
            trackColor={{
              true: colors.brandSecondary,
              false: colors.surfaceTertiary,
            }}
            thumbColor={colors.surface}
          />
        </View>
        <Button
          testID="payroll-generate-button"
          icon="flash-outline"
          title="Generate payslips"
          loading={gen.isPending}
          onPress={() => gen.mutate()}
        />
      </Card>
      <T variant="label" style={{ marginTop: spacing.sm }}>
        Payroll runs
      </T>
      {q.isLoading
        ? [0, 1].map((i) => <Skeleton key={i} h={64} r={radius.md} />)
        : q.data?.map((r) => (
            <Card
              key={r.month}
              style={styles.row}
              testID={`payroll-run-${r.month}`}
            >
              <View style={{ flex: 1, gap: 2 }}>
                <T variant="bodyMedium">{r.month_label}</T>
                <T variant="caption">
                  {r.count} employees · {inr(r.total_net)} net
                </T>
              </View>
              <StatusBadge status={r.published ? "published" : "draft"} />
              <Button
                small
                variant="secondary"
                testID={`payroll-toggle-${r.month}`}
                title={r.published ? "Unpublish" : "Publish"}
                onPress={() =>
                  pub.mutate({ month: r.month, publish: !r.published })
                }
              />
            </Card>
          ))}
    </>
  );
}

const styles = StyleSheet.create({
  row: { flexDirection: "row", alignItems: "center", gap: spacing.md },
  inline: { flexDirection: "row", gap: spacing.sm },
  switchRow: {
    flexDirection: "row",
    alignItems: "center",
    padding: spacing.md,
    borderRadius: radius.md,
  },
});
