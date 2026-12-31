import { Ionicons } from "@react-native-vector-icons/ionicons";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { ActivityIndicator, Pressable, StyleSheet, Switch, TextInput, View } from "react-native";

import { api } from "@/src/api";
import { Card, T } from "@/src/components/ui";
import { radius, spacing, useTheme } from "@/src/theme";
import { useToast } from "@/src/toast";

export type AttendancePolicyData = {
  geofence?: boolean;
  reject_mock_gps?: boolean;
  reject_low_gps_accuracy?: boolean;
  max_gps_accuracy_m?: number;
  block_punch_without_campus?: boolean;
  campus_configured?: boolean;
  campus_count?: number;
};

export function AttendancePoliciesCard({ policy }: { policy?: AttendancePolicyData | null }) {
  const { colors } = useTheme();
  const qc = useQueryClient();
  const toast = useToast();

  const [draft, setDraft] = useState<{
    geofence?: boolean;
    reject_mock_gps?: boolean;
    reject_low_gps_accuracy?: boolean;
    max_gps_accuracy_m?: string;
    block_punch_without_campus?: boolean;
  }>({});
  const [validationError, setValidationError] = useState<string | null>(null);

  const geofence = draft.geofence ?? policy?.geofence ?? true;
  const rejectMockGps = draft.reject_mock_gps ?? policy?.reject_mock_gps ?? true;
  const rejectLowAccuracy = draft.reject_low_gps_accuracy ?? policy?.reject_low_gps_accuracy ?? false;
  const maxAccuracyText = draft.max_gps_accuracy_m ?? String(policy?.max_gps_accuracy_m ?? 150);
  const blockWithoutCampus = draft.block_punch_without_campus ?? policy?.block_punch_without_campus ?? true;

  const setGeofence = (v: boolean) => setDraft((d) => ({ ...d, geofence: v }));
  const setRejectMockGps = (v: boolean) => setDraft((d) => ({ ...d, reject_mock_gps: v }));
  const setRejectLowAccuracy = (v: boolean) => setDraft((d) => ({ ...d, reject_low_gps_accuracy: v }));
  const setMaxAccuracyText = (v: string) => setDraft((d) => ({ ...d, max_gps_accuracy_m: v }));
  const setBlockWithoutCampus = (v: boolean) => setDraft((d) => ({ ...d, block_punch_without_campus: v }));

  const campusConfigured = Boolean(policy?.campus_configured);
  const campusCount = policy?.campus_count ?? 0;

  const saveMut = useMutation({
    mutationFn: (payload: Record<string, any>) =>
      api<any>("/org-admin/attendance-policy", { method: "PUT", body: payload }),
    onSuccess: (res: any) => {
      if (res?.attendance_policy) {
        qc.setQueryData(["org-att-policy"], res.attendance_policy);
      }
      setDraft({});
      setValidationError(null);
      qc.invalidateQueries({ queryKey: ["org-att-policy"] });
      qc.invalidateQueries({ queryKey: ["org-att-config"] });
      qc.invalidateQueries({ queryKey: ["org-policy-history"] });
      qc.invalidateQueries({ queryKey: ["org-att-policy-history"] });
      toast("Attendance policies saved");
    },
    onError: (e: any) => toast(e?.message ?? "Failed to save attendance policies", "error"),
  });

  const restoreMut = useMutation({
    mutationFn: () => api<any>("/org-admin/attendance-policy/restore-gps-defaults", { method: "POST" }),
    onSuccess: (res: any) => {
      if (res?.attendance_policy) {
        qc.setQueryData(["org-att-policy"], res.attendance_policy);
      }
      setDraft({});
      setValidationError(null);
      qc.invalidateQueries({ queryKey: ["org-att-policy"] });
      qc.invalidateQueries({ queryKey: ["org-att-config"] });
      qc.invalidateQueries({ queryKey: ["org-policy-history"] });
      qc.invalidateQueries({ queryKey: ["org-att-policy-history"] });
      toast("Attendance policies restored to defaults");
    },
    onError: (e: any) => toast(e?.message ?? "Failed to restore defaults", "error"),
  });

  const handleSave = () => {
    const parsed = Number(maxAccuracyText.trim());
    if (!Number.isInteger(parsed) || parsed < 20 || parsed > 1000) {
      setValidationError("Maximum GPS accuracy threshold must be a whole number between 20 and 1000 metres.");
      return;
    }
    setValidationError(null);
    saveMut.mutate({
      geofence,
      reject_mock_gps: rejectMockGps,
      reject_low_gps_accuracy: rejectLowAccuracy,
      max_gps_accuracy_m: parsed,
      block_punch_without_campus: blockWithoutCampus,
    });
  };

  const busy = saveMut.isPending || restoreMut.isPending;

  return (
    <Card style={{ gap: spacing.md }} testID="hr-attendance-policies-card">
      <View style={styles.headerRow}>
        <View style={{ flex: 1, gap: 2 }}>
          <T variant="h3">Attendance Policies</T>
          <T variant="caption" color="muted">
            Configure institutional GPS integrity, accuracy limits, and campus geofence enforcement.
          </T>
        </View>
      </View>

      {/* Current Campus Configuration Status */}
      <View
        testID="campus-config-status-banner"
        style={[
          styles.statusBanner,
          {
            backgroundColor: campusConfigured ? "#ECFDF5" : "#FFFBEB",
            borderColor: campusConfigured ? "#A7F3D0" : "#FDE68A",
          },
        ]}
      >
        <Ionicons
          name={campusConfigured ? "checkmark-circle" : "warning"}
          size={18}
          color={campusConfigured ? "#059669" : "#D97706"}
        />
        <View style={{ flex: 1 }}>
          <T variant="bodyMedium" color={campusConfigured ? "#065F46" : "#92400E"}>
            {campusConfigured
              ? `Campus Configured (${campusCount} active location${campusCount === 1 ? "" : "s"})`
              : "No Campus Coordinates Configured"}
          </T>
          <T variant="caption" color={campusConfigured ? "#047857" : "#B45309"}>
            {campusConfigured
              ? "Geofenced Punch In will validate against your active campus boundaries."
              : geofence && blockWithoutCampus
                ? "Warning: Employee Punch In is currently blocked until you add at least one campus location under Geofences."
                : "Add campus coordinates under Geofences to enforce location boundaries."}
          </T>
        </View>
      </View>

      {/* 1. Geofencing enable/disable */}
      <View style={[styles.row, { borderBottomColor: colors.divider }]}>
        <View style={styles.rowText}>
          <T variant="bodyMedium">Campus Geofencing</T>
          <T variant="caption" color="muted">
            Require employees to be inside an approved campus boundary when punching in.
          </T>
        </View>
        <Switch testID="policy-geofence-switch" value={geofence} onValueChange={setGeofence} disabled={busy} />
      </View>

      {/* 2. Reject mock GPS */}
      <View style={[styles.row, { borderBottomColor: colors.divider }]}>
        <View style={styles.rowText}>
          <T variant="bodyMedium">Reject Mock GPS</T>
          <T variant="caption" color="muted">
            Automatically block attendance and log an audit entry when mock or spoofed GPS signals are detected.
          </T>
        </View>
        <Switch testID="policy-mock-gps-switch" value={rejectMockGps} onValueChange={setRejectMockGps} disabled={busy} />
      </View>

      {/* 3. Reject low GPS accuracy */}
      <View style={[styles.row, { borderBottomColor: colors.divider }]}>
        <View style={styles.rowText}>
          <T variant="bodyMedium">Reject Low GPS Accuracy</T>
          <T variant="caption" color="muted">
            When off, weak GPS signals are allowed and flagged for HR review. Enable to strictly reject punches wider than the threshold.
          </T>
        </View>
        <Switch
          testID="policy-low-accuracy-switch"
          value={rejectLowAccuracy}
          onValueChange={setRejectLowAccuracy}
          disabled={busy}
        />
      </View>

      {/* 4. Max GPS accuracy threshold */}
      <View style={[styles.inputBlock, { borderBottomColor: colors.divider }]}>
        <T variant="bodyMedium">Maximum GPS Accuracy Threshold (metres)</T>
        <T variant="caption" color="muted">
          Punches with GPS accuracy wider than this limit are flagged (or rejected when strict mode is on). Valid range: 20–1000 m.
        </T>
        <TextInput
          testID="policy-max-accuracy-input"
          value={maxAccuracyText}
          onChangeText={(t) => {
            setMaxAccuracyText(t.replace(/[^0-9]/g, ""));
            setValidationError(null);
          }}
          keyboardType="number-pad"
          editable={!busy}
          placeholder="150"
          placeholderTextColor="#94A3B8"
          style={[
            styles.numInput,
            {
              backgroundColor: "#FFFFFF",
              borderColor: validationError ? "#DC2626" : "#E2E8F0",
              color: "#0F172A",
            },
          ]}
        />
        {validationError ? (
          <T variant="caption" color="#DC2626">
            {validationError}
          </T>
        ) : null}
      </View>

      {/* 5. Block Punch In without configured campus */}
      <View style={[styles.row, { borderBottomColor: colors.divider }]}>
        <View style={styles.rowText}>
          <T variant="bodyMedium">Block Punch In Without Configured Campus</T>
          <T variant="caption" color="muted">
            Block Punch In when geofencing is enabled but no valid campus coordinates exist. Legitimate Punch Out is never blocked.
          </T>
        </View>
        <Switch
          testID="policy-block-missing-campus-switch"
          value={blockWithoutCampus}
          onValueChange={setBlockWithoutCampus}
          disabled={busy}
        />
      </View>

      {/* Action Buttons */}
      <View style={styles.actionsRow}>
        <Pressable
          testID="policy-save-btn"
          disabled={busy}
          onPress={handleSave}
          style={[styles.primaryBtn, { backgroundColor: colors.brandPrimary, opacity: busy ? 0.7 : 1 }]}
        >
          {saveMut.isPending ? (
            <ActivityIndicator color="#FFFFFF" size="small" />
          ) : (
            <T variant="bodyMedium" color="#FFFFFF">
              Save Changes
            </T>
          )}
        </Pressable>
        <Pressable
          testID="policy-restore-btn"
          disabled={busy}
          onPress={() => restoreMut.mutate()}
          style={[styles.secondaryBtn, { borderColor: "#CBD5E1", backgroundColor: "#FFFFFF", opacity: busy ? 0.7 : 1 }]}
        >
          {restoreMut.isPending ? (
            <ActivityIndicator color={colors.brandPrimary} size="small" />
          ) : (
            <T variant="bodyMedium" color={colors.brandPrimary}>
              Restore Defaults
            </T>
          )}
        </Pressable>
      </View>
    </Card>
  );
}

