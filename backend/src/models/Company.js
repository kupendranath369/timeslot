const mongoose = require('mongoose');

const branchSchema = new mongoose.Schema(
  {
    branchId: { type: String, required: true },
    name: { type: String, required: true, trim: true },
    lat: { type: Number, required: true },
    lng: { type: Number, required: true },
    geofenceRadiusMeters: { type: Number, default: 150 },
  },
  { _id: false }
);

const companySchema = new mongoose.Schema(
  {
    name: { type: String, required: true, trim: true },
    ownerId: { type: mongoose.Schema.Types.ObjectId, ref: 'User', default: null },
    branches: { type: [branchSchema], default: [] },
    leavePolicy: {
      CL: { type: Number, default: 6 },
      SL: { type: Number, default: 6 },
      PL: { type: Number, default: 12 },
    },
  },
  { timestamps: true }
);

module.exports = mongoose.model('Company', companySchema);
