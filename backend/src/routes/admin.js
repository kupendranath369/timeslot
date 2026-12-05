const express = require('express');
const router = express.Router();
const User = require('../models/User');
const Shift = require('../models/Shift');
const Device = require('../models/Device');
const Company = require('../models/Company');
const RawPunch = require('../models/RawPunch');
const { authMiddleware, requireRole } = require('../middleware/auth');
const { recalculateDailyAttendance } = require('../services/attendanceEngine');

// ==================== COMPANY ====================
router.get('/company', authMiddleware, async (req, res) => {
  try {
    const company = await Company.findById(req.companyId).lean();
    return res.json({ company });
  } catch (err) {
    return res.status(500).json({ error: err.message });
  }
});

// ==================== EMPLOYEES ====================
router.get(
  '/employees',
  authMiddleware,
  requireRole('ADMIN', 'MANAGER'),
  async (req, res) => {
    try {
      const employees = await User.find({ companyId: req.companyId })
        .populate('shiftId', 'name startTime endTime isNightShift')
        .sort({ empCode: 1 })
        .lean();
      return res.json({ employees });
    } catch (err) {
      return res.status(500).json({ error: err.message });
    }
  }
);

router.post(
  '/employees',
  authMiddleware,
  requireRole('ADMIN'),
  async (req, res) => {
    try {
      const {
        empCode,
        biometricEnrollId,
        name,
        phone,
        role,
        branchId,
        shiftId,
        salary,
        kyc,
      } = req.body;

      if (!empCode || !name || !phone) {
        return res.status(400).json({ error: 'empCode, name, and phone are required' });
      }

      const company = await Company.findById(req.companyId).lean();
      const cleanPhone = String(phone).replace(/\D/g, '').slice(-10);

      const employee = await User.create({
        companyId: req.companyId,
        empCode: String(empCode).trim(),
        biometricEnrollId: String(biometricEnrollId || empCode).trim(),
        name: String(name).trim(),
        phone: cleanPhone,
        role: role || 'EMPLOYEE',
        branchId: branchId || company?.branches?.[0]?.branchId || '',
        shiftId: shiftId || null,
        salary: {
          type: salary?.type || 'MONTHLY',
          baseAmount: Number(salary?.baseAmount || 18000),
          overtimeHourlyRate: Number(salary?.overtimeHourlyRate || 150),
          advances: Number(salary?.advances || 0),
        },
        kyc: kyc || {},
        leaveBalances: company?.leavePolicy || { CL: 6, SL: 6, PL: 12 },
        isActive: true,
      });

      return res.status(201).json({ employee });
    } catch (err) {
      if (err.code === 11000) {
        return res.status(409).json({ error: 'Duplicate phone number or employee code' });
      }
      return res.status(500).json({ error: err.message });
    }
  }
);

router.put(
  '/employees/:id',
  authMiddleware,
  requireRole('ADMIN'),
  async (req, res) => {
    try {
      const updates = { ...req.body };
      delete updates.companyId;
      delete updates._id;
      if (updates.phone) {
        updates.phone = String(updates.phone).replace(/\D/g, '').slice(-10);
      }

      const employee = await User.findOneAndUpdate(
        { _id: req.params.id, companyId: req.companyId },
        { $set: updates },
        { new: true }
      ).populate('shiftId', 'name startTime endTime isNightShift');

      if (!employee) {
        return res.status(404).json({ error: 'Employee not found' });
      }
      return res.json({ employee });
    } catch (err) {
      return res.status(500).json({ error: err.message });
    }
  }
);

router.delete(
  '/employees/:id',
  authMiddleware,
  requireRole('ADMIN'),
  async (req, res) => {
    try {
      const employee = await User.findOneAndUpdate(
        { _id: req.params.id, companyId: req.companyId },
        { $set: { isActive: false } },
        { new: true }
      );
      if (!employee) return res.status(404).json({ error: 'Employee not found' });
      return res.json({ success: true, employee });
    } catch (err) {
      return res.status(500).json({ error: err.message });
    }
  }
);

/**
 * POST /api/employees/bulk-import
 * Accepts `{ employees: [...] }` or `{ csvText: "empCode,name,phone,..." }`
 */
