# Time Mark — ESS / HRMS (Expo mobile app)

## Original problem statement
Fast, modern, mobile-first Employee Self-Service & HRMS (like Timelabs ESS but cleaner). Bottom tabs Home / Attendance / Leaves / Payslips + top-right Profile/Approvals. JWT auth, MongoDB, aggregated /api/dashboard/summary. Light/Dark toggle, skeletons, toasts, ₹ currency. RBAC: Employee, Manager (Team approvals), HR Admin (employees, shift/geofence setup, announcements, payslip publish). Modules: smart punch in/out with GPS geofence + WFH, color-coded attendance calendar + regularization, leave management with balance validation, payslips (6 seeded months, preview + PDF) and documents (Form 16, policies), reimbursements with receipt upload and status tracker, manager approvals and HR admin console.

## User choices
Cloud storage for receipts (Emergent Object Storage) · Real PDF + on-screen preview · Seeded offices Bengaluru, Mumbai, Delhi NCR (HR-editable) · Company name "Time Mark".

## Architecture
- Backend: FastAPI single `server.py`, motor/MongoDB, bcrypt + PyJWT (7-day tokens), IST date logic, idempotent seed (meta.seed_v1), object storage via emergent proxy.
- Frontend: Expo Router; (tabs) index/attendance/leaves/pay; stack screens login, profile, approvals, admin. React Query, theme.ts light/dark + persisted override, Geist fonts, Ionicons, react-native-svg ring, expo-location, expo-image-picker, expo-print/sharing.

## Implemented (Dec 2026)
- Auth + quick demo login, RBAC on all routes
- Dashboard summary, punch card (live timer ring, WFH, geofence check, permission flow, demo "simulate office")
- Attendance month calendar, daily log, regularization requests
- Leaves apply (business-day calc, half-day, balance & overlap validation), history + filters
- Payslips list/preview/PDF, Documents (Form 16, 4 policies) with PDF
- Claims with receipt upload, Pending→Approved→Paid tracker
- Approvals (leaves, regularizations, claims, HR payouts) with comments
- HR admin: employees add/edit, office geofences, shift timings, announcements, payroll generate/publish
- Tested: iteration_1 — backend 17/17, frontend flows pass; date-picker overlap fixed after.

## Backlog
- P1: Cancel own pending requests; delete announcements; holiday calendar management by HR
- P1: Team attendance overview for managers
- P2: Split admin.tsx; leave accrual automation; CSV export of payroll
