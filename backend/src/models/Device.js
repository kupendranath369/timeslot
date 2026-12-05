const mongoose = require('mongoose');

const deviceSchema = new mongoose.Schema(
  {
    companyId: {
      type: mongoose.Schema.Types.ObjectId,
      ref: 'Company',
      required: true,
      index: true,
    },
    branchId: { type: String, default: '' },
    name: { type: String, default: 'Main Gate Terminal', trim: true },
    serialNumber: { type: String, required: true, unique: true, trim: true },
    commKey: { type: String, default: '0' },
    brand: {
      type: String,
      enum: ['ESSL', 'ZKTECO', 'BIOMAX'],
      default: 'ESSL',
    },
    lastHeartbeatAt: { type: Date, default: null },
    status: {
      type: String,
      enum: ['ONLINE', 'OFFLINE'],
      default: 'OFFLINE',
    },
  },
  { timestamps: true }
);

module.exports = mongoose.model('Device', deviceSchema);
