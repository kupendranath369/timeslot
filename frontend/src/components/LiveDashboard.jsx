import React, { useEffect, useState } from 'react';
import { Users, Clock, UserX, CalendarOff, RefreshCw, Activity } from 'lucide-react';
import { apiRequest } from '../api';

function fmtTime(dt) {
  if (!dt) return '--:--';
  return new Date(dt).toLocaleTimeString('en-IN', { hour: '2-digit', minute: '2-digit' });
}

export default function LiveDashboard() {
  const [data, setData] = useState(null);
  const [branchId, setBranchId] = useState('');
  const [loading, setLoading] = useState(true);

  async function loadDashboard(selectedBranch = branchId) {
    setLoading(true);
    try {
      const qs = selectedBranch ? `?branchId=${encodeURIComponent(selectedBranch)}` : '';
      const res = await apiRequest(`/api/dashboard/live${qs}`);
      setData(res);
    } finally {
      setLoading(false);
    }
  }

  useEffect(() => {
    loadDashboard(branchId);
  }, [branchId]);

  const summary = data?.summary || {
    totalEmployees: 0,
    present: 0,
    late: 0,
    absent: 0,
    onLeave: 0,
  };

  return (
    <div className="space-y-5 max-w-6xl mx-auto">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h2 className="text-xl font-bold text-slate-800">Live Attendance Dashboard</h2>
          <p className="text-xs text-slate-500">
            Real-time biometric &amp; mobile punches for {data?.date || 'today'}
          </p>
        </div>
        <div className="flex items-center gap-2">
          <select
            value={branchId}
            onChange={(e) => setBranchId(e.target.value)}
            className="px-3 py-2 rounded-xl border border-slate-300 bg-white text-xs font-medium"
          >
            <option value="">All Branches</option>
            {(data?.branches || []).map((b) => (
              <option key={b.branchId} value={b.branchId}>
                {b.name}
              </option>
            ))}
          </select>
          <button
            onClick={() => loadDashboard(branchId)}
            className="inline-flex items-center gap-1.5 px-3 py-2 rounded-xl bg-white border border-slate-200 text-xs font-semibold text-slate-700 hover:bg-slate-50"
          >
            <RefreshCw className={`w-3.5 h-3.5 ${loading ? 'animate-spin' : ''}`} />
            Refresh
          </button>
        </div>
      </div>

      {/* KPI Cards */}
      <div className="grid grid-cols-2 lg:grid-cols-4 gap-3">
        {[
          { label: 'Present / In', val: summary.present, icon: Users, cls: 'bg-emerald-50 text-emerald-700 border-emerald-200' },
          { label: 'Late Arrivals', val: summary.late, icon: Clock, cls: 'bg-amber-50 text-amber-700 border-amber-200' },
          { label: 'Absent', val: summary.absent, icon: UserX, cls: 'bg-rose-50 text-rose-700 border-rose-200' },
          { label: 'On Leave', val: summary.onLeave, icon: CalendarOff, cls: 'bg-sky-50 text-sky-700 border-sky-200' },
        ].map((card) => {
          const Icon = card.icon;
          return (
            <div key={card.label} className={`p-4 rounded-2xl border ${card.cls}`}>
              <div className="flex items-center justify-between">
                <span className="text-xs font-semibold opacity-85">{card.label}</span>
                <Icon className="w-4 h-4 opacity-75" />
              </div>
              <div className="text-3xl font-extrabold mt-2">{card.val}</div>
            </div>
          );
        })}
      </div>

      <div className="grid grid-cols-1 lg:grid-cols-3 gap-4">
        {/* Today's Roster */}
        <div className="lg:col-span-2 bg-white border border-slate-200 rounded-2xl p-4 shadow-sm overflow-x-auto">
          <h3 className="font-bold text-slate-800 text-sm mb-3">
            Employee Status ({summary.totalEmployees})
          </h3>
          <table className="w-full text-left text-xs">
            <thead>
              <tr className="border-b border-slate-100 text-slate-400">
                <th className="py-2 pr-2">Employee</th>
                <th className="py-2 pr-2">Shift</th>
                <th className="py-2 pr-2">In / Out</th>
                <th className="py-2">Status</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-slate-100">
              {(data?.roster || []).map((row) => (
                <tr key={row.userId}>
                  <td className="py-2.5 pr-2">
                    <div className="font-semibold text-slate-800">{row.name}</div>
                    <div className="text-[11px] text-slate-400">{row.empCode}</div>
                  </td>
                  <td className="py-2.5 pr-2 text-slate-600">{row.shiftName}</td>
                  <td className="py-2.5 pr-2 font-mono text-slate-700">
                    {fmtTime(row.firstIn)} – {fmtTime(row.lastOut)}
                    {row.lateByMinutes > 0 && (
                      <span className="ml-1.5 text-[10px] font-sans font-bold text-amber-700 bg-amber-100 px-1.5 py-0.5 rounded">
                        +{row.lateByMinutes}m late
                      </span>
                    )}
                  </td>
                  <td className="py-2.5">
                    <span
                      className={`px-2 py-0.5 rounded-full text-[10px] font-bold ${
                        row.status === 'PRESENT'
                          ? 'bg-emerald-100 text-emerald-800'
                          : row.status === 'EXCEPTION'
                          ? 'bg-orange-100 text-orange-800'
                          : row.status === 'ON_LEAVE'
                          ? 'bg-sky-100 text-sky-800'
                          : row.status === 'HALF_DAY'
                          ? 'bg-amber-100 text-amber-800'
                          : 'bg-rose-100 text-rose-800'
                      }`}
                    >
                      {row.status}
                    </span>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>

        {/* Live Punch Feed */}
        <div className="bg-white border border-slate-200 rounded-2xl p-4 shadow-sm">
          <h3 className="font-bold text-slate-800 text-sm mb-3 flex items-center gap-1.5">
            <Activity className="w-4 h-4 text-emerald-600" />
            Live Punch Feed
          </h3>
          <div className="space-y-2 max-h-96 overflow-y-auto">
            {(data?.recentPunches || []).map((p) => (
              <div
                key={p._id}
                className="p-2.5 rounded-xl bg-slate-50 border border-slate-100 text-xs flex items-center justify-between gap-2"
              >
                <div>
                  <div className="font-semibold text-slate-800">
                    {p.userId?.name || `Enroll #${p.biometricEnrollId}`}
                  </div>
                  <div className="text-[11px] text-slate-500">
                    {p.source === 'BIOMETRIC_ADMS'
                      ? `Biometric (${p.deviceSerial})`
                      : p.geo?.withinGeofence === false
                      ? 'Mobile GPS · Outside Geofence'
                      : 'Mobile Selfie + GPS'}
                  </div>
                </div>
                <div className="text-right font-mono text-slate-700 shrink-0">
                  <div className="font-bold">{fmtTime(p.punchedAt)}</div>
                  <div className="text-[10px] text-slate-400">
                    {new Date(p.punchedAt).toLocaleDateString('en-IN', {
                      day: '2-digit',
                      month: 'short',
                    })}
                  </div>
                </div>
              </div>
            ))}
          </div>
        </div>
      </div>
    </div>
  );
}
