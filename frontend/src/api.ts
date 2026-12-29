import { connectivity, getFriendlyNetworkError } from "@/src/utils/connectivity";

export const API_BASE = `${process.env.EXPO_PUBLIC_BACKEND_URL}/api`;
export const TOKEN_KEY = "auth_token";

let token: string | null = null;
let onUnauthorized: (() => void) | null = null;

export function setApiToken(t: string | null) {
  token = t;
}
export function getApiToken() {
  return token;
}
export function setUnauthorizedHandler(fn: () => void) {
  onUnauthorized = fn;
}

export class ApiError extends Error {
  status: number;
  data?: Record<string, any> | null;
  constructor(message: string, status: number, data?: Record<string, any> | null) {
    super(message);
    this.status = status;
    this.data = data ?? null;
  }
}

function isBrowserOnline(): boolean {
  return typeof navigator !== "undefined" && typeof navigator.onLine === "boolean" ? navigator.onLine : true;
}

export async function api<T = any>(path: string, opts: { method?: string; body?: unknown; timeoutMs?: number } = {}): Promise<T> {
  let res: Response;
  const startedAt = Date.now();
  const controller = typeof AbortController !== "undefined" ? new AbortController() : null;
  const timer = controller ? setTimeout(() => controller.abort(), opts.timeoutMs ?? 45_000) : null;
  try {
    res = await fetch(`${API_BASE}${path}`, {
      method: opts.method ?? (opts.body ? "POST" : "GET"),
      headers: {
        "Content-Type": "application/json",
        ...(token ? { Authorization: `Bearer ${token}` } : {}),
      },
      body: opts.body ? JSON.stringify(opts.body) : undefined,
      signal: controller?.signal,
    });
  } catch (err: any) {
    const durationMs = Date.now() - startedAt;
    const online = isBrowserOnline();
    if (err?.name === "AbortError") {
      connectivity.reportApiOutcome({ ok: false, status: 408, durationMs });
      throw new ApiError(getFriendlyNetworkError(408, online), 408);
    }
    connectivity.reportApiOutcome({ ok: false, status: 0, durationMs });
    throw new ApiError(getFriendlyNetworkError(0, online), 0);
  } finally {
    if (timer) clearTimeout(timer);
  }

  const durationMs = Date.now() - startedAt;
  const contentType = String(res.headers?.get?.("content-type") || "").toLowerCase();
  const retryAfterHeader = res.headers?.get?.("Retry-After") ?? null;

  let data: any = null;
  let isHtml = contentType.includes("text/html");
  try {
    const rawText = await res.text();
    const trimmed = rawText.trim();
    if (trimmed.startsWith("<!") || trimmed.startsWith("<html")) {
      isHtml = true;
    } else if (trimmed) {
      data = JSON.parse(trimmed);
    }
  } catch {
    data = null;
  }

  connectivity.reportApiOutcome({
    ok: res.ok && !isHtml,
    status: res.status,
    durationMs,
    retryAfterHeader,
    isHtmlResponse: isHtml,
  });

  if (isHtml) {
    throw new ApiError(getFriendlyNetworkError(res.status >= 400 ? res.status : 503, isBrowserOnline()), res.status >= 400 ? res.status : 503);
  }

  if (!res.ok) {
    if (res.status === 401 && token && onUnauthorized) onUnauthorized();
    const d = data?.detail;
    const msg =
      typeof d === "string"
        ? d
        : Array.isArray(d)
          ? (() => {
              const first = d[0];
              const field = Array.isArray(first?.loc) ? first.loc[first.loc.length - 1] : null;
              return first?.msg ? (field ? `${field}: ${first.msg}` : first.msg) : "Please check the form";
            })()
          : d && typeof d === "object" && typeof d.message === "string"
            ? d.message
            : typeof data?.message === "string"
              ? data.message
              : res.status === 429 || res.status >= 500
                ? getFriendlyNetworkError(res.status, isBrowserOnline())
                : "Something went wrong";
    const structured = d && typeof d === "object" && !Array.isArray(d) ? d : data;
    throw new ApiError(msg, res.status, structured);
  }
  return data as T;
}

export function fileUrl(path: string) {
  return `${API_BASE}/files/${path}`;
}

export function authHeaders(): Record<string, string> {
  return token ? { Authorization: `Bearer ${token}` } : {};
}

export type ResourceScope = "photo" | "file" | "attendance_report" | "hr_report" | "bulk_template" | "org_logo";

const _rtCache = new Map<string, { rt: string; exp: number }>();
const _rtInflight = new Map<string, Promise<string | null>>();
let _rtEpoch = 0;

export function clearResourceTokenCache() {
  _rtEpoch += 1;
  _rtCache.clear();
  _rtInflight.clear();
}

export async function getResourceToken(scope: ResourceScope, resourceId = "", forceRefresh = false): Promise<string | null> {
  if (!token) return null;
  const epochAtStart = _rtEpoch;
  const cacheKey = `${token.slice(-12)}:${scope}:${resourceId}`;
  const cached = _rtCache.get(cacheKey);
  if (!forceRefresh && cached && cached.exp > Date.now() + 15_000) return cached.rt;
  if (!forceRefresh) {
    const inflight = _rtInflight.get(cacheKey);
    if (inflight) return inflight;
  }
  const req = (async () => {
    try {
      const res = await api<{ rt: string; expires_in?: number; expires_in_sec?: number }>("/auth/resource-token", {
        method: "POST",
        body: { scope, resource_id: resourceId },
      });
      if (_rtEpoch !== epochAtStart) return null;
      const ttl = res.expires_in_sec ?? res.expires_in ?? 120;
      _rtCache.set(cacheKey, { rt: res.rt, exp: Date.now() + ttl * 1000 });
      return res.rt;
    } catch {
      return null;
    } finally {
      if (_rtEpoch === epochAtStart) _rtInflight.delete(cacheKey);
    }
  })();
  _rtInflight.set(cacheKey, req);
  return req;
}

export async function buildAuthorizedUrl(url: string, scope: ResourceScope, resourceId = "", forceRefresh = false): Promise<string | null> {
  const rt = await getResourceToken(scope, resourceId, forceRefresh);
  if (!rt) return null;
  const sep = url.includes("?") ? "&" : "?";
  return `${url}${sep}rt=${encodeURIComponent(rt)}`;
}
