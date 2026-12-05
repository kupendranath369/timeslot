const fs = require('fs');
const path = require('path');
const multer = require('multer');

const kycUploadDir = path.join(__dirname, '..', '..', 'uploads', 'kyc');
fs.mkdirSync(kycUploadDir, { recursive: true });

const storage = multer.diskStorage({
  destination: (_req, _file, cb) => {
    cb(null, kycUploadDir);
  },
  filename: (req, file, cb) => {
    const ext = path.extname(file.originalname || '').toLowerCase() || '.jpg';
    const safeExt = ['.jpg', '.jpeg', '.png', '.pdf'].includes(ext) ? ext : '.jpg';
    const userId = req.user ? String(req.user._id) : 'anon';
    cb(null, `kyc_${userId}_${Date.now()}${safeExt}`);
  },
});

const allowedMimeTypes = new Set([
  'image/jpeg',
  'image/jpg',
  'image/png',
  'application/pdf',
]);

function fileFilter(_req, file, cb) {
  if (allowedMimeTypes.has(file.mimetype)) {
    cb(null, true);
  } else {
    cb(new Error('Only JPG, PNG, and PDF files are allowed for KYC uploads'));
  }
}

const kycUpload = multer({
  storage,
  limits: { fileSize: 5 * 1024 * 1024 }, // 5MB max
  fileFilter,
});

module.exports = { kycUpload, kycUploadDir };
