import { Ionicons } from "@react-native-vector-icons/ionicons";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { router } from "expo-router";
import { useState } from "react";
import { Linking, Pressable, RefreshControl, ScrollView, StyleSheet, TextInput, View } from "react-native";
import { useSafeAreaInsets } from "react-native-safe-area-context";

import { API_BASE, api, buildAuthorizedUrl } from "@/src/api";
import { useAuth } from "@/src/auth";
import { AuthenticatedHeader } from "@/src/components/OrgBrandingHeader";
import { NotificationBell } from "@/src/components/NotificationsSheet";
import { Avatar, Button, Card, ErrorCard, Field, Skeleton, StatusBadge, T } from "@/src/components/ui";
import { fmtTime, roleLabel } from "@/src/format";
import { radius, spacing, useTheme } from "@/src/theme";
import { useToast } from "@/src/toast";

const WORKFLOW_PRESETS: { label: string; stages: ("hod" | "hr_admin" | "principal")[] }[] = [
  { label: "HOD → Principal", stages: ["hod", "principal"] },
  { label: "HOD → HR → Principal", stages: ["hod", "hr_admin", "principal"] },
  { label: "HOD → HR Only", stages: ["hod", "hr_admin"] },
  { label: "HOD Only", stages: ["hod"] },
];

