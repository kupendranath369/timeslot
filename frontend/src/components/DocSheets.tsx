import { File, Paths } from "expo-file-system";
import * as MailComposer from "expo-mail-composer";
import * as Print from "expo-print";
import * as Sharing from "expo-sharing";
import { useEffect, useState } from "react";
import { Platform, StyleSheet, View } from "react-native";

import { Button, Sheet, T } from "@/src/components/ui";
import { useToast } from "@/src/toast";
import { radius, spacing, useTheme } from "@/src/theme";
import {
  downloadAuthenticatedPayslipPdf,
  type PayslipDownloadAction,
} from "@/src/utils/payslipDownload";
import {
  formatInrExact,
  formatPayslipMonthLabel,
  normalizeLineItems,
  resolvePayslipDisplay,
  type Payslip,
  type PayslipLineItem,
} from "@/src/utils/payslipFormatting";

export { formatInrExact, formatPayslipMonthLabel, normalizeLineItems, resolvePayslipDisplay, type Payslip, type PayslipLineItem };

export type Doc = { id: string; title: string; category: string; body: string };

function docHtml(d: Doc) {
  return `<html><body style="font-family:-apple-system,Helvetica,Arial,sans-serif;padding:32px;color:#1C1C1E"><h1 style="color:#1B4332;font-size:22px">${d.title}</h1>
  <div style="color:#8E8E93;font-size:12px">Clock-iN Technologies Pvt. Ltd. · ${d.category}</div><p style="white-space:pre-wrap;line-height:1.6;font-size:14px">${d.body}</p></body></html>`;
}

type PdfAction = "print" | "share" | "email";

// Render the HTML to a PDF with a readable file name (e.g. Payslip-November-2026.pdf).
async function namedPdf(html: string, fileName: string) {
  const { uri } = await Print.printToFileAsync({ html });
  try {
    const dest = new File(Paths.cache, fileName);
    if (dest.exists) dest.delete();
    new File(uri).copy(dest);
    return dest.uri;
  } catch {
    return uri;
  }
}

async function runPdf(action: PdfAction, html: string, fileName: string, title: string): Promise<"web-fallback" | void> {
  if (Platform.OS === "web") {
    await Print.printAsync({ html });
    return action === "print" ? undefined : "web-fallback";
  }
  if (action === "print") {
    await Print.printAsync({ html });
    return;
  }
  const uri = await namedPdf(html, fileName);
  if (action === "email" && (await MailComposer.isAvailableAsync())) {
    await MailComposer.composeAsync({
      subject: `${title} – Clock-iN`,
      body: `Hi,\n\nPlease find attached my ${title}.\n\nRegards`,
      attachments: [uri],
    });
    return;
  }
  if (await Sharing.isAvailableAsync()) await Sharing.shareAsync(uri, { mimeType: "application/pdf", dialogTitle: title, UTI: "com.adobe.pdf" });
  else await Print.printAsync({ uri });
}

function usePdf() {
  const toast = useToast();
  const [busy, setBusy] = useState<PdfAction | null>(null);
  return {
    busy,
    run: async (action: PdfAction, html: string, fileName: string, title: string) => {
      setBusy(action);
      try {
        const r = await runPdf(action, html, fileName, title);
        if (r === "web-fallback") toast("Sharing to WhatsApp or email works in the mobile app. Use Save as PDF here.", "info");
      } catch {
        toast("Couldn't create the PDF. Please try again.", "error");
      } finally {
        setBusy(null);
      }
    },
  };
}

function PdfActions({ html, fileName, title, testID }: { html: string; fileName: string; title: string; testID: string }) {
  const pdf = usePdf();
  return (
    <View style={{ gap: spacing.sm }}>
      <View style={{ flexDirection: "row", gap: spacing.sm }}>
        <Button
          testID={`${testID}-share-button`}
          variant="secondary"
          icon="logo-whatsapp"
          title="Share"
          loading={pdf.busy === "share"}
          disabled={!!pdf.busy}
          onPress={() => pdf.run("share", html, fileName, title)}
          style={{ flex: 1 }}
        />
        <Button
          testID={`${testID}-email-button`}
          variant="secondary"
          icon="mail-outline"
          title="Email"
          loading={pdf.busy === "email"}
          disabled={!!pdf.busy}
          onPress={() => pdf.run("email", html, fileName, title)}
          style={{ flex: 1 }}
        />
      </View>
      <Button
        testID={`${testID}-download-button`}
        title="Download / Print PDF"
        icon="download-outline"
        loading={pdf.busy === "print"}
        disabled={!!pdf.busy}
        onPress={() => pdf.run("print", html, fileName, title)}
      />
    </View>
  );
}

