import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Redirect } from "expo-router";
import { useState } from "react";
import { Linking, Pressable, ScrollView, StyleSheet, View } from "react-native";
import { useSafeAreaInsets } from "react-native-safe-area-context";

import { API_BASE, api, buildAuthorizedUrl } from "@/src/api";
import { useAuth } from "@/src/auth";
import { StackHeader } from "@/src/components/StackHeader";
import { Button, Card, EmptyState, Field, Segmented, StatusBadge, T } from "@/src/components/ui";
import { radius, spacing, useTheme } from "@/src/theme";
import { useToast } from "@/src/toast";

type WpTab = "assets" | "helpdesk" | "tasks";

const ASSET_CATS = [
  ["laptop", "Laptop"],
  ["desktop", "Desktop"],
  ["mobile_phone", "Mobile"],
  ["tablet", "Tablet"],
  ["id_card", "ID Card"],
  ["access_card", "Access Card"],
  ["laboratory_equipment", "Lab Equip"],
  ["teaching_equipment", "Teaching Equip"],
  ["office_equipment", "Office Equip"],
  ["furniture", "Furniture"],
  ["vehicle", "Vehicle"],
  ["other", "Other"],
] as const;

const TICKET_CATS = [
  ["salary_query", "Salary"],
  ["attendance_issue", "Attendance"],
  ["leave_issue", "Leave"],
  ["it_support", "IT Support"],
  ["document_request", "Documents"],
  ["workplace_facilities", "Facilities"],
  ["asset_issue", "Asset Issue"],
  ["general_hr", "General HR"],
  ["confidential_grievance", "Confidential Grievance"],
] as const;

