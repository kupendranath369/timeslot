require('dotenv').config();
const fs = require('fs');
const path = require('path');
const connectDB = require('./src/config/db');
const Company = require('./src/models/Company');
const User = require('./src/models/User');
const Shift = require('./src/models/Shift');
const Device = require('./src/models/Device');
const RawPunch = require('./src/models/RawPunch');
const DailyAttendance = require('./src/models/DailyAttendance');
const LeaveRequest = require('./src/models/LeaveRequest');
const KycDocument = require('./src/models/KycDocument');
const { recalculateDailyAttendance, formatDateLocal } = require('./src/services/attendanceEngine');

function createSampleKycPreview(filename, title, subtitle, docNumber) {
  const dir = path.join(__dirname, 'uploads', 'kyc');
  fs.mkdirSync(dir, { recursive: true });
  const svg = `<svg xmlns="http://www.w3.org/2000/svg" width="640" height="400" viewBox="0 0 640 400">
  <defs>
    <linearGradient id="bg" x1="0" y1="0" x2="1" y2="1">
      <stop offset="0%" stop-color="#e0f2fe"/>
      <stop offset="100%" stop-color="#bae6fd"/>
    </linearGradient>
  </defs>
  <rect width="640" height="400" rx="18" fill="url(#bg)" stroke="#0284c7" stroke-width="3"/>
  <rect x="0" y="0" width="640" height="68" rx="18" fill="#0369a1"/>
  <text x="28" y="42" font-family="Arial, sans-serif" font-size="22" font-weight="bold" fill="#ffffff">${title}</text>
  <text x="28" y="115" font-family="Arial, sans-serif" font-size="14" fill="#334155">HOLDER NAME</text>
  <text x="28" y="145" font-family="Arial, sans-serif" font-size="24" font-weight="bold" fill="#0f172a">${subtitle}</text>
  <text x="28" y="205" font-family="Arial, sans-serif" font-size="14" fill="#334155">PERMANENT ACCOUNT NUMBER</text>
  <text x="28" y="242" font-family="monospace" font-size="30" font-weight="bold" fill="#0369a1">${docNumber}</text>
  <text x="28" y="345" font-family="Arial, sans-serif" font-size="13" fill="#475569">Sample KYC Document Preview (TimeMark Seed Data)</text>
</svg>`;
  fs.writeFileSync(path.join(dir, filename), svg, 'utf8');
  return `/uploads/kyc/${filename}`;
}

