import React, { useEffect, useState } from 'react';
import { Check, X, MapPinOff, CalendarDays, RefreshCw } from 'lucide-react';
import { apiRequest } from '../api';

export default function ApprovalsInbox() {
  const [requests, setRequests] = useState([]);
  const [exceptions, setExceptions] = useState([]);
  const [loading, setLoading] = useState(true);
  const [msg, setMsg] = useState('');

  async function loadPending() {
    setLoading(true);
    try {
      const res = await apiRequest('/api/requests/pending');
      setRequests(res.requests || []);
      setExceptions(res.geofenceExceptions || []);
    } finally {
      setLoading(false);
    }
  }

  useEffect(() => {
    loadPending();
  }, []);

  async function reviewRequest(id, status) {
    setMsg('');
    await apiRequest(`/api/requests/${id}/review`, {
      method: 'PATCH',
      body: { status },
    });
    setMsg(`Request ${status.toLowerCase()} and attendance updated.`);
    await loadPending();
  }

  async function resolveGeofence(id, action) {
    setMsg('');
    await apiRequest(`/api/attendance/exceptions/${id}/resolve`, {
      method: 'PATCH',
      body: { action },
    });
    setMsg(`Outside-geofence punch ${action === 'APPROVE' ? 'approved' : 'rejected'}.`);
    await loadPending();
  }

  return (
    <div className="space-y-5 max-w-4xl mx-auto">
      <div className="flex items-center justify-between">
        <div>
          <h2 className="text-xl font-bold text-slate-800">Approvals Inbox</h2>
          <p className="text-xs text-slate-500">
            1-tap approve leaves, missed-punch regularizations, and outside-geofence punches
          </p>
        </div>
        <button
          onClick={loadPending}
          className="inline-flex items-center gap-1.5 px-3 py-2 rounded-xl bg-white border border-slate-200 text-xs font-semibold text-slate-700"
        >
          <RefreshCw className={`w-3.5 h-3.5 ${loading ? 'animate-spin' : ''}`} />
          Refresh
        </button>
      </div>

      {msg && (
        <div className="p-3 rounded-xl bg-emerald-50 border border-emerald-200 text-emerald-800 text-sm">
          {msg}
        </div>
      )}

      {/* Pending Leaves & Regularizations */}
      <div className="bg-white border border-slate-200 rounded-2xl p-4 shadow-sm space-y-3">
        <h3 className="font-bold text-slate-800 text-sm">
          Leave &amp; Regularization Requests ({requests.length})
        </h3>

        {requests.length === 0 ? (
          <p className="text-xs text-slate-500 py-3">All caught up! No pending leave requests.</p>
        ) : (
          <div className="divide-y divide-slate-100">
            {requests.map((r) => (
              <div
                key={r._id}
                className="py-3 flex flex-col sm:flex-row sm:items-center justify-between gap-3"
              >
                <div className="space-y-1">
                  <div className="flex items-center gap-2">
                    <span className="font-bold text-sm text-slate-800">
                      {r.userId?.name || 'Employee'}
                    </span>
                    <span className="text-[11px] text-slate-400">{r.userId?.empCode}</span>
                    <span className="text-[11px] font-bold px-2 py-0.5 rounded bg-emerald-100 text-emerald-800">
                      {r.type}
                    </span>
                  </div>
                  <div className="text-xs text-slate-600 flex items-center gap-1.5">
                    <CalendarDays className="w-3.5 h-3.5 text-slate-400" />
                    {r.fromDate}
                    {r.toDate !== r.fromDate ? ` → ${r.toDate}` : ''}
                    {r.type === 'REGULARIZATION' && r.regularizationDetails
                      ? ` (${r.regularizationDetails.inTime} – ${r.regularizationDetails.outTime})`
                      : ''}
                  </div>
                  <p className="text-xs text-slate-500">{r.reason}</p>
                </div>
                <div className="flex items-center gap-2 shrink-0">
                  <button
                    onClick={() => reviewRequest(r._id, 'APPROVED')}
                    className="inline-flex items-center gap-1 px-3 py-1.5 rounded-xl bg-emerald-600 hover:bg-emerald-700 text-white text-xs font-semibold"
                  >
                    <Check className="w-3.5 h-3.5" /> Approve
                  </button>
                  <button
                    onClick={() => reviewRequest(r._id, 'REJECTED')}
                    className="inline-flex items-center gap-1 px-3 py-1.5 rounded-xl bg-rose-50 hover:bg-rose-100 text-rose-700 border border-rose-200 text-xs font-semibold"
                  >
                    <X className="w-3.5 h-3.5" /> Reject
                  </button>
                </div>
              </div>
            ))}
          </div>
        )}
      </div>

      {/* Outside-Geofence Punches */}
      <div className="bg-white border border-slate-200 rounded-2xl p-4 shadow-sm space-y-3">
        <h3 className="font-bold text-slate-800 text-sm flex items-center gap-1.5">
          <MapPinOff className="w-4 h-4 text-orange-600" />
          Outside-Geofence Attendance Exceptions ({exceptions.length})
        </h3>
        {exceptions.length === 0 ? (
          <p className="text-xs text-slate-500 py-3">No outside-geofence exceptions pending.</p>
        ) : (
          <div className="divide-y divide-slate-100">
            {exceptions.map((ex) => (
              <div
                key={ex._id}
                className="py-3 flex flex-col sm:flex-row sm:items-center justify-between gap-3"
              >
                <div>
                  <div className="font-bold text-sm text-slate-800">
                    {ex.userId?.name}{' '}
                    <span className="text-xs font-normal text-slate-400">
                      ({ex.userId?.empCode})
                    </span>
                  </div>
                  <div className="text-xs text-slate-600">
                    Date: {ex.date} · Flagged: <strong>{ex.exceptionReason}</strong>
                  </div>
                </div>
                <div className="flex items-center gap-2">
                  <button
                    onClick={() => resolveGeofence(ex._id, 'APPROVE')}
                    className="inline-flex items-center gap-1 px-3 py-1.5 rounded-xl bg-emerald-600 text-white text-xs font-semibold hover:bg-emerald-700"
                  >
                    <Check className="w-3.5 h-3.5" /> Approve Present
                  </button>
                  <button
                    onClick={() => resolveGeofence(ex._id, 'REJECT')}
                    className="inline-flex items-center gap-1 px-3 py-1.5 rounded-xl bg-rose-50 text-rose-700 border border-rose-200 text-xs font-semibold hover:bg-rose-100"
                  >
                    <X className="w-3.5 h-3.5" /> Mark Absent
                  </button>
                </div>
              </div>
            ))}
          </div>
        )}
      </div>
    </div>
  );
}
