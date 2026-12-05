const mongoose = require('mongoose');

const dailyAttendanceSchema = new mongoose.Schema(
  {
    companyId: {
      type: mongoose.Schema.Types.ObjectId,
      ref: 'Company',
      required: true,
      index: true,
    },
    userId: {
      type: mongoose.Schema.Types.ObjectId,
      ref: 'User',
      required: true,
      index: true,
    },
    date: { type: String, required: true }, // YYYY-MM-DD
    shiftId: { type: mongoose.Schema.Types.ObjectId, ref: 'Shift', default: null },
    firstIn: { type: Date, default: null },
    lastOut: { type: Date, default: null },
    workedMinutes: { type: Number, default: 0 },
    overtimeMinutes: { type: Number, default: 0 },
    lateByMinutes: { type: Number, default: 0 },
    status: {
      type: String,
      enum: [
        'PRESENT',
        'HALF_DAY',
        'ABSENT',
        'ON_LEAVE',
        'WEEK_OFF',
        'HOLIDAY',
        'EXCEPTION',
      ],
      default: 'ABSENT',
    },
    exceptionReason: {
      type: String,
      enum: ['MISSING_CHECKOUT', 'OUTSIDE_GEOFENCE', null],
      default: null,
    },
  },
  { timestamps: true }
);

dailyAttendanceSchema.index(
  { companyId: 1, userId: 1, date: 1 },
  { unique: true }
);

module.exports = mongoose.model('DailyAttendance', dailyAttendanceSchema);