export default function RoleDepartmentScreen() {
  const { user } = useAuth();
  const { colors } = useTheme();
  const insets = useSafeAreaInsets();
  const qc = useQueryClient();
  const toast = useToast();

  const [search, setSearch] = useState("");
  const [statusFilter, setStatusFilter] = useState("all");
  const [annTitle, setAnnTitle] = useState("");
  const [annBody, setAnnBody] = useState("");

  const role = user?.role ?? "employee";
  const isHod = role === "hod" || role === "manager";
  const isHr = role === "hr_admin" || role === "org_admin";
  const isPrincipal = role === "principal";

  const hodQ = useQuery({
    queryKey: ["hod-dash", search, statusFilter],
    queryFn: () =>
      api<any>(`/hod/dashboard?search=${encodeURIComponent(search)}&status_filter=${statusFilter}`),
    enabled: isHod,
  });

  const hrQ = useQuery({
    queryKey: ["hr-dash"],
    queryFn: () => api<any>("/hr/dashboard"),
    enabled: isHr,
  });

  const principalQ = useQuery({
    queryKey: ["principal-dash"],
    queryFn: () => api<any>("/principal/dashboard"),
    enabled: isPrincipal,
  });

  const canApproveLeaves = isHod || isHr || isPrincipal;
  const pendingLeavesQ = useQuery({
    queryKey: ["workflow-pending-leaves", role],
    queryFn: () => api<any[]>("/workflow/leaves/pending"),
    enabled: canApproveLeaves,
  });
  const decideLeave = useMutation({
    mutationFn: ({ id, action }: { id: string; action: "approve" | "reject" }) =>
      api<any>(`/workflow/leaves/${id}/decide`, {
        method: "POST",
        body: { action, remarks: "" },
      }),
    onSuccess: (_res, vars) => {
      qc.invalidateQueries({ queryKey: ["workflow-pending-leaves"] });
      qc.invalidateQueries({ queryKey: ["hod-dash"] });
      qc.invalidateQueries({ queryKey: ["hr-dash"] });
      qc.invalidateQueries({ queryKey: ["principal-dash"] });
      toast(vars.action === "approve" ? "Leave request approved" : "Leave request rejected");
    },
    onError: (e: any) => toast(e?.message ?? "Could not process leave decision", "error"),
  });
  const pendingLeaves = pendingLeavesQ.data ?? [];

  const postDeptAnn = useMutation({
    mutationFn: () =>
      api("/hod/announcements", { method: "POST", body: { title: annTitle, body: annBody } }),
    onSuccess: () => {
      setAnnTitle("");
      setAnnBody("");
      qc.invalidateQueries({ queryKey: ["hod-dash"] });
      toast("Department announcement sent");
    },
    onError: (e: any) => toast(e.message ?? "Failed to post announcement", "error"),
  });

  const updateWf = useMutation({
    mutationFn: (stages: ("hod" | "hr_admin" | "principal")[]) =>
      api("/org-admin/leave-workflow", { method: "PUT", body: { stages } }),
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ["hr-dash"] });
      toast("Leave approval hierarchy updated");
    },
  });

  async function openExport(period: "daily" | "weekly" | "monthly", fmt: "csv" | "xlsx" | "html") {
    const url = await buildAuthorizedUrl(`${API_BASE}/hr/reports/export?period=${period}&fmt=${fmt}`, "hr_report");
    if (url) Linking.openURL(url);
  }

  const title = isHod ? "Department" : isHr ? "HR & Employees" : isPrincipal ? "Institution Overview" : "Management";

  return (
    <View style={{ flex: 1, backgroundColor: colors.surface }} testID="role-department-screen">
      <AuthenticatedHeader
        title={title}
        subtitle={roleLabel[role]}
        right={
          <View style={{ flexDirection: "row", alignItems: "center", gap: 10 }}>
            <NotificationBell />
            <Pressable testID="header-profile-button" onPress={() => router.push("/profile")} hitSlop={6}>
              <Avatar name={user?.name} email={user?.email} photoUrl={user?.profile_photo_url} size={36} />
            </Pressable>
          </View>
        }
      />

      <ScrollView
        contentContainerStyle={{
          padding: spacing.lg,
          gap: spacing.lg,
          paddingBottom: insets.bottom + spacing.xl,
          maxWidth: 960,
          width: "100%",
          alignSelf: "center",
        }}
        refreshControl={
          <RefreshControl
            refreshing={hodQ.isRefetching || hrQ.isRefetching || principalQ.isRefetching}
            onRefresh={() => {
              if (isHod) hodQ.refetch();
              if (isHr) hrQ.refetch();
              if (isPrincipal) principalQ.refetch();
            }}
          />
        }
      >
        {/* Loading & Error states */}
        {((isHod && hodQ.isLoading) || (isHr && hrQ.isLoading) || (isPrincipal && principalQ.isLoading)) && (
          <View style={{ gap: spacing.md }}>
            <Skeleton h={130} r={radius.lg} />
            <Skeleton h={90} r={radius.lg} />
            <Skeleton h={180} r={radius.lg} />
          </View>
        )}
        {((isHod && hodQ.isError) || (isHr && hrQ.isError) || (isPrincipal && principalQ.isError)) && (
          <ErrorCard
            message="Could not load dashboard metrics"
            onRetry={() => {
              if (isHod) hodQ.refetch();
              if (isHr) hrQ.refetch();
              if (isPrincipal) principalQ.refetch();
            }}
          />
        )}

        {/* Pending Leave Approvals for HOD, Principal, and HR Admin */}
        {canApproveLeaves && pendingLeaves.length > 0 && (
          <Card style={{ gap: spacing.sm, backgroundColor: colors.infoPanel, borderColor: colors.border }} testID="dept-pending-leaves">
            <T variant="h3">Pending leave requests ({pendingLeaves.length})</T>
            {pendingLeaves.map((lv: any) => (
              <View key={lv.id} style={[styles.empRow, { borderBottomColor: colors.divider, flexDirection: "column", alignItems: "stretch", gap: spacing.xs }]}>
                <View style={{ flexDirection: "row", justifyContent: "space-between", alignItems: "center", gap: spacing.sm }}>
                  <View style={{ flex: 1 }}>
                    <T variant="bodyMedium">
                      {lv.employee?.name ?? "Employee"} {lv.employee?.employee_code ? `(${lv.employee.employee_code})` : ""}
                    </T>
                    <T variant="caption" color="muted">
                      {lv.employee?.department ?? lv.department ?? ""} · {lv.leave_type} · {lv.from_date}
                      {lv.to_date && lv.to_date !== lv.from_date ? ` → ${lv.to_date}` : ""} ({lv.days}d)
                    </T>
                  </View>
                  <StatusBadge status={lv.status} />
                </View>
                {!!lv.reason && <T variant="caption" color="onSurfaceTertiary">{lv.reason}</T>}
                <View style={{ flexDirection: "row", gap: spacing.sm, marginTop: 4 }}>
                  <View style={{ flex: 1 }}>
                    <Button
                      small
                      title="Approve"
                      icon="checkmark-circle-outline"
                      loading={decideLeave.isPending}
                      onPress={() => decideLeave.mutate({ id: lv.id, action: "approve" })}
                      testID={`dept-approve-leave-${lv.id}`}
                    />
                  </View>
                  <View style={{ flex: 1 }}>
                    <Button
                      small
                      variant="danger"
                      title="Reject"
                      icon="close-circle-outline"
                      loading={decideLeave.isPending}
                      onPress={() => decideLeave.mutate({ id: lv.id, action: "reject" })}
                      testID={`dept-reject-leave-${lv.id}`}
                    />
                  </View>
                </View>
              </View>
            ))}
          </Card>
        )}

        {/* ======================== HOD VIEW ======================== */}
        {isHod && hodQ.data && (
          <>
            {/* Aqua Mint Team Today 3-Column Summary Banner matching 05-Dashboards.png */}
            <Card style={{ gap: spacing.md, backgroundColor: colors.attendancePanel, borderColor: colors.border }}>
              <T variant="h3" color="onSurface">Team today · {hodQ.data.department}</T>
              <View style={{ flexDirection: "row", alignItems: "center" }}>
                <View style={{ flex: 1, alignItems: "center" }}>
                  <T variant="display" style={{ color: colors.brandPrimary, fontSize: 30 }}>{hodQ.data.total_employees ?? 0}</T>
                  <T variant="caption" color="onSurface">Staff</T>
                </View>
                <View style={{ width: 1, height: 38, backgroundColor: colors.border }} />
                <View style={{ flex: 1, alignItems: "center" }}>
                  <T variant="display" style={{ color: colors.brandPrimary, fontSize: 30 }}>{hodQ.data.present ?? 0}</T>
                  <T variant="caption" color="onSurface">Present</T>
                </View>
                <View style={{ width: 1, height: 38, backgroundColor: colors.border }} />
                <View style={{ flex: 1, alignItems: "center" }}>
                  <T variant="display" style={{ color: colors.brandPrimary, fontSize: 30 }}>{hodQ.data.on_leave ?? 0}</T>
                  <T variant="caption" color="onSurface">On leave</T>
                </View>
              </View>
              <View style={{ flexDirection: "row", flexWrap: "wrap", gap: spacing.xs }}>
                <Button small variant="secondary" title="Export Dept CSV" icon="download-outline" onPress={() => openExport("monthly", "csv")} />
                <Button small variant="secondary" title="Export Dept Excel" icon="document-outline" onPress={() => openExport("monthly", "xlsx")} />
              </View>
            </Card>

            {/* Search & Status Filter */}
            <Card style={{ gap: spacing.sm }}>
              <View style={[styles.searchBox, { backgroundColor: colors.surfaceTertiary }]}>
                <Ionicons name="search-outline" size={18} color={colors.muted} />
                <TextInput
                  value={search}
                  onChangeText={setSearch}
                  placeholder="Search department employees..."
                  placeholderTextColor={colors.muted}
                  style={{ flex: 1, color: colors.onSurface, paddingVertical: 8 }}
                />
              </View>
              <View style={{ flexDirection: "row", flexWrap: "wrap", gap: 6 }}>
                {["all", "present", "absent", "late", "on_leave", "on_duty"].map((st) => (
                  <Pressable
                    key={st}
                    onPress={() => setStatusFilter(st)}
                    style={[
                      styles.chip,
                      { backgroundColor: statusFilter === st ? colors.brandPrimary : colors.surfaceTertiary },
                    ]}
                  >
                    <T variant="caption" color={statusFilter === st ? "#FFFFFF" : "onSurface"}>
                      {st.replace("_", " ").toUpperCase()}
                    </T>
                  </Pressable>
                ))}
              </View>

              {(hodQ.data.employees ?? []).map((e: any) => (
                <View key={e.id} style={[styles.empRow, { borderBottomColor: colors.divider }]}>
                  <View style={{ flex: 1 }}>
                    <T variant="bodyMedium">{e.name} ({e.employee_code})</T>
                    <T variant="caption" color="muted">
                      {e.designation} · In: {fmtTime(e.punch_in)} · Out: {fmtTime(e.punch_out)}
                    </T>
                  </View>
                  <StatusBadge status={e.status} />
                </View>
              ))}
            </Card>

            {/* Department Announcement */}
            <Card style={{ gap: spacing.sm }}>
              <T variant="h3">Post Department Announcement</T>
              <Field label="Title" value={annTitle} onChangeText={setAnnTitle} placeholder="e.g. Lab Schedule Update" />
              <Field label="Message" value={annBody} onChangeText={setAnnBody} placeholder="Details for department staff..." multiline />
              <Button
                title="Notify Department"
                icon="megaphone-outline"
                disabled={!annTitle.trim() || !annBody.trim()}
                loading={postDeptAnn.isPending}
                onPress={() => postDeptAnn.mutate()}
              />
            </Card>
          </>
        )}

        {/* ======================== HR / ORG ADMIN VIEW ======================== */}
        {isHr && hrQ.data && (
          <>
            {/* Glacier Blue Headcount Banner matching 05-Dashboards.png */}
            <Card style={{ gap: spacing.md, backgroundColor: colors.infoPanel, borderColor: colors.border }}>
              <View style={{ flexDirection: "row", justifyContent: "space-between", alignItems: "center", flexWrap: "wrap", gap: spacing.sm }}>
                <View style={{ flexDirection: "row", alignItems: "baseline", gap: spacing.sm }}>
                  <T variant="display" style={{ color: colors.brandPrimary, fontSize: 36 }}>
                    {hrQ.data.total_employees ?? 0}
                  </T>
                  <T variant="h3" color="onSurface">Employees</T>
                </View>
                <Button small title="Open Full Web Admin Portal" icon="open-outline" onPress={() => router.push("/org-admin")} />
              </View>
              <View style={{ flexDirection: "row", alignItems: "center" }}>
                <View style={{ flex: 1, alignItems: "center" }}>
                  <T variant="h2" style={{ color: colors.brandPrimary }}>{hrQ.data.today?.present ?? 0}</T>
                  <T variant="caption" color="onSurface">Present</T>
                </View>
                <View style={{ width: 1, height: 32, backgroundColor: colors.border }} />
                <View style={{ flex: 1, alignItems: "center" }}>
                  <T variant="h2" style={{ color: colors.brandPrimary }}>{hrQ.data.today?.on_leave ?? 0}</T>
                  <T variant="caption" color="onSurface">On leave</T>
                </View>
                <View style={{ width: 1, height: 32, backgroundColor: colors.border }} />
                <View style={{ flex: 1, alignItems: "center" }}>
                  <T variant="h2" style={{ color: colors.brandPrimary }}>{hrQ.data.today?.absent ?? 0}</T>
                  <T variant="caption" color="onSurface">Absent</T>
                </View>
              </View>
            </Card>

            {/* 3-Tile Quick Actions matching 05-Dashboards.png */}
            <View style={{ gap: spacing.sm }}>
              <T variant="h3">Quick actions</T>
              <View style={{ flexDirection: "row", gap: spacing.sm }}>
                {[
                  { label: "Add employee", icon: "person-add-outline" },
                  { label: "Shifts", icon: "calendar-outline" },
                  { label: "Payroll", icon: "layers-outline" },
                ].map((qa) => (
                  <Pressable
                    key={qa.label}
                    onPress={() => router.push("/org-admin")}
                    style={({ pressed }) => ({
                      flex: 1,
                      backgroundColor: colors.surfaceSecondary,
                      borderColor: colors.border,
                      borderWidth: 1,
                      borderRadius: radius.md,
                      paddingVertical: spacing.md,
                      paddingHorizontal: spacing.xs,
                      alignItems: "center",
                      gap: 6,
                      opacity: pressed ? 0.8 : 1,
                    })}
                  >
                    <Ionicons name={qa.icon as any} size={22} color={colors.onSurface} />
                    <T variant="caption" color="onSurface" style={{ textAlign: "center" }}>{qa.label}</T>
                  </Pressable>
                ))}
              </View>
            </View>

            {/* Departments List with Aqua Mint Icon Tiles matching 05-Dashboards.png */}
            <Card style={{ gap: spacing.sm }}>
              <T variant="h3">Departments</T>
              {(hrQ.data.department_comparison ?? []).map((d: any) => (
                <View key={d.department} style={[styles.empRow, { borderBottomColor: colors.divider }]}>
                  <View style={{ width: 38, height: 38, borderRadius: 10, backgroundColor: colors.attendancePanel, alignItems: "center", justifyContent: "center" }}>
                    <Ionicons name="people-outline" size={18} color={colors.onSurface} />
                  </View>
                  <View style={{ flex: 1 }}>
                    <T variant="bodyMedium">{d.department}</T>
                    <T variant="caption" color="muted">
                      Present {d.present}/{d.total} · Absent {d.absent} · Leave {d.on_leave}
                    </T>
                  </View>
                  <T variant="bodyMedium" style={{ color: colors.brandPrimary }}>{d.attendance_percentage}%</T>
                  <Ionicons name="chevron-forward" size={16} color={colors.muted} />
                </View>
              ))}
            </Card>

            {/* Configurable Leave Approval Hierarchy */}
            <Card style={{ gap: spacing.sm }}>
              <T variant="h3">Leave Approval Hierarchy</T>
              <T variant="caption" color="muted">
                Current: {(hrQ.data.leave_workflow ?? []).join(" → ")}
              </T>
              <View style={{ flexDirection: "row", flexWrap: "wrap", gap: spacing.xs }}>
                {WORKFLOW_PRESETS.map((p) => {
                  const active = JSON.stringify(hrQ.data.leave_workflow) === JSON.stringify(p.stages);
                  return (
                    <Pressable
                      key={p.label}
                      onPress={() => updateWf.mutate(p.stages)}
                      style={[styles.chip, { backgroundColor: active ? colors.brandPrimary : colors.surfaceTertiary }]}
                    >
                      <T variant="caption" color={active ? "#FFFFFF" : "onSurface"}>{p.label}</T>
                    </Pressable>
                  );
                })}
              </View>
            </Card>

            {/* Report Export (Excel, CSV, Printable PDF/HTML) */}
            <Card style={{ gap: spacing.sm }}>
              <T variant="h3">Export Organization Reports</T>
              <View style={{ flexDirection: "row", flexWrap: "wrap", gap: spacing.xs }}>
                <Button small variant="secondary" title="Daily CSV" onPress={() => openExport("daily", "csv")} />
                <Button small variant="secondary" title="Weekly Excel (.xlsx)" onPress={() => openExport("weekly", "xlsx")} />
                <Button small variant="secondary" title="Monthly Excel (.xlsx)" onPress={() => openExport("monthly", "xlsx")} />
                <Button small variant="secondary" title="Printable PDF View" onPress={() => openExport("monthly", "html")} />
              </View>
            </Card>
          </>
        )}

        {/* ======================== PRINCIPAL / DIRECTOR VIEW ======================== */}
        {isPrincipal && principalQ.data && (
          <>
            <Card style={{ gap: spacing.md, backgroundColor: colors.attendancePanel, borderColor: colors.border }}>
              <View style={{ flexDirection: "row", alignItems: "center", justifyContent: "space-between", gap: spacing.sm }}>
                <View style={{ flex: 1 }}>
                  <T variant="caption" color="muted">Executive Institution Overview</T>
                  <T variant="h2" color="onSurface">{principalQ.data.organisation?.name || "Institution"}</T>
                </View>
                <View style={{ alignItems: "flex-end" }}>
                  <T variant="display" style={{ color: colors.brandPrimary, fontSize: 30 }}>
                    {principalQ.data.overall_attendance_percentage ?? 0}%
                  </T>
                  <T variant="caption" color="muted">Attendance</T>
                </View>
              </View>
              <View style={{ height: 8, borderRadius: radius.pill, backgroundColor: colors.surfaceSecondary, overflow: "hidden" }}>
                <View
                  style={{
                    height: "100%",
                    width: `${Math.max(0, Math.min(100, Number(principalQ.data.overall_attendance_percentage ?? 0)))}%`,
                    backgroundColor: colors.brandPrimary,
                    borderRadius: radius.pill,
                  }}
                />
              </View>
              <View style={styles.kpiRow}>
                {[
                  ["Employees", principalQ.data.total_employees ?? 0, colors.onSurface, colors.infoPanel],
                  ["Present", principalQ.data.today?.present ?? 0, colors.success, colors.mintPanel],
                  ["Absent", principalQ.data.today?.absent ?? 0, colors.error, colors.errorSoft],
                  ["On Leave", principalQ.data.today?.on_leave ?? 0, colors.warning, colors.amberPanel],
                  ["Pending", principalQ.data.pending_final_approvals ?? 0, colors.purple, colors.lavenderPanel],
                ].map(([lbl, val, tint, bg]) => (
                  <View key={lbl as string} style={[styles.kpiBox, { backgroundColor: bg as string, borderWidth: 1, borderColor: colors.border }]}>
                    <T variant="h3" style={{ color: tint as string }}>{val}</T>
                    <T variant="caption" color="muted">{lbl}</T>
                  </View>
                ))}
              </View>
              <View style={{ flexDirection: "row", flexWrap: "wrap", gap: spacing.xs }}>
                <Button small variant="secondary" title="Institution Excel" icon="download-outline" onPress={() => openExport("monthly", "xlsx")} />
                <Button small variant="secondary" title="Institution PDF View" icon="print-outline" onPress={() => openExport("monthly", "html")} />
              </View>
            </Card>

            <Card style={{ gap: spacing.sm }}>
              <T variant="h3">Department Performance</T>
              {(principalQ.data.department_stats ?? []).map((d: any) => {
                const pct = Math.max(0, Math.min(100, Number(d.attendance_percentage ?? 0)));
                return (
                  <View key={d.department} style={{ paddingVertical: spacing.sm, borderBottomWidth: StyleSheet.hairlineWidth, borderBottomColor: colors.divider, gap: 6 }}>
                    <View style={{ flexDirection: "row", alignItems: "center", justifyContent: "space-between", gap: spacing.sm }}>
                      <View style={{ flex: 1 }}>
                        <T variant="bodyMedium">{d.department}</T>
                        <T variant="caption" color="muted">
                          Present {d.present}/{d.total} · Absent {d.absent} · Late {d.late}
                        </T>
                      </View>
                      <T variant="h3" style={{ color: colors.brandPrimary }}>{pct}%</T>
                    </View>
                    <View style={{ height: 6, borderRadius: radius.pill, backgroundColor: colors.infoPanel, overflow: "hidden" }}>
                      <View style={{ height: "100%", width: `${pct}%`, backgroundColor: pct >= 80 ? colors.success : pct >= 60 ? colors.warning : colors.error, borderRadius: radius.pill }} />
                    </View>
                  </View>
                );
              })}
            </Card>

            <Card style={{ gap: spacing.sm }}>
              <T variant="h3">Monthly Attendance Trends</T>
              {(principalQ.data.monthly_trends ?? []).map((t: any) => (
                <View key={t.month} style={[styles.empRow, { borderBottomColor: colors.divider }]}>
                  <T variant="bodyMedium">{t.month}</T>
                  <T variant="caption" color="muted">
                    Present: {t.present_records} · Late: {t.late_records} · Leaves: {t.leave_records}
                  </T>
                </View>
              ))}
            </Card>
          </>
        )}
      </ScrollView>
    </View>
  );
}

const styles = StyleSheet.create({
  header: { flexDirection: "row", alignItems: "center", paddingHorizontal: spacing.lg, paddingBottom: spacing.sm, borderBottomWidth: StyleSheet.hairlineWidth },
  kpiRow: { flexDirection: "row", flexWrap: "wrap", gap: spacing.xs },
  kpiBox: { flex: 1, minWidth: 92, padding: spacing.sm, borderRadius: radius.md, alignItems: "center", gap: 2 },
  searchBox: { flexDirection: "row", alignItems: "center", gap: 8, paddingHorizontal: spacing.md, borderRadius: radius.md },
  chip: { paddingHorizontal: 10, paddingVertical: 6, borderRadius: radius.pill },
  empRow: { flexDirection: "row", alignItems: "center", justifyContent: "space-between", paddingVertical: spacing.sm, borderBottomWidth: StyleSheet.hairlineWidth, gap: spacing.sm },
});