const safeName = (s?: string | null) => String(s || "Document").replace(/[^A-Za-z0-9]+/g, "-").replace(/^-|-$/g, "") || "Document";

const PAYSLIP_PRINT_STYLE_ID = "clockin-payslip-a4-print-style";
const PAYSLIP_PRINT_CSS = `
@page { size: A4 portrait; margin: 12mm; }
@media print {
  html, body {
    background: #FFFFFF !important;
    margin: 0 !important;
    padding: 0 !important;
    -webkit-print-color-adjust: exact !important;
    print-color-adjust: exact !important;
  }
  body * {
    visibility: hidden !important;
  }
  [data-testid="payslip-printable-root"],
  [data-testid="payslip-printable-root"] * {
    visibility: visible !important;
  }
  [data-testid="payslip-printable-root"] {
    position: fixed !important;
    top: 0 !important;
    left: 0 !important;
    width: 100% !important;
    max-width: 100% !important;
    background: #FFFFFF !important;
    color: #0F172A !important;
    padding: 16px !important;
    box-shadow: none !important;
    z-index: 999999 !important;
  }
  [data-testid="payslip-print-hide"],
  [data-testid="payslip-print-hide"] * {
    display: none !important;
    visibility: hidden !important;
  }
}
`;

export function PayslipSheet({ slip, onClose }: { slip: Payslip | null; onClose: () => void }) {
  const { colors } = useTheme();
  const toast = useToast();
  const [busyAction, setBusyAction] = useState<PayslipDownloadAction | null>(null);
  const d = slip ? resolvePayslipDisplay(slip) : null;

  // Scope A4 Ctrl+P print rules strictly while the detailed payslip sheet is open on web.
  useEffect(() => {
    if (Platform.OS !== "web" || !slip || typeof document === "undefined") return;
    let styleEl = document.getElementById(PAYSLIP_PRINT_STYLE_ID) as HTMLStyleElement | null;
    if (!styleEl) {
      styleEl = document.createElement("style");
      styleEl.id = PAYSLIP_PRINT_STYLE_ID;
      styleEl.textContent = PAYSLIP_PRINT_CSS;
      document.head.appendChild(styleEl);
    }
    return () => {
      const existing = document.getElementById(PAYSLIP_PRINT_STYLE_ID);
      if (existing && existing.parentNode) existing.parentNode.removeChild(existing);
    };
  }, [slip]);

  const handleBackendPdf = async (action: PayslipDownloadAction) => {
    if (!slip || !d || !d.financialDataComplete || busyAction) return;
    setBusyAction(action);
    try {
      const res = await downloadAuthenticatedPayslipPdf({
        slipId: slip.id,
        employeeCode: d.employeeCode,
        month: slip.month,
        monthLabel: d.monthLabel,
        action,
      });
      if (!res.skippedDuplicate && Platform.OS === "web") {
        toast(`Downloaded ${res.filename}`, "success");
      }
    } catch (err: any) {
      toast(err?.message || "Couldn't download the payslip PDF. Please try again.", "error");
    } finally {
      setBusyAction(null);
    }
  };

  return (
    <Sheet
      visible={!!slip}
      onClose={onClose}
      title={d ? `${d.monthLabel} · ${d.financialYear}` : "Payslip"}
      testID="payslip-sheet"
      footer={
        slip && d && (
          <View testID="payslip-print-hide">
            {d.financialDataComplete ? (
              <View style={{ gap: spacing.sm }}>
                {Platform.OS !== "web" && (
                  <View style={{ flexDirection: "row", gap: spacing.sm }}>
                    <Button
                      testID="payslip-share-button"
                      variant="secondary"
                      icon="logo-whatsapp"
                      title="Share"
                      loading={busyAction === "share"}
                      disabled={!!busyAction}
                      onPress={() => handleBackendPdf("share")}
                      style={{ flex: 1 }}
                    />
                    <Button
                      testID="payslip-email-button"
                      variant="secondary"
                      icon="mail-outline"
                      title="Email"
                      loading={busyAction === "email"}
                      disabled={!!busyAction}
                      onPress={() => handleBackendPdf("email")}
                      style={{ flex: 1 }}
                    />
                  </View>
                )}
                <Button
                  testID="payslip-download-button"
                  title="Download PDF"
                  icon="download-outline"
                  loading={busyAction === "download"}
                  disabled={!!busyAction}
                  onPress={() => handleBackendPdf("download")}
                />
              </View>
            ) : (
              <View
                testID="payslip-pdf-blocked-notice"
                style={{
                  padding: spacing.md,
                  borderRadius: radius.md,
                  backgroundColor: "#FEF3C7",
                  borderWidth: 1,
                  borderColor: "#F59E0B",
                }}
              >
                <T variant="caption" style={{ color: "#92400E", fontWeight: "600" }}>
                  PDF download is unavailable because required financial data is incomplete. Please contact HR.
                </T>
              </View>
            )}
          </View>
        )
      }
    >
      {slip && d && (
        <View testID="payslip-printable-root" style={{ gap: spacing.md }}>
          {!d.financialDataComplete && (
            <View
              testID="payslip-incomplete-warning"
              style={{
                padding: spacing.md,
                borderRadius: radius.md,
                backgroundColor: "#FEF3C7",
                borderWidth: 1,
                borderColor: "#F59E0B",
              }}
            >
              <T variant="caption" style={{ color: "#92400E", fontWeight: "600" }}>
                Financial data is incomplete for this payslip ({d.missingFinancialFields.join(", ")}). Values are marked Unavailable rather than ₹0.00.
              </T>
            </View>
          )}
          <View style={[styles.net, { backgroundColor: colors.brandPrimary }]}>
            <T variant="caption" color="onBrandPrimary" style={{ opacity: 0.9, fontWeight: "700" }}>
              {d.orgName} · Salary Slip ({d.monthLabel} · {d.financialYear})
            </T>
            <T variant="label" color="onBrandPrimary" style={{ opacity: 0.85, marginTop: 4 }}>
              Net pay
            </T>
            <T variant="display" color="onBrandPrimary" testID="payslip-net-pay">
              {formatInrExact(d.netPay)}
            </T>
            <T variant="caption" color="onBrandPrimary" style={{ opacity: 0.85 }}>
              {d.paidDays}/{d.totalDays} paid days · {d.bank}
            </T>
          </View>
          <Section title="Earnings" items={d.earnings} total={d.gross} totalLabel="Gross earnings" />
          <Section title="Deductions" items={d.deductions} total={d.totalDeductions} totalLabel="Total deductions" negative />
          <View style={{ gap: 4 }}>
            <T variant="caption">
              {d.employeeName} · {d.employeeCode} · {d.designation} ({d.department})
            </T>
            <T variant="caption">
              PAN {d.pan} · UAN {d.uan}
            </T>
          </View>
        </View>
      )}
    </Sheet>
  );
}

