const PAN_REGEX = /^[A-Z]{5}[0-9]{4}[A-Z]{1}$/;
const AADHAAR_REGEX = /^[0-9]{12}$/;

let cachedSandboxToken = null;
let cachedSandboxTokenExpiry = 0;

function maskDocNumber(docType, rawNumber) {
  const clean = String(rawNumber || '').replace(/\s+/g, '').toUpperCase();
  if (docType === 'PAN' && clean.length === 10) {
    return `XXXXX${clean.slice(5)}`;
  }
  if (docType === 'AADHAAR' && clean.length >= 4) {
    return `XXXX-XXXX-${clean.slice(-4)}`;
  }
  if (clean.length > 4) {
    return `${'X'.repeat(clean.length - 4)}${clean.slice(-4)}`;
  }
  return clean;
}

/**
 * Compute a 0-100 name similarity score between two names (token + Levenshtein).
 */
function computeNameMatchScore(nameA, nameB) {
  const normalize = (s) =>
    String(s || '')
      .toUpperCase()
      .replace(/[^A-Z0-9\s]/g, ' ')
      .replace(/\s+/g, ' ')
      .trim();

  const a = normalize(nameA);
  const b = normalize(nameB);
  if (!a || !b) return 0;
  if (a === b) return 100;

  // Token overlap bonus
  const tokensA = new Set(a.split(' '));
  const tokensB = new Set(b.split(' '));
  let common = 0;
  for (const t of tokensA) {
    if (tokensB.has(t)) common++;
  }
  const tokenScore = (2 * common) / (tokensA.size + tokensB.size);

  // Levenshtein distance
  const m = a.length;
  const n = b.length;
  const dp = Array.from({ length: m + 1 }, () => new Array(n + 1).fill(0));
  for (let i = 0; i <= m; i++) dp[i][0] = i;
  for (let j = 0; j <= n; j++) dp[0][j] = j;
  for (let i = 1; i <= m; i++) {
    for (let j = 1; j <= n; j++) {
      const cost = a[i - 1] === b[j - 1] ? 0 : 1;
      dp[i][j] = Math.min(
        dp[i - 1][j] + 1,
        dp[i][j - 1] + 1,
        dp[i - 1][j - 1] + cost
      );
    }
  }
  const levScore = 1 - dp[m][n] / Math.max(m, n);
  return Math.round(Math.max(tokenScore, levScore) * 100);
}

/**
 * Format YYYY-MM-DD to DD/MM/YYYY for Sandbox.co.in PAN verify payload.
 */
function formatDobForSandbox(dob) {
  const str = String(dob || '').trim();
  if (/^\d{4}-\d{2}-\d{2}$/.test(str)) {
    const [y, m, d] = str.split('-');
    return `${d}/${m}/${y}`;
  }
  return str || '01/01/1990';
}

async function getSandboxAccessToken() {
  const now = Date.now();
  if (cachedSandboxToken && now < cachedSandboxTokenExpiry) {
    return cachedSandboxToken;
  }

  const apiKey = process.env.SANDBOX_API_KEY;
  const apiSecret = process.env.SANDBOX_API_SECRET;
  const baseUrl = process.env.SANDBOX_API_BASE_URL || 'https://test-api.sandbox.co.in';

  if (!apiKey || !apiSecret) {
    throw new Error('SANDBOX_API_KEY and SANDBOX_API_SECRET must be set in environment variables');
  }

  const authRes = await fetch(`${baseUrl}/authenticate`, {
    method: 'POST',
    headers: {
      accept: 'application/json',
      'x-api-key': apiKey,
      'x-api-secret': apiSecret,
      'x-api-version': '1.0',
    },
  });

  if (!authRes.ok) {
    const text = await authRes.text();
    throw new Error(`Sandbox auth failed (${authRes.status}): ${text}`);
  }

  const authJson = await authRes.json();
  const token = authJson.access_token || authJson.data?.access_token;
  if (!token) {
    throw new Error('Sandbox auth response missing access_token');
  }

  cachedSandboxToken = token;
  cachedSandboxTokenExpiry = now + 50 * 60 * 1000; // 50 minutes
  return token;
}

async function verifyViaSandbox({ docNumber, nameAsPerDoc, dob, reason }) {
  const apiKey = process.env.SANDBOX_API_KEY;
  const baseUrl = process.env.SANDBOX_API_BASE_URL || 'https://test-api.sandbox.co.in';
  const jwtToken = await getSandboxAccessToken();

  const res = await fetch(`${baseUrl}/kyc/pan/verify`, {
    method: 'POST',
    headers: {
      accept: 'application/json',
      'content-type': 'application/json',
      'x-api-key': apiKey,
      Authorization: jwtToken,
      'x-api-version': '1.0',
    },
    body: JSON.stringify({
      '@entity': 'in.co.sandbox.kyc.pan_verification.request',
      pan: String(docNumber).trim().toUpperCase(),
      name_as_per_pan: String(nameAsPerDoc || '').trim(),
      date_of_birth: formatDobForSandbox(dob),
      consent: 'Y',
      reason: reason || 'Employee KYC verification for payroll compliance',
    }),
  });

  const data = await res.json().catch(() => ({}));
  if (!res.ok) {
    throw new Error(data.message || `Sandbox PAN verify failed (${res.status})`);
  }

  const payload = data.data || data;
  const isValid =
    String(payload.status || '').toLowerCase() === 'valid' ||
    payload.name_as_per_pan_match === true;
  const verifiedName = payload.full_name || payload.name_as_per_pan || nameAsPerDoc;
  const nameMatchScore =
    payload.name_as_per_pan_match === true
      ? Math.max(92, computeNameMatchScore(nameAsPerDoc, verifiedName))
      : computeNameMatchScore(nameAsPerDoc, verifiedName);

  const status = isValid && nameMatchScore >= 85 ? 'AUTO_VERIFIED' : 'UNDER_REVIEW';

  return {
    status,
    apiVerification: {
      provider: 'SANDBOX_CO_IN',
      verifiedName,
      nameMatchScore,
      referenceId: data.transaction_id || payload.reference_id || `SBX-${Date.now()}`,
      verifiedAt: new Date(),
      rawStatus: isValid ? 'VALID' : 'REVIEW_REQUIRED',
      errorMessage: '',
    },
  };
}

