import { Ionicons } from "@react-native-vector-icons/ionicons";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { Pressable, StyleSheet, View } from "react-native";

import { api } from "@/src/api";
import { Button, Card, Field, StatusBadge, T } from "@/src/components/ui";
import { font, radius, spacing, useTheme } from "@/src/theme";
import { useToast } from "@/src/toast";
import {
  classifyFailureState,
  formatAgeHoursLabel,
  formatAlertSubmissionNote,
  formatByteSize,
  formatISTTimestamp,
  formatMonitoringFreshness,
  getMonitoringBadgeSeverity,
} from "@/src/utils/monitoring-helpers";

export function CampusAndEmployeeOpsPanel() {
  const { colors } = useTheme();
  const qc = useQueryClient();
  const toast = useToast();

  const branchesQ = useQuery({ queryKey: ["org-admin-branches"], queryFn: () => api<any[]>("/org-admin/branches") });
  const empsQ = useQuery({ queryKey: ["org-admin-emps"], queryFn: () => api<any[]>("/hr/accounts") });
  const deptsQ = useQuery({ queryKey: ["org-admin-depts"], queryFn: () => api<any[]>("/org-admin/departments") });

  // Edit Campus state
  const [editBranchId, setEditBranchId] = useState("");
  const [editLat, setEditLat] = useState("");
  const [editLng, setEditLng] = useState("");
  const [editRad, setEditRad] = useState("250");

  // Multi-Campus, Transfer & Document Verification state
  const [selEmpId, setSelEmpId] = useState("");
  const [authCampusIds, setAuthCampusIds] = useState<string[]>([]);
  const [transferDept, setTransferDept] = useState("");
  const [transferReason, setTransferReason] = useState("");
  const [docRemarks, setDocRemarks] = useState("");

  const empProfileQ = useQuery({
    queryKey: ["org-emp-profile", selEmpId],
    queryFn: () => api<any>(`/org-admin/employees/${selEmpId}/profile`),
    enabled: !!selEmpId,
  });

  const verifyDocMut = useMutation({
    mutationFn: ({ docId, verified }: { docId: string; verified: boolean }) =>
      api(`/org-admin/employees/${selEmpId}/documents/${docId}/verify`, {
        method: "PATCH",
        body: { verified, remarks: docRemarks || (verified ? "Verified by HR" : "Verification revoked") },
      }),
    onSuccess: () => {
      setDocRemarks("");
      qc.invalidateQueries({ queryKey: ["org-emp-profile", selEmpId] });
      toast("Document verification status updated");
    },
    onError: (e: any) => toast(e.message ?? "Document verification failed", "error"),
  });

  const updateBranchMut = useMutation({
    mutationFn: () =>
      api(`/org-admin/branches/${editBranchId}`, {
        method: "PUT",
        body: {
          lat: editLat ? parseFloat(editLat) : undefined,
          lng: editLng ? parseFloat(editLng) : undefined,
          radius_m: editRad ? parseInt(editRad, 10) : undefined,
        },
      }),
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ["org-admin-branches"] });
      toast("Campus coordinates & radius updated");
    },
    onError: (e: any) => toast(e.message ?? "Campus update failed", "error"),
  });

  const assignCampusesMut = useMutation({
    mutationFn: () =>
      api(`/org-admin/employees/${selEmpId}/campuses`, {
        method: "PATCH",
        body: { office_id: authCampusIds[0] || undefined, authorized_office_ids: authCampusIds },
      }),
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ["org-admin-emps"] });
      toast("Employee authorised campuses updated");
    },
    onError: (e: any) => toast(e.message ?? "Campus assignment failed", "error"),
  });

  const transferMut = useMutation({
    mutationFn: () =>
      api(`/org-admin/employees/${selEmpId}/transfer`, {
        method: "POST",
        body: { new_department: transferDept, reason: transferReason || "Department transfer" },
      }),
    onSuccess: () => {
      setTransferReason("");
      qc.invalidateQueries({ queryKey: ["org-admin-emps"] });
      toast("Employee department transfer recorded");
    },
    onError: (e: any) => toast(e.message ?? "Transfer failed", "error"),
  });

  const toggleCampus = (id: string) => {
    setAuthCampusIds((prev) => (prev.includes(id) ? prev.filter((x) => x !== id) : [...prev, id]));
  };

  return (
    <View style={{ gap: spacing.md }} testID="campus-employee-ops-panel">
      <Card style={{ gap: spacing.md }}>
        <T variant="h3">Edit Campus Location &amp; Radius</T>
        <View style={styles.chipWrap}>
          {(branchesQ.data ?? []).map((b: any) => {
            const on = editBranchId === b.id;
            return (
              <Pressable
                key={b.id}
                onPress={() => {
                  setEditBranchId(b.id);
                  setEditLat(String(b.lat ?? ""));
                  setEditLng(String(b.lng ?? ""));
                  setEditRad(String(b.radius_m ?? 250));
                }}
                style={[styles.chip, { backgroundColor: on ? colors.brandPrimary : colors.surfaceSecondary, borderColor: on ? colors.brandPrimary : colors.border }]}
              >
                <T variant="caption" color={on ? colors.onBrandPrimary : "onSurface"}>{b.name} ({b.radius_m ?? 300}m)</T>
              </Pressable>
            );
          })}
        </View>
        {!!editBranchId && (
          <View style={{ gap: spacing.sm }}>
            <View style={styles.gridRow}>
              <View style={styles.gridCol}><Field label="Latitude" value={editLat} onChangeText={setEditLat} /></View>
              <View style={styles.gridCol}><Field label="Longitude" value={editLng} onChangeText={setEditLng} /></View>
              <View style={styles.gridCol}><Field label="Allowed Radius (m)" value={editRad} onChangeText={setEditRad} /></View>
            </View>
            <Button small title="Save Campus Coordinates" icon="location-outline" loading={updateBranchMut.isPending} onPress={() => updateBranchMut.mutate()} />
          </View>
        )}
      </Card>

      <Card style={{ gap: spacing.md }}>
        <T variant="h3">Multi-Campus Assignment &amp; Department Transfer</T>
        <T variant="caption" color="muted">Select an employee to assign multiple authorised campuses or transfer departments.</T>
        <View style={styles.chipWrap}>
          {(empsQ.data ?? []).slice(0, 12).map((e: any) => {
            const on = selEmpId === e.id;
            return (
              <Pressable
                key={e.id}
                onPress={() => {
                  setSelEmpId(e.id);
                  setAuthCampusIds(e.authorized_office_ids || (e.office_id ? [e.office_id] : []));
                  setTransferDept(e.department || "");
                }}
                style={[styles.chip, { backgroundColor: on ? colors.brandPrimary : colors.surfaceSecondary, borderColor: on ? colors.brandPrimary : colors.border }]}
              >
                <T variant="caption" color={on ? colors.onBrandPrimary : "onSurface"}>{e.name} ({e.employee_code})</T>
              </Pressable>
            );
          })}
        </View>

        {!!selEmpId && (
          <View style={{ gap: spacing.md }}>
            <T variant="label">Authorised Campuses (Multi-Select)</T>
            <View style={styles.chipWrap}>
              {(branchesQ.data ?? []).map((b: any) => {
                const on = authCampusIds.includes(b.id);
                return (
                  <Pressable
                    key={b.id}
                    onPress={() => toggleCampus(b.id)}
                    style={[styles.chip, { backgroundColor: on ? colors.attendancePanel : colors.surfaceSecondary, borderColor: on ? colors.brandPrimary : colors.border }]}
                  >
                    <T variant="caption" color="onSurface">{on ? "✓ " : ""}{b.name}</T>
                  </Pressable>
                );
              })}
            </View>
            <Button small title="Save Authorised Campuses" icon="business-outline" loading={assignCampusesMut.isPending} onPress={() => assignCampusesMut.mutate()} />

            <T variant="label">Department Transfer</T>
            <View style={styles.gridRow}>
              <View style={styles.gridCol}>
                <Field
                  label="New Department"
                  value={transferDept}
                  onChangeText={setTransferDept}
                  placeholder={(deptsQ.data ?? [])[0]?.name || "e.g. Electronics"}
                />
              </View>
              <View style={styles.gridCol}>
                <Field label="Transfer Reason" value={transferReason} onChangeText={setTransferReason} placeholder="Academic semester reassignment" />
              </View>
            </View>
            <Button small variant="secondary" title="Execute Transfer" icon="swap-horizontal-outline" disabled={!transferDept.trim()} loading={transferMut.isPending} onPress={() => transferMut.mutate()} />

            <T variant="label" style={{ marginTop: 6 }}>Employee Document Verification</T>
            <Field label="Verification Remarks (optional)" value={docRemarks} onChangeText={setDocRemarks} placeholder="Original ID sighted by HR" />
            {(empProfileQ.data?.documents ?? []).length === 0 ? (
              <T variant="caption" color="muted">No uploaded identity or qualification documents for this employee yet.</T>
            ) : (
              (empProfileQ.data?.documents ?? []).map((doc: any) => (
                <View key={doc.id} style={[styles.toggleRow, { borderBottomColor: colors.divider, flexWrap: "wrap" }]} testID="hr-doc-verify-row">
                  <View style={{ flex: 1, minWidth: 160 }}>
                    <T variant="bodyMedium">{doc.title || doc.doc_type || "Document"}</T>
                    <T variant="caption" color="muted">
                      Type: {doc.doc_type || "general"} · {doc.verified ? "Verified" : "Pending Verification"}
                    </T>
                  </View>
                  <StatusBadge status={doc.verified ? "Verified" : "Pending"} />
                  <Button
                    small
                    variant={doc.verified ? "secondary" : "primary"}
                    title={doc.verified ? "Revoke" : "Verify"}
                    loading={verifyDocMut.isPending}
                    onPress={() => verifyDocMut.mutate({ docId: doc.id, verified: !doc.verified })}
                  />
                </View>
              ))
            )}
          </View>
        )}
      </Card>
    </View>
  );
}

