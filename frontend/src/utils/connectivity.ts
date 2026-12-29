/**
 * Stage 5F.2E.5 — Centralized Intelligent Connectivity & Automatic Reconnection Manager.
 *
 * States:
 *   INITIALIZING | CONNECTED | CONNECTING | SLOW_CONNECTION | OFFLINE | SERVER_UNAVAILABLE | RECOVERING
 *
 * Key Guarantees:
 * - Distinguishes device connectivity (navigator.onLine) from backend availability & auth errors.
 * - Never classifies a single API timeout or cold-start 502/CORS error as "You're offline".
 * - Validates /api/health strictly (HTTP 200 + JSON + status==="ok"), rejecting HTML loading pages.
 * - Bounded exponential backoff with jitter: 2s, 4s, 8s, 15s, 30s (stops after max attempts; manual Retry available).
 * - Respects HTTP 429 Retry-After.
 * - Deduplicates simultaneous health checks; pauses retries in background; resumes on foreground/online.
 * - Zero artificial keep-alive traffic when CONNECTED.
 * - Never auto-submits mutations (Punch In/Out, passwords, OTP, payroll).
 */

export type ConnectivityState =
  | "INITIALIZING"
  | "CONNECTED"
  | "CONNECTING"
  | "SLOW_CONNECTION"
  | "OFFLINE"
  | "SERVER_UNAVAILABLE"
  | "RECOVERING";

export interface ConnectivitySnapshot {
  state: ConnectivityState;
  deviceOnline: boolean;
  message: string;
  attempt: number;
  maxAttempts: number;
  nextRetryInSec: number | null;
  lastErrorStatus: number | null;
  connectingSinceMs: number | null;
  takingLonger: boolean;
  canRetry: boolean;
}

export const RETRY_BACKOFF_MS = [2_000, 4_000, 8_000, 15_000, 30_000] as const;
export const SLOW_RESPONSE_MS = 4_000;
export const TAKING_LONGER_MS = 8_000;
export const RECOVERY_BANNER_MS = 2_000;

export function parseRetryAfterMs(headerVal: string | null | undefined, nowMs = Date.now()): number | null {
  if (!headerVal) return null;
  const trimmed = String(headerVal).trim();
  if (!trimmed) return null;
  const secs = Number(trimmed);
  if (Number.isFinite(secs) && secs >= 0) {
    return Math.max(1_000, Math.min(120_000, Math.round(secs * 1000)));
  }
  const dateMs = Date.parse(trimmed);
  if (!Number.isNaN(dateMs)) {
    const diff = dateMs - nowMs;
    if (diff > 0) return Math.max(1_000, Math.min(120_000, diff));
  }
  return null;
}

export function computeBackoffWithJitterMs(
  attemptIndex: number,
  retryAfterMs?: number | null,
  randomFn: () => number = Math.random,
): number {
  if (typeof retryAfterMs === "number" && retryAfterMs > 0) {
    return retryAfterMs;
  }
  const clamped = Math.max(0, Math.min(RETRY_BACKOFF_MS.length - 1, attemptIndex));
  const base = RETRY_BACKOFF_MS[clamped];
  const jitter = Math.round(base * 0.2 * Math.max(0, Math.min(1, randomFn())));
  return base + jitter;
}

export function validateHealthPayload(
  status: number,
  contentType: string | null | undefined,
  bodyText: string,
): { ok: boolean; reason: string } {
  if (status !== 200) {
    return { ok: false, reason: `http_${status}` };
  }
  const ct = String(contentType || "").toLowerCase();
  const trimmed = String(bodyText || "").trim();
  if (trimmed.startsWith("<!") || trimmed.startsWith("<html") || ct.includes("text/html")) {
    return { ok: false, reason: "html_loading_page" };
  }
  if (ct && !ct.includes("application/json") && !ct.includes("+json")) {
    return { ok: false, reason: "non_json_content_type" };
  }
  try {
    const parsed = JSON.parse(trimmed);
    if (parsed && typeof parsed === "object" && parsed.status === "ok") {
      if (parsed.database && parsed.database !== "connected") {
        return { ok: false, reason: "database_not_connected" };
      }
      return { ok: true, reason: "ok" };
    }
    return { ok: false, reason: "invalid_health_json" };
  } catch {
    return { ok: false, reason: "malformed_json" };
  }
}

