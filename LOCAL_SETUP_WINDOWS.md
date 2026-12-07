# Clock-In — Independent Local Setup Guide (Windows)

This guide explains how to run the **Clock-In** multi-tenant HRMS & Smart Attendance application completely independently on Windows without any Emergent platform dependencies.

---

## Prerequisites

- **Python** 3.11+ (tested on Python 3.15.2)
- **Node.js** 20+ and **Yarn** (`corepack enable` or `npm install -g yarn`)
- **MongoDB** 7.0+ or 8.0+ (local Windows service or portable `mongod.exe`)

---

## 1. MongoDB Setup

Start MongoDB locally on port `27017`:

```powershell
# Example with portable MongoDB
& "C:\path\to\mongodb\bin\mongod.exe" --dbpath "C:\path\to\mongodb\data" --port 27017
```

Or start the installed Windows MongoDB service:

```powershell
Start-Service MongoDB
```

---

## 2. Backend Setup (`timeslot/backend`)

```powershell
cd timeslot\backend
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
```

Create `.env` from `.env.example`:

```powershell
Copy-Item .env.example .env
```

Edit `.env` and set a strong `JWT_SECRET` (at least 32 random characters). Verify `MONGO_URL=mongodb://127.0.0.1:27017`, `DB_NAME=timeslot_hrms`, `STORAGE_BACKEND=local`, and `ENABLE_DEMO_ACCOUNTS=false`.

Start the FastAPI backend on port `8001`:

```powershell
.\.venv\Scripts\uvicorn.exe server:app --host 127.0.0.1 --port 8001 --reload
```

Verify the API is up:

```powershell
Invoke-RestMethod http://127.0.0.1:8001/api/health
```

---

## 3. Frontend Setup (`timeslot/frontend`)

```powershell
cd timeslot\frontend
yarn.cmd install
Copy-Item .env.example .env
```

Ensure `.env` contains:

```dotenv
EXPO_PUBLIC_BACKEND_URL=http://localhost:8001
```

Start the Expo Web dev server on port `3000`:

```powershell
yarn.cmd expo start --web --port 3000
```

Open `http://localhost:3000` in your browser.

---

## 4. Storage Configuration

- **Development (`STORAGE_BACKEND=local`):** Uploaded files (receipts, documents, profile photos) are stored privately under `timeslot/backend/uploads/` (gitignored) and served only through authenticated endpoints or short-lived resource tokens (`?rt=`).
- **Production (`STORAGE_BACKEND=r2` or `s3`):** Configure `S3_BUCKET`, `S3_ENDPOINT_URL`, `S3_REGION`, `S3_ACCESS_KEY_ID`, and `S3_SECRET_ACCESS_KEY` in `.env` and install `boto3`. Keep buckets private; never enable public read access.

---

## 5. Verification Commands

```powershell
# Backend OpenAPI / import check
cd timeslot\backend
.\.venv\Scripts\python.exe -c "import server; print('Routes:', len(server.app.openapi()['paths']))"

# Frontend TypeScript & ESLint checks
cd ..\frontend
yarn.cmd tsc --noEmit
yarn.cmd lint
```

---

## 6. Troubleshooting (Windows)

- **PowerShell `yarn` execution policy error:** Use `yarn.cmd` instead of `yarn`.
- **PowerShell command chaining:** Windows PowerShell 5.1 does not support `&&`. Use `;` to separate commands.
- **CORS errors in browser:** Ensure the frontend origin (e.g., `http://localhost:3000`) is listed in `CORS_ORIGINS` in `timeslot/backend/.env`.
- **Google Sign-In shows disabled:** Expected until independent Google OAuth credentials (`GOOGLE_CLIENT_ID`) are configured. Email + password login works independently.