export function OrgPrivacyGovernancePanel() {
  const { colors } = useTheme();
  const qc = useQueryClient();
  const toast = useToast();

  const privQ = useQuery({ queryKey: ["org-privacy-pol"], queryFn: () => api<any>("/org-admin/privacy-policy") });
  const reqsQ = useQuery({ queryKey: ["org-privacy-reqs"], queryFn: () => api<any[]>("/org-admin/privacy/requests") });

  const [locDays, setLocDays] = useState("");
  const [photoDays, setPhotoDays] = useState("");

  const savePriv = useMutation({
    mutationFn: () =>
      api("/org-admin/privacy-policy", {
        method: "PUT",
        body: {
          location_retention_days: parseInt(locDays || String(privQ.data?.location_retention_days ?? 180), 10),
          photo_retention_days: parseInt(photoDays || String(privQ.data?.photo_retention_days ?? 90), 10),
        },
      }),
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ["org-privacy-pol"] });
      toast("Organisation privacy retention policy updated");
    },
    onError: (e: any) => toast(e.message ?? "Save failed", "error"),
  });

  const purgeMut = useMutation({
    mutationFn: () => api<any>("/org-admin/privacy/purge-expired-full", { method: "POST" }),
    onSuccess: (res) => toast(`Purged ${res.locations_purged} expired GPS records & ${res.photos_purged} photo refs`),
    onError: (e: any) => toast(e.message ?? "Purge failed", "error"),
  });

  const decideReq = useMutation({
    mutationFn: ({ id, status }: { id: string; status: string }) =>
      api(`/org-admin/privacy/requests/${id}/decide`, { method: "POST", body: { status, remarks: `Marked ${status} by HR` } }),
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ["org-privacy-reqs"] });
      toast("Privacy request updated");
    },
    onError: (e: any) => toast(e.message ?? "Decision failed", "error"),
  });

  return (
    <View style={{ gap: spacing.md }} testID="org-privacy-governance-panel">
      <Card style={{ gap: spacing.md }}>
        <View style={styles.rowBetween}>
          <T variant="h3">Organisation Privacy &amp; Data Retention (DPDP)</T>
          <StatusBadge status="Face Recognition: Disabled" />
        </View>
        <T variant="caption" color="muted">
          Continuous GPS tracking is disabled. Location is captured only at check-in/check-out. Statutory payroll &amp; tax records are protected against accidental erasure.
        </T>
        <View style={styles.gridRow}>
          <View style={styles.gridCol}>
            <Field
              label="GPS Retention (Days)"
              value={locDays || String(privQ.data?.location_retention_days ?? 180)}
              onChangeText={setLocDays}
            />
          </View>
          <View style={styles.gridCol}>
            <Field
              label="Photo Retention (Days)"
              value={photoDays || String(privQ.data?.photo_retention_days ?? 90)}
              onChangeText={setPhotoDays}
            />
          </View>
        </View>
        <View style={styles.chipWrap}>
          <Button small title="Save Retention Policy" icon="shield-checkmark-outline" loading={savePriv.isPending} onPress={() => savePriv.mutate()} />
          <Button small variant="secondary" title="Purge Expired GPS & Photos" icon="trash-outline" loading={purgeMut.isPending} onPress={() => purgeMut.mutate()} />
        </View>
      </Card>

      <Card style={{ gap: spacing.sm }}>
        <T variant="h3">Employee Privacy &amp; Deletion Requests ({(reqsQ.data ?? []).length})</T>
        {(reqsQ.data ?? []).length === 0 ? (
          <T variant="caption" color="muted">No pending employee privacy or account deletion requests.</T>
        ) : (
          (reqsQ.data ?? []).map((r: any) => (
            <View key={r.id} style={[styles.toggleRow, { borderBottomColor: colors.divider, flexWrap: "wrap" }]}>
              <View style={{ flex: 1, minWidth: 200 }}>
                <T variant="bodyMedium">{r.user_name || r.user_id} · {r.request_type}</T>
                <T variant="caption" color="muted">{r.reason} · Status: {r.status}</T>
              </View>
              {r.status === "pending_hr_review" && (
                <View style={styles.chipWrap}>
                  <Button small variant="secondary" title="Retain (Statutory)" onPress={() => decideReq.mutate({ id: r.id, status: "retained_statutory" })} />
                  <Button small title="Approve Erasure" onPress={() => decideReq.mutate({ id: r.id, status: "approved_for_erasure" })} />
                </View>
              )}
            </View>
          ))
        )}
      </Card>
    </View>
  );
}

