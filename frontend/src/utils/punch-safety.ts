export type PunchAction = "in" | "out";

export type PendingPunchAttempt = {
  requestId: string;
  action: PunchAction;
  createdAt: number;
};

export const PENDING_PUNCH_TTL_MS = 2 * 60 * 1000;

/**
 * Determine whether a failed punch response is ambiguous (the backend may have
 * committed the punch before the response was lost) and therefore MUST preserve
 * the original request_id for idempotent retry.
 */
export function shouldPreservePunchRequestId(status?: number | null): boolean {
  if (status == null || status === 0) return true; // Network drop / offline / abort
  if (status === 408) return true; // Request timeout
  if (status >= 500) return true; // Server error / restart mid-flight
  return false; // Deterministic 4xx (400, 401, 403, 409, 422, etc.)
}

/**
 * Determine whether the UI should invalidate cached dashboard/attendance state
 * after a punch error so stale multi-device or post-timeout state reconciles.
 */
export function shouldReconcileAttendanceAfterError(status?: number | null): boolean {
  if (status == null || status === 0) return true;
  if (status === 408 || status === 409 || status === 400) return true;
  if (status >= 500) return true;
  return false;
}

/**
 * Resolve the request_id to send for an intended punch action ("in" or "out").
 * Reuses an unexpired pending attempt ONLY if it matches the exact same action,
 * guaranteeing a retried Punch In can never collide with or trigger a Punch Out.
 */
export function resolvePunchRequestId(
  pending: PendingPunchAttempt | null,
  intendedAction: PunchAction,
  nowMs: number,
  generateId: () => string,
): PendingPunchAttempt {
  if (
    pending &&
    pending.action === intendedAction &&
    nowMs - pending.createdAt <= PENDING_PUNCH_TTL_MS
  ) {
    return pending;
  }
  return {
    requestId: generateId(),
    action: intendedAction,
    createdAt: nowMs,
  };
}

/**
 * Synchronous submission lock helper for preventing same-frame double-taps
 * before React state (`isPending`) has flushed.
 */
export function tryAcquirePunchLock(lockRef: { current: boolean }): boolean {
  if (lockRef.current) return false;
  lockRef.current = true;
  return true;
}

export function releasePunchLock(lockRef: { current: boolean }): void {
  lockRef.current = false;
}
