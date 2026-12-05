const express = require('express');
const router = express.Router();
const KycDocument = require('../models/KycDocument');
const User = require('../models/User');
const { authMiddleware, requireRole } = require('../middleware/auth');
const { kycUpload } = require('../middleware/upload');
const { verifyKycDocument, maskDocNumber } = require('../services/kycVerifier');

async function syncVerifiedKycToUser(userId, doc) {
  const updateFields = {};
  if (doc.docType === 'PAN') updateFields['kyc.pan'] = doc.docNumber;
  if (doc.docType === 'AADHAAR') updateFields['kyc.aadhaar'] = doc.docNumber;
  if (doc.docType === 'BANK_PASSBOOK') {
    updateFields['kyc.bankAccount'] = doc.docNumber;
    if (doc.ifsc) updateFields['kyc.ifsc'] = doc.ifsc;
  }
  if (Object.keys(updateFields).length > 0) {
    await User.updateOne({ _id: userId }, { $set: updateFields });
  }
}

/**
 * POST /api/kyc/upload
 * Accepts document image/PDF (Multer, max 5MB), docType, docNumber, nameAsPerDoc, dob, consent="Y"
 */
router.post(
  '/kyc/upload',
  authMiddleware,
  (req, res, next) => {
    kycUpload.single('document')(req, res, (err) => {
      if (err) {
        return res.status(400).json({ error: err.message });
      }
      next();
    });
  },
  async (req, res) => {
    try {
      const { docType, docNumber, nameAsPerDoc, dob, ifsc, consent, reasonText } = req.body;

      if (!req.file) {
        return res.status(400).json({ error: 'Please upload a JPG, PNG, or PDF document (max 5MB)' });
      }
      if (!['PAN', 'AADHAAR', 'BANK_PASSBOOK', 'ADDRESS_PROOF'].includes(docType)) {
        return res.status(400).json({ error: 'Invalid docType' });
      }
      if (!docNumber || !nameAsPerDoc) {
        return res.status(400).json({ error: 'docNumber and nameAsPerDoc are required' });
      }
      if (consent !== 'Y' && consent !== true && consent !== 'true') {
        return res.status(400).json({ error: 'Explicit user consent (consent: "Y") is required' });
      }

      const rawDocNumber = String(docNumber).replace(/\s+/g, '').toUpperCase();
      const maskedNumber = maskDocNumber(docType, rawDocNumber);
      const fileUrl = `/uploads/kyc/${req.file.filename}`;

      const verification = await verifyKycDocument({
        docType,
        docNumber: rawDocNumber,
        nameAsPerDoc: String(nameAsPerDoc).trim(),
        dob: dob || '',
        employeeName: req.user.name,
        reason: reasonText || 'Employee KYC verification for payroll compliance',
      });

      const kycDoc = await KycDocument.create({
        companyId: req.companyId,
        userId: req.user._id,
        docType,
        docNumber: maskedNumber,
        rawDocNumber,
        nameAsPerDoc: String(nameAsPerDoc).trim(),
        dob: dob || '',
        ifsc: String(ifsc || '').trim().toUpperCase(),
        fileUrl,
        mimeType: req.file.mimetype,
        status: verification.status,
        apiVerification: verification.apiVerification,
        consent: {
          given: true,
          timestamp: new Date(),
          reasonText:
            reasonText || 'Employee KYC verification for payroll and statutory compliance',
        },
      });

      if (kycDoc.status === 'AUTO_VERIFIED') {
        await syncVerifiedKycToUser(req.user._id, kycDoc);
      }

      const safeDoc = kycDoc.toObject();
      delete safeDoc.rawDocNumber;

      return res.status(201).json({
        success: true,
        kycMode: (process.env.KYC_MODE || 'MOCK').toUpperCase(),
        document: safeDoc,
      });
    } catch (err) {
      return res.status(500).json({ error: err.message });
    }
  }
);

/**
 * GET /api/kyc/my-documents
 */
router.get('/kyc/my-documents', authMiddleware, async (req, res) => {
  try {
    const documents = await KycDocument.find({
      companyId: req.companyId,
      userId: req.user._id,
    })
      .populate('adminAction.reviewedBy', 'name empCode')
      .sort({ createdAt: -1 })
      .lean();

    return res.json({
      kycMode: (process.env.KYC_MODE || 'MOCK').toUpperCase(),
      documents,
    });
  } catch (err) {
    return res.status(500).json({ error: err.message });
  }
});

