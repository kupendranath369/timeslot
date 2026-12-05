import React, { useEffect, useState } from 'react';
import { Plus, CalendarDays, CheckCircle2, XCircle, Clock } from 'lucide-react';
import { apiRequest } from '../api';

export default function LeavesView({ user, onRefreshMe }) {
  const [requests, setRequests] = useState([]);
  const [showModal, setShowModal] = useState(false);
  const [form, setForm] = useState({
    type: 'CL',
    fromDate: new Date().toISOString().slice(0, 10),
    toDate: new Date().toISOString().slice(0, 10),
    isHalfDay: false,
    reason: '',
  });
  const [msg, setMsg] = useState('');

  async function loadRequests() {
    const res = await apiRequest('/api/requests/my');
    setRequests(res.requests || []);
  }

  useEffect(() => {
    loadRequests();
  }, []);

  async function handleSubmit(e) {
    e.preventDefault();
    setMsg('');
    try {
      await apiRequest('/api/requests', {
        method: 'POST',
        body: form,
      });
      setShowModal(false);
      setForm({ ...form, reason: '' });
      setMsg('Leave request submitted successfully!');
      await loadRequests();
      if (onRefreshMe) onRefreshMe();
    } catch (err) {
      setMsg(err.message);
    }
  }

  const balances = user?.leaveBalances || { CL: 6, SL: 6, PL: 12 };

  return (
    <div className="space-y-4 max-w-3xl mx-auto">
      <div className="flex items-center justify-between">
        <div>
          <h2 className="text-lg font-bold text-slate-800">Leaves &amp; Requests</h2>
          <p className="text-xs text-slate-500">Track leave balances and apply in 2 taps</p>
        </div>
        <button
          onClick={() => setShowModal(true)}
          className="inline-flex items-center gap-1.5 px-4 py-2 rounded-xl bg-emerald-600 text-white text-sm font-semibold hover:bg-emerald-700"
        >
          <Plus className="w-4 h-4" /> Apply Leave
        </button>
      </div>

      {msg && (
        <div className="p-3 rounded-xl bg-emerald-50 border border-emerald-200 text-emerald-800 text-sm">
          {msg}
        </div>
      )}

      {/* Balance Cards */}
      <div className="grid grid-cols-3 gap-3">
        {[
          { code: 'CL', label: 'Casual Leave', val: balances.CL, color: 'text-emerald-700 bg-emerald-50 border-emerald-200' },
          { code: 'SL', label: 'Sick Leave', val: balances.SL, color: 'text-sky-700 bg-sky-50 border-sky-200' },
          { code: 'PL', label: 'Paid Leave', val: balances.PL, color: 'text-amber-700 bg-amber-50 border-amber-200' },
        ].map((b) => (
          <div key={b.code} className={`p-4 rounded-2xl border ${b.color}`}>
            <div className="text-xs font-bold opacity-80">{b.code}</div>
            <div className="text-2xl font-extrabold mt-1">{b.val}</div>
            <div className="text-[11px] opacity-80">{b.label}</div>
          </div>
        ))}
      </div>

      {/* Request History */}
      <div className="bg-white border border-slate-200 rounded-2xl p-4 shadow-sm">
        <h3 className="font-semibold text-slate-800 text-sm mb-3">Request History</h3>
        {requests.length === 0 ? (
          <p className="text-sm text-slate-500 py-4 text-center">No requests submitted yet.</p>
        ) : (
          <div className="divide-y divide-slate-100">
            {requests.map((r) => (
              <div key={r._id} className="py-3 flex items-start justify-between gap-3">
                <div>
                  <div className="flex items-center gap-2">
                    <span className="text-xs font-bold px-2 py-0.5 rounded bg-slate-100 text-slate-700">
                      {r.type}
                    </span>
                    <span className="text-sm font-semibold text-slate-800 flex items-center gap-1">
                      <CalendarDays className="w-3.5 h-3.5 text-slate-400" />
                      {r.fromDate}
                      {r.toDate !== r.fromDate ? ` → ${r.toDate}` : ''}
                      {r.isHalfDay ? ' (Half Day)' : ''}
                    </span>
                  </div>
                  <p className="text-xs text-slate-600 mt-1">{r.reason}</p>
                </div>
                <span
                  className={`inline-flex items-center gap-1 text-xs font-bold px-2.5 py-1 rounded-full shrink-0 ${
                    r.status === 'APPROVED'
                      ? 'bg-emerald-100 text-emerald-800'
                      : r.status === 'REJECTED'
                      ? 'bg-rose-100 text-rose-800'
                      : 'bg-amber-100 text-amber-800'
                  }`}
                >
                  {r.status === 'APPROVED' && <CheckCircle2 className="w-3.5 h-3.5" />}
                  {r.status === 'REJECTED' && <XCircle className="w-3.5 h-3.5" />}
                  {r.status === 'PENDING' && <Clock className="w-3.5 h-3.5" />}
                  {r.status}
                </span>
              </div>
            ))}
          </div>
        )}
      </div>

      {/* Apply Leave Modal */}
      {showModal && (
        <div className="fixed inset-0 bg-slate-900/50 z-50 flex items-center justify-center p-4">
          <div className="bg-white rounded-2xl w-full max-w-md p-5 space-y-4 shadow-xl">
            <h3 className="text-lg font-bold text-slate-800">Apply for Leave</h3>
            <form onSubmit={handleSubmit} className="space-y-3">
              <div>
                <label className="block text-xs font-semibold text-slate-600 mb-1">Leave Type</label>
                <select
                  value={form.type}
                  onChange={(e) => setForm({ ...form, type: e.target.value })}
                  className="w-full px-3 py-2.5 rounded-xl border border-slate-300 text-sm"
                >
                  <option value="CL">Casual Leave (CL)</option>
                  <option value="SL">Sick Leave (SL)</option>
                  <option value="PL">Paid Leave (PL)</option>
                  <option value="UNPAID">Loss of Pay (Unpaid)</option>
                </select>
              </div>
              <div className="grid grid-cols-2 gap-3">
                <div>
                  <label className="block text-xs font-semibold text-slate-600 mb-1">From Date</label>
                  <input
                    type="date"
                    required
                    value={form.fromDate}
                    onChange={(e) => setForm({ ...form, fromDate: e.target.value })}
                    className="w-full px-3 py-2 rounded-xl border border-slate-300 text-sm"
                  />
                </div>
                <div>
                  <label className="block text-xs font-semibold text-slate-600 mb-1">To Date</label>
                  <input
                    type="date"
                    required
                    value={form.toDate}
                    onChange={(e) => setForm({ ...form, toDate: e.target.value })}
                    className="w-full px-3 py-2 rounded-xl border border-slate-300 text-sm"
                  />
                </div>
              </div>
              <label className="flex items-center gap-2 text-sm text-slate-700">
                <input
                  type="checkbox"
                  checked={form.isHalfDay}
                  onChange={(e) => setForm({ ...form, isHalfDay: e.target.checked })}
                  className="rounded text-emerald-600"
                />
                Half Day Leave
              </label>
              <div>
                <label className="block text-xs font-semibold text-slate-600 mb-1">Reason</label>
                <textarea
                  required
                  rows={3}
                  value={form.reason}
                  onChange={(e) => setForm({ ...form, reason: e.target.value })}
                  placeholder="Enter leave reason..."
                  className="w-full px-3 py-2 rounded-xl border border-slate-300 text-sm"
                />
              </div>
              <div className="flex justify-end gap-2 pt-2">
                <button
                  type="button"
                  onClick={() => setShowModal(false)}
                  className="px-4 py-2 rounded-xl border border-slate-200 text-sm font-semibold text-slate-600"
                >
                  Cancel
                </button>
                <button
                  type="submit"
                  className="px-4 py-2 rounded-xl bg-emerald-600 text-white text-sm font-semibold hover:bg-emerald-700"
                >
                  Submit Request
                </button>
              </div>
            </form>
          </div>
        </div>
      )}
    </div>
  );
}
