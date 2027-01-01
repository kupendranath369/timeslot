import { File, Paths } from "expo-file-system";
import * as MailComposer from "expo-mail-composer";
import * as Sharing from "expo-sharing";
import { Platform } from "react-native";

import { API_BASE, authHeaders } from "@/src/api";

export function buildSafePayslipFilename(employeeCode?: string | null, month?: string | null): string {
  const safeCode = String(employeeCode || "EMP")
    .replace(/[^A-Za-z0-9_-]+/g, "_")
    .replace(/^_+|_+$/g, "") || "EMP";
  const safeMonth = String(month || "payslip")
    .replace(/[^0-9-]+/g, "")
    .replace(/^-+|-+$/g, "") || "payslip";
  return `Payslip_${safeCode}_${safeMonth}.pdf`;
}

export function parseFilenameFromContentDisposition(header: string | null | undefined, fallback: string): string {
  if (!header) return fallback;
  const match = /filename\*?=(?:UTF-8''|"?)([^";\r\n]+)/i.exec(header);
  if (!match?.[1]) return fallback;
  const raw = decodeURIComponent(match[1].replace(/^["']|["']$/g, "").trim());
  const base = raw.split(/[\\/]/).pop() || fallback;
  const cleaned = base.replace(/[^A-Za-z0-9._-]+/g, "_");
  return cleaned.toLowerCase().endsWith(".pdf") ? cleaned : `${cleaned}.pdf`;
}

export function isPdfContentType(contentType: string | null | undefined): boolean {
  return String(contentType || "").toLowerCase().includes("application/pdf");
}

const _inflightDownloads = new Set<string>();

export function isPayslipDownloadInFlight(slipId: string): boolean {
  return _inflightDownloads.has(slipId);
}

export type PayslipDownloadAction = "download" | "share" | "email";

export async function downloadAuthenticatedPayslipPdf(params: {
  slipId: string;
  employeeCode?: string | null;
  month?: string | null;
  monthLabel?: string | null;
  action?: PayslipDownloadAction;
}): Promise<{ filename: string; skippedDuplicate?: boolean }> {
  const { slipId, employeeCode, month, monthLabel, action = "download" } = params;
  const fallbackName = buildSafePayslipFilename(employeeCode, month);

  if (!slipId) {
    throw new Error("Payslip identifier is missing.");
  }
  if (_inflightDownloads.has(slipId)) {
    return { filename: fallbackName, skippedDuplicate: true };
  }

  _inflightDownloads.add(slipId);
  try {
    const headers: Record<string, string> = {
      ...authHeaders(),
      Accept: "application/pdf",
    };
    const endpoint = `${API_BASE}/payroll/payslips/${encodeURIComponent(slipId)}/pdf`;

    const res = await fetch(endpoint, {
      method: "GET",
      headers,
    });

    if (!res.ok) {
      let detail = "";
      try {
        const errJson = await res.json();
        detail = String(errJson?.detail || "");
      } catch {
        // Ignore non-JSON error body
      }
      if (res.status === 401) throw new Error("Session expired. Please sign in again.");
      if (res.status === 403) throw new Error(detail || "You are not authorised to download this payslip.");
      if (res.status === 404) throw new Error(detail || "Payslip not found.");
      if (res.status === 422) throw new Error(detail || "Payslip financial data is incomplete; PDF cannot be generated.");
      throw new Error(detail || "Unable to generate payslip PDF. Please try again.");
    }

    const contentType = res.headers.get("content-type");
    if (!isPdfContentType(contentType)) {
      throw new Error("Server returned an unexpected file format instead of PDF.");
    }

    const filename = parseFilenameFromContentDisposition(res.headers.get("content-disposition"), fallbackName);

    if (Platform.OS === "web") {
      const blob = await res.blob();
      const pdfBlob = blob.type === "application/pdf" ? blob : new Blob([blob], { type: "application/pdf" });
      const objUrl = URL.createObjectURL(pdfBlob);
      try {
        const anchor = document.createElement("a");
        anchor.href = objUrl;
        anchor.download = filename;
        anchor.rel = "noopener noreferrer";
        anchor.style.display = "none";
        document.body.appendChild(anchor);
        anchor.click();
        document.body.removeChild(anchor);
      } finally {
        setTimeout(() => {
          try {
            URL.revokeObjectURL(objUrl);
          } catch {
            // Ignore revoke failure
          }
        }, 5000);
      }
      return { filename };
    }

    // Native (Android / iOS): write binary bytes securely to app cache and open native share/mail
    const buf = await res.arrayBuffer();
    const bytes = new Uint8Array(buf);
    const dest = new File(Paths.cache, filename);
    if (dest.exists) dest.delete();
    dest.create();
    dest.write(bytes);

    const title = `Payslip for ${monthLabel || month || ""}`.trim();
    if (action === "email" && (await MailComposer.isAvailableAsync())) {
      await MailComposer.composeAsync({
        subject: `${title} – Clock-In`,
        body: `Hi,\n\nPlease find attached my ${title}.\n\nRegards`,
        attachments: [dest.uri],
      });
    } else if (await Sharing.isAvailableAsync()) {
      await Sharing.shareAsync(dest.uri, {
        mimeType: "application/pdf",
        dialogTitle: title,
        UTI: "com.adobe.pdf",
      });
    }
    return { filename };
  } finally {
    _inflightDownloads.delete(slipId);
  }
}
