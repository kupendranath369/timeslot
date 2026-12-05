import React, { useEffect, useState } from 'react';
import { Calendar as CalIcon, ChevronLeft, ChevronRight, Clock, Send } from 'lucide-react';
import { apiRequest } from '../api';

const STATUS_STYLE = {
  PRESENT: 'bg-emerald-100 text-emerald-800 border-emerald-200',
  HALF_DAY: 'bg-amber-100 text-amber-800 border-amber-200',
  ABSENT: 'bg-rose-100 text-rose-800 border-rose-200',
  ON_LEAVE: 'bg-sky-100 text-sky-800 border-sky-200',
  WEEK_OFF: 'bg-slate-100 text-slate-500 border-slate-200',
  HOLIDAY: 'bg-purple-100 text-purple-800 border-purple-200',
  EXCEPTION: 'bg-orange-100 text-orange-800 border-orange-300',
};

function currentMonthStr() {
  const d = new Date();
  return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}`;
}

export default function AttendanceCalendar() {
  const [month, setMonth] = useState(currentMonthStr());
  const [data, setData] = useState(null);
  const [selectedDay, setSelectedDay] = useState(null);
  const [showRegForm, setShowRegForm] = useState(false);
  const [regForm, setRegForm] = useState({ inTime: '09:00', outTime: '18:00', reason: '' });
  const [msg, setMsg] = useState('');

  async function loadMonth(m) {
    try {
      const res = await apiRequest(`/api/attendance/my-calendar?month=${m}`);
      setData(res);
    } catch (err) {
      setMsg(err.message);
    }
  }

  useEffect(() => {
    loadMonth(month);
  }, [month]);

  function changeMonth(delta) {
    const [y, m] = month.split('-').map(Number);
    const d = new Date(y, m - 1 + delta, 1);
    setMonth(`${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}`);
    setSelectedDay(null);
  }

  async function submitRegularization(e) {
    e.preventDefault();
    if (!selectedDay) return;
    try {
      await apiRequest('/api/requests', {
        method: 'POST',
        body: {
          type: 'REGULARIZATION',
          fromDate: selectedDay,
          toDate: selectedDay,
          inTime: regForm.inTime,
          outTime: regForm.outTime,
          reason: regForm.reason || 'Missed punch regularization',
        },
      });
      setMsg(`Regularization submitted for ${selectedDay}! Sent to Manager for approval.`);
      setShowRegForm(false);
      setRegForm({ inTime: '09:00', outTime: '18:00', reason: '' });
    } catch (err) {
      setMsg(err.message);
    }
  }

  const recordMap = new Map((data?.records || []).map((r) => [r.date, r]));
  const [year, mNum] = month.split('-').map(Number);
  const daysInMonth = new Date(year, mNum, 0).getDate();
  const firstDow = new Date(year, mNum - 1, 1).getDay();

  const selectedRecord = selectedDay ? recordMap.get(selectedDay) : null;
  const selectedPunches = selectedDay ? data?.punchesByDate?.[selectedDay] || [] : [];

  return (
    <div className="space-y-4 max-w-3xl mx-auto">
      <div className="flex items-center justify-between bg-white border border-slate-200 rounded-2xl p-4">
        <button
          onClick={() => changeMonth(-1)}
          className="p-2 rounded-xl hover:bg-slate-100 text-slate-600"
        >
          <ChevronLeft className="w-5 h-5" />
        </button>
        <div className="flex items-center gap-2 font-bold text-slate-800">
          <CalIcon className="w-5 h-5 text-emerald-600" />
          {new Date(year, mNum - 1, 1).toLocaleDateString('en-IN', {
            month: 'long',
            year: 'numeric',
          })}
        </div>
        <button
          onClick={() => changeMonth(1)}
          className="p-2 rounded-xl hover:bg-slate-100 text-slate-600"
        >
          <ChevronRight className="w-5 h-5" />
        </button>
      </div>

      {msg && (
        <div className="p-3 rounded-xl bg-emerald-50 border border-emerald-200 text-emerald-800 text-sm">
          {msg}
        </div>
      )}

      {/* Calendar Grid */}
      <div className="bg-white border border-slate-200 rounded-2xl p-4 shadow-sm">
        <div className="grid grid-cols-7 gap-1.5 text-center text-[11px] font-semibold text-slate-400 mb-2">
          {['Sun', 'Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat'].map((d) => (
            <div key={d}>{d}</div>
          ))}
        </div>

        <div className="grid grid-cols-7 gap-1.5">
          {Array.from({ length: firstDow }).map((_, i) => (
            <div key={`empty-${i}`} />
          ))}
          {Array.from({ length: daysInMonth }).map((_, idx) => {
            const day = idx + 1;
            const dateStr = `${month}-${String(day).padStart(2, '0')}`;
            const rec = recordMap.get(dateStr);
            const cls = rec
              ? STATUS_STYLE[rec.status] || 'bg-slate-50 text-slate-700 border-slate-200'
              : 'bg-white text-slate-600 border-slate-100';
            const isSelected = selectedDay === dateStr;

            return (
              <button
                key={dateStr}
                type="button"
                onClick={() => {
                  setSelectedDay(dateStr);
                  setShowRegForm(false);
                }}
                className={`p-2 rounded-xl border text-center transition ${cls} ${
                  isSelected ? 'ring-2 ring-emerald-600 font-bold' : 'hover:border-slate-400'
                }`}
              >
                <div className="text-sm font-semibold">{day}</div>
                <div className="text-[9px] font-bold truncate mt-0.5">
                  {rec ? rec.status.replace('_', ' ').slice(0, 6) : '·'}
                </div>
              </button>
            );
          })}
        </div>

        <div className="flex flex-wrap gap-2 mt-4 pt-3 border-t border-slate-100 text-[11px]">
          {Object.entries(STATUS_STYLE).map(([status, cls]) => (
            <span key={status} className={`px-2 py-0.5 rounded-full border ${cls}`}>
              {status.replace('_', ' ')}
            </span>
          ))}
        </div>
      </div>

      {/* Day Detail & 2-Tap Regularization */}
      {selectedDay && (
        <div className="bg-white border border-slate-200 rounded-2xl p-4 shadow-sm space-y-3">
          <div className="flex items-center justify-between">
            <div>
              <h3 className="font-bold text-slate-800">{selectedDay}</h3>
              <p className="text-xs text-slate-500">
                Status: <span className="font-semibold">{selectedRecord?.status || 'NO DATA'}</span>
                {selectedRecord?.lateByMinutes > 0 && ` · Late by ${selectedRecord.lateByMinutes}m`}
                {selectedRecord?.overtimeMinutes > 0 &&
                  ` · OT ${(selectedRecord.overtimeMinutes / 60).toFixed(1)}h`}
              </p>
            </div>
            <button
              type="button"
              onClick={() => setShowRegForm((v) => !v)}
              className="px-3 py-1.5 rounded-xl bg-emerald-600 text-white text-xs font-semibold hover:bg-emerald-700"
            >
              {showRegForm ? 'Cancel' : 'Regularize Missed Punch'}
            </button>
          </div>

          {selectedPunches.length > 0 ? (
            <div className="space-y-1.5">
              {selectedPunches.map((p) => (
                <div
                  key={p._id}
                  className="flex items-center justify-between text-xs px-3 py-2 rounded-lg bg-slate-50"
                >
                  <span className="inline-flex items-center gap-1.5 font-mono font-semibold">
                    <Clock className="w-3.5 h-3.5 text-emerald-600" />
                    {new Date(p.punchedAt).toLocaleTimeString('en-IN', {
                      hour: '2-digit',
                      minute: '2-digit',
                    })}
                  </span>
                  <span className="text-slate-500">{p.source}</span>
                  <span className="text-slate-500">{p.verifyMode}</span>
                </div>
              ))}
            </div>
          ) : (
            <p className="text-xs text-slate-500">No raw punches recorded on this date.</p>
          )}

          {showRegForm && (
            <form
              onSubmit={submitRegularization}
              className="p-3.5 rounded-xl bg-slate-50 border border-slate-200 space-y-3"
            >
              <div className="grid grid-cols-2 gap-3">
                <div>
                  <label className="block text-xs font-medium text-slate-600 mb-1">In Time</label>
                  <input
                    type="time"
                    value={regForm.inTime}
                    onChange={(e) => setRegForm({ ...regForm, inTime: e.target.value })}
                    className="w-full px-3 py-2 rounded-lg border border-slate-300 text-sm bg-white"
                  />
                </div>
                <div>
                  <label className="block text-xs font-medium text-slate-600 mb-1">Out Time</label>
                  <input
                    type="time"
                    value={regForm.outTime}
                    onChange={(e) => setRegForm({ ...regForm, outTime: e.target.value })}
                    className="w-full px-3 py-2 rounded-lg border border-slate-300 text-sm bg-white"
                  />
                </div>
              </div>
              <input
                type="text"
                required
                value={regForm.reason}
                onChange={(e) => setRegForm({ ...regForm, reason: e.target.value })}
                placeholder="Reason (e.g., Forgot biometric punch-out after client visit)"
                className="w-full px-3 py-2 rounded-lg border border-slate-300 text-sm bg-white"
              />
              <button
                type="submit"
                className="w-full py-2 rounded-xl bg-emerald-600 text-white text-sm font-semibold flex items-center justify-center gap-1.5 hover:bg-emerald-700"
              >
                <Send className="w-4 h-4" /> Submit Regularization
              </button>
            </form>
          )}
        </div>
      )}
    </div>
  );
}