export function EmployeePrivacyCard() {
  const { colors } = useTheme();
  const qc = useQueryClient();
  const toast = useToast();
  const [delReason, setDelReason] = useState("");
  const [exportInfo, setExportInfo] = useState<string>("");

  const noticeQ = useQuery({ queryKey: ["emp-privacy-notice"], queryFn: () => api<any>("/privacy/notice") });

  const ackMut = useMutation({
    mutationFn: () => api("/privacy/acknowledge", { method: "POST", body: { acknowledged: true } }),
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ["emp-privacy-notice"] });
      toast("Privacy notice acknowledged");
    },
    onError: (e: any) => toast(e.message ?? "Failed to acknowledge", "error"),
  });

  const exportMut = useMutation({
    mutationFn: () => api<any>("/privacy/my-data-export"),
    onSuccess: (res) => {
      setExportInfo(`Exported ${res.attendance_records?.length ?? 0} attendance & ${res.leave_records?.length ?? 0} leave records at ${(res.exported_at || "").slice(0, 19)}`);
      toast("Personal data export generated");
    },
    onError: (e: any) => toast(e.message ?? "Export failed", "error"),
  });

  const delMut = useMutation({
    mutationFn: () => api("/privacy/deletion-request", { method: "POST", body: { request_type: "account_deletion", reason: delReason } }),
    onSuccess: () => {
      setDelReason("");
      toast("Account deletion request submitted to HR / Data Protection Officer");
    },
    onError: (e: any) => toast(e.message ?? "Request failed", "error"),
  });

  const n = noticeQ.data?.notice;
  return (
    <Card style={{ gap: spacing.md, borderWidth: 1, borderColor: colors.border }} testID="employee-privacy-card">
      <View style={styles.rowBetween}>
        <View style={{ flexDirection: "row", alignItems: "center", gap: spacing.sm }}>
          <Ionicons name="lock-closed-outline" size={20} color={colors.brandPrimary} />
          <T variant="h3">Privacy &amp; Data Rights (DPDP)</T>
        </View>
        <StatusBadge status={noticeQ.data?.acknowledged ? "Acknowledged" : "Review Required"} />
      </View>

      {n && (
        <View style={{ gap: 6 }}>
          <T variant="caption" color="muted">Notice Version: {n.version} ({n.status})</T>
          <T variant="caption" color="onSurface">{n.purpose}</T>
          <T variant="caption" color="muted">{n.location_disclosure}</T>
          <T variant="caption" color="muted">{n.statutory_retention_notice}</T>
          <T variant="caption" color="muted">Grievance Officer: {n.grievance_contact?.email}</T>
        </View>
      )}

      <View style={styles.chipWrap}>
        {!noticeQ.data?.acknowledged && (
          <Button small title="Acknowledge Notice" icon="checkmark-circle-outline" loading={ackMut.isPending} onPress={() => ackMut.mutate()} />
        )}
        <Button small variant="secondary" title="Export My Data" icon="download-outline" loading={exportMut.isPending} onPress={() => exportMut.mutate()} />
      </View>
      {!!exportInfo && <T variant="caption" color="brandPrimary">{exportInfo}</T>}

      <Field
        label="Request Account Deletion / Data Erasure"
        value={delReason}
        onChangeText={setDelReason}
        placeholder="State reason (legally required payroll/tax records remain protected)"
      />
      <Button
        small
        variant="danger"
        title="Submit Deletion Request"
        icon="trash-outline"
        disabled={delReason.trim().length < 5}
        loading={delMut.isPending}
        onPress={() => delMut.mutate()}
      />
    </Card>
  );
}