router.post(
  '/employees/bulk-import',
  authMiddleware,
  requireRole('ADMIN'),
  async (req, res) => {
    try {
      const [company, defaultShift] = await Promise.all([
        Company.findById(req.companyId).lean(),
        Shift.findOne({ companyId: req.companyId }).lean(),
      ]);

      let rows = [];
      if (Array.isArray(req.body.employees)) {
        rows = req.body.employees;
      } else if (typeof req.body.csvText === 'string') {
        const lines = req.body.csvText
          .split(/\r?\n/)
          .map((l) => l.trim())
          .filter(Boolean);
        if (lines.length > 1) {
          const headers = lines[0].split(',').map((h) => h.trim().toLowerCase());
          for (let i = 1; i < lines.length; i++) {
            const cols = lines[i].split(',').map((c) => c.trim());
            const obj = {};
            headers.forEach((h, idx) => {
              obj[h] = cols[idx] || '';
            });
            rows.push(obj);
          }
        }
      }

      let created = 0;
      let skipped = 0;
      const errors = [];

      for (const r of rows) {
        const empCode = r.empCode || r.empcode || r.code;
        const name = r.name || r.fullname;
        const phone = String(r.phone || r.mobile || '').replace(/\D/g, '').slice(-10);
        if (!empCode || !name || phone.length !== 10) {
          skipped++;
          errors.push(`Invalid row: ${JSON.stringify(r)}`);
          continue;
        }
        try {
          await User.create({
            companyId: req.companyId,
            empCode: String(empCode).trim(),
            biometricEnrollId: String(r.biometricEnrollId || r.biometricenrollid || empCode).trim(),
            name: String(name).trim(),
            phone,
            role: ['EMPLOYEE', 'MANAGER', 'ADMIN'].includes(String(r.role || '').toUpperCase())
              ? String(r.role).toUpperCase()
              : 'EMPLOYEE',
            branchId: r.branchId || r.branchid || company?.branches?.[0]?.branchId || '',
            shiftId: defaultShift?._id || null,
            salary: {
              type: String(r.salaryType || r.salarytype || 'MONTHLY').toUpperCase() === 'DAILY'
                ? 'DAILY'
                : 'MONTHLY',
              baseAmount: Number(r.baseAmount || r.baseamount || r.salary || 18000),
              overtimeHourlyRate: Number(r.overtimeHourlyRate || r.otrate || 150),
              advances: 0,
            },
            leaveBalances: company?.leavePolicy || { CL: 6, SL: 6, PL: 12 },
            isActive: true,
          });
          created++;
        } catch (err) {
          skipped++;
          errors.push(`${empCode}: ${err.code === 11000 ? 'Duplicate phone/empCode' : err.message}`);
        }
      }

      return res.json({ success: true, created, skipped, errors });
    } catch (err) {
      return res.status(500).json({ error: err.message });
    }
  }
);

// ==================== SHIFTS ====================
router.get('/shifts', authMiddleware, async (req, res) => {
  try {
    const shifts = await Shift.find({ companyId: req.companyId })
      .sort({ createdAt: 1 })
      .lean();
    return res.json({ shifts });
  } catch (err) {
    return res.status(500).json({ error: err.message });
  }
});

router.post('/shifts', authMiddleware, requireRole('ADMIN'), async (req, res) => {
  try {
    const shift = await Shift.create({
      companyId: req.companyId,
      name: req.body.name,
      startTime: req.body.startTime || '09:00',
      endTime: req.body.endTime || '18:00',
      isNightShift: Boolean(req.body.isNightShift),
      graceMinutes: Number(req.body.graceMinutes ?? 15),
      halfDayThresholdHours: Number(req.body.halfDayThresholdHours ?? 4),
      fullDayThresholdHours: Number(req.body.fullDayThresholdHours ?? 8),
      weekOffDays: Array.isArray(req.body.weekOffDays) ? req.body.weekOffDays : [0],
    });
    return res.status(201).json({ shift });
  } catch (err) {
    return res.status(500).json({ error: err.message });
  }
});

router.put('/shifts/:id', authMiddleware, requireRole('ADMIN'), async (req, res) => {
  try {
    const updates = { ...req.body };
    delete updates.companyId;
    const shift = await Shift.findOneAndUpdate(
      { _id: req.params.id, companyId: req.companyId },
      { $set: updates },
      { new: true }
    );
    if (!shift) return res.status(404).json({ error: 'Shift not found' });
    return res.json({ shift });
  } catch (err) {
    return res.status(500).json({ error: err.message });
  }
});

