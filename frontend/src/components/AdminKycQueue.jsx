import React, { useEffect, useState } from 'react';
import {
  CheckCircle2,
  RotateCcw,
  XCircle,
  RefreshCw,
  FileText,
  ShieldAlert,
} from 'lucide-react';
import { apiRequest, assetUrl } from '../api';

const REASONS = [
  'Image blurry / unreadable',
  'Name mismatch with payroll record',
  'Document expired or invalid',
  'Wrong document type uploaded',
  'PAN / Bank details do not match',
];

export default function AdminKycQueue() {
  const [docs, setDocs] = useState([]);
  const [selectedId, setSelectedId] = useState(null);
  const [filter, setFilter] = useState('PENDING_QUEUE');
  const [reason, setReason] = useState(REASONS[0]);
  const [remarks, setRemarks] = useState('');
  const [busy, setBusy] = useState(false);
  const [msg, setMsg] = useState('');

  async function loadQueue(f = filter) {
    const res = await apiRequest(`/api/admin/kyc/pending?status=${f}`);
    const list = res.documents || [];
    setDocs(list);
    if (list.length > 0 && !list.some((d) => d._id === selectedId)) {
      setSelectedId(list[0]._id);
    } else if (list.length === 0) {
      setSelectedId(null);
    }
  }

  useEffect(() => {
    loadQueue(filter);
  }, [filter]);

  const selected = docs.find((d) => d._id === selectedId) || null;

  async function handleAction(status) {
    if (!selected) return;
    setBusy(true);
    setMsg('');
    try {
      await apiRequest(`/api/admin/kyc/${selected._id}/review`, {
        method: 'PATCH',
        body: {
          status,
          reason: status === 'APPROVED' ? '' : reason,
          remarks,
        },
      });
      setMsg(`Document marked as ${status.replace('_', ' ')}.`);
      setRemarks('');
      await loadQueue(filter);
    } catch (err) {
      setMsg(err.message);
    } finally {
      setBusy(false);
    }
  }

  async function handleRerunApi() {
    if (!selected) return;
    setBusy(true);
    setMsg('');
    try {
      const res = await apiRequest(`/api/admin/kyc/${selected._id}/rerun-api`, {
        method: 'POST',
      });
      setMsg(
        `API Re-check complete: ${res.document.status} (Score: ${
          res.document.apiVerification?.nameMatchScore ?? 0
        }%)`
      );
      await loadQueue(filter);
    } catch (err) {
      setMsg(err.message);
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="space-y-4 max-w-6xl mx-auto">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div>
          <h2 className="text-xl font-bold text-slate-800">Admin KYC Verification Queue</h2>
          <p className="text-xs text-slate-500">
            Side-by-side document preview and instant API verification review
          </p>
        </div>
        <div className="flex items-center gap-2">
          <select
            value={filter}
            onChange={(e) => setFilter(e.target.value)}
            className="px-3 py-2 rounded-xl border border-slate-300 bg-white text-xs font-semibold"
          >
            <option value="PENDING_QUEUE">Pending / Under Review</option>
            <option value="ALL">All KYC Documents</option>
            <option value="AUTO_VERIFIED">Auto-Verified</option>
            <option value="APPROVED">Approved</option>
            <option value="REUPLOAD_REQUIRED">Re-upload Requested</option>
          </select>
          <button
            onClick={() => loadQueue(filter)}
            className="p-2 rounded-xl bg-white border border-slate-200 text-slate-600 hover:bg-slate-50"
          >
            <RefreshCw className="w-4 h-4" />
          </button>
        </div>
      </div>

      {msg && (
        <div className="p-3 rounded-xl bg-emerald-50 border border-emerald-200 text-emerald-800 text-sm">
          {msg}
        </div>
      )}

      {/* Queue Selector Strip */}
      <div className="flex gap-2 overflow-x-auto pb-1">
        {docs.length === 0 ? (
          <div className="w-full p-6 text-center bg-white rounded-2xl border border-slate-200 text-sm text-slate-500">
            No KYC documents in this queue.
          </div>
        ) : (
          docs.map((d) => (
            <button
              key={d._id}
              onClick={() => setSelectedId(d._id)}
              className={`shrink-0 text-left px-3.5 py-2.5 rounded-xl border transition ${
                d._id === selectedId
                  ? 'bg-emerald-50 border-emerald-500 ring-1 ring-emerald-500'
                  : 'bg-white border-slate-200 hover:border-slate-300'
              }`}
            >
              <div className="font-bold text-xs text-slate-800">
                {d.userId?.name || 'Employee'} · {d.docType}
              </div>
              <div className="text-[11px] text-slate-500 font-mono">
                {d.docNumber} · {d.status}
              </div>
            </button>
          ))
        )}
      </div>

      {/* Side-by-Side Review Panel */}
      {selected && (
        <div className="grid grid-cols-1 lg:grid-cols-2 gap-4">
          {/* Left: Document Preview */}
          <div className="bg-white border border-slate-200 rounded-2xl p-4 shadow-sm flex flex-col">
            <div className="flex items-center justify-between mb-3">
              <span className="text-xs font-bold uppercase tracking-wider text-slate-500 flex items-center gap-1.5">
                <FileText className="w-4 h-4 text-emerald-600" />
                Uploaded Document Preview
              </span>
              <a
                href={assetUrl(selected.fileUrl)}
                target="_blank"
                rel="noreferrer"
                className="text-xs font-semibold text-emerald-700 hover:underline"
              >
                Open Full Size
              </a>
            </div>
            <div className="flex-1 min-h-[280px] rounded-xl bg-slate-100 border border-slate-200 overflow-hidden flex items-center justify-center p-2">
              {selected.mimeType === 'application/pdf' ? (
                <iframe
                  src={assetUrl(selected.fileUrl)}
                  title="KYC PDF Preview"
                  className="w-full h-80 rounded-lg"
                />
              ) : (
                <img
                  src={assetUrl(selected.fileUrl)}
                  alt="Uploaded KYC document"
                  className="max-h-80 w-auto object-contain rounded-lg"
                />
              )}
            </div>
          </div>

          {/* Right: API Match Details & 1-Click Actions */}
          <div className="bg-white border border-slate-200 rounded-2xl p-5 shadow-sm space-y-4">
            <div className="flex items-start justify-between gap-2">
              <div>
                <h3 className="font-bold text-lg text-slate-800">
                  {selected.userId?.name} ({selected.userId?.empCode})
                </h3>
                <p className="text-xs text-slate-500">
                  {selected.docType} · Masked Number:{' '}
                  <span className="font-mono font-bold text-slate-700">{selected.docNumber}</span>
                </p>
              </div>
              <span className="px-2.5 py-1 rounded-full text-xs font-bold bg-amber-100 text-amber-800">
                {selected.status}
              </span>
            </div>

            <div className="grid grid-cols-2 gap-2.5 text-xs">
              <div className="p-3 rounded-xl bg-slate-50">
                <div className="text-slate-400">Submitted Name</div>
                <div className="font-bold text-slate-800 mt-0.5">{selected.nameAsPerDoc}</div>
              </div>
              <div className="p-3 rounded-xl bg-slate-50">
                <div className="text-slate-400">API Verified Name</div>
                <div className="font-bold text-slate-800 mt-0.5">
                  {selected.apiVerification?.verifiedName || 'N/A'}
                </div>
              </div>
              <div className="p-3 rounded-xl bg-slate-50">
                <div className="text-slate-400">Name Match Score</div>
                <div
                  className={`font-extrabold text-base mt-0.5 ${
                    (selected.apiVerification?.nameMatchScore || 0) >= 85
                      ? 'text-emerald-700'
                      : 'text-amber-700'
                  }`}
                >
                  {selected.apiVerification?.nameMatchScore ?? 0}%
                </div>
              </div>
              <div className="p-3 rounded-xl bg-slate-50">
                <div className="text-slate-400">Provider / Ref ID</div>
                <div className="font-mono text-[11px] font-semibold text-slate-700 mt-0.5 truncate">
                  {selected.apiVerification?.provider || 'MANUAL'}
                  <br />
                  {selected.apiVerification?.referenceId || '--'}
                </div>
              </div>
            </div>

            {selected.apiVerification?.errorMessage && (
              <div className="p-2.5 rounded-xl bg-rose-50 border border-rose-200 text-xs text-rose-700 flex items-center gap-2">
                <ShieldAlert className="w-4 h-4 shrink-0" />
                {selected.apiVerification.errorMessage}
              </div>
            )}

            <div className="space-y-2 pt-2 border-t border-slate-100">
              <label className="block text-xs font-semibold text-slate-600">
                Reason (for Re-upload or Rejection)
              </label>
              <select
                value={reason}
                onChange={(e) => setReason(e.target.value)}
                className="w-full px-3 py-2 rounded-xl border border-slate-300 text-xs bg-white"
              >
                {REASONS.map((r) => (
                  <option key={r} value={r}>
                    {r}
                  </option>
                ))}
              </select>
              <input
                type="text"
                value={remarks}
                onChange={(e) => setRemarks(e.target.value)}
                placeholder="Optional admin remarks for employee..."
                className="w-full px-3 py-2 rounded-xl border border-slate-300 text-xs"
              />
            </div>

            <div className="grid grid-cols-2 gap-2 pt-1">
              <button
                type="button"
                disabled={busy}
                onClick={() => handleAction('APPROVED')}
                className="py-2.5 px-3 rounded-xl bg-emerald-600 hover:bg-emerald-700 text-white text-xs font-bold inline-flex items-center justify-center gap-1.5"
              >
                <CheckCircle2 className="w-4 h-4" /> Approve
              </button>
              <button
                type="button"
                disabled={busy}
                onClick={() => handleAction('REUPLOAD_REQUIRED')}
                className="py-2.5 px-3 rounded-xl bg-amber-500 hover:bg-amber-600 text-white text-xs font-bold inline-flex items-center justify-center gap-1.5"
              >
                <RotateCcw className="w-4 h-4" /> Request Re-upload
              </button>
              <button
                type="button"
                disabled={busy}
                onClick={() => handleAction('REJECTED')}
                className="py-2.5 px-3 rounded-xl bg-rose-600 hover:bg-rose-700 text-white text-xs font-bold inline-flex items-center justify-center gap-1.5"
              >
                <XCircle className="w-4 h-4" /> Reject
              </button>
              <button
                type="button"
                disabled={busy}
                onClick={handleRerunApi}
                className="py-2.5 px-3 rounded-xl border border-slate-300 hover:bg-slate-50 text-slate-700 text-xs font-bold inline-flex items-center justify-center gap-1.5"
              >
                <RefreshCw className={`w-4 h-4 ${busy ? 'animate-spin' : ''}`} /> Re-run API Check
              </button>
            </div>
          </div>
        </div>
      )}
    </div>
  );
}