export function formatIST(iso?: string | null): string {
  return formatISTTimestamp(iso);
}

function formatBytes(bytes?: number | null): string {
  return formatByteSize(bytes);
}

function formatAgeHours(hours?: number | null): string {
  return formatAgeHoursLabel(hours);
}

function BackupHealthBadge({ status, severity }: { status?: string; severity?: string }) {
  const label = status || "Not configured";
  const sev = getMonitoringBadgeSeverity(label, severity);
  const palette: Record<string, { bg: string; fg: string; border: string }> = {
    green: { bg: "#ECFDF5", fg: "#047857", border: "#A7F3D0" },
    amber: { bg: "#FFFBEB", fg: "#B45309", border: "#FDE68A" },
    red: { bg: "#FEF2F2", fg: "#B91C1C", border: "#FECACA" },
    grey: { bg: "#F1F5F9", fg: "#475569", border: "#CBD5E1" },
  };
  const p = palette[sev] || palette.grey;
  return (
    <View
      style={{
        paddingHorizontal: 10,
        paddingVertical: 4,
        borderRadius: radius.pill,
        backgroundColor: p.bg,
        borderWidth: 1,
        borderColor: p.border,
      }}
    >
      <T variant="caption" style={{ color: p.fg, fontFamily: font.semibold }}>
        {label}
      </T>
    </View>
  );
}

