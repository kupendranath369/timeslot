import { Ionicons } from "@react-native-vector-icons/ionicons";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import * as ImagePicker from "expo-image-picker";
import { Redirect, router } from "expo-router";
import { useState } from "react";
import { Modal, Pressable, RefreshControl, ScrollView, StyleSheet, View } from "react-native";
import { useSafeAreaInsets } from "react-native-safe-area-context";

import { api, API_BASE, authHeaders, clearResourceTokenCache } from "@/src/api";
import { useAuth } from "@/src/auth";
import { AquaWave, ClockInLogo } from "@/src/components/BrandMark";
import { OrgLogoMark } from "@/src/components/OrgBrandingHeader";
import { formatIST, SuperAdminSystemHealthPanel } from "@/src/components/Stage4B3Panels";
import { Avatar, Button, Card, Field, Segmented, StatusBadge, T } from "@/src/components/ui";
import { fmtDate } from "@/src/format";
import { font, radius, spacing, useBreakpoint, useTheme } from "@/src/theme";
import { useToast } from "@/src/toast";
import { uploadForm } from "@/src/utils/upload";

const ORG_TYPES = ["College", "University", "School", "Company", "Hospital", "Other"] as const;
const ORG_STATUSES = ["active", "pending", "suspended"] as const;

type OrgType = (typeof ORG_TYPES)[number];
type OrgStatus = (typeof ORG_STATUSES)[number];

interface OrgFormState {
  name: string;
  org_type: OrgType;
  official_email: string;
  contact_person: string;
  mobile_number: string;
  address: string;
  city: string;
  state: string;
  pin_code: string;
  max_employees: string;
  status: OrgStatus;
}

const EMPTY_ORG_FORM: OrgFormState = {
  name: "",
  org_type: "College",
  official_email: "",
  contact_person: "",
  mobile_number: "",
  address: "",
  city: "",
  state: "",
  pin_code: "",
  max_employees: "100",
  status: "active",
};

