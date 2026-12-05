const mongoose = require('mongoose');

const shiftSchema = new mongoose.Schema(
  {
    companyId: {
      type: mongoose.Schema.Types.ObjectId,
      ref: 'Company',
      required: true,
      index: true,
    },
    name: { type: String, required: true, trim: true },
    startTime: { type: String, required: true, default: '09:00' }, // HH:mm
    endTime: { type: String, required: true, default: '18:00' }, // HH:mm
    isNightShift: { type: Boolean, default: false },
    graceMinutes: { type: Number, default: 15 },
    halfDayThresholdHours: { type: Number, default: 4 },
    fullDayThresholdHours: { type: Number, default: 8 },
    weekOffDays: { type: [Number], default: [0] }, // 0=Sunday .. 6=Saturday
  },
  { timestamps: true }
);

module.exports = mongoose.model('Shift', shiftSchema);
