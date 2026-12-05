const express = require('express');
const router = express.Router();
const Device = require('../models/Device');
const User = require('../models/User');
const RawPunch = require('../models/RawPunch');
const { recalculateDailyAttendance } = require('../services/attendanceEngine');

// Parse raw plain-text body specifically for ADMS push terminals
const rawTextParser = express.text({ type: '*/*', limit: '2mb' });

const VERIFY_MODES = {
  0: 'PASSWORD',
  1: 'FINGERPRINT',
  2: 'CARD',
  3: 'PASSWORD',
  4: 'CARD',
  15: 'FACE',
};

function parseAdmsTimestamp(tsStr) {
  // Format: "YYYY-MM-DD HH:mm:ss" -> treat as local server time
  const cleaned = String(tsStr || '').trim().replace(' ', 'T');
  const dt = new Date(cleaned);
  return Number.isNaN(dt.getTime()) ? new Date() : dt;
}

async function handleCdataGet(req, res) {
  try {
    const sn = String(req.query.SN || req.query.sn || '').trim();
    if (!sn) {
      return res.status(400).type('text/plain').send('ERROR: Missing SN');
    }

    const device = await Device.findOneAndUpdate(
      { serialNumber: sn },
      { $set: { lastHeartbeatAt: new Date(), status: 'ONLINE' } },
      { new: true }
    );

    if (!device) {
      return res.status(404).type('text/plain').send('ERROR: Unknown Device');
    }

    const responseText = [
      `GET OPTION FROM: ${sn}`,
      'ATTLOGStamp=None',
      'TransInterval=1',
      'Realtime=1',
      'Encrypt=None',
    ].join('\n');

    return res.status(200).type('text/plain').send(responseText);
  } catch (err) {
    console.error('[ADMS GET cdata]', err);
    return res.status(500).type('text/plain').send('ERROR');
  }
}

async function handleCdataPost(req, res) {
  try {
    const sn = String(req.query.SN || req.query.sn || '').trim();
    const table = String(req.query.table || '').toUpperCase();

    if (!sn) {
      return res.status(400).type('text/plain').send('ERROR: Missing SN');
    }

    const device = await Device.findOneAndUpdate(
      { serialNumber: sn },
      { $set: { lastHeartbeatAt: new Date(), status: 'ONLINE' } },
      { new: true }
    );

    if (!device) {
      return res.status(404).type('text/plain').send('ERROR: Unknown Device');
    }

    if (table !== 'ATTLOG') {
      return res.status(200).type('text/plain').send('OK');
    }

    const bodyText = typeof req.body === 'string' ? req.body : '';
    const lines = bodyText
      .split(/\r?\n/)
      .map((l) => l.trim())
      .filter(Boolean);

    const affectedPairs = new Map();

    for (const line of lines) {
      // Tab-separated: PIN\tYYYY-MM-DD HH:mm:ss\tStatus\tVerifyType\t...
      const parts = line.split('\t');
      if (parts.length < 2) continue;

      const pin = parts[0].trim();
      const punchedAt = parseAdmsTimestamp(parts[1]);
      const inOutState = (parts[2] || '0').trim();
      const verifyCode = Number(parts[3] || 1);
      const verifyMode = VERIFY_MODES[verifyCode] || 'FINGERPRINT';

      const user = await User.findOne({
        companyId: device.companyId,
        biometricEnrollId: pin,
      }).lean();

      try {
        await RawPunch.create({
          companyId: device.companyId,
          userId: user ? user._id : null,
          biometricEnrollId: pin,
          source: 'BIOMETRIC_ADMS',
          deviceSerial: sn,
          punchedAt,
          verifyMode,
          inOutState,
          geo: { lat: null, lng: null, withinGeofence: true },
          isOfflineSynced: false,
        });

        if (user) {
          const key = `${user._id}_${punchedAt.toISOString().slice(0, 10)}`;
          affectedPairs.set(key, { userId: user._id, punchedAt });
        }
      } catch (insertErr) {
        // Ignore duplicate key errors (code 11000) from ADMS retries
        if (insertErr.code !== 11000) {
          console.error('[ADMS RawPunch insert error]', insertErr.message);
        }
      }
    }

    // Trigger attendance pairing engine for all affected employees
    for (const { userId, punchedAt } of affectedPairs.values()) {
      await recalculateDailyAttendance(device.companyId, userId, punchedAt);
    }

    return res.status(200).type('text/plain').send('OK');
  } catch (err) {
    console.error('[ADMS POST cdata]', err);
    return res.status(500).type('text/plain').send('ERROR');
  }
}

async function handleGetRequest(req, res) {
  try {
    const sn = String(req.query.SN || req.query.sn || '').trim();
    if (sn) {
      await Device.findOneAndUpdate(
        { serialNumber: sn },
        { $set: { lastHeartbeatAt: new Date(), status: 'ONLINE' } }
      );
    }
    return res.status(200).type('text/plain').send('OK');
  } catch (err) {
    console.error('[ADMS getrequest]', err);
    return res.status(200).type('text/plain').send('OK');
  }
}

router.get('/cdata', handleCdataGet);
router.get('/cdata.aspx', handleCdataGet);

router.post('/cdata', rawTextParser, handleCdataPost);
router.post('/cdata.aspx', rawTextParser, handleCdataPost);

router.get('/getrequest', handleGetRequest);
router.get('/getrequest.aspx', handleGetRequest);

module.exports = router;
