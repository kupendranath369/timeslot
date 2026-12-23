/**
 * Pure formatting & classification helpers for the Super Admin System Health dashboard
 * (Stage 5B.2B). Kept React-free so they can be verified cleanly by automated tests.
 */

export type FailurePresentation = "none" | "active" | "historical";

export function formatISTTimestamp(iso?: string | null): string {
  if (!iso) return "Not configured";
  try {
    const dt = new Date(iso);
    if (Number.isNaN(dt.getTime())) return String(iso);
    const formatted = new Intl.DateTimeFormat("en-IN", {
      timeZone: "Asia/Kolkata",
      day: "2-digit",
      month: "short",
      year: "numeric",
      hour: "2-digit",
      minute: "2-digit",
      hour12: true,
    })
      .format(dt)
      .replace(/\b(am|pm)\b/gi, (m) => m.toUpperCase());
    return `${formatted} IST`;
  } catch {
    return String(iso);
  }
}

export function formatByteSize(bytes?: number | null): string {
  if (bytes == null || Number.isNaN(bytes)) return "—";
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`;
  return `${(bytes / (1024 * 1024)).toFixed(2)} MB`;
}

export function formatAgeHoursLabel(hours?: number | null): string {
  if (hours == null || Number.isNaN(hours)) return "—";
  if (hours < 1) return `${Math.max(1, Math.round(hours * 60))} min ago`;
  return `${hours.toFixed(1)} hrs ago`;
}

/**
 * Clearly distinguish historical (resolved) failures from current active failures:
 * - "none": no failure timestamp recorded
 * - "historical": a successful run occurred at or after the latest failure
 * - "active": no successful run exists, or the latest failure is newer than the last success
 */
export function classifyFailureState(
  lastSuccessIso?: string | null,
  lastFailureIso?: string | null,
): FailurePresentation {
  if (!lastFailureIso) return "none";
  const failMs = Date.parse(lastFailureIso);
  if (Number.isNaN(failMs)) return "active";
  if (!lastSuccessIso) return "active";
  const okMs = Date.parse(lastSuccessIso);
  if (Number.isNaN(okMs)) return "active";
  return okMs >= failMs ? "historical" : "active";
}

export function formatMonitoringFreshness(freshness?: {
  status?: string | null;
  cache_age_seconds?: number | null;
} | null): string {
  if (!freshness || !freshness.status) return "Not configured";
  if (freshness.status === "fresh") return "Fresh";
  if (freshness.status === "cached") {
    const sec = Math.max(0, Math.round(Number(freshness.cache_age_seconds ?? 0)));
    return `Cached (${sec}s ago)`;
  }
  if (freshness.status === "stale") return "Stale";
  return "Unavailable";
}

export function getMonitoringBadgeSeverity(
  status?: string | null,
  explicitSeverity?: string | null,
): "green" | "amber" | "red" | "grey" {
  if (
    explicitSeverity === "green" ||
    explicitSeverity === "amber" ||
    explicitSeverity === "red" ||
    explicitSeverity === "grey"
  ) {
    return explicitSeverity;
  }
  const s = status || "Not configured";
  if (s === "Healthy" || s === "Configured" || s === "Submitted" || s === "Fresh") return "green";
  if (s === "Warning" || s === "Delayed" || s === "Pending first run" || s.startsWith("Cached")) return "amber";
  if (s === "Failed" || s === "Stale" || s === "Invalid DSN" || s === "Initialization failed") return "red";
  return "grey";
}

export function formatAlertSubmissionNote(alertSub?: {
  last_submission_status?: string | null;
  delivery_confirmed?: boolean | null;
} | null): string {
  const status = alertSub?.last_submission_status || "Not configured";
  if (status === "Submitted") {
    return alertSub?.delivery_confirmed === true
      ? "Delivery confirmed"
      : "Submitted to provider (inbox delivery not confirmed)";
  }
  if (status === "Failed") return "Last alert submission failed";
  if (status === "No alerts submitted") return "No alerts submitted yet";
  if (status === "Monitoring unavailable") return "Alert monitoring unavailable";
  return "Not configured";
}
