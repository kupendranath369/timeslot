import React, { useEffect, useState } from 'react';
import {
  ShieldCheck,
  Upload,
  FileText,
  Printer,
  Share2,
  CheckCircle2,
  Clock,
  AlertTriangle,
  XCircle,
} from 'lucide-react';
import { apiRequest, assetUrl } from '../api';

const KYC_BADGE = {
  AUTO_VERIFIED: { label: 'Verified (Instant API)', cls: 'bg-emerald-100 text-emerald-800', icon: CheckCircle2 },
  APPROVED: { label: 'Verified (Admin Approved)', cls: 'bg-emerald-100 text-emerald-800', icon: CheckCircle2 },
  UNDER_REVIEW: { label: 'Under Review', cls: 'bg-amber-100 text-amber-800', icon: Clock },
  PENDING: { label: 'Pending Verification', cls: 'bg-slate-100 text-slate-700', icon: Clock },
  REUPLOAD_REQUIRED: { label: 'Re-upload Needed', cls: 'bg-orange-100 text-orange-800', icon: AlertTriangle },
  REJECTED: { label: 'Rejected', cls: 'bg-rose-100 text-rose-800', icon: XCircle },
};

function currentMonthStr() {
  const d = new Date();
  return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}`;
}

export default function ProfileKycView({ user, company, onRefreshMe }) {
  const [kycDocs, setKycDocs] = useState([]);
  const [kycMode, setKycMode] = useState('MOCK');
  const [payslipData, setPayslipData] = useState(null);
  const [month, setMonth] = useState(currentMonthStr());
  const [uploading, setUploading] = useState(false);
  const [feedback, setFeedback] = useState(null);

  const [form, setForm] = useState({
    docType: 'PAN',
    docNumber: '',
    nameAsPerDoc: user?.name || '',
    dob: '1995-01-15',
    ifsc: user?.kyc?.ifsc || '',
    consent: false,
    file: null,
  });

  async function loadKyc() {
    const res = await apiRequest('/api/kyc/my-documents');
    setKycDocs(res.documents || []);
    setKycMode(res.kycMode || 'MOCK');
  }

  async function loadPayslip(m) {
    const res = await apiRequest(`/api/payroll/my-payslip?month=${m}`);
    setPayslipData(res);
  }

  useEffect(() => {
    loadKyc();
  }, []);

  useEffect(() => {
    loadPayslip(month);
  }, [month]);

  async function handleKycUpload(e) {
    e.preventDefault();
    setFeedback(null);
    if (!form.file) {
      setFeedback({ type: 'error', text: 'Please select a JPG, PNG, or PDF file (max 5MB).' });
      return;
    }
    if (!form.consent) {
      setFeedback({ type: 'error', text: 'Please check the consent box before submitting.' });
      return;
    }

    setUploading(true);
    try {
      const fd = new FormData();
      fd.append('document', form.file);
      fd.append('docType', form.docType);
      fd.append('docNumber', form.docNumber);
      fd.append('nameAsPerDoc', form.nameAsPerDoc);
      fd.append('dob', form.dob);
      fd.append('ifsc', form.ifsc);
      fd.append('consent', 'Y');

      const res = await apiRequest('/api/kyc/upload', {
        method: 'POST',
        body: fd,
      });

      setFeedback({
        type: 'success',
        text:
          res.document.status === 'AUTO_VERIFIED'
            ? `Instant API Verification Passed! Match score: ${res.document.apiVerification?.nameMatchScore}%`
            : `Document uploaded and queued as ${res.document.status.replace('_', ' ')} for Admin review.`,
      });
      setForm({ ...form, docNumber: '', file: null, consent: false });
      await loadKyc();
      if (onRefreshMe) onRefreshMe();
    } catch (err) {
      setFeedback({ type: 'error', text: err.message });
    } finally {
      setUploading(false);
    }
  }

  function shareWhatsAppPayslip() {
    const p = payslipData?.payslip;
    if (!p) return;
    const text = [
      `*${payslipData.companyName} — Monthly Payslip (${month})*`,
      `Employee: ${p.name} (${p.empCode})`,
      `Payable Days: ${p.payableDays} / ${p.daysInMonth}`,
      `Present: ${p.present} | Half-Day: ${p.halfDay} | Leave: ${p.leave}`,
      `Overtime: ${p.overtimeHours} hrs (₹${p.overtimePay})`,
      `Advances: ₹${p.advances}`,
      `*Net Payable: ₹${p.netPay.toLocaleString('en-IN')}*`,
    ].join('\n');
    window.open(`https://wa.me/?text=${encodeURIComponent(text)}`, '_blank');
  }

  const p = payslipData?.payslip;

  return (
    <div className="space-y-5 max-w-4xl mx-auto">
      {/* Personal & Masked KYC Vault */}
      <div className="bg-white border border-slate-200 rounded-2xl p-5 shadow-sm">
        <div className="flex items-center justify-between mb-4">
          <div>
            <h2 className="text-lg font-bold text-slate-800">{user.name}</h2>
            <p className="text-xs text-slate-500">
              {user.empCode} · +91-{user.phone} · {user.role} · {company?.name}
            </p>
          </div>
          <span className="inline-flex items-center gap-1 px-2.5 py-1 rounded-full bg-emerald-50 text-emerald-700 text-xs font-semibold">
            <ShieldCheck className="w-4 h-4" /> KYC Vault
          </span>
        </div>

        <div className="grid grid-cols-2 sm:grid-cols-5 gap-3 text-xs">
          {[
            { label: 'PAN', value: user.kyc?.pan || 'Not Verified' },
            { label: 'Aadhaar', value: user.kyc?.aadhaar || 'Not Verified' },
            { label: 'UAN', value: user.kyc?.uan || 'Not Linked' },
            { label: 'Bank A/C', value: user.kyc?.bankAccount || 'Not Added' },
            { label: 'IFSC', value: user.kyc?.ifsc || '--' },
          ].map((item) => (
            <div key={item.label} className="p-3 rounded-xl bg-slate-50 border border-slate-100">
              <div className="text-slate-400 font-medium">{item.label}</div>
              <div className="font-mono font-bold text-slate-800 mt-1 truncate">{item.value}</div>
            </div>
          ))}
        </div>
      </div>

      {/* Employee KYC Document Upload & Instant Verification */}
      <div className="bg-white border border-slate-200 rounded-2xl p-5 shadow-sm space-y-4">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <div>
            <h3 className="font-bold text-slate-800 flex items-center gap-2">
              <Upload className="w-4 h-4 text-emerald-600" />
              Upload &amp; Verify KYC Document
            </h3>
            <p className="text-xs text-slate-500">
              Instant PAN/Bank verification (Mode: <span className="font-mono font-semibold">{kycMode}</span>) · Max 5MB JPG/PNG/PDF
            </p>
          </div>
        </div>

        {feedback && (
          <div
            className={`p-3 rounded-xl border text-sm ${
              feedback.type === 'success'
                ? 'bg-emerald-50 border-emerald-200 text-emerald-800'
                : 'bg-rose-50 border-rose-200 text-rose-800'
            }`}
          >
            {feedback.text}
          </div>
        )}

        <form onSubmit={handleKycUpload} className="grid grid-cols-1 sm:grid-cols-2 gap-3">
          <div>
            <label className="block text-xs font-semibold text-slate-600 mb-1">Document Type</label>
            <select
              value={form.docType}
              onChange={(e) => setForm({ ...form, docType: e.target.value })}
              className="w-full px-3 py-2.5 rounded-xl border border-slate-300 text-sm bg-white"
            >
              <option value="PAN">PAN Card (Instant API Verify)</option>
              <option value="AADHAAR">Aadhaar Card</option>
              <option value="BANK_PASSBOOK">Bank Passbook / Cancelled Cheque</option>
              <option value="ADDRESS_PROOF">Address Proof</option>
            </select>
          </div>

          <div>
            <label className="block text-xs font-semibold text-slate-600 mb-1">
              Document Number
            </label>
            <input
              type="text"
              required
              value={form.docNumber}
              onChange={(e) => setForm({ ...form, docNumber: e.target.value.toUpperCase() })}
              placeholder={
                form.docType === 'PAN'
                  ? 'ABCDE1234F (or ZZZPS9876K to test review)'
                  : form.docType === 'AADHAAR'
                  ? '12-digit Aadhaar number'
                  : 'Account / Document Number'
              }
              className="w-full px-3 py-2.5 rounded-xl border border-slate-300 text-sm font-mono"
            />
          </div>

          <div>
            <label className="block text-xs font-semibold text-slate-600 mb-1">
              Name as per Document
            </label>
            <input
              type="text"
              required
              value={form.nameAsPerDoc}
              onChange={(e) => setForm({ ...form, nameAsPerDoc: e.target.value })}
              className="w-full px-3 py-2.5 rounded-xl border border-slate-300 text-sm"
            />
          </div>

          {form.docType === 'BANK_PASSBOOK' ? (
            <div>
              <label className="block text-xs font-semibold text-slate-600 mb-1">IFSC Code</label>
              <input
                type="text"
                value={form.ifsc}
                onChange={(e) => setForm({ ...form, ifsc: e.target.value.toUpperCase() })}
                placeholder="HDFC0001245"
                className="w-full px-3 py-2.5 rounded-xl border border-slate-300 text-sm font-mono"
              />
            </div>
          ) : (
            <div>
              <label className="block text-xs font-semibold text-slate-600 mb-1">
                Date of Birth
              </label>
              <input
                type="date"
                value={form.dob}
                onChange={(e) => setForm({ ...form, dob: e.target.value })}
                className="w-full px-3 py-2.5 rounded-xl border border-slate-300 text-sm"
              />
            </div>
          )}

          <div className="sm:col-span-2">
            <label className="block text-xs font-semibold text-slate-600 mb-1">
              Upload Document Photo / PDF (Max 5MB)
            </label>
            <input
              type="file"
              accept=".jpg,.jpeg,.png,.pdf"
              onChange={(e) => setForm({ ...form, file: e.target.files?.[0] || null })}
              className="w-full text-sm text-slate-600 file:mr-3 file:py-2 file:px-4 file:rounded-xl file:border-0 file:text-xs file:font-semibold file:bg-emerald-50 file:text-emerald-700 hover:file:bg-emerald-100"
            />
          </div>

          <label className="sm:col-span-2 flex items-start gap-2.5 p-3 rounded-xl bg-slate-50 border border-slate-200 text-xs text-slate-700 cursor-pointer">
            <input
              type="checkbox"
              checked={form.consent}
              onChange={(e) => setForm({ ...form, consent: e.target.checked })}
              className="mt-0.5 rounded text-emerald-600"
            />
            <span>
              I give explicit consent (<code>consent: &quot;Y&quot;</code>) to {company?.name || 'my employer'} to verify my KYC document via statutory verification APIs for payroll &amp; EPF/ESIC compliance.
            </span>
          </label>

          <div className="sm:col-span-2">
            <button
              type="submit"
              disabled={uploading}
              className="w-full sm:w-auto px-5 py-2.5 rounded-xl bg-emerald-600 hover:bg-emerald-700 disabled:opacity-50 text-white text-sm font-semibold inline-flex items-center justify-center gap-2"
            >
              <ShieldCheck className="w-4 h-4" />
              {uploading ? 'Verifying Document...' : 'Upload & Verify Now'}
            </button>
          </div>
        </form>

        {/* Uploaded KYC Status List */}
        <div className="pt-3 border-t border-slate-100 space-y-2.5">
          <h4 className="text-xs font-bold uppercase tracking-wider text-slate-400">
            My Submitted KYC Documents
          </h4>
          {kycDocs.length === 0 ? (
            <p className="text-xs text-slate-500">No KYC documents uploaded yet.</p>
          ) : (
            kycDocs.map((doc) => {
              const badge = KYC_BADGE[doc.status] || KYC_BADGE.PENDING;
              const Icon = badge.icon;
              return (
                <div
                  key={doc._id}
                  className="p-3.5 rounded-xl border border-slate-200 flex flex-col sm:flex-row sm:items-center justify-between gap-3"
                >
                  <div className="space-y-1">
                    <div className="flex items-center gap-2">
                      <FileText className="w-4 h-4 text-slate-400" />
                      <span className="font-bold text-sm text-slate-800">{doc.docType}</span>
                      <span className="font-mono text-xs text-slate-600">{doc.docNumber}</span>
                    </div>
                    <div className="text-xs text-slate-500">
                      Name: {doc.nameAsPerDoc}
                      {doc.apiVerification?.nameMatchScore > 0 &&
                        ` · API Name Match: ${doc.apiVerification.nameMatchScore}%`}
                    </div>
                    {doc.adminAction?.reason && (
                      <div className="text-xs text-rose-700 bg-rose-50 px-2.5 py-1 rounded-lg inline-block">
                        Admin Note: <strong>{doc.adminAction.reason}</strong>
                        {doc.adminAction.remarks ? ` — ${doc.adminAction.remarks}` : ''}
                      </div>
                    )}
                  </div>
                  <div className="flex items-center gap-2">
                    <a
                      href={assetUrl(doc.fileUrl)}
                      target="_blank"
                      rel="noreferrer"
                      className="text-xs text-emerald-700 hover:underline font-medium"
                    >
                      View File
                    </a>
                    <span
                      className={`inline-flex items-center gap-1 px-2.5 py-1 rounded-full text-xs font-bold ${badge.cls}`}
                    >
                      <Icon className="w-3.5 h-3.5" />
                      {badge.label}
                    </span>
                  </div>
                </div>
              );
            })
          )}
        </div>
      </div>

      {/* Printable & WhatsApp-Shareable Monthly Payslip */}
      <div className="bg-white border border-slate-200 rounded-2xl p-5 shadow-sm">
        <div className="flex flex-wrap items-center justify-between gap-2 mb-4 no-print">
          <h3 className="font-bold text-slate-800">Monthly Payslip</h3>
          <div className="flex items-center gap-2">
            <input
              type="month"
              value={month}
              onChange={(e) => setMonth(e.target.value)}
              className="px-3 py-1.5 rounded-xl border border-slate-300 text-xs"
            />
            <button
              onClick={() => window.print()}
              className="inline-flex items-center gap-1 px-3 py-1.5 rounded-xl border border-slate-200 text-xs font-semibold text-slate-700 hover:bg-slate-50"
            >
              <Printer className="w-3.5 h-3.5" /> Print
            </button>
            <button
              onClick={shareWhatsAppPayslip}
              className="inline-flex items-center gap-1 px-3 py-1.5 rounded-xl bg-emerald-600 text-white text-xs font-semibold hover:bg-emerald-700"
            >
              <Share2 className="w-3.5 h-3.5" /> WhatsApp
            </button>
          </div>
        </div>

        {p ? (
          <div className="border border-slate-200 rounded-xl p-4 space-y-3 text-sm">
            <div className="flex justify-between border-b border-slate-100 pb-2">
              <div>
                <div className="font-bold text-slate-900">{payslipData.companyName}</div>
                <div className="text-xs text-slate-500">Payslip for {month}</div>
              </div>
              <div className="text-right text-xs text-slate-600">
                <div className="font-semibold">{p.name}</div>
                <div>{p.empCode} · {p.salaryType}</div>
              </div>
            </div>
            <div className="grid grid-cols-2 sm:grid-cols-4 gap-2 text-xs">
              <div className="p-2.5 bg-slate-50 rounded-lg">
                <div className="text-slate-400">Payable Days</div>
                <div className="font-bold text-slate-800 text-base">{p.payableDays} / {p.daysInMonth}</div>
              </div>
              <div className="p-2.5 bg-slate-50 rounded-lg">
                <div className="text-slate-400">Overtime Pay</div>
                <div className="font-bold text-emerald-700 text-base">₹{p.overtimePay.toLocaleString('en-IN')}</div>
              </div>
              <div className="p-2.5 bg-slate-50 rounded-lg">
                <div className="text-slate-400">Advances / Late Ded.</div>
                <div className="font-bold text-rose-700 text-base">
                  -₹{(p.advances + p.lateDeductionAmount).toLocaleString('en-IN')}
                </div>
              </div>
              <div className="p-2.5 bg-emerald-50 rounded-lg border border-emerald-200">
                <div className="text-emerald-700">Net Payable</div>
                <div className="font-extrabold text-emerald-800 text-base">
                  ₹{p.netPay.toLocaleString('en-IN')}
                </div>
              </div>
            </div>
          </div>
        ) : (
          <p className="text-xs text-slate-500">Loading payslip...</p>
        )}
      </div>
    </div>
  );
}
