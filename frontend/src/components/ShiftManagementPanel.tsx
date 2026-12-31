/**
 * Stage 5F.2E.4 — Simplified Aqua Crystal HR Admin Shift Management & Summary Dashboard.
 * Located under HR Admin > Settings > Shift Management.
 *
 * Features:
 * - 4 clickable institution-scoped Summary Cards (Total, Assigned, Unassigned, Active Shifts)
 * - Paginated, searchable Employee Shift Overview (desktop table / mobile cards)
 * - Shift Templates CRUD (with AM/PM TimePicker12h & CalendarDatePicker)
 * - Plain-language Assign Shift (Employees, Temporary Shift, By Designation, By Department)
 * - Bulk assignment with existing-shift preview & detailed confirmation summary
 * - Shift History & Dry-Run Attendance Preview
 */
import { Ionicons } from "@react-native-vector-icons/ionicons";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useMemo, useState } from "react";
import { Pressable, ScrollView, StyleSheet, Switch, Text, TextInput, useWindowDimensions, View } from "react-native";

import { api } from "@/src/api";
import { CalendarDatePicker } from "@/src/components/CalendarDatePicker";
import { TimePicker12h } from "@/src/components/TimePicker12h";
import { Button, Card, Field, T } from "@/src/components/ui";
import { spacing, useTheme } from "@/src/theme";
import { useToast } from "@/src/toast";
import {
  buildShiftApiPayload,
  createDefaultShiftForm,
  formatDateDDMMYYYY,
  formatSaturdayRuleLabel,
  formatTime12h,
  formatWorkingDaysSummary,
  isOvernightShift,
  MISSED_CHECKOUT_OPTIONS,
  SATURDAY_RULE_OPTIONS,
  ShiftFormState,
  TEMPLATE_TYPE_OPTIONS,
  todayInTimezone,
  validateShiftForm,
  WEEKDAY_OPTIONS,
} from "@/src/utils/shift-helpers";

type SubTab = "employees" | "shifts" | "assignments" | "history" | "preview";
type AssignMode = "institution" | "department" | "designation" | "employees" | "override";
type OverviewStatus = "all" | "assigned" | "unassigned" | "default_shift";

