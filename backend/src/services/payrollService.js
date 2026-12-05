const XLSX = require('xlsx');
const User = require('../models/User');
const DailyAttendance = require('../models/DailyAttendance');

function getMonthBounds(monthStr) {
  const [year, month] = String(monthStr).split('-').map(Number);
  const daysInMonth = new Date(year, month, 0).getDate();
  const start = `${year}-${String(month).padStart(2, '0')}-01`;
  const end = `${year}-${String(month).padStart(2, '0')}-${String(daysInMonth).padStart(2, '0')}`;
  return { year, month, daysInMonth, start, end };
}

/**
 * Calculate CA-ready monthly muster roll rows for a company.
 */
async function buildMonthlyMusterRoll(companyId, monthStr) {
  const { daysInMonth, start, end } = getMonthBounds(monthStr);

  const [employees, attendanceRecords] = await Promise.all([
    User.find({ companyId, isActive: true }).sort({ empCode: 1 }).lean(),
    DailyAttendance.find({
      companyId,
      date: { $gte: start, $lte: end },
    }).lean(),
  ]);

  const byUser = new Map();
  for (const rec of attendanceRecords) {
    const key = String(rec.userId);
    if (!byUser.has(key)) byUser.set(key, []);
    byUser.get(key).push(rec);
  }

  const rows = employees.map((emp) => {
    const recs = byUser.get(String(emp._id)) || [];

    let present = 0;
    let halfDay = 0;
    let absent = 0;
    let leave = 0;
    let weekOff = 0;
    let holiday = 0;
    let exceptions = 0;
    let overtimeMinutes = 0;
    let lateCount = 0;

    for (const r of recs) {
      if (r.status === 'PRESENT') present++;
      else if (r.status === 'HALF_DAY') halfDay++;
      else if (r.status === 'ABSENT') absent++;
      else if (r.status === 'ON_LEAVE') leave++;
      else if (r.status === 'WEEK_OFF') weekOff++;
      else if (r.status === 'HOLIDAY') holiday++;
      else if (r.status === 'EXCEPTION') exceptions++;

      overtimeMinutes += Number(r.overtimeMinutes || 0);
      if (Number(r.lateByMinutes || 0) > 0) lateCount++;
    }

    // Standard Indian SME rule: 3 late arrivals = 0.5 day late deduction
    const lateDeductionDays = Math.floor(lateCount / 3) * 0.5;
    const rawPayableDays = present + halfDay * 0.5 + leave + weekOff + holiday;
    const payableDays = Math.max(0, Number((rawPayableDays - lateDeductionDays).toFixed(2)));
    const overtimeHours = Number((overtimeMinutes / 60).toFixed(2));

    const salaryType = emp.salary?.type || 'MONTHLY';
    const baseAmount = Number(emp.salary?.baseAmount || 0);
    const overtimeHourlyRate = Number(emp.salary?.overtimeHourlyRate || 0);
    const advances = Number(emp.salary?.advances || 0);

    const perDayRate = salaryType === 'DAILY' ? baseAmount : baseAmount / daysInMonth;
    const baseEarned = Math.round(perDayRate * payableDays);
    const overtimePay = Math.round(overtimeHours * overtimeHourlyRate);
    const lateDeductionAmount = Math.round(perDayRate * lateDeductionDays);
    const grossPay = baseEarned + overtimePay;
    const netPay = Math.max(0, grossPay - advances);

    return {
      userId: emp._id,
      empCode: emp.empCode,
      name: emp.name,
      role: emp.role,
      salaryType,
      baseAmount,
      daysInMonth,
      present,
      halfDay,
      absent,
      leave,
      weekOff,
      holiday,
      exceptions,
      payableDays,
      overtimeHours,
      lateCount,
      lateDeductionDays,
      lateDeductionAmount,
      overtimePay,
      advances,
      grossPay,
      netPay,
      uan: emp.kyc?.uan || '',
      bankAccount: emp.kyc?.bankAccount || '',
      ifsc: emp.kyc?.ifsc || '',
    };
  });

  return { month: monthStr, daysInMonth, rows };
}

function generateMusterRollExcelBuffer(companyName, monthStr, rows) {
  const sheetRows = rows.map((r, idx) => ({
    'S.No': idx + 1,
    'Emp Code': r.empCode,
    'Employee Name': r.name,
    'Salary Type': r.salaryType,
    'Base Rate (INR)': r.baseAmount,
    'Present': r.present,
    'Half-Day': r.halfDay,
    'Absent': r.absent,
    'Paid Leave': r.leave,
    'Week Off': r.weekOff,
    'Holiday': r.holiday,
    'Late Count': r.lateCount,
    'Late Deduction (Days)': r.lateDeductionDays,
    'Payable Days': r.payableDays,
    'Overtime (Hrs)': r.overtimeHours,
    'Overtime Pay (INR)': r.overtimePay,
    'Late Deduction (INR)': r.lateDeductionAmount,
    'Advances (INR)': r.advances,
    'Gross Pay (INR)': r.grossPay,
    'Net Payable (INR)': r.netPay,
    'UAN': r.uan,
    'Bank Account': r.bankAccount,
    'IFSC': r.ifsc,
  }));

  const wb = XLSX.utils.book_new();
  const ws = XLSX.utils.json_to_sheet(sheetRows);

  ws['!cols'] = [
    { wch: 6 },
    { wch: 12 },
    { wch: 22 },
    { wch: 12 },
    { wch: 14 },
    { wch: 9 },
    { wch: 10 },
    { wch: 9 },
    { wch: 11 },
    { wch: 10 },
    { wch: 9 },
    { wch: 11 },
    { wch: 18 },
    { wch: 13 },
    { wch: 14 },
    { wch: 16 },
    { wch: 18 },
    { wch: 14 },
    { wch: 15 },
    { wch: 16 },
    { wch: 15 },
    { wch: 18 },
    { wch: 14 },
  ];

  const safeSheetName = `Muster_${monthStr}`.slice(0, 31);
  XLSX.utils.book_append_sheet(wb, ws, safeSheetName);
  return XLSX.write(wb, { type: 'buffer', bookType: 'xlsx' });
}

module.exports = {
  buildMonthlyMusterRoll,
  generateMusterRollExcelBuffer,
};