/**
 * GET /api/admin/kyc/pending
 * Lists UNDER_REVIEW and PENDING documents (or all if ?status=ALL).
 */
router.get(
  '/admin/kyc/pending',
  authMiddleware,
  requireRole('ADMIN', 'MANAGER'),
  async (req, res) => {
    try {
      const filterStatus = String(req.query.status || 'PENDING_QUEUE').toUpperCase();
      const query = { companyId: req.companyId };
      if (filterStatus === 'PENDING_QUEUE') {
        query.status = { $in: ['UNDER_REVIEW', 'PENDING'] };
      } else if (filterStatus !== 'ALL') {
        query.status = filterStatus;
      }

      const documents = await KycDocument.find(query)
        .populate('userId', 'name empCode phone branchId role')
        .populate('adminAction.reviewedBy', 'name empCode')
        .sort({ createdAt: -1 })
        .lean();

      return res.json({
        kycMode: (process.env.KYC_MODE || 'MOCK').toUpperCase(),
        documents,
      });
    } catch (err) {
      return res.status(500).json({ error: err.message });
    }
  }
);

/**
 * PATCH /api/admin/kyc/:docId/review
 * Admin sets status to APPROVED, REUPLOAD_REQUIRED, or REJECTED with reason & remarks.
 */
router.patch(
  '/admin/kyc/:docId/review',
  authMiddleware,
  requireRole('ADMIN', 'MANAGER'),
  async (req, res) => {
    try {
      const { status, reason, remarks } = req.body;
      if (!['APPROVED', 'REUPLOAD_REQUIRED', 'REJECTED'].includes(status)) {
        return res.status(400).json({
          error: 'status must be APPROVED, REUPLOAD_REQUIRED, or REJECTED',
        });
      }

      const doc = await KycDocument.findOne({
        _id: req.params.docId,
        companyId: req.companyId,
      });
      if (!doc) {
        return res.status(404).json({ error: 'KYC document not found' });
      }

      doc.status = status;
      doc.adminAction = {
        reviewedBy: req.user._id,
        reason: reason || '',
        remarks: remarks || '',
        reviewedAt: new Date(),
      };
      await doc.save();

      if (status === 'APPROVED') {
        await syncVerifiedKycToUser(doc.userId, doc);
      }

      const populated = await KycDocument.findById(doc._id)
        .populate('userId', 'name empCode phone branchId role')
        .populate('adminAction.reviewedBy', 'name empCode')
        .lean();

      return res.json({ success: true, document: populated });
    } catch (err) {
      return res.status(500).json({ error: err.message });
    }
  }
);

/**
 * POST /api/admin/kyc/:docId/rerun-api
 * Manually re-trigger the PAN/Bank verification API if it timed out or needs refresh.
 */
router.post(
  '/admin/kyc/:docId/rerun-api',
  authMiddleware,
  requireRole('ADMIN', 'MANAGER'),
  async (req, res) => {
    try {
      const doc = await KycDocument.findOne({
        _id: req.params.docId,
        companyId: req.companyId,
      })
        .select('+rawDocNumber')
        .populate('userId', 'name empCode phone');

      if (!doc) {
        return res.status(404).json({ error: 'KYC document not found' });
      }

      const verification = await verifyKycDocument({
        docType: doc.docType,
        docNumber: doc.rawDocNumber,
        nameAsPerDoc: doc.nameAsPerDoc,
        dob: doc.dob,
        employeeName: doc.userId?.name || doc.nameAsPerDoc,
        reason: doc.consent?.reasonText || 'Admin re-verification of employee KYC',
      });

      doc.status = verification.status;
      doc.apiVerification = verification.apiVerification;
      await doc.save();

      if (doc.status === 'AUTO_VERIFIED') {
        await syncVerifiedKycToUser(doc.userId._id || doc.userId, doc);
      }

      const safeDoc = await KycDocument.findById(doc._id)
        .populate('userId', 'name empCode phone branchId role')
        .populate('adminAction.reviewedBy', 'name empCode')
        .lean();

      return res.json({ success: true, document: safeDoc });
    } catch (err) {
      return res.status(500).json({ error: err.message });
    }
  }
);

module.exports = router;
