const express = require('express');
const router = express.Router();
const Company = require('../models/Company');
const { authMiddleware, requireRole } = require('../middleware/auth');
const {
  buildMonthlyMusterRoll,
  generateMusterRollExcelBuffer,
} = require('../services/payrollService');

function getDefaultMonth() {
  const now = new Date();
  return `${now.getFullYear()}-${String(now.getMonth() + 1).padStart(2, '0')}`;
}

/**
 * GET /api/payroll/preview?month=YYYY-MM
 */
router.get(
  '/preview',
  authMiddleware,
  requireRole('ADMIN', 'MANAGER'),
  async (req, res) => {
    try {
      const month = String(req.query.month || getDefaultMonth());
      const data = await buildMonthlyMusterRoll(req.companyId, month);
      return res.json(data);
    } catch (err) {
      return res.status(500).json({ error: err.message });
    }
  }
);

/**
 * GET /api/payroll/my-payslip?month=YYYY-MM
 */
router.get('/my-payslip', authMiddleware, async (req, res) => {
  try {
    const month = String(req.query.month || getDefaultMonth());
    const [data, company] = await Promise.all([
      buildMonthlyMusterRoll(req.companyId, month),
      Company.findById(req.companyId).lean(),
    ]);
    const myRow = data.rows.find((r) => String(r.userId) === String(req.user._id)) || null;
    return res.json({
      month,
      companyName: company?.name || 'TimeMark SME',
      payslip: myRow,
    });
  } catch (err) {
    return res.status(500).json({ error: err.message });
  }
});

/**
 * GET /api/payroll/export?month=YYYY-MM
 * Returns downloadable .xlsx CA-ready muster roll.
 */
router.get(
  '/export',
  authMiddleware,
  requireRole('ADMIN', 'MANAGER'),
  async (req, res) => {
    try {
      const month = String(req.query.month || getDefaultMonth());
      const [data, company] = await Promise.all([
        buildMonthlyMusterRoll(req.companyId, month),
        Company.findById(req.companyId).lean(),
      ]);

      const buffer = generateMusterRollExcelBuffer(
        company?.name || 'TimeMark',
        month,
        data.rows
      );

      const safeCompany = (company?.name || 'TimeMark').replace(/[^a-zA-Z0-9]+/g, '_');
      const filename = `${safeCompany}_MusterRoll_${month}.xlsx`;

      res.setHeader(
        'Content-Type',
        'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet'
      );
      res.setHeader('Content-Disposition', `attachment; filename="${filename}"`);
      return res.send(buffer);
    } catch (err) {
      return res.status(500).json({ error: err.message });
    }
  }
);

module.exports = router;
