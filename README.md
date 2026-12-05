# TimeMark — Indian SME Attendance, Biometric ADMS, Leave & KYC Suite

A fast, mobile-first full-stack MVP built for 15–100 employee Indian businesses (factories, clinics, retail stores, and offices).

## Architecture

- **`/backend`**: Node.js, Express, MongoDB (Mongoose), JWT Auth (Phone + OTP), Multer (KYC uploads), `xlsx` (CA-ready Excel muster roll export), and Native ADMS HTTP Push endpoints (`/iclock/cdata`) for eSSL / ZKTeco biometric terminals.
- **`/frontend`**: React (Vite) + Tailwind CSS, mobile-first bottom nav + desktop sidebar, Lucide icons, webcam selfie + GPS geofence punching, offline punch queue (`localStorage`), Employee KYC Upload & Instant Verification, and Admin KYC Review Queue.

---

## Quick Start (Local Development)

### 1. Prerequisites
- Node.js 18+
- MongoDB running locally on `mongodb://127.0.0.1:27017` (or a MongoDB Atlas URI)

### 2. Configure Environment Variables
Copy `.env.example` into `/backend/.env`:

```bash
cp backend/.env.example backend/.env
```

Key environment variables in `backend/.env`:
```env
PORT=5000
MONGODB_URI=mongodb://127.0.0.1:27017/timemark
JWT_SECRET=timemark_super_secret_dev_key_change_in_prod
DEV_OTP=123456

# Instant KYC Verification (MOCK | SANDBOX)
KYC_MODE=MOCK
SANDBOX_API_KEY=your_sandbox_api_key_here
SANDBOX_API_SECRET=your_sandbox_api_secret_here
SANDBOX_API_BASE_URL=https://test-api.sandbox.co.in
```

### 3. Install Dependencies & Seed Sample Data
```bash
cd backend
npm install
npm run seed
```

This seeds **Apex Precision Works** with:
- 2 branches (with Pune MIDC geofence coordinates)
- 2 shifts (`General Day Shift` 09:00–18:00 + `CNC Night Shift` 22:00–06:00)
- 1 eSSL biometric device (`ESSL-APX-202601`)
- 1 Admin, 1 Manager, 5 Employees, 10 days of attendance, pending leave/regularization requests, and sample KYC documents.

### 4. Run Backend & Frontend
Terminal 1 (Backend on `http://localhost:5000`):
```bash
cd backend
npm run dev
```

Terminal 2 (Frontend on `http://localhost:5173`):
```bash
cd frontend
npm install
npm run dev
```

---

## Demo Login Accounts (Dev OTP: `123456`)
| Role | Name | Mobile Number |
| :--- | :--- | :--- |
| **Admin** | Rajesh Kulkarni | `9876543210` |
| **Manager** | Priya Deshmukh | `9876543211` |
| **Employee** | Amit Patil | `9876543212` |
| **Employee** | Sneha Joshi | `9876543213` |

---

## Testing Native ADMS Biometric Push (Zero-PC)
You can either click **"Simulate Biometric Punch"** inside **Admin → Biometric Devices**, or curl the live eSSL/ZKTeco ADMS endpoint directly:

```bash
# 1. Terminal Handshake / Heartbeat
curl "http://localhost:5000/iclock/cdata?SN=ESSL-APX-202601"

# 2. Push Attendance Log (tab-separated PIN, timestamp, status, verifyMode)
curl -X POST "http://localhost:5000/iclock/cdata?SN=ESSL-APX-202601&table=ATTLOG" \
  -H "Content-Type: text/plain" \
  --data-binary $'103\t2026-12-04 09:08:00\t0\t1\n'
```

## Testing Employee KYC & Admin Review Queue
- In `KYC_MODE=MOCK` (default), uploading a valid PAN (e.g., `ABCDE1234F`) with a matching employee name auto-verifies (`AUTO_VERIFIED`).
- To test the **Admin KYC Verification Queue**, upload a PAN starting with `ZZZ` (e.g., `ZZZPS9876K`) or a mismatched name—it automatically routes to `UNDER_REVIEW` for side-by-side Admin approval, re-upload request, rejection, or API re-check.
- Switch `KYC_MODE=SANDBOX` and set `SANDBOX_API_KEY` + `SANDBOX_API_SECRET` in `backend/.env` to call Sandbox.co.in live test APIs.
