const mongoose = require('mongoose');

const kycDocumentSchema = new mongoose.Schema(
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
    docType: {
      type: String,
      enum: ['PAN', 'AADHAAR', 'BANK_PASSBOOK', 'ADDRESS_PROOF'],
      required: true,
    },
    docNumber: { type: String, required: true, trim: true }, // Masked for display e.g. XXXXX1234F
    rawDocNumber: { type: String, required: true, select: false }, // Used only for API re-runs
    nameAsPerDoc: { type: String, required: true, trim: true },
    dob: { type: String, default: '' }, // YYYY-MM-DD or DD/MM/YYYY
    ifsc: { type: String, default: '', trim: true },
    fileUrl: { type: String, required: true },
    mimeType: { type: String, default: 'image/jpeg' },
    status: {
      type: String,
      enum: [
        'PENDING',
        'AUTO_VERIFIED',
        'UNDER_REVIEW',
        'APPROVED',
        'REUPLOAD_REQUIRED',
        'REJECTED',
      ],
      default: 'PENDING',
      index: true,
    },
    apiVerification: {
      provider: { type: String, default: '' },
      verifiedName: { type: String, default: '' },
      nameMatchScore: { type: Number, default: 0 },
      referenceId: { type: String, default: '' },
      verifiedAt: { type: Date, default: null },
      rawStatus: { type: String, default: '' },
      errorMessage: { type: String, default: '' },
    },
    adminAction: {
      reviewedBy: { type: mongoose.Schema.Types.ObjectId, ref: 'User', default: null },
      reason: { type: String, default: '' },
      remarks: { type: String, default: '' },
      reviewedAt: { type: Date, default: null },
    },
    consent: {
      given: { type: Boolean, required: true },
      timestamp: { type: Date, default: Date.now },
      reasonText: {
        type: String,
        default: 'Employee KYC verification for payroll and statutory compliance',
      },
    },
  },
  { timestamps: true }
);

kycDocumentSchema.index({ companyId: 1, status: 1, createdAt: -1 });
kycDocumentSchema.index({ companyId: 1, userId: 1, docType: 1 });

module.exports = mongoose.model('KycDocument', kycDocumentSchema);