function verifyViaMock({ docType, docNumber, nameAsPerDoc, employeeName }) {
  const cleanNumber = String(docNumber || '').replace(/[\s-]+/g, '').toUpperCase();
  const referenceId = `MOCK-${docType}-${Date.now().toString().slice(-6)}`;

  if (docType === 'PAN') {
    const isFormatValid = PAN_REGEX.test(cleanNumber);
    if (!isFormatValid) {
      return {
        status: 'UNDER_REVIEW',
        apiVerification: {
          provider: 'MOCK_PAN_ENGINE',
          verifiedName: '',
          nameMatchScore: 0,
          referenceId,
          verifiedAt: new Date(),
          rawStatus: 'INVALID_FORMAT',
          errorMessage: 'PAN format did not match ^[A-Z]{5}[0-9]{4}[A-Z]{1}$',
        },
      };
    }

    // Allow easy local testing of UNDER_REVIEW by using a PAN starting with ZZZ or mismatched name
    const simulatedRegistryName = cleanNumber.startsWith('ZZZ')
      ? 'DIFFERENT NAME IN ITD'
      : (employeeName || nameAsPerDoc || '').toUpperCase();

    const nameMatchScore = computeNameMatchScore(nameAsPerDoc, simulatedRegistryName);
    const status = nameMatchScore >= 85 ? 'AUTO_VERIFIED' : 'UNDER_REVIEW';

    return {
      status,
      apiVerification: {
        provider: 'MOCK_PAN_ENGINE',
        verifiedName: simulatedRegistryName,
        nameMatchScore,
        referenceId,
        verifiedAt: new Date(),
        rawStatus: 'VALID',
        errorMessage: '',
      },
    };
  }

  if (docType === 'AADHAAR') {
    const valid = AADHAAR_REGEX.test(cleanNumber);
    const nameMatchScore = valid ? computeNameMatchScore(nameAsPerDoc, employeeName || nameAsPerDoc) : 0;
    return {
      status: valid && nameMatchScore >= 85 ? 'AUTO_VERIFIED' : 'UNDER_REVIEW',
      apiVerification: {
        provider: 'MOCK_UIDAI_CHECK',
        verifiedName: valid ? (employeeName || nameAsPerDoc).toUpperCase() : '',
        nameMatchScore,
        referenceId,
        verifiedAt: new Date(),
        rawStatus: valid ? 'VALID' : 'MANUAL_CHECK',
        errorMessage: valid ? '' : 'Aadhaar requires 12 digits; sent for manual review',
      },
    };
  }

  // BANK_PASSBOOK or ADDRESS_PROOF
  const nameMatchScore = computeNameMatchScore(nameAsPerDoc, employeeName || nameAsPerDoc);
  const autoPass = docType === 'BANK_PASSBOOK' && cleanNumber.length >= 9 && nameMatchScore >= 85;
  return {
    status: autoPass ? 'AUTO_VERIFIED' : 'UNDER_REVIEW',
    apiVerification: {
      provider: docType === 'BANK_PASSBOOK' ? 'MOCK_PENNY_DROP' : 'MANUAL_DOCUMENT_CHECK',
      verifiedName: (employeeName || nameAsPerDoc || '').toUpperCase(),
      nameMatchScore,
      referenceId,
      verifiedAt: new Date(),
      rawStatus: autoPass ? 'VALID' : 'MANUAL_REVIEW',
      errorMessage: '',
    },
  };
}

/**
 * Main entrypoint for instant KYC verification.
 */
async function verifyKycDocument({
  docType,
  docNumber,
  nameAsPerDoc,
  dob,
  employeeName,
  reason,
}) {
  const mode = (process.env.KYC_MODE || 'MOCK').toUpperCase();

  if (mode === 'SANDBOX' && docType === 'PAN') {
    try {
      return await verifyViaSandbox({ docNumber, nameAsPerDoc, dob, reason });
    } catch (err) {
      return {
        status: 'UNDER_REVIEW',
        apiVerification: {
          provider: 'SANDBOX_CO_IN',
          verifiedName: '',
          nameMatchScore: 0,
          referenceId: `SBX-ERR-${Date.now()}`,
          verifiedAt: new Date(),
          rawStatus: 'API_ERROR',
          errorMessage: err.message,
        },
      };
    }
  }

  return verifyViaMock({ docType, docNumber, nameAsPerDoc, employeeName });
}

module.exports = {
  verifyKycDocument,
  maskDocNumber,
  computeNameMatchScore,
  PAN_REGEX,
};