export function ShiftManagementPanel() {
  const { colors } = useTheme();
  const { width } = useWindowDimensions();
  const isDesktop = width >= 900;
  const isTabletUp = width >= 768;
  const qc = useQueryClient();
  const toast = useToast();

  const [subTab, setSubTab] = useState<SubTab>("employees");
  const [searchText, setSearchText] = useState("");
  const [statusFilter, setStatusFilter] = useState<"all" | "active" | "inactive">("all");

  // Employee Shift Overview filters & pagination
  const [ovSearch, setOvSearch] = useState("");
  const [ovStatus, setOvStatus] = useState<OverviewStatus>("all");
  const [ovDept, setOvDept] = useState<string>("all");
  const [ovDesig, setOvDesig] = useState<string>("all");
  const [ovShiftId, setOvShiftId] = useState<string>("all");
  const [ovPage, setOvPage] = useState<number>(1);

  // Create / Edit Shift Form state
  const [formOpen, setFormOpen] = useState(false);
  const [editingShiftId, setEditingShiftId] = useState<string | null>(null);
  const [form, setForm] = useState<ShiftFormState>(() => createDefaultShiftForm());
  const [formError, setFormError] = useState<string | null>(null);

  // Summary query (powers top 4 cards + org timezone)
  const summaryQ = useQuery({
    queryKey: ["shift-summary"],
    queryFn: () => api<any>("/shifts/summary"),
  });
  const orgTz = summaryQ.data?.timezone || "Asia/Kolkata";
  const todayIso = summaryQ.data?.as_of_date || todayInTimezone(orgTz);

  // Assignments state
  const [assignMode, setAssignMode] = useState<AssignMode>("employees");
  const [assignShiftId, setAssignShiftId] = useState<string>("");
  const [assignEffFrom, setAssignEffFrom] = useState<string>(() => todayInTimezone("Asia/Kolkata"));
  const [assignEffTo, setAssignEffTo] = useState<string>("");
  const [assignReplaceExisting, setAssignReplaceExisting] = useState<boolean>(true);
  const [assignNotes, setAssignNotes] = useState<string>("");
  const [assignDeptId, setAssignDeptId] = useState<string>("");
  const [assignDesig, setAssignDesig] = useState<string>("");
  const [empSearch, setEmpSearch] = useState<string>("");
  const [empDeptFilter, setEmpDeptFilter] = useState<string>("all");
  const [selectedEmpMap, setSelectedEmpMap] = useState<Record<string, any>>({});
  const [confirmOpen, setConfirmOpen] = useState<boolean>(false);
  const [lastAssignReport, setLastAssignReport] = useState<any>(null);

  // History filter
  const [historyShiftId, setHistoryShiftId] = useState<string>("");

  // Attendance Preview state
  const [prevShiftId, setPrevShiftId] = useState<string>("");
  const [prevDate, setPrevDate] = useState<string>(() => todayInTimezone("Asia/Kolkata"));
  const [prevIn, setPrevIn] = useState<string>("09:10");
  const [prevOut, setPrevOut] = useState<string>("17:30");
  const [useMultiSession, setUseMultiSession] = useState<boolean>(false);
  const [prevIn2, setPrevIn2] = useState<string>("14:00");
  const [prevOut2, setPrevOut2] = useState<string>("18:00");
  const [prevResult, setPrevResult] = useState<any>(null);

  // Queries
  const shiftsQ = useQuery({
    queryKey: ["shift-templates"],
    queryFn: () => api<any[]>("/shifts/templates?include_inactive=true&include_counts=true"),
  });

  const overviewQ = useQuery({
    queryKey: ["shift-employees-overview", ovSearch, ovStatus, ovDept, ovDesig, ovShiftId, ovPage],
    queryFn: () => {
      const params = new URLSearchParams();
      params.set("page", String(ovPage));
      params.set("page_size", "20");
      params.set("status", ovStatus);
      if (ovSearch.trim()) params.set("search", ovSearch.trim());
      if (ovDept !== "all") params.set("department", ovDept);
      if (ovDesig !== "all") params.set("designation", ovDesig);
      if (ovShiftId !== "all") params.set("shift_id", ovShiftId);
      return api<any>(`/shifts/employees?${params.toString()}`);
    },
    enabled: subTab === "employees",
  });

  const assignPickerQ = useQuery({
    queryKey: ["shift-employees-assign", empSearch, empDeptFilter],
    queryFn: () => {
      const params = new URLSearchParams();
      params.set("page", "1");
      params.set("page_size", "100");
      params.set("status", "all");
      if (empSearch.trim()) params.set("search", empSearch.trim());
      if (empDeptFilter !== "all") params.set("department", empDeptFilter);
      return api<any>(`/shifts/employees?${params.toString()}`);
    },
    enabled: subTab === "assignments",
  });

  const deptsQ = useQuery({
    queryKey: ["shift-mgmt-depts"],
    queryFn: () => api<any[]>("/org-admin/departments"),
    enabled: subTab === "assignments" || subTab === "employees",
  });
  const rostersQ = useQuery({
    queryKey: ["shift-mgmt-rosters"],
    queryFn: () => api<any[]>("/rosters"),
    enabled: subTab === "assignments",
  });
  const historyQ = useQuery({
    queryKey: ["shift-mgmt-history", historyShiftId],
    queryFn: () => api<any[]>(historyShiftId ? `/shifts/history?shift_id=${encodeURIComponent(historyShiftId)}` : "/shifts/history"),
    enabled: subTab === "history",
  });

  const shifts = useMemo(() => shiftsQ.data ?? [], [shiftsQ.data]);
  const activeShifts = useMemo(() => shifts.filter((s) => s.active !== false), [shifts]);

  const filteredShifts = useMemo(() => {
    const q = searchText.trim().toLowerCase();
    return shifts.filter((s) => {
      if (statusFilter === "active" && s.active === false) return false;
      if (statusFilter === "inactive" && s.active !== false) return false;
      if (q && !String(s.name || "").toLowerCase().includes(q) && !String(s.template_type || "").toLowerCase().includes(q)) {
        return false;
      }
      return true;
    });
  }, [shifts, searchText, statusFilter]);

  const departments = useMemo(() => deptsQ.data ?? [], [deptsQ.data]);
  const assignEmployees = useMemo(() => assignPickerQ.data?.items ?? [], [assignPickerQ.data]);
  const selectedEmpList = useMemo(() => Object.values(selectedEmpMap), [selectedEmpMap]);
  const selectedEmpIds = useMemo(() => Object.keys(selectedEmpMap), [selectedEmpMap]);

  const uniqueDesignations = useMemo(() => {
    const fromFacets = assignPickerQ.data?.facets?.designations ?? overviewQ.data?.facets?.designations ?? [];
    return Array.from(new Set(fromFacets as string[])).sort();
  }, [assignPickerQ.data, overviewQ.data]);

  const invalidateAllShiftQueries = () => {
    qc.invalidateQueries({ queryKey: ["shift-summary"] });
    qc.invalidateQueries({ queryKey: ["shift-employees-overview"] });
    qc.invalidateQueries({ queryKey: ["shift-employees-assign"] });
    qc.invalidateQueries({ queryKey: ["shift-templates"] });
    qc.invalidateQueries({ queryKey: ["shift-mgmt-rosters"] });
    qc.invalidateQueries({ queryKey: ["shift-mgmt-history"] });
    qc.invalidateQueries({ queryKey: ["dashboard"] });
    qc.invalidateQueries({ queryKey: ["my-today-shift"] });
    qc.invalidateQueries({ queryKey: ["roster-schedule"] });
  };

  // Mutations
  const saveShiftMut = useMutation({
    mutationFn: async () => {
      const err = validateShiftForm(form);
      if (err) throw new Error(err);
      const payload = buildShiftApiPayload(form);
      if (editingShiftId) {
        return api(`/shifts/templates/${editingShiftId}`, { method: "PUT", body: payload });
      }
      return api("/shifts/templates", { method: "POST", body: payload });
    },
    onSuccess: () => {
      setFormOpen(false);
      setEditingShiftId(null);
      setFormError(null);
      invalidateAllShiftQueries();
      toast(editingShiftId ? "Shift updated successfully" : "Shift created successfully");
    },
    onError: (e: any) => {
      setFormError(e?.message || "Failed to save shift");
      toast(e?.message || "Failed to save shift", "error");
    },
  });

  const duplicateShiftMut = useMutation({
    mutationFn: (shiftId: string) => api(`/shifts/templates/${shiftId}/duplicate`, { method: "POST", body: {} }),
    onSuccess: () => {
      invalidateAllShiftQueries();
      toast("Shift duplicated");
    },
    onError: (e: any) => toast(e?.message || "Duplicate failed", "error"),
  });

  const toggleStatusMut = useMutation({
    mutationFn: ({ id, active }: { id: string; active: boolean }) =>
      api(`/shifts/templates/${id}/status`, { method: "PATCH", body: { active } }),
    onSuccess: (_res, vars) => {
      invalidateAllShiftQueries();
      toast(vars.active ? "Shift activated" : "Shift deactivated");
    },
    onError: (e: any) => toast(e?.message || "Status update failed", "error"),
  });

  const assignMut = useMutation({
    mutationFn: async () => {
      const sid = assignShiftId || activeShifts[0]?.id;
      if (!sid) throw new Error("Please select an active shift.");
      if (!/^\d{4}-\d{2}-\d{2}$/.test(assignEffFrom.trim())) throw new Error("Please choose a valid Start Date.");
      if (assignEffTo.trim() && assignEffTo.trim() < assignEffFrom.trim()) {
        throw new Error("End Date cannot be earlier than Start Date.");
      }
      if (assignMode === "institution") {
        await api<any>(`/shifts/templates/${sid}`, {
          method: "PUT",
          body: { is_default: true },
        });
        return { assigned_count: 1, failed_count: 0, assigned: [{ id: sid, scope: "institution" }], failed: [] };
      }
      if (assignMode === "employees" || assignMode === "override") {
        if (selectedEmpIds.length === 0) throw new Error("Select at least one employee.");
        if (selectedEmpIds.length === 1) {
          const doc = await api<any>("/rosters", {
            method: "POST",
            body: {
              scope: assignMode === "override" ? "override" : "employee",
              user_id: selectedEmpIds[0],
              shift_id: sid,
              effective_from: assignEffFrom.trim(),
              effective_to: assignEffTo.trim() || null,
              auto_close_previous: assignReplaceExisting,
              notes: assignNotes.trim(),
            },
          });
          return { assigned_count: 1, failed_count: 0, assigned: [doc], failed: [] };
        }
        return api<any>("/rosters/bulk", {
          method: "POST",
          body: {
            scope: assignMode === "override" ? "override" : "employee",
            user_ids: selectedEmpIds,
            shift_id: sid,
            effective_from: assignEffFrom.trim(),
            effective_to: assignEffTo.trim() || null,
            auto_close_previous: assignReplaceExisting,
            notes: assignNotes.trim(),
          },
        });
      }
      if (assignMode === "department") {
        if (!assignDeptId) throw new Error("Please select a department.");
        const doc = await api<any>("/rosters", {
          method: "POST",
          body: {
            scope: "department",
            department_id: assignDeptId,
            shift_id: sid,
            effective_from: assignEffFrom.trim(),
            effective_to: assignEffTo.trim() || null,
            auto_close_previous: assignReplaceExisting,
            notes: assignNotes.trim(),
          },
        });
        return { assigned_count: 1, failed_count: 0, assigned: [doc], failed: [] };
      }
      if (!assignDesig.trim()) throw new Error("Please select or enter a designation.");
      const doc = await api<any>("/rosters", {
        method: "POST",
        body: {
          scope: "designation",
          designation: assignDesig.trim(),
          shift_id: sid,
          effective_from: assignEffFrom.trim(),
          effective_to: assignEffTo.trim() || null,
          auto_close_previous: assignReplaceExisting,
          notes: assignNotes.trim(),
        },
      });
      return { assigned_count: 1, failed_count: 0, assigned: [doc], failed: [] };
    },
    onSuccess: (report) => {
      setConfirmOpen(false);
      setLastAssignReport(report);
      setSelectedEmpMap({});
      invalidateAllShiftQueries();
      if ((report.failed_count ?? 0) > 0) {
        toast(`Assigned ${report.assigned_count}, ${report.failed_count} needed attention`, "error");
      } else {
        toast(`Successfully assigned ${report.assigned_count} shift(s)`);
      }
    },
    onError: (e: any) => {
      setConfirmOpen(false);
      toast(e?.message || "Assignment failed", "error");
    },
  });

  const removeOverrideMut = useMutation({
    mutationFn: (userId: string) =>
      api<any>(`/shifts/employees/${userId}/remove-override`, { method: "POST" }),
    onSuccess: (res) => {
      invalidateAllShiftQueries();
      const rs = res?.resolved_shift;
      toast(
        rs?.name
          ? `Individual override removed — now inheriting ${rs.name} (${rs.shift_start_12h} – ${rs.shift_end_12h})`
          : "Individual override removed — employee now inherits applicable shift",
      );
    },
    onError: (e: any) => toast(e?.message || "Could not remove individual override", "error"),
  });

  const pickerItems = useMemo(() => assignPickerQ.data?.items ?? [], [assignPickerQ.data?.items]);
  const designationCounts = useMemo(() => {
    const counts: Record<string, number> = {};
    for (const emp of pickerItems) {
      const dg = String(emp.designation || "").trim();
      if (dg) counts[dg] = (counts[dg] || 0) + 1;
    }
    return counts;
  }, [pickerItems]);
  const designationMatches = useMemo(() => {
    const target = assignDesig.trim().toLowerCase();
    if (!target) return { all: [] as any[], shadowed: [] as any[], inheriting: [] as any[] };
    const all = pickerItems.filter((e: any) => String(e.designation || "").trim().toLowerCase() === target);
    const shadowed = all.filter((e: any) => e.assignment_source === "Individual" || e.assignment_source === "Temporary Override");
    const inheriting = all.filter((e: any) => e.assignment_source !== "Individual" && e.assignment_source !== "Temporary Override");
    return { all, shadowed, inheriting };
  }, [pickerItems, assignDesig]);

  const cancelRosterMut = useMutation({
    mutationFn: (rid: string) => api(`/rosters/${rid}`, { method: "DELETE" }),
    onSuccess: () => {
      invalidateAllShiftQueries();
      toast("Shift assignment removed");
    },
    onError: (e: any) => toast(e?.message || "Could not remove assignment", "error"),
  });

  const previewMut = useMutation({
    mutationFn: () => {
      const sid = prevShiftId || activeShifts[0]?.id || null;
      const body: Record<string, any> = {
        date: prevDate.trim(),
        punch_in: prevIn,
        punch_out: prevOut,
        shift_id: sid,
      };
      if (useMultiSession) {
        body.sessions = [
          { in: prevIn, out: prevOut },
          { in: prevIn2, out: prevOut2 },
        ];
      }
      return api<any>("/shifts/preview-calculation", { method: "POST", body });
    },
    onSuccess: (res) => setPrevResult(res),
    onError: (e: any) => toast(e?.message || "Preview failed", "error"),
  });

  const openCreateForm = () => {
    setEditingShiftId(null);
    setForm(createDefaultShiftForm());
    setFormError(null);
    setSubTab("shifts");
    setFormOpen(true);
  };

  const openEditForm = (s: any) => {
    setEditingShiftId(s.id);
    setForm(createDefaultShiftForm(s));
    setFormError(null);
    setFormOpen(true);
  };

  const openChangeShiftForEmployee = (emp: any) => {
    setAssignMode("employees");
    setSelectedEmpMap({ [emp.user_id]: emp });
    setConfirmOpen(false);
    setLastAssignReport(null);
    setSubTab("assignments");
  };

  const toggleWorkingDay = (dayKey: string) => {
    setForm((prev) => {
      const exists = prev.working_days.includes(dayKey);
      const next = exists ? prev.working_days.filter((d) => d !== dayKey) : [...prev.working_days, dayKey];
      return { ...prev, working_days: next };
    });
  };

  const toggleCustomSaturday = (nth: number) => {
    setForm((prev) => {
      const exists = prev.off_saturdays.includes(nth);
      const next = exists ? prev.off_saturdays.filter((n) => n !== nth) : [...prev.off_saturdays, nth].sort();
      return { ...prev, off_saturdays: next };
    });
  };

  const toggleSelectEmp = (emp: any) => {
    setSelectedEmpMap((prev) => {
      const copy = { ...prev };
      if (copy[emp.user_id]) {
        delete copy[emp.user_id];
      } else {
        copy[emp.user_id] = emp;
      }
      return copy;
    });
  };

  const selectAllMatching = () => {
    setSelectedEmpMap((prev) => {
      const copy = { ...prev };
      for (const e of assignEmployees) {
        copy[e.user_id] = e;
      }
      return copy;
    });
  };

  const overnightDetected = isOvernightShift(form.shift_start, form.shift_end);
  const selectedTargetShift = activeShifts.find((s) => s.id === (assignShiftId || activeShifts[0]?.id));
  const affectedPrevShifts = useMemo(() => {
    const names = new Set<string>();
    for (const e of selectedEmpList) {
      if (e.current_shift_name) names.add(`${e.current_shift_name} (${e.assignment_source})`);
    }
    return Array.from(names);
  }, [selectedEmpList]);
  const existingExplicitCount = useMemo(
    () => selectedEmpList.filter((e) => e.assignment_status === "assigned").length,
    [selectedEmpList],
  );

  const summary = summaryQ.data ?? {
    total_employees: 0,
    assigned_employees: 0,
    unassigned_employees: 0,
    default_shift_employees: 0,
    active_shifts: activeShifts.length,
  };

  const scopeFriendlyLabel = (sc: string) => {
    if (sc === "override") return "Temporary Shift";
    if (sc === "employee") return "Individual";
    if (sc === "designation") return "By Designation";
    if (sc === "department") return "By Department";
    return "Shift";
  };

  return (
    <View testID="shift-management-dashboard" style={{ gap: spacing.md }}>
      {/* Clean Aqua Crystal Header */}
      <View style={styles.heroBanner}>
        <View style={{ flex: 1, gap: 4 }}>
          <Text style={styles.heroTitle}>Shift Management</Text>
          <Text style={styles.heroSub}>
            Manage institutional shifts, assign staff effortlessly, and preview working hours.
          </Text>
        </View>
        <Button
          testID="create-new-shift-btn"
          title="+ Create New Shift"
          onPress={openCreateForm}
        />
      </View>

      {/* 4 Clickable Summary Cards (2x2 Mobile, 4-Column Desktop) */}
      <View testID="shift-summary-cards" style={styles.summaryGrid}>
        {[
          {
            key: "total",
            testID: "summary-card-total",
            title: "Total Employees",
            value: summary.total_employees,
            sub: "Active institutional staff",
            bg: "#EFF6FF",
            border: "#BFDBFE",
            accent: "#2563EB",
            icon: "people-outline" as const,
            onPress: () => {
              setOvStatus("all");
              setOvPage(1);
              setSubTab("employees");
              setFormOpen(false);
            },
          },
          {
            key: "assigned",
            testID: "summary-card-assigned",
            title: "Assigned Employees",
            value: summary.assigned_employees,
            sub: "Explicit shift assigned",
            bg: "#ECFDF5",
            border: "#A7F3D0",
            accent: "#059669",
            icon: "checkmark-circle-outline" as const,
            onPress: () => {
              setOvStatus("assigned");
              setOvPage(1);
              setSubTab("employees");
              setFormOpen(false);
            },
          },
          {
            key: "unassigned",
            testID: "summary-card-unassigned",
            title: "Unassigned Employees",
            value: summary.unassigned_employees,
            sub: "Using Default Shift",
            bg: "#FFFBEB",
            border: "#FDE68A",
            accent: "#D97706",
            icon: "alert-circle-outline" as const,
            onPress: () => {
              setOvStatus("unassigned");
              setOvPage(1);
              setSubTab("employees");
              setFormOpen(false);
            },
          },
          {
            key: "active_shifts",
            testID: "summary-card-active-shifts",
            title: "Active Shifts",
            value: summary.active_shifts,
            sub: "Configured templates",
            bg: "#DDF8F5",
            border: "#99F6E4",
            accent: "#0F766E",
            icon: "time-outline" as const,
            onPress: () => {
              setStatusFilter("active");
              setSubTab("shifts");
              setFormOpen(false);
            },
          },
        ].map((card) => (
          <Pressable
            key={card.key}
            testID={card.testID}
            onPress={card.onPress}
            style={({ pressed }) => [
              styles.summaryCard,
              {
                width: isTabletUp ? "23.8%" : "48.2%",
                backgroundColor: card.bg,
                borderColor: card.border,
                opacity: pressed ? 0.88 : 1,
              },
            ]}
          >
            <View style={{ flexDirection: "row", alignItems: "center", justifyContent: "space-between" }}>
              <Text style={{ fontSize: 12, fontWeight: "700", color: "#334155" }}>{card.title}</Text>
              <Ionicons name={card.icon} size={18} color={card.accent} />
            </View>
            <Text style={{ fontSize: 26, fontWeight: "800", color: card.accent }}>{card.value}</Text>
            <Text style={{ fontSize: 11, color: "#475569" }}>{card.sub}</Text>
          </Pressable>
        ))}
      </View>

      {/* Navigation Sub-Tabs */}
      <ScrollView horizontal showsHorizontalScrollIndicator={false} contentContainerStyle={styles.subTabRow}>
        {(
          [
            { key: "employees", label: "Employee Overview", icon: "people-outline" },
            { key: "shifts", label: "Shifts", icon: "time-outline" },
            { key: "assignments", label: "Assign Shift", icon: "swap-horizontal-outline" },
            { key: "history", label: "History", icon: "document-text-outline" },
            { key: "preview", label: "Preview", icon: "calculator-outline" },
          ] as { key: SubTab; label: string; icon: any }[]
        ).map((t) => {
          const active = subTab === t.key;
          return (
            <Pressable
              key={t.key}
              testID={`shift-subtab-${t.key}`}
              onPress={() => {
                setSubTab(t.key);
                if (t.key !== "shifts") setFormOpen(false);
              }}
              style={[
                styles.subTabPill,
                {
                  backgroundColor: active ? "#2563EB" : "#FFFFFF",
                  borderColor: active ? "#2563EB" : "#CBD5E1",
                },
              ]}
            >
              <Ionicons name={t.icon} size={16} color={active ? "#FFFFFF" : "#334155"} />
              <Text style={{ fontSize: 13, fontWeight: "700", color: active ? "#FFFFFF" : "#0F172A" }}>
                {t.label}
              </Text>
            </Pressable>
          );
        })}
      </ScrollView>

      {/* ============================================================
          SUB-TAB 0: EMPLOYEE SHIFT OVERVIEW (PAGINATED TABLE / CARDS)
         ============================================================ */}
      {subTab === "employees" && (
        <View testID="employee-shift-overview" style={{ gap: spacing.md }}>
          <Card style={{ gap: spacing.sm }}>
            <View style={styles.filterRow}>
              <View style={[styles.searchBox, { borderColor: colors.border }]}>
                <Ionicons name="search-outline" size={17} color={colors.muted} />
                <TextInput
                  testID="overview-search-input"
                  value={ovSearch}
                  onChangeText={(v) => {
                    setOvSearch(v);
                    setOvPage(1);
                  }}
                  placeholder="Search by employee name, ID, department, or designation..."
                  placeholderTextColor={colors.muted}
                  style={{ flex: 1, fontSize: 14, color: colors.onSurface }}
                />
              </View>
            </View>

            {/* Status filter pills */}
            <View style={styles.chipWrap}>
              {(
                [
                  { key: "all", label: "All Employees" },
                  { key: "assigned", label: "Assigned" },
                  { key: "unassigned", label: "Unassigned" },
                  { key: "default_shift", label: "Default Shift" },
                ] as { key: OverviewStatus; label: string }[]
              ).map((st) => {
                const active = ovStatus === st.key;
                return (
                  <Pressable
                    key={st.key}
                    testID={`overview-filter-${st.key}`}
                    onPress={() => {
                      setOvStatus(st.key);
                      setOvPage(1);
                    }}
                    style={[
                      styles.chip,
                      {
                        backgroundColor: active ? "#2563EB" : "#F8FAFC",
                        borderColor: active ? "#2563EB" : "#CBD5E1",
                      },
                    ]}
                  >
                    <Text style={{ fontSize: 12, fontWeight: "700", color: active ? "#FFFFFF" : "#334155" }}>
                      {st.label}
                    </Text>
                  </Pressable>
                );
              })}
            </View>

            {/* Department & Shift filters */}
            <ScrollView horizontal showsHorizontalScrollIndicator={false} contentContainerStyle={{ gap: 6 }}>
              <Pressable
                onPress={() => { setOvDept("all"); setOvPage(1); }}
                style={[styles.chip, { backgroundColor: ovDept === "all" ? "#EFF6FF" : "#FFFFFF", borderColor: ovDept === "all" ? "#2563EB" : "#E2E8F0" }]}
              >
                <Text style={{ fontSize: 12, fontWeight: "600", color: ovDept === "all" ? "#2563EB" : "#475569" }}>All Departments</Text>
              </Pressable>
              {departments.map((d) => (
                <Pressable
                  key={d.id}
                  onPress={() => { setOvDept(d.name); setOvPage(1); }}
                  style={[styles.chip, { backgroundColor: ovDept === d.name ? "#EFF6FF" : "#FFFFFF", borderColor: ovDept === d.name ? "#2563EB" : "#E2E8F0" }]}
                >
                  <Text style={{ fontSize: 12, fontWeight: "600", color: ovDept === d.name ? "#2563EB" : "#475569" }}>{d.name}</Text>
                </Pressable>
              ))}
              <Pressable
                onPress={() => { setOvShiftId("all"); setOvPage(1); }}
                style={[styles.chip, { backgroundColor: ovShiftId === "all" ? "#DDF8F5" : "#FFFFFF", borderColor: ovShiftId === "all" ? "#0F766E" : "#E2E8F0" }]}
              >
                <Text style={{ fontSize: 12, fontWeight: "600", color: ovShiftId === "all" ? "#0F766E" : "#475569" }}>All Shifts</Text>
              </Pressable>
              {activeShifts.map((s) => (
                <Pressable
                  key={s.id}
                  onPress={() => { setOvShiftId(s.id); setOvPage(1); }}
                  style={[styles.chip, { backgroundColor: ovShiftId === s.id ? "#DDF8F5" : "#FFFFFF", borderColor: ovShiftId === s.id ? "#0F766E" : "#E2E8F0" }]}
                >
                  <Text style={{ fontSize: 12, fontWeight: "600", color: ovShiftId === s.id ? "#0F766E" : "#475569" }}>{s.name}</Text>
                </Pressable>
              ))}
              {uniqueDesignations.length > 0 && (
                <>
                  <Pressable
                    onPress={() => { setOvDesig("all"); setOvPage(1); }}
                    style={[styles.chip, { backgroundColor: ovDesig === "all" ? "#EDE9FE" : "#FFFFFF", borderColor: ovDesig === "all" ? "#7C3AED" : "#E2E8F0" }]}
                  >
                    <Text style={{ fontSize: 12, fontWeight: "600", color: ovDesig === "all" ? "#6D28D9" : "#475569" }}>All Designations</Text>
                  </Pressable>
                  {uniqueDesignations.map((dg) => (
                    <Pressable
                      key={dg}
                      onPress={() => { setOvDesig(dg); setOvPage(1); }}
                      style={[styles.chip, { backgroundColor: ovDesig === dg ? "#EDE9FE" : "#FFFFFF", borderColor: ovDesig === dg ? "#7C3AED" : "#E2E8F0" }]}
                    >
                      <Text style={{ fontSize: 12, fontWeight: "600", color: ovDesig === dg ? "#6D28D9" : "#475569" }}>{dg}</Text>
                    </Pressable>
                  ))}
                </>
              )}
            </ScrollView>
          </Card>

          {/* Employee List: Desktop Table vs Mobile Cards */}
          {(() => {
            const rows: any[] = overviewQ.data?.items ?? [];
            const total: number = overviewQ.data?.total ?? 0;
            const totalPages: number = overviewQ.data?.total_pages ?? 1;
            if (rows.length === 0) {
              return (
                <Card style={{ alignItems: "center", paddingVertical: 28, gap: 6 }}>
                  <Ionicons name="people-outline" size={30} color="#94A3B8" />
                  <T variant="bodyMedium">No matching employees found</T>
                  <T variant="caption" color="muted">Try adjusting your search or filter selection.</T>
                </Card>
              );
            }
            return (
              <Card style={{ gap: 10 }}>
                <View style={{ flexDirection: "row", justifyContent: "space-between", alignItems: "center" }}>
                  <Text style={{ fontSize: 14, fontWeight: "700", color: "#0F172A" }}>
                    Showing {rows.length} of {total} employee(s)
                  </Text>
                  <Text style={{ fontSize: 12, color: "#64748B" }}>
                    Page {ovPage} of {totalPages}
                  </Text>
                </View>

                {isDesktop ? (
                  <View style={styles.tableWrap}>
                    <View style={styles.tableHeader}>
                      <Text style={[styles.th, { flex: 2 }]}>Employee</Text>
                      <Text style={[styles.th, { flex: 1.5 }]}>Department &amp; Role</Text>
                      <Text style={[styles.th, { flex: 1.8 }]}>Current Shift</Text>
                      <Text style={[styles.th, { flex: 1.1 }]}>Source</Text>
                      <Text style={[styles.th, { flex: 1.2 }]}>Effective Dates</Text>
                      <Text style={[styles.th, { width: 112, textAlign: "right" }]}>Action</Text>
                    </View>
                    {rows.map((emp) => {
                      const isAssigned = emp.assignment_status === "assigned";
                      return (
                        <View key={emp.user_id} style={styles.tableRow}>
                          <View style={{ flex: 2 }}>
                            <Text style={{ fontSize: 13, fontWeight: "700", color: "#0F172A" }}>{emp.name}</Text>
                            <Text style={{ fontSize: 11, color: "#64748B" }}>{emp.employee_code || emp.user_id}</Text>
                          </View>
                          <View style={{ flex: 1.5 }}>
                            <Text style={{ fontSize: 12, color: "#0F172A" }}>{emp.department || "—"}</Text>
                            <Text style={{ fontSize: 11, color: "#64748B" }}>{emp.designation || "—"}</Text>
                          </View>
                          <View style={{ flex: 1.8 }}>
                            <Text style={{ fontSize: 13, fontWeight: "700", color: "#2563EB" }}>{emp.current_shift_name}</Text>
                            <Text style={{ fontSize: 11, color: "#475569" }}>
                              {emp.shift_start_12h || formatTime12h(emp.shift_start)} – {emp.shift_end_12h || formatTime12h(emp.shift_end)}
                            </Text>
                          </View>
                          <View style={{ flex: 1.1 }}>
                            <View style={[styles.badge, { alignSelf: "flex-start", backgroundColor: isAssigned ? "#ECFDF5" : "#FFFBEB" }]}>
                              <Text style={{ fontSize: 11, fontWeight: "700", color: isAssigned ? "#047857" : "#B45309" }}>
                                {emp.assignment_source}
                              </Text>
                            </View>
                          </View>
                          <View style={{ flex: 1.2 }}>
                            <Text style={{ fontSize: 11, color: "#475569" }}>
                              {emp.effective_from
                                ? `${formatDateDDMMYYYY(emp.effective_from)}${emp.effective_to ? ` – ${formatDateDDMMYYYY(emp.effective_to)}` : " onwards"}`
                                : "Institution Default"}
                            </Text>
                          </View>
                          <View style={{ width: 148, alignItems: "flex-end", gap: 4 }}>
                            <Pressable
                              testID={`change-shift-${emp.user_id}`}
                              onPress={() => openChangeShiftForEmployee(emp)}
                              style={styles.actionBtn}
                            >
                              <Text style={styles.actionBtnText}>Change Shift</Text>
                            </Pressable>
                            {emp.assignment_source === "Individual" && (
                              <Pressable
                                testID={`remove-override-${emp.user_id}`}
                                onPress={() => removeOverrideMut.mutate(emp.user_id)}
                                disabled={removeOverrideMut.isPending}
                                style={[styles.actionBtn, { backgroundColor: "#FEF2F2", borderColor: "#FECACA" }]}
                              >
                                <Text style={[styles.actionBtnText, { color: "#B91C1C" }]}>Remove Override</Text>
                              </Pressable>
                            )}
                          </View>
                        </View>
                      );
                    })}
                  </View>
                ) : (
                  <View style={{ gap: 8 }}>
                    {rows.map((emp) => {
                      const isAssigned = emp.assignment_status === "assigned";
                      return (
                        <View key={emp.user_id} style={styles.mobileEmpCard}>
                          <View style={{ flexDirection: "row", justifyContent: "space-between", alignItems: "flex-start", gap: 8 }}>
                            <View style={{ flex: 1 }}>
                              <Text style={{ fontSize: 14, fontWeight: "700", color: "#0F172A" }}>{emp.name}</Text>
                              <Text style={{ fontSize: 12, color: "#64748B" }}>
                                {emp.employee_code || emp.user_id} · {emp.department || "No Dept"} · {emp.designation || "Staff"}
                              </Text>
                            </View>
                            <View style={[styles.badge, { backgroundColor: isAssigned ? "#ECFDF5" : "#FFFBEB" }]}>
                              <Text style={{ fontSize: 11, fontWeight: "700", color: isAssigned ? "#047857" : "#B45309" }}>
                                {emp.assignment_source}
                              </Text>
                            </View>
                          </View>
                          <View style={{ flexDirection: "row", justifyContent: "space-between", alignItems: "center", gap: 8 }}>
                            <View style={{ flex: 1 }}>
                              <Text style={{ fontSize: 13, fontWeight: "700", color: "#2563EB" }}>
                                {emp.current_shift_name} ({emp.shift_start_12h || formatTime12h(emp.shift_start)} – {emp.shift_end_12h || formatTime12h(emp.shift_end)})
                              </Text>
                              <Text style={{ fontSize: 11, color: "#64748B" }}>
                                {emp.effective_from
                                  ? `From ${formatDateDDMMYYYY(emp.effective_from)}${emp.effective_to ? ` to ${formatDateDDMMYYYY(emp.effective_to)}` : ""}`
                                  : "Using Institution Default Shift"}
                              </Text>
                            </View>
                            <View style={{ gap: 6, alignItems: "flex-end" }}>
                              <Pressable
                                testID={`change-shift-${emp.user_id}`}
                                onPress={() => openChangeShiftForEmployee(emp)}
                                style={styles.actionBtn}
                              >
                                <Text style={styles.actionBtnText}>Change Shift</Text>
                              </Pressable>
                              {emp.assignment_source === "Individual" && (
                                <Pressable
                                  testID={`remove-override-${emp.user_id}`}
                                  onPress={() => removeOverrideMut.mutate(emp.user_id)}
                                  disabled={removeOverrideMut.isPending}
                                  style={[styles.actionBtn, { backgroundColor: "#FEF2F2", borderColor: "#FECACA" }]}
                                >
                                  <Text style={[styles.actionBtnText, { color: "#B91C1C" }]}>Remove Override</Text>
                                </Pressable>
                              )}
                            </View>
                          </View>
                        </View>
                      );
                    })}
                  </View>
                )}

                {totalPages > 1 && (
                  <View style={styles.paginationRow}>
                    <Pressable
                      disabled={ovPage <= 1}
                      onPress={() => setOvPage((p) => Math.max(1, p - 1))}
                      style={[styles.actionBtn, { opacity: ovPage <= 1 ? 0.45 : 1 }]}
                    >
                      <Text style={styles.actionBtnText}>Previous</Text>
                    </Pressable>
                    <Text style={{ fontSize: 12, fontWeight: "600", color: "#475569" }}>
                      Page {ovPage} / {totalPages}
                    </Text>
                    <Pressable
                      disabled={ovPage >= totalPages}
                      onPress={() => setOvPage((p) => Math.min(totalPages, p + 1))}
                      style={[styles.actionBtn, { opacity: ovPage >= totalPages ? 0.45 : 1 }]}
                    >
                      <Text style={styles.actionBtnText}>Next</Text>
                    </Pressable>
                  </View>
                )}
              </Card>
            );
          })()}
        </View>
      )}

      {/* ============================================================
          SUB-TAB 1: SHIFTS LIST & CREATE/EDIT FORM
         ============================================================ */}
      {subTab === "shifts" && !formOpen && (
        <View style={{ gap: spacing.md }}>
          <Card style={{ gap: spacing.sm }}>
            <View style={styles.filterRow}>
              <View style={[styles.searchBox, { borderColor: colors.border }]}>
                <Ionicons name="search-outline" size={17} color={colors.muted} />
                <TextInput
                  testID="shift-search-input"
                  value={searchText}
                  onChangeText={setSearchText}
                  placeholder="Search shifts by name or type..."
                  placeholderTextColor={colors.muted}
                  style={{ flex: 1, fontSize: 14, color: colors.onSurface }}
                />
              </View>
              <View style={{ flexDirection: "row", gap: 6 }}>
                {(["all", "active", "inactive"] as const).map((st) => (
                  <Pressable
                    key={st}
                    onPress={() => setStatusFilter(st)}
                    style={[
                      styles.chip,
                      {
                        backgroundColor: statusFilter === st ? "#EFF6FF" : "#F8FAFC",
                        borderColor: statusFilter === st ? "#2563EB" : "#E2E8F0",
                      },
                    ]}
                  >
                    <Text style={{ fontSize: 12, fontWeight: "700", color: statusFilter === st ? "#2563EB" : "#475569" }}>
                      {st[0].toUpperCase() + st.slice(1)}
                    </Text>
                  </Pressable>
                ))}
              </View>
            </View>
          </Card>

          {filteredShifts.length === 0 ? (
            <Card style={{ alignItems: "center", paddingVertical: 28, gap: 8 }}>
              <Ionicons name="time-outline" size={32} color="#94A3B8" />
              <T variant="bodyMedium">No shifts found</T>
              <T variant="caption" color="muted">Create your institution&apos;s default or department shift to get started.</T>
            </Card>
          ) : (
            filteredShifts.map((s) => {
              const isInactive = s.active === false;
              const isOvernight = Boolean(s.is_overnight || isOvernightShift(s.shift_start, s.shift_end));
              return (
                <Card key={s.id} testID={`shift-card-${s.id}`} style={{ gap: 10, opacity: isInactive ? 0.72 : 1 }}>
                  <View style={{ flexDirection: "row", justifyContent: "space-between", alignItems: "flex-start", gap: 10, flexWrap: "wrap" }}>
                    <View style={{ flex: 1, minWidth: 180, gap: 4 }}>
                      <View style={{ flexDirection: "row", alignItems: "center", gap: 6, flexWrap: "wrap" }}>
                        <Text style={{ fontSize: 16, fontWeight: "700", color: "#0F172A" }}>{s.name}</Text>
                        {s.is_default && (
                          <View style={[styles.badge, { backgroundColor: "#DBEAFE" }]}>
                            <Text style={{ fontSize: 11, fontWeight: "700", color: "#1D4ED8" }}>Default</Text>
                          </View>
                        )}
                        {isOvernight && (
                          <View style={[styles.badge, { backgroundColor: "#EDE9FE" }]}>
                            <Text style={{ fontSize: 11, fontWeight: "700", color: "#6D28D9" }}>Overnight</Text>
                          </View>
                        )}
                        <View style={[styles.badge, { backgroundColor: isInactive ? "#FEE2E2" : "#D1FAE5" }]}>
                          <Text style={{ fontSize: 11, fontWeight: "700", color: isInactive ? "#B91C1C" : "#047857" }}>
                            {isInactive ? "Inactive" : "Active"}
                          </Text>
                        </View>
                      </View>
                      <Text style={{ fontSize: 15, fontWeight: "700", color: "#2563EB" }}>
                        {formatTime12h(s.shift_start)} – {formatTime12h(s.shift_end)}
                      </Text>
                      <Text style={{ fontSize: 12, color: "#475569" }}>
                        Working Days: {formatWorkingDaysSummary(s.working_days)} · Sat: {formatSaturdayRuleLabel(s.saturday_rule)}
                        {s.saturday_shift_start && s.saturday_shift_end
                          ? ` (${formatTime12h(s.saturday_shift_start)}–${formatTime12h(s.saturday_shift_end)})`
                          : ""}
                      </Text>
                    </View>

                    <View style={styles.countBox}>
                      <Text style={{ fontSize: 18, fontWeight: "800", color: "#0F172A" }}>
                        {s.assigned_employee_count ?? 0}
                      </Text>
                      <Text style={{ fontSize: 11, color: "#64748B", fontWeight: "600" }}>Assigned</Text>
                    </View>
                  </View>

                  <View style={styles.actionRow}>
                    <Pressable testID={`edit-shift-${s.id}`} onPress={() => openEditForm(s)} style={styles.actionBtn}>
                      <Ionicons name="create-outline" size={14} color="#2563EB" />
                      <Text style={styles.actionBtnText}>Edit</Text>
                    </Pressable>
                    <Pressable onPress={() => duplicateShiftMut.mutate(s.id)} style={styles.actionBtn}>
                      <Ionicons name="copy-outline" size={14} color="#2563EB" />
                      <Text style={styles.actionBtnText}>Duplicate</Text>
                    </Pressable>
                    <Pressable
                      onPress={() => {
                        setAssignShiftId(s.id);
                        setSubTab("assignments");
                      }}
                      style={styles.actionBtn}
                    >
                      <Ionicons name="people-outline" size={14} color="#2563EB" />
                      <Text style={styles.actionBtnText}>Assign Employees</Text>
                    </Pressable>
                    <Pressable
                      onPress={() => toggleStatusMut.mutate({ id: s.id, active: isInactive })}
                      style={[styles.actionBtn, { borderColor: isInactive ? "#10B981" : "#F59E0B" }]}
                    >
                      <Ionicons name={isInactive ? "checkmark-circle-outline" : "pause-circle-outline"} size={14} color={isInactive ? "#059669" : "#D97706"} />
                      <Text style={[styles.actionBtnText, { color: isInactive ? "#059669" : "#D97706" }]}>
                        {isInactive ? "Activate" : "Deactivate"}
                      </Text>
                    </Pressable>
                    <Pressable
                      onPress={() => {
                        setHistoryShiftId(s.id);
                        setSubTab("history");
                      }}
                      style={styles.actionBtn}
                    >
                      <Ionicons name="time-outline" size={14} color="#475569" />
                      <Text style={[styles.actionBtnText, { color: "#475569" }]}>History</Text>
                    </Pressable>
                  </View>
                </Card>
              );
            })
          )}
        </View>
      )}

      {/* ============================================================
          CREATE / EDIT SHIFT GROUPED FORM (SECTIONS A - E)
         ============================================================ */}
      {subTab === "shifts" && formOpen && (
        <Card testID="shift-form-card" style={{ gap: spacing.lg }}>
          <View style={{ flexDirection: "row", justifyContent: "space-between", alignItems: "center" }}>
            <View>
              <Text style={{ fontSize: 18, fontWeight: "800", color: "#0F172A" }}>
                {editingShiftId ? "Edit Shift" : "Create New Shift"}
              </Text>
              <Text style={{ fontSize: 12, color: "#64748B" }}>
                Changes apply to future punches only; historical attendance records remain unchanged.
              </Text>
            </View>
            <Pressable onPress={() => setFormOpen(false)} hitSlop={8}>
              <Ionicons name="close" size={22} color="#64748B" />
            </Pressable>
          </View>

          {!!formError && (
            <View style={styles.errorBanner}>
              <Ionicons name="alert-circle-outline" size={18} color="#DC2626" />
              <Text style={{ flex: 1, fontSize: 13, color: "#B91C1C", fontWeight: "600" }}>{formError}</Text>
            </View>
          )}

          {/* SECTION A — Basic Details */}
          <View style={styles.sectionBox}>
            <Text style={styles.sectionHeading}>Section A — Basic Details</Text>
            <Field
              label="Shift Name"
              value={form.name}
              onChangeText={(v) => setForm((p) => ({ ...p, name: v }))}
              placeholder="e.g. Teaching Morning Shift"
            />
            <View style={{ gap: 6 }}>
              <Text style={styles.fieldLabel}>Shift Category</Text>
              <View style={styles.chipWrap}>
                {TEMPLATE_TYPE_OPTIONS.map((opt) => {
                  const active = form.template_type === opt.key;
                  return (
                    <Pressable
                      key={opt.key}
                      onPress={() => setForm((p) => ({ ...p, template_type: opt.key }))}
                      style={[styles.chip, { backgroundColor: active ? "#2563EB" : "#F8FAFC", borderColor: active ? "#2563EB" : "#E2E8F0" }]}
                    >
                      <Text style={{ fontSize: 12, fontWeight: "700", color: active ? "#FFFFFF" : "#334155" }}>{opt.label}</Text>
                    </Pressable>
                  );
                })}
              </View>
            </View>

            <View style={styles.twoCol}>
              <TimePicker12h
                testID="shift-start-picker"
                label="Start Time"
                value={form.shift_start}
                onChange={(v) => setForm((p) => ({ ...p, shift_start: v }))}
              />
              <TimePicker12h
                testID="shift-end-picker"
                label="End Time"
                value={form.shift_end}
                onChange={(v) => setForm((p) => ({ ...p, shift_end: v }))}
              />
            </View>

            {overnightDetected && (
              <View style={[styles.infoBanner, { backgroundColor: "#EDE9FE", borderColor: "#C4B5FD" }]}>
                <Ionicons name="moon-outline" size={16} color="#6D28D9" />
                <Text style={{ flex: 1, fontSize: 12, color: "#5B21B6", fontWeight: "600" }}>
                  Overnight shift detected — crosses midnight and anchors attendance to the shift-start day.
                </Text>
              </View>
            )}

            <CalendarDatePicker
              testID="shift-effective-picker"
              label="Effective Date (Optional)"
              value={form.effective_from}
              onChange={(v) => setForm((p) => ({ ...p, effective_from: v }))}
              allowClear
              timezone={orgTz}
            />

            <View style={styles.switchRow}>
              <View style={{ flex: 1 }}>
                <Text style={styles.fieldLabel}>Set as Institution Default Shift</Text>
                <Text style={styles.helperText}>Applies automatically to employees without a specific shift assignment.</Text>
              </View>
              <Switch value={form.is_default} onValueChange={(v) => setForm((p) => ({ ...p, is_default: v }))} />
            </View>
          </View>

          {/* SECTION B — Working Days & Saturday Policy */}
          <View testID="shift-section-saturday" style={styles.sectionBox}>
            <Text style={styles.sectionHeading}>Section B — Working Days &amp; Saturday Policy</Text>
            <View style={styles.chipWrap}>
              {WEEKDAY_OPTIONS.map((d) => {
                const active = form.working_days.includes(d.key);
                return (
                  <Pressable
                    key={d.key}
                    onPress={() => toggleWorkingDay(d.key)}
                    style={[styles.chip, { backgroundColor: active ? "#2563EB" : "#F8FAFC", borderColor: active ? "#2563EB" : "#CBD5E1" }]}
                  >
                    <Text style={{ fontSize: 13, fontWeight: "700", color: active ? "#FFFFFF" : "#334155" }}>{d.short}</Text>
                  </Pressable>
                );
              })}
            </View>

            <View style={{ gap: 6 }}>
              <Text style={styles.fieldLabel}>Saturday Working Policy</Text>
              <View style={{ gap: 6 }}>
                {SATURDAY_RULE_OPTIONS.map((opt) => {
                  const active = form.saturday_rule === opt.key;
                  return (
                    <Pressable
                      key={opt.key}
                      testID={`sat-rule-${opt.key}`}
                      onPress={() => setForm((p) => ({ ...p, saturday_rule: opt.key }))}
                      style={[
                        styles.radioCard,
                        { backgroundColor: active ? "#EFF6FF" : "#FFFFFF", borderColor: active ? "#2563EB" : "#E2E8F0" },
                      ]}
                    >
                      <View style={{ flex: 1 }}>
                        <Text style={{ fontSize: 13, fontWeight: "700", color: active ? "#1D4ED8" : "#0F172A" }}>{opt.label}</Text>
                        <Text style={{ fontSize: 11, color: "#64748B" }}>{opt.desc}</Text>
                      </View>
                      <Ionicons name={active ? "radio-button-on" : "radio-button-off"} size={18} color={active ? "#2563EB" : "#94A3B8"} />
                    </Pressable>
                  );
                })}
              </View>
            </View>

            {form.saturday_rule === "custom" && (
              <View style={{ gap: 6 }}>
                <Text style={styles.fieldLabel}>Select Off Saturdays (1st–5th)</Text>
                <View style={styles.chipWrap}>
                  {[1, 2, 3, 4, 5].map((nth) => {
                    const isOff = form.off_saturdays.includes(nth);
                    return (
                      <Pressable
                        key={nth}
                        testID={`custom-sat-${nth}`}
                        onPress={() => toggleCustomSaturday(nth)}
                        style={[styles.chip, { backgroundColor: isOff ? "#FEF3C7" : "#F8FAFC", borderColor: isOff ? "#D97706" : "#CBD5E1" }]}
                      >
                        <Text style={{ fontSize: 12, fontWeight: "700", color: isOff ? "#92400E" : "#334155" }}>
                          {nth === 1 ? "1st" : nth === 2 ? "2nd" : nth === 3 ? "3rd" : `${nth}th`} {isOff ? "(Off)" : "(Work)"}
                        </Text>
                      </Pressable>
                    );
                  })}
                </View>
              </View>
            )}

            {form.saturday_rule !== "all_off" && (
              <View style={{ gap: spacing.sm, paddingTop: 4 }}>
                <View style={styles.switchRow}>
                  <View style={{ flex: 1 }}>
                    <Text style={styles.fieldLabel}>Separate Saturday Timings</Text>
                    <Text style={styles.helperText}>Configure shorter working hours and thresholds for working Saturdays.</Text>
                  </View>
                  <Switch
                    testID="toggle-saturday-hours"
                    value={form.use_saturday_hours}
                    onValueChange={(v) => setForm((p) => ({ ...p, use_saturday_hours: v }))}
                  />
                </View>

                {form.use_saturday_hours && (
                  <View style={{ gap: spacing.sm }}>
                    <View style={styles.twoCol}>
                      <TimePicker12h
                        testID="sat-start-picker"
                        label="Saturday Start"
                        value={form.saturday_shift_start}
                        onChange={(v) => setForm((p) => ({ ...p, saturday_shift_start: v }))}
                      />
                      <TimePicker12h
                        testID="sat-end-picker"
                        label="Saturday End"
                        value={form.saturday_shift_end}
                        onChange={(v) => setForm((p) => ({ ...p, saturday_shift_end: v }))}
                      />
                    </View>
                    <View style={styles.twoCol}>
                      <View style={{ flex: 1 }}>
                        <Field
                          label="Sat Full-Day Min Hours"
                          value={form.saturday_min_working_hours}
                          onChangeText={(v) => setForm((p) => ({ ...p, saturday_min_working_hours: v }))}
                          keyboardType="decimal-pad"
                        />
                      </View>
                      <View style={{ flex: 1 }}>
                        <Field
                          label="Sat Half-Day Min Hours"
                          value={form.saturday_half_day_hours}
                          onChangeText={(v) => setForm((p) => ({ ...p, saturday_half_day_hours: v }))}
                          keyboardType="decimal-pad"
                        />
                      </View>
                    </View>
                  </View>
                )}
              </View>
            )}
          </View>

          {/* SECTION C — Attendance Rules */}
          <View style={styles.sectionBox}>
            <Text style={styles.sectionHeading}>Section C — Attendance Rules</Text>
            <View style={styles.twoCol}>
              <View style={{ flex: 1 }}>
                <Field
                  label="Late Grace (min)"
                  value={form.grace_minutes}
                  onChangeText={(v) => setForm((p) => ({ ...p, grace_minutes: v }))}
                  keyboardType="numeric"
                />
              </View>
              <View style={{ flex: 1 }}>
                <Field
                  label="Early Departure Grace (min)"
                  value={form.early_departure_grace_min}
                  onChangeText={(v) => setForm((p) => ({ ...p, early_departure_grace_min: v }))}
                  keyboardType="numeric"
                />
              </View>
            </View>
            <View style={styles.twoCol}>
              <View style={{ flex: 1 }}>
                <Field
                  label="Full-Day Min Hours"
                  value={form.min_working_hours}
                  onChangeText={(v) => setForm((p) => ({ ...p, min_working_hours: v }))}
                  keyboardType="decimal-pad"
                />
              </View>
              <View style={{ flex: 1 }}>
                <Field
                  label="Half-Day Min Hours"
                  value={form.half_day_hours}
                  onChangeText={(v) => setForm((p) => ({ ...p, half_day_hours: v }))}
                  keyboardType="decimal-pad"
                />
              </View>
            </View>
            <Field
              label="Overtime After Hours"
              value={form.overtime_after_hours}
              onChangeText={(v) => setForm((p) => ({ ...p, overtime_after_hours: v }))}
              keyboardType="decimal-pad"
            />
            <View style={{ gap: 6 }}>
              <Text style={styles.fieldLabel}>Short Working Hours Action</Text>
              <View style={styles.twoCol}>
                {(
                  [
                    { key: "hr_review", label: "Flag for HR Review (Default)" },
                    { key: "auto_half_day", label: "Automatic Half-Day" },
                  ] as const
                ).map((opt) => {
                  const active = form.short_hours_action === opt.key;
                  return (
                    <Pressable
                      key={opt.key}
                      onPress={() => setForm((p) => ({ ...p, short_hours_action: opt.key }))}
                      style={[
                        styles.radioCard,
                        { flex: 1, backgroundColor: active ? "#EFF6FF" : "#FFFFFF", borderColor: active ? "#2563EB" : "#E2E8F0" },
                      ]}
                    >
                      <Text style={{ fontSize: 12, fontWeight: "700", color: active ? "#1D4ED8" : "#0F172A" }}>{opt.label}</Text>
                    </Pressable>
                  );
                })}
              </View>
            </View>
          </View>

          {/* SECTION D — Break Settings */}
          <View style={styles.sectionBox}>
            <Text style={styles.sectionHeading}>Section D — Break Settings</Text>
            <Field
              label="Break Duration (minutes)"
              value={form.break_minutes}
              onChangeText={(v) => setForm((p) => ({ ...p, break_minutes: v }))}
              keyboardType="numeric"
            />
            <View style={styles.switchRow}>
              <View style={{ flex: 1 }}>
                <Text style={styles.fieldLabel}>Paid Break</Text>
                <Text style={styles.helperText}>When enabled, break time is paid and never deducted.</Text>
              </View>
              <Switch
                value={form.break_paid}
                onValueChange={(v) => setForm((p) => ({ ...p, break_paid: v, break_deduction_enabled: v ? false : p.break_deduction_enabled }))}
              />
            </View>
            {!form.break_paid && (
              <>
                <View style={styles.switchRow}>
                  <View style={{ flex: 1 }}>
                    <Text style={styles.fieldLabel}>Automatic Unpaid Break Deduction</Text>
                    <Text style={styles.helperText}>Deducts remaining unpaid break if not already taken as a punch-out gap.</Text>
                  </View>
                  <Switch
                    value={form.break_deduction_enabled}
                    onValueChange={(v) => setForm((p) => ({ ...p, break_deduction_enabled: v }))}
                  />
                </View>
                {form.break_deduction_enabled && (
                  <Field
                    label="Minimum Worked Hours Before Deducting Break"
                    value={form.min_hours_for_break_deduction}
                    onChangeText={(v) => setForm((p) => ({ ...p, min_hours_for_break_deduction: v }))}
                    keyboardType="decimal-pad"
                  />
                )}
              </>
            )}
          </View>

          {/* SECTION E — Missed Checkout */}
          <View style={styles.sectionBox}>
            <Text style={styles.sectionHeading}>Section E — Missed Checkout Policy</Text>
            <Field
              label="Missed Checkout Grace Period (minutes)"
              value={form.missed_checkout_grace_minutes}
              onChangeText={(v) => setForm((p) => ({ ...p, missed_checkout_grace_minutes: v }))}
              keyboardType="numeric"
            />
            <View style={{ gap: 6 }}>
              {MISSED_CHECKOUT_OPTIONS.map((opt) => {
                const active = form.missed_checkout_action === opt.key;
                return (
                  <Pressable
                    key={opt.key}
                    onPress={() => setForm((p) => ({ ...p, missed_checkout_action: opt.key as any }))}
                    style={[
                      styles.radioCard,
                      { backgroundColor: active ? "#EFF6FF" : "#FFFFFF", borderColor: active ? "#2563EB" : "#E2E8F0" },
                    ]}
                  >
                    <View style={{ flex: 1 }}>
                      <Text style={{ fontSize: 13, fontWeight: "700", color: active ? "#1D4ED8" : "#0F172A" }}>{opt.label}</Text>
                      <Text style={{ fontSize: 11, color: "#64748B" }}>{opt.desc}</Text>
                    </View>
                    <Ionicons name={active ? "radio-button-on" : "radio-button-off"} size={18} color={active ? "#2563EB" : "#94A3B8"} />
                  </Pressable>
                );
              })}
            </View>
          </View>

          <View style={{ flexDirection: "row", gap: 10, justifyContent: "flex-end" }}>
            <Button title="Cancel" variant="secondary" onPress={() => setFormOpen(false)} />
            <Button
              testID="save-shift-btn"
              title={editingShiftId ? "Save Shift Changes" : "Create Shift"}
              loading={saveShiftMut.isPending}
              onPress={() => saveShiftMut.mutate()}
            />
          </View>
        </Card>
      )}

      {/* ============================================================
          SUB-TAB 2: SIMPLIFIED ASSIGN SHIFT
         ============================================================ */}
      {subTab === "assignments" && (
        <View testID="shift-assignments-tab" style={{ gap: spacing.md }}>
          <Card style={{ gap: spacing.md }}>
            <Text style={styles.sectionHeading}>Assign Shift</Text>

            {/* Plain-English Assignment Scope */}
            <View style={styles.chipWrap}>
              {(
                [
                  { key: "institution", label: "Institution Default" },
                  { key: "department", label: "By Department" },
                  { key: "designation", label: "By Designation" },
                  { key: "employees", label: "Employees" },
                  { key: "override", label: "Temporary Shift" },
                ] as { key: AssignMode; label: string }[]
              ).map((m) => {
                const active = assignMode === m.key;
                return (
                  <Pressable
                    key={m.key}
                    testID={`assign-mode-${m.key}`}
                    onPress={() => {
                      setAssignMode(m.key);
                      setConfirmOpen(false);
                    }}
                    style={[styles.chip, { backgroundColor: active ? "#2563EB" : "#F8FAFC", borderColor: active ? "#2563EB" : "#CBD5E1" }]}
                  >
                    <Text style={{ fontSize: 13, fontWeight: "700", color: active ? "#FFFFFF" : "#334155" }}>{m.label}</Text>
                  </Pressable>
                );
              })}
            </View>

            {/* Target Shift Selector */}
            <View style={{ gap: 6 }}>
              <Text style={styles.fieldLabel}>Select Shift</Text>
              <View style={styles.chipWrap}>
                {activeShifts.map((s) => {
                  const active = (assignShiftId || activeShifts[0]?.id) === s.id;
                  return (
                    <Pressable
                      key={s.id}
                      onPress={() => setAssignShiftId(s.id)}
                      style={[styles.chip, { backgroundColor: active ? "#DDF8F5" : "#FFFFFF", borderColor: active ? "#0F766E" : "#CBD5E1" }]}
                    >
                      <Text style={{ fontSize: 12, fontWeight: "700", color: active ? "#0F766E" : "#0F172A" }}>
                        {s.name} ({formatTime12h(s.shift_start)}–{formatTime12h(s.shift_end)})
                      </Text>
                    </Pressable>
                  );
                })}
              </View>
            </View>

            {/* Calendar Date Pickers (DD/MM/YYYY display, YYYY-MM-DD internal) */}
            <View style={styles.twoCol}>
              <CalendarDatePicker
                testID="assign-start-date-picker"
                label="Start Date"
                value={assignEffFrom}
                onChange={(v) => {
                  setAssignEffFrom(v);
                  if (assignEffTo && v && assignEffTo < v) {
                    setAssignEffTo("");
                  }
                }}
                timezone={orgTz}
              />
              <CalendarDatePicker
                testID="assign-end-date-picker"
                label="End Date (Optional)"
                value={assignEffTo}
                onChange={setAssignEffTo}
                minDate={assignEffFrom || undefined}
                allowClear
                placeholder="Ongoing"
                timezone={orgTz}
              />
            </View>

            <View style={styles.switchRow}>
              <View style={{ flex: 1 }}>
                <Text style={styles.fieldLabel}>Replace Existing Shift</Text>
                <Text style={styles.helperText}>
                  Ends any ongoing shift on the day before Start Date so the new shift takes effect cleanly without date conflicts.
                </Text>
              </View>
              <Switch
                testID="replace-existing-shift-switch"
                value={assignReplaceExisting}
                onValueChange={setAssignReplaceExisting}
              />
            </View>

            {/* Employee Selection with Existing Effective Shift Displayed */}
            {(assignMode === "employees" || assignMode === "override") && (
              <View style={{ gap: spacing.sm }}>
                <View style={styles.filterRow}>
                  <View style={[styles.searchBox, { borderColor: colors.border }]}>
                    <Ionicons name="search-outline" size={16} color={colors.muted} />
                    <TextInput
                      testID="bulk-emp-search"
                      value={empSearch}
                      onChangeText={setEmpSearch}
                      placeholder="Search employees by name, ID, or department..."
                      placeholderTextColor={colors.muted}
                      style={{ flex: 1, fontSize: 13, color: colors.onSurface }}
                    />
                  </View>
                </View>

                <ScrollView horizontal showsHorizontalScrollIndicator={false} contentContainerStyle={{ gap: 6 }}>
                  <Pressable
                    onPress={() => setEmpDeptFilter("all")}
                    style={[styles.chip, { backgroundColor: empDeptFilter === "all" ? "#EFF6FF" : "#F8FAFC", borderColor: empDeptFilter === "all" ? "#2563EB" : "#E2E8F0" }]}
                  >
                    <Text style={{ fontSize: 12, fontWeight: "700", color: empDeptFilter === "all" ? "#2563EB" : "#475569" }}>All Departments</Text>
                  </Pressable>
                  {departments.map((d) => (
                    <Pressable
                      key={d.id}
                      onPress={() => setEmpDeptFilter(d.name)}
                      style={[styles.chip, { backgroundColor: empDeptFilter === d.name ? "#EFF6FF" : "#F8FAFC", borderColor: empDeptFilter === d.name ? "#2563EB" : "#E2E8F0" }]}
                    >
                      <Text style={{ fontSize: 12, fontWeight: "700", color: empDeptFilter === d.name ? "#2563EB" : "#475569" }}>{d.name}</Text>
                    </Pressable>
                  ))}
                </ScrollView>

                <View style={{ flexDirection: "row", justifyContent: "space-between", alignItems: "center", flexWrap: "wrap", gap: 8 }}>
                  <Text testID="selected-emp-count" style={{ fontSize: 13, fontWeight: "700", color: "#2563EB" }}>
                    Selected: {selectedEmpIds.length} employee(s)
                  </Text>
                  <View style={{ flexDirection: "row", gap: 8 }}>
                    <Pressable testID="select-all-matching-btn" onPress={selectAllMatching} style={styles.actionBtn}>
                      <Text style={styles.actionBtnText}>Select All Matching ({assignEmployees.length})</Text>
                    </Pressable>
                    {selectedEmpIds.length > 0 && (
                      <Pressable onPress={() => setSelectedEmpMap({})} style={styles.actionBtn}>
                        <Text style={[styles.actionBtnText, { color: "#64748B" }]}>Clear</Text>
                      </Pressable>
                    )}
                  </View>
                </View>

                <ScrollView style={{ maxHeight: 280, borderWidth: 1, borderColor: "#E2E8F0", borderRadius: 12 }} contentContainerStyle={{ padding: 6, gap: 4 }}>
                  {assignEmployees.map((emp: any) => {
                    const checked = Boolean(selectedEmpMap[emp.user_id]);
                    const isAssigned = emp.assignment_status === "assigned";
                    return (
                      <Pressable
                        key={emp.user_id}
                        testID={`emp-row-${emp.user_id}`}
                        onPress={() => toggleSelectEmp(emp)}
                        style={[
                          styles.empRow,
                          { backgroundColor: checked ? "#EFF6FF" : "#FFFFFF", borderColor: checked ? "#93C5FD" : "#F1F5F9" },
                        ]}
                      >
                        <Ionicons
                          name={checked ? "checkbox" : "square-outline"}
                          size={19}
                          color={checked ? "#2563EB" : "#94A3B8"}
                        />
                        <View style={{ flex: 1 }}>
                          <Text style={{ fontSize: 13, fontWeight: "700", color: "#0F172A" }}>
                            {emp.name} {emp.employee_code ? `(${emp.employee_code})` : ""}
                          </Text>
                          <Text style={{ fontSize: 11, color: "#64748B" }}>
                            {emp.department || "No Dept"} · {emp.designation || "Staff"}
                          </Text>
                        </View>
                        <View style={{ alignItems: "flex-end", gap: 2 }}>
                          <Text style={{ fontSize: 11, fontWeight: "700", color: isAssigned ? "#047857" : "#B45309" }}>
                            {emp.current_shift_name}
                          </Text>
                          <Text style={{ fontSize: 10, color: "#64748B" }}>
                            {emp.assignment_source}
                          </Text>
                        </View>
                      </Pressable>
                    );
                  })}
                </ScrollView>
              </View>
            )}

            {assignMode === "department" && (
              <View style={{ gap: 6 }}>
                <Text style={styles.fieldLabel}>Select Department</Text>
                <View style={styles.chipWrap}>
                  {departments.map((d) => {
                    const active = assignDeptId === d.id;
                    return (
                      <Pressable
                        key={d.id}
                        onPress={() => setAssignDeptId(d.id)}
                        style={[styles.chip, { backgroundColor: active ? "#2563EB" : "#F8FAFC", borderColor: active ? "#2563EB" : "#CBD5E1" }]}
                      >
                        <Text style={{ fontSize: 12, fontWeight: "700", color: active ? "#FFFFFF" : "#334155" }}>{d.name}</Text>
                      </Pressable>
                    );
                  })}
                </View>
              </View>
            )}

            {assignMode === "institution" && (
              <View
                testID="institution-default-info"
                style={[styles.infoBanner, { backgroundColor: "#EAF5FF", borderColor: "#BFDBFE" }]}
              >
                <Text style={{ fontSize: 12, color: "#1E3A8A", flex: 1 }}>
                  Sets the selected shift template as the organisation-wide Default Shift. Employees without a Temporary, Individual, Designation, or Department assignment automatically inherit it.
                </Text>
              </View>
            )}

            {assignMode === "designation" && (
              <View style={{ gap: 8 }} testID="assign-by-designation-box">
                <Field
                  label="Designation"
                  value={assignDesig}
                  onChangeText={setAssignDesig}
                  placeholder="e.g. Assistant Professor"
                />
                {uniqueDesignations.length > 0 && (
                  <View style={styles.chipWrap}>
                    {uniqueDesignations.map((dg) => {
                      const cnt = designationCounts[dg] ?? 0;
                      return (
                        <Pressable
                          key={dg}
                          testID={`desig-chip-${dg}`}
                          onPress={() => setAssignDesig(dg)}
                          style={[styles.chip, { backgroundColor: assignDesig === dg ? "#EFF6FF" : "#F8FAFC", borderColor: assignDesig === dg ? "#2563EB" : "#E2E8F0" }]}
                        >
                          <Text style={{ fontSize: 12, fontWeight: "600", color: "#334155" }}>
                            {dg} ({cnt})
                          </Text>
                        </Pressable>
                      );
                    })}
                  </View>
                )}

                {assignDesig.trim().length > 0 && (
                  <View
                    testID="designation-affected-preview"
                    style={[styles.infoBanner, { backgroundColor: "#F8FAFC", borderColor: "#CBD5E1", flexDirection: "column", alignItems: "stretch", gap: 6 }]}
                  >
                    <Text style={{ fontSize: 13, fontWeight: "700", color: "#0F172A" }}>
                      Affected Employees for &ldquo;{assignDesig.trim()}&rdquo;: {designationMatches.all.length} matching ({designationMatches.inheriting.length} will inherit immediately)
                    </Text>
                    {designationMatches.shadowed.length > 0 && (
                      <View
                        testID="designation-override-warning"
                        style={{ backgroundColor: "#FEF3C7", borderColor: "#F59E0B", borderWidth: 1, borderRadius: 10, padding: 10, gap: 6 }}
                      >
                        <Text style={{ fontSize: 12, fontWeight: "700", color: "#92400E" }}>
                          {designationMatches.shadowed.length} employee(s) currently have a higher-priority Individual or Temporary Override and will keep their override until removed:
                        </Text>
                        {designationMatches.shadowed.map((emp: any) => (
                          <View key={emp.user_id} style={{ flexDirection: "row", justifyContent: "space-between", alignItems: "center", gap: 8 }}>
                            <Text style={{ fontSize: 12, color: "#78350F", flex: 1 }}>
                              • {emp.name} ({emp.employee_code}) — {emp.current_shift_name} [{emp.assignment_source}]
                            </Text>
                            {emp.assignment_source === "Individual" && (
                              <Pressable
                                testID={`preview-remove-override-${emp.user_id}`}
                                onPress={() => removeOverrideMut.mutate(emp.user_id)}
                                disabled={removeOverrideMut.isPending}
                                style={[styles.actionBtn, { backgroundColor: "#FFFFFF", borderColor: "#F59E0B" }]}
                              >
                                <Text style={[styles.actionBtnText, { color: "#92400E" }]}>Remove Override</Text>
                              </Pressable>
                            )}
                          </View>
                        ))}
                      </View>
                    )}
                  </View>
                )}
              </View>
            )}

            <Field
              label="Notes (Optional)"
              value={assignNotes}
              onChangeText={setAssignNotes}
              placeholder="Reason or schedule note"
            />

            {!confirmOpen ? (
              <Button
                testID="review-assignment-btn"
                title="Review & Confirm Assignment"
                disabled={assignMut.isPending}
                onPress={() => setConfirmOpen(true)}
              />
            ) : (
              <View
                testID="bulk-confirm-summary"
                style={[styles.infoBanner, { backgroundColor: "#FFFBEB", borderColor: "#F59E0B", flexDirection: "column", alignItems: "stretch", gap: 8 }]}
              >
                <Text style={{ fontSize: 14, fontWeight: "800", color: "#92400E" }}>
                  Confirm Shift Assignment
                </Text>
                <View style={{ gap: 3 }}>
                  <Text style={styles.confirmRow}>
                    • Target: {assignMode === "institution" ? "Entire Institution (Default Shift)" : assignMode === "employees" || assignMode === "override" ? `${selectedEmpIds.length} selected employee(s)` : assignMode === "department" ? "Selected Department" : `Designation (${assignDesig || "—"}) · ${designationMatches.all.length} matching employee(s)`}
                  </Text>
                  <Text style={styles.confirmRow}>
                    • New Shift: {selectedTargetShift ? `${selectedTargetShift.name} (${formatTime12h(selectedTargetShift.shift_start)} – ${formatTime12h(selectedTargetShift.shift_end)})` : "—"}
                  </Text>
                  <Text style={styles.confirmRow}>
                    • Dates: {formatDateDDMMYYYY(assignEffFrom)} → {assignEffTo ? formatDateDDMMYYYY(assignEffTo) : "Ongoing"}
                  </Text>
                  {affectedPrevShifts.length > 0 && (
                    <Text style={styles.confirmRow}>
                      • Previous Shifts Affected: {affectedPrevShifts.join(", ")}
                    </Text>
                  )}
                  <Text style={styles.confirmRow}>
                    • Replacement Behaviour: {assignReplaceExisting
                      ? `${existingExplicitCount} existing explicit assignment(s) will be replaced cleanly.`
                      : existingExplicitCount > 0
                        ? `Attention: ${existingExplicitCount} employee(s) already have an explicit shift; overlapping dates may be skipped unless "Replace Existing Shift" is turned on.`
                        : "No existing shift replacements required."}
                  </Text>
                </View>
                <View style={{ flexDirection: "row", gap: 8, justifyContent: "flex-end", paddingTop: 4 }}>
                  <Button title="Cancel" variant="secondary" disabled={assignMut.isPending} onPress={() => setConfirmOpen(false)} />
                  <Button
                    testID="confirm-assignment-btn"
                    title="Confirm & Assign"
                    loading={assignMut.isPending}
                    disabled={assignMut.isPending}
                    onPress={() => assignMut.mutate()}
                  />
                </View>
              </View>
            )}

            {!!lastAssignReport && (
              <View style={[styles.infoBanner, { backgroundColor: lastAssignReport.failed_count > 0 ? "#FEF2F2" : "#ECFDF5", borderColor: lastAssignReport.failed_count > 0 ? "#FCA5A5" : "#6EE7B7", flexDirection: "column", alignItems: "stretch", gap: 4 }]}>
                <Text style={{ fontSize: 13, fontWeight: "700", color: lastAssignReport.failed_count > 0 ? "#991B1B" : "#065F46" }}>
                  Assignment Result: {lastAssignReport.assigned_count} assigned, {lastAssignReport.failed_count} needed attention
                </Text>
                {(lastAssignReport.failed ?? []).map((f: any) => (
                  <Text key={f.user_id} style={{ fontSize: 12, color: "#B91C1C" }}>
                    • {f.user_id}: {f.reason}
                  </Text>
                ))}
              </View>
            )}
          </Card>

          {/* Active Shift Assignments */}
          <Card style={{ gap: spacing.sm }}>
            <Text style={styles.sectionHeading}>Active Shift Assignments ({(rostersQ.data ?? []).length})</Text>
            {(rostersQ.data ?? []).length === 0 ? (
              <T variant="caption" color="muted">No active shift assignments yet.</T>
            ) : (
              (rostersQ.data ?? []).slice(0, 30).map((r: any) => (
                <View key={r.id} style={styles.rosterRow}>
                  <View style={{ flex: 1 }}>
                    <Text style={{ fontSize: 13, fontWeight: "700", color: "#0F172A" }}>
                      {r.shift_name} · {scopeFriendlyLabel(r.scope)}
                    </Text>
                    <Text style={{ fontSize: 12, color: "#475569" }}>
                      {r.user_id || r.designation || r.department || "—"} · {formatDateDDMMYYYY(r.effective_from)} → {r.effective_to ? formatDateDDMMYYYY(r.effective_to) : "Ongoing"}
                    </Text>
                  </View>
                  <Pressable onPress={() => cancelRosterMut.mutate(r.id)} style={[styles.actionBtn, { borderColor: "#FCA5A5" }]}>
                    <Text style={[styles.actionBtnText, { color: "#DC2626" }]}>Remove</Text>
                  </Pressable>
                </View>
              ))
            )}
          </Card>
        </View>
      )}

      {/* ============================================================
          SUB-TAB 3: SHIFT HISTORY
         ============================================================ */}
      {subTab === "history" && (
        <Card testID="shift-history-tab" style={{ gap: spacing.sm }}>
          <View style={{ flexDirection: "row", justifyContent: "space-between", alignItems: "center" }}>
            <Text style={styles.sectionHeading}>Shift Change History</Text>
            {!!historyShiftId && (
              <Pressable onPress={() => setHistoryShiftId("")} style={styles.actionBtn}>
                <Text style={styles.actionBtnText}>Show All Shifts</Text>
              </Pressable>
            )}
          </View>
          {(historyQ.data ?? []).length === 0 ? (
            <T variant="caption" color="muted">No shift history entries recorded yet.</T>
          ) : (
            (historyQ.data ?? []).map((h: any) => (
              <View key={h.id} style={styles.rosterRow}>
                <View style={{ flex: 1, gap: 2 }}>
                  <Text style={{ fontSize: 13, fontWeight: "700", color: "#0F172A" }}>
                    {String(h.action || "update").toUpperCase()} · v{h.version ?? 1} · {h.after?.name || h.before?.name || h.shift_id}
                  </Text>
                  <Text style={{ fontSize: 12, color: "#64748B" }}>
                    {String(h.at || "").slice(0, 19).replace("T", " ")} UTC · Updated by {h.actor_id}
                  </Text>
                </View>
              </View>
            ))
          )}
        </Card>
      )}

      {/* ============================================================
          SUB-TAB 4: ATTENDANCE CALCULATION PREVIEW (DRY-RUN)
         ============================================================ */}
      {subTab === "preview" && (
        <View testID="shift-preview-tab" style={{ gap: spacing.md }}>
          <Card style={{ gap: spacing.md }}>
            <View>
              <Text style={styles.sectionHeading}>Attendance Calculation Preview</Text>
              <Text style={styles.helperText}>
                Simulate any shift, date, and punch times. Preview only — never creates real attendance records.
              </Text>
            </View>

            <View style={{ gap: 6 }}>
              <Text style={styles.fieldLabel}>Select Shift</Text>
              <View style={styles.chipWrap}>
                {activeShifts.map((s) => {
                  const active = (prevShiftId || activeShifts[0]?.id) === s.id;
                  return (
                    <Pressable
                      key={s.id}
                      onPress={() => setPrevShiftId(s.id)}
                      style={[styles.chip, { backgroundColor: active ? "#DDF8F5" : "#FFFFFF", borderColor: active ? "#0F766E" : "#CBD5E1" }]}
                    >
                      <Text style={{ fontSize: 12, fontWeight: "700", color: active ? "#0F766E" : "#0F172A" }}>
                        {s.name} ({formatTime12h(s.shift_start)}–{formatTime12h(s.shift_end)})
                      </Text>
                    </Pressable>
                  );
                })}
              </View>
            </View>

            <CalendarDatePicker
              testID="preview-date-picker"
              label="Test Date"
              value={prevDate || todayIso}
              onChange={setPrevDate}
              timezone={orgTz}
            />

            <View style={styles.twoCol}>
              <TimePicker12h testID="preview-in-picker" label="Punch In (Session 1)" value={prevIn} onChange={setPrevIn} />
              <TimePicker12h testID="preview-out-picker" label="Punch Out (Session 1)" value={prevOut} onChange={setPrevOut} />
            </View>

            <View style={styles.switchRow}>
              <View style={{ flex: 1 }}>
                <Text style={styles.fieldLabel}>Include 2nd Punch Session</Text>
                <Text style={styles.helperText}>Test lunch-break gaps without double break deduction.</Text>
              </View>
              <Switch value={useMultiSession} onValueChange={setUseMultiSession} />
            </View>

            {useMultiSession && (
              <View style={styles.twoCol}>
                <TimePicker12h label="Punch In (Session 2)" value={prevIn2} onChange={setPrevIn2} />
                <TimePicker12h label="Punch Out (Session 2)" value={prevOut2} onChange={setPrevOut2} />
              </View>
            )}

            <Button
              testID="run-preview-btn"
              title="Run Attendance Preview"
              loading={previewMut.isPending}
              onPress={() => previewMut.mutate()}
            />
          </Card>

          {!!prevResult && (
            <Card testID="preview-result-card" style={{ gap: 10, backgroundColor: "#F8FAFC" }}>
              <View style={{ flexDirection: "row", justifyContent: "space-between", alignItems: "center", flexWrap: "wrap", gap: 8 }}>
                <Text style={{ fontSize: 16, fontWeight: "800", color: "#0F172A" }}>
                  Simulation Result — {prevResult.shift_name}
                </Text>
                <View style={[styles.badge, { backgroundColor: prevResult.hr_review_required ? "#FEF3C7" : "#D1FAE5" }]}>
                  <Text style={{ fontSize: 12, fontWeight: "700", color: prevResult.hr_review_required ? "#92400E" : "#047857" }}>
                    {String(prevResult.attendance_classification || prevResult.status).replace(/_/g, " ").toUpperCase()}
                  </Text>
                </View>
              </View>

              <View style={styles.metricsGrid}>
                <View style={styles.metricBox}>
                  <Text style={styles.metricLabel}>Total Worked</Text>
                  <Text style={styles.metricVal}>{prevResult.gross_hours} hrs</Text>
                </View>
                <View style={styles.metricBox}>
                  <Text style={styles.metricLabel}>Deducted Break</Text>
                  <Text style={styles.metricVal}>{prevResult.deducted_break_hours} hrs</Text>
                </View>
                <View style={styles.metricBox}>
                  <Text style={styles.metricLabel}>Net Hours</Text>
                  <Text style={[styles.metricVal, { color: "#2563EB" }]}>{prevResult.net_work_hours} hrs</Text>
                </View>
                <View style={styles.metricBox} testID="preview-overtime-metric">
                  <Text style={styles.metricLabel}>Overtime (Recorded)</Text>
                  <Text
                    style={[
                      styles.metricVal,
                      { color: Number(prevResult.overtime_hours || 0) > 0 ? "#047857" : "#0F172A" },
                    ]}
                    testID="preview-overtime-value"
                  >
                    {prevResult.overtime_hours ?? 0} hrs
                  </Text>
                  <Text style={{ fontSize: 10, color: "#64748B", marginTop: 2 }}>
                    After {prevResult.overtime_threshold_hours ?? prevResult.thresholds?.overtime_after_hours ?? 9}h · Pending HR approval
                  </Text>
                </View>
                <View style={styles.metricBox}>
                  <Text style={styles.metricLabel}>Late Arrival</Text>
                  <Text style={styles.metricVal}>{prevResult.is_late ? `${prevResult.late_minutes ?? 0} min` : "On time"}</Text>
                </View>
                <View style={styles.metricBox}>
                  <Text style={styles.metricLabel}>Early Departure</Text>
                  <Text style={styles.metricVal}>{prevResult.early_departure ? `${prevResult.early_departure_minutes ?? 0} min` : "No"}</Text>
                </View>
                <View style={styles.metricBox}>
                  <Text style={styles.metricLabel}>Saturday Policy</Text>
                  <Text style={styles.metricVal}>{formatSaturdayRuleLabel(prevResult.saturday_rule)}</Text>
                </View>
              </View>

              <Text style={{ fontSize: 12, color: "#475569" }} testID="preview-summary-footer">
                Date: {formatDateDDMMYYYY(prevResult.business_date)} · Shift Window: {prevResult.shift_start_12h} – {prevResult.shift_end_12h}
                {prevResult.is_saturday_short_shift ? " (Saturday Short Shift)" : ""}
                {prevResult.is_holiday ? ` · Holiday (${prevResult.holiday_name || "Public Holiday"})` : ""}
                {prevResult.is_weekly_off ? " · Weekly Off" : ""}
                {prevResult.overlap_holiday_and_weekly_off ? " · Holiday Precedence" : ""}
              </Text>
            </Card>
          )}
        </View>
      )}
    </View>
  );
}