async function seedDatabase({ skipConnect = false } = {}) {
  if (!skipConnect) {
    await connectDB();
  }

  console.log('[Seed] Clearing existing collections...');
  await Promise.all([
    Company.deleteMany({}),
    User.deleteMany({}),
    Shift.deleteMany({}),
    Device.deleteMany({}),
    RawPunch.deleteMany({}),
    DailyAttendance.deleteMany({}),
    LeaveRequest.deleteMany({}),
    KycDocument.deleteMany({}),
  ]);

  // 1. Company with Pune MIDC geofence
  const company = await Company.create({
    name: 'Apex Precision Works',
    branches: [
      {
        branchId: 'PUNE-MIDC',
        name: 'Bhosari MIDC Plant 1',
        lat: 18.6298,
        lng: 73.8476,
        geofenceRadiusMeters: 250,
      },
      {
        branchId: 'PUNE-HQ',
        name: 'Chinchwad Sales Office',
        lat: 18.6492,
        lng: 73.7707,
        geofenceRadiusMeters: 150,
      },
    ],
    leavePolicy: { CL: 6, SL: 6, PL: 12 },
  });

  // 2. Shifts (Day + Night)
  const [dayShift, nightShift] = await Shift.insertMany([
    {
      companyId: company._id,
      name: 'General Day Shift',
      startTime: '09:00',
      endTime: '18:00',
      isNightShift: false,
      graceMinutes: 15,
      halfDayThresholdHours: 4,
      fullDayThresholdHours: 8,
      weekOffDays: [0], // Sunday
    },
    {
      companyId: company._id,
      name: 'CNC Night Shift',
      startTime: '22:00',
      endTime: '06:00',
      isNightShift: true,
      graceMinutes: 15,
      halfDayThresholdHours: 4,
      fullDayThresholdHours: 8,
      weekOffDays: [0],
    },
  ]);

  // 3. Biometric Device (eSSL)
  const device = await Device.create({
    companyId: company._id,
    branchId: 'PUNE-MIDC',
    name: 'Plant 1 Main Gate (eSSL K30)',
    serialNumber: 'ESSL-APX-202601',
    commKey: '0',
    brand: 'ESSL',
    lastHeartbeatAt: new Date(),
    status: 'ONLINE',
  });

  // 4. Users: 1 Admin, 1 Manager, 5 Employees
  const admin = await User.create({
    companyId: company._id,
    empCode: 'APX001',
    biometricEnrollId: '101',
    name: 'Rajesh Kulkarni',
    phone: '9876543210',
    role: 'ADMIN',
    branchId: 'PUNE-MIDC',
    shiftId: dayShift._id,
    salary: { type: 'MONTHLY', baseAmount: 65000, overtimeHourlyRate: 0, advances: 0 },
    kyc: {
      aadhaar: 'XXXX-XXXX-4512',
      pan: 'XXXXX4821K',
      uan: '101425896321',
      bankAccount: 'XXXXXX7812',
      ifsc: 'HDFC0001245',
    },
    leaveBalances: { CL: 6, SL: 6, PL: 12 },
  });

  company.ownerId = admin._id;
  await company.save();

  const manager = await User.create({
    companyId: company._id,
    empCode: 'APX002',
    biometricEnrollId: '102',
    name: 'Priya Deshmukh',
    phone: '9876543211',
    role: 'MANAGER',
    branchId: 'PUNE-MIDC',
    managerId: admin._id,
    shiftId: dayShift._id,
    salary: { type: 'MONTHLY', baseAmount: 42000, overtimeHourlyRate: 220, advances: 0 },
    kyc: {
      aadhaar: 'XXXX-XXXX-8931',
      pan: 'XXXXX9234D',
      uan: '101425896322',
      bankAccount: 'XXXXXX3391',
      ifsc: 'ICIC0000412',
    },
    leaveBalances: { CL: 5, SL: 6, PL: 11 },
  });

  const employees = await User.insertMany([
    {
      companyId: company._id,
      empCode: 'APX003',
      biometricEnrollId: '103',
      name: 'Amit Patil',
      phone: '9876543212',
      role: 'EMPLOYEE',
      branchId: 'PUNE-MIDC',
      managerId: manager._id,
      shiftId: dayShift._id,
      salary: { type: 'MONTHLY', baseAmount: 24000, overtimeHourlyRate: 160, advances: 2000 },
      kyc: {
        aadhaar: 'XXXX-XXXX-7741',
        pan: 'XXXXX1234F',
        uan: '101425896323',
        bankAccount: 'XXXXXX9042',
        ifsc: 'SBIN0004512',
      },
      leaveBalances: { CL: 5, SL: 5, PL: 10 },
    },
    {
      companyId: company._id,
      empCode: 'APX004',
      biometricEnrollId: '104',
      name: 'Sneha Joshi',
      phone: '9876543213',
      role: 'EMPLOYEE',
      branchId: 'PUNE-HQ',
      managerId: manager._id,
      shiftId: dayShift._id,
      salary: { type: 'MONTHLY', baseAmount: 26000, overtimeHourlyRate: 170, advances: 0 },
      kyc: {
        aadhaar: 'XXXX-XXXX-6620',
        pan: '',
        uan: '101425896324',
        bankAccount: 'XXXXXX5521',
        ifsc: 'HDFC0001245',
      },
      leaveBalances: { CL: 6, SL: 5, PL: 12 },
    },
    {
      companyId: company._id,
      empCode: 'APX005',
      biometricEnrollId: '105',
      name: 'Vikram Shinde',
      phone: '9876543214',
      role: 'EMPLOYEE',
      branchId: 'PUNE-MIDC',
      managerId: manager._id,
      shiftId: nightShift._id,
      salary: { type: 'MONTHLY', baseAmount: 22000, overtimeHourlyRate: 150, advances: 1500 },
      kyc: {
        aadhaar: 'XXXX-XXXX-3190',
        pan: 'XXXXX6742S',
        uan: '101425896325',
        bankAccount: 'XXXXXX1188',
        ifsc: 'MAHB0000198',
      },
      leaveBalances: { CL: 4, SL: 6, PL: 12 },
    },
    {
      companyId: company._id,
      empCode: 'APX006',
      biometricEnrollId: '106',
      name: 'Deepak More',
      phone: '9876543215',
      role: 'EMPLOYEE',
      branchId: 'PUNE-MIDC',
      managerId: manager._id,
      shiftId: dayShift._id,
      salary: { type: 'DAILY', baseAmount: 750, overtimeHourlyRate: 120, advances: 500 },
      kyc: {
        aadhaar: 'XXXX-XXXX-5018',
        pan: 'XXXXX8810M',
        uan: '101425896326',
        bankAccount: 'XXXXXX6723',
        ifsc: 'SBIN0004512',
      },
      leaveBalances: { CL: 6, SL: 6, PL: 10 },
    },
    {
      companyId: company._id,
      empCode: 'APX007',
      biometricEnrollId: '107',
      name: 'Kavita Pawar',
      phone: '9876543216',
      role: 'EMPLOYEE',
      branchId: 'PUNE-HQ',
      managerId: manager._id,
      shiftId: dayShift._id,
      salary: { type: 'MONTHLY', baseAmount: 28000, overtimeHourlyRate: 180, advances: 0 },
      kyc: {
        aadhaar: 'XXXX-XXXX-2284',
        pan: 'XXXXX3341P',
        uan: '101425896327',
        bankAccount: 'XXXXXX4490',
        ifsc: 'ICIC0000412',
      },
      leaveBalances: { CL: 6, SL: 6, PL: 12 },
    },
  ]);

  const allUsers = [admin, manager, ...employees];

  // 5. Generate 10 days of sample attendance ending today
  console.log('[Seed] Generating 10 days of sample punches & attendance...');
  const today = new Date();
  for (let offset = 9; offset >= 0; offset--) {
    const dt = new Date(today.getFullYear(), today.getMonth(), today.getDate() - offset);
    const dateStr = formatDateLocal(dt);
    const isSunday = dt.getDay() === 0;

    for (let uIdx = 0; uIdx < allUsers.length; uIdx++) {
      const u = allUsers[uIdx];
      if (isSunday) {
        await DailyAttendance.create({
          companyId: company._id,
          userId: u._id,
          date: dateStr,
          shiftId: u.shiftId,
          status: 'WEEK_OFF',
        });
        continue;
      }

      // Skip 1 absent day for variety
      if (offset === 3 && uIdx === 5) {
        await DailyAttendance.create({
          companyId: company._id,
          userId: u._id,
          date: dateStr,
          shiftId: u.shiftId,
          status: 'ABSENT',
        });
        continue;
      }

      const isNight = String(u.shiftId) === String(nightShift._id);
      let inTime;
      let outTime;

      if (isNight) {
        inTime = new Date(dt.getFullYear(), dt.getMonth(), dt.getDate(), 21, 55 + (uIdx % 10), 0);
        outTime = new Date(dt.getFullYear(), dt.getMonth(), dt.getDate() + 1, 6, 15, 0);
      } else {
        // Make some employees slightly late (after 09:15 grace)
        const lateExtra = (offset + uIdx) % 4 === 0 ? 25 : 4;
        inTime = new Date(dt.getFullYear(), dt.getMonth(), dt.getDate(), 9, lateExtra, 0);
        // Add overtime for some days
        const outHour = (offset + uIdx) % 3 === 0 ? 19 : 18;
        outTime = new Date(dt.getFullYear(), dt.getMonth(), dt.getDate(), outHour, 10, 0);
      }

      const useMobile = u.branchId === 'PUNE-HQ';
      const outsideGeofence = offset === 0 && uIdx === 3; // Sneha Joshi outside geofence today

      await RawPunch.create({
        companyId: company._id,
        userId: u._id,
        biometricEnrollId: u.biometricEnrollId,
        source: useMobile ? 'MOBILE_GPS' : 'BIOMETRIC_ADMS',
        deviceSerial: useMobile ? null : device.serialNumber,
        punchedAt: inTime,
        verifyMode: useMobile ? 'SELFIE_GPS' : 'FINGERPRINT',
        geo: {
          lat: outsideGeofence ? 18.5204 : 18.6299,
          lng: outsideGeofence ? 73.8567 : 73.8477,
          withinGeofence: !outsideGeofence,
          distanceMeters: outsideGeofence ? 1240 : 18,
        },
      });

      // For today, leave 1 employee without checkout yet to demonstrate live status
      if (!(offset === 0 && uIdx === 2)) {
        await RawPunch.create({
          companyId: company._id,
          userId: u._id,
          biometricEnrollId: u.biometricEnrollId,
          source: useMobile ? 'MOBILE_GPS' : 'BIOMETRIC_ADMS',
          deviceSerial: useMobile ? null : device.serialNumber,
          punchedAt: outTime,
          verifyMode: useMobile ? 'SELFIE_GPS' : 'FINGERPRINT',
          geo: {
            lat: 18.6299,
            lng: 73.8477,
            withinGeofence: true,
            distanceMeters: 22,
          },
        });
      }

      await recalculateDailyAttendance(company._id, u._id, dateStr);
    }
  }

  // 6. Pending Leave & Regularization Requests
  const tomorrow = formatDateLocal(new Date(today.getFullYear(), today.getMonth(), today.getDate() + 1));
  const yesterday = formatDateLocal(new Date(today.getFullYear(), today.getMonth(), today.getDate() - 1));

  await LeaveRequest.insertMany([
    {
      companyId: company._id,
      userId: employees[0]._id, // Amit Patil
      type: 'CL',
      fromDate: tomorrow,
      toDate: tomorrow,
      isHalfDay: false,
      reason: 'Family function in Satara',
      status: 'PENDING',
    },
    {
      companyId: company._id,
      userId: employees[3]._id, // Deepak More
      type: 'REGULARIZATION',
      fromDate: yesterday,
      toDate: yesterday,
      reason: 'Forgot to punch out after evening machine maintenance',
      regularizationDetails: { inTime: '09:05', outTime: '18:30' },
      status: 'PENDING',
    },
  ]);

  // 7. Sample KYC Documents (1 AUTO_VERIFIED, 1 UNDER_REVIEW for Admin KYC Queue)
  const amitPanFile = createSampleKycPreview(
    'sample_pan_amit.svg',
    'INCOME TAX DEPARTMENT - PAN',
    'AMIT PATIL',
    'ABCDE1234F'
  );
  const snehaPanFile = createSampleKycPreview(
    'sample_pan_sneha.svg',
    'INCOME TAX DEPARTMENT - PAN',
    'SNEHA R JOSHI',
    'ZZZPS9876K'
  );

  await KycDocument.insertMany([
    {
      companyId: company._id,
      userId: employees[0]._id,
      docType: 'PAN',
      docNumber: 'XXXXX1234F',
      rawDocNumber: 'ABCDE1234F',
      nameAsPerDoc: 'AMIT PATIL',
      dob: '1994-05-14',
      fileUrl: amitPanFile,
      mimeType: 'image/svg+xml',
      status: 'AUTO_VERIFIED',
      apiVerification: {
        provider: 'MOCK_PAN_ENGINE',
        verifiedName: 'AMIT PATIL',
        nameMatchScore: 100,
        referenceId: 'MOCK-PAN-100231',
        verifiedAt: new Date(),
        rawStatus: 'VALID',
      },
      consent: {
        given: true,
        timestamp: new Date(),
        reasonText: 'Employee KYC verification for payroll compliance',
      },
    },
    {
      companyId: company._id,
      userId: employees[1]._id,
      docType: 'PAN',
      docNumber: 'XXXXX9876K',
      rawDocNumber: 'ZZZPS9876K',
      nameAsPerDoc: 'SNEHA R JOSHI',
      dob: '1996-11-08',
      fileUrl: snehaPanFile,
      mimeType: 'image/svg+xml',
      status: 'UNDER_REVIEW',
      apiVerification: {
        provider: 'MOCK_PAN_ENGINE',
        verifiedName: 'SNEHA RAJENDRA JOSHI',
        nameMatchScore: 72,
        referenceId: 'MOCK-PAN-100232',
        verifiedAt: new Date(),
        rawStatus: 'VALID',
      },
      consent: {
        given: true,
        timestamp: new Date(),
        reasonText: 'Employee KYC verification for payroll compliance',
      },
    },
  ]);

  console.log('\n[Seed Complete] Apex Precision Works is ready!');
  console.log('Demo Logins (Dev OTP: 123456):');
  console.log('  Admin    : 9876543210 (Rajesh Kulkarni)');
  console.log('  Manager  : 9876543211 (Priya Deshmukh)');
  console.log('  Employee : 9876543212 (Amit Patil)');
  console.log('  Employee : 9876543213 (Sneha Joshi - has UNDER_REVIEW KYC)');
  console.log('  Biometric Device SN: ESSL-APX-202601\n');
}

if (require.main === module) {
  seedDatabase()
    .then(() => process.exit(0))
    .catch((err) => {
      console.error('[Seed Error]', err);
      process.exit(1);
    });
}

module.exports = { seedDatabase };