export default function SuperAdminPortal() {
  const { user, ready, logout } = useAuth();
  const { colors } = useTheme();
  const { isDesktop } = useBreakpoint();
  const insets = useSafeAreaInsets();
  const qc = useQueryClient();
  const toast = useToast();

  const [tab, setTab] = useState<"orgs" | "health" | "tickets" | "audit">("orgs");
  const [statusFilter, setStatusFilter] = useState<"all" | "active" | "pending" | "suspended">("all");
  const [typeFilter, setTypeFilter] = useState<"all" | OrgType>("all");
  const [search, setSearch] = useState("");
  const [orgPage, setOrgPage] = useState(1);
  const ORG_PAGE_SIZE = 10;

  // Register / Edit Organisation Modal
  const [formOpen, setFormOpen] = useState(false);
  const [editingOrgId, setEditingOrgId] = useState<string | null>(null);
  const [form, setForm] = useState<OrgFormState>(EMPTY_ORG_FORM);
  const [formError, setFormError] = useState("");
  const [pendingLogoAsset, setPendingLogoAsset] = useState<ImagePicker.ImagePickerAsset | null>(null);

  // Organisation Detail & HR Onboarding Modal
  const [selectedOrgId, setSelectedOrgId] = useState<string | null>(null);
  const [hrName, setHrName] = useState("");
  const [hrEmail, setHrEmail] = useState("");
  const [hrMobile, setHrMobile] = useState("");
  const [hrCode, setHrCode] = useState("");
  const [hrError, setHrError] = useState("");
  const [logoBusy, setLogoBusy] = useState(false);

  // Platform announcement
  const [annTitle, setAnnTitle] = useState("");
  const [annBody, setAnnBody] = useState("");

  const overview = useQuery({
    queryKey: ["sa-overview"],
    queryFn: () => api<any>("/super-admin/overview"),
    enabled: user?.role === "super_admin",
  });

  const orgs = useQuery({
    queryKey: ["sa-orgs", statusFilter, typeFilter, search],
    queryFn: () => {
      const params = new URLSearchParams();
      if (statusFilter !== "all") params.set("status", statusFilter);
      if (typeFilter !== "all") params.set("org_type", typeFilter);
      if (search.trim()) params.set("search", search.trim());
      const qs = params.toString();
      return api<any[]>(`/super-admin/organisations${qs ? `?${qs}` : ""}`);
    },
    enabled: user?.role === "super_admin",
  });

  const orgDetail = useQuery({
    queryKey: ["sa-org-detail", selectedOrgId],
    queryFn: () => api<any>(`/super-admin/organisations/${selectedOrgId}`),
    enabled: user?.role === "super_admin" && !!selectedOrgId,
  });

  const healthQ = useQuery({
    queryKey: ["sa-health"],
    queryFn: () => api<any>("/super-admin/health"),
    enabled: user?.role === "super_admin" && tab === "health",
  });

  // Reuse the existing authoritative ["sa-system-health"] React Query cache (no duplicate polling)
  const systemHealthQ = useQuery({
    queryKey: ["sa-system-health"],
    queryFn: () => api<any>("/super-admin/system-health"),
    enabled: user?.role === "super_admin" && tab === "health",
    staleTime: 30000,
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

  async function uploadLogoForOrg(orgId: string, asset: ImagePicker.ImagePickerAsset) {
    setLogoBusy(true);
    const controller = new AbortController();
    const timer = setTimeout(() => controller.abort(), 30_000);
    try {
      const nativeFile = (asset as any).file as Blob | undefined;
      const mime = (asset.mimeType || nativeFile?.type || "").toLowerCase().split(";")[0].trim();
      const allowedMimes = ["image/jpeg", "image/jpg", "image/png", "image/webp"];
      if (mime && !allowedMimes.includes(mime)) {
        throw new Error("Logo must be a JPG, PNG, or WebP image.");
      }
      const sizeBytes = asset.fileSize ?? nativeFile?.size ?? 0;
      if (sizeBytes > 2 * 1024 * 1024) {
        throw new Error("Logo file is too large (maximum 2 MB).");
      }

      const ext = mime === "image/jpeg" || mime === "image/jpg" ? "jpg" : mime === "image/webp" ? "webp" : "png";
      const fileName = asset.fileName || (nativeFile as any)?.name || `logo.${ext}`;

      const res = await uploadForm(`${API_BASE}/super-admin/organisations/${orgId}/logo`, {
        files: {
          file: {
            uri: asset.uri,
            name: fileName,
            mimeType: mime || "image/png",
            file: nativeFile ?? null,
          },
        },
        headers: authHeaders(),
        signal: controller.signal,
      });

      if (!res.ok) {
        const d = await res.json().catch(() => ({}));
        if (res.status === 401 || res.status === 403) {
          throw new Error(d?.detail || "Your session does not have permission to upload logos. Please sign in again.");
        }
        if (res.status === 413) {
          throw new Error("Logo file is too large (maximum 2 MB).");
        }
        throw new Error(d?.detail || `Logo upload failed (HTTP ${res.status}).`);
      }
      clearResourceTokenCache();
      qc.invalidateQueries({ queryKey: ["sa-orgs"] });
      qc.invalidateQueries({ queryKey: ["sa-org-detail", orgId] });
      qc.invalidateQueries({ queryKey: ["branding-me"] });
      qc.invalidateQueries({ queryKey: ["dashboard-summary"] });
      toast("Organisation logo updated");
    } catch (e: any) {
      if (e?.name === "AbortError") {
        toast("Logo upload timed out. Please check your connection and try again.", "error");
      } else if (typeof e?.message === "string" && /failed to fetch|network request failed/i.test(e.message)) {
        toast("Unable to reach the server to upload the logo. Please check your connection and try again.", "error");
      } else {
        toast(e?.message ?? "Logo upload failed", "error");
      }
    } finally {
      clearTimeout(timer);
      setLogoBusy(false);
    }
  }

  async function pickLogo(immediateOrgId?: string) {
    const perm = await ImagePicker.requestMediaLibraryPermissionsAsync();
    if (!perm.granted) {
      toast("Please allow photo access to select a logo", "error");
      return;
    }
    const picked = await ImagePicker.launchImageLibraryAsync({
      mediaTypes: ["images"],
      allowsEditing: false,
      quality: 0.9,
    });
    if (picked.canceled || !picked.assets?.length) return;
    if (immediateOrgId) {
      await uploadLogoForOrg(immediateOrgId, picked.assets[0]);
    } else {
      setPendingLogoAsset(picked.assets[0]);
    }
  }

  const saveOrg = useMutation({
    mutationFn: async () => {
      const maxEmp = parseInt(form.max_employees, 10);
      if (form.name.trim().length < 2) throw new Error("Organisation name must be at least 2 characters.");
      if (!/^[^@\s]+@[^@\s]+\.[^@\s]+$/.test(form.official_email.trim())) throw new Error("Enter a valid official email address.");
      if (form.contact_person.trim().length < 2) throw new Error("Contact person name is required.");
      if (form.mobile_number.replace(/\D/g, "").length < 7) throw new Error("Enter a valid mobile number (7–15 digits).");
      if (isNaN(maxEmp) || maxEmp < 1) throw new Error("Maximum employee limit must be at least 1.");

      const payload = {
        name: form.name.trim(),
        org_type: form.org_type,
        official_email: form.official_email.trim().toLowerCase(),
        contact_person: form.contact_person.trim(),
        mobile_number: form.mobile_number.trim(),
        address: form.address.trim(),
        city: form.city.trim(),
        state: form.state.trim(),
        pin_code: form.pin_code.trim(),
        max_employees: maxEmp,
        status: form.status,
      };

      const saved = editingOrgId
        ? await api<any>(`/super-admin/organisations/${editingOrgId}`, { method: "PATCH", body: payload })
        : await api<any>("/super-admin/organisations", { method: "POST", body: payload });

      if (pendingLogoAsset && saved?.id) {
        await uploadLogoForOrg(saved.id, pendingLogoAsset);
      }
      return saved;
    },
    onSuccess: (saved) => {
      setFormError("");
      setPendingLogoAsset(null);
      setFormOpen(false);
      setEditingOrgId(null);
      qc.invalidateQueries({ queryKey: ["sa-overview"] });
      qc.invalidateQueries({ queryKey: ["sa-orgs"] });
      qc.invalidateQueries({ queryKey: ["sa-org-detail"] });
      qc.invalidateQueries({ queryKey: ["sa-audit"] });
      toast(editingOrgId ? "Organisation updated" : `Registered ${saved.name} (${saved.id})`);
      if (!editingOrgId && saved?.id) {
        setSelectedOrgId(saved.id);
      }
    },
    onError: (e: any) => setFormError(e?.message ?? "Could not save organisation"),
  });

  const updateOrgStatus = useMutation({
    mutationFn: ({ id, status }: { id: string; status: string }) =>
      api(`/super-admin/organisations/${id}`, { method: "PATCH", body: { status } }),
    onSuccess: (_data, vars) => {
      qc.invalidateQueries({ queryKey: ["sa-overview"] });
      qc.invalidateQueries({ queryKey: ["sa-orgs"] });
      qc.invalidateQueries({ queryKey: ["sa-org-detail", vars.id] });
      qc.invalidateQueries({ queryKey: ["sa-audit"] });
      toast(
        vars.status === "suspended"
          ? "Organisation suspended — all active sessions revoked"
          : "Organisation activated",
      );
    },
    onError: (e: any) => toast(e?.message ?? "Status update failed", "error"),
  });

  const sendHrInvite = useMutation({
    mutationFn: async () => {
      if (!selectedOrgId) throw new Error("No organisation selected");
      if (hrName.trim().length < 2) throw new Error("HR Administrator name is required.");
      if (!/^[^@\s]+@[^@\s]+\.[^@\s]+$/.test(hrEmail.trim())) throw new Error("Enter a valid institutional email address.");
      if (hrMobile.replace(/\D/g, "").length < 7) throw new Error("Enter a valid mobile number.");
      return api(`/super-admin/organisations/${selectedOrgId}/hr-invitations`, {
        method: "POST",
        body: {
          name: hrName.trim(),
          email: hrEmail.trim().toLowerCase(),
          mobile_number: hrMobile.trim(),
          ...(hrCode.trim() ? { employee_code: hrCode.trim().toUpperCase() } : {}),
        },
      });
    },
    onSuccess: () => {
      setHrError("");
      setHrName("");
      setHrEmail("");
      setHrMobile("");
      setHrCode("");
      qc.invalidateQueries({ queryKey: ["sa-overview"] });
      qc.invalidateQueries({ queryKey: ["sa-orgs"] });
      qc.invalidateQueries({ queryKey: ["sa-org-detail", selectedOrgId] });
      qc.invalidateQueries({ queryKey: ["sa-audit"] });
      toast("Secure HR Administrator invitation sent");
    },
    onError: (e: any) => setHrError(e?.message ?? "Could not send invitation"),
  });

  const resendInvite = useMutation({
    mutationFn: (invId: string) => api(`/super-admin/hr-invitations/${invId}/resend`, { method: "POST" }),
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ["sa-org-detail", selectedOrgId] });
      toast("Fresh single-use invitation link sent");
    },
    onError: (e: any) => toast(e?.message ?? "Could not resend invitation", "error"),
  });

  const revokeInvite = useMutation({
    mutationFn: (invId: string) => api(`/super-admin/hr-invitations/${invId}/revoke`, { method: "POST" }),
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ["sa-overview"] });
      qc.invalidateQueries({ queryKey: ["sa-orgs"] });
      qc.invalidateQueries({ queryKey: ["sa-org-detail", selectedOrgId] });
      toast("Invitation revoked");
    },
    onError: (e: any) => toast(e?.message ?? "Could not revoke invitation", "error"),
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
    mutationFn: (tid: string) =>
      api(`/super-admin/tickets/${tid}`, { method: "PATCH", body: { status: "resolved", response: "Resolved by Clock-In Support" } }),
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ["sa-tickets"] });
      qc.invalidateQueries({ queryKey: ["sa-overview"] });
      toast("Ticket marked resolved");
    },
  });

  function openCreateModal() {
    setEditingOrgId(null);
    setForm(EMPTY_ORG_FORM);
    setPendingLogoAsset(null);
    setFormError("");
    setFormOpen(true);
  }

  function openEditModal(o: any) {
    setEditingOrgId(o.id);
    setForm({
      name: o.name ?? "",
      org_type: (ORG_TYPES.includes(o.org_type) ? o.org_type : "Other") as OrgType,
      official_email: o.official_email ?? "",
      contact_person: o.contact_person ?? "",
      mobile_number: o.mobile_number ?? o.contact_number ?? "",
      address: o.address ?? "",
      city: o.city ?? "",
      state: o.state ?? "",
      pin_code: o.pin_code ?? "",
      max_employees: String(o.max_employees ?? o.subscription?.max_employees ?? 100),
      status: (ORG_STATUSES.includes(o.status) ? o.status : "active") as OrgStatus,
    });
    setPendingLogoAsset(null);
    setFormError("");
    setFormOpen(true);
  }

  if (!ready) return null;
  if (!user) return <Redirect href="/login" />;
  if (user.role !== "super_admin") return <Redirect href="/(tabs)" />;

  const ov = overview.data;
  const detailOrg = orgDetail.data?.organisation;

  const sortedOrgs = [...(orgs.data ?? [])].sort((a: any, b: any) =>
    String(b.created_at ?? "").localeCompare(String(a.created_at ?? "")),
  );
  const totalOrgPages = Math.max(1, Math.ceil(sortedOrgs.length / ORG_PAGE_SIZE));
  const safePage = Math.min(orgPage, totalOrgPages);
  const pagedOrgs = sortedOrgs.slice((safePage - 1) * ORG_PAGE_SIZE, safePage * ORG_PAGE_SIZE);

  const saNavItems: { key: "orgs" | "health" | "tickets" | "audit"; label: string; icon: string; activeIcon: string }[] = [
    { key: "orgs", label: "Organisations", icon: "business-outline", activeIcon: "business" },
    { key: "health", label: "System Health", icon: "pulse-outline", activeIcon: "pulse" },
    { key: "tickets", label: "Support Tickets", icon: "chatbox-ellipses-outline", activeIcon: "chatbox-ellipses" },
    { key: "audit", label: "Audit Logs", icon: "shield-checkmark-outline", activeIcon: "shield-checkmark" },
  ];

  const tabMeta: Record<typeof tab, { title: string; subtitle: string }> = {
    orgs: { title: "Organisations", subtitle: "Manage institutions and HR access" },
    health: { title: "System Health", subtitle: "Platform uptime, database, backups & notices" },
    tickets: { title: "Support Tickets", subtitle: "Track and resolve institutional support requests" },
    audit: { title: "Audit Logs", subtitle: "Security and administrative event history" },
  };

  return (
    <View style={{ flex: 1, flexDirection: isDesktop ? "row" : "column", backgroundColor: colors.surface }} testID="super-admin-portal">
      {/* Desktop Left Sidebar */}
      {isDesktop && (
        <View
          testID="sa-desktop-sidebar"
          style={[
            styles.saSidebar,
            { backgroundColor: colors.surfaceSecondary, borderRightColor: colors.border },
          ]}
        >
          <View style={[styles.saSidebarBrand, { borderBottomColor: colors.divider }]}>
            <ClockInLogo size={32} wordmarkSize={19} />
            <View style={[styles.saRolePill, { backgroundColor: colors.infoPanel }]}>
              <T variant="caption" color="brandPrimary" style={{ fontFamily: font.semibold, fontSize: 11 }}>
                Super Admin
              </T>
            </View>
          </View>

          <View style={{ flex: 1, padding: spacing.sm, gap: 4 }}>
            {saNavItems.map((item) => {
              const active = tab === item.key;
              return (
                <Pressable
                  key={item.key}
                  testID={`sa-nav-${item.key}`}
                  onPress={() => setTab(item.key)}
                  style={({ pressed }) => [
                    styles.saNavItem,
                    {
                      backgroundColor: active ? colors.infoPanel : "transparent",
                      opacity: pressed ? 0.78 : 1,
                    },
                  ]}
                >
                  <Ionicons
                    name={(active ? item.activeIcon : item.icon) as any}
                    size={20}
                    color={active ? colors.brandPrimary : colors.muted}
                  />
                  <T
                    variant="bodyMedium"
                    color={active ? "brandPrimary" : "onSurface"}
                    style={{ fontFamily: active ? font.semibold : font.medium, fontSize: 14 }}
                  >
                    {item.label}
                  </T>
                </Pressable>
              );
            })}
          </View>

          <View style={[styles.saSidebarFooter, { borderTopColor: colors.divider }]}>
            <View style={{ flexDirection: "row", alignItems: "center", gap: spacing.sm }}>
              <Avatar name={user.name} email={user.email} size={36} />
              <View style={{ flex: 1, minWidth: 0 }}>
                <T variant="caption" color="onSurface" numberOfLines={1} style={{ fontFamily: font.semibold }}>
                  {user.name || "Super Admin"}
                </T>
                <T variant="caption" color="muted" numberOfLines={1} style={{ fontSize: 11 }}>
                  {user.email}
                </T>
              </View>
            </View>
            <Pressable
              testID="sa-sign-out"
              onPress={async () => {
                await logout();
                router.replace("/login");
              }}
              style={[styles.logoutBtn, { backgroundColor: colors.surface, borderWidth: 1, borderColor: colors.border, justifyContent: "center" }]}
            >
              <Ionicons name="log-out-outline" size={16} color={colors.brandPrimary} />
              <T variant="caption" color="brandPrimary" style={{ fontFamily: font.semibold }}>
                Sign out
              </T>
            </Pressable>
          </View>
        </View>
      )}

      <View style={{ flex: 1 }}>
        {/* Top Header with subtle Aqua Crystal wave */}
        <View
          style={[
            styles.header,
            {
              paddingTop: isDesktop ? spacing.lg : insets.top + spacing.md,
              backgroundColor: colors.surfaceSecondary,
              borderBottomWidth: 1,
              borderBottomColor: colors.divider,
              position: "relative",
              overflow: "hidden",
              flexDirection: isDesktop ? "row" : "column",
              alignItems: isDesktop ? "center" : "stretch",
              gap: isDesktop ? spacing.md : spacing.sm,
            },
          ]}
        >
          <AquaWave />
          {!isDesktop && (
            <View style={{ flexDirection: "row", alignItems: "center", justifyContent: "space-between", zIndex: 2 }}>
              <ClockInLogo size={30} wordmarkSize={18} />
              <Pressable
                testID="sa-sign-out"
                onPress={async () => {
                  await logout();
                  router.replace("/login");
                }}
                style={[styles.logoutBtn, { backgroundColor: colors.surfaceSecondary, borderWidth: 1, borderColor: colors.border }]}
              >
                <Ionicons name="log-out-outline" size={16} color={colors.brandPrimary} />
                <T variant="caption" color="brandPrimary" style={{ fontFamily: font.semibold }}>
                  Sign out
                </T>
              </Pressable>
            </View>
          )}
          <View style={{ flex: isDesktop ? 1 : undefined, gap: 4, zIndex: 2 }}>
            <T variant="title" color="onSurface" style={{ fontSize: isDesktop ? 28 : 22 }}>
              {tabMeta[tab].title}
            </T>
            <T variant="caption" color="muted" style={{ fontSize: 13 }}>
              {tabMeta[tab].subtitle}
            </T>
          </View>
          {tab === "orgs" && (
            <View style={{ flexDirection: "row", alignItems: "center", zIndex: 2 }}>
              <Button
                testID="sa-add-org-btn"
                title="Add Organisation"
                icon="add-circle-outline"
                small={!isDesktop}
                onPress={openCreateModal}
              />
            </View>
          )}
        </View>

        <ScrollView
          contentContainerStyle={{
            padding: spacing.lg,
            gap: spacing.lg,
            paddingBottom: insets.bottom + spacing.xl,
            maxWidth: 1200,
            width: "100%",
            alignSelf: "center",
          }}
          keyboardShouldPersistTaps="handled"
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
          {/* Five Dynamic Pastel KPI Statistics Cards */}
          <View style={styles.kpiGrid} testID="sa-kpi-grid">
            {[
              { label: "Total Organisations", value: ov?.total_organisations ?? 0, icon: "business-outline", tint: colors.brandPrimary, bg: colors.infoPanel },
              { label: "Active Organisations", value: ov?.active_organisations ?? 0, icon: "checkmark-circle-outline", tint: colors.success, bg: colors.mintPanel },
              { label: "Suspended Organisations", value: ov?.suspended_organisations ?? 0, icon: "pause-circle-outline", tint: colors.warning, bg: colors.amberPanel },
              { label: "Registered Employees", value: ov?.total_registered_employees ?? 0, icon: "people-outline", tint: colors.brandPrimary, bg: colors.attendancePanel },
              { label: "Pending HR Invitations", value: ov?.pending_hr_invitations ?? 0, icon: "mail-unread-outline", tint: colors.purple, bg: colors.lavenderPanel },
            ].map((k) => (
              <Card key={k.label} style={[styles.kpiCard, { backgroundColor: k.bg, borderColor: colors.border }]}>
                <View style={{ flexDirection: "row", alignItems: "center", justifyContent: "space-between" }}>
                  <View style={[styles.kpiIconWrap, { backgroundColor: colors.surfaceSecondary }]}>
                    <Ionicons name={k.icon as any} size={18} color={k.tint} />
                  </View>
                </View>
                <T variant="display" style={{ marginTop: 8, color: colors.onSurface, fontSize: 30 }}>
                  {k.value}
                </T>
                <T variant="caption" color="muted" style={{ fontFamily: font.medium }}>
                  {k.label}
                </T>
              </Card>
            ))}
          </View>

          {!isDesktop && (
            <Segmented
              testID="super-admin-tabs"
              value={tab}
              onChange={setTab}
              options={[
                { key: "orgs", label: "Organisations" },
                { key: "health", label: "Health" },
                { key: "tickets", label: "Tickets" },
                { key: "audit", label: "Audit Logs" },
              ]}
            />
          )}

          {tab === "orgs" ? (
            <View style={{ gap: spacing.md }}>
              {/* Consolidated Search + Status & Type Filters */}
              <Card style={{ gap: spacing.sm }}>
                <View style={styles.orgToolbar}>
                  <View style={{ flex: 1, minWidth: 220 }}>
                    <Field
                      testID="sa-org-search"
                      label="Search Organisations"
                      value={search}
                      onChangeText={(v) => {
                        setSearch(v);
                        setOrgPage(1);
                      }}
                      placeholder="Name, Org ID, email, city, or contact..."
                    />
                  </View>
                </View>

                <View style={styles.filterRow}>
                  {(["all", "active", "pending", "suspended"] as const).map((f) => (
                    <Pressable
                      key={f}
                      testID={`sa-filter-status-${f}`}
                      onPress={() => {
                        setStatusFilter(f);
                        setOrgPage(1);
                      }}
                      style={[
                        styles.filterChip,
                        {
                          backgroundColor: statusFilter === f ? colors.brandPrimary : colors.surface,
                          borderColor: statusFilter === f ? colors.brandPrimary : colors.border,
                          borderWidth: 1,
                        },
                      ]}
                    >
                      <T variant="caption" color={statusFilter === f ? "#FFFFFF" : "onSurface"} style={{ fontFamily: font.medium }}>
                        {f === "all" ? "All Statuses" : f.charAt(0).toUpperCase() + f.slice(1)}
                      </T>
                    </Pressable>
                  ))}
                </View>

                <View style={styles.filterRow}>
                  {(["all", ...ORG_TYPES] as const).map((t) => (
                    <Pressable
                      key={t}
                      onPress={() => {
                        setTypeFilter(t);
                        setOrgPage(1);
                      }}
                      style={[
                        styles.filterChip,
                        {
                          backgroundColor: typeFilter === t ? colors.infoPanel : colors.surface,
                          borderColor: typeFilter === t ? colors.brandPrimary : colors.border,
                          borderWidth: 1,
                        },
                      ]}
                    >
                      <T variant="caption" color={typeFilter === t ? "brandPrimary" : "muted"} style={{ fontFamily: font.medium }}>
                        {t === "all" ? "All Types" : t}
                      </T>
                    </Pressable>
                  ))}
                </View>
              </Card>

              {/* Consolidated Organisation Management Table (Desktop) / Cards (Mobile) */}
              {pagedOrgs.length === 0 ? (
                <Card>
                  <T variant="body" color="muted">
                    No organisations match the selected filters.
                  </T>
                </Card>
              ) : isDesktop ? (
                <Card style={{ padding: 0, overflow: "hidden" }} testID="sa-org-table">
                  <View style={[styles.tableHeaderRow, { backgroundColor: colors.surface, borderBottomColor: colors.border }]}>
                    <T variant="label" color="muted" style={{ flex: 2.4 }}>ORGANISATION</T>
                    <T variant="label" color="muted" style={{ flex: 1 }}>TYPE</T>
                    <T variant="label" color="muted" style={{ flex: 1.1 }}>EMPLOYEES</T>
                    <T variant="label" color="muted" style={{ flex: 0.9 }}>STATUS</T>
                    <T variant="label" color="muted" style={{ flex: 1.8, textAlign: "right" }}>ACTIONS</T>
                  </View>
                  {pagedOrgs.map((o: any, idx: number) => (
                    <View
                      key={o.id}
                      testID={`sa-org-card-${o.id}`}
                      style={[
                        styles.tableRow,
                        idx < pagedOrgs.length - 1 && { borderBottomWidth: 1, borderBottomColor: colors.divider },
                      ]}
                    >
                      <View style={{ flex: 2.4, flexDirection: "row", alignItems: "center", gap: spacing.sm, minWidth: 0 }}>
                        {o.logo_url ? (
                          <View style={styles.orgLogo}>
                            <OrgLogoMark
                              overrideOrgId={o.id}
                              overrideOrgName={o.name}
                              overrideLogoUrl={o.logo_url}
                              maxWidth={40}
                              maxHeight={40}
                              testID={`sa-org-logo-${o.id}`}
                            />
                          </View>
                        ) : (
                          <View style={[styles.orgLogoFallback, { backgroundColor: colors.infoPanel }]}>
                            <T variant="bodyMedium" color="brandPrimary" style={{ fontFamily: font.bold }}>
                              {(o.name || "O").slice(0, 2).toUpperCase()}
                            </T>
                          </View>
                        )}
                        <View style={{ flex: 1, minWidth: 0 }}>
                          <T variant="bodyMedium" numberOfLines={1} style={{ fontFamily: font.semibold }}>
                            {o.name}
                          </T>
                          <T variant="caption" color="muted" numberOfLines={1}>
                            {o.id} · Code: {o.joining_code}
                          </T>
                        </View>
                      </View>
                      <View style={{ flex: 1 }}>
                        <T variant="body" color="onSurface" numberOfLines={1}>{o.org_type || "Institution"}</T>
                      </View>
                      <View style={{ flex: 1.1 }}>
                        <T variant="bodyMedium" color="onSurface">
                          {o.employee_count ?? 0} / {o.max_employees ?? 100}
                        </T>
                        {o.pending_hr_invitations > 0 && (
                          <T variant="caption" color="brandPrimary" style={{ fontSize: 11 }}>
                            {o.pending_hr_invitations} pending HR
                          </T>
                        )}
                      </View>
                      <View style={{ flex: 0.9, alignItems: "flex-start" }}>
                        <StatusBadge status={o.status} />
                      </View>
                      <View style={{ flex: 1.8, flexDirection: "row", justifyContent: "flex-end", gap: 6, flexWrap: "wrap" }}>
                        <Button
                          testID={`sa-org-view-${o.id}`}
                          title="Manage"
                          small
                          icon="settings-outline"
                          onPress={() => setSelectedOrgId(o.id)}
                        />
                        <Button
                          testID={`sa-org-edit-${o.id}`}
                          title="Edit"
                          small
                          variant="secondary"
                          onPress={() => openEditModal(o)}
                        />
                        {o.status !== "active" ? (
                          <Button
                            testID={`sa-org-activate-${o.id}`}
                            title={o.status === "suspended" ? "Reactivate" : "Activate"}
                            small
                            variant="ghost"
                            onPress={() => updateOrgStatus.mutate({ id: o.id, status: "active" })}
                          />
                        ) : (
                          <Button
                            testID={`sa-org-suspend-${o.id}`}
                            title="Suspend"
                            small
                            variant="ghost"
                            onPress={() => updateOrgStatus.mutate({ id: o.id, status: "suspended" })}
                          />
                        )}
                      </View>
                    </View>
                  ))}
                </Card>
              ) : (
                pagedOrgs.map((o: any) => (
                  <Card key={o.id} style={{ gap: spacing.sm }} testID={`sa-org-card-${o.id}`}>
                    <View style={styles.orgTop}>
                      {o.logo_url ? (
                        <View style={styles.orgLogo}>
                          <OrgLogoMark
                            overrideOrgId={o.id}
                            overrideOrgName={o.name}
                            overrideLogoUrl={o.logo_url}
                            maxWidth={44}
                            maxHeight={44}
                            testID={`sa-org-logo-${o.id}`}
                          />
                        </View>
                      ) : (
                        <View style={[styles.orgLogoFallback, { backgroundColor: colors.infoPanel }]}>
                          <T variant="h3" color="brandPrimary">
                            {(o.name || "O").slice(0, 2).toUpperCase()}
                          </T>
                        </View>
                      )}
                      <View style={{ flex: 1, gap: 2 }}>
                        <T variant="h3">{o.name}</T>
                        <T variant="caption" color="muted">
                          {o.org_type} · ID: {o.id} · Code: {o.joining_code}
                        </T>
                        <T variant="caption" color="muted">
                          {o.employee_count ?? 0} / {o.max_employees ?? 100} employees
                          {o.pending_hr_invitations > 0 ? ` · ${o.pending_hr_invitations} pending HR` : ""}
                        </T>
                      </View>
                      <StatusBadge status={o.status} />
                    </View>

                    <View style={styles.actions}>
                      <Button
                        testID={`sa-org-view-${o.id}`}
                        title="Manage"
                        small
                        icon="settings-outline"
                        onPress={() => setSelectedOrgId(o.id)}
                      />
                      <Button
                        testID={`sa-org-edit-${o.id}`}
                        title="Edit"
                        small
                        variant="secondary"
                        icon="create-outline"
                        onPress={() => openEditModal(o)}
                      />
                      {o.status !== "active" ? (
                        <Button
                          testID={`sa-org-activate-${o.id}`}
                          title={o.status === "suspended" ? "Reactivate" : "Activate"}
                          small
                          variant="secondary"
                          icon="checkmark-circle-outline"
                          onPress={() => updateOrgStatus.mutate({ id: o.id, status: "active" })}
                        />
                      ) : (
                        <Button
                          testID={`sa-org-suspend-${o.id}`}
                          title="Suspend"
                          small
                          variant="ghost"
                          icon="pause-circle-outline"
                          onPress={() => updateOrgStatus.mutate({ id: o.id, status: "suspended" })}
                        />
                      )}
                    </View>
                  </Card>
                ))
              )}

              {totalOrgPages > 1 && (
                <View style={{ flexDirection: "row", alignItems: "center", justifyContent: "space-between", paddingTop: spacing.xs }}>
                  <T variant="caption" color="muted">
                    Showing {(safePage - 1) * ORG_PAGE_SIZE + 1}–{Math.min(safePage * ORG_PAGE_SIZE, sortedOrgs.length)} of {sortedOrgs.length} organisations
                  </T>
                  <View style={{ flexDirection: "row", gap: spacing.xs }}>
                    <Button small variant="secondary" title="Previous" disabled={safePage <= 1} onPress={() => setOrgPage((p) => Math.max(1, p - 1))} />
                    <Button small variant="secondary" title="Next" disabled={safePage >= totalOrgPages} onPress={() => setOrgPage((p) => Math.min(totalOrgPages, p + 1))} />
                  </View>
                </View>
              )}
            </View>
          ) : tab === "health" ? (
          <View style={{ gap: spacing.md }}>
            <SuperAdminSystemHealthPanel />
            <Card style={{ gap: spacing.sm }}>
              <T variant="h3">Server, API &amp; Database Health</T>
              <T variant="body">API Status: {healthQ.data?.api_status ?? "checking..."}</T>
              <T variant="body">
                Database: {healthQ.data?.database_status ?? "checking..."} ({healthQ.data?.collections ?? 0} collections,{" "}
                {healthQ.data?.objects ?? 0} documents)
              </T>
              <T variant="body">
                Storage Used: {healthQ.data?.data_size_kb ?? 0} KB data / {healthQ.data?.storage_size_kb ?? 0} KB allocated
              </T>
              <T variant="body" testID="sa-legacy-card-backup-status">
                Backup Status:{" "}
                {systemHealthQ.isLoading
                  ? "Loading..."
                  : systemHealthQ.isError
                    ? "Monitoring unavailable"
                    : (() => {
                        const bk = systemHealthQ.data?.backup;
                        const status = bk?.status ?? "Not configured";
                        if (bk?.last_successful_backup) {
                          return `${status} (${formatIST(bk.last_successful_backup)})`;
                        }
                        if (bk?.last_failed_backup?.at) {
                          return `${status} (Last failed: ${formatIST(bk.last_failed_backup.at)})`;
                        }
                        return status;
                      })()}
              </T>
            </Card>
            <Card style={{ gap: spacing.sm }}>
              <T variant="h3">Platform-Wide Announcement</T>
              <Field label="Title" value={annTitle} onChangeText={setAnnTitle} placeholder="e.g. Scheduled Maintenance Notice" />
              <Field label="Message" value={annBody} onChangeText={setAnnBody} placeholder="Announcement details..." multiline />
              <Button
                title="Publish Platform Notice"
                disabled={!annTitle.trim() || !annBody.trim()}
                loading={postAnn.isPending}
                onPress={() => postAnn.mutate()}
              />
            </Card>
          </View>
        ) : tab === "tickets" ? (
          <View style={{ gap: spacing.sm }}>
            {(ticketsQ.data ?? []).length === 0 ? (
              <Card>
                <T variant="body" color="muted">
                  No support tickets yet.
                </T>
              </Card>
            ) : (
              (ticketsQ.data ?? []).map((t) => (
                <Card key={t.id} style={{ gap: 6 }}>
                  <View style={styles.orgTop}>
                    <View style={{ flex: 1 }}>
                      <T variant="bodyMedium">{t.subject}</T>
                      <T variant="caption" color="muted">
                        {t.user_name} ({t.user_email}) · Org: {t.org_id}
                      </T>
                    </View>
                    <StatusBadge status={t.status} />
                  </View>
                  <T variant="body" color="onSurfaceTertiary">
                    {t.message}
                  </T>
                  {t.status !== "resolved" && <Button small title="Mark Resolved" onPress={() => resolveTicket.mutate(t.id)} />}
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
                  <T variant="caption" color="muted">
                    {fmtDate(a.created_at)}
                  </T>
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

      {/* Register / Edit Organisation Modal */}
      <Modal visible={formOpen} transparent animationType="fade" onRequestClose={() => setFormOpen(false)}>
        <View style={styles.modalBackdrop}>
          <View style={[styles.modalCard, { backgroundColor: colors.surface, borderColor: colors.border }]} testID="sa-org-form-modal">
            <View style={[styles.modalHeader, { borderBottomColor: colors.divider }]}>
              <View style={{ flex: 1 }}>
                <T variant="h2">{editingOrgId ? "Edit Organisation" : "Register New Organisation"}</T>
                <T variant="caption" color="muted">
                  {editingOrgId ? `Immutable Org ID: ${editingOrgId}` : "Unique immutable Org ID is auto-generated on creation"}
                </T>
              </View>
              <Pressable onPress={() => setFormOpen(false)} hitSlop={8}>
                <Ionicons name="close" size={22} color={colors.muted} />
              </Pressable>
            </View>

            <ScrollView contentContainerStyle={styles.modalScroll} keyboardShouldPersistTaps="handled">
              <Field
                testID="org-form-name"
                label="Organisation Name *"
                value={form.name}
                onChangeText={(v) => setForm({ ...form, name: v })}
                placeholder="e.g. St. Xavier College of Engineering"
              />

              <View style={{ gap: 6 }}>
                <T variant="caption" color="muted">
                  Organisation Type *
                </T>
                <View style={styles.filterRow}>
                  {ORG_TYPES.map((t) => (
                    <Pressable
                      key={t}
                      testID={`org-form-type-${t}`}
                      onPress={() => setForm({ ...form, org_type: t })}
                      style={[
                        styles.filterChip,
                        { backgroundColor: form.org_type === t ? colors.brandPrimary : colors.surfaceSecondary },
                      ]}
                    >
                      <T variant="caption" color={form.org_type === t ? "#FFFFFF" : "onSurface"}>
                        {t}
                      </T>
                    </Pressable>
                  ))}
                </View>
              </View>

              <View style={styles.formRow}>
                <View style={{ flex: 1, minWidth: 200 }}>
                  <Field
                    testID="org-form-email"
                    label="Official Email Address *"
                    value={form.official_email}
                    onChangeText={(v) => setForm({ ...form, official_email: v })}
                    keyboardType="email-address"
                    autoCapitalize="none"
                    placeholder="admin@institution.edu"
                  />
                </View>
                <View style={{ flex: 1, minWidth: 180 }}>
                  <Field
                    testID="org-form-contact"
                    label="Contact Person *"
                    value={form.contact_person}
                    onChangeText={(v) => setForm({ ...form, contact_person: v })}
                    placeholder="Full name"
                  />
                </View>
              </View>

              <View style={styles.formRow}>
                <View style={{ flex: 1, minWidth: 180 }}>
                  <Field
                    testID="org-form-mobile"
                    label="Mobile Number *"
                    value={form.mobile_number}
                    onChangeText={(v) => setForm({ ...form, mobile_number: v })}
                    keyboardType="phone-pad"
                    placeholder="+91 98765 43210"
                  />
                </View>
                <View style={{ flex: 1, minWidth: 150 }}>
                  <Field
                    testID="org-form-max-emp"
                    label="Max Employee Limit *"
                    value={form.max_employees}
                    onChangeText={(v) => setForm({ ...form, max_employees: v.replace(/\D/g, "") })}
                    keyboardType="number-pad"
                    placeholder="100"
                  />
                </View>
              </View>

              <Field
                testID="org-form-address"
                label="Address"
                value={form.address}
                onChangeText={(v) => setForm({ ...form, address: v })}
                placeholder="Campus / Street / Building"
              />

              <View style={styles.formRow}>
                <View style={{ flex: 1, minWidth: 130 }}>
                  <Field
                    testID="org-form-city"
                    label="City"
                    value={form.city}
                    onChangeText={(v) => setForm({ ...form, city: v })}
                    placeholder="Bengaluru"
                  />
                </View>
                <View style={{ flex: 1, minWidth: 130 }}>
                  <Field
                    testID="org-form-state"
                    label="State"
                    value={form.state}
                    onChangeText={(v) => setForm({ ...form, state: v })}
                    placeholder="Karnataka"
                  />
                </View>
                <View style={{ flex: 1, minWidth: 110 }}>
                  <Field
                    testID="org-form-pin"
                    label="PIN Code"
                    value={form.pin_code}
                    onChangeText={(v) => setForm({ ...form, pin_code: v })}
                    placeholder="560001"
                  />
                </View>
              </View>

              <View style={{ gap: 6 }}>
                <T variant="caption" color="muted">
                  Account Status *
                </T>
                <View style={styles.filterRow}>
                  {ORG_STATUSES.map((s) => (
                    <Pressable
                      key={s}
                      onPress={() => setForm({ ...form, status: s })}
                      style={[
                        styles.filterChip,
                        { backgroundColor: form.status === s ? colors.brandPrimary : colors.surfaceSecondary },
                      ]}
                    >
                      <T variant="caption" color={form.status === s ? "#FFFFFF" : "onSurface"}>
                        {s.toUpperCase()}
                      </T>
                    </Pressable>
                  ))}
                </View>
              </View>

              <View style={{ gap: 6 }}>
                <T variant="caption" color="muted">
                  Organisation Logo (Optional — JPG, PNG, WebP under 2 MB)
                </T>
                <View style={{ flexDirection: "row", alignItems: "center", gap: spacing.sm }}>
                  <Button
                    small
                    variant="secondary"
                    icon="image-outline"
                    title={pendingLogoAsset ? "Change Logo" : "Select Logo"}
                    onPress={() => pickLogo()}
                  />
                  {pendingLogoAsset && (
                    <T variant="caption" color="brandPrimary">
                      Logo ready ({pendingLogoAsset.fileName || "selected"})
                    </T>
                  )}
                </View>
              </View>

              {!!formError && (
                <T variant="bodyMedium" color="error" testID="org-form-error">
                  {formError}
                </T>
              )}
            </ScrollView>

            <View style={[styles.modalFooter, { borderTopColor: colors.divider }]}>
              <Button small variant="ghost" title="Cancel" onPress={() => setFormOpen(false)} />
              <Button
                testID="org-form-submit"
                small
                title={editingOrgId ? "Save Changes" : "Register Organisation"}
                icon="checkmark-circle-outline"
                loading={saveOrg.isPending || logoBusy}
                onPress={() => saveOrg.mutate()}
              />
            </View>
          </View>
        </View>
      </Modal>

      {/* Organisation Detail & HR Onboarding Modal */}
      <Modal visible={!!selectedOrgId} transparent animationType="fade" onRequestClose={() => setSelectedOrgId(null)}>
        <View style={styles.modalBackdrop}>
          <View style={[styles.modalCard, { backgroundColor: colors.surface, borderColor: colors.border }]} testID="sa-org-detail-modal">
            <View style={[styles.modalHeader, { borderBottomColor: colors.divider }]}>
              <View style={{ flex: 1 }}>
                <T variant="h2">{detailOrg?.name ?? "Organisation Details"}</T>
                <T variant="caption" color="muted">
                  {detailOrg ? `${detailOrg.org_type} · ID: ${detailOrg.id} · Code: ${detailOrg.joining_code}` : "Loading..."}
                </T>
              </View>
              {detailOrg && <StatusBadge status={detailOrg.status} />}
              <Pressable onPress={() => setSelectedOrgId(null)} hitSlop={8} style={{ marginLeft: 8 }}>
                <Ionicons name="close" size={22} color={colors.muted} />
              </Pressable>
            </View>

            <ScrollView contentContainerStyle={styles.modalScroll} keyboardShouldPersistTaps="handled">
              {detailOrg && (
                <>
                  {/* Organisation Profile Summary */}
                  <Card style={{ gap: 6 }}>
                    <View style={styles.sectionHeader}>
                      <T variant="h3">Organisation Details</T>
                      <View style={{ flexDirection: "row", gap: 6 }}>
                        <Button
                          small
                          variant="secondary"
                          icon="image-outline"
                          title="Logo"
                          loading={logoBusy}
                          onPress={() => pickLogo(detailOrg.id)}
                        />
                        {!!detailOrg.logo_url && (
                          <Button
                            small
                            variant="secondary"
                            icon="trash-outline"
                            title="Remove"
                            loading={logoBusy}
                            onPress={async () => {
                              setLogoBusy(true);
                              try {
                                await api(`/super-admin/organisations/${detailOrg.id}/logo`, { method: "DELETE" });
                                qc.invalidateQueries({ queryKey: ["sa-orgs"] });
                                qc.invalidateQueries({ queryKey: ["org-branding"] });
                                toast("Organisation logo removed");
                              } catch (e: any) {
                                toast(e?.message ?? "Could not remove logo", "error");
                              } finally {
                                setLogoBusy(false);
                              }
                            }}
                          />
                        )}
                        <Button
                          small
                          variant="secondary"
                          icon="create-outline"
                          title="Edit"
                          onPress={() => openEditModal(detailOrg)}
                        />
                      </View>
                    </View>
                    <T variant="body">Official Email: {detailOrg.official_email}</T>
                    <T variant="body">
                      Contact: {detailOrg.contact_person || "—"} ({detailOrg.mobile_number || "—"})
                    </T>
                    <T variant="body">
                      Address:{" "}
                      {[detailOrg.address, detailOrg.city, detailOrg.state, detailOrg.pin_code].filter(Boolean).join(", ") || "—"}
                    </T>
                    <T variant="body">
                      Employee Capacity: {detailOrg.employee_count ?? 0} / {detailOrg.max_employees ?? 100}
                    </T>
                    <View style={[styles.actions, { marginTop: 4 }]}>
                      {detailOrg.status !== "active" ? (
                        <Button
                          small
                          title={detailOrg.status === "suspended" ? "Reactivate Organisation" : "Activate Organisation"}
                          icon="checkmark-circle-outline"
                          onPress={() => updateOrgStatus.mutate({ id: detailOrg.id, status: "active" })}
                        />
                      ) : (
                        <Button
                          small
                          variant="danger"
                          title="Suspend Organisation"
                          icon="pause-circle-outline"
                          onPress={() => updateOrgStatus.mutate({ id: detailOrg.id, status: "suspended" })}
                        />
                      )}
                    </View>
                  </Card>

                  {/* HR Administrator Onboarding (matching 06-Onboarding.png) */}
                  <Card style={{ gap: spacing.sm }} testID="sa-hr-invite-card">
                    <T variant="h3">Invite HR admin</T>
                    <View style={{ flexDirection: "row", alignItems: "center", gap: spacing.md, backgroundColor: colors.attendancePanel, padding: spacing.md, borderRadius: radius.md, borderWidth: 1, borderColor: colors.border }}>
                      <Ionicons name="business-outline" size={22} color={colors.brandPrimary} />
                      <View style={{ width: 1, height: 22, backgroundColor: colors.border }} />
                      <T variant="h3" color="onSurface" style={{ flex: 1 }} numberOfLines={1}>
                        {detailOrg.name}
                      </T>
                    </View>
                    <View style={styles.formRow}>
                      <View style={{ flex: 1, minWidth: 180 }}>
                        <Field
                          testID="hr-invite-name"
                          label="Name *"
                          value={hrName}
                          onChangeText={setHrName}
                          placeholder="e.g. Anita Rao"
                        />
                      </View>
                      <View style={{ flex: 1, minWidth: 180 }}>
                        <Field
                          testID="hr-invite-email"
                          label="Work email *"
                          value={hrEmail}
                          onChangeText={setHrEmail}
                          keyboardType="email-address"
                          autoCapitalize="none"
                          placeholder="anita@institution.edu"
                        />
                      </View>
                    </View>
                    <View style={styles.formRow}>
                      <View style={{ flex: 1, minWidth: 160 }}>
                        <Field
                          testID="hr-invite-mobile"
                          label="Mobile Number *"
                          value={hrMobile}
                          onChangeText={setHrMobile}
                          keyboardType="phone-pad"
                          placeholder="+91 98765 43210"
                        />
                      </View>
                      <View style={{ flex: 1, minWidth: 140 }}>
                        <Field
                          testID="hr-invite-code"
                          label="Employee ID (Optional)"
                          value={hrCode}
                          onChangeText={setHrCode}
                          autoCapitalize="characters"
                          placeholder="Auto (HR001)"
                        />
                      </View>
                    </View>
                    {!!hrError && (
                      <T variant="caption" color="error" testID="hr-invite-error">
                        {hrError}
                      </T>
                    )}
                    <Button
                      testID="hr-invite-submit"
                      title="Send invitation"
                      icon="paper-plane-outline"
                      loading={sendHrInvite.isPending}
                      disabled={detailOrg.status === "suspended"}
                      onPress={() => sendHrInvite.mutate()}
                    />
                    <T variant="caption" color="muted" style={{ textAlign: "center" }}>
                      Link expires in 24 hours
                    </T>
                  </Card>

                  {/* HR Invitations Status List */}
                  <Card style={{ gap: spacing.sm }} testID="sa-hr-invitations-list">
                    <T variant="h3">HR Invitations ({orgDetail.data?.hr_invitations?.length ?? 0})</T>
                    {(orgDetail.data?.hr_invitations ?? []).length === 0 ? (
                      <T variant="caption" color="muted">
                        No HR invitations sent yet.
                      </T>
                    ) : (
                      (orgDetail.data?.hr_invitations ?? []).map((inv: any) => (
                        <View key={inv.id} style={[styles.invRow, { borderTopColor: colors.divider }]}>
                          <View style={{ flex: 1, gap: 2 }}>
                            <T variant="bodyMedium">
                              {inv.name} ({inv.employee_code})
                            </T>
                            <T variant="caption" color="muted">
                              {inv.email} · {inv.mobile_number}
                            </T>
                            <T variant="caption" color="muted">
                              Expires: {fmtDate(inv.expires_at)}
                              {inv.resent_count > 0 ? ` · Resent ${inv.resent_count}x` : ""}
                            </T>
                          </View>
                          <View style={{ alignItems: "flex-end", gap: 6 }}>
                            <StatusBadge status={inv.effective_status || inv.status} />
                            {(inv.effective_status === "pending" || inv.effective_status === "expired") && (
                              <View style={{ flexDirection: "row", gap: 6 }}>
                                <Button
                                  small
                                  variant="secondary"
                                  title="Resend"
                                  onPress={() => resendInvite.mutate(inv.id)}
                                />
                                <Button
                                  small
                                  variant="ghost"
                                  title="Revoke"
                                  onPress={() => revokeInvite.mutate(inv.id)}
                                />
                              </View>
                            )}
                          </View>
                        </View>
                      ))
                    )}
                  </Card>
                </>
              )}
            </ScrollView>
          </View>
        </View>
      </Modal>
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
  kpiGrid: {
    flexDirection: "row",
    flexWrap: "wrap",
    gap: spacing.sm,
  },
  kpiCard: {
    flex: 1,
    minWidth: 155,
    gap: 2,
  },
  sectionHeader: {
    flexDirection: "row",
    alignItems: "center",
    justifyContent: "space-between",
    gap: spacing.sm,
  },
  recentRow: {
    flexDirection: "row",
    alignItems: "center",
    gap: spacing.sm,
    paddingTop: spacing.xs + 2,
    borderTopWidth: StyleSheet.hairlineWidth,
  },
  orgToolbar: {
    flexDirection: "row",
    flexWrap: "wrap",
    gap: spacing.sm,
    alignItems: "flex-end",
  },
  filterRow: {
    flexDirection: "row",
    flexWrap: "wrap",
    gap: spacing.xs,
  },
  filterChip: {
    paddingHorizontal: 12,
    paddingVertical: 6,
    borderRadius: radius.pill,
  },
  orgTop: {
    flexDirection: "row",
    alignItems: "flex-start",
    gap: spacing.sm,
  },
  orgLogo: {
    width: 44,
    height: 44,
    borderRadius: radius.md,
  },
  orgLogoFallback: {
    width: 44,
    height: 44,
    borderRadius: radius.md,
    alignItems: "center",
    justifyContent: "center",
  },
  actions: {
    flexDirection: "row",
    flexWrap: "wrap",
    gap: spacing.sm,
  },
  modalBackdrop: {
    flex: 1,
    backgroundColor: "rgba(0,0,0,0.5)",
    justifyContent: "center",
    alignItems: "center",
    padding: spacing.md,
  },
  modalCard: {
    width: "100%",
    maxWidth: 680,
    maxHeight: "90%",
    borderRadius: radius.lg,
    borderWidth: 1,
    overflow: "hidden",
  },
  modalHeader: {
    flexDirection: "row",
    alignItems: "center",
    paddingHorizontal: spacing.lg,
    paddingVertical: spacing.md,
    borderBottomWidth: 1,
    gap: spacing.sm,
  },
  modalScroll: {
    padding: spacing.lg,
    gap: spacing.md,
  },
  modalFooter: {
    flexDirection: "row",
    justifyContent: "flex-end",
    gap: spacing.sm,
    paddingHorizontal: spacing.lg,
    paddingVertical: spacing.md,
    borderTopWidth: 1,
  },
  formRow: {
    flexDirection: "row",
    flexWrap: "wrap",
    gap: spacing.sm,
  },
  invRow: {
    flexDirection: "row",
    flexWrap: "wrap",
    alignItems: "center",
    gap: spacing.sm,
    paddingTop: spacing.sm,
    borderTopWidth: StyleSheet.hairlineWidth,
  },
  saSidebar: {
    width: 248,
    borderRightWidth: 1,
    height: "100%",
  },
  saSidebarBrand: {
    paddingHorizontal: spacing.lg,
    paddingVertical: spacing.lg,
    borderBottomWidth: 1,
    gap: spacing.xs,
  },
  saRolePill: {
    alignSelf: "flex-start",
    paddingHorizontal: 10,
    paddingVertical: 3,
    borderRadius: radius.pill,
  },
  saNavItem: {
    flexDirection: "row",
    alignItems: "center",
    gap: spacing.md,
    paddingHorizontal: spacing.md,
    minHeight: 44,
    borderRadius: radius.md,
  },
  saSidebarFooter: {
    padding: spacing.md,
    borderTopWidth: 1,
    gap: spacing.sm,
  },
  kpiIconWrap: {
    width: 34,
    height: 34,
    borderRadius: radius.md,
    alignItems: "center",
    justifyContent: "center",
  },
  tableHeaderRow: {
    flexDirection: "row",
    alignItems: "center",
    paddingHorizontal: spacing.md,
    paddingVertical: spacing.sm,
    borderBottomWidth: 1,
    gap: spacing.sm,
  },
  tableRow: {
    flexDirection: "row",
    alignItems: "center",
    paddingHorizontal: spacing.md,
    paddingVertical: spacing.md,
    gap: spacing.sm,
  },
});