function FailureNoticeBanner({
  title,
  lastSuccessIso,
  lastFailureIso,
  errorCode,
  testID,
}: {
  title: string;
  lastSuccessIso?: string | null;
  lastFailureIso?: string | null;
  errorCode?: string | null;
  testID?: string;
}) {
  const state = classifyFailureState(lastSuccessIso, lastFailureIso);
  if (state === "none") return null;
  const isActive = state === "active";
  return (
    <View
      style={{
        padding: spacing.sm,
        borderRadius: radius.md,
        backgroundColor: isActive ? "#FEF2F2" : "#F8FAFC",
        borderWidth: 1,
        borderColor: isActive ? "#FECACA" : "#CBD5E1",
        gap: 2,
      }}
      testID={testID}
    >
      <T
        variant="caption"
        style={{
          color: isActive ? "#B91C1C" : "#475569",
          fontFamily: font.semibold,
        }}
      >
        {isActive ? `Active Failure — ${title}` : `Historical Failure (Resolved) — ${title}`}:{" "}
        {formatIST(lastFailureIso)}
      </T>
      <T variant="caption" style={{ color: isActive ? "#991B1B" : "#64748B" }}>
        Error code: {errorCode ?? "UnknownError"}
        {!isActive ? " · Superseded by a newer successful run" : ""}
      </T>
    </View>
  );
}

