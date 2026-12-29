import { Ionicons } from "@react-native-vector-icons/ionicons";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Redirect, router } from "expo-router";
import { useState } from "react";
import { Linking, Platform, Pressable, ScrollView, StyleSheet, Switch, View } from "react-native";
import { useSafeAreaInsets } from "react-native-safe-area-context";

import { API_BASE, api, authHeaders, buildAuthorizedUrl } from "@/src/api";
import { useAuth } from "@/src/auth";
import { AttendancePoliciesCard } from "@/src/components/AttendancePoliciesCard";
import { StackHeader } from "@/src/components/StackHeader";
import {
  AttendancePoliciesPanel,
  AuditLogsPanel,
  DesignationsAndCampusPanel,
  MissedCheckoutsPanel,
} from "@/src/components/Stage4B2HrPanels";
import { CampusAndEmployeeOpsPanel, OrgPrivacyGovernancePanel } from "@/src/components/Stage4B3Panels";
import { Button, Card, Field, StatusBadge, T } from "@/src/components/ui";
import { fmtDate } from "@/src/format";
import { radius, spacing, useTheme } from "@/src/theme";
import { useToast } from "@/src/toast";

type Section = "policies" | "attendance_policies" | "missed_checkouts" | "privacy_dpdp" | "audit_logs" | "biometric" | "hr_payroll" | "employees" | "structure" | "geofences" | "reviews";

const METHOD_LABELS: { key: string; label: string; desc: string }[] = [
  { key: "gps", label: "GPS Attendance", desc: "Capture location coordinates on check-in" },
  { key: "geofence", label: "Geo-fencing Attendance", desc: "Validate circular or polygon workplace zones" },
  { key: "selfie", label: "Selfie Attendance", desc: "Require photo capture during check-in" },
  { key: "face_verification", label: "Face Verification (Liveness)", desc: "Encrypted biometric identity match + liveness" },
  { key: "dynamic_qr", label: "Dynamic QR-Code Attendance", desc: "60-second rotating workplace QR check-in" },
  { key: "manual_approval", label: "Manual Attendance (Approval)", desc: "Employee submits punch for manager/HR approval" },
  { key: "biometric_api", label: "Biometric Device API", desc: "Push punches from hardware terminals via API key" },
  { key: "on_duty", label: "On-Duty Attendance", desc: "External client / field / official duty punches" },
  { key: "wfh", label: "Work From Home (WFH)", desc: "Remote check-in without office geo-fence" },
];

