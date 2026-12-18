import { Ionicons } from "@react-native-vector-icons/ionicons";
import { useQuery } from "@tanstack/react-query";
import { Image } from "expo-image";
import { useState } from "react";
import {
  Linking,
  Pressable,
  RefreshControl,
  ScrollView,
  StyleSheet,
  View,
} from "react-native";
import { useSafeAreaInsets } from "react-native-safe-area-context";

import { API_BASE, api, authHeaders, buildAuthorizedUrl, fileUrl } from "@/src/api";
import { CancelRequestButton } from "@/src/components/CancelRequestButton";
import { ClaimSheet } from "@/src/components/ClaimSheet";
import {
  Doc,
  DocumentSheet,
  Payslip,
  PayslipSheet,
} from "@/src/components/DocSheets";
import {
  Button,
  Card,
  EmptyState,
  ErrorCard,
  Segmented,
  Skeleton,
  StatusBadge,
  T,
  TabHeader,
} from "@/src/components/ui";
import { fmtShort, inr } from "@/src/format";
import { usesNativeTabs } from "@/src/navigation";
import { font, radius, spacing, useTheme } from "@/src/theme";

import { useDashboard } from "@/src/hooks";

type Seg = "payslips" | "claims" | "documents";
const CAT_ICON: Record<string, any> = {
  Travel: "car-outline",
  Food: "restaurant-outline",
  Internet: "wifi-outline",
  Medical: "medkit-outline",
};
const STEPS = ["pending", "approved", "paid"];

