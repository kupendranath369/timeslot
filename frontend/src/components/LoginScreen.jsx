import React, { useState } from 'react';
import { Clock, ShieldCheck, Smartphone, ArrowRight, Sparkles } from 'lucide-react';
import { apiRequest, setToken } from '../api';

const DEMO_ACCOUNTS = [
  { label: 'Admin (Rajesh)', phone: '9876543210', role: 'ADMIN', badge: 'bg-emerald-100 text-emerald-800' },
  { label: 'Manager (Priya)', phone: '9876543211', role: 'MANAGER', badge: 'bg-sky-100 text-sky-800' },
  { label: 'Employee (Amit)', phone: '9876543212', role: 'EMPLOYEE', badge: 'bg-amber-100 text-amber-800' },
  { label: 'Employee (Sneha)', phone: '9876543213', role: 'EMPLOYEE', badge: 'bg-purple-100 text-purple-800' },
];

export default function LoginScreen({ onLogin }) {
  const [phone, setPhone] = useState('9876543210');
  const [otp, setOtp] = useState('123456');
  const [step, setStep] = useState('PHONE'); // PHONE | OTP
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState('');
  const [info, setInfo] = useState('');

  async function handleSendOtp(e) {
    e?.preventDefault();
    setError('');
    setInfo('');
    setLoading(true);
    try {
      const res = await apiRequest('/api/auth/send-otp', {
        method: 'POST',
        body: { phone },
      });
      setInfo(res.message);
      setStep('OTP');
    } catch (err) {
      setError(err.message);
    } finally {
      setLoading(false);
    }
  }

  async function handleVerifyOtp(e) {
    e?.preventDefault();
    setError('');
    setLoading(true);
    try {
      const res = await apiRequest('/api/auth/verify-otp', {
        method: 'POST',
        body: { phone, otp },
      });
      setToken(res.token);
      onLogin(res);
    } catch (err) {
      setError(err.message);
    } finally {
      setLoading(false);
    }
  }

  async function quickLogin(demoPhone) {
    setPhone(demoPhone);
    setOtp('123456');
    setError('');
    setLoading(true);
    try {
      const res = await apiRequest('/api/auth/verify-otp', {
        method: 'POST',
        body: { phone: demoPhone, otp: '123456' },
      });
      setToken(res.token);
      onLogin(res);
    } catch (err) {
      setError(err.message);
    } finally {
      setLoading(false);
    }
  }

  return (
    <div className="min-h-screen bg-gradient-to-br from-slate-900 via-slate-800 to-emerald-950 flex items-center justify-center p-4">
      <div className="w-full max-w-md bg-white rounded-2xl shadow-2xl overflow-hidden">
        <div className="bg-emerald-600 px-6 py-7 text-white">
          <div className="flex items-center gap-2.5 mb-2">
            <div className="h-10 w-10 rounded-xl bg-white/15 flex items-center justify-center">
              <Clock className="w-6 h-6 text-white" />
            </div>
            <div>
              <h1 className="text-2xl font-bold tracking-tight">TimeMark</h1>
              <p className="text-emerald-100 text-xs">
                Indian SME Attendance, Biometric &amp; KYC Suite
              </p>
            </div>
          </div>
        </div>

        <div className="p-6 space-y-5">
          {error && (
            <div className="p-3 rounded-xl bg-red-50 border border-red-200 text-red-700 text-sm">
              {error}
            </div>
          )}
          {info && (
            <div className="p-3 rounded-xl bg-emerald-50 border border-emerald-200 text-emerald-800 text-sm">
              {info}
            </div>
          )}

          {step === 'PHONE' ? (
            <form onSubmit={handleSendOtp} className="space-y-4">
              <div>
                <label className="block text-sm font-medium text-slate-700 mb-1.5">
                  Mobile Number
                </label>
                <div className="flex items-center border border-slate-300 rounded-xl overflow-hidden focus-within:ring-2 focus-within:ring-emerald-500">
                  <span className="px-3 py-3 bg-slate-100 text-slate-600 text-sm font-semibold border-r border-slate-200">
                    +91
                  </span>
                  <input
                    type="tel"
                    maxLength={10}
                    value={phone}
                    onChange={(e) => setPhone(e.target.value.replace(/\D/g, ''))}
                    placeholder="9876543210"
                    className="flex-1 px-3 py-3 text-base outline-none"
                    required
                  />
                </div>
              </div>
              <button
                type="submit"
                disabled={loading || phone.length !== 10}
                className="w-full py-3 px-4 bg-emerald-600 hover:bg-emerald-700 disabled:opacity-50 text-white font-semibold rounded-xl flex items-center justify-center gap-2 transition"
              >
                <Smartphone className="w-4 h-4" />
                {loading ? 'Sending OTP...' : 'Send 6-Digit OTP'}
                <ArrowRight className="w-4 h-4" />
              </button>
            </form>
          ) : (
            <form onSubmit={handleVerifyOtp} className="space-y-4">
              <div>
                <div className="flex items-center justify-between mb-1.5">
                  <label className="text-sm font-medium text-slate-700">
                    Enter 6-Digit OTP
                  </label>
                  <button
                    type="button"
                    onClick={() => setStep('PHONE')}
                    className="text-xs text-emerald-600 hover:underline"
                  >
                    Change +91-{phone}
                  </button>
                </div>
                <input
                  type="text"
                  maxLength={6}
                  value={otp}
                  onChange={(e) => setOtp(e.target.value.replace(/\D/g, ''))}
                  placeholder="123456"
                  className="w-full px-4 py-3 text-center text-2xl tracking-[0.5em] font-mono border border-slate-300 rounded-xl focus:ring-2 focus:ring-emerald-500 outline-none"
                  required
                />
                <p className="text-xs text-slate-500 mt-1.5">
                  Dev mode OTP is <span className="font-mono font-semibold">123456</span>
                </p>
              </div>
              <button
                type="submit"
                disabled={loading || otp.length !== 6}
                className="w-full py-3 px-4 bg-emerald-600 hover:bg-emerald-700 disabled:opacity-50 text-white font-semibold rounded-xl flex items-center justify-center gap-2 transition"
              >
                <ShieldCheck className="w-4 h-4" />
                {loading ? 'Verifying...' : 'Verify & Sign In'}
              </button>
            </form>
          )}

          <div className="pt-4 border-t border-slate-200">
            <div className="flex items-center gap-1.5 text-xs font-semibold text-slate-500 uppercase tracking-wider mb-3">
              <Sparkles className="w-3.5 h-3.5 text-emerald-600" />
              1-Tap Demo Accounts (Apex Precision Works)
            </div>
            <div className="grid grid-cols-2 gap-2">
              {DEMO_ACCOUNTS.map((acc) => (
                <button
                  key={acc.phone}
                  type="button"
                  disabled={loading}
                  onClick={() => quickLogin(acc.phone)}
                  className="text-left p-2.5 rounded-xl border border-slate-200 hover:border-emerald-400 hover:bg-emerald-50/50 transition"
                >
                  <div className="text-xs font-semibold text-slate-800 truncate">
                    {acc.label}
                  </div>
                  <div className="flex items-center justify-between mt-1">
                    <span className="text-[11px] font-mono text-slate-500">{acc.phone}</span>
                    <span className={`text-[10px] font-bold px-1.5 py-0.5 rounded ${acc.badge}`}>
                      {acc.role}
                    </span>
                  </div>
                </button>
              ))}
            </div>
          </div>
        </div>
      </div>
    </div>
  );
}
