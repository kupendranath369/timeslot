const express = require('express');
const router = express.Router();
const Company = require('../models/Company');
const User = require('../models/User');
const RawPunch = require('../models/RawPunch');
const DailyAttendance = require('../models/DailyAttendance');
const { authMiddleware, requireRole } = require('../middleware/auth');
const { checkGeofence } = require('../utils/geo');
const {
  recalculateDailyAttendance,
  formatDateLocal,
} = require('../services/attendanceEngine');

/**
 * POST /api/attendance/mobile-punch
 * Supports single punch payload OR batch `{ punches: [...] }` for offline queue sync.
 */
router.post('/mobile-punch', authMiddleware, async (req, res) => {
  try {
    const company = await Company.findById(req.companyId).lean();
    const branch =
      (company?.branches || []).find((b) => b.branchId === req.user.branchId) ||
      company?.branches?.[0] ||
      null;

    const incomingList = Array.isArray(req.body.punches)
      ? req.body.punches
      : [req.body];

    const savedPunches = [];
    const dailyResults = [];

    for (const item of incomingList) {
      const punchedAt = item.punchedAt ? new Date(item.punchedAt) : new Date();
      const lat = item.lat !== undefined ? Number(item.lat) : null;
      const lng = item.lng !== undefined ? Number(item.lng) : null;
      const geoResult = checkGeofence(lat, lng, branch);

      const enrollId =
        req.user.biometricEnrollId || req.user.empCode || String(req.user._id);

      try {
        const punch = await RawPunch.create({
          companyId: req.companyId,
          userId: req.user._id,
          biometricEnrollId: enrollId,
          source: 'MOBILE_GPS',
          deviceSerial: null,
          punchedAt,
          verifyMode: 'SELFIE_GPS',
          inOutState: item.inOutState || '0',
          geo: {
            lat,
            lng,
            withinGeofence: geoResult.withinGeofence,
            distanceMeters: geoResult.distanceMeters,
          },
          selfieUrl: item.selfieUrl || null,
          isOfflineSynced: Boolean(item.isOfflineSynced),
        });
        savedPunches.push(punch);

        const daily = await recalculateDailyAttendance(
          req.companyId,
          req.user._id,
          punchedAt
        );
        dailyResults.push(daily);
      } catch (err) {
        if (err.code !== 11000) throw err;
        // Duplicate offline replay ignored safely
      }
    }

    const latestDaily = dailyResults[dailyResults.length - 1] || null;
    const latestPunch = savedPunches[savedPunches.length - 1] || null;

    return res.status(201).json({
      success: true,
      syncedCount: savedPunches.length,
      punch: latestPunch,
      daily: latestDaily,
      withinGeofence: latestPunch ? latestPunch.geo?.withinGeofence : true,
      distanceMeters: latestPunch ? latestPunch.geo?.distanceMeters : null,
    });
  } catch (err) {
    return res.status(500).json({ error: err.message });
  }
});

/**
 * GET /api/attendance/my-calendar?month=YYYY-MM
 */
router.get('/my-calendar', authMiddleware, async (req, res) => {
  try {
    const now = new Date();
    const defaultMonth = `${now.getFullYear()}-${String(now.getMonth() + 1).padStart(2, '0')}`;
    const month = String(req.query.month || defaultMonth);

    const [year, m] = month.split('-').map(Number);
    const daysInMonth = new Date(year, m, 0).getDate();
    const start = `${year}-${String(m).padStart(2, '0')}-01`;
    const end = `${year}-${String(m).padStart(2, '0')}-${String(daysInMonth).padStart(2, '0')}`;

    const startDt = new Date(year, m - 1, 1, 0, 0, 0);
    const endDt = new Date(year, m - 1, daysInMonth + 1, 12, 0, 0);

    const [records, punches] = await Promise.all([
      DailyAttendance.find({
        companyId: req.companyId,
        userId: req.user._id,
        date: { $gte: start, $lte: end },
      })
        .sort({ date: 1 })
        .lean(),
      RawPunch.find({
        companyId: req.companyId,
        userId: req.user._id,
        punchedAt: { $gte: startDt, $lte: endDt },
      })
        .sort({ punchedAt: 1 })
        .lean(),
    ]);

    const punchesByDate = {};
    for (const p of punches) {
      const d = formatDateLocal(new Date(p.punchedAt));
      if (!punchesByDate[d]) punchesByDate[d] = [];
      punchesByDate[d].push(p);
    }

    const todayStr = formatDateLocal(now);
    const todayRecord = records.find((r) => r.date === todayStr) || null;
    const todayPunches = punchesByDate[todayStr] || [];

    return res.json({
      month,
      daysInMonth,
      records,
      punchesByDate,
      today: {
        date: todayStr,
        record: todayRecord,
        punches: todayPunches,
      },
    });
  } catch (err) {
    return res.status(500).json({ error: err.message });
  }
});

