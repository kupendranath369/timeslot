const express = require('express');
const router = express.Router();
const LeaveRequest = require('../models/LeaveRequest');
const DailyAttendance = require('../models/DailyAttendance');
const RawPunch = require('../models/RawPunch');
const User = require('../models/User');
const { authMiddleware, requireRole } = require('../middleware/auth');
const { recalculateDailyAttendance } = require('../services/attendanceEngine');

function enumerateDates(fromDate, toDate) {
  const dates = [];
  const [fy, fm, fd] = fromDate.split('-').map(Number);
  const [ty, tm, td] = toDate.split('-').map(Number);
  const curr = new Date(fy, fm - 1, fd);
  const end = new Date(ty, tm - 1, td);
  while (curr <= end && dates.length < 62) {
    const y = curr.getFullYear();
    const m = String(curr.getMonth() + 1).padStart(2, '0');
    const d = String(curr.getDate()).padStart(2, '0');
    dates.push(`${y}-${m}-${d}`);
    curr.setDate(curr.getDate() + 1);
  }
  return dates;
}

/**
 * POST /api/requests
 * Submit Leave (CL/SL/PL/UNPAID) or Missed-Punch Regularization.
 */
router.post('/', authMiddleware, async (req, res) => {
  try {
    const {
      type,
      fromDate,
      toDate,
      isHalfDay,
      reason,
      inTime,
      outTime,
    } = req.body;

    if (!type || !fromDate || !reason) {
      return res.status(400).json({ error: 'type, fromDate, and reason are required' });
    }

    const request = await LeaveRequest.create({
      companyId: req.companyId,
      userId: req.user._id,
      type,
      fromDate,
      toDate: toDate || fromDate,
      isHalfDay: Boolean(isHalfDay),
      reason: String(reason).trim(),
      regularizationDetails:
        type === 'REGULARIZATION'
          ? { inTime: inTime || '09:00', outTime: outTime || '18:00' }
          : undefined,
      status: 'PENDING',
    });

    return res.status(201).json({ request });
  } catch (err) {
    return res.status(500).json({ error: err.message });
  }
});

/**
 * GET /api/requests/my
 */
router.get('/my', authMiddleware, async (req, res) => {
  try {
    const requests = await LeaveRequest.find({
      companyId: req.companyId,
      userId: req.user._id,
    })
      .sort({ createdAt: -1 })
      .limit(50)
      .lean();
    return res.json({ requests });
  } catch (err) {
    return res.status(500).json({ error: err.message });
  }
});

/**
 * GET /api/requests/pending
 * Returns pending leave/regularization requests AND outside-geofence attendance exceptions.
 */
router.get(
  '/pending',
  authMiddleware,
  requireRole('ADMIN', 'MANAGER'),
  async (req, res) => {
    try {
      const [requests, geofenceExceptions] = await Promise.all([
        LeaveRequest.find({
          companyId: req.companyId,
          status: 'PENDING',
        })
          .populate('userId', 'name empCode branchId leaveBalances role')
          .sort({ createdAt: -1 })
          .lean(),
        DailyAttendance.find({
          companyId: req.companyId,
          status: 'EXCEPTION',
          exceptionReason: 'OUTSIDE_GEOFENCE',
        })
          .populate('userId', 'name empCode branchId role')
          .sort({ date: -1 })
          .limit(30)
          .lean(),
      ]);

      return res.json({ requests, geofenceExceptions });
    } catch (err) {
      return res.status(500).json({ error: err.message });
    }
  }
);

/**
 * PATCH /api/requests/:id/review
 * Approve or Reject a request, auto-updating DailyAttendance & leaveBalances.
 */
router.patch(
  '/:id/review',
  authMiddleware,
  requireRole('ADMIN', 'MANAGER'),
  async (req, res) => {
    try {
      const { status, reviewNote } = req.body;
      if (!['APPROVED', 'REJECTED'].includes(status)) {
        return res.status(400).json({ error: 'status must be APPROVED or REJECTED' });
      }

      const leaveReq = await LeaveRequest.findOne({
        _id: req.params.id,
        companyId: req.companyId,
      });
      if (!leaveReq) {
        return res.status(404).json({ error: 'Request not found' });
      }
      if (leaveReq.status !== 'PENDING') {
        return res.status(400).json({ error: `Request is already ${leaveReq.status}` });
      }

      leaveReq.status = status;
      leaveReq.reviewedBy = req.user._id;
      leaveReq.reviewedAt = new Date();
      leaveReq.reviewNote = reviewNote || '';
      await leaveReq.save();

      if (status === 'APPROVED') {
        const employee = await User.findById(leaveReq.userId);

        if (leaveReq.type === 'REGULARIZATION') {
          const regDate = leaveReq.fromDate;
          const inTime = leaveReq.regularizationDetails?.inTime || '09:00';
          const outTime = leaveReq.regularizationDetails?.outTime || '18:00';
          const [y, m, d] = regDate.split('-').map(Number);
          const [ih, im] = inTime.split(':').map(Number);
          const [oh, om] = outTime.split(':').map(Number);

          const inDt = new Date(y, m - 1, d, ih || 9, im || 0, 0);
          let outDt = new Date(y, m - 1, d, oh || 18, om || 0, 0);
          if (outDt <= inDt) {
            outDt = new Date(outDt.getTime() + 24 * 60 * 60 * 1000);
          }

          const enrollId =
            employee?.biometricEnrollId || employee?.empCode || String(leaveReq.userId);

          for (const dt of [inDt, outDt]) {
            try {
              await RawPunch.create({
                companyId: req.companyId,
                userId: leaveReq.userId,
                biometricEnrollId: enrollId,
                source: 'MANUAL_REG',
                punchedAt: dt,
                verifyMode: 'REGULARIZED',
                geo: { withinGeofence: true },
              });
            } catch (e) {
              if (e.code !== 11000) throw e;
            }
          }

          await recalculateDailyAttendance(req.companyId, leaveReq.userId, regDate);
        } else {
          // Leave request: mark DailyAttendance as ON_LEAVE (or HALF_DAY) and deduct balance
          const dates = enumerateDates(leaveReq.fromDate, leaveReq.toDate);
          const deductDays = leaveReq.isHalfDay ? 0.5 : dates.length;

          for (const dt of dates) {
            await DailyAttendance.findOneAndUpdate(
              { companyId: req.companyId, userId: leaveReq.userId, date: dt },
              {
                $set: {
                  shiftId: employee?.shiftId || null,
                  status: leaveReq.isHalfDay ? 'HALF_DAY' : 'ON_LEAVE',
                  exceptionReason: null,
                },
              },
              { upsert: true }
            );
          }

          if (employee && ['CL', 'SL', 'PL'].includes(leaveReq.type)) {
            const currentBal = Number(employee.leaveBalances?.[leaveReq.type] || 0);
            employee.leaveBalances[leaveReq.type] = Math.max(0, currentBal - deductDays);
            await employee.save();
          }
        }
      }

      return res.json({ success: true, request: leaveReq });
    } catch (err) {
      return res.status(500).json({ error: err.message });
    }
  }
);

module.exports = router;