export function getFriendlyNetworkError(status: number, deviceOnline: boolean): string {
  if (!deviceOnline) {
    return "You're offline. Check your internet connection and try again.";
  }
  if (status === 408) {
    return "Clock-In is taking longer than usual to respond. Please try again in a moment.";
  }
  if (status === 429) {
    return "Too many requests right now. Please wait a moment and try again.";
  }
  if (status === 502 || status === 503 || status === 504) {
    return "Connecting to Clock-In server… Please wait a few seconds and try again.";
  }
  if (status >= 500) {
    return "Clock-In server is temporarily unavailable. Please try again shortly.";
  }
  // Network fetch error while device IS online (e.g. cold-start proxy / transient drop)
  return "Connecting to Clock-In… The server may be starting up. Please try again in a few seconds.";
}

type Listener = (snap: ConnectivitySnapshot) => void;
type RecoveryCallback = () => void;

export interface ConnectivityManagerOptions {
  healthUrl?: string;
  fetchImpl?: typeof fetch;
  isDeviceOnline?: () => boolean;
  nowFn?: () => number;
  randomFn?: () => number;
}

export class ConnectivityManager {
  private state: ConnectivityState = "INITIALIZING";
  private deviceOnline: boolean = true;
  private attempt: number = 0;
  private lastErrorStatus: number | null = null;
  private connectingSinceMs: number | null = null;
  private nextRetryAtMs: number | null = null;
  private isBackgrounded: boolean = false;
  private retryTimer: ReturnType<typeof setTimeout> | null = null;
  private recoveryTimer: ReturnType<typeof setTimeout> | null = null;
  private inflightHealth: Promise<boolean> | null = null;

  private listeners = new Set<Listener>();
  private recoveryCallbacks = new Set<RecoveryCallback>();

  private healthUrl: string;
  private fetchImpl: typeof fetch;
  private isDeviceOnlineFn: () => boolean;
  private nowFn: () => number;
  private randomFn: () => number;

  constructor(opts: ConnectivityManagerOptions = {}) {
    this.healthUrl = opts.healthUrl ?? `${process.env.EXPO_PUBLIC_BACKEND_URL || ""}/api/health`;
    this.fetchImpl = opts.fetchImpl ?? ((...args) => fetch(...args));
    this.isDeviceOnlineFn =
      opts.isDeviceOnline ??
      (() => (typeof navigator !== "undefined" && typeof navigator.onLine === "boolean" ? navigator.onLine : true));
    this.nowFn = opts.nowFn ?? (() => Date.now());
    this.randomFn = opts.randomFn ?? (() => Math.random());
    this.deviceOnline = this.isDeviceOnlineFn();
    if (!this.deviceOnline) {
      this.state = "OFFLINE";
    }
  }

  public getSnapshot(): ConnectivitySnapshot {
    const now = this.nowFn();
    const takingLonger =
      (this.state === "CONNECTING" || this.state === "INITIALIZING") &&
      this.connectingSinceMs !== null &&
      now - this.connectingSinceMs >= TAKING_LONGER_MS;

    let message = "";
    switch (this.state) {
      case "INITIALIZING":
      case "CONNECTING":
        message = takingLonger ? "Taking a little longer than usual…" : "Connecting to Clock-In…";
        break;
      case "SLOW_CONNECTION":
        message = "Slow connection — responses may take longer than usual.";
        break;
      case "OFFLINE":
        message = "You're offline — attendance requires an active internet connection.";
        break;
      case "SERVER_UNAVAILABLE":
        message = "Clock-In server is temporarily unavailable. Tap Retry to reconnect.";
        break;
      case "RECOVERING":
        message = "Connection restored";
        break;
      case "CONNECTED":
      default:
        message = "";
        break;
    }

    const nextRetryInSec =
      this.nextRetryAtMs && this.nextRetryAtMs > now
        ? Math.max(1, Math.ceil((this.nextRetryAtMs - now) / 1000))
        : null;

    return {
      state: this.state,
      deviceOnline: this.deviceOnline,
      message,
      attempt: this.attempt,
      maxAttempts: RETRY_BACKOFF_MS.length,
      nextRetryInSec,
      lastErrorStatus: this.lastErrorStatus,
      connectingSinceMs: this.connectingSinceMs,
      takingLonger,
      canRetry: this.state === "CONNECTING" || this.state === "SERVER_UNAVAILABLE" || this.state === "SLOW_CONNECTION" || this.state === "OFFLINE",
    };
  }

