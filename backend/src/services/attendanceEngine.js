const RawPunch = require('../models/RawPunch');
const DailyAttendance = require('../models/DailyAttendance');
const Shift = require('../models/Shift');
const User = require('../models/User');

function formatDateLocal(dateObj) {
  const y = dateObj.getFullYear();
  const m = String(dateObj.getMonth() + 1).padStart(2, '0');
  const d = String(dateObj.getDate()).padStart(2, '0');
  return `${y}-${m}-${d}`;
}

function parseTimeToMinutes(hhmm) {
  const [h, m] = String(hhmm || '09:00').split(':').map(Number);
  return (h || 0) * 60 + (m || 0);
}

function addDays(dateStr, delta) {
  const [y, m, d] = dateStr.split('-').map(Number);
  const dt = new Date(y, m - 1, d + delta);
  return formatDateLocal(dt);
}

function makeDateTime(dateStr, hhmm) {
  const [y, m, d] = dateStr.split('-').map(Number);
  const [hh, mm] = String(hhmm || '09:00').split(':').map(Number);
  return new Date(y, m - 1, d, hh || 0, mm || 0, 0, 0);
}

/**
 * Determine which shift attendance date ("YYYY-MM-DD") a punch belongs to.
 * For night shifts crossing midnight (e.g., 22:00 - 06:00), punches occurring
 * before (endTime + 5 hours) on calendar day D belong to shift date D-1.
 */
function resolveShiftDate(punchedAt, shift) {
  const dt = new Date(punchedAt);
  const calDate = formatDateLocal(dt);
  if (!shift || !shift.isNightShift) {
    return calDate;
  }
  const punchMinutes = dt.getHours() * 60 + dt.getMinutes();
  const endMinutes = parseTimeToMinutes(shift.endTime);
  const cutoffMinutes = Math.min(endMinutes + 300, 14 * 60); // up to 5h after shift end
  if (punchMinutes <= cutoffMinutes) {
    return addDays(calDate, -1);
  }
  return calDate;
}

/**
 * Compute the time window [windowStart, windowEnd] for querying all RawPunches
 * belonging to a given shiftDate.
 */
function getShiftPunchWindow(shiftDate, shift) {
  if (!shift || !shift.isNightShift) {
    const start = makeDateTime(shiftDate, '00:00');
    const end = new Date(start.getTime() + 24 * 60 * 60 * 1000 - 1);
    return { windowStart: start, windowEnd: end };
  }
  // Night shift: starts around startTime on shiftDate (allow 4h early punch-in)
  // and ends around endTime on shiftDate+1 (allow 5h overtime punch-out)
  const startMin = Math.max(0, parseTimeToMinutes(shift.startTime) - 240);
  const startH = String(Math.floor(startMin / 60)).padStart(2, '0');
  const startM = String(startMin % 60).padStart(2, '0');
  const windowStart = makeDateTime(shiftDate, `${startH}:${startM}`);

  const nextDay = addDays(shiftDate, 1);
  const endMin = Math.min(23 * 60 + 59, parseTimeToMinutes(shift.endTime) + 300);
  const endH = String(Math.floor(endMin / 60)).padStart(2, '0');
  const endM = String(endMin % 60).padStart(2, '0');
  const windowEnd = makeDateTime(nextDay, `${endH}:${endM}`);

  return { windowStart, windowEnd };
}

/**
 * Filter accidental double-punches within 3 minutes (180,000 ms).
 */
function deduplicateNearPunches(punches) {
  if (!punches.length) return [];
  const filtered = [punches[0]];
  for (let i = 1; i < punches.length; i++) {
    const prev = filtered[filtered.length - 1];
    const curr = punches[i];
    const diffMs = new Date(curr.punchedAt) - new Date(prev.punchedAt);
    if (diffMs >= 3 * 60 * 1000) {
      filtered.push(curr);
    }
  }
  return filtered;
}

/**
 * Recalculate DailyAttendance for a user on a given shiftDate.
 */