export function SuperAdminSystemHealthPanel() {
  const { colors } = useTheme();
  const healthQ = useQuery({
    queryKey: ["sa-system-health"],
    queryFn: () => api<any>("/super-admin/system-health"),
    refetchInterval: 30000,
  });
  const d = healthQ.data;
  const bk = d?.backup;
  const stBk = d?.private_storage_backup;
  const jrBk = d?.incremental_journal;
  const sched = d?.missed_checkout_scheduler;
  const alertSub = d?.alert_submission;
  const freshnessLabel = formatMonitoringFreshness(d?.monitoring_freshness);
  const lastCheckIso = d?.monitoring_checked_at ?? d?.checked_at;
  const sentryLabel = d?.external_monitoring?.sentry ?? "Not configured";
  const uptimeLabel = d?.external_monitoring?.uptime_monitor ?? "Not configured";
  const schedStatus = healthQ.isLoading
    ? "Loading"
    : healthQ.isError
      ? "Monitoring unavailable"
      : sched?.status ?? d?.background_jobs?.missed_checkout_scheduler?.status ?? "Not configured";

  return (
    <View style={{ gap: spacing.md }} testID="sa-system-health-panel">
      <Card style={{ gap: spacing.md, backgroundColor: colors.attendancePanel }}>
        <View style={styles.rowBetween}>
          <T variant="h3">Live System Health &amp; Telemetry</T>
          <StatusBadge status={d?.backend_health === "ok" ? "Healthy" : d ? "Degraded" : "Loading"} />
        </View>
        <View style={styles.gridRow}>
          {[
            { lbl: "Database", val: d ? `${d.database_connectivity} (${d.database_ping_ms ?? "—"} ms)` : "—" },
            { lbl: "API Avg / P95", val: d?.api_response_time_avg_ms != null ? `${d.api_response_time_avg_ms} / ${d.api_response_time_p95_ms} ms` : "Collecting..." },
            { lbl: "Active Orgs", val: String(d?.active_organisations ?? "—") },
            { lbl: "Registered Staff", val: String(d?.registered_employees ?? "—") },
            { lbl: "Attendance OK / Fail", val: d ? `${d.attendance_metrics?.success_count ?? 0} / ${d.attendance_metrics?.failure_count ?? 0}` : "—" },
            { lbl: "HTTP 500 Errors", val: String(d?.http_500_count ?? 0) },
          ].map((m) => (
            <View key={m.lbl} style={[styles.kpiBox, { backgroundColor: colors.surfaceSecondary, borderColor: colors.border }]}>
              <T variant="caption" color="muted">{m.lbl}</T>
              <T variant="bodyMedium" style={{ fontFamily: font.semibold }}>{m.val}</T>
            </View>
          ))}
        </View>
      </Card>

      <Card style={{ gap: spacing.md }} testID="sa-external-monitoring-card">
        <View style={styles.rowBetween}>
          <T variant="h3">External Monitoring, Alerts &amp; Scheduler</T>
          <BackupHealthBadge
            status={healthQ.isLoading ? "Loading" : healthQ.isError ? "Monitoring unavailable" : freshnessLabel}
          />
        </View>

        <View style={styles.gridRow}>
          {[
            { lbl: "Backend Sentry", val: sentryLabel, badge: true },
            { lbl: "Uptime Monitor", val: uptimeLabel, badge: true },
            { lbl: "Monitoring Freshness", val: freshnessLabel, badge: false },
            { lbl: "Last Monitoring Check", val: formatIST(lastCheckIso), badge: false },
            {
              lbl: "Alert Submission",
              val: alertSub?.last_submission_status ?? "Not configured",
              badge: true,
            },
            {
              lbl: "Last Alert Submitted",
              val: alertSub?.last_successful_submission ? formatIST(alertSub.last_successful_submission) : "—",
              badge: false,
            },
          ].map((m) => (
            <View key={m.lbl} style={[styles.kpiBox, { backgroundColor: colors.surfaceSecondary, borderColor: colors.border }]}>
              <T variant="caption" color="muted">{m.lbl}</T>
              {m.badge ? (
                <View style={{ alignSelf: "flex-start" }}>
                  <BackupHealthBadge status={m.val} />
                </View>
              ) : (
                <T variant="caption" style={{ fontFamily: font.semibold, color: colors.onSurface }}>{m.val}</T>
              )}
            </View>
          ))}
        </View>

        <T variant="caption" color="muted" testID="sa-alert-submission-note">
          Alert Status: {formatAlertSubmissionNote(alertSub)} · Runtime Email Failures: {d?.email_failures ?? 0}
        </T>

        <View
          style={{ gap: spacing.xs, borderTopWidth: 1, borderTopColor: colors.divider, paddingTop: spacing.sm }}
          testID="sa-missed-checkout-scheduler-section"
        >
          <View style={styles.rowBetween}>
            <T variant="caption" style={{ fontFamily: font.semibold }}>Missed Checkout Scheduler</T>
            <BackupHealthBadge
              status={schedStatus}
              severity={healthQ.isLoading || healthQ.isError ? "grey" : sched?.severity}
            />
          </View>

          <FailureNoticeBanner
            title="Missed Checkout Scheduler"
            lastSuccessIso={sched?.last_successful_execution}
            lastFailureIso={sched?.last_failed_execution}
            errorCode={sched?.error_code}
            testID="sa-scheduler-failure-banner"
          />

          <View style={styles.gridRow}>
            {[
              { lbl: "Last Successful Run", val: sched?.last_successful_execution ? formatIST(sched.last_successful_execution) : "Not run yet" },
              { lbl: "Last Attempted Run", val: sched?.last_attempted_execution ? formatIST(sched.last_attempted_execution) : "Not run yet" },
              { lbl: "Execution Duration", val: sched?.duration_ms != null ? `${sched.duration_ms} ms` : "—" },
              {
                lbl: "Records / Failures",
                val:
                  sched?.records_processed != null || sched?.failures_count != null
                    ? `${sched?.records_processed ?? 0} processed · ${sched?.failures_count ?? 0} failed`
                    : "—",
              },
              {
                lbl: "Next Expected Run",
                val: sched?.next_expected_execution ? formatIST(sched.next_expected_execution) : "Not scheduled",
              },
              {
                lbl: "Last Scheduler Update",
                val: sched?.last_monitoring_update ? formatIST(sched.last_monitoring_update) : "—",
              },
            ].map((m) => (
              <View key={m.lbl} style={[styles.kpiBox, { backgroundColor: colors.surfaceSecondary, borderColor: colors.border }]}>
                <T variant="caption" color="muted">{m.lbl}</T>
                <T variant="caption" style={{ fontFamily: font.semibold, color: colors.onSurface }}>{m.val}</T>
              </View>
            ))}
          </View>
        </View>
      </Card>

      <Card style={{ gap: spacing.md }} testID="sa-backup-monitoring-card">
        <View style={styles.rowBetween}>
          <T variant="h3">Backup, Storage &amp; Recovery Status</T>
          <BackupHealthBadge
            status={healthQ.isLoading ? "Loading" : healthQ.isError ? "Monitoring unavailable" : bk?.status}
            severity={healthQ.isLoading || healthQ.isError ? "grey" : bk?.severity}
          />
        </View>

        <FailureNoticeBanner
          title="Daily Database Backup"
          lastSuccessIso={bk?.last_successful_backup}
          lastFailureIso={bk?.last_failed_backup?.at}
          errorCode={bk?.last_failed_backup?.error_code}
          testID="sa-backup-failure-banner"
        />

        <View style={styles.gridRow}>
          {[
            { lbl: "Last Successful Backup", val: formatIST(bk?.last_successful_backup) },
            {
              lbl: "Last Attempted Backup",
              val: bk?.last_attempt?.at
                ? `${formatIST(bk.last_attempt.at)} (${bk.last_attempt.status})`
                : "Not configured",
            },
            { lbl: "Backup Age", val: formatAgeHours(bk?.backup_age_hours) },
            { lbl: "Backup Size", val: formatBytes(bk?.size_bytes) },
            {
              lbl: "Collections & Documents",
              val:
                bk?.collection_count != null || bk?.total_documents != null
                  ? `${bk?.collection_count ?? "—"} collections · ${bk?.total_documents ?? "—"} docs`
                  : "—",
            },
            {
              lbl: "R2 Verification",
              val:
                bk?.verified_in_r2 === true
                  ? "Verified in R2"
                  : bk?.uploaded_to_r2 === true
                    ? "Uploaded (unverified)"
                    : "Not configured",
            },
            {
              lbl: "Encryption Status",
              val:
                bk?.encrypted === true
                  ? "Fernet Encrypted"
                  : bk?.encrypted === false
                    ? "Unencrypted"
                    : "Not configured",
            },
            { lbl: "Next Scheduled Backup", val: formatIST(bk?.next_scheduled_backup) },
          ].map((m) => (
            <View key={m.lbl} style={[styles.kpiBox, { backgroundColor: colors.surfaceSecondary, borderColor: colors.border }]}>
              <T variant="caption" color="muted">{m.lbl}</T>
              <T variant="caption" style={{ fontFamily: font.semibold, color: colors.onSurface }}>{m.val}</T>
            </View>
          ))}
        </View>

        <View style={{ gap: spacing.xs, borderTopWidth: 1, borderTopColor: colors.divider, paddingTop: spacing.sm }}>
          <View style={styles.rowBetween}>
            <T variant="caption" style={{ fontFamily: font.semibold }}>Private Storage Backup</T>
            <BackupHealthBadge status={stBk?.status} severity={stBk?.severity} />
          </View>
          <T variant="caption" color="muted">
            Last success: {formatIST(stBk?.last_successful_backup)}
            {stBk?.file_count != null ? ` · ${stBk.file_count} files (${formatBytes(stBk.size_bytes)})` : ""}
          </T>

          <View style={[styles.rowBetween, { marginTop: spacing.sm }]} testID="sa-incremental-journal-section">
            <T variant="caption" style={{ fontFamily: font.semibold }}>Incremental Attendance Journal</T>
            <BackupHealthBadge
              status={healthQ.isLoading ? "Loading" : healthQ.isError ? "Monitoring unavailable" : jrBk?.status}
              severity={healthQ.isLoading || healthQ.isError ? "grey" : jrBk?.severity}
            />
          </View>

          <FailureNoticeBanner
            title="Incremental Attendance Journal"
            lastSuccessIso={jrBk?.last_successful_backup}
            lastFailureIso={jrBk?.last_failed_backup?.at}
            errorCode={jrBk?.last_failed_backup?.error_code}
            testID="sa-journal-failure-banner"
          />

          {!jrBk || jrBk.status === "Not configured" ? (
            <T variant="caption" color="muted">
              Not configured — hourly incremental attendance journal job is not enabled yet.
            </T>
          ) : (
            <View style={styles.gridRow}>
              {[
                { lbl: "Last Successful Export", val: formatIST(jrBk.last_successful_backup) },
                {
                  lbl: "Last Attempted Export",
                  val: jrBk.last_attempt?.at
                    ? `${formatIST(jrBk.last_attempt.at)} (${jrBk.last_attempt.status})`
                    : "—",
                },
                { lbl: "Journal Age", val: formatAgeHours(jrBk.backup_age_hours) },
                {
                  lbl: "Records Exported",
                  val: jrBk.total_documents != null ? `${jrBk.total_documents} records` : "—",
                },
                {
                  lbl: "Next Scheduled Export",
                  val: jrBk.next_scheduled_backup ? formatIST(jrBk.next_scheduled_backup) : "Not scheduled",
                },
                {
                  lbl: "Recovery Status",
                  val:
                    jrBk.verified_in_r2 === true && jrBk.encrypted === true
                      ? "R2 Verified · Fernet Encrypted"
                      : jrBk.uploaded_to_r2 === true
                        ? "Uploaded (unverified)"
                        : "Pending verification",
                },
              ].map((m) => (
                <View key={m.lbl} style={[styles.kpiBox, { backgroundColor: colors.surfaceSecondary, borderColor: colors.border }]}>
                  <T variant="caption" color="muted">{m.lbl}</T>
                  <T variant="caption" style={{ fontFamily: font.semibold, color: colors.onSurface }}>{m.val}</T>
                </View>
              ))}
            </View>
          )}
        </View>

        <View style={{ gap: 4, borderTopWidth: 1, borderTopColor: colors.divider, paddingTop: spacing.sm }}>
          <T variant="caption" color="muted">
            Database Storage: {d?.storage?.data_size_mb != null ? `${d.storage.data_size_mb} MB data / ${d.storage.storage_size_mb} MB allocated (${d.storage.collections} collections)` : "Not configured"}
          </T>
          <T variant="caption" color="muted">
            Sentry Error Tracking: {sentryLabel} · Uptime Monitor: {uptimeLabel}
          </T>
          <T variant="caption" color="muted">
            Missed Checkout Scheduler: {schedStatus} · Email Failures: {d?.email_failures ?? 0}
          </T>
        </View>
      </Card>

      <Card style={{ gap: spacing.sm }}>
        <T variant="h3">Recent System Errors (Privacy-Scrubbed)</T>
        {(d?.recent_errors ?? []).length === 0 ? (
          <T variant="caption" color="muted">No recent HTTP 500 system errors recorded.</T>
        ) : (
          (d?.recent_errors ?? []).slice(0, 10).map((e: any, idx: number) => (
            <View key={idx} style={[styles.toggleRow, { borderBottomColor: colors.divider }]}>
              <T variant="caption" color="onSurface">{e.status_code} · {e.path} · {e.message}</T>
              <T variant="caption" color="muted">{(e.at || "").slice(11, 19)}</T>
            </View>
          ))
        )}
      </Card>
    </View>
  );
}

const styles = StyleSheet.create({
  rowBetween: { flexDirection: "row", alignItems: "center", justifyContent: "space-between", gap: spacing.sm, flexWrap: "wrap" },
  chipWrap: { flexDirection: "row", flexWrap: "wrap", gap: spacing.xs },
  chip: { paddingHorizontal: 12, paddingVertical: 7, borderRadius: radius.pill, borderWidth: 1 },
  gridRow: { flexDirection: "row", flexWrap: "wrap", gap: spacing.sm },
  gridCol: { flex: 1, minWidth: 150 },
  toggleRow: { flexDirection: "row", alignItems: "center", justifyContent: "space-between", paddingVertical: spacing.xs, borderBottomWidth: 1, gap: spacing.sm },
  kpiBox: { flex: 1, minWidth: 215, maxWidth: "100%", padding: spacing.sm, borderRadius: radius.md, borderWidth: 1, gap: 4 },
});