const styles = StyleSheet.create({
  heroBanner: {
    backgroundColor: "#DDF8F5",
    borderColor: "#B8E4DC",
    borderWidth: 1,
    borderRadius: 18,
    padding: spacing.lg,
    flexDirection: "row",
    alignItems: "center",
    justifyContent: "space-between",
    flexWrap: "wrap",
    gap: 12,
  },
  heroTitle: { fontSize: 20, fontWeight: "800", color: "#0F172A" },
  heroSub: { fontSize: 13, color: "#334155", lineHeight: 18 },
  summaryGrid: {
    flexDirection: "row",
    flexWrap: "wrap",
    justifyContent: "space-between",
    gap: 10,
  },
  summaryCard: {
    borderWidth: 1,
    borderRadius: 16,
    padding: 14,
    gap: 4,
  },
  subTabRow: { gap: 8, paddingVertical: 2 },
  subTabPill: {
    flexDirection: "row",
    alignItems: "center",
    gap: 6,
    paddingHorizontal: 14,
    paddingVertical: 10,
    borderRadius: 12,
    borderWidth: 1,
  },
  filterRow: { flexDirection: "row", alignItems: "center", gap: 10, flexWrap: "wrap" },
  searchBox: {
    flex: 1,
    minWidth: 180,
    flexDirection: "row",
    alignItems: "center",
    gap: 8,
    borderWidth: 1,
    borderRadius: 12,
    paddingHorizontal: 12,
    minHeight: 42,
    backgroundColor: "#FFFFFF",
  },
  chipWrap: { flexDirection: "row", flexWrap: "wrap", gap: 6 },
  chip: {
    paddingHorizontal: 12,
    paddingVertical: 7,
    borderRadius: 999,
    borderWidth: 1,
  },
  badge: { paddingHorizontal: 8, paddingVertical: 2, borderRadius: 999 },
  countBox: {
    backgroundColor: "#F8FAFC",
    borderWidth: 1,
    borderColor: "#E2E8F0",
    borderRadius: 12,
    paddingHorizontal: 14,
    paddingVertical: 8,
    alignItems: "center",
    minWidth: 74,
  },
  tableWrap: {
    borderWidth: 1,
    borderColor: "#E2E8F0",
    borderRadius: 12,
    overflow: "hidden",
  },
  tableHeader: {
    flexDirection: "row",
    alignItems: "center",
    backgroundColor: "#F8FAFC",
    paddingHorizontal: 12,
    paddingVertical: 10,
    borderBottomWidth: 1,
    borderBottomColor: "#E2E8F0",
    gap: 8,
  },
  th: { fontSize: 11, fontWeight: "700", color: "#475569", textTransform: "uppercase" },
  tableRow: {
    flexDirection: "row",
    alignItems: "center",
    paddingHorizontal: 12,
    paddingVertical: 10,
    borderBottomWidth: StyleSheet.hairlineWidth,
    borderBottomColor: "#E2E8F0",
    backgroundColor: "#FFFFFF",
    gap: 8,
  },
  mobileEmpCard: {
    borderWidth: 1,
    borderColor: "#E2E8F0",
    borderRadius: 12,
    padding: 12,
    backgroundColor: "#FFFFFF",
    gap: 8,
  },
  paginationRow: {
    flexDirection: "row",
    alignItems: "center",
    justifyContent: "space-between",
    paddingTop: 8,
  },
  actionRow: { flexDirection: "row", flexWrap: "wrap", gap: 6, paddingTop: 4 },
  actionBtn: {
    flexDirection: "row",
    alignItems: "center",
    gap: 4,
    paddingHorizontal: 10,
    paddingVertical: 6,
    borderRadius: 8,
    borderWidth: 1,
    borderColor: "#CBD5E1",
    backgroundColor: "#FFFFFF",
  },
  actionBtnText: { fontSize: 12, fontWeight: "700", color: "#2563EB" },
  sectionBox: {
    gap: spacing.sm,
    padding: spacing.md,
    borderRadius: 14,
    borderWidth: 1,
    borderColor: "#E2E8F0",
    backgroundColor: "#F8FAFC",
  },
  sectionHeading: { fontSize: 15, fontWeight: "800", color: "#0F172A" },
  fieldLabel: { fontSize: 13, fontWeight: "600", color: "#0F172A" },
  helperText: { fontSize: 11, color: "#64748B" },
  confirmRow: { fontSize: 12, color: "#78350F", lineHeight: 18 },
  twoCol: { flexDirection: "row", gap: 10, flexWrap: "wrap" },
  switchRow: { flexDirection: "row", alignItems: "center", justifyContent: "space-between", gap: 12 },
  radioCard: {
    flexDirection: "row",
    alignItems: "center",
    justifyContent: "space-between",
    gap: 10,
    padding: 10,
    borderRadius: 12,
    borderWidth: 1,
  },
  errorBanner: {
    flexDirection: "row",
    alignItems: "center",
    gap: 8,
    backgroundColor: "#FEF2F2",
    borderColor: "#FCA5A5",
    borderWidth: 1,
    borderRadius: 12,
    padding: 12,
  },
  infoBanner: {
    flexDirection: "row",
    alignItems: "center",
    gap: 8,
    borderWidth: 1,
    borderRadius: 12,
    padding: 12,
  },
  empRow: {
    flexDirection: "row",
    alignItems: "center",
    gap: 10,
    paddingHorizontal: 10,
    paddingVertical: 8,
    borderRadius: 10,
    borderWidth: 1,
  },
  rosterRow: {
    flexDirection: "row",
    alignItems: "center",
    justifyContent: "space-between",
    gap: 10,
    paddingVertical: 8,
    borderBottomWidth: StyleSheet.hairlineWidth,
    borderBottomColor: "#E2E8F0",
  },
  metricsGrid: { flexDirection: "row", flexWrap: "wrap", gap: 8 },
  metricBox: {
    flex: 1,
    minWidth: 110,
    backgroundColor: "#FFFFFF",
    borderWidth: 1,
    borderColor: "#E2E8F0",
    borderRadius: 12,
    padding: 10,
    gap: 2,
  },
  metricLabel: { fontSize: 11, color: "#64748B", fontWeight: "600" },
  metricVal: { fontSize: 15, fontWeight: "800", color: "#0F172A" },
});