  public subscribe(fn: Listener): () => void {
    this.listeners.add(fn);
    return () => this.listeners.delete(fn);
  }

  public onRecovered(cb: RecoveryCallback): () => void {
    this.recoveryCallbacks.add(cb);
    return () => this.recoveryCallbacks.delete(cb);
  }

  private emit(): void {
    const snap = this.getSnapshot();
    for (const fn of this.listeners) {
      try {
        fn(snap);
      } catch {}
    }
  }

  private clearTimers(): void {
    if (this.retryTimer) {
      clearTimeout(this.retryTimer);
      this.retryTimer = null;
    }
    this.nextRetryAtMs = null;
  }

  private clearRecoveryTimer(): void {
    if (this.recoveryTimer) {
      clearTimeout(this.recoveryTimer);
      this.recoveryTimer = null;
    }
  }

  private transitionToConnected(wasDegraded: boolean): void {
    this.clearTimers();
    this.attempt = 0;
    this.lastErrorStatus = null;
    this.connectingSinceMs = null;
    this.deviceOnline = true;

    if (wasDegraded) {
      this.state = "RECOVERING";
      this.emit();
      for (const cb of this.recoveryCallbacks) {
        try {
          cb();
        } catch {}
      }
      this.clearRecoveryTimer();
      this.recoveryTimer = setTimeout(() => {
        if (this.state === "RECOVERING") {
          this.state = "CONNECTED";
          this.emit();
        }
      }, RECOVERY_BANNER_MS);
    } else {
      this.state = "CONNECTED";
      this.emit();
    }
  }

  public setDeviceOnline(online: boolean): void {
    this.deviceOnline = online;
    if (!online) {
      this.clearTimers();
      this.clearRecoveryTimer();
      this.state = "OFFLINE";
      this.emit();
      return;
    }
    // Device internet returned: verify backend health automatically
    if (this.state === "OFFLINE" || this.state === "SERVER_UNAVAILABLE") {
      this.attempt = 0;
      this.connectingSinceMs = this.nowFn();
      this.state = "CONNECTING";
      this.emit();
      void this.checkHealth({ manual: false });
    }
  }

  public setBackgrounded(backgrounded: boolean): void {
    this.isBackgrounded = backgrounded;
    if (backgrounded) {
      // Pause retry timers while app/tab is in background
      this.clearTimers();
      return;
    }
    // App returned to foreground: re-verify if not already cleanly connected
    this.deviceOnline = this.isDeviceOnlineFn();
    if (!this.deviceOnline) {
      this.state = "OFFLINE";
      this.emit();
      return;
    }
    if (this.state !== "CONNECTED" && this.state !== "RECOVERING") {
      this.attempt = 0;
      void this.checkHealth({ manual: false });
    }
  }

  public reportApiOutcome(info: {
    ok: boolean;
    status: number;
    durationMs: number;
    retryAfterHeader?: string | null;
    isHtmlResponse?: boolean;
  }): void {
    const onlineNow = this.isDeviceOnlineFn();
    this.deviceOnline = onlineNow;

    // 4xx auth/validation errors (except 408 timeout and 429 rate-limit) prove the backend IS reachable!
    const backendReachable =
      info.ok ||
      (info.status >= 400 && info.status < 500 && info.status !== 408 && info.status !== 429 && !info.isHtmlResponse);

    if (backendReachable) {
      const wasDegraded =
        this.state === "OFFLINE" ||
        this.state === "SERVER_UNAVAILABLE" ||
        this.state === "CONNECTING" ||
        this.state === "SLOW_CONNECTION";
      if (info.durationMs >= SLOW_RESPONSE_MS && info.ok) {
        this.clearTimers();
        this.attempt = 0;
        this.state = "SLOW_CONNECTION";
        this.emit();
        return;
      }
      if (this.state !== "CONNECTED" && this.state !== "RECOVERING") {
        this.transitionToConnected(wasDegraded);
      }
      return;
    }

    // Confirmed device offline
    if (!onlineNow) {
      this.clearTimers();
      this.state = "OFFLINE";
      this.lastErrorStatus = 0;
      this.emit();
      return;
    }

    // Timeout (408) alone is NEVER proof of offline -> mark SLOW_CONNECTION / CONNECTING
    if (info.status === 408) {
      this.lastErrorStatus = 408;
      if (this.state === "CONNECTED" || this.state === "INITIALIZING") {
        this.state = "SLOW_CONNECTION";
        this.emit();
      }
      return;
    }

    // Transient backend failure (status 0 while online, 429, 5xx, or HTML loading page)
    this.lastErrorStatus = info.status;
    if (this.connectingSinceMs === null) {
      this.connectingSinceMs = this.nowFn();
    }
    if (this.state !== "CONNECTING" && this.state !== "SERVER_UNAVAILABLE") {
      this.state = "CONNECTING";
      this.emit();
    }
    const retryAfterMs = info.status === 429 ? parseRetryAfterMs(info.retryAfterHeader, this.nowFn()) : null;
    this.scheduleNextRetry(retryAfterMs);
  }