const styles = StyleSheet.create({
  headerRow: { flexDirection: "row", alignItems: "center", gap: spacing.sm },
  statusBanner: {
    flexDirection: "row",
    alignItems: "flex-start",
    gap: 10,
    padding: 12,
    borderRadius: radius.md,
    borderWidth: 1,
  },
  row: {
    flexDirection: "row",
    alignItems: "center",
    justifyContent: "space-between",
    gap: spacing.md,
    paddingBottom: spacing.sm,
    borderBottomWidth: 1,
  },
  rowText: { flex: 1, gap: 2 },
  inputBlock: {
    gap: 6,
    paddingBottom: spacing.md,
    borderBottomWidth: 1,
  },
  numInput: {
    borderWidth: 1,
    borderRadius: 12,
    paddingHorizontal: 12,
    paddingVertical: 10,
    fontSize: 15,
    maxWidth: 180,
  },
  actionsRow: {
    flexDirection: "row",
    flexWrap: "wrap",
    gap: 10,
    paddingTop: 4,
  },
  primaryBtn: {
    paddingHorizontal: 18,
    paddingVertical: 11,
    borderRadius: 12,
    alignItems: "center",
    justifyContent: "center",
    minWidth: 136,
  },
  secondaryBtn: {
    paddingHorizontal: 16,
    paddingVertical: 11,
    borderRadius: 12,
    borderWidth: 1,
    alignItems: "center",
    justifyContent: "center",
    minWidth: 136,
  },
});