async function recalculateDailyAttendance(companyId, userId, targetDateOrPunchTime) {
  const user = await User.findById(userId).lean();
  if (!user) return null;

  let shift = null;
  if (user.shiftId) {
    shift = await Shift.findById(user.shiftId).lean();
  }
  if (!shift) {
    shift = await Shift.findOne({ companyId }).lean();
  }

  const shiftDate =
    typeof targetDateOrPunchTime === 'string' && /^\d{4}-\d{2}-\d{2}$/.test(targetDateOrPunchTime)
      ? targetDateOrPunchTime
      : resolveShiftDate(targetDateOrPunchTime, shift);

  const { windowStart, windowEnd } = getShiftPunchWindow(shiftDate, shift);

  const rawPunches = await RawPunch.find({
    companyId,
    userId,
    punchedAt: { $gte: windowStart, $lte: windowEnd },
  })
    .sort({ punchedAt: 1 })
    .lean();

  const punches = deduplicateNearPunches(rawPunches);

  const existing = await DailyAttendance.findOne({
    companyId,
    userId,
    date: shiftDate,
  }).lean();

  if (!punches.length) {
    if (existing && (existing.status === 'ON_LEAVE' || existing.status === 'HOLIDAY')) {
      return existing;
    }
    const dayOfWeek = makeDateTime(shiftDate, '12:00').getDay();
    const isWeekOff = shift && Array.isArray(shift.weekOffDays) && shift.weekOffDays.includes(dayOfWeek);
    return DailyAttendance.findOneAndUpdate(
      { companyId, userId, date: shiftDate },
      {
        $set: {
          shiftId: shift ? shift._id : null,
          firstIn: null,
          lastOut: null,
          workedMinutes: 0,
          overtimeMinutes: 0,
          lateByMinutes: 0,
          status: isWeekOff ? 'WEEK_OFF' : 'ABSENT',
          exceptionReason: null,
        },
      },
      { upsert: true, new: true }
    );
  }

  const firstIn = new Date(punches[0].punchedAt);
  const lastOut = punches.length > 1 ? new Date(punches[punches.length - 1].punchedAt) : null;

  const shiftStart = makeDateTime(shiftDate, shift ? shift.startTime : '09:00');
  const graceMinutes = shift ? Number(shift.graceMinutes || 0) : 15;
  const fullDayMinutes = Math.round((shift ? Number(shift.fullDayThresholdHours || 8) : 8) * 60);
  const halfDayMinutes = Math.round((shift ? Number(shift.halfDayThresholdHours || 4) : 4) * 60);

  const rawLateMinutes = Math.round((firstIn - shiftStart) / 60000);
  const lateByMinutes = rawLateMinutes > graceMinutes ? rawLateMinutes : 0;

  let workedMinutes = 0;
  let overtimeMinutes = 0;
  let status = 'EXCEPTION';
  let exceptionReason = null;

  const hasOutsideGeofence = punches.some(
    (p) => p.source === 'MOBILE_GPS' && p.geo && p.geo.withinGeofence === false
  );

  if (!lastOut) {
    status = 'EXCEPTION';
    exceptionReason = hasOutsideGeofence ? 'OUTSIDE_GEOFENCE' : 'MISSING_CHECKOUT';
  } else {
    workedMinutes = Math.max(0, Math.round((lastOut - firstIn) / 60000));
    overtimeMinutes = Math.max(0, workedMinutes - fullDayMinutes);

    if (hasOutsideGeofence) {
      status = 'EXCEPTION';
      exceptionReason = 'OUTSIDE_GEOFENCE';
    } else if (workedMinutes >= fullDayMinutes) {
      status = 'PRESENT';
    } else if (workedMinutes >= halfDayMinutes) {
      status = 'HALF_DAY';
    } else {
      status = 'ABSENT';
    }
  }

  return DailyAttendance.findOneAndUpdate(
    { companyId, userId, date: shiftDate },
    {
      $set: {
        shiftId: shift ? shift._id : null,
        firstIn,
        lastOut,
        workedMinutes,
        overtimeMinutes,
        lateByMinutes,
        status,
        exceptionReason,
      },
    },
    { upsert: true, new: true }
  );
}

module.exports = {
  formatDateLocal,
  resolveShiftDate,
  recalculateDailyAttendance,
  deduplicateNearPunches,
};
