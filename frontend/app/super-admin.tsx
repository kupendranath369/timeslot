import { Ionicons } from "@react-native-vector-icons/ionicons";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Redirect, router } from "expo-router";
import { useState } from "react";
import { Pressable, RefreshControl, ScrollView, StyleSheet, View } from "react-native";
import { useSafeAreaInsets } from "react-native-safe-area-context";

import { api } from "@/src/api";
import { useAuth } from "@/src/auth";
import { Button, Card, Field, Segmented, StatusBadge, T } from "@/src/components/ui";
import { fmtDate } from "@/src/format";
import { radius, spacing, useTheme } from "@/src/theme";
import { useToast } from "@/src/toast";

const PLANS = ["starter", "growth", "enterprise", "campus"] as const;

export default function SuperAdminPortal() {
  const { user, ready, logout } = useAuth();
  const { colors } = useTheme();
  const insets = useSafeAreaInsets();
  const qc = useQueryClient();
  const toast = useToast();
  const [tab, setTab] = useState<"orgs" | "health" | "tickets" | "audit">("orgs");
  const [filter, setFilter] = useState<"all" | "pending" | "active" | "suspended">("all");
  const [annTitle, setAnnTitle] = useState("");
  const [annBody, setAnnBody] = useState("");

  const overview = useQuery({
    queryKey: ["sa-overview"],
    queryFn: () => api<any>("/super-admin/overview"),
    enabled: user?.role === "super_admin",
  });
  const orgs = useQuery({
    queryKey: ["sa-orgs", filter],
    queryFn: () => api<any[]>(`/super-admin/organisations${filter === "all" ? "" : `?status=${filter}`}`),
    enabled: user?.role === "super_admin",
  });
  const healthQ = useQuery({
    queryKey: ["sa-health"],
    queryFn: () => api<any>("/super-admin/health"),
    enabled: user?.role === "super_admin" && tab === "health",
  });
  const ticketsQ = useQuery({
    queryKey: ["sa-tickets"],
    queryFn: () => api<any[]>("/super-admin/tickets"),
    enabled: user?.role === "super_admin" && tab === "tickets",
  });
  const audit = useQuery({
    queryKey: ["sa-audit"],
    queryFn: () => api<any[]>("/super-admin/audit-logs?limit=40"),
    enabled: user?.role === "super_admin" && tab === "audit",
  });

  const postAnn = useMutation({
    mutationFn: () => api("/super-admin/announcements", { method: "POST", body: { title: annTitle, body: annBody } }),
    onSuccess: () => {
      setAnnTitle("");
      setAnnBody("");
      toast("Platform announcement published");
    },
  });

  const resolveTicket = useMutation({
    mutationFn: (tid: string) => api(`/super-admin/tickets/${tid}`, { method: "PATCH", body: { status: "resolved", response: "Resolved by Clock-In Support" } }),
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ["sa-tickets"] });
      qc.invalidateQueries({ queryKey: ["sa-overview"] });
      toast("Ticket marked resolved");
    },
  });

  const updateOrg = useMutation({
    mutationFn: ({ id, body }: { id: string; body: any }) =>
      api(`/super-admin/organisations/${id}`, { method: "PATCH", body }),
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ["sa-overview"] });
      qc.invalidateQueries({ queryKey: ["sa-orgs"] });
      qc.invalidateQueries({ queryKey: ["sa-audit"] });
      toast("Organisation updated");
    },
    onError: (e: any) => toast(e.message ?? "Update failed", "error"),
  });

  if (!ready) return null;
  if (!user) return <Redirect href="/login" />;
  if (user.role !== "super_admin") return <Redirect href="/(tabs)" />;

  const ov = overview.data;

  return (
    <View style={{ flex: 1, backgroundColor: colors.surface }} testID="super-admin-portal">
      <View
        style={[
          styles.header,
          { paddingTop: insets.top + spacing.md, backgroundColor: colors.brandPrimary },
        ]}
      >
        <View style={{ flex: 1 }}>
          <T variant="caption" color="#FFFFFF" style={{ opacity: 0.8 }}>
            CLOCK-iN PLATFORM OWNER
          </T>
          <T variant="title" color="#FFFFFF">
            Super Admin Portal
          </T>
        </View>
        <Pressable
          onPress={async () => {
            await logout();
            router.replace("/login");
          }}
          style={styles.logoutBtn}
        >
          <Ionicons name="log-out-outline" size={18} color="#FFFFFF" />
          <T variant="caption" color="#FFFFFF">
            Sign out
          </T>
        </Pressable>
      </View>

      <ScrollView
        contentContainerStyle={{
          padding: spacing.lg,
          gap: spacing.lg,
          paddingBottom: insets.bottom + spacing.xl,
          maxWidth: 1100,
          width: "100%",
          alignSelf: "center",
        }}
        refreshControl={
          <RefreshControl
            refreshing={overview.isRefetching || orgs.isRefetching}
            onRefresh={() => {
              overview.refetch();
              orgs.refetch();
            }}
          />
        }
      >
        {/* Platform KPI Grid */}
        <View style={styles.kpiGrid}>
          {[
            { label: "Organisations", value: ov?.total_organisations ?? 0, icon: "business-outline" },
            { label: "Pending Approval", value: ov?.organisations_by_status?.pending ?? 0, icon: "hourglass-outline" },
            { label: "Active Employees", value: ov?.active_employees ?? 0, icon: "people-outline" },
            { label: "Est. MRR (USD)", value: `$${ov?.estimated_mrr_usd ?? 0}`, icon: "cash-outline" },
            { label: "Open Tickets", value: ov?.open_support_tickets ?? 0, icon: "help-buoy-outline" },
          ].map((k) => (
            <Card key={k.label} style={styles.kpiCard}>
              <Ionicons name={k.icon as any} size={20} color={colors.brandSecondary} />
              <T variant="display" style={{ marginTop: 4 }}>{k.value}</T>
              <T variant="caption" color="muted">{k.label}</T>
            </Card>
          ))}
        </View>

        <Segmented
          testID="super-admin-tabs"
          value={tab}
          onChange={setTab}
          options={[
            { key: "orgs", label: "Orgs" },
            { key: "health", label: "Health" },
            { key: "tickets", label: "Tickets" },
            { key: "audit", label: "Audit" },
          ]}
        />

        {tab === "orgs" ? (
          <View style={{ gap: spacing.md }}>
            <View style={styles.filterRow}>
              {(["all", "pending", "active", "suspended"] as const).map((f) => (
                <Pressable
                  key={f}
                  onPress={() => setFilter(f)}
                  style={[
                    styles.filterChip,
                    { backgroundColor: filter === f ? colors.brandPrimary : colors.surfaceSecondary },
                  ]}
                >
                  <T variant="caption" color={filter === f ? "#FFFFFF" : "onSurface"}>
                    {f.toUpperCase()}
                  </T>
                </Pressable>
              ))}
            </View>

            {(orgs.data ?? []).map((o) => (
              <Card key={o.id} style={{ gap: spacing.sm }}>
                <View style={styles.orgTop}>
                  <View style={{ flex: 1 }}>
                    <T variant="h3">{o.name}</T>
                    <T variant="caption" color="muted">
                      {o.category} · ID: {o.id} · Code: {o.joining_code}
                    </T>
                    <T variant="caption" color="muted">
                      {o.official_email} · {o.contact_number} · {o.employee_count ?? 0} employees
                    </T>
                  </View>
                  <StatusBadge status={o.status} />
                </View>

                <View style={styles.planRow}>
                  <T variant="caption" color="muted">Plan:</T>
                  {PLANS.map((p) => {
                    const active = o.subscription?.plan === p;
                    return (
                      <Pressable
                        key={p}
                        onPress={() => updateOrg.mutate({ id: o.id, body: { plan: p } })}
                        style={[
                          styles.planChip,
                          { backgroundColor: active ? colors.brandTertiary : colors.surfaceSecondary },
                        ]}
                      >
                        <T variant="caption" color={active ? "brandPrimary" : "muted"}>
                          {p}
                        </T>
                      </Pressable>
                    );
                  })}
                </View>

                <View style={styles.actions}>
                  {o.status !== "active" && (
                    <Button
                      title="Activate Organisation"
                      small
                      icon="checkmark-circle-outline"
                      onPress={() => updateOrg.mutate({ id: o.id, body: { status: "active", subscription_status: "active" } })}
                    />
                  )}
                  {o.status === "active" && (
                    <Button
                      title="Suspend"
                      small
                      variant="secondary"
                      icon="pause-circle-outline"
                      onPress={() => updateOrg.mutate({ id: o.id, body: { status: "suspended" } })}
                    />
                  )}
                  {o.status === "pending" && (
                    <Button
                      title="Reject"
                      small
                      variant="ghost"
                      onPress={() => updateOrg.mutate({ id: o.id, body: { status: "rejected" } })}
                    />
                  )}
                </View>
              </Card>
            ))}
          </View>
        ) : tab === "health" ? (
          <View style={{ gap: spacing.md }}>
            <Card style={{ gap: spacing.sm }}>
              <T variant="h3">Server, API &amp; Database Health</T>
              <T variant="body">API Status: {healthQ.data?.api_status ?? "checking..."}</T>
              <T variant="body">Database: {healthQ.data?.database_status ?? "checking..."} ({healthQ.data?.collections ?? 0} collections, {healthQ.data?.objects ?? 0} documents)</T>
              <T variant="body">Storage Used: {healthQ.data?.data_size_kb ?? 0} KB data / {healthQ.data?.storage_size_kb ?? 0} KB allocated</T>
              <T variant="body">Latest Backup: {healthQ.data?.latest_backup ?? "—"}</T>
            </Card>
            <Card style={{ gap: spacing.sm }}>
              <T variant="h3">Platform-Wide Announcement</T>
              <Field label="Title" value={annTitle} onChangeText={setAnnTitle} placeholder="e.g. Scheduled Maintenance Notice" />
              <Field label="Message" value={annBody} onChangeText={setAnnBody} placeholder="Announcement details..." multiline />
              <Button title="Publish Platform Notice" disabled={!annTitle.trim() || !annBody.trim()} loading={postAnn.isPending} onPress={() => postAnn.mutate()} />
            </Card>
          </View>
        ) : tab === "tickets" ? (
          <View style={{ gap: spacing.sm }}>
            {(ticketsQ.data ?? []).length === 0 ? (
              <Card><T variant="body" color="muted">No support tickets yet.</T></Card>
            ) : (
              (ticketsQ.data ?? []).map((t) => (
                <Card key={t.id} style={{ gap: 6 }}>
                  <View style={styles.orgTop}>
                    <View style={{ flex: 1 }}>
                      <T variant="bodyMedium">{t.subject}</T>
                      <T variant="caption" color="muted">{t.user_name} ({t.user_email}) · Org: {t.org_id}</T>
                    </View>
                    <StatusBadge status={t.status} />
                  </View>
                  <T variant="body" color="onSurfaceTertiary">{t.message}</T>
                  {t.status !== "resolved" && (
                    <Button small title="Mark Resolved" onPress={() => resolveTicket.mutate(t.id)} />
                  )}
                </Card>
              ))
            )}
          </View>
        ) : (
          <View style={{ gap: spacing.sm }}>
            {(audit.data ?? []).map((a) => (
              <Card key={a.id} style={{ gap: 2 }}>
                <View style={styles.orgTop}>
                  <T variant="bodyMedium">{a.action}</T>
                  <T variant="caption" color="muted">{fmtDate(a.created_at)}</T>
                </View>
                <T variant="caption" color="muted">
                  Org: {a.org_id || "platform"} · Entity: {a.entity_type} ({a.entity_id})
                </T>
              </Card>
            ))}
          </View>
        )}
      </ScrollView>
    </View>
  );
}