export default function Pay() {
  const { colors } = useTheme();
  const insets = useSafeAreaInsets();
  const bottomChrome = usesNativeTabs ? insets.bottom : 0;
  const [seg, setSeg] = useState<Seg>("payslips");
  const [slip, setSlip] = useState<Payslip | null>(null);
  const [doc, setDoc] = useState<Doc | null>(null);
  const [claimOpen, setClaimOpen] = useState(false);
  const dash = useDashboard();
  const slips = useQuery({
    queryKey: ["payslips"],
    queryFn: () => api<Payslip[]>("/payslips"),
  });
  const claims = useQuery({
    queryKey: ["claims"],
    queryFn: () => api<any[]>("/claims"),
  });
  const docs = useQuery({
    queryKey: ["documents"],
    queryFn: () => api<Doc[]>("/documents"),
  });
  const active = seg === "payslips" ? slips : seg === "claims" ? claims : docs;

  return (
    <View
      style={{ flex: 1, backgroundColor: colors.surface }}
      testID="pay-screen"
    >
      <TabHeader
        title="Payslips"
        subtitle="Pay, claims & documents"
        approvals={dash.data?.approvals_pending}
      />
      <View style={[styles.segWrap, { maxWidth: 880, width: "100%", alignSelf: "center" }]}>
        <Segmented
          testID="pay-segment"
          value={seg}
          onChange={setSeg}
          options={[
            { key: "payslips", label: "Payslips" },
            { key: "claims", label: "Claims" },
            { key: "documents", label: "Documents" },
          ]}
        />
      </View>
      <ScrollView
        contentContainerStyle={{
          paddingHorizontal: spacing.lg,
          paddingTop: spacing.sm,
          gap: spacing.sm,
          paddingBottom: bottomChrome + (seg === "claims" ? 96 : spacing.xl),
          maxWidth: 880,
          width: "100%",
          alignSelf: "center",
        }}
        refreshControl={
          <RefreshControl
            refreshing={active.isRefetching}
            onRefresh={() => {
              active.refetch();
            }}
            tintColor={colors.brandSecondary}
          />
        }
      >
        {active.isLoading ? (
          [0, 1, 2, 3].map((i) => <Skeleton key={i} h={72} r={radius.md} />)
        ) : active.isError ? (
          <ErrorCard
            message="Error fetching data"
            onRetry={active.refetch}
            testID="pay-error"
          />
        ) : seg === "payslips" ? (
          <>
            {slips.data?.length ? (
              <>
                {/* Aqua Mint Net Pay / Earnings / Deductions Hero Card matching 02-Attendance-Leave-Payslips.png */}
                <Card
                  style={{ backgroundColor: colors.attendancePanel, gap: spacing.sm, borderColor: colors.border }}
                  testID="payslips-summary"
                >
                  <View style={{ flexDirection: "row", alignItems: "center", justifyContent: "space-between" }}>
                    <T variant="bodyMedium" color="onSurface">
                      Net pay
                    </T>
                    <T variant="caption" color="muted" style={{ fontFamily: font.semibold }}>
                      {slips.data[0].month_label}
                    </T>
                  </View>
                  <T variant="display" style={{ color: colors.brandPrimary, fontSize: 34, letterSpacing: -0.8 }}>
                    {inr(slips.data[0].net_pay)}
                  </T>
                  <View style={{ height: 1, backgroundColor: colors.border, marginVertical: 2 }} />
                  <View style={{ flexDirection: "row", alignItems: "center" }}>
                    <View style={{ flex: 1 }}>
                      <T variant="caption" color="muted">Earnings</T>
                      <T variant="h3" color="onSurface">{inr(slips.data[0].gross)}</T>
                    </View>
                    <View style={{ width: 1, height: 32, backgroundColor: colors.border, marginHorizontal: spacing.md }} />
                    <View style={{ flex: 1 }}>
                      <T variant="caption" color="muted">Deductions</T>
                      <T variant="h3" color="onSurface">{inr(slips.data[0].total_deductions)}</T>
                    </View>
                  </View>
                </Card>

                <Button
                  title="Download PDF"
                  icon="download-outline"
                  testID={`payslip-pdf-primary-${slips.data[0].month}`}
                  onPress={async () => {
                    const url = await buildAuthorizedUrl(`${API_BASE}/payroll/payslips/${slips.data[0].id}/pdf`, "hr_report");
                    if (url) Linking.openURL(url);
                  }}
                />

                <T variant="h3" style={{ marginTop: spacing.sm }}>
                  Previous payslips
                </T>
                {slips.data.map((p) => (
                  <Card
                    key={p.id}
                    onPress={() => setSlip(p)}
                    style={styles.rowCard}
                    testID={`payslip-${p.month}`}
                  >
                    <View
                      style={[
                        styles.icon,
                        { backgroundColor: colors.attendancePanel },
                      ]}
                    >
                      <Ionicons
                        name="calendar-outline"
                        size={20}
                        color={colors.onSurface}
                      />
                    </View>
                    <View style={{ flex: 1 }}>
                      <T variant="bodyMedium">{p.month_label}</T>
                      <T variant="caption">Net {inr(p.net_pay)} · Gross {inr(p.gross)}</T>
                    </View>
                    <Pressable
                      hitSlop={8}
                      testID={`payslip-pdf-${p.month}`}
                      onPress={async (e) => {
                        e.stopPropagation?.();
                        const url = await buildAuthorizedUrl(`${API_BASE}/payroll/payslips/${p.id}/pdf`, "hr_report");
                        if (url) Linking.openURL(url);
                      }}
                      style={{ padding: 6 }}
                    >
                      <Ionicons name="download-outline" size={20} color={colors.brandPrimary} />
                    </Pressable>
                  </Card>
                ))}
              </>
            ) : (
              <EmptyState
                icon="wallet-outline"
                title="No payslips available"
                subtitle="Payslips appear here once HR publishes them."
                testID="payslips-empty"
              />
            )}
          </>
        ) : seg === "claims" ? (
          claims.data?.length ? (
            claims.data.map((c) => (
              <Card
                key={c.id}
                style={{ gap: spacing.md }}
                testID={`claim-${c.id}`}
              >
                <View style={styles.rowInner}>
                  {c.receipt_path ? (
                    <Image
                      source={{
                        uri: fileUrl(c.receipt_path),
                        headers: authHeaders(),
                      }}
                      style={styles.thumb}
                      contentFit="cover"
                      testID={`claim-receipt-${c.id}`}
                    />
                  ) : (
                    <View
                      style={[
                        styles.icon,
                        { backgroundColor: colors.surfaceTertiary },
                      ]}
                    >
                      <Ionicons
                        name={CAT_ICON[c.category]}
                        size={20}
                        color={colors.onSurfaceTertiary}
                      />
                    </View>
                  )}
                  <View style={{ flex: 1 }}>
                    <T variant="bodyMedium" numberOfLines={1}>
                      {c.description || c.category}
                    </T>
                    <T variant="caption">
                      {c.category} · {fmtShort(c.date)}
                    </T>
                  </View>
                  <View style={{ alignItems: "flex-end", gap: 4 }}>
                    <T variant="mono">{inr(c.amount)}</T>
                    <StatusBadge
                      status={c.status}
                      testID={`claim-status-${c.id}`}
                    />
                  </View>
                </View>
                <Tracker status={c.status} />
                {!!c.comment && <T variant="caption">“{c.comment}”</T>}
                {c.status === "pending" && (
                  <CancelRequestButton kind="claim" id={c.id} />
                )}
              </Card>
            ))
          ) : (
            <EmptyState
              icon="receipt-outline"
              title="No claims yet"
              subtitle="Submit travel, food, internet or medical expenses."
              testID="claims-empty"
            />
          )
        ) : (
          docs.data?.map((d) => (
            <Card
              key={d.id}
              onPress={() => setDoc(d)}
              style={styles.rowCard}
              testID={`document-${d.id}`}
            >
              <View
                style={[
                  styles.icon,
                  {
                    backgroundColor:
                      d.category === "Tax"
                        ? colors.infoSoft
                        : colors.surfaceTertiary,
                  },
                ]}
              >
                <Ionicons
                  name={
                    d.category === "Tax" ? "receipt-outline" : "book-outline"
                  }
                  size={20}
                  color={
                    d.category === "Tax"
                      ? colors.info
                      : colors.onSurfaceTertiary
                  }
                />
              </View>
              <View style={{ flex: 1 }}>
                <T variant="bodyMedium">{d.title}</T>
                <T variant="caption">
                  {d.category === "Tax" ? "Tax document" : "HR policy"}
                </T>
              </View>
              <Ionicons name="chevron-forward" size={18} color={colors.muted} />
            </Card>
          ))
        )}
      </ScrollView>
      {seg === "claims" && (
        <Pressable
          testID="new-claim-button"
          onPress={() => setClaimOpen(true)}
          style={({ pressed }) => [
            styles.fab,
            {
              bottom: bottomChrome + spacing.lg,
              backgroundColor: colors.brandPrimary,
              transform: [{ scale: pressed ? 0.96 : 1 }],
            },
          ]}
        >
          <Ionicons name="add" size={22} color={colors.onBrandPrimary} />
          <T
            variant="bodyMedium"
            color="onBrandPrimary"
            style={{ fontFamily: font.semibold }}
          >
            New claim
          </T>
        </Pressable>
      )}
      <PayslipSheet slip={slip} onClose={() => setSlip(null)} />
      <DocumentSheet doc={doc} onClose={() => setDoc(null)} />
      <ClaimSheet visible={claimOpen} onClose={() => setClaimOpen(false)} />
    </View>
  );
}