  private scheduleNextRetry(retryAfterMs?: number | null): void {
    if (this.isBackgrounded || !this.deviceOnline) return;
    if (this.retryTimer || this.inflightHealth) return;

    if (this.attempt >= RETRY_BACKOFF_MS.length) {
      this.state = "SERVER_UNAVAILABLE";
      this.nextRetryAtMs = null;
      this.emit();
      return;
    }

    const delayMs = computeBackoffWithJitterMs(this.attempt, retryAfterMs, this.randomFn);
    this.nextRetryAtMs = this.nowFn() + delayMs;
    this.emit();

    this.retryTimer = setTimeout(() => {
      this.retryTimer = null;
      this.nextRetryAtMs = null;
      void this.checkHealth({ manual: false });
    }, delayMs);
  }

  public async checkHealth(opts: { manual?: boolean; timeoutMs?: number } = {}): Promise<boolean> {
    if (this.inflightHealth) {
      return this.inflightHealth;
    }

    this.deviceOnline = this.isDeviceOnlineFn();
    if (!this.deviceOnline) {
      this.clearTimers();
      this.state = "OFFLINE";
      this.emit();
      return false;
    }

    if (opts.manual) {
      this.clearTimers();
      this.attempt = 0;
      this.connectingSinceMs = this.nowFn();
      this.state = "CONNECTING";
      this.emit();
    } else if (this.state === "INITIALIZING") {
      this.connectingSinceMs = this.nowFn();
      this.state = "CONNECTING";
      this.emit();
    }

    const run = (async (): Promise<boolean> => {
      const controller = typeof AbortController !== "undefined" ? new AbortController() : null;
      const timer = controller ? setTimeout(() => controller.abort(), opts.timeoutMs ?? 12_000) : null;
      let retryAfterMs: number | null = null;
      try {
        const res = await this.fetchImpl(this.healthUrl, {
          method: "GET",
          headers: { Accept: "application/json" },
          cache: "no-store",
          signal: controller?.signal,
        });
        const text = await res.text();
        if (res.status === 429) {
          retryAfterMs = parseRetryAfterMs(res.headers?.get?.("Retry-After"), this.nowFn());
        }
        const valid = validateHealthPayload(res.status, res.headers?.get?.("content-type"), text);
        if (valid.ok) {
          const wasDegraded =
            this.state === "OFFLINE" ||
            this.state === "SERVER_UNAVAILABLE" ||
            this.state === "CONNECTING" ||
            this.state === "SLOW_CONNECTION";
          this.transitionToConnected(wasDegraded);
          return true;
        }
        this.lastErrorStatus = res.status;
      } catch (err: any) {
        this.lastErrorStatus = err?.name === "AbortError" ? 408 : 0;
      } finally {
        if (timer) clearTimeout(timer);
        this.inflightHealth = null;
      }

      this.deviceOnline = this.isDeviceOnlineFn();
      if (!this.deviceOnline) {
        this.state = "OFFLINE";
        this.emit();
        return false;
      }

      this.attempt += 1;
      if (this.attempt >= RETRY_BACKOFF_MS.length) {
        this.state = "SERVER_UNAVAILABLE";
        this.emit();
      } else {
        this.state = "CONNECTING";
        this.emit();
        this.scheduleNextRetry(retryAfterMs);
      }
      return false;
    })();

    this.inflightHealth = run;
    return run;
  }

  public destroy(): void {
    this.clearTimers();
    this.clearRecoveryTimer();
    this.listeners.clear();
    this.recoveryCallbacks.clear();
  }
}

export const connectivity = new ConnectivityManager();
