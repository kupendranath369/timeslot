require('dotenv').config();
const path = require('path');
const express = require('express');
const cors = require('cors');
const connectDB = require('./config/db');

const admsRoutes = require('./routes/adms');
const authRoutes = require('./routes/auth');
const attendanceRoutes = require('./routes/attendance');
const requestsRoutes = require('./routes/requests');
const adminRoutes = require('./routes/admin');
const payrollRoutes = require('./routes/payroll');
const kycRoutes = require('./routes/kyc');

const app = express();

app.use(cors());

// Mount ADMS biometric routes BEFORE express.json so raw text body parsing works cleanly
app.use('/iclock', admsRoutes);

// JSON parser for REST APIs (allow up to 5MB for base64 selfie payloads)
app.use(express.json({ limit: '5mb' }));
app.use(express.urlencoded({ extended: true }));

// Static serving for uploaded KYC documents
app.use('/uploads', express.static(path.join(__dirname, '..', 'uploads')));

// Health check
app.get('/api/health', (_req, res) => {
  res.json({
    ok: true,
    service: 'TimeMark Backend',
    kycMode: (process.env.KYC_MODE || 'MOCK').toUpperCase(),
    timestamp: new Date().toISOString(),
  });
});

// Auth & current user
app.use('/api/auth', authRoutes);
app.get('/api/me', (req, res, next) => {
  req.url = '/me';
  authRoutes(req, res, next);
});

// Attendance & Live Dashboard
app.use('/api/attendance', attendanceRoutes);
app.get('/api/dashboard/live', (req, res, next) => {
  req.url = '/dashboard/live';
  attendanceRoutes(req, res, next);
});

// Leaves & Regularization Requests
app.use('/api/requests', requestsRoutes);

// Admin Setup (Employees, Shifts, Devices, Company)
app.use('/api', adminRoutes);

// Payroll & CA Excel Export
app.use('/api/payroll', payrollRoutes);

// Employee KYC Upload, Verification & Admin Review Queue
app.use('/api', kycRoutes);

// Global error handler
app.use((err, _req, res, _next) => {
  console.error('[Server Error]', err);
  res.status(err.status || 500).json({ error: err.message || 'Internal server error' });
});

const PORT = process.env.PORT || 5000;
const Company = require('./models/Company');
const { seedDatabase } = require('../seed');

connectDB()
  .then(async ({ isInMemory }) => {
    const existingCompanies = await Company.countDocuments();
    if (isInMemory || existingCompanies === 0) {
      console.log('[TimeMark] Auto-seeding Apex Precision Works demo data...');
      await seedDatabase({ skipConnect: true });
    }
    app.listen(PORT, () => {
      console.log(`[TimeMark] Backend running on http://localhost:${PORT}`);
      console.log(`[TimeMark] ADMS Push Endpoint: http://localhost:${PORT}/iclock/cdata`);
      console.log(`[TimeMark] KYC Mode: ${(process.env.KYC_MODE || 'MOCK').toUpperCase()}`);
    });
  })
  .catch((err) => {
    console.error('[DB Connection Failed]', err.message);
    process.exit(1);
  });