function Tracker({ status }: { status: string }) {
  const { colors } = useTheme();
  if (status === "rejected" || status === "cancelled")
    return (
      <View style={styles.tracker}>
        <Ionicons
          name="close-circle"
          size={16}
          color={status === "rejected" ? colors.error : colors.muted}
        />
        <T variant="caption" color={status === "rejected" ? "error" : "muted"}>
          {status === "rejected" ? "Rejected by manager" : "Cancelled by you"}
        </T>
      </View>
    );
  const idx = STEPS.indexOf(status);
  return (
    <View style={styles.tracker}>
      {STEPS.map((s, i) => (
        <View key={s} style={styles.step}>
          <View
            style={[
              styles.stepDot,
              {
                backgroundColor:
                  i <= idx ? colors.brandSecondary : colors.surfaceTertiary,
              },
            ]}
          >
            {i <= idx && (
              <Ionicons
                name="checkmark"
                size={10}
                color={colors.onBrandSecondary}
              />
            )}
          </View>
          <T variant="caption" color={i <= idx ? "onSurface" : "muted"}>
            {s[0].toUpperCase() + s.slice(1)}
          </T>
          {i < STEPS.length - 1 && (
            <View
              style={[
                styles.stepLine,
                {
                  backgroundColor:
                    i < idx ? colors.brandSecondary : colors.surfaceTertiary,
                },
              ]}
            />
          )}
        </View>
      ))}
    </View>
  );
}

const styles = StyleSheet.create({
  segWrap: { paddingHorizontal: spacing.lg, paddingVertical: spacing.sm },
  hero: { gap: 4, marginBottom: spacing.sm },
  rowCard: {
    flexDirection: "row",
    alignItems: "center",
    gap: spacing.md,
    paddingVertical: spacing.md,
  },
  rowInner: { flexDirection: "row", alignItems: "center", gap: spacing.md },
  icon: {
    width: 40,
    height: 40,
    borderRadius: radius.md - 2,
    alignItems: "center",
    justifyContent: "center",
  },
  thumb: { width: 40, height: 40, borderRadius: radius.md - 2 },
  tracker: { flexDirection: "row", alignItems: "center", gap: 6 },
  step: { flexDirection: "row", alignItems: "center", gap: 6, flex: 1 },
  stepDot: {
    width: 16,
    height: 16,
    borderRadius: 8,
    alignItems: "center",
    justifyContent: "center",
  },
  stepLine: { flex: 1, height: 2, borderRadius: 1 },
  fab: {
    position: "absolute",
    right: spacing.lg,
    height: 52,
    paddingHorizontal: spacing.xl,
    borderRadius: radius.pill,
    flexDirection: "row",
    alignItems: "center",
    gap: spacing.sm,
    shadowColor: "#000",
    shadowOpacity: 0.2,
    shadowRadius: 12,
    shadowOffset: { width: 0, height: 4 },
    elevation: 5,
  },
});
