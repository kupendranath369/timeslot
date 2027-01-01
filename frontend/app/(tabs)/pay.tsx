import { Ionicons } from "@react-native-vector-icons/ionicons";
import { useQuery } from "@tanstack/react-query";
import { Image } from "expo-image";
import { useLocalSearchParams } from "expo-router";
import { useMemo, useState } from "react";
import {
  ActivityIndicator,
  Platform,
  Pressable,
  RefreshControl,
  ScrollView,
  StyleSheet,
  Text,
  View,
} from "react-native";
import { useSafeAreaInsets } from "react-native-safe-area-context";

import { api, authHeaders, fileUrl } from "@/src/api";
import { useToast } from "@/src/toast";
import { downloadAuthenticatedPayslipPdf } from "@/src/utils/payslipDownload";
import { CancelRequestButton } from "@/src/components/CancelRequestButton";
import { ClaimSheet } from "@/src/components/ClaimSheet";
import {
  Doc,
  DocumentSheet,
  Payslip,
  PayslipSheet,
  formatInrExact,
  formatPayslipMonthLabel,
  resolvePayslipDisplay,
} from "@/src/components/DocSheets";
import {
  Card,
  ChipRow,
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
import { font, radius, serifFont, spacing, useTheme } from "@/src/theme";

import { useDashboard } from "@/src/hooks";

type Seg = "payslips" | "claims" | "documents";
const CAT_ICON: Record<string, any> = {
  Travel: "car-outline",
  Food: "restaurant-outline",
  Internet: "wifi-outline",
  Medical: "medkit-outline",
};
const STEPS = ["pending", "approved", "paid"];

function financialYearOf(ym?: string | null): string {
  if (!ym || !/^\d{4}-\d{2}/.test(ym)) return "Other";
  const y = Number(ym.slice(0, 4));
  const m = Number(ym.slice(5, 7));
  const startY = m >= 4 ? y : y - 1;
  return `FY ${startY}-${String((startY + 1) % 100).padStart(2, "0")}`;
}

export default function Pay() {
  const { colors } = useTheme();
  const insets = useSafeAreaInsets();
  const params = useLocalSearchParams<{ seg?: string }>();
  const bottomChrome = usesNativeTabs ? insets.bottom : 0;
  const [seg, setSeg] = useState<Seg>(() =>
    params.seg === "claims" || params.seg === "documents" ? params.seg : "payslips",
  );
  const [prevParamSeg, setPrevParamSeg] = useState(params.seg);
  if (params.seg !== prevParamSeg) {
    setPrevParamSeg(params.seg);
    if (params.seg === "claims" || params.seg === "documents" || params.seg === "payslips") {
      setSeg(params.seg);
    }
  }
  const [selectedFy, setSelectedFy] = useState<string>("all");
  const [slip, setSlip] = useState<Payslip | null>(null);
  const [doc, setDoc] = useState<Doc | null>(null);
  const [claimOpen, setClaimOpen] = useState(false);
  const [busyPdfId, setBusyPdfId] = useState<string | null>(null);
  const toast = useToast();

  const handleDownloadPayslip = async (target: Payslip) => {
    const disp = resolvePayslipDisplay(target);
    if (!disp.financialDataComplete || busyPdfId === target.id) return;
    setBusyPdfId(target.id);
    try {
      const res = await downloadAuthenticatedPayslipPdf({
        slipId: target.id,
        employeeCode: disp.employeeCode,
        month: target.month,
        monthLabel: disp.monthLabel,
        action: "download",
      });
      if (!res.skippedDuplicate && Platform.OS === "web") {
        toast(`Downloaded ${res.filename}`, "success");
      }
    } catch (err: any) {
      toast(err?.message || "Unable to download payslip PDF.", "error");
    } finally {
      setBusyPdfId((cur) => (cur === target.id ? null : cur));
    }
  };

  const dash = useDashboard();
  const slips = useQuery({
    queryKey: ["payslips"],
    queryFn: () => api<Payslip[]>("/payslips"),
    enabled: seg === "payslips",
  });
  const claims = useQuery({
    queryKey: ["claims"],
    queryFn: () => api<any[]>("/claims"),
    enabled: seg === "claims",
  });
  const docs = useQuery({
    queryKey: ["documents"],
    queryFn: () => api<Doc[]>("/documents"),
    enabled: seg === "documents",
  });
  const active = seg === "payslips" ? slips : seg === "claims" ? claims : docs;

  const fyOptions = useMemo(() => {
    const fys = Array.from(new Set((slips.data ?? []).map((p) => financialYearOf(p.month))));
    return [{ key: "all", label: "All FY" }, ...fys.map((fy) => ({ key: fy, label: fy }))];
  }, [slips.data]);

  const filteredSlips = useMemo(() => {
    const list = slips.data ?? [];
    if (selectedFy === "all") return list;
    return list.filter((p) => financialYearOf(p.month) === selectedFy);
  }, [slips.data, selectedFy]);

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
            {fyOptions.length > 1 && (
              <ChipRow
                testID="payslips-fy-selector"
                value={selectedFy}
                onChange={setSelectedFy}
                options={fyOptions}
              />
            )}
            {filteredSlips.length ? (() => {
              const latest = filteredSlips[0];
              const latestDisplay = resolvePayslipDisplay(latest);
              return (
              <>
                {/* Aqua Crystal Latest Payslip Summary Card */}
                <Card
                  style={{
                    backgroundColor: "#DDF8F5",
                    gap: spacing.sm,
                    borderColor: "#B8E4DC",
                    borderRadius: 18,
                  }}
                  testID="payslips-summary"
                >
                  <View style={{ flexDirection: "row", alignItems: "center", justifyContent: "space-between" }}>
                    <Text style={{ fontFamily: serifFont, fontSize: 16, fontWeight: "700", color: colors.onSurface }}>
                      Net Payable
                    </Text>
                    <Text style={{ fontFamily: serifFont, fontSize: 14, fontWeight: "700", color: "#0F766E" }}>
                      {latestDisplay.monthLabel}
                    </Text>
                  </View>
                  <Text
                    testID="payslips-summary-net"
                    style={{
                      fontFamily: serifFont,
                      fontSize: 34,
                      fontWeight: "700",
                      color: colors.brandPrimary,
                      fontVariant: ["tabular-nums"],
                    }}
                  >
                    {formatInrExact(latestDisplay.netPay)}
                  </Text>
                  {!latestDisplay.financialDataComplete && (
                    <Text
                      testID="payslips-summary-incomplete"
                      style={{ fontFamily: serifFont, fontSize: 13, fontWeight: "600", color: "#92400E" }}
                    >
                      Financial data incomplete — please contact HR.
                    </Text>
                  )}
                  <View style={{ height: 1, backgroundColor: "#B8E4DC", marginVertical: 2 }} />
                  <View style={{ flexDirection: "row", alignItems: "center" }}>
                    <View style={{ flex: 1 }}>
                      <Text style={{ fontFamily: serifFont, fontSize: 13, color: colors.muted }}>Gross Salary</Text>
                      <Text
                        testID="payslips-summary-gross"
                        style={{ fontFamily: serifFont, fontSize: 18, fontWeight: "700", color: colors.onSurface }}
                      >
                        {formatInrExact(latestDisplay.gross)}
                      </Text>
                    </View>
                    <View style={{ width: 1, height: 34, backgroundColor: "#B8E4DC", marginHorizontal: spacing.md }} />
                    <View style={{ flex: 1 }}>
                      <Text style={{ fontFamily: serifFont, fontSize: 13, color: colors.muted }}>Deductions</Text>
                      <Text
                        testID="payslips-summary-deductions"
                        style={{ fontFamily: serifFont, fontSize: 18, fontWeight: "700", color: colors.onSurface }}
                      >
                        {formatInrExact(latestDisplay.totalDeductions)}
                      </Text>
                    </View>
                  </View>
                  <View style={{ flexDirection: "row", gap: spacing.sm, marginTop: 4 }}>
                    <Pressable
                      testID={`payslip-view-primary-${latest.month}`}
                      onPress={() => setSlip(latest)}
                      style={({ pressed }) => ({
                        flex: 1,
                        minHeight: 44,
                        borderRadius: 12,
                        backgroundColor: "#FFFFFF",
                        borderWidth: 1,
                        borderColor: "#99E2D8",
                        flexDirection: "row",
                        alignItems: "center",
                        justifyContent: "center",
                        gap: 6,
                        opacity: pressed ? 0.85 : 1,
                      })}
                    >
                      <Ionicons name="eye-outline" size={18} color="#0F172A" />
                      <Text style={{ fontFamily: serifFont, fontSize: 15, fontWeight: "700", color: "#0F172A" }}>
                        View Payslip
                      </Text>
                    </Pressable>
                    <Pressable
                      testID={`payslip-pdf-primary-${latest.month}`}
                      disabled={!latestDisplay.financialDataComplete || busyPdfId === latest.id}
                      onPress={() => handleDownloadPayslip(latest)}
                      style={({ pressed }) => ({
                        flex: 1,
                        minHeight: 44,
                        borderRadius: 12,
                        backgroundColor: latestDisplay.financialDataComplete ? "#2563EB" : "#94A3B8",
                        flexDirection: "row",
                        alignItems: "center",
                        justifyContent: "center",
                        gap: 6,
                        opacity: !latestDisplay.financialDataComplete || busyPdfId === latest.id ? 0.6 : pressed ? 0.88 : 1,
                      })}
                    >
                      {busyPdfId === latest.id ? (
                        <ActivityIndicator size="small" color="#FFFFFF" />
                      ) : (
                        <Ionicons name="download-outline" size={18} color="#FFFFFF" />
                      )}
                      <Text style={{ fontFamily: serifFont, fontSize: 15, fontWeight: "700", color: "#FFFFFF" }}>
                        {busyPdfId === latest.id ? "Downloading…" : "Download PDF"}
                      </Text>
                    </Pressable>
                  </View>
                </Card>

                <Text style={{ fontFamily: serifFont, fontSize: 20, fontWeight: "700", color: colors.onSurface, marginTop: spacing.xs }}>
                  Monthly Payslips
                </Text>
                {filteredSlips.map((p) => {
                  const rowD = resolvePayslipDisplay(p);
                  return (
                  <Card
                    key={p.id}
                    onPress={() => setSlip(p)}
                    style={[styles.rowCard, { borderRadius: 16, backgroundColor: "#FFFFFF" }]}
                    testID={`payslip-${p.month}`}
                  >
                    <View style={[styles.icon, { backgroundColor: "#DDF8F5" }]}>
                      <Ionicons name="document-text-outline" size={20} color="#0F766E" />
                    </View>
                    <View style={{ flex: 1, gap: 2 }}>
                      <Text style={{ fontFamily: serifFont, fontSize: 16, fontWeight: "700", color: colors.onSurface }}>
                        {formatPayslipMonthLabel(p)}
                      </Text>
                      <Text style={{ fontFamily: serifFont, fontSize: 13, color: colors.muted }}>
                        Net {formatInrExact(rowD.netPay)} · Gross {formatInrExact(rowD.gross)}
                      </Text>
                    </View>
                    <Pressable
                      hitSlop={8}
                      testID={`payslip-pdf-${p.month}`}
                      disabled={!rowD.financialDataComplete || busyPdfId === p.id}
                      onPress={(e) => {
                        e.stopPropagation?.();
                        handleDownloadPayslip(p);
                      }}
                      style={{
                        paddingHorizontal: 10,
                        paddingVertical: 8,
                        borderRadius: 10,
                        backgroundColor: rowD.financialDataComplete ? "#EFF6FF" : "#F1F5F9",
                        opacity: rowD.financialDataComplete && busyPdfId !== p.id ? 1 : 0.5,
                      }}
                    >
                      {busyPdfId === p.id ? (
                        <ActivityIndicator size="small" color={colors.brandPrimary} />
                      ) : (
                        <Ionicons name="download-outline" size={18} color={rowD.financialDataComplete ? colors.brandPrimary : colors.muted} />
                      )}
                    </Pressable>
                  </Card>
                  );
                })}
              </>
              );
            })() : (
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
