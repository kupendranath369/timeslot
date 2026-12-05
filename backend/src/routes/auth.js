const express = require('express');
const jwt = require('jsonwebtoken');
const router = express.Router();
const User = require('../models/User');
const Company = require('../models/Company');
const Shift = require('../models/Shift');
const { authMiddleware } = require('../middleware/auth');

function normalizePhone(phone) {
  return String(phone || '').replace(/\D/g, '').slice(-10);
}

router.post('/send-otp', async (req, res) => {
  try {
    const phone = normalizePhone(req.body.phone);
    if (phone.length !== 10) {
      return res.status(400).json({ error: 'Please enter a valid 10-digit Indian mobile number' });
    }

    const user = await User.findOne({ phone, isActive: true }).lean();
    if (!user) {
      return res.status(404).json({
        error: 'No active employee found with this phone number. Use a demo account or ask Admin to add you.',
      });
    }

    const devOtp = process.env.DEV_OTP || '123456';
    return res.json({
      success: true,
      message: `OTP sent to +91-${phone} (Dev mode OTP: ${devOtp})`,
      devHint: process.env.NODE_ENV !== 'production' ? devOtp : undefined,
    });
  } catch (err) {
    return res.status(500).json({ error: err.message });
  }
});

router.post('/verify-otp', async (req, res) => {
  try {
    const phone = normalizePhone(req.body.phone);
    const otp = String(req.body.otp || '').trim();
    const expectedOtp = process.env.DEV_OTP || '123456';

    if (phone.length !== 10) {
      return res.status(400).json({ error: 'Invalid phone number' });
    }
    if (otp !== expectedOtp) {
      return res.status(401).json({ error: `Invalid OTP. Use ${expectedOtp} in dev mode.` });
    }

    const user = await User.findOne({ phone, isActive: true })
      .populate('shiftId')
      .lean();
    if (!user) {
      return res.status(404).json({ error: 'Account not found or inactive' });
    }

    const company = await Company.findById(user.companyId).lean();
    const secret = process.env.JWT_SECRET || 'timemark_super_secret_dev_key';
    const token = jwt.sign(
      {
        userId: String(user._id),
        companyId: String(user.companyId),
        role: user.role,
      },
      secret,
      { expiresIn: process.env.JWT_EXPIRES_IN || '7d' }
    );

    return res.json({
      token,
      user,
      company,
    });
  } catch (err) {
    return res.status(500).json({ error: err.message });
  }
});

router.get('/me', authMiddleware, async (req, res) => {
  try {
    const [user, company] = await Promise.all([
      User.findById(req.user._id).populate('shiftId').lean(),
      Company.findById(req.companyId).lean(),
    ]);

    let shift = user.shiftId;
    if (!shift) {
      shift = await Shift.findOne({ companyId: req.companyId }).lean();
    }

    const branch =
      (company?.branches || []).find((b) => b.branchId === user.branchId) ||
      company?.branches?.[0] ||
      null;

    return res.json({ user, company, shift, branch });
  } catch (err) {
    return res.status(500).json({ error: err.message });
  }
});

module.exports = router;