export default function OrgAdminPortal() {
  const { user, ready } = useAuth();
  const { colors } = useTheme();
  const insets = useSafeAreaInsets();
  const qc = useQueryClient();
  const toast = useToast();

  const [section, setSection] = useState<Section>("policies");

  // Invite form
  const [inviteTarget, setInviteTarget] = useState("");
  const [inviteChannel, setInviteChannel] = useState<"email" | "mobile" | "qr" | "joining_code">("email");

  // Bulk import state
  const [bulkReport, setBulkReport] = useState<any>(null);
  const [bulkBusy, setBulkBusy] = useState(false);

  // Branch / Dept / Shift forms
  const [brName, setBrName] = useState("");
  const [brCity, setBrCity] = useState("");
  const [brLat, setBrLat] = useState("12.9352");
  const [brLng, setBrLng] = useState("77.6245");
  const [deptName, setDeptName] = useState("");
  const [shiftName, setShiftName] = useState("");
  const [shiftStart, setShiftStart] = useState("09:00");
  const [shiftEnd, setShiftEnd] = useState("18:00");

  // Geofence form
  const [gfName, setGfName] = useState("");
  const [gfBuilding] = useState("Main Block");
  const [gfType, setGfType] = useState<"circle" | "polygon">("circle");
  const [gfScope, setGfScope] = useState<"branch" | "department" | "employee" | "temporary" | "on_duty">("branch");
  const [gfLat, setGfLat] = useState("12.9352");
  const [gfLng, setGfLng] = useState("77.6245");
  const [gfRadius, setGfRadius] = useState("250");
  const [gfPolyText, setGfPolyText] = useState("12.936,77.623; 12.936,77.626; 12.934,77.626; 12.934,77.623");

  const allowed = user?.role === "hr_admin" || user?.role === "org_admin";

  const orgQ = useQuery({ queryKey: ["org-admin-org"], queryFn: () => api<any>("/org-admin/organisation"), enabled: allowed });
  const empsQ = useQuery({ queryKey: ["org-admin-emps"], queryFn: () => api<any[]>("/hr/accounts"), enabled: allowed && (section === "employees" || section === "biometric" || section === "hr_payroll" || section === "structure") });
  const branchesQ = useQuery({ queryKey: ["org-admin-branches"], queryFn: () => api<any[]>("/org-admin/branches"), enabled: allowed && (section === "structure" || section === "geofences") });
  const deptsQ = useQuery({ queryKey: ["org-admin-depts"], queryFn: () => api<any[]>("/org-admin/departments"), enabled: allowed && section === "structure" });
  const shiftsQ = useQuery({ queryKey: ["org-admin-shifts"], queryFn: () => api<any[]>("/org-admin/shifts"), enabled: allowed && section === "structure" });
  const gfQ = useQuery({ queryKey: ["org-admin-geofences"], queryFn: () => api<any[]>("/org-admin/geofences"), enabled: allowed && section === "geofences" });
  const qrQ = useQuery({ queryKey: ["org-admin-qr"], queryFn: () => api<any>("/org-admin/qr-token"), enabled: allowed && section === "geofences", refetchInterval: 45000 });
  const offlineQ = useQuery({ queryKey: ["org-admin-offline"], queryFn: () => api<any[]>("/org-admin/offline-reviews"), enabled: allowed && section === "reviews" });
  const faceQ = useQuery({ queryKey: ["org-admin-face"], queryFn: () => api<any[]>("/org-admin/face-reviews"), enabled: allowed && section === "reviews" });

  const updateOrg = useMutation({
    mutationFn: (body: any) => api("/org-admin/organisation", { method: "PUT", body }),
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ["org-admin-org"] });
      qc.invalidateQueries({ queryKey: ["dashboard"] });
      toast("Organisation settings saved");
    },
    onError: (e: any) => toast(e.message ?? "Failed to update", "error"),
  });

  const sendInvite = useMutation({
    mutationFn: () => api<any>("/org-admin/invites", { method: "POST", body: { channel: inviteChannel, target: inviteTarget } }),
    onSuccess: (res) => {
      setInviteTarget("");
      toast(`Invite created (${res.joining_code})`);
    },
    onError: (e: any) => toast(e.message ?? "Invite failed", "error"),
  });


  const addBranch = useMutation({
    mutationFn: () =>
      api("/org-admin/branches", {
        method: "POST",
        body: { name: brName, city: brCity, lat: parseFloat(brLat) || 12.9352, lng: parseFloat(brLng) || 77.6245, radius_m: 300 },
      }),
    onSuccess: () => {
      setBrName("");
      setBrCity("");
      qc.invalidateQueries({ queryKey: ["org-admin-branches"] });
      toast("Branch added");
    },
  });

  const addDept = useMutation({
    mutationFn: () => api("/org-admin/departments", { method: "POST", body: { name: deptName, code: deptName.slice(0, 4).toUpperCase() } }),
    onSuccess: () => {
      setDeptName("");
      qc.invalidateQueries({ queryKey: ["org-admin-depts"] });
      toast("Department added");
    },
  });

  const addShift = useMutation({
    mutationFn: () => api("/org-admin/shifts", { method: "POST", body: { name: shiftName, shift_start: shiftStart, shift_end: shiftEnd } }),
    onSuccess: () => {
      setShiftName("");
      qc.invalidateQueries({ queryKey: ["org-admin-shifts"] });
      toast("Shift added");
    },
  });

  const addGeofence = useMutation({
    mutationFn: () => {
      const polygon =
        gfType === "polygon"
          ? gfPolyText
              .split(";")
              .map((pair) => pair.split(",").map((n) => parseFloat(n.trim())))
              .filter((p) => p.length === 2 && !Number.isNaN(p[0]) && !Number.isNaN(p[1]))
          : [];
      return api("/org-admin/geofences", {
        method: "POST",
        body: {
          name: gfName,
          building: gfBuilding,
          fence_type: gfType,
          scope: gfScope,
          lat: parseFloat(gfLat) || 12.9352,
          lng: parseFloat(gfLng) || 77.6245,
          radius_m: parseInt(gfRadius, 10) || 250,
          polygon,
          on_duty: gfScope === "on_duty",
          temporary: gfScope === "temporary",
        },
      });
    },
    onSuccess: () => {
      setGfName("");
      qc.invalidateQueries({ queryKey: ["org-admin-geofences"] });
      toast("Geo-fence saved");
    },
    onError: (e: any) => toast(e.message ?? "Could not save geo-fence", "error"),
  });

  const deleteGeofence = useMutation({
    mutationFn: (id: string) => api(`/org-admin/geofences/${id}`, { method: "DELETE" }),
    onSuccess: () => qc.invalidateQueries({ queryKey: ["org-admin-geofences"] }),
  });

  const reviewOffline = useMutation({
    mutationFn: ({ id, action }: { id: string; action: "approve" | "reject" }) =>
      api(`/org-admin/offline-reviews/${id}`, { method: "POST", body: { action } }),
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ["org-admin-offline"] });
      toast("Offline record reviewed");
    },
  });

  const reviewFace = useMutation({
    mutationFn: ({ id, action }: { id: string; action: "approve" | "reject" }) =>
      api(`/org-admin/face-reviews/${id}`, { method: "POST", body: { action } }),
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ["org-admin-face"] });
      toast("Face verification reviewed");
    },
  });

  async function pickAndUploadBulkWeb() {
    if (Platform.OS !== "web" || typeof document === "undefined") {
      toast("Open the Org Admin Portal on web to upload CSV / Excel files");
      return;
    }
    const input = document.createElement("input");
    input.type = "file";
    input.accept = ".csv,.xlsx";
    input.onchange = async () => {
      const f = input.files?.[0];
      if (!f) return;
      setBulkBusy(true);
      try {
        const fd = new FormData();
        fd.append("file", f);
        const res = await fetch(`${API_BASE}/org-admin/employees/bulk-import`, {
          method: "POST",
          headers: authHeaders(),
          body: fd,
        });
        const data = await res.json();
        if (!res.ok) throw new Error(data?.detail || "Import failed");
        setBulkReport(data);
        qc.invalidateQueries({ queryKey: ["org-admin-emps"] });
        toast(`Imported ${data.created_count} employee(s)`);
      } catch (e: any) {
        toast(e.message ?? "Import failed", "error");
      } finally {
        setBulkBusy(false);
      }
    };
    input.click();
  }

  const [devName, setDevName] = useState("");
  const [devMfr, setDevMfr] = useState<"eSSL" | "ZKTeco" | "Matrix COSEC" | "Generic">("Generic");
  const [devModel, setDevModel] = useState("");
  const [devSerial, setDevSerial] = useState("");
  const [devAdapter, setDevAdapter] = useState<"generic_json" | "essl_adms" | "zkteco_push" | "matrix_cosec">("generic_json");
  const [devDept, setDevDept] = useState("");
  const [newDevSecret, setNewDevSecret] = useState<{ id: string; secret: string } | null>(null);

  const [payMonth, setPayMonth] = useState(() => new Date().toISOString().slice(0, 7));
  const indCfgQ = useQuery({
    queryKey: ["org-ind-cfg"],
    queryFn: () => api<any>("/org-admin/industry-config"),
    enabled: allowed,
  });
  const updateIndCfg = useMutation({
    mutationFn: (body: { org_type: string; enabled_modules?: Record<string, boolean> }) =>
      api("/org-admin/industry-config", { method: "PUT", body }),
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ["org-ind-cfg"] });
      qc.invalidateQueries({ queryKey: ["org-att-config"] });
      qc.invalidateQueries({ queryKey: ["org-admin-org"] });
      toast("Organisation industry configuration saved");
    },
    onError: (e: any) => toast(e.message ?? "Could not update industry config", "error"),
  });

  const wfSummaryQ = useQuery({
    queryKey: ["hr-wf-summary"],
    queryFn: () => api<any>("/hr/workforce-summary"),
    enabled: allowed,
  });
  const payrollRunsQ = useQuery({
    queryKey: ["hr-payroll-runs"],
    queryFn: () => api<any[]>("/payroll/runs"),
    enabled: allowed,
  });
  const statCfgQ = useQuery({
    queryKey: ["hr-stat-cfg"],
    queryFn: () => api<any>("/payroll/statutory-config"),
    enabled: allowed,
  });
  const genPayroll = useMutation({
    mutationFn: () => api("/payroll/runs/generate", { method: "POST", body: { month: payMonth } }),
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ["hr-payroll-runs"] });
      qc.invalidateQueries({ queryKey: ["hr-wf-summary"] });
      toast(`Payroll draft generated for ${payMonth}`);
    },
    onError: (e: any) => toast(e.message ?? "Could not generate payroll", "error"),
  });
  const payrollRunAction = useMutation({
    mutationFn: ({ id, act, demo }: { id: string; act: "approve" | "publish" | "lock"; demo?: boolean }) =>
      api(`/payroll/runs/${id}/${act}${demo ? "?demo_mode=true" : ""}`, { method: "POST" }),
    onSuccess: (_res, vars) => {
      qc.invalidateQueries({ queryKey: ["hr-payroll-runs"] });
      toast(`Payroll run ${vars.act}d`);
    },
    onError: (e: any) => toast(e.message ?? "Payroll action failed", "error"),
  });
  const validateStatutory = useMutation({
    mutationFn: () =>
      api("/payroll/statutory-config/validate", {
        method: "POST",
        body: { reviewer_notes: "Reviewed and authorised by Organisation Admin" },
      }),
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ["hr-stat-cfg"] });
      toast("Statutory configuration marked as reviewed & validated");
    },
    onError: (e: any) => toast(e.message ?? "Validation failed", "error"),
  });
  const runAccrual = useMutation({
    mutationFn: () => api(`/hr/leave-policies/accrue?month=${payMonth}`, { method: "POST" }),
    onSuccess: (res: any) => toast(`Leave accrued for ${res.employees_updated ?? 0} employees`),
    onError: (e: any) => toast(e.message ?? "Accrual failed", "error"),
  });

  // --- Stage 3E.1 Part B: Biometric Mapping & CSV Preview/Confirm ---
  const [mapDevId, setMapDevId] = useState("");
  const [mapEmpId, setMapEmpId] = useState("");
  const [mapDevCode, setMapDevCode] = useState("");
  const [bioPreview, setBioPreview] = useState<any>(null);
  const [bioImportBusy, setBioImportBusy] = useState(false);
  const bioMappingsQ = useQuery({
    queryKey: ["org-bio-mappings"],
    queryFn: () => api<any[]>("/biometric/mappings"),
    enabled: allowed && section === "biometric",
  });
  const saveBioMapping = useMutation({
    mutationFn: () =>
      api("/biometric/mappings", {
        method: "POST",
        body: {
          device_id: mapDevId || (bioDashQ.data?.devices?.[0]?.id ?? ""),
          user_id: mapEmpId || (empsQ.data?.[0]?.id ?? ""),
          device_employee_code: mapDevCode.trim(),
        },
      }),
    onSuccess: () => {
      setMapDevCode("");
      qc.invalidateQueries({ queryKey: ["org-bio-mappings"] });
      qc.invalidateQueries({ queryKey: ["org-bio-dash"] });
      toast("Biometric employee ID mapping saved");
    },
    onError: (e: any) => toast(e.message ?? "Could not save mapping", "error"),
  });

  async function pickBioCsvPreviewWeb() {
    if (Platform.OS !== "web" || typeof document === "undefined") {
      toast("Open Org Admin Portal on web to upload biometric CSV / Excel files");
      return;
    }
    const input = document.createElement("input");
    input.type = "file";
    input.accept = ".csv,.xlsx";
    input.onchange = async () => {
      const f = input.files?.[0];
      if (!f) return;
      setBioImportBusy(true);
      try {
        const fd = new FormData();
        fd.append("file", f);
        const res = await fetch(`${API_BASE}/biometric/import/preview`, {
          method: "POST",
          headers: authHeaders(),
          body: fd,
        });
        const data = await res.json();
        if (!res.ok) throw new Error(data?.detail || "Preview failed");
        setBioPreview(data);
        toast(`Preview ready: ${data.valid_count ?? 0} valid row(s)`);
      } catch (e: any) {
        toast(e.message ?? "Biometric preview failed", "error");
      } finally {
        setBioImportBusy(false);
      }
    };
    input.click();
  }

  const confirmBioImport = useMutation({
    mutationFn: (batchId: string) => api<any>(`/biometric/import/${batchId}/confirm`, { method: "POST" }),
    onSuccess: (res) => {
      setBioPreview(null);
      qc.invalidateQueries({ queryKey: ["org-bio-dash"] });
      toast(`Imported ${res.imported_count ?? res.processed ?? 0} biometric attendance record(s)`);
    },
    onError: (e: any) => toast(e.message ?? "Confirm import failed", "error"),
  });

  // --- Stage 3E.1 Part B: Individual Salary Structure Editor ---
  const [salEmpId, setSalEmpId] = useState("");
  const [salBasic, setSalBasic] = useState("25000.00");
  const [salHra, setSalHra] = useState("10000.00");
  const [salDa, setSalDa] = useState("0.00");
  const [salSpecial, setSalSpecial] = useState("5000.00");
  const [salEffFrom, setSalEffFrom] = useState(() => new Date().toISOString().slice(0, 10));
  const [salReason, setSalReason] = useState("Annual structure setup");
  const [salEpf, setSalEpf] = useState(true);
  const [salEsi, setSalEsi] = useState(true);
  const [salPt, setSalPt] = useState(true);
  const salStructQ = useQuery({
    queryKey: ["hr-sal-struct", salEmpId],
    queryFn: () => api<any>(`/payroll/structures/${salEmpId}`),
    enabled: allowed && section === "hr_payroll" && !!salEmpId,
  });
  const saveSalaryStructure = useMutation({
    mutationFn: () =>
      api(`/payroll/structures/${salEmpId || (empsQ.data?.[0]?.id ?? "")}`, {
        method: "PUT",
        body: {
          effective_from: salEffFrom,
          basic: salBasic,
          hra: salHra,
          da: salDa,
          special_allowance: salSpecial,
          other_earnings: "0.00",
          epf_applicable: salEpf,
          esi_applicable: salEsi,
          pt_applicable: salPt,
          revision_reason: salReason.trim() || "Salary structure update",
        },
      }),
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ["hr-sal-struct", salEmpId] });
      qc.invalidateQueries({ queryKey: ["org-admin-emps"] });
      toast("Individual salary structure saved");
    },
    onError: (e: any) => toast(e.message ?? "Could not save salary structure", "error"),
  });

  // --- Stage 3E.1 Part B: Leave Policy Configuration ---
  const payrollPreviewQ = useQuery({
    queryKey: ["hr-payroll-preview", payMonth],
    queryFn: () => api<any>("/payroll/runs/preview", { body: { month: payMonth } }),
    enabled: allowed && section === "hr_payroll" && /^\d{4}-\d{2}$/.test(payMonth),
  });
  const leavePolQ = useQuery({
    queryKey: ["hr-leave-policies"],
    queryFn: () => api<any>("/hr/leave-policies"),
    enabled: allowed && section === "hr_payroll",
  });
  const [polCasual, setPolCasual] = useState("12");
  const [polSick, setPolSick] = useState("10");
  const [polEarned, setPolEarned] = useState("15");
  const saveLeavePolicies = useMutation({
    mutationFn: () => {
      const base = leavePolQ.data ?? {};
      return api("/hr/leave-policies", {
        method: "PUT",
        body: {
          ...base,
          casual: { ...(base.casual ?? { label: "Casual Leave", paid: true }), annual_allocation: Number(polCasual) || 12 },
          sick: { ...(base.sick ?? { label: "Sick Leave", paid: true }), annual_allocation: Number(polSick) || 10 },
          earned: { ...(base.earned ?? { label: "Earned Leave", paid: true }), annual_allocation: Number(polEarned) || 15 },
        },
      });
    },
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ["hr-leave-policies"] });
      toast("Leave policies updated");
    },
    onError: (e: any) => toast(e.message ?? "Could not save leave policies", "error"),
  });

  // --- Stage 3E.1 Part B: Employee Exit Clearance Checklist ---
  const [exitEmpId, setExitEmpId] = useState("");
  const [exitType, setExitType] = useState<"resignation" | "termination" | "retirement" | "contract_end">("resignation");
  const [exitLwd, setExitLwd] = useState(() => new Date().toISOString().slice(0, 10));
  const [exitReason, setExitReason] = useState("");
  const [clrIt, setClrIt] = useState(true);
  const [clrId, setClrId] = useState(true);
  const [clrFin, setClrFin] = useState(true);
  const [clrHr, setClrHr] = useState(true);
  const processExit = useMutation({
    mutationFn: () =>
      api(`/hr/employees/${exitEmpId}/exit`, {
        method: "POST",
        body: {
          exit_type: exitType,
          last_working_day: exitLwd,
          exit_reason: exitReason.trim() || "Voluntary resignation",
          clearance_checklist: {
            it_assets: clrIt,
            id_card: clrId,
            finance_dues: clrFin,
            hr_exit_interview: clrHr,
          },
        },
      }),
    onSuccess: () => {
      setExitReason("");
      setExitEmpId("");
      qc.invalidateQueries({ queryKey: ["org-admin-emps"] });
      qc.invalidateQueries({ queryKey: ["hr-wf-summary"] });
      toast("Employee exit processed & sessions revoked");
    },
    onError: (e: any) => toast(e.message ?? "Could not process exit", "error"),
  });

  const hrAccountAction = useMutation({
    mutationFn: ({ id, action, status }: { id: string; action: "status" | "resend-activation" | "initiate-reset" | "revoke-sessions"; status?: "active" | "suspended" | "deactivated" }) =>
      api<any>(`/hr/accounts/${id}/${action}`, {
        method: "POST",
        ...(action === "status" ? { body: { status } } : {}),
      }),
    onSuccess: (res) => {
      qc.invalidateQueries({ queryKey: ["org-admin-emps"] });
      toast(res?.message ?? "Employee account updated");
    },
    onError: (e: any) => toast(e.message ?? "Action failed", "error"),
  });

  // --- Employee Master Profile Editing & Identity Change Approvals ---
  const profileReqsQ = useQuery({
    queryKey: ["profile-change-requests"],
    queryFn: () => api<any[]>("/org-admin/profile-change-requests?status=pending"),
    enabled: allowed && section === "employees",
  });

  const decideProfileReq = useMutation({
    mutationFn: ({ id, action }: { id: string; action: "approve" | "reject" }) =>
      api(`/org-admin/profile-change-requests/${id}/decide`, {
        method: "POST",
        body: { action, remarks: "" },
      }),
    onSuccess: (_, vars) => {
      qc.invalidateQueries({ queryKey: ["profile-change-requests"] });
      qc.invalidateQueries({ queryKey: ["org-admin-emps"] });
      toast(vars.action === "approve" ? "Profile change approved & synced" : "Profile change rejected", "info");
    },
    onError: (e: any) => toast(e.message ?? "Could not process request", "error"),
  });

  const [editEmpId, setEditEmpId] = useState<string | null>(null);
  const [epLoading, setEpLoading] = useState(false);
  const [epPrefix, setEpPrefix] = useState("");
  const [epName, setEpName] = useState("");
  const [epGender, setEpGender] = useState("");
  const [epDob, setEpDob] = useState("");
  const [epBlood, setEpBlood] = useState("");
  const [epEcName, setEpEcName] = useState("");
  const [epEcRel, setEpEcRel] = useState("");
  const [epEcPhone, setEpEcPhone] = useState("");
  const [epHouse, setEpHouse] = useState("");
  const [epStreet, setEpStreet] = useState("");
  const [epCity, setEpCity] = useState("");
  const [epDistrict, setEpDistrict] = useState("");
  const [epState, setEpState] = useState("");
  const [epPin, setEpPin] = useState("");
  const [epCode, setEpCode] = useState("");
  const [epEmail, setEpEmail] = useState("");
  const [epDept, setEpDept] = useState("");
  const [epDesig, setEpDesig] = useState("");
  const [epJoin, setEpJoin] = useState("");
  const [epEmpType, setEpEmpType] = useState("Full-time");
  const [epPendingEmail, setEpPendingEmail] = useState("");
  const [epEmailToken, setEpEmailToken] = useState("");

  const openEditEmployeeProfile = async (eid: string) => {
    try {
      setEpLoading(true);
      const res = await api<any>(`/org-admin/employees/${eid}/profile`);
      const u = res.user ?? {};
      const ad = u.address ?? {};
      setEditEmpId(eid);
      setEpPrefix(u.prefix ?? "");
      setEpName(u.name ?? "");
      setEpGender(u.gender ?? "");
      setEpDob(u.date_of_birth ?? "");
      setEpBlood(u.blood_group ?? "");
      setEpEcName(u.emergency_contact?.name ?? "");
      setEpEcRel(u.emergency_contact?.relation ?? "");
      setEpEcPhone(u.emergency_contact?.phone ?? "");
      setEpHouse(ad.house_flat ?? "");
      setEpStreet(ad.street_locality ?? u.residential_address ?? "");
      setEpCity(ad.city_town_village ?? "");
      setEpDistrict(ad.district ?? "");
      setEpState(ad.state ?? "");
      setEpPin(ad.pin_code ?? "");
      setEpCode(u.employee_code ?? "");
      setEpEmail(u.email ?? "");
      setEpDept(u.department ?? "");
      setEpDesig(u.designation ?? "");
      setEpJoin(u.joining_date ?? "");
      setEpEmpType(u.employment_type ?? "Full-time");
      setEpPendingEmail("");
      setEpEmailToken("");
    } catch (e: any) {
      toast(e.message ?? "Could not load employee profile", "error");
    } finally {
      setEpLoading(false);
    }
  };

  const saveEmpMasterProfile = useMutation({
    mutationFn: () =>
      api<any>(`/org-admin/employees/${editEmpId}/profile`, {
        method: "PATCH",
        body: {
          prefix: epPrefix.trim(),
          name: epName.trim(),
          gender: epGender.trim(),
          date_of_birth: epDob.trim(),
          blood_group: epBlood.trim(),
          emergency_contact: { name: epEcName.trim(), relation: epEcRel.trim(), phone: epEcPhone.trim() },
          address: {
            house_flat: epHouse.trim(),
            street_locality: epStreet.trim(),
            city_town_village: epCity.trim(),
            district: epDistrict.trim(),
            state: epState.trim(),
            pin_code: epPin.trim(),
          },
          employee_code: epCode.trim(),
          email: epEmail.trim(),
          department: epDept.trim(),
          designation: epDesig.trim(),
          joining_date: epJoin.trim(),
          employment_type: epEmpType.trim() || "Full-time",
        },
      }),
    onSuccess: (res) => {
      qc.invalidateQueries({ queryKey: ["org-admin-emps"] });
      if (res?.email_verification?.pending_email) {
        setEpPendingEmail(res.email_verification.pending_email);
        setEpEmailToken(res.email_verification.verification_token ?? "");
        toast("Profile synced. Verify the token below to complete institutional email change.", "info");
      } else {
        setEditEmpId(null);
        toast("Employee master profile updated & synced");
      }
    },
    onError: (e: any) => toast(e.message ?? "Could not save employee profile", "error"),
  });

  const verifyEmpEmailChange = useMutation({
    mutationFn: () =>
      api<any>(`/org-admin/employees/${editEmpId}/verify-email-change`, {
        method: "POST",
        body: { token: epEmailToken.trim() },
      }),
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ["org-admin-emps"] });
      setEpPendingEmail("");
      setEpEmailToken("");
      setEditEmpId(null);
      toast("Institutional email verified & updated");
    },
    onError: (e: any) => toast(e.message ?? "Email verification failed", "error"),
  });

  // --- Stage 3E.1 Part B: Single Employee Onboarding ---
  const [obName, setObName] = useState("");
  const [obEmail, setObEmail] = useState("");
  const [obCode, setObCode] = useState("");
  const [obPass, setObPass] = useState("Welcome@2026!");
  const [obDept, setObDept] = useState("Computer Science");
  const [obDesig, setObDesig] = useState("Assistant Professor");
  const onboardEmp = useMutation({
    mutationFn: () =>
      api("/hr/employees/onboard", {
        method: "POST",
        body: {
          name: obName.trim(),
          email: obEmail.trim(),
          employee_code: obCode.trim(),
          password: obPass,
          department: obDept.trim() || "General",
          designation: obDesig.trim() || "Associate",
          role: "employee",
          joining_date: new Date().toISOString().slice(0, 10),
          monthly_gross: 40000,
        },
      }),
    onSuccess: () => {
      setObName("");
      setObEmail("");
      setObCode("");
      qc.invalidateQueries({ queryKey: ["org-admin-emps"] });
      qc.invalidateQueries({ queryKey: ["hr-wf-summary"] });
      toast("Employee onboarded successfully");
    },
    onError: (e: any) => toast(e.message ?? "Could not onboard employee", "error"),
  });

  // --- Stage 3E.1 Part B: Employee & Department Roster Assignment ---
  const rostersQ = useQuery({
    queryKey: ["org-rosters"],
    queryFn: () => api<any[]>("/rosters"),
    enabled: allowed && section === "structure",
  });
  const shiftTemplatesQ = useQuery({
    queryKey: ["org-shift-templates"],
    queryFn: () => api<any[]>("/shifts/templates"),
    enabled: allowed && section === "structure",
  });
  const [rosScope, setRosScope] = useState<"employee" | "department">("employee");
  const [rosEmpId, setRosEmpId] = useState("");
  const [rosDept, setRosDept] = useState("");
  const [rosShiftId, setRosShiftId] = useState("");
  const [rosFrom, setRosFrom] = useState(() => new Date().toISOString().slice(0, 10));
  const assignRoster = useMutation({
    mutationFn: () =>
      api("/rosters", {
        method: "POST",
        body: {
          scope: rosScope,
          user_id: rosScope === "employee" ? (rosEmpId || empsQ.data?.[0]?.id) : undefined,
          department: rosScope === "department" ? (rosDept || deptsQ.data?.[0]?.name || "General") : undefined,
          shift_id: rosShiftId || (shiftTemplatesQ.data?.[0]?.id ?? shiftsQ.data?.[0]?.id ?? ""),
          effective_from: rosFrom,
        },
      }),
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ["org-rosters"] });
      toast("Roster assignment saved");
    },
    onError: (e: any) => toast(e.message ?? "Could not assign roster", "error"),
  });

  const bioDashQ = useQuery({
    queryKey: ["org-bio-dash"],
    queryFn: () => api<any>("/biometric/dashboard"),
    enabled: allowed,
  });
  const registerDevice = useMutation({
    mutationFn: () =>
      api<any>("/biometric/devices", {
        method: "POST",
        body: {
          name: devName.trim(),
          manufacturer: devMfr,
          model_number: devModel.trim() || undefined,
          serial_number: devSerial.trim(),
          adapter: devAdapter,
          department: devDept.trim() || undefined,
        },
      }),
    onSuccess: (res) => {
      setDevName("");
      setDevModel("");
      setDevSerial("");
      setDevDept("");
      setNewDevSecret({ id: res.id, secret: res.device_secret });
      qc.invalidateQueries({ queryKey: ["org-bio-dash"] });
      qc.invalidateQueries({ queryKey: ["org-bio-devices"] });
      toast("Biometric device registered — copy the one-time secret now");
    },
    onError: (e: any) => toast(e.message ?? "Could not register device", "error"),
  });
  const toggleDeviceStatus = useMutation({
    mutationFn: ({ id, status }: { id: string; status: "active" | "inactive" }) =>
      api(`/biometric/devices/${id}`, { method: "PATCH", body: { status } }),
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ["org-bio-dash"] });
      qc.invalidateQueries({ queryKey: ["org-bio-devices"] });
      toast("Device status updated");
    },
  });
  const rotateDeviceSecret = useMutation({
    mutationFn: (id: string) => api<any>(`/biometric/devices/${id}/rotate-secret`, { method: "POST" }),
    onSuccess: (res) => {
      setNewDevSecret({ id: res.device_id, secret: res.device_secret });
      qc.invalidateQueries({ queryKey: ["org-bio-dash"] });
      toast("Device secret rotated — previous secret invalidated");
    },
  });
  const revokeDevice = useMutation({
    mutationFn: (id: string) => api(`/biometric/devices/${id}/revoke`, { method: "POST" }),
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ["org-bio-dash"] });
      qc.invalidateQueries({ queryKey: ["org-bio-devices"] });
      toast("Device credentials revoked");
    },
  });

  const attConfigQ = useQuery({
    queryKey: ["org-att-config"],
    queryFn: () => api<any>("/org-admin/attendance-config"),
    enabled: allowed,
  });
  const bioDevicesQ = useQuery({
    queryKey: ["org-bio-devices"],
    queryFn: () => api<any[]>("/biometric/devices"),
    enabled: allowed,
  });
  const updateAttConfig = useMutation({
    mutationFn: (body: Record<string, boolean>) =>
      api("/org-admin/attendance-config", { method: "PUT", body }),
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ["org-att-config"] });
      qc.invalidateQueries({ queryKey: ["org-admin-org"] });
      qc.invalidateQueries({ queryKey: ["dashboard"] });
      toast("Attendance channel configuration saved");
    },
    onError: (e: any) => toast(e.message ?? "Could not update attendance config", "error"),
  });
  const attPolicyQ = useQuery({
    queryKey: ["org-att-policy"],
    queryFn: () => api<any>("/org-admin/attendance-policy"),
    enabled: allowed,
  });
  const updateAttPolicy = useMutation({
    mutationFn: (body: Record<string, any>) =>
      api("/org-admin/attendance-policy", { method: "PUT", body }),
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ["org-att-policy"] });
      qc.invalidateQueries({ queryKey: ["org-admin-org"] });
      toast("Working days & attendance policy saved");
    },
    onError: (e: any) => toast(e.message ?? "Could not update policy", "error"),
  });
  const toggleEduMode = useMutation({
    mutationFn: (education_mode: boolean) =>
      api("/org-admin/education-config", { method: "PUT", body: { education_mode } }),
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ["org-att-config"] });
      qc.invalidateQueries({ queryKey: ["org-admin-org"] });
      toast("Institution module setting updated");
    },
  });

  if (!ready) return null;
  if (!user) return <Redirect href="/login" />;
  if (!allowed) return <Redirect href="/(tabs)" />;

  const org = orgQ.data;
  const methods = org?.attendance_methods ?? {};
  const attCfg = attConfigQ.data?.attendance_config ?? {};
  const eduMode = !!attConfigQ.data?.education_mode;
  const workingDays: string[] = attPolicyQ.data?.working_days ?? ["mon", "tue", "wed", "thu", "fri"];
  const ALL_DAYS = [
    { key: "mon", label: "Mon" },
    { key: "tue", label: "Tue" },
    { key: "wed", label: "Wed" },
    { key: "thu", label: "Thu" },
    { key: "fri", label: "Fri" },
    { key: "sat", label: "Sat" },
    { key: "sun", label: "Sun" },
  ];
  function toggleWorkingDay(dayKey: string) {
    const nextWorking = workingDays.includes(dayKey)
      ? workingDays.filter((d) => d !== dayKey)
      : [...workingDays, dayKey];
    const nextHolidays = ALL_DAYS.map((d) => d.key).filter((k) => !nextWorking.includes(k));
    updateAttPolicy.mutate({ working_days: nextWorking, weekly_holidays: nextHolidays });
  }

  const NAV: { key: Section; label: string; icon: string }[] = [
    { key: "policies", label: "Org & Methods", icon: "settings-outline" },
    { key: "attendance_policies", label: "Attendance Policies", icon: "time-outline" },
    { key: "missed_checkouts", label: "Missed Checkouts", icon: "alert-circle-outline" },
    { key: "privacy_dpdp", label: "Privacy & DPDP", icon: "lock-closed-outline" },
    { key: "audit_logs", label: "Audit Logs", icon: "document-text-outline" },
    { key: "biometric", label: "Biometric Devices", icon: "hardware-chip-outline" },
    { key: "hr_payroll", label: "HR, Payroll & Reports", icon: "cash-outline" },
    { key: "employees", label: "Employees & Bulk", icon: "people-outline" },
    { key: "structure", label: "Branches & Shifts", icon: "git-network-outline" },
    { key: "geofences", label: "Geo-fences & QR", icon: "map-outline" },
    { key: "reviews", label: "Offline & Face Reviews", icon: "shield-checkmark-outline" },
  ];

  return (
    <View style={{ flex: 1, backgroundColor: colors.surface }} testID="org-admin-portal">
      <StackHeader title="Organisation Admin Portal" />
      <ScrollView
        contentContainerStyle={{
          padding: spacing.lg,
          gap: spacing.lg,
          paddingBottom: insets.bottom + spacing.xl,
          maxWidth: 1100,
          width: "100%",
          alignSelf: "center",
        }}
      >
        {/* Top Banner */}
        <Card style={{ flexDirection: "row", justifyContent: "space-between", alignItems: "center", flexWrap: "wrap", gap: spacing.sm }}>
          <View>
            <T variant="h3">{org?.name ?? "Loading organisation..."}</T>
            <T variant="caption" color="muted">
              {org?.category} · Joining Code: <T variant="bodyMedium" color="brandSecondary">{org?.joining_code}</T> · Timezone: {org?.timezone}
            </T>
          </View>
          <View style={{ flexDirection: "row", gap: spacing.xs, flexWrap: "wrap" }}>
            {eduMode && (
              <Button title="Academic Portal" small icon="school-outline" onPress={() => router.push("/academic")} />
            )}
            <Button title="Legacy HR Tools" small variant="secondary" onPress={() => router.push("/admin")} />
            <Button title="Approvals" small variant="secondary" onPress={() => router.push("/approvals")} />
          </View>
        </Card>

        {/* Section Nav Pills */}
        <View style={styles.navRow}>
          {NAV.map((n) => {
            const active = section === n.key;
            return (
              <Pressable
                key={n.key}
                onPress={() => setSection(n.key)}
                style={[
                  styles.navPill,
                  { backgroundColor: active ? colors.brandPrimary : colors.surfaceSecondary },
                ]}
              >
                <Ionicons name={n.icon as any} size={16} color={active ? "#FFFFFF" : colors.onSurface} />
                <T variant="caption" color={active ? "#FFFFFF" : "onSurface"}>
                  {n.label}
                </T>
              </Pressable>
            );
          })}
        </View>

        {section === "attendance_policies" && <AttendancePoliciesPanel />}
        {section === "missed_checkouts" && <MissedCheckoutsPanel />}
        {section === "privacy_dpdp" && <OrgPrivacyGovernancePanel />}
        {section === "audit_logs" && <AuditLogsPanel />}

        {/* SECTION 1: ORG & ATTENDANCE METHODS */}
        {section === "policies" && (
          <View style={{ gap: spacing.lg }}>
            <Card style={{ gap: spacing.sm }}>
              <T variant="h3">Organisation Industry Type &amp; Recommended Modules</T>
              <T variant="caption" color="muted">
                Current type: {indCfgQ.data?.org_type ?? "general_business"} · Recommended: {(indCfgQ.data?.recommended_modules ?? []).join(", ") || "geofencing, payroll"}
              </T>
              <View style={styles.navRow}>
                {[
                  ["school", "School"],
                  ["college", "College"],
                  ["university", "University"],
                  ["it_company", "IT Company"],
                  ["manufacturing", "Manufacturing"],
                  ["hospital", "Hospital"],
                  ["retail", "Retail"],
                  ["construction", "Construction"],
                  ["general_business", "General Business"],
                  ["other", "Other"],
                ].map(([key, label]) => {
                  const active = (indCfgQ.data?.org_type ?? "general_business") === key;
                  return (
                    <Pressable
                      key={key}
                      onPress={() => updateIndCfg.mutate({ org_type: key })}
                      style={[styles.navPill, { backgroundColor: active ? colors.brandPrimary : colors.surfaceSecondary }]}
                    >
                      <T variant="caption" color={active ? "#FFFFFF" : "onSurface"}>{label}</T>
                    </Pressable>
                  );
                })}
              </View>
              <T variant="caption" color="muted">
                Edition Entitlement Profile: {indCfgQ.data?.subscription_edition ?? "professional"} (configurable modules below)
              </T>
              {[
                { key: "assets", label: "Employee Asset Management", desc: "Asset inventory, assignment, acknowledgement, maintenance & exit clearance check" },
                { key: "helpdesk", label: "HR Helpdesk & Confidential Grievances", desc: "Employee tickets, SLA tracking, and HR-isolated confidential grievances" },
                { key: "tasks", label: "Task & Work Management", desc: "Non-intrusive individual/team task tracking, subtasks & workload overview" },
              ].map((mod) => {
                const curMods = indCfgQ.data?.enabled_modules ?? {};
                const isOn = curMods[mod.key] !== false;
                return (
                  <View key={mod.key} style={[styles.toggleRow, { borderBottomColor: colors.divider }]}>
                    <View style={{ flex: 1 }}>
                      <T variant="bodyMedium">{mod.label}</T>
                      <T variant="caption" color="muted">{mod.desc}</T>
                    </View>
                    <Switch
                      value={isOn}
                      onValueChange={(val) =>
                        updateIndCfg.mutate({
                          org_type: indCfgQ.data?.org_type ?? "general_business",
                          enabled_modules: { ...curMods, [mod.key]: val },
                        })
                      }
                    />
                  </View>
                );
              })}
            </Card>

            <AttendancePoliciesCard policy={attPolicyQ.data} />

            <Card style={{ gap: spacing.md }}>
              <T variant="h3">Attendance Channels &amp; Hardware Mode</T>
              <T variant="caption" color="muted">
                Enforced on the backend across all APIs. Enabling Hardware-Only hides mobile punch buttons and blocks mobile/web punch requests.
              </T>
              {[
                { key: "mobile_gps", label: "Mobile GPS Attendance", desc: "Allow employees to clock in/out from the mobile app with GPS" },
                { key: "geofence", label: "Campus Geofencing", desc: "Validate circular or polygon campus boundaries" },
                { key: "selfie", label: "Selfie Attendance (Non-Biometric)", desc: "Visual audit photo only — not verified facial recognition" },
                { key: "biometric_hardware", label: "Hardware Biometric Terminals", desc: "Accept authenticated pushes from registered biometric devices" },
                { key: "web", label: "Web Attendance", desc: "Allow clock-in/out from the web portal" },
                { key: "hybrid", label: "Hybrid Attendance", desc: "Allow combining mobile, web, and hardware biometric punches" },
                { key: "hardware_only", label: "Hardware-Only Mode", desc: "Disable mobile & web punching; show history only in employee app" },
              ].map((item) => (
                <View key={item.key} style={[styles.toggleRow, { borderBottomColor: colors.divider }]}>
                  <View style={{ flex: 1 }}>
                    <T variant="bodyMedium">{item.label}</T>
                    <T variant="caption" color="muted">{item.desc}</T>
                  </View>
                  <Switch
                    value={!!attCfg[item.key]}
                    onValueChange={(val) => updateAttConfig.mutate({ [item.key]: val })}
                  />
                </View>
              ))}
              <View style={[styles.toggleRow, { borderBottomColor: colors.divider }]}>
                <View style={{ flex: 1 }}>
                  <T variant="bodyMedium">Educational Institution Features (Optional)</T>
                  <T variant="caption" color="muted">Enable faculty timetables, exam/university on-duty categories &amp; department academic reports</T>
                </View>
                <Switch value={eduMode} onValueChange={(val) => toggleEduMode.mutate(val)} />
              </View>
            </Card>

            <Card style={{ gap: spacing.sm }}>
              <T variant="h3">Working Days &amp; Weekly Holidays</T>
              <T variant="caption" color="muted">
                Tap a day to toggle between Working Day (highlighted) and Weekly Holiday. Timezone: {attPolicyQ.data?.timezone ?? org?.timezone ?? "Asia/Kolkata"}.
              </T>
              <View style={styles.navRow}>
                {ALL_DAYS.map((day) => {
                  const isWorking = workingDays.includes(day.key);
                  return (
                    <Pressable
                      key={day.key}
                      onPress={() => toggleWorkingDay(day.key)}
                      style={[
                        styles.navPill,
                        { backgroundColor: isWorking ? colors.brandPrimary : colors.surfaceSecondary },
                      ]}
                    >
                      <T variant="caption" color={isWorking ? "#FFFFFF" : "muted"}>
                        {day.label}
                      </T>
                    </Pressable>
                  );
                })}
              </View>
            </Card>

            <Card style={{ gap: spacing.sm }}>
              <T variant="h3">Registered Biometric Devices ({(bioDevicesQ.data ?? []).length})</T>
              <T variant="caption" color="muted">
                Protocol adapters (eSSL ADMS, ZKTeco Push, Matrix COSEC, Generic JSON) require physical device validation before vendor certification.
              </T>
              {(bioDevicesQ.data ?? []).length === 0 ? (
                <T variant="caption" color="muted">No hardware biometric devices registered yet.</T>
              ) : (
                (bioDevicesQ.data ?? []).map((dev: any) => (
                  <View key={dev.id} style={[styles.toggleRow, { borderBottomColor: colors.divider }]}>
                    <View style={{ flex: 1 }}>
                      <T variant="bodyMedium">{dev.name} ({dev.serial_number})</T>
                      <T variant="caption" color="muted">
                        Adapter: {dev.adapter} · Status: {dev.status} · Failed syncs: {dev.failed_sync_count ?? 0}
                      </T>
                    </View>
                    <StatusBadge status={dev.status === "active" ? "approved" : "rejected"} />
                  </View>
                ))
              )}
            </Card>

            <Card style={{ gap: spacing.md }}>
              <T variant="h3">Configurable Attendance Methods</T>
              <T variant="caption" color="muted">
                Enable or disable each attendance method independently for your organisation.
              </T>
              {METHOD_LABELS.map((m) => (
                <View key={m.key} style={[styles.toggleRow, { borderBottomColor: colors.divider }]}>
                  <View style={{ flex: 1 }}>
                    <T variant="bodyMedium">{m.label}</T>
                    <T variant="caption" color="muted">{m.desc}</T>
                  </View>
                  <Switch
                    value={!!methods[m.key]}
                    onValueChange={(val) =>
                      updateOrg.mutate({ attendance_methods: { ...methods, [m.key]: val } })
                    }
                  />
                </View>
              ))}
            </Card>

            <Card style={{ gap: spacing.md }}>
              <T variant="h3">Invite Employees</T>
              <View style={styles.navRow}>
                {(["email", "mobile", "qr", "joining_code"] as const).map((ch) => (
                  <Pressable
                    key={ch}
                    onPress={() => setInviteChannel(ch)}
                    style={[
                      styles.navPill,
                      { backgroundColor: inviteChannel === ch ? colors.brandTertiary : colors.surfaceSecondary },
                    ]}
                  >
                    <T variant="caption" color={inviteChannel === ch ? "brandPrimary" : "muted"}>
                      {ch.replace("_", " ").toUpperCase()}
                    </T>
                  </Pressable>
                ))}
              </View>
              <Field
                label="Recipient email / mobile (optional for QR/Code)"
                value={inviteTarget}
                onChangeText={setInviteTarget}
                placeholder="employee@company.com or +91 98..."
              />
              <Button title="Generate Invite" icon="paper-plane-outline" onPress={() => sendInvite.mutate()} loading={sendInvite.isPending} />
              {!!org?.biometric_api_key && (
                <View style={[styles.infoBox, { backgroundColor: colors.surfaceSecondary }]}>
                  <T variant="label">Biometric Device Webhook API Key (Header: X-Biometric-Key)</T>
                  <T variant="caption" style={{ fontFamily: Platform.OS === "web" ? "monospace" : undefined }}>
                    {org.biometric_api_key}
                  </T>
                </View>
              )}
            </Card>
          </View>
        )}

        {/* SECTION 1B: BIOMETRIC HARDWARE DEVICES & DASHBOARD */}
        {section === "biometric" && (
          <View style={{ gap: spacing.lg }}>
            <Card style={{ gap: spacing.md }}>
              <T variant="h3">Biometric Hardware Dashboard</T>
              <T variant="caption" color="muted">
                Last sync: {bioDashQ.data?.last_sync_at ? fmtDate(bioDashQ.data.last_sync_at) : "No events synced yet"} · Vendor adapters (eSSL, ZKTeco, Matrix COSEC) require physical device validation before certification.
              </T>
              <View style={styles.navRow}>
                {[
                  ["Total", bioDashQ.data?.total_devices ?? 0],
                  ["Active", bioDashQ.data?.active_devices ?? 0],
                  ["Online", bioDashQ.data?.online_devices ?? 0],
                  ["Offline", bioDashQ.data?.offline_devices ?? 0],
                  ["Today Events", bioDashQ.data?.today_events ?? 0],
                  ["Synced", bioDashQ.data?.successful_syncs ?? 0],
                  ["Failed", bioDashQ.data?.failed_syncs ?? 0],
                  ["Unmapped", bioDashQ.data?.unmapped_events ?? 0],
                ].map(([lbl, val]) => (
                  <View key={String(lbl)} style={[styles.infoBox, { backgroundColor: colors.surfaceSecondary, minWidth: 96 }]}>
                    <T variant="h3">{val}</T>
                    <T variant="caption" color="muted">{lbl}</T>
                  </View>
                ))}
              </View>
              <View style={styles.navRow}>
                <Button
                  small
                  variant="secondary"
                  icon="download-outline"
                  title="Download CSV Import Template"
                  onPress={async () => {
                    const url = await buildAuthorizedUrl(`${API_BASE}/biometric/import/template`, "bulk_template");
                    if (url) Linking.openURL(url);
                  }}
                />
              </View>
            </Card>

            <Card style={{ gap: spacing.md }}>
              <T variant="h3">Register Biometric Device</T>
              <Field label="Device Name" value={devName} onChangeText={setDevName} placeholder="Main Gate Terminal" />
              <Field label="Serial Number" value={devSerial} onChangeText={setDevSerial} placeholder="ESSL-SN-2026-01" />
              <Field label="Model Number (Optional)" value={devModel} onChangeText={setDevModel} placeholder="X990 / uFace / COSEC" />
              <Field label="Department (Optional)" value={devDept} onChangeText={setDevDept} placeholder="All / Computer Science" />
              <View style={styles.navRow}>
                {(["Generic", "eSSL", "ZKTeco", "Matrix COSEC"] as const).map((mfr) => (
                  <Pressable
                    key={mfr}
                    onPress={() => {
                      setDevMfr(mfr);
                      setDevAdapter(mfr === "eSSL" ? "essl_adms" : mfr === "ZKTeco" ? "zkteco_push" : mfr === "Matrix COSEC" ? "matrix_cosec" : "generic_json");
                    }}
                    style={[styles.navPill, { backgroundColor: devMfr === mfr ? colors.brandPrimary : colors.surfaceSecondary }]}
                  >
                    <T variant="caption" color={devMfr === mfr ? "#FFFFFF" : "onSurface"}>{mfr}</T>
                  </Pressable>
                ))}
              </View>
              <Button
                title="Register Device"
                icon="add-circle-outline"
                disabled={devName.trim().length < 2 || devSerial.trim().length < 2}
                loading={registerDevice.isPending}
                onPress={() => registerDevice.mutate()}
              />
              {newDevSecret && (
                <View style={[styles.infoBox, { backgroundColor: colors.warningSoft }]}>
                  <T variant="bodyMedium">One-Time Device Credentials (Copy Now)</T>
                  <T variant="caption">Device ID: {newDevSecret.id}</T>
                  <T variant="caption">Secret: {newDevSecret.secret}</T>
                </View>
              )}
            </Card>

            <Card style={{ gap: spacing.sm }}>
              <T variant="h3">Registered Devices ({(bioDashQ.data?.devices ?? []).length})</T>
              {(bioDashQ.data?.devices ?? []).length === 0 ? (
                <T variant="caption" color="muted">No biometric terminals registered for this organisation yet.</T>
              ) : (
                (bioDashQ.data?.devices ?? []).map((dev: any) => (
                  <View key={dev.id} style={[styles.toggleRow, { borderBottomColor: colors.divider, flexWrap: "wrap", gap: spacing.xs }]}>
                    <View style={{ flex: 1, minWidth: 200 }}>
                      <T variant="bodyMedium">{dev.name} · {dev.manufacturer ?? "Generic"} {dev.model_number ?? ""}</T>
                      <T variant="caption" color="muted">
                        SN: {dev.serial_number} · Protocol: {dev.adapter} · {dev.online ? "ONLINE" : "OFFLINE"} · Status: {dev.status} · Errors: {dev.failed_sync_count ?? 0}
                      </T>
                    </View>
                    <View style={{ flexDirection: "row", gap: 6, flexWrap: "wrap" }}>
                      {dev.status !== "revoked" && (
                        <Button
                          small
                          variant="secondary"
                          title={dev.status === "active" ? "Deactivate" : "Activate"}
                          onPress={() => toggleDeviceStatus.mutate({ id: dev.id, status: dev.status === "active" ? "inactive" : "active" })}
                        />
                      )}
                      <Button small variant="secondary" title="Rotate Secret" onPress={() => rotateDeviceSecret.mutate(dev.id)} />
                      {dev.status !== "revoked" && (
                        <Button small variant="danger" title="Revoke" onPress={() => revokeDevice.mutate(dev.id)} />
                      )}
                    </View>
                  </View>
                ))
              )}
            </Card>

            <Card style={{ gap: spacing.md }} testID="biometric-mapping-card">
              <T variant="h3">Biometric Employee ID Mapping ({(bioMappingsQ.data ?? []).length})</T>
              <T variant="caption" color="muted">
                Map each hardware terminal employee code to a Clock-In employee profile.
              </T>
              <T variant="label">Select Biometric Device</T>
              <View style={styles.navRow}>
                {(bioDashQ.data?.devices ?? []).map((d: any) => {
                  const sel = (mapDevId || bioDashQ.data?.devices?.[0]?.id) === d.id;
                  return (
                    <Pressable key={d.id} onPress={() => setMapDevId(d.id)} style={[styles.navPill, { backgroundColor: sel ? colors.brandPrimary : colors.surfaceSecondary }]}>
                      <T variant="caption" color={sel ? "#FFFFFF" : "onSurface"}>{d.name}</T>
                    </Pressable>
                  );
                })}
              </View>
              <T variant="label">Select Employee</T>
              <View style={styles.navRow}>
                {(empsQ.data ?? []).slice(0, 12).map((e: any) => {
                  const sel = (mapEmpId || empsQ.data?.[0]?.id) === e.id;
                  return (
                    <Pressable key={e.id} onPress={() => setMapEmpId(e.id)} style={[styles.navPill, { backgroundColor: sel ? colors.brandPrimary : colors.surfaceSecondary }]}>
                      <T variant="caption" color={sel ? "#FFFFFF" : "onSurface"}>{e.name} ({e.employee_code})</T>
                    </Pressable>
                  );
                })}
              </View>
              <Field label="Device Employee ID / Punch Code" value={mapDevCode} onChangeText={setMapDevCode} placeholder="BIO-1001" />
              <Button
                small
                title="Save Biometric Mapping"
                icon="link-outline"
                disabled={!mapDevCode.trim() || (bioDashQ.data?.devices ?? []).length === 0}
                loading={saveBioMapping.isPending}
                onPress={() => saveBioMapping.mutate()}
              />
              {(bioMappingsQ.data ?? []).slice(0, 8).map((m: any) => (
                <View key={m.id} style={[styles.toggleRow, { borderBottomColor: colors.divider }]}>
                  <T variant="caption" style={{ flex: 1 }}>
                    Code {m.device_employee_code} → {m.employee_name ?? m.user_id} (Device: {m.device_name ?? m.device_id})
                  </T>
                  <StatusBadge status="approved" />
                </View>
              ))}
            </Card>

            <Card style={{ gap: spacing.md }} testID="biometric-csv-import-card">
              <T variant="h3">Biometric CSV / Excel Upload &amp; Preview</T>
              <T variant="caption" color="muted">
                Upload a `.csv` or `.xlsx` attendance export from eSSL, ZKTeco, or Matrix to preview valid/unmapped rows before confirming import.
              </T>
              <View style={styles.navRow}>
                <Button
                  small
                  icon="cloud-upload-outline"
                  title="Upload Biometric CSV / Excel"
                  loading={bioImportBusy}
                  onPress={pickBioCsvPreviewWeb}
                />
              </View>
              {bioPreview && (
                <View style={[styles.infoBox, { backgroundColor: colors.surfaceSecondary, gap: spacing.xs }]} testID="biometric-preview-box">
                  <T variant="bodyMedium">
                    Batch {bioPreview.batch_id} · Total: {bioPreview.total_rows ?? 0} · Valid: {bioPreview.valid_count ?? 0} · Conflicts: {bioPreview.conflict_count ?? 0} · Invalid: {bioPreview.invalid_count ?? 0} · Duplicates: {bioPreview.duplicate_count ?? 0}
                  </T>
                  {(bioPreview.valid_rows ?? []).slice(0, 5).map((r: any, i: number) => (
                    <T key={i} variant="caption" color="muted">
                      Row {r.row ?? i + 1}: {r.employee_code} ({r.employee_name}) · {r.date} {r.punch_in}–{r.punch_out}
                    </T>
                  ))}
                  <Button
                    small
                    title="Confirm & Import Attendance"
                    icon="checkmark-done-outline"
                    loading={confirmBioImport.isPending}
                    onPress={() => confirmBioImport.mutate(bioPreview.batch_id)}
                  />
                </View>
              )}
            </Card>
          </View>
        )}

        {/* SECTION 1C: HR WORKFORCE, INDIAN PAYROLL & EXPORTS */}
        {section === "hr_payroll" && (
          <View style={{ gap: spacing.lg }}>
            <Card style={{ gap: spacing.md }}>
              <T variant="h3">Workforce &amp; HR Summary</T>
              <View style={styles.navRow}>
                {[
                  ["Total Staff", wfSummaryQ.data?.total_employees ?? 0],
                  ["Active", wfSummaryQ.data?.active_employees ?? 0],
                  ["Inactive", wfSummaryQ.data?.inactive_employees ?? 0],
                  ["Probation", wfSummaryQ.data?.probation_count ?? 0],
                  ["Exited", wfSummaryQ.data?.exited_count ?? 0],
                  ["Pending Approvals", wfSummaryQ.data?.pending_approvals?.total ?? 0],
                ].map(([lbl, val]) => (
                  <View key={String(lbl)} style={[styles.infoBox, { backgroundColor: colors.surfaceSecondary, minWidth: 105 }]}>
                    <T variant="h3">{val}</T>
                    <T variant="caption" color="muted">{lbl}</T>
                  </View>
                ))}
              </View>
            </Card>

            <Card style={{ gap: spacing.md }}>
              <T variant="h3">Configurable Indian Payroll &amp; Leave Accrual</T>
              <T variant="caption" color="muted">
                EPF {statCfgQ.data?.epf_employee_pct ?? "12.00"}% (ceiling ₹{statCfgQ.data?.epf_wage_ceiling ?? "15000.00"}) · ESI {statCfgQ.data?.esi_employee_pct ?? "0.75"}% (ceiling ₹{statCfgQ.data?.esi_wage_ceiling ?? "21000.00"}) · OT {statCfgQ.data?.overtime_hourly_multiplier ?? "1.50"}x · Statutory Status: {statCfgQ.data?.statutory_validated ? "VALIDATED" : "UNVALIDATED (Demo Publish Only)"}
              </T>
              <Field label="Payroll / Accrual Month (YYYY-MM)" value={payMonth} onChangeText={setPayMonth} placeholder="2026-12" />
              {payrollPreviewQ.data?.hr_review_required && (
                <View
                  testID="payroll-missed-checkout-warning"
                  style={{
                    backgroundColor: colors.warningSoft,
                    borderColor: colors.warning,
                    borderWidth: 1,
                    borderRadius: radius.md,
                    padding: spacing.md,
                    gap: spacing.xs,
                  }}
                >
                  <T variant="bodyMedium" color="warning">
                    HR Review Required — {payrollPreviewQ.data.unresolved_missed_checkouts_total} Unresolved Missed Checkout(s)
                  </T>
                  <T variant="caption" color="onSurfaceSecondary">
                    {payrollPreviewQ.data.hr_review_warning} No salary is deducted automatically.
                  </T>
                  {(payrollPreviewQ.data.slips ?? [])
                    .filter((s: any) => s.needs_hr_review)
                    .slice(0, 5)
                    .map((s: any) => (
                      <T key={s.user_id} variant="caption" color="onSurface">
                        • {s.employee_name} ({s.employee_code}): {s.unresolved_missed_checkouts_count} unresolved ({(s.unresolved_missed_checkout_dates ?? []).join(", ")})
                      </T>
                    ))}
                  <View style={{ alignSelf: "flex-start", marginTop: 4 }}>
                    <Button small variant="secondary" title="Review Missed Checkouts" icon="alert-circle-outline" onPress={() => setSection("missed_checkouts")} />
                  </View>
                </View>
              )}
              <View style={styles.navRow}>
                <Button small title="Generate Draft Payroll" icon="calculator-outline" loading={genPayroll.isPending} onPress={() => genPayroll.mutate()} />
                <Button small variant="secondary" title="Run Monthly Leave Accrual" icon="calendar-outline" loading={runAccrual.isPending} onPress={() => runAccrual.mutate()} />
                {!statCfgQ.data?.statutory_validated && (
                  <Button small variant="secondary" title="Authorise Statutory Config" icon="shield-checkmark-outline" loading={validateStatutory.isPending} onPress={() => validateStatutory.mutate()} />
                )}
              </View>
              {(payrollRunsQ.data ?? []).map((run: any) => (
                <View key={run.id} style={[styles.toggleRow, { borderBottomColor: colors.divider, flexWrap: "wrap", gap: spacing.xs }]}>
                  <View style={{ flex: 1, minWidth: 180 }}>
                    <T variant="bodyMedium">{run.month} · {run.employee_count} employees · Net ₹{run.total_net}</T>
                    <T variant="caption" color="muted">
                      Status: {run.status} · {run.locked ? "LOCKED" : "Unlocked"} · Gross ₹{run.total_gross}
                    </T>
                  </View>
                  <View style={{ flexDirection: "row", gap: 6, flexWrap: "wrap" }}>
                    {run.status === "draft" && (
                      <Button small variant="secondary" title="Approve" onPress={() => payrollRunAction.mutate({ id: run.id, act: "approve" })} />
                    )}
                    {run.status === "approved" && (
                      <Button small title="Publish" onPress={() => payrollRunAction.mutate({ id: run.id, act: "publish" })} />
                    )}
                    {!run.locked && (
                      <Button small variant="danger" title="Lock" onPress={() => payrollRunAction.mutate({ id: run.id, act: "lock" })} />
                    )}
                  </View>
                </View>
              ))}
            </Card>

            <Card style={{ gap: spacing.md }} testID="salary-structure-card">
              <T variant="h3">Individual Employee Salary Structure</T>
              <T variant="label">Select Employee</T>
              <View style={styles.navRow}>
                {(empsQ.data ?? []).slice(0, 12).map((e: any) => {
                  const sel = (salEmpId || empsQ.data?.[0]?.id) === e.id;
                  return (
                    <Pressable key={e.id} onPress={() => setSalEmpId(e.id)} style={[styles.navPill, { backgroundColor: sel ? colors.brandPrimary : colors.surfaceSecondary }]}>
                      <T variant="caption" color={sel ? "#FFFFFF" : "onSurface"}>{e.name} ({e.employee_code})</T>
                    </Pressable>
                  );
                })}
              </View>
              {salStructQ.data?.structure && (
                <T variant="caption" color="muted">
                  Current Fixed Gross: ₹{salStructQ.data.structure.fixed_monthly_gross} (Effective {salStructQ.data.structure.effective_from})
                </T>
              )}
              <View style={styles.navRow}>
                <View style={{ flex: 1, minWidth: 110 }}><Field label="Basic (₹)" value={salBasic} onChangeText={setSalBasic} /></View>
                <View style={{ flex: 1, minWidth: 110 }}><Field label="HRA (₹)" value={salHra} onChangeText={setSalHra} /></View>
                <View style={{ flex: 1, minWidth: 110 }}><Field label="DA (₹)" value={salDa} onChangeText={setSalDa} /></View>
                <View style={{ flex: 1, minWidth: 110 }}><Field label="Special Allow (₹)" value={salSpecial} onChangeText={setSalSpecial} /></View>
              </View>
              <View style={styles.navRow}>
                <View style={{ flex: 1, minWidth: 130 }}><Field label="Effective From" value={salEffFrom} onChangeText={setSalEffFrom} /></View>
                <View style={{ flex: 2, minWidth: 160 }}><Field label="Revision Reason" value={salReason} onChangeText={setSalReason} /></View>
              </View>
              <View style={styles.navRow}>
                <Pressable onPress={() => setSalEpf(!salEpf)} style={[styles.navPill, { backgroundColor: salEpf ? colors.brandPrimary : colors.surfaceSecondary }]}>
                  <T variant="caption" color={salEpf ? "#FFFFFF" : "muted"}>EPF {salEpf ? "ON" : "OFF"}</T>
                </Pressable>
                <Pressable onPress={() => setSalEsi(!salEsi)} style={[styles.navPill, { backgroundColor: salEsi ? colors.brandPrimary : colors.surfaceSecondary }]}>
                  <T variant="caption" color={salEsi ? "#FFFFFF" : "muted"}>ESI {salEsi ? "ON" : "OFF"}</T>
                </Pressable>
                <Pressable onPress={() => setSalPt(!salPt)} style={[styles.navPill, { backgroundColor: salPt ? colors.brandPrimary : colors.surfaceSecondary }]}>
                  <T variant="caption" color={salPt ? "#FFFFFF" : "muted"}>PT {salPt ? "ON" : "OFF"}</T>
                </Pressable>
              </View>
              <Button small title="Save Salary Structure" icon="save-outline" loading={saveSalaryStructure.isPending} onPress={() => saveSalaryStructure.mutate()} />
            </Card>

            <Card style={{ gap: spacing.md }} testID="leave-policy-card">
              <T variant="h3">Leave Policy Configuration</T>
              <T variant="caption" color="muted">
                Configure annual paid allocations (days/year). Current: CL {leavePolQ.data?.casual?.annual_allocation ?? 12} · SL {leavePolQ.data?.sick?.annual_allocation ?? 10} · EL {leavePolQ.data?.earned?.annual_allocation ?? 15}
              </T>
              <View style={styles.navRow}>
                <View style={{ flex: 1, minWidth: 95 }}><Field label="Casual Leave / yr" value={polCasual} onChangeText={setPolCasual} /></View>
                <View style={{ flex: 1, minWidth: 95 }}><Field label="Sick Leave / yr" value={polSick} onChangeText={setPolSick} /></View>
                <View style={{ flex: 1, minWidth: 95 }}><Field label="Earned Leave / yr" value={polEarned} onChangeText={setPolEarned} /></View>
              </View>
              <Button small title="Save Leave Policies" icon="checkmark-circle-outline" loading={saveLeavePolicies.isPending} onPress={() => saveLeavePolicies.mutate()} />
            </Card>

            <Card style={{ gap: spacing.md }} testID="exit-clearance-card">
              <T variant="h3">Employee Exit &amp; Clearance Checklist</T>
              <T variant="caption" color="muted">
                Deactivates login, revokes all active tokens, and preserves historical attendance and payroll records.
              </T>
              <View style={styles.navRow}>
                {(empsQ.data ?? []).filter((e: any) => e.active && e.id !== user.id).slice(0, 10).map((e: any) => {
                  const sel = exitEmpId === e.id;
                  return (
                    <Pressable key={e.id} onPress={() => setExitEmpId(e.id)} style={[styles.navPill, { backgroundColor: sel ? colors.error : colors.surfaceSecondary }]}>
                      <T variant="caption" color={sel ? "#FFFFFF" : "onSurface"}>{e.name} ({e.employee_code})</T>
                    </Pressable>
                  );
                })}
              </View>
              <View style={styles.navRow}>
                {(["resignation", "termination", "retirement", "contract_end"] as const).map((t) => (
                  <Pressable key={t} onPress={() => setExitType(t)} style={[styles.navPill, { backgroundColor: exitType === t ? colors.brandPrimary : colors.surfaceSecondary }]}>
                    <T variant="caption" color={exitType === t ? "#FFFFFF" : "onSurface"}>{t.replace("_", " ").toUpperCase()}</T>
                  </Pressable>
                ))}
              </View>
              <View style={styles.navRow}>
                <View style={{ flex: 1, minWidth: 130 }}><Field label="Last Working Day" value={exitLwd} onChangeText={setExitLwd} /></View>
                <View style={{ flex: 2, minWidth: 160 }}><Field label="Exit Reason" value={exitReason} onChangeText={setExitReason} placeholder="Resignation / contract completion" /></View>
              </View>
              <View style={styles.navRow}>
                {[
                  ["IT Assets", clrIt, setClrIt],
                  ["ID Card", clrId, setClrId],
                  ["Finance Dues", clrFin, setClrFin],
                  ["HR Interview", clrHr, setClrHr],
                ].map(([lbl, val, setter]: any) => (
                  <Pressable key={String(lbl)} onPress={() => setter(!val)} style={[styles.navPill, { backgroundColor: val ? colors.brandPrimary : colors.surfaceSecondary }]}>
                    <T variant="caption" color={val ? "#FFFFFF" : "muted"}>{val ? "✓ " : "○ "}{lbl}</T>
                  </Pressable>
                ))}
              </View>
              <Button small variant="danger" title="Process Exit & Revoke Access" disabled={!exitEmpId} loading={processExit.isPending} onPress={() => processExit.mutate()} />
            </Card>

            <Card style={{ gap: spacing.sm }}>
              <T variant="h3">Authorised HR &amp; Payroll CSV Exports</T>
              <View style={styles.navRow}>
                {[
                  ["employees", "Employee Master"],
                  ["leave_balances", "Leave Balances"],
                  ["payroll_register", "Payroll Register"],
                  ["claims", "Expense Claims"],
                  ["rosters", "Shift Rosters"],
                  ["overtime", "Overtime Log"],
                ].map(([type, label]) => (
                  <Button
                    key={type}
                    small
                    variant="secondary"
                    icon="download-outline"
                    title={label}
                    onPress={async () => {
                      const url = await buildAuthorizedUrl(`${API_BASE}/reports/export/${type}?month=${payMonth}`, "hr_report");
                      if (url) Linking.openURL(url);
                    }}
                  />
                ))}
              </View>
            </Card>
          </View>
        )}

        {/* SECTION 2: EMPLOYEES & BULK IMPORT */}
        {section === "employees" && (
          <View style={{ gap: spacing.lg }}>
            {(profileReqsQ.data ?? []).length > 0 && (
              <Card
                style={{ gap: spacing.sm, borderWidth: 1.5, borderColor: colors.brandPrimary }}
                testID="hr-profile-change-requests"
              >
                <T variant="h3">Pending Profile Identity Change Requests ({(profileReqsQ.data ?? []).length})</T>
                {(profileReqsQ.data ?? []).map((req: any) => (
                  <View key={req.id} style={[styles.toggleRow, { borderBottomColor: colors.divider, flexWrap: "wrap", gap: spacing.xs }]}>
                    <View style={{ flex: 1, minWidth: 200 }}>
                      <T variant="bodyMedium">{req.employee_name} ({req.employee_code})</T>
                      <T variant="caption" color="muted">
                        {Object.entries(req.requested_values ?? {})
                          .map(([k, v]) => `${k === "date_of_birth" ? "DOB" : "Name"}: ${req.current_values?.[k] || "—"} → ${v}`)
                          .join(" · ")}
                      </T>
                    </View>
                    <View style={{ flexDirection: "row", gap: 6 }}>
                      <Button
                        small
                        title="Approve"
                        icon="checkmark-outline"
                        loading={decideProfileReq.isPending}
                        onPress={() => decideProfileReq.mutate({ id: req.id, action: "approve" })}
                      />
                      <Button
                        small
                        variant="danger"
                        title="Reject"
                        icon="close-outline"
                        loading={decideProfileReq.isPending}
                        onPress={() => decideProfileReq.mutate({ id: req.id, action: "reject" })}
                      />
                    </View>
                  </View>
                ))}
              </Card>
            )}

            {editEmpId && (
              <Card style={{ gap: spacing.md, borderWidth: 1.5, borderColor: colors.brandPrimary }} testID="hr-edit-employee-profile-card">
                <View style={{ flexDirection: "row", justifyContent: "space-between", alignItems: "center" }}>
                  <T variant="h3">Edit Employee Master Profile</T>
                  <Button small variant="secondary" title="Close" onPress={() => setEditEmpId(null)} />
                </View>
                <T variant="caption" color="muted">
                  Official Information (single master record; changes sync automatically to employee profile)
                </T>
                <View style={styles.navRow}>
                  <View style={{ flex: 1, minWidth: 110 }}><Field label="Employee ID" value={epCode} onChangeText={setEpCode} /></View>
                  <View style={{ flex: 1, minWidth: 180 }}><Field label="Institutional Email" value={epEmail} onChangeText={setEpEmail} /></View>
                  <View style={{ flex: 1, minWidth: 130 }}><Field label="Department" value={epDept} onChangeText={setEpDept} /></View>
                </View>
                <View style={styles.navRow}>
                  <View style={{ flex: 1, minWidth: 130 }}><Field label="Designation" value={epDesig} onChangeText={setEpDesig} /></View>
                  <View style={{ flex: 1, minWidth: 130 }}><Field label="Joining Date (YYYY-MM-DD)" value={epJoin} onChangeText={setEpJoin} /></View>
                  <View style={{ flex: 1, minWidth: 130 }}><Field label="Employment Type (Full-time / Part-time)" value={epEmpType} onChangeText={setEpEmpType} /></View>
                </View>
                <T variant="caption" color="muted">Personal Information</T>
                <View style={styles.navRow}>
                  <View style={{ flex: 1, minWidth: 90 }}><Field label="Prefix" value={epPrefix} onChangeText={setEpPrefix} placeholder="Dr. / Mr. / Ms." /></View>
                  <View style={{ flex: 2, minWidth: 160 }}><Field label="Full Name" value={epName} onChangeText={setEpName} /></View>
                  <View style={{ flex: 1, minWidth: 120 }}><Field label="Gender" value={epGender} onChangeText={setEpGender} placeholder="Male / Female / Other" /></View>
                </View>
                <View style={styles.navRow}>
                  <View style={{ flex: 1, minWidth: 130 }}><Field label="Date of Birth (YYYY-MM-DD)" value={epDob} onChangeText={setEpDob} /></View>
                  <View style={{ flex: 1, minWidth: 110 }}><Field label="Blood Group" value={epBlood} onChangeText={setEpBlood} placeholder="O+ / A- / Unknown" /></View>
                </View>
                <View style={styles.navRow}>
                  <View style={{ flex: 1, minWidth: 130 }}><Field label="Emergency Contact Name" value={epEcName} onChangeText={setEpEcName} /></View>
                  <View style={{ flex: 1, minWidth: 120 }}><Field label="Relationship" value={epEcRel} onChangeText={setEpEcRel} /></View>
                  <View style={{ flex: 1, minWidth: 130 }}><Field label="Emergency Mobile" value={epEcPhone} onChangeText={setEpEcPhone} /></View>
                </View>
                <View style={styles.navRow}>
                  <View style={{ flex: 1, minWidth: 120 }}><Field label="House / Flat No." value={epHouse} onChangeText={setEpHouse} /></View>
                  <View style={{ flex: 2, minWidth: 160 }}><Field label="Street / Locality" value={epStreet} onChangeText={setEpStreet} /></View>
                  <View style={{ flex: 1, minWidth: 120 }}><Field label="City / Town / Village" value={epCity} onChangeText={setEpCity} /></View>
                </View>
                <View style={styles.navRow}>
                  <View style={{ flex: 1, minWidth: 120 }}><Field label="District" value={epDistrict} onChangeText={setEpDistrict} /></View>
                  <View style={{ flex: 1, minWidth: 120 }}><Field label="State" value={epState} onChangeText={setEpState} /></View>
                  <View style={{ flex: 1, minWidth: 100 }}><Field label="PIN Code" value={epPin} onChangeText={setEpPin} /></View>
                </View>
                <Button
                  small
                  title="Save Master Profile"
                  icon="checkmark-circle-outline"
                  loading={saveEmpMasterProfile.isPending}
                  onPress={() => saveEmpMasterProfile.mutate()}
                />
                {!!epPendingEmail && (
                  <View style={[styles.infoBox, { backgroundColor: colors.surfaceSecondary, gap: spacing.xs }]}>
                    <T variant="bodyMedium">Verify Institutional Email Change → {epPendingEmail}</T>
                    <Field
                      label="Verification Token"
                      value={epEmailToken}
                      onChangeText={setEpEmailToken}
                      placeholder="Paste verification token"
                    />
                    <Button
                      small
                      title="Verify & Apply New Email"
                      icon="shield-checkmark-outline"
                      loading={verifyEmpEmailChange.isPending}
                      onPress={() => verifyEmpEmailChange.mutate()}
                    />
                  </View>
                )}
              </Card>
            )}

            <Card style={{ gap: spacing.md }} testID="employee-onboard-card">
              <T variant="h3">Onboard New Employee</T>
              <View style={styles.navRow}>
                <View style={{ flex: 1, minWidth: 140 }}><Field label="Full Name" value={obName} onChangeText={setObName} placeholder="Dr. Priya Nair" /></View>
                <View style={{ flex: 1, minWidth: 160 }}><Field label="Work Email" value={obEmail} onChangeText={setObEmail} placeholder="priya@college.edu" /></View>
                <View style={{ flex: 1, minWidth: 100 }}><Field label="Employee Code" value={obCode} onChangeText={setObCode} placeholder="EMP201" /></View>
              </View>
              <View style={styles.navRow}>
                <View style={{ flex: 1, minWidth: 130 }}><Field label="Department" value={obDept} onChangeText={setObDept} /></View>
                <View style={{ flex: 1, minWidth: 130 }}><Field label="Designation" value={obDesig} onChangeText={setObDesig} /></View>
                <View style={{ flex: 1, minWidth: 130 }}><Field label="Initial Password" value={obPass} onChangeText={setObPass} /></View>
              </View>
              <Button small title="Onboard Employee" icon="person-add-outline" disabled={!obName.trim() || !obEmail.trim() || !obCode.trim()} loading={onboardEmp.isPending} onPress={() => onboardEmp.mutate()} />
            </Card>

            <Card style={{ gap: spacing.md }}>
              <T variant="h3">Bulk Employee Registration (Excel / CSV)</T>
              <T variant="caption" color="muted">
                Upload a `.csv` or `.xlsx` file with columns: name, email, employee_code, phone, role, department, designation, employee_category, employment_type, joining_date, monthly_gross.
              </T>
              <View style={styles.navRow}>
                <Button
                  title="Download CSV Template"
                  variant="secondary"
                  small
                  icon="download-outline"
                  onPress={async () => {
                    const url = await buildAuthorizedUrl(`${API_BASE}/org-admin/employees/bulk-template`, "bulk_template");
                    if (url) Linking.openURL(url);
                  }}
                />
                <Button
                  title="Upload CSV / Excel"
                  small
                  icon="cloud-upload-outline"
                  loading={bulkBusy}
                  onPress={pickAndUploadBulkWeb}
                />
              </View>
              {bulkReport && (
                <View style={[styles.infoBox, { backgroundColor: colors.surfaceSecondary }]}>
                  <T variant="bodyMedium">
                    Processed {bulkReport.total_rows} rows · Created: {bulkReport.created_count} · Duplicates: {bulkReport.duplicate_count} · Errors: {bulkReport.error_count}
                  </T>
                  {(bulkReport.duplicates ?? []).slice(0, 5).map((d: any, i: number) => (
                    <T key={i} variant="caption" color="warning">Row {d.row}: {d.email} ({d.reason})</T>
                  ))}
                  {(bulkReport.errors ?? []).slice(0, 5).map((e: any, i: number) => (
                    <T key={i} variant="caption" color="error">Row {e.row}: {e.error}</T>
                  ))}
                </View>
              )}
            </Card>

            <Card style={{ gap: spacing.sm }} testID="hr-accounts-directory">
              <T variant="h3">Organisation Directory &amp; Account Controls ({(empsQ.data ?? []).length})</T>
              <T variant="caption" color="muted">
                HR Admins manage registration status, activation invites, secure password resets, and session revocation without ever viewing employee passwords.
              </T>
              {(empsQ.data ?? []).map((e) => {
                const stLabel = e.account_status_label ?? (e.active ? "Active" : "Deactivated");
                return (
                  <View key={e.id} style={[styles.toggleRow, { borderBottomColor: colors.divider, flexWrap: "wrap", gap: spacing.xs }]}>
                    <View style={{ flex: 1, minWidth: 200 }}>
                      <T variant="bodyMedium">{e.name} ({e.employee_code})</T>
                      <T variant="caption" color="muted">
                        {e.email} · {e.department} · {e.designation}
                      </T>
                    </View>
                    <StatusBadge status={stLabel} />
                    <View style={{ flexDirection: "row", gap: 6, flexWrap: "wrap" }}>
                      <Button
                        small
                        variant="secondary"
                        title="Edit Profile"
                        icon="create-outline"
                        loading={epLoading && editEmpId === e.id}
                        onPress={() => openEditEmployeeProfile(e.id)}
                      />
                      {e.id !== user.id && (
                        <>
                          {stLabel === "Pending Registration" && (
                            <Button small variant="secondary" title="Resend Invite" onPress={() => hrAccountAction.mutate({ id: e.id, action: "resend-activation" })} />
                          )}
                          <Button small variant="secondary" title="Reset Password" onPress={() => hrAccountAction.mutate({ id: e.id, action: "initiate-reset" })} />
                          <Button small variant="secondary" title="Revoke Sessions" onPress={() => hrAccountAction.mutate({ id: e.id, action: "revoke-sessions" })} />
                          {stLabel === "Active" && (
                            <Button small variant="ghost" title="Suspend" onPress={() => hrAccountAction.mutate({ id: e.id, action: "status", status: "suspended" })} />
                          )}
                          <Button
                            small
                            variant={stLabel === "Deactivated" ? "secondary" : "danger"}
                            title={stLabel === "Deactivated" ? "Activate" : "Deactivate"}
                            onPress={() => hrAccountAction.mutate({ id: e.id, action: "status", status: stLabel === "Deactivated" ? "active" : "deactivated" })}
                          />
                        </>
                      )}
                    </View>
                  </View>
                );
              })}
            </Card>
          </View>
        )}

        {/* SECTION 3: BRANCHES, DEPARTMENTS & SHIFTS */}
        {section === "structure" && (
          <View style={{ gap: spacing.lg }}>
            <CampusAndEmployeeOpsPanel />
            <DesignationsAndCampusPanel />
            <Card style={{ gap: spacing.sm }}>
              <T variant="h3">Branches & Campuses ({(branchesQ.data ?? []).length})</T>
              {(branchesQ.data ?? []).map((b) => (
                <T key={b.id} variant="body">• {b.name} ({b.city || "HQ"}) — {b.lat}, {b.lng} ({b.radius_m}m)</T>
              ))}
              <View style={styles.navRow}>
                <View style={{ flex: 1, minWidth: 160 }}><Field label="Branch name" value={brName} onChangeText={setBrName} placeholder="North Campus" /></View>
                <View style={{ flex: 1, minWidth: 120 }}><Field label="City" value={brCity} onChangeText={setBrCity} placeholder="Bengaluru" /></View>
              </View>
              <View style={styles.navRow}>
                <View style={{ flex: 1 }}><Field label="Latitude" value={brLat} onChangeText={setBrLat} /></View>
                <View style={{ flex: 1 }}><Field label="Longitude" value={brLng} onChangeText={setBrLng} /></View>
              </View>
              <Button title="Add Branch" small disabled={!brName.trim()} onPress={() => addBranch.mutate()} />
            </Card>

            <Card style={{ gap: spacing.sm }}>
              <T variant="h3">Departments ({(deptsQ.data ?? []).length})</T>
              <View style={styles.navRow}>
                {(deptsQ.data ?? []).map((d) => <StatusBadge key={d.id} status={`${d.name} (${d.code})`} />)}
              </View>
              <Field label="New department" value={deptName} onChangeText={setDeptName} placeholder="Computer Science / Cardiology / Sales" />
              <Button title="Add Department" small disabled={!deptName.trim()} onPress={() => addDept.mutate()} />
            </Card>

            <Card style={{ gap: spacing.sm }}>
              <T variant="h3">Shifts ({(shiftsQ.data ?? []).length})</T>
              {(shiftsQ.data ?? []).map((s) => (
                <T key={s.id} variant="body">• {s.name}: {s.shift_start} – {s.shift_end} (Grace {s.grace_minutes}m)</T>
              ))}
              <View style={styles.navRow}>
                <View style={{ flex: 2, minWidth: 140 }}><Field label="Shift name" value={shiftName} onChangeText={setShiftName} placeholder="Morning Shift" /></View>
                <View style={{ flex: 1, minWidth: 90 }}><Field label="Start" value={shiftStart} onChangeText={setShiftStart} placeholder="09:00" /></View>
                <View style={{ flex: 1, minWidth: 90 }}><Field label="End" value={shiftEnd} onChangeText={setShiftEnd} placeholder="18:00" /></View>
              </View>
              <Button title="Add Shift" small disabled={!shiftName.trim()} onPress={() => addShift.mutate()} />
            </Card>

            <Card style={{ gap: spacing.md }} testID="roster-assignment-card">
              <T variant="h3">Employee &amp; Department Roster Assignment ({(rostersQ.data ?? []).length})</T>
              <View style={styles.navRow}>
                {(["employee", "department"] as const).map((sc) => (
                  <Pressable key={sc} onPress={() => setRosScope(sc)} style={[styles.navPill, { backgroundColor: rosScope === sc ? colors.brandPrimary : colors.surfaceSecondary }]}>
                    <T variant="caption" color={rosScope === sc ? "#FFFFFF" : "onSurface"}>{sc.toUpperCase()}</T>
                  </Pressable>
                ))}
              </View>
              {rosScope === "employee" ? (
                <View style={styles.navRow}>
                  {(empsQ.data ?? []).slice(0, 10).map((e: any) => {
                    const sel = (rosEmpId || empsQ.data?.[0]?.id) === e.id;
                    return (
                      <Pressable key={e.id} onPress={() => setRosEmpId(e.id)} style={[styles.navPill, { backgroundColor: sel ? colors.brandPrimary : colors.surfaceSecondary }]}>
                        <T variant="caption" color={sel ? "#FFFFFF" : "onSurface"}>{e.name}</T>
                      </Pressable>
                    );
                  })}
                </View>
              ) : (
                <Field label="Department" value={rosDept} onChangeText={setRosDept} placeholder="Computer Science" />
              )}
              <T variant="label">Shift Template</T>
              <View style={styles.navRow}>
                {(shiftTemplatesQ.data ?? shiftsQ.data ?? []).map((s: any) => {
                  const sel = (rosShiftId || (shiftTemplatesQ.data ?? shiftsQ.data ?? [])[0]?.id) === s.id;
                  return (
                    <Pressable key={s.id} onPress={() => setRosShiftId(s.id)} style={[styles.navPill, { backgroundColor: sel ? colors.brandPrimary : colors.surfaceSecondary }]}>
                      <T variant="caption" color={sel ? "#FFFFFF" : "onSurface"}>{s.name} ({s.shift_start}–{s.shift_end})</T>
                    </Pressable>
                  );
                })}
              </View>
              <Field label="Effective From (YYYY-MM-DD)" value={rosFrom} onChangeText={setRosFrom} />
              <Button small title="Assign Roster" icon="calendar-outline" loading={assignRoster.isPending} onPress={() => assignRoster.mutate()} />
              {(rostersQ.data ?? []).slice(0, 6).map((r: any) => (
                <T key={r.id} variant="caption" color="muted">
                  • [{r.scope}] {r.department ?? r.user_id} → {r.shift_name} (from {r.effective_from})
                </T>
              ))}
            </Card>
          </View>
        )}

        {/* SECTION 4: GEO-FENCES & DYNAMIC QR */}
        {section === "geofences" && (
          <View style={{ gap: spacing.lg }}>
            <Card style={{ gap: spacing.sm }}>
              <T variant="h3">Live Dynamic Workplace QR Token (Refreshes every 60s)</T>
              <T variant="caption" color="muted">
                Employees can scan or enter this rotating token for Dynamic QR attendance.
              </T>
              <View style={[styles.infoBox, { backgroundColor: colors.surfaceSecondary }]}>
                <T variant="bodyMedium" style={{ fontFamily: Platform.OS === "web" ? "monospace" : undefined }}>
                  {qrQ.data?.qr_token ?? "Generating..."}
                </T>
              </View>
              <Button title="Refresh QR Token" small variant="secondary" onPress={() => qrQ.refetch()} />
            </Card>

            <Card style={{ gap: spacing.md }}>
              <T variant="h3">Configure Circular or Polygon Geo-fence</T>
              <Field label="Zone / Building name" value={gfName} onChangeText={setGfName} placeholder="Science Block / Main Gate / Client Site" />
              <View style={styles.navRow}>
                {(["circle", "polygon"] as const).map((t) => (
                  <Pressable
                    key={t}
                    onPress={() => setGfType(t)}
                    style={[styles.navPill, { backgroundColor: gfType === t ? colors.brandPrimary : colors.surfaceSecondary }]}
                  >
                    <T variant="caption" color={gfType === t ? "#FFFFFF" : "onSurface"}>{t.toUpperCase()}</T>
                  </Pressable>
                ))}
                {(["branch", "department", "employee", "temporary", "on_duty"] as const).map((sc) => (
                  <Pressable
                    key={sc}
                    onPress={() => setGfScope(sc)}
                    style={[styles.navPill, { backgroundColor: gfScope === sc ? colors.brandTertiary : colors.surfaceSecondary }]}
                  >
                    <T variant="caption" color={gfScope === sc ? "brandPrimary" : "muted"}>{sc.replace("_", " ")}</T>
                  </Pressable>
                ))}
              </View>
              {gfType === "circle" ? (
                <View style={styles.navRow}>
                  <View style={{ flex: 1 }}><Field label="Lat" value={gfLat} onChangeText={setGfLat} /></View>
                  <View style={{ flex: 1 }}><Field label="Lng" value={gfLng} onChangeText={setGfLng} /></View>
                  <View style={{ flex: 1 }}><Field label="Radius (m)" value={gfRadius} onChangeText={setGfRadius} /></View>
                </View>
              ) : (
                <Field
                  label="Polygon vertices (lat,lng; lat,lng; ...)"
                  value={gfPolyText}
                  onChangeText={setGfPolyText}
                  multiline
                />
              )}
              <Button title="Save Geo-fence" icon="location-outline" disabled={!gfName.trim()} onPress={() => addGeofence.mutate()} loading={addGeofence.isPending} />

              <View style={{ gap: spacing.xs, marginTop: spacing.sm }}>
                <T variant="label">Active Geo-fences ({(gfQ.data ?? []).length})</T>
                {(gfQ.data ?? []).map((g) => (
                  <View key={g.id} style={[styles.toggleRow, { borderBottomColor: colors.divider }]}>
                    <View style={{ flex: 1 }}>
                      <T variant="bodyMedium">{g.name}</T>
                      <T variant="caption" color="muted">
                        {g.fence_type} · scope: {g.scope} · {g.fence_type === "circle" ? `${g.lat}, ${g.lng} (${g.radius_m}m)` : `${(g.polygon ?? []).length} vertices`}
                      </T>
                    </View>
                    <Button small variant="ghost" title="Delete" onPress={() => deleteGeofence.mutate(g.id)} />
                  </View>
                ))}
              </View>
            </Card>
          </View>
        )}

        {/* SECTION 5: OFFLINE & FACE REVIEWS */}
        {section === "reviews" && (
          <View style={{ gap: spacing.lg }}>
            <Card style={{ gap: spacing.sm }}>
              <T variant="h3">Pending Offline Attendance Verification ({(offlineQ.data ?? []).length})</T>
              {(offlineQ.data ?? []).length === 0 ? (
                <T variant="caption" color="muted">No pending offline records.</T>
              ) : (
                (offlineQ.data ?? []).map((item) => (
                  <View key={item.id} style={[styles.toggleRow, { borderBottomColor: colors.divider }]}>
                    <View style={{ flex: 1 }}>
                      <T variant="bodyMedium">{item.employee?.name ?? item.user_id} · {item.action.toUpperCase()} ({item.date})</T>
                      <T variant="caption" color="muted">Device time: {fmtDate(item.device_timestamp)} · Method: {item.method}</T>
                      {(item.flags ?? []).length > 0 && (
                        <T variant="caption" color="error">Flags: {(item.flags ?? []).join(", ")}</T>
                      )}
                    </View>
                    <View style={{ flexDirection: "row", gap: 6 }}>
                      <Button small title="Approve" onPress={() => reviewOffline.mutate({ id: item.id, action: "approve" })} />
                      <Button small variant="secondary" title="Reject" onPress={() => reviewOffline.mutate({ id: item.id, action: "reject" })} />
                    </View>
                  </View>
                ))
              )}
            </Card>

            <Card style={{ gap: spacing.sm }}>
              <T variant="h3">Pending Face Verification Reviews ({(faceQ.data ?? []).length})</T>
              {(faceQ.data ?? []).length === 0 ? (
                <T variant="caption" color="muted">No failed or flagged face verifications pending review.</T>
              ) : (
                (faceQ.data ?? []).map((item) => (
                  <View key={item.id} style={[styles.toggleRow, { borderBottomColor: colors.divider }]}>
                    <View style={{ flex: 1 }}>
                      <T variant="bodyMedium">{item.employee?.name ?? item.user_id}</T>
                      <T variant="caption" color="muted">
                        Similarity: {Math.round((item.similarity_score ?? 0) * 100)}% (threshold {Math.round((item.threshold ?? 0.78) * 100)}%) · Flags: {(item.flags ?? []).join(", ") || "low_score"}
                      </T>
                    </View>
                    <View style={{ flexDirection: "row", gap: 6 }}>
                      <Button small title="Approve" onPress={() => reviewFace.mutate({ id: item.id, action: "approve" })} />
                      <Button small variant="secondary" title="Reject" onPress={() => reviewFace.mutate({ id: item.id, action: "reject" })} />
                    </View>
                  </View>
                ))
              )}
            </Card>
          </View>
        )}
      </ScrollView>
    </View>
  );
}

const styles = StyleSheet.create({
  navRow: { flexDirection: "row", flexWrap: "wrap", gap: spacing.xs, alignItems: "center" },
  navPill: { flexDirection: "row", alignItems: "center", gap: 6, paddingHorizontal: 12, paddingVertical: 8, borderRadius: radius.pill },
  toggleRow: { flexDirection: "row", alignItems: "center", gap: spacing.sm, paddingVertical: spacing.sm, borderBottomWidth: StyleSheet.hairlineWidth },
  infoBox: { padding: spacing.md, borderRadius: radius.md, gap: 4 },
});
