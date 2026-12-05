const mongoose = require('mongoose');

const rawPunchSchema = new mongoose.Schema(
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
      default: null,
      index: true,
    },
    biometricEnrollId: { type: String, required: true, trim: true },
    source: {
      type: String,
      enum: ['BIOMETRIC_ADMS', 'MOBILE_GPS', 'MANUAL_REG'],
      required: true,
    },
    deviceSerial: { type: String, default: null },
    punchedAt: { type: Date, required: true, index: true },
    verifyMode: { type: String, default: 'FINGERPRINT' },
    inOutState: { type: String, default: '0' },
    geo: {
      lat: { type: Number, default: null },
      lng: { type: Number, default: null },
      withinGeofence: { type: Boolean, default: true },
      distanceMeters: { type: Number, default: null },
    },
    selfieUrl: { type: String, default: null },
    isOfflineSynced: { type: Boolean, default: false },
  },
  { timestamps: true }
);

// Critical Unique Index to deduplicate ADMS retries and offline sync replays
rawPunchSchema.index(
  { companyId: 1, biometricEnrollId: 1, punchedAt: 1 },
  { unique: true }
);

module.exports = mongoose.model('RawPunch', rawPunchSchema);