const styles = StyleSheet.create({
  header: {
    flexDirection: "row",
    alignItems: "center",
    paddingHorizontal: spacing.lg,
    paddingBottom: spacing.lg,
    gap: spacing.md,
  },
  logoutBtn: {
    flexDirection: "row",
    alignItems: "center",
    gap: 6,
    paddingHorizontal: 12,
    paddingVertical: 8,
    borderRadius: radius.pill,
    backgroundColor: "rgba(255,255,255,0.16)",
  },
  kpiGrid: { flexDirection: "row", flexWrap: "wrap", gap: spacing.sm },
  kpiCard: { flex: 1, minWidth: 150, gap: 2 },
  filterRow: { flexDirection: "row", flexWrap: "wrap", gap: spacing.xs },
  filterChip: { paddingHorizontal: spacing.md, paddingVertical: spacing.xs, borderRadius: radius.pill },
  orgTop: { flexDirection: "row", justifyContent: "space-between", alignItems: "flex-start", gap: spacing.sm },
  planRow: { flexDirection: "row", flexWrap: "wrap", alignItems: "center", gap: spacing.xs },
  planChip: { paddingHorizontal: 10, paddingVertical: 4, borderRadius: radius.pill },
  actions: { flexDirection: "row", flexWrap: "wrap", gap: spacing.sm, marginTop: spacing.xs },
});
