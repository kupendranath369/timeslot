import React, { useEffect, useState } from 'react';
import {
  Users,
  Clock,
  Cpu,
  FileSpreadsheet,
  Plus,
  Upload,
  Zap,
  Download,
  Moon,
  Sun,
  Trash2,
} from 'lucide-react';
import { apiRequest, downloadPayrollExcel } from '../api';

function currentMonthStr() {
  const d = new Date();
  return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}`;
}

export default function AdminSetup({ company }) {
  const [tab, setTab] = useState('EMPLOYEES');
  const [employees, setEmployees] = useState([]);
  const [shifts, setShifts] = useState([]);
  const [devices, setDevices] = useState([]);
  const [payroll, setPayroll] = useState(null);
  const [month, setMonth] = useState(currentMonthStr());
  const [msg, setMsg] = useState('');

  // Employee modal state
  const [showEmpModal, setShowEmpModal] = useState(false);
  const [editingEmp, setEditingEmp] = useState(null);
  const [empForm, setEmpForm] = useState({
    empCode: '',
    biometricEnrollId: '',
    name: '',
    phone: '',
    role: 'EMPLOYEE',
    branchId: '',
    shiftId: '',
    salaryType: 'MONTHLY',
    baseAmount: 20000,
    overtimeHourlyRate: 150,
  });

  // Bulk CSV state
  const [showBulkModal, setShowBulkModal] = useState(false);
  const [csvText, setCsvText] = useState(
    'empCode,biometricEnrollId,name,phone,role,salaryType,baseAmount,overtimeHourlyRate\nAPX008,108,Rohan Sawant,9876543217,EMPLOYEE,MONTHLY,21000,150'
  );

  // Shift form state
  const [shiftForm, setShiftForm] = useState({
    name: '',
    startTime: '09:00',
    endTime: '18:00',
    isNightShift: false,
    graceMinutes: 15,
    halfDayThresholdHours: 4,
    fullDayThresholdHours: 8,
  });

  // Device form + simulator state
  const [deviceForm, setDeviceForm] = useState({
    name: '',
    serialNumber: '',
    brand: 'ESSL',
    branchId: '',
  });
  const [simEnrollId, setSimEnrollId] = useState('103');

  async function loadAll() {
    const [empRes, shiftRes, devRes] = await Promise.all([
      apiRequest('/api/employees'),
      apiRequest('/api/shifts'),
      apiRequest('/api/devices'),
    ]);
    setEmployees(empRes.employees || []);
    setShifts(shiftRes.shifts || []);
    setDevices(devRes.devices || []);
  }

  async function loadPayroll(m = month) {
    const res = await apiRequest(`/api/payroll/preview?month=${m}`);
    setPayroll(res);
  }

  useEffect(() => {
    loadAll();
  }, []);

  useEffect(() => {
    if (tab === 'PAYROLL') loadPayroll(month);
  }, [tab, month]);

  function openNewEmp() {
    setEditingEmp(null);
    setEmpForm({
      empCode: `APX0${employees.length + 1}`,
      biometricEnrollId: String(101 + employees.length),
      name: '',
      phone: '',
      role: 'EMPLOYEE',
      branchId: company?.branches?.[0]?.branchId || '',
      shiftId: shifts[0]?._id || '',
      salaryType: 'MONTHLY',
      baseAmount: 20000,
      overtimeHourlyRate: 150,
    });
    setShowEmpModal(true);
  }

  function openEditEmp(emp) {
    setEditingEmp(emp);
    setEmpForm({
      empCode: emp.empCode,
      biometricEnrollId: emp.biometricEnrollId || '',
      name: emp.name,
      phone: emp.phone,
      role: emp.role,
      branchId: emp.branchId || '',
      shiftId: emp.shiftId?._id || emp.shiftId || '',
      salaryType: emp.salary?.type || 'MONTHLY',
      baseAmount: emp.salary?.baseAmount || 20000,
      overtimeHourlyRate: emp.salary?.overtimeHourlyRate || 150,
    });
    setShowEmpModal(true);
  }

  async function saveEmployee(e) {
    e.preventDefault();
    setMsg('');
    const payload = {
      empCode: empForm.empCode,
      biometricEnrollId: empForm.biometricEnrollId,
      name: empForm.name,
      phone: empForm.phone,
      role: empForm.role,
      branchId: empForm.branchId,
      shiftId: empForm.shiftId || null,
      salary: {
        type: empForm.salaryType,
        baseAmount: Number(empForm.baseAmount),
        overtimeHourlyRate: Number(empForm.overtimeHourlyRate),
      },
    };
    try {
      if (editingEmp) {
        await apiRequest(`/api/employees/${editingEmp._id}`, {
          method: 'PUT',
          body: payload,
        });
        setMsg(`Updated ${empForm.name}`);
      } else {
        await apiRequest('/api/employees', {
          method: 'POST',
          body: payload,
        });
        setMsg(`Added ${empForm.name}`);
      }
      setShowEmpModal(false);
      await loadAll();
    } catch (err) {
      setMsg(err.message);
    }
  }

  async function handleBulkImport(e) {
    e.preventDefault();
    try {
      const res = await apiRequest('/api/employees/bulk-import', {
        method: 'POST',
        body: { csvText },
      });
      setMsg(`Bulk import complete: ${res.created} added, ${res.skipped} skipped.`);
      setShowBulkModal(false);
      await loadAll();
    } catch (err) {
      setMsg(err.message);
    }
  }

  async function createShift(e) {
    e.preventDefault();
    try {
      await apiRequest('/api/shifts', { method: 'POST', body: shiftForm });
      setMsg(`Shift "${shiftForm.name}" created.`);
      setShiftForm({
        name: '',
        startTime: '09:00',
        endTime: '18:00',
        isNightShift: false,
        graceMinutes: 15,
        halfDayThresholdHours: 4,
        fullDayThresholdHours: 8,
      });
      await loadAll();
    } catch (err) {
      setMsg(err.message);
    }
  }

  async function createDevice(e) {
    e.preventDefault();
    try {
      await apiRequest('/api/devices', { method: 'POST', body: deviceForm });
      setMsg(`Biometric device ${deviceForm.serialNumber} registered.`);
      setDeviceForm({ name: '', serialNumber: '', brand: 'ESSL', branchId: '' });
      await loadAll();
    } catch (err) {
      setMsg(err.message);
    }
  }

  async function simulatePunch(serialNumber) {
    try {
      const res = await apiRequest('/api/devices/simulate-punch', {
        method: 'POST',
        body: {
          serialNumber,
          biometricEnrollId: simEnrollId,
          verifyMode: 'FINGERPRINT',
        },
      });
      setMsg(
        res.mappedEmployee
          ? `Simulated ADMS punch for ${res.mappedEmployee.name} (Enroll #${simEnrollId}) on ${serialNumber}!`
          : `Simulated punch saved (unmapped Enroll #${simEnrollId}).`
      );
      await loadAll();
    } catch (err) {
      setMsg(err.message);
    }
  }

  const tabs = [
    { id: 'EMPLOYEES', label: 'Employees', icon: Users },
    { id: 'SHIFTS', label: 'Shifts', icon: Clock },
    { id: 'DEVICES', label: 'Biometric Devices', icon: Cpu },
    { id: 'PAYROLL', label: 'Payroll & Export', icon: FileSpreadsheet },
  ];

  return (
    <div className="space-y-4 max-w-6xl mx-auto">
      <div className="flex flex-wrap gap-2">
        {tabs.map((t) => {
          const Icon = t.icon;
          return (
            <button
              key={t.id}
              onClick={() => setTab(t.id)}
              className={`inline-flex items-center gap-1.5 px-4 py-2 rounded-xl text-xs font-bold transition ${
                tab === t.id
                  ? 'bg-emerald-600 text-white shadow-sm'
                  : 'bg-white text-slate-600 border border-slate-200 hover:bg-slate-50'
              }`}
            >
              <Icon className="w-4 h-4" />
              {t.label}
            </button>
          );
        })}
      </div>

      {msg && (
        <div className="p-3 rounded-xl bg-emerald-50 border border-emerald-200 text-emerald-800 text-sm">
          {msg}
        </div>
      )}

      {/* EMPLOYEES TAB */}
      {tab === 'EMPLOYEES' && (
        <div className="bg-white border border-slate-200 rounded-2xl p-4 shadow-sm space-y-4">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <h3 className="font-bold text-slate-800">Employee Directory ({employees.length})</h3>
            <div className="flex gap-2">
              <button
                onClick={() => setShowBulkModal(true)}
                className="inline-flex items-center gap-1.5 px-3 py-2 rounded-xl border border-slate-200 text-xs font-semibold text-slate-700 hover:bg-slate-50"
              >
                <Upload className="w-3.5 h-3.5" /> Bulk CSV Upload
              </button>
              <button
                onClick={openNewEmp}
                className="inline-flex items-center gap-1.5 px-3 py-2 rounded-xl bg-emerald-600 text-white text-xs font-semibold hover:bg-emerald-700"
              >
                <Plus className="w-3.5 h-3.5" /> Add Employee
              </button>
            </div>
          </div>

          <div className="overflow-x-auto">
            <table className="w-full text-left text-xs">
              <thead>
                <tr className="border-b border-slate-100 text-slate-400">
                  <th className="py-2 pr-3">Code / Enroll</th>
                  <th className="py-2 pr-3">Name &amp; Phone</th>
                  <th className="py-2 pr-3">Role</th>
                  <th className="py-2 pr-3">Shift</th>
                  <th className="py-2 pr-3">Salary</th>
                  <th className="py-2">Action</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-100">
                {employees.map((emp) => (
                  <tr key={emp._id}>
                    <td className="py-2.5 pr-3 font-mono">
                      <div className="font-bold text-slate-800">{emp.empCode}</div>
                      <div className="text-[11px] text-slate-400">Bio #{emp.biometricEnrollId}</div>
                    </td>
                    <td className="py-2.5 pr-3">
                      <div className="font-semibold text-slate-800">{emp.name}</div>
                      <div className="text-[11px] text-slate-500">+91-{emp.phone}</div>
                    </td>
                    <td className="py-2.5 pr-3">
                      <span className="px-2 py-0.5 rounded bg-slate-100 font-semibold text-slate-700">
                        {emp.role}
                      </span>
                    </td>
                    <td className="py-2.5 pr-3 text-slate-600">
                      {emp.shiftId?.name || 'Unassigned'}
                    </td>
                    <td className="py-2.5 pr-3 font-mono text-slate-700">
                      ₹{Number(emp.salary?.baseAmount || 0).toLocaleString('en-IN')}{' '}
                      <span className="text-[10px] text-slate-400">({emp.salary?.type})</span>
                    </td>
                    <td className="py-2.5">
                      <button
                        onClick={() => openEditEmp(emp)}
                        className="text-emerald-700 font-semibold hover:underline"
                      >
                        Edit
                      </button>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </div>
      )}

      {/* SHIFTS TAB */}
      {tab === 'SHIFTS' && (
        <div className="grid grid-cols-1 lg:grid-cols-2 gap-4">
          <div className="bg-white border border-slate-200 rounded-2xl p-4 shadow-sm space-y-3">
            <h3 className="font-bold text-slate-800 text-sm">Configured Shifts ({shifts.length})</h3>
            {shifts.map((s) => (
              <div
                key={s._id}
                className="p-3.5 rounded-xl border border-slate-200 flex items-center justify-between"
              >
                <div>
                  <div className="font-bold text-slate-800 flex items-center gap-1.5 text-sm">
                    {s.isNightShift ? (
                      <Moon className="w-4 h-4 text-indigo-600" />
                    ) : (
                      <Sun className="w-4 h-4 text-amber-500" />
                    )}
                    {s.name}
                  </div>
                  <div className="text-xs text-slate-500 mt-0.5">
                    {s.startTime} – {s.endTime} · Grace {s.graceMinutes}m · Full{' '}
                    {s.fullDayThresholdHours}h / Half {s.halfDayThresholdHours}h
                  </div>
                </div>
                <button
                  onClick={async () => {
                    await apiRequest(`/api/shifts/${s._id}`, { method: 'DELETE' });
                    loadAll();
                  }}
                  className="p-1.5 text-slate-400 hover:text-rose-600"
                >
                  <Trash2 className="w-4 h-4" />
                </button>
              </div>
            ))}
          </div>

          <form
            onSubmit={createShift}
            className="bg-white border border-slate-200 rounded-2xl p-4 shadow-sm space-y-3"
          >
            <h3 className="font-bold text-slate-800 text-sm">Create New Shift</h3>
            <input
              type="text"
              required
              placeholder="Shift Name (e.g., Afternoon Shift)"
              value={shiftForm.name}
              onChange={(e) => setShiftForm({ ...shiftForm, name: e.target.value })}
              className="w-full px-3 py-2 rounded-xl border border-slate-300 text-sm"
            />
            <div className="grid grid-cols-2 gap-3">
              <div>
                <label className="text-xs text-slate-500">Start Time</label>
                <input
                  type="time"
                  value={shiftForm.startTime}
                  onChange={(e) => setShiftForm({ ...shiftForm, startTime: e.target.value })}
                  className="w-full px-3 py-2 rounded-xl border border-slate-300 text-sm"
                />
              </div>
              <div>
                <label className="text-xs text-slate-500">End Time</label>
                <input
                  type="time"
                  value={shiftForm.endTime}
                  onChange={(e) => setShiftForm({ ...shiftForm, endTime: e.target.value })}
                  className="w-full px-3 py-2 rounded-xl border border-slate-300 text-sm"
                />
              </div>
            </div>
            <div className="grid grid-cols-3 gap-2">
              <div>
                <label className="text-xs text-slate-500">Grace (min)</label>
                <input
                  type="number"
                  value={shiftForm.graceMinutes}
                  onChange={(e) => setShiftForm({ ...shiftForm, graceMinutes: Number(e.target.value) })}
                  className="w-full px-3 py-2 rounded-xl border border-slate-300 text-sm"
                />
              </div>
              <div>
                <label className="text-xs text-slate-500">Half-Day (h)</label>
                <input
                  type="number"
                  value={shiftForm.halfDayThresholdHours}
                  onChange={(e) =>
                    setShiftForm({ ...shiftForm, halfDayThresholdHours: Number(e.target.value) })
                  }
                  className="w-full px-3 py-2 rounded-xl border border-slate-300 text-sm"
                />
              </div>
              <div>
                <label className="text-xs text-slate-500">Full-Day (h)</label>
                <input
                  type="number"
                  value={shiftForm.fullDayThresholdHours}
                  onChange={(e) =>
                    setShiftForm({ ...shiftForm, fullDayThresholdHours: Number(e.target.value) })
                  }
                  className="w-full px-3 py-2 rounded-xl border border-slate-300 text-sm"
                />
              </div>
            </div>
            <label className="flex items-center gap-2 text-sm text-slate-700">
              <input
                type="checkbox"
                checked={shiftForm.isNightShift}
                onChange={(e) => setShiftForm({ ...shiftForm, isNightShift: e.target.checked })}
                className="rounded text-emerald-600"
              />
              Night Shift (crosses midnight)
            </label>
            <button
              type="submit"
              className="w-full py-2.5 rounded-xl bg-emerald-600 text-white text-sm font-semibold hover:bg-emerald-700"
            >
              Add Shift
            </button>
          </form>
        </div>
      )}

      {/* BIOMETRIC DEVICES TAB */}
      {tab === 'DEVICES' && (
        <div className="grid grid-cols-1 lg:grid-cols-2 gap-4">
          <div className="bg-white border border-slate-200 rounded-2xl p-4 shadow-sm space-y-3">
            <div className="flex items-center justify-between">
              <h3 className="font-bold text-slate-800 text-sm">
                ADMS Biometric Terminals ({devices.length})
              </h3>
              <select
                value={simEnrollId}
                onChange={(e) => setSimEnrollId(e.target.value)}
                className="px-2.5 py-1.5 rounded-lg border border-slate-300 text-xs"
              >
                {employees.map((emp) => (
                  <option key={emp._id} value={emp.biometricEnrollId}>
                    Sim: {emp.name} (#{emp.biometricEnrollId})
                  </option>
                ))}
              </select>
            </div>

            {devices.map((d) => (
              <div
                key={d._id}
                className="p-3.5 rounded-xl border border-slate-200 space-y-2.5"
              >
                <div className="flex items-center justify-between">
                  <div>
                    <div className="font-bold text-sm text-slate-800">{d.name}</div>
                    <div className="text-xs font-mono text-slate-500">
                      SN: {d.serialNumber} · {d.brand}
                    </div>
                  </div>
                  <span
                    className={`px-2.5 py-0.5 rounded-full text-[11px] font-bold ${
                      d.status === 'ONLINE'
                        ? 'bg-emerald-100 text-emerald-800'
                        : 'bg-slate-100 text-slate-500'
                    }`}
                  >
                    {d.status}
                  </span>
                </div>
                <div className="flex items-center justify-between text-[11px] text-slate-500">
                  <span>
                    Last Heartbeat:{' '}
                    {d.lastHeartbeatAt
                      ? new Date(d.lastHeartbeatAt).toLocaleString('en-IN')
                      : 'Never'}
                  </span>
                  <button
                    onClick={() => simulatePunch(d.serialNumber)}
                    className="inline-flex items-center gap-1 px-3 py-1.5 rounded-lg bg-emerald-600 text-white font-semibold hover:bg-emerald-700"
                  >
                    <Zap className="w-3.5 h-3.5" /> Simulate Biometric Punch
                  </button>
                </div>
              </div>
            ))}
          </div>

          <form
            onSubmit={createDevice}
            className="bg-white border border-slate-200 rounded-2xl p-4 shadow-sm space-y-3"
          >
            <h3 className="font-bold text-slate-800 text-sm">Register eSSL / ZKTeco Terminal</h3>
            <p className="text-xs text-slate-500">
              Point your terminal&apos;s ADMS Server URL to{' '}
              <code className="bg-slate-100 px-1.5 py-0.5 rounded">/iclock/cdata</code> — zero PC software needed.
            </p>
            <input
              type="text"
              required
              placeholder="Terminal Name (e.g., Shopfloor Gate 2)"
              value={deviceForm.name}
              onChange={(e) => setDeviceForm({ ...deviceForm, name: e.target.value })}
              className="w-full px-3 py-2 rounded-xl border border-slate-300 text-sm"
            />
            <input
              type="text"
              required
              placeholder="Serial Number (e.g., ESSL-APX-202602)"
              value={deviceForm.serialNumber}
              onChange={(e) => setDeviceForm({ ...deviceForm, serialNumber: e.target.value })}
              className="w-full px-3 py-2 rounded-xl border border-slate-300 text-sm font-mono"
            />
            <select
              value={deviceForm.brand}
              onChange={(e) => setDeviceForm({ ...deviceForm, brand: e.target.value })}
              className="w-full px-3 py-2 rounded-xl border border-slate-300 text-sm bg-white"
            >
              <option value="ESSL">eSSL</option>
              <option value="ZKTECO">ZKTeco</option>
              <option value="BIOMAX">BioMax</option>
            </select>
            <button
              type="submit"
              className="w-full py-2.5 rounded-xl bg-emerald-600 text-white text-sm font-semibold hover:bg-emerald-700"
            >
              Add Biometric Terminal
            </button>
          </form>
        </div>
      )}

      {/* PAYROLL & CA EXPORT TAB */}
      {tab === 'PAYROLL' && (
        <div className="bg-white border border-slate-200 rounded-2xl p-4 shadow-sm space-y-4">
          <div className="flex flex-wrap items-center justify-between gap-3">
            <div>
              <h3 className="font-bold text-slate-800">CA-Ready Monthly Muster Roll</h3>
              <p className="text-xs text-slate-500">
                Includes Payable Days, Overtime, Late Deductions, and Advances
              </p>
            </div>
            <div className="flex items-center gap-2">
              <input
                type="month"
                value={month}
                onChange={(e) => setMonth(e.target.value)}
                className="px-3 py-2 rounded-xl border border-slate-300 text-xs font-semibold"
              />
              <button
                onClick={() => downloadPayrollExcel(month)}
                className="inline-flex items-center gap-1.5 px-4 py-2 rounded-xl bg-emerald-600 hover:bg-emerald-700 text-white text-xs font-bold"
              >
                <Download className="w-4 h-4" /> Download CA Excel Muster Roll
              </button>
            </div>
          </div>

          <div className="overflow-x-auto">
            <table className="w-full text-left text-xs">
              <thead>
                <tr className="border-b border-slate-100 text-slate-400">
                  <th className="py-2 pr-2">Employee</th>
                  <th className="py-2 pr-2">Present</th>
                  <th className="py-2 pr-2">Half/Leave</th>
                  <th className="py-2 pr-2">Payable Days</th>
                  <th className="py-2 pr-2">OT (Hrs)</th>
                  <th className="py-2 pr-2">Advances</th>
                  <th className="py-2 text-right">Net Pay (₹)</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-100">
                {(payroll?.rows || []).map((r) => (
                  <tr key={r.userId}>
                    <td className="py-2.5 pr-2">
                      <div className="font-semibold text-slate-800">{r.name}</div>
                      <div className="text-[11px] text-slate-400">{r.empCode}</div>
                    </td>
                    <td className="py-2.5 pr-2">{r.present}</td>
                    <td className="py-2.5 pr-2">
                      {r.halfDay} / {r.leave}
                    </td>
                    <td className="py-2.5 pr-2 font-bold text-slate-800">
                      {r.payableDays} / {r.daysInMonth}
                    </td>
                    <td className="py-2.5 pr-2">{r.overtimeHours}h</td>
                    <td className="py-2.5 pr-2 text-rose-600">
                      ₹{r.advances.toLocaleString('en-IN')}
                    </td>
                    <td className="py-2.5 text-right font-extrabold text-emerald-700">
                      ₹{r.netPay.toLocaleString('en-IN')}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </div>
      )}

      {/* ADD / EDIT EMPLOYEE MODAL */}
      {showEmpModal && (
        <div className="fixed inset-0 bg-slate-900/50 z-50 flex items-center justify-center p-4">
          <div className="bg-white rounded-2xl w-full max-w-lg p-5 space-y-4 shadow-xl max-h-[90vh] overflow-y-auto">
            <h3 className="text-lg font-bold text-slate-800">
              {editingEmp ? 'Edit Employee' : 'Add Employee'}
            </h3>
            <form onSubmit={saveEmployee} className="grid grid-cols-2 gap-3 text-sm">
              <div>
                <label className="text-xs text-slate-500">Emp Code</label>
                <input
                  required
                  value={empForm.empCode}
                  onChange={(e) => setEmpForm({ ...empForm, empCode: e.target.value })}
                  className="w-full px-3 py-2 rounded-xl border border-slate-300"
                />
              </div>
              <div>
                <label className="text-xs text-slate-500">Biometric Enroll ID</label>
                <input
                  required
                  value={empForm.biometricEnrollId}
                  onChange={(e) => setEmpForm({ ...empForm, biometricEnrollId: e.target.value })}
                  className="w-full px-3 py-2 rounded-xl border border-slate-300 font-mono"
                />
              </div>
              <div className="col-span-2">
                <label className="text-xs text-slate-500">Full Name</label>
                <input
                  required
                  value={empForm.name}
                  onChange={(e) => setEmpForm({ ...empForm, name: e.target.value })}
                  className="w-full px-3 py-2 rounded-xl border border-slate-300"
                />
              </div>
              <div>
                <label className="text-xs text-slate-500">Mobile (10 digits)</label>
                <input
                  required
                  maxLength={10}
                  value={empForm.phone}
                  onChange={(e) => setEmpForm({ ...empForm, phone: e.target.value.replace(/\D/g, '') })}
                  className="w-full px-3 py-2 rounded-xl border border-slate-300"
                />
              </div>
              <div>
                <label className="text-xs text-slate-500">Role</label>
                <select
                  value={empForm.role}
                  onChange={(e) => setEmpForm({ ...empForm, role: e.target.value })}
                  className="w-full px-3 py-2 rounded-xl border border-slate-300 bg-white"
                >
                  <option value="EMPLOYEE">Employee</option>
                  <option value="MANAGER">Manager</option>
                  <option value="ADMIN">Admin</option>
                </select>
              </div>
              <div>
                <label className="text-xs text-slate-500">Shift</label>
                <select
                  value={empForm.shiftId}
                  onChange={(e) => setEmpForm({ ...empForm, shiftId: e.target.value })}
                  className="w-full px-3 py-2 rounded-xl border border-slate-300 bg-white"
                >
                  {shifts.map((s) => (
                    <option key={s._id} value={s._id}>
                      {s.name}
                    </option>
                  ))}
                </select>
              </div>
              <div>
                <label className="text-xs text-slate-500">Salary Type</label>
                <select
                  value={empForm.salaryType}
                  onChange={(e) => setEmpForm({ ...empForm, salaryType: e.target.value })}
                  className="w-full px-3 py-2 rounded-xl border border-slate-300 bg-white"
                >
                  <option value="MONTHLY">Monthly</option>
                  <option value="DAILY">Daily Wage</option>
                </select>
              </div>
              <div>
                <label className="text-xs text-slate-500">Base Salary (₹)</label>
                <input
                  type="number"
                  value={empForm.baseAmount}
                  onChange={(e) => setEmpForm({ ...empForm, baseAmount: e.target.value })}
                  className="w-full px-3 py-2 rounded-xl border border-slate-300"
                />
              </div>
              <div>
                <label className="text-xs text-slate-500">OT Hourly Rate (₹)</label>
                <input
                  type="number"
                  value={empForm.overtimeHourlyRate}
                  onChange={(e) => setEmpForm({ ...empForm, overtimeHourlyRate: e.target.value })}
                  className="w-full px-3 py-2 rounded-xl border border-slate-300"
                />
              </div>
              <div className="col-span-2 flex justify-end gap-2 pt-2">
                <button
                  type="button"
                  onClick={() => setShowEmpModal(false)}
                  className="px-4 py-2 rounded-xl border border-slate-200 text-xs font-semibold"
                >
                  Cancel
                </button>
                <button
                  type="submit"
                  className="px-4 py-2 rounded-xl bg-emerald-600 text-white text-xs font-semibold hover:bg-emerald-700"
                >
                  Save Employee
                </button>
              </div>
            </form>
          </div>
        </div>
      )}

      {/* BULK CSV MODAL */}
      {showBulkModal && (
        <div className="fixed inset-0 bg-slate-900/50 z-50 flex items-center justify-center p-4">
          <div className="bg-white rounded-2xl w-full max-w-lg p-5 space-y-3 shadow-xl">
            <h3 className="text-lg font-bold text-slate-800">Bulk CSV Employee Import</h3>
            <p className="text-xs text-slate-500">
              Paste CSV rows below (header + data rows) to onboard staff in seconds.
            </p>
            <form onSubmit={handleBulkImport} className="space-y-3">
              <textarea
                rows={6}
                value={csvText}
                onChange={(e) => setCsvText(e.target.value)}
                className="w-full p-3 rounded-xl border border-slate-300 font-mono text-xs"
              />
              <div className="flex justify-end gap-2">
                <button
                  type="button"
                  onClick={() => setShowBulkModal(false)}
                  className="px-4 py-2 rounded-xl border border-slate-200 text-xs font-semibold"
                >
                  Cancel
                </button>
                <button
                  type="submit"
                  className="px-4 py-2 rounded-xl bg-emerald-600 text-white text-xs font-semibold"
                >
                  Import CSV
                </button>
              </div>
            </form>
          </div>
        </div>
      )}
    </div>
  );
}