router.delete('/shifts/:id', authMiddleware, requireRole('ADMIN'), async (req, res) => {
  try {
    await Shift.deleteOne({ _id: req.params.id, companyId: req.companyId });
    return res.json({ success: true });
  } catch (err) {
    return res.status(500).json({ error: err.message });
  }
});

// ==================== BIOMETRIC DEVICES ====================
router.get(
  '/devices',
  authMiddleware,
  requireRole('ADMIN', 'MANAGER'),
  async (req, res) => {
    try {
      const devices = await Device.find({ companyId: req.companyId })
        .sort({ createdAt: 1 })
        .lean();

      // Mark device OFFLINE if heartbeat is older than 10 minutes
      const now = Date.now();
      const enriched = devices.map((d) => {
        const isRecent =
          d.lastHeartbeatAt && now - new Date(d.lastHeartbeatAt).getTime() < 10 * 60 * 1000;
        return {
          ...d,
          status: isRecent ? 'ONLINE' : 'OFFLINE',
        };
      });
      return res.json({ devices: enriched });
    } catch (err) {
      return res.status(500).json({ error: err.message });
    }
  }
);

router.post('/devices', authMiddleware, requireRole('ADMIN'), async (req, res) => {
  try {
    const company = await Company.findById(req.companyId).lean();
    const device = await Device.create({
      companyId: req.companyId,
      branchId: req.body.branchId || company?.branches?.[0]?.branchId || '',
      name: req.body.name || 'Biometric Terminal',
      serialNumber: String(req.body.serialNumber || '').trim(),
      commKey: req.body.commKey || '0',
      brand: req.body.brand || 'ESSL',
      status: 'OFFLINE',
    });
    return res.status(201).json({ device });
  } catch (err) {
    if (err.code === 11000) {
      return res.status(409).json({ error: 'Device serial number already registered' });
    }
    return res.status(500).json({ error: err.message });
  }
});

router.delete('/devices/:id', authMiddleware, requireRole('ADMIN'), async (req, res) => {
  try {
    await Device.deleteOne({ _id: req.params.id, companyId: req.companyId });
    return res.json({ success: true });
  } catch (err) {
    return res.status(500).json({ error: err.message });
  }
});

/**
 * POST /api/devices/simulate-punch
 * Simulates an eSSL/ZKTeco ADMS push without physical hardware.
 */
router.post(
  '/devices/simulate-punch',
  authMiddleware,
  requireRole('ADMIN', 'MANAGER'),
  async (req, res) => {
    try {
      const { serialNumber, biometricEnrollId, punchedAt, verifyMode } = req.body;
      const device = await Device.findOneAndUpdate(
        { companyId: req.companyId, serialNumber },
        { $set: { lastHeartbeatAt: new Date(), status: 'ONLINE' } },
        { new: true }
      );
      if (!device) {
        return res.status(404).json({ error: 'Device not found for this company' });
      }

      const user = await User.findOne({
        companyId: req.companyId,
        biometricEnrollId: String(biometricEnrollId).trim(),
      }).lean();

      const punchTime = punchedAt ? new Date(punchedAt) : new Date();

      let punch = null;
      let duplicate = false;
      try {
        punch = await RawPunch.create({
          companyId: req.companyId,
          userId: user ? user._id : null,
          biometricEnrollId: String(biometricEnrollId).trim(),
          source: 'BIOMETRIC_ADMS',
          deviceSerial: device.serialNumber,
          punchedAt: punchTime,
          verifyMode: verifyMode || 'FINGERPRINT',
          inOutState: '0',
          geo: { withinGeofence: true },
        });
      } catch (err) {
        if (err.code === 11000) duplicate = true;
        else throw err;
      }

      let daily = null;
      if (user) {
        daily = await recalculateDailyAttendance(req.companyId, user._id, punchTime);
      }

      return res.json({
        success: true,
        duplicate,
        mappedEmployee: user ? { _id: user._id, name: user.name, empCode: user.empCode } : null,
        punch,
        daily,
        device,
      });
    } catch (err) {
      return res.status(500).json({ error: err.message });
    }
  }
);

module.exports = router;