export default function WorkplaceHub() {
  const { user, ready } = useAuth();
  const { colors } = useTheme();
  const insets = useSafeAreaInsets();
  const toast = useToast();
  const qc = useQueryClient();

  const [tab, setTab] = useState<WpTab>("assets");

  const indQ = useQuery({
    queryKey: ["industry-cfg"],
    queryFn: () => api<any>("/org-admin/industry-config"),
    enabled: !!user,
  });
  const mods = indQ.data?.enabled_modules ?? { assets: true, helpdesk: true, tasks: true };
  const assetsOn = mods.assets !== false;
  const helpdeskOn = mods.helpdesk !== false;
  const tasksOn = mods.tasks !== false;

  const isAssetAdmin = !!user && ["org_admin", "hr_admin", "principal"].includes(user.role);
  const isHrAdmin = !!user && ["org_admin", "hr_admin", "principal"].includes(user.role);
  const isMgr = !!user && ["hod", "manager", "hr_admin", "org_admin", "principal"].includes(user.role);

  const empsQ = useQuery({
    queryKey: ["wp-emps"],
    queryFn: () => api<any[]>("/admin/employees"),
    enabled: !!user && (isAssetAdmin || isMgr),
  });

  // --- ASSETS STATE & QUERIES ---
  const assetsQ = useQuery({
    queryKey: ["wp-assets"],
    queryFn: () => api<any[]>("/assets"),
    enabled: !!user && assetsOn,
  });
  const assetSumQ = useQuery({
    queryKey: ["wp-asset-sum"],
    queryFn: () => api<any>("/assets/reports/summary"),
    enabled: !!user && assetsOn && isAssetAdmin,
  });
  const warrantyQ = useQuery({
    queryKey: ["wp-asset-warranty"],
    queryFn: () => api<any>("/assets/alerts/warranty?days=60"),
    enabled: !!user && assetsOn && isAssetAdmin,
  });

  const [aCode, setACode] = useState("");
  const [aName, setAName] = useState("");
  const [aCat, setACat] = useState<string>("laptop");
  const [aSerial, setASerial] = useState("");
  const [aVal, setAVal] = useState("65000");
  const [aWarranty, setAWarranty] = useState("2027-12-31");
  const [aCampus, setACampus] = useState("Main Campus");
  const [aDept, setADept] = useState("CSE");
  const [assignEmpId, setAssignEmpId] = useState("");

  const createAsset = useMutation({
    mutationFn: () =>
      api("/assets", {
        method: "POST",
        body: {
          asset_code: aCode.trim(),
          name: aName.trim(),
          category: aCat,
          serial_number: aSerial.trim(),
          purchase_value: Number(aVal) || 0,
          warranty_expiry: aWarranty.trim() || undefined,
          campus: aCampus.trim() || "Main Campus",
          department: aDept.trim() || "General",
        },
      }),
    onSuccess: () => {
      setACode("");
      setAName("");
      setASerial("");
      qc.invalidateQueries({ queryKey: ["wp-assets"] });
      qc.invalidateQueries({ queryKey: ["wp-asset-sum"] });
      toast("Asset registered");
    },
    onError: (e: any) => toast(e.message ?? "Could not register asset", "error"),
  });

  const assignAsset = useMutation({
    mutationFn: ({ assetId, userId }: { assetId: string; userId: string }) =>
      api(`/assets/${assetId}/assign`, { method: "POST", body: { user_id: userId } }),
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ["wp-assets"] });
      qc.invalidateQueries({ queryKey: ["wp-asset-sum"] });
      toast("Asset assigned to employee");
    },
    onError: (e: any) => toast(e.message ?? "Assign failed", "error"),
  });

  const ackAsset = useMutation({
    mutationFn: (assetId: string) => api(`/assets/${assetId}/acknowledge`, { method: "POST" }),
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ["wp-assets"] });
      toast("Asset receipt acknowledged");
    },
    onError: (e: any) => toast(e.message ?? "Acknowledgement failed", "error"),
  });

  const returnAsset = useMutation({
    mutationFn: (assetId: string) => api(`/assets/${assetId}/return`, { method: "POST", body: { condition: "good" } }),
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ["wp-assets"] });
      qc.invalidateQueries({ queryKey: ["wp-asset-sum"] });
      toast("Asset marked returned");
    },
    onError: (e: any) => toast(e.message ?? "Return failed", "error"),
  });

  // --- HELPDESK STATE & QUERIES ---
  const ticketsQ = useQuery({
    queryKey: ["wp-tickets"],
    queryFn: () => api<any[]>("/helpdesk/tickets"),
    enabled: !!user && helpdeskOn,
  });
  const hdDashQ = useQuery({
    queryKey: ["wp-hd-dash"],
    queryFn: () => api<any>("/helpdesk/dashboard"),
    enabled: !!user && helpdeskOn && isHrAdmin,
  });

  const [tCat, setTCat] = useState<string>("general_hr");
  const [tPrio, setTPrio] = useState<"low" | "medium" | "high" | "urgent">("medium");
  const [tSub, setTSub] = useState("");
  const [tDesc, setTDesc] = useState("");
  const [tReply, setTReply] = useState("");

  const createTicket = useMutation({
    mutationFn: () =>
      api("/helpdesk/tickets", {
        method: "POST",
        body: { category: tCat, priority: tPrio, subject: tSub.trim(), description: tDesc.trim() },
      }),
    onSuccess: () => {
      setTSub("");
      setTDesc("");
      qc.invalidateQueries({ queryKey: ["wp-tickets"] });
      qc.invalidateQueries({ queryKey: ["wp-hd-dash"] });
      toast("Support ticket created");
    },
    onError: (e: any) => toast(e.message ?? "Could not create ticket", "error"),
  });

  const updateTicketStatus = useMutation({
    mutationFn: ({ id, status }: { id: string; status: string }) =>
      api(`/helpdesk/tickets/${id}/status`, { method: "PATCH", body: { status } }),
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ["wp-tickets"] });
      qc.invalidateQueries({ queryKey: ["wp-hd-dash"] });
      toast("Ticket status updated");
    },
    onError: (e: any) => toast(e.message ?? "Update failed", "error"),
  });

  const replyTicket = useMutation({
    mutationFn: ({ id, message }: { id: string; message: string }) =>
      api(`/helpdesk/tickets/${id}/comments`, { method: "POST", body: { message } }),
    onSuccess: () => {
      setTReply("");
      qc.invalidateQueries({ queryKey: ["wp-tickets"] });
      toast("Reply posted");
    },
    onError: (e: any) => toast(e.message ?? "Could not post reply", "error"),
  });

  // --- TASKS STATE & QUERIES ---
  const tasksQ = useQuery({
    queryKey: ["wp-tasks"],
    queryFn: () => api<any[]>("/tasks"),
    enabled: !!user && tasksOn,
  });
  const taskRepQ = useQuery({
    queryKey: ["wp-task-rep"],
    queryFn: () => api<any>("/tasks/reports/overview"),
    enabled: !!user && tasksOn && isMgr,
  });

  const [tkTitle, setTkTitle] = useState("");
  const [tkDesc, setTkDesc] = useState("");
  const [tkStart, setTkStart] = useState(() => new Date().toISOString().slice(0, 10));
  const [tkDue, setTkDue] = useState(() => new Date(Date.now() + 7 * 86400000).toISOString().slice(0, 10));
  const [tkPrio, setTkPrio] = useState<"low" | "medium" | "high" | "urgent">("medium");
  const [tkRecur, setTkRecur] = useState<"none" | "daily" | "weekly" | "monthly">("none");
  const [tkSubtask, setTkSubtask] = useState("");
  const [tkAssignee, setTkAssignee] = useState("");

  const createTask = useMutation({
    mutationFn: () =>
      api("/tasks", {
        method: "POST",
        body: {
          title: tkTitle.trim(),
          description: tkDesc.trim(),
          assignment_type: "individual",
          assignee_ids: tkAssignee ? [tkAssignee] : [user?.id],
          department: user?.department || "General",
          start_date: tkStart,
          deadline: tkDue,
          priority: tkPrio,
          recurrence: tkRecur,
          subtasks: tkSubtask.trim() ? [{ title: tkSubtask.trim(), done: false }] : [],
        },
      }),
    onSuccess: () => {
      setTkTitle("");
      setTkDesc("");
      setTkSubtask("");
      qc.invalidateQueries({ queryKey: ["wp-tasks"] });
      qc.invalidateQueries({ queryKey: ["wp-task-rep"] });
      toast("Task created");
    },
    onError: (e: any) => toast(e.message ?? "Could not create task", "error"),
  });

  const patchTask = useMutation({
    mutationFn: ({ id, body }: { id: string; body: any }) =>
      api(`/tasks/${id}`, { method: "PATCH", body }),
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ["wp-tasks"] });
      qc.invalidateQueries({ queryKey: ["wp-task-rep"] });
      toast("Task updated");
    },
    onError: (e: any) => toast(e.message ?? "Task update failed", "error"),
  });

  if (!ready) return null;
  if (!user) return <Redirect href="/login" />;

  const tabOptions: { key: WpTab; label: string }[] = [
    ...(assetsOn ? [{ key: "assets" as const, label: "Assets" }] : []),
    ...(helpdeskOn ? [{ key: "helpdesk" as const, label: "HR Helpdesk" }] : []),
    ...(tasksOn ? [{ key: "tasks" as const, label: "Tasks" }] : []),
  ];

  return (
    <View style={{ flex: 1, backgroundColor: colors.surface }} testID="workplace-hub">
      <StackHeader title="Workplace & Operations" />
      <ScrollView contentContainerStyle={{ padding: spacing.lg, gap: spacing.lg, paddingBottom: insets.bottom + spacing.xl, maxWidth: 980, width: "100%", alignSelf: "center" }}>
        {tabOptions.length === 0 ? (
          <EmptyState
            icon="briefcase-outline"
            title="Workplace Modules Disabled"
            subtitle="Enable Assets, HR Helpdesk, or Tasks in Organisation Admin → Org & Methods."
          />
        ) : (
          <>
            <Segmented testID="workplace-tabs" value={tab} onChange={setTab} options={tabOptions} />

            {/* MODULE 1: EMPLOYEE ASSET MANAGEMENT */}
            {tab === "assets" && assetsOn && (
              <View style={{ gap: spacing.lg }}>
                {isAssetAdmin && (
                  <Card style={{ gap: spacing.sm }}>
                    <View style={{ flexDirection: "row", justifyContent: "space-between", alignItems: "center", flexWrap: "wrap", gap: spacing.sm }}>
                      <T variant="h3">Asset Inventory Overview</T>
                      <Button
                        small
                        variant="secondary"
                        icon="download-outline"
                        title="Export Assets CSV"
                        onPress={async () => {
                          const url = await buildAuthorizedUrl(`${API_BASE}/assets/reports/export`, "hr_report");
                          if (url) Linking.openURL(url);
                        }}
                      />
                    </View>
                    <View style={styles.rowWrap}>
                      {[
                        ["Total", assetSumQ.data?.total_assets ?? 0],
                        ["Assigned", assetSumQ.data?.by_status?.assigned ?? 0],
                        ["Available", assetSumQ.data?.by_status?.available ?? 0],
                        ["Warranty Alerts", warrantyQ.data?.count ?? 0],
                      ].map(([lbl, val]) => (
                        <View key={String(lbl)} style={[styles.kpi, { backgroundColor: colors.surfaceSecondary }]}>
                          <T variant="h3">{val}</T>
                          <T variant="caption" color="muted">{lbl}</T>
                        </View>
                      ))}
                    </View>
                  </Card>
                )}

                {isAssetAdmin && (
                  <Card style={{ gap: spacing.sm }} testID="asset-register-card">
                    <T variant="h3">Register New Asset</T>
                    <View style={styles.rowWrap}>
                      {ASSET_CATS.map(([k, lbl]) => (
                        <Pressable key={k} onPress={() => setACat(k)} style={[styles.pill, { backgroundColor: aCat === k ? colors.brandPrimary : colors.surfaceSecondary }]}>
                          <T variant="caption" color={aCat === k ? "#FFFFFF" : "onSurface"}>{lbl}</T>
                        </Pressable>
                      ))}
                    </View>
                    <View style={styles.rowWrap}>
                      <View style={{ flex: 1, minWidth: 130 }}><Field label="Unique Asset ID" value={aCode} onChangeText={setACode} placeholder="AST-LP-001" /></View>
                      <View style={{ flex: 2, minWidth: 160 }}><Field label="Asset Name" value={aName} onChangeText={setAName} placeholder="Dell Latitude 5440" /></View>
                    </View>
                    <View style={styles.rowWrap}>
                      <View style={{ flex: 1, minWidth: 130 }}><Field label="Serial Number" value={aSerial} onChangeText={setASerial} placeholder="SN-987654" /></View>
                      <View style={{ flex: 1, minWidth: 110 }}><Field label="Value (₹)" value={aVal} onChangeText={setAVal} /></View>
                      <View style={{ flex: 1, minWidth: 130 }}><Field label="Warranty Expiry" value={aWarranty} onChangeText={setAWarranty} /></View>
                    </View>
                    <View style={styles.rowWrap}>
                      <View style={{ flex: 1, minWidth: 130 }}><Field label="Campus" value={aCampus} onChangeText={setACampus} /></View>
                      <View style={{ flex: 1, minWidth: 130 }}><Field label="Department" value={aDept} onChangeText={setADept} /></View>
                    </View>
                    <Button small title="Register Asset" disabled={aCode.trim().length < 2 || aName.trim().length < 2} loading={createAsset.isPending} onPress={() => createAsset.mutate()} />
                  </Card>
                )}

                {isAssetAdmin && (empsQ.data ?? []).length > 0 && (
                  <Card style={{ gap: spacing.xs }}>
                    <T variant="label">Target Employee for Quick Assignment</T>
                    <View style={styles.rowWrap}>
                      {(empsQ.data ?? []).slice(0, 10).map((e: any) => {
                        const sel = (assignEmpId || empsQ.data?.[0]?.id) === e.id;
                        return (
                          <Pressable key={e.id} onPress={() => setAssignEmpId(e.id)} style={[styles.pill, { backgroundColor: sel ? colors.brandPrimary : colors.surfaceSecondary }]}>
                            <T variant="caption" color={sel ? "#FFFFFF" : "onSurface"}>{e.name} ({e.employee_code})</T>
                          </Pressable>
                        );
                      })}
                    </View>
                  </Card>
                )}

                <Card style={{ gap: spacing.sm }} testID="asset-list-card">
                  <T variant="h3">Assets ({(assetsQ.data ?? []).length})</T>
                  {(assetsQ.data ?? []).length === 0 ? (
                    <T variant="caption" color="muted">No assets found.</T>
                  ) : (
                    (assetsQ.data ?? []).map((a: any) => (
                      <View key={a.id} style={[styles.itemRow, { borderBottomColor: colors.divider, flexWrap: "wrap" }]}>
                        <View style={{ flex: 1, minWidth: 200 }}>
                          <T variant="bodyMedium">{a.asset_code} · {a.name} ({a.category})</T>
                          <T variant="caption" color="muted">
                            {a.campus} · {a.department} · Cond: {a.condition}
                            {a.assigned_to_name ? ` · Assigned: ${a.assigned_to_name} (${a.acknowledgement_status ?? "pending"})` : ""}
                          </T>
                        </View>
                        <View style={{ flexDirection: "row", gap: 6, alignItems: "center", flexWrap: "wrap" }}>
                          <StatusBadge status={a.status} />
                          {isAssetAdmin && a.status === "available" && (empsQ.data ?? []).length > 0 && (
                            <Button
                              small
                              title="Assign"
                              onPress={() => assignAsset.mutate({ assetId: a.id, userId: assignEmpId || empsQ.data?.[0]?.id })}
                            />
                          )}
                          {a.assigned_to === user.id && a.acknowledgement_status !== "acknowledged" && (
                            <Button small title="Acknowledge" onPress={() => ackAsset.mutate(a.id)} />
                          )}
                          {isAssetAdmin && a.status === "assigned" && (
                            <Button small variant="secondary" title="Return" onPress={() => returnAsset.mutate(a.id)} />
                          )}
                        </View>
                      </View>
                    ))
                  )}
                </Card>
              </View>
            )}

            {/* MODULE 2: HR HELPDESK */}
            {tab === "helpdesk" && helpdeskOn && (
              <View style={{ gap: spacing.lg }}>
                {isHrAdmin && (
                  <Card style={{ gap: spacing.sm }}>
                    <T variant="h3">HR Support Dashboard</T>
                    <View style={styles.rowWrap}>
                      {[
                        ["Total", hdDashQ.data?.total_tickets ?? 0],
                        ["Open", hdDashQ.data?.open_count ?? 0],
                        ["Overdue SLA", hdDashQ.data?.overdue_sla_count ?? 0],
                        ["Escalated", hdDashQ.data?.escalated_count ?? 0],
                      ].map(([lbl, val]) => (
                        <View key={String(lbl)} style={[styles.kpi, { backgroundColor: colors.surfaceSecondary }]}>
                          <T variant="h3">{val}</T>
                          <T variant="caption" color="muted">{lbl}</T>
                        </View>
                      ))}
                    </View>
                  </Card>
                )}

                <Card style={{ gap: spacing.sm }} testID="helpdesk-create-card">
                  <T variant="h3">Raise Support Ticket</T>
                  <View style={styles.rowWrap}>
                    {TICKET_CATS.map(([k, lbl]) => (
                      <Pressable key={k} onPress={() => setTCat(k)} style={[styles.pill, { backgroundColor: tCat === k ? colors.brandPrimary : colors.surfaceSecondary }]}>
                        <T variant="caption" color={tCat === k ? "#FFFFFF" : "onSurface"}>{lbl}</T>
                      </Pressable>
                    ))}
                  </View>
                  {tCat === "confidential_grievance" && (
                    <T variant="caption" color="warning">
                      Confidential Privacy Notice: This grievance is strictly restricted to HR / Organisation Admin and is hidden from reporting managers and HODs.
                    </T>
                  )}
                  <View style={styles.rowWrap}>
                    {(["low", "medium", "high", "urgent"] as const).map((pr) => (
                      <Pressable key={pr} onPress={() => setTPrio(pr)} style={[styles.pill, { backgroundColor: tPrio === pr ? colors.brandPrimary : colors.surfaceSecondary }]}>
                        <T variant="caption" color={tPrio === pr ? "#FFFFFF" : "onSurface"}>{pr.toUpperCase()}</T>
                      </Pressable>
                    ))}
                  </View>
                  <Field label="Subject" value={tSub} onChangeText={setTSub} placeholder="Brief summary of your request" />
                  <Field label="Description" value={tDesc} onChangeText={setTDesc} placeholder="Provide relevant details..." multiline />
                  <Button small title="Submit Ticket" disabled={tSub.trim().length < 3 || tDesc.trim().length < 5} loading={createTicket.isPending} onPress={() => createTicket.mutate()} />
                </Card>

                <Card style={{ gap: spacing.sm }} testID="helpdesk-list-card">
                  <T variant="h3">Support Tickets ({(ticketsQ.data ?? []).length})</T>
                  {(ticketsQ.data ?? []).length === 0 ? (
                    <T variant="caption" color="muted">No support tickets yet.</T>
                  ) : (
                    (ticketsQ.data ?? []).map((t: any) => (
                      <View key={t.id} style={[styles.itemRow, { borderBottomColor: colors.divider, flexDirection: "column", alignItems: "stretch" }]}>
                        <View style={{ flexDirection: "row", justifyContent: "space-between", alignItems: "center", gap: spacing.sm }}>
                          <View style={{ flex: 1 }}>
                            <T variant="bodyMedium">{t.ticket_number} · {t.subject}</T>
                            <T variant="caption" color="muted">
                              {t.category} · Priority: {t.priority} · By: {t.created_by_name} · Comments: {(t.comments ?? []).length}
                            </T>
                          </View>
                          <StatusBadge status={t.status} />
                        </View>
                        <View style={{ flexDirection: "row", gap: 6, flexWrap: "wrap", alignItems: "center" }}>
                          {isHrAdmin && t.status !== "resolved" && t.status !== "closed" && (
                            <Button small title="Mark Resolved" onPress={() => updateTicketStatus.mutate({ id: t.id, status: "resolved" })} />
                          )}
                          {t.status === "resolved" && (
                            <Button small variant="secondary" title="Close Ticket" onPress={() => updateTicketStatus.mutate({ id: t.id, status: "closed" })} />
                          )}
                          <Button
                            small
                            variant="secondary"
                            title="Add Reply"
                            onPress={() => replyTicket.mutate({ id: t.id, message: tReply.trim() || "Follow-up noted" })}
                          />
                        </View>
                      </View>
                    ))
                  )}
                  <Field label="Quick Reply Message" value={tReply} onChangeText={setTReply} placeholder="Type a comment and tap Add Reply on a ticket" />
                </Card>
              </View>
            )}

            {/* MODULE 3: TASK & WORK MANAGEMENT */}
            {tab === "tasks" && tasksOn && (
              <View style={{ gap: spacing.lg }}>
                {isMgr && (
                  <Card style={{ gap: spacing.sm }}>
                    <T variant="h3">Department &amp; Workload Overview</T>
                    <View style={styles.rowWrap}>
                      {[
                        ["Total Tasks", taskRepQ.data?.total_tasks ?? 0],
                        ["Overdue", taskRepQ.data?.overdue_tasks ?? 0],
                        ["Active Staff", (taskRepQ.data?.employee_workload ?? []).length],
                      ].map(([lbl, val]) => (
                        <View key={String(lbl)} style={[styles.kpi, { backgroundColor: colors.surfaceSecondary }]}>
                          <T variant="h3">{val}</T>
                          <T variant="caption" color="muted">{lbl}</T>
                        </View>
                      ))}
                    </View>
                  </Card>
                )}

                <Card style={{ gap: spacing.sm }} testID="task-create-card">
                  <T variant="h3">Create Task</T>
                  <Field label="Task Title" value={tkTitle} onChangeText={setTkTitle} placeholder="Prepare NBA Accreditation Report" />
                  <Field label="Description" value={tkDesc} onChangeText={setTkDesc} placeholder="Key deliverables and references" multiline />
                  <Field label="Initial Subtask (Optional)" value={tkSubtask} onChangeText={setTkSubtask} placeholder="Collect department syllabus PDFs" />
                  <View style={styles.rowWrap}>
                    <View style={{ flex: 1, minWidth: 130 }}><Field label="Start Date" value={tkStart} onChangeText={setTkStart} /></View>
                    <View style={{ flex: 1, minWidth: 130 }}><Field label="Deadline" value={tkDue} onChangeText={setTkDue} /></View>
                  </View>
                  <View style={styles.rowWrap}>
                    {(["low", "medium", "high", "urgent"] as const).map((pr) => (
                      <Pressable key={pr} onPress={() => setTkPrio(pr)} style={[styles.pill, { backgroundColor: tkPrio === pr ? colors.brandPrimary : colors.surfaceSecondary }]}>
                        <T variant="caption" color={tkPrio === pr ? "#FFFFFF" : "onSurface"}>{pr.toUpperCase()}</T>
                      </Pressable>
                    ))}
                    {(["none", "daily", "weekly", "monthly"] as const).map((rc) => (
                      <Pressable key={rc} onPress={() => setTkRecur(rc)} style={[styles.pill, { backgroundColor: tkRecur === rc ? colors.brandTertiary : colors.surfaceSecondary }]}>
                        <T variant="caption" color={tkRecur === rc ? "brandPrimary" : "muted"}>Repeat: {rc}</T>
                      </Pressable>
                    ))}
                  </View>
                  {isMgr && (empsQ.data ?? []).length > 0 && (
                    <View style={styles.rowWrap}>
                      {(empsQ.data ?? []).slice(0, 8).map((e: any) => {
                        const sel = tkAssignee === e.id;
                        return (
                          <Pressable key={e.id} onPress={() => setTkAssignee(sel ? "" : e.id)} style={[styles.pill, { backgroundColor: sel ? colors.brandPrimary : colors.surfaceSecondary }]}>
                            <T variant="caption" color={sel ? "#FFFFFF" : "onSurface"}>{e.name}</T>
                          </Pressable>
                        );
                      })}
                    </View>
                  )}
                  <Button small title="Create Task" disabled={tkTitle.trim().length < 2} loading={createTask.isPending} onPress={() => createTask.mutate()} />
                </Card>

                <Card style={{ gap: spacing.sm }} testID="task-list-card">
                  <T variant="h3">Tasks ({(tasksQ.data ?? []).length})</T>
                  {(tasksQ.data ?? []).length === 0 ? (
                    <T variant="caption" color="muted">No tasks assigned yet.</T>
                  ) : (
                    (tasksQ.data ?? []).map((tk: any) => (
                      <View key={tk.id} style={[styles.itemRow, { borderBottomColor: colors.divider, flexWrap: "wrap" }]}>
                        <View style={{ flex: 1, minWidth: 200 }}>
                          <T variant="bodyMedium">{tk.title} ({tk.progress_pct ?? 0}%)</T>
                          <T variant="caption" color="muted">
                            Due {tk.deadline} · {tk.priority} · Assignees: {(tk.assignee_names ?? []).join(", ")}
                          </T>
                        </View>
                        <View style={{ flexDirection: "row", gap: 6, alignItems: "center", flexWrap: "wrap" }}>
                          <StatusBadge status={tk.status} />
                          {tk.status === "pending" && (
                            <Button small variant="secondary" title="Start" onPress={() => patchTask.mutate({ id: tk.id, body: { status: "in_progress", progress_pct: 50 } })} />
                          )}
                          {tk.status !== "completed" && tk.status !== "confirmed" && (
                            <Button small title="Complete" onPress={() => patchTask.mutate({ id: tk.id, body: { status: "completed", progress_pct: 100 } })} />
                          )}
                          {isMgr && tk.status === "completed" && (
                            <Button small title="Confirm" onPress={() => patchTask.mutate({ id: tk.id, body: { status: "confirmed" } })} />
                          )}
                        </View>
                      </View>
                    ))
                  )}
                </Card>
              </View>
            )}
          </>
        )}
      </ScrollView>
    </View>
  );
}

const styles = StyleSheet.create({
  rowWrap: { flexDirection: "row", flexWrap: "wrap", gap: spacing.xs, alignItems: "center" },
  kpi: { padding: spacing.md, borderRadius: radius.md, minWidth: 110, gap: 2 },
  pill: { paddingHorizontal: spacing.sm + 2, paddingVertical: 6, borderRadius: radius.pill },
  itemRow: { flexDirection: "row", alignItems: "center", justifyContent: "space-between", gap: spacing.sm, paddingVertical: spacing.sm, borderBottomWidth: 1 },
});