/**
 * GET /api/dashboard/live
 * Manager / Admin live attendance summary & recent punch feed.
 */
router.get(
  '/dashboard/live',
  authMiddleware,
  requireRole('ADMIN', 'MANAGER'),
  async (req, res) => {
    try {
      const dateStr = String(req.query.date || formatDateLocal(new Date()));
      const branchId = req.query.branchId ? String(req.query.branchId) : '';

      const userQuery = { companyId: req.companyId, isActive: true };
      if (branchId) userQuery.branchId = branchId;

      const employees = await User.find(userQuery)
        .populate('shiftId')
        .sort({ empCode: 1 })
        .lean();

      const empIds = employees.map((e) => e._id);

      const [attendanceList, recentPunches, company] = await Promise.all([
        DailyAttendance.find({
          companyId: req.companyId,
          userId: { $in: empIds },
          date: dateStr,
        }).lean(),
        RawPunch.find({
          companyId: req.companyId,
          userId: { $in: empIds },
        })
          .populate('userId', 'name empCode branchId role')
          .sort({ punchedAt: -1 })
          .limit(25)
          .lean(),
        Company.findById(req.companyId).lean(),
      ]);

      const attMap = new Map(attendanceList.map((a) => [String(a.userId), a]));

      let present = 0;
      let late = 0;
      let absent = 0;
      let onLeave = 0;
      let halfDay = 0;
      let exceptions = 0;

      const roster = employees.map((emp) => {
        const att = attMap.get(String(emp._id)) || null;
        const status = att ? att.status : 'ABSENT';
        const isLate = att && att.lateByMinutes > 0;

        if (status === 'PRESENT') present++;
        else if (status === 'HALF_DAY') halfDay++;
        else if (status === 'ON_LEAVE') onLeave++;
        else if (status === 'EXCEPTION') exceptions++;
        else if (status === 'ABSENT') absent++;

        if (isLate) late++;

        return {
          userId: emp._id,
          empCode: emp.empCode,
          name: emp.name,
          role: emp.role,
          branchId: emp.branchId,
          shiftName: emp.shiftId?.name || 'General Shift',
          status,
          firstIn: att?.firstIn || null,
          lastOut: att?.lastOut || null,
          workedMinutes: att?.workedMinutes || 0,
          lateByMinutes: att?.lateByMinutes || 0,
          exceptionReason: att?.exceptionReason || null,
          attendanceId: att?._id || null,
        };
      });

      return res.json({
        date: dateStr,
        branches: company?.branches || [],
        summary: {
          totalEmployees: employees.length,
          present: present + halfDay + exceptions, // currently clocked-in / active
          strictPresent: present,
          halfDay,
          late,
          absent,
          onLeave,
          exceptions,
        },
        roster,
        recentPunches,
      });
    } catch (err) {
      return res.status(500).json({ error: err.message });
    }
  }
);

/**
 * PATCH /api/attendance/exceptions/:id/resolve
 * Approve or reject an outside-geofence / missing-checkout exception.
 */
router.patch(
  '/exceptions/:id/resolve',
  authMiddleware,
  requireRole('ADMIN', 'MANAGER'),
  async (req, res) => {
    try {
      const { action } = req.body; // 'APPROVE' | 'REJECT'
      const record = await DailyAttendance.findOne({
        _id: req.params.id,
        companyId: req.companyId,
      });
      if (!record) {
        return res.status(404).json({ error: 'Attendance exception not found' });
      }

      if (action === 'APPROVE') {
        record.status = record.workedMinutes >= 240 ? 'PRESENT' : 'HALF_DAY';
        if (!record.lastOut) record.status = 'PRESENT';
        record.exceptionReason = null;
      } else {
        record.status = 'ABSENT';
        record.exceptionReason = null;
      }

      await record.save();
      return res.json({ success: true, record });
    } catch (err) {
      return res.status(500).json({ error: err.message });
    }
  }
);

module.exports = router;