function Section({ title, items, total, totalLabel, negative }: { title: string; items: PayslipLineItem[]; total: number | null; totalLabel: string; negative?: boolean }) {
  const { colors } = useTheme();
  const safeItems = Array.isArray(items) ? items : [];
  return (
    <View style={[styles.section, { backgroundColor: colors.surfaceSecondary }]}>
      <T variant="label">{title}</T>
      {safeItems.length === 0 ? (
        <T variant="caption" color="muted">None</T>
      ) : (
        safeItems.map((i, idx) => (
          <View key={`${i.label}-${idx}`} style={styles.line}>
            <T variant="body" color="onSurfaceTertiary" style={{ flex: 1, paddingRight: 8 }}>
              {i.label}
            </T>
            <T variant="mono">{(negative ? "- " : "") + formatInrExact(i.amount)}</T>
          </View>
        ))
      )}
      <View style={[styles.line, styles.total, { borderTopColor: colors.divider }]}>
        <T variant="bodyMedium">{totalLabel}</T>
        <T variant="mono" color={negative ? "error" : "onSurface"}>
          {formatInrExact(total)}
        </T>
      </View>
    </View>
  );
}

export function DocumentSheet({ doc, onClose }: { doc: Doc | null; onClose: () => void }) {
  return (
    <Sheet
      visible={!!doc}
      onClose={onClose}
      title={doc?.title ?? "Document"}
      testID="document-sheet"
      footer={doc && <PdfActions testID="document" html={docHtml(doc)} fileName={`${safeName(doc.title)}.pdf`} title={doc.title} />}
    >
      <T variant="label">{doc?.category}</T>
      <T variant="body" style={{ lineHeight: 22 }}>
        {doc?.body}
      </T>
    </Sheet>
  );
}

const styles = StyleSheet.create({
  net: { padding: spacing.lg, borderRadius: radius.md, gap: 4 },
  section: { padding: spacing.lg, borderRadius: radius.md, gap: spacing.sm },
  line: { flexDirection: "row", justifyContent: "space-between", alignItems: "center" },
  total: { borderTopWidth: StyleSheet.hairlineWidth, paddingTop: spacing.sm, marginTop: 4 },
});
