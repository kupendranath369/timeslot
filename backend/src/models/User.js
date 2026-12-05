const mongoose = require('mongoose');

const userSchema = new mongoose.Schema(
  {
    companyId: {
      type: mongoose.Schema.Types.ObjectId,
      ref: 'Company',
      required: true,
      index: true,
    },
    empCode: { type: String, required: true, trim: true },
    biometricEnrollId: { type: String, trim: true, index: true },
    name: { type: String, required: true, trim: true },
    phone: { type: String, required: true, trim: true },
    role: {
      type: String,
      enum: ['EMPLOYEE', 'MANAGER', 'ADMIN'],
      default: 'EMPLOYEE',
    },
    branchId: { type: String, default: '' },
    managerId: { type: mongoose.Schema.Types.ObjectId, ref: 'User', default: null },
    shiftId: { type: mongoose.Schema.Types.ObjectId, ref: 'Shift', default: null },
    salary: {
      type: {
        type: String,
        enum: ['MONTHLY', 'DAILY'],
        default: 'MONTHLY',
      },
      baseAmount: { type: Number, default: 20000 },
      overtimeHourlyRate: { type: Number, default: 150 },
      advances: { type: Number, default: 0 },
    },
    kyc: {
      aadhaar: { type: String, default: '' },
      pan: { type: String, default: '' },
      uan: { type: String, default: '' },
      bankAccount: { type: String, default: '' },
      ifsc: { type: String, default: '' },
    },
    leaveBalances: {
      CL: { type: Number, default: 6 },
      SL: { type: Number, default: 6 },
      PL: { type: Number, default: 12 },
    },
    isActive: { type: Boolean, default: true },
  },
  { timestamps: true }
);

userSchema.index({ companyId: 1, phone: 1 }, { unique: true });
userSchema.index({ companyId: 1, empCode: 1 }, { unique: true });
userSchema.index({ companyId: 1, biometricEnrollId: 1 });

module.exports = mongoose.model('User', userSchema);
