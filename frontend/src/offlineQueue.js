import { apiRequest } from './api';

const STORAGE_KEY = 'timemark_offline_punches';

export function getOfflineQueue() {
  try {
    const raw = localStorage.getItem(STORAGE_KEY);
    return raw ? JSON.parse(raw) : [];
  } catch {
    return [];
  }
}

export function enqueueOfflinePunch(punchPayload) {
  const queue = getOfflineQueue();
  const item = {
    ...punchPayload,
    punchedAt: punchPayload.punchedAt || new Date().toISOString(),
    isOfflineSynced: true,
    queuedId: `q_${Date.now()}_${Math.random().toString(36).slice(2, 7)}`,
  };
  queue.push(item);
  localStorage.setItem(STORAGE_KEY, JSON.stringify(queue));
  return queue;
}

export function clearOfflineQueue() {
  localStorage.removeItem(STORAGE_KEY);
}

export async function syncOfflineQueue() {
  const queue = getOfflineQueue();
  if (!queue.length || !navigator.onLine) {
    return { synced: 0, remaining: queue.length };
  }
  try {
    const res = await apiRequest('/api/attendance/mobile-punch', {
      method: 'POST',
      body: { punches: queue },
    });
    clearOfflineQueue();
    return { synced: res.syncedCount || queue.length, remaining: 0, response: res };
  } catch {
    return { synced: 0, remaining: queue.length };
  }
}
