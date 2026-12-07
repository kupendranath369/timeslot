# Clock-In Local Biometric Gateway (Optional)

A lightweight, Python standard-library-only gateway for institutions whose biometric attendance terminals reside strictly on a private local area network (LAN).

## Architecture & Security Principles

- **Outbound HTTPS Only:** The gateway initiates outbound TLS connections to the Clock-In backend (`/api/biometric/heartbeat` and `/api/biometric/ingest/batch`). Biometric machines never need to be exposed to the public internet.
- **No Raw Biometric Templates:** Only attendance event metadata (`event_id`, `device_employee_code`, `action`, `timestamp`) is transmitted.
- **Offline Queue & Retry:** Events are persisted in a local SQLite database (`clockin_gateway_queue.db`) with deduplication on `event_id` and automatic retry on network outages.
- **Credential Hygiene:** Store `CLOCKIN_DEVICE_ID` and `CLOCKIN_DEVICE_SECRET` in OS-protected environment variables or a restricted service secret file — never hardcode them in scripts or Git.

## Installation (Only With Customer Admin Approval)

1. Register the biometric device in the Clock-In Organisation Admin Portal (`Biometric Devices` tab) to obtain the one-time `device_id` and `device_secret`.
2. Set environment variables on the institutional LAN host (Python 3.11+):
   ```powershell
   $env:CLOCKIN_API_URL = "https://your-clockin-domain.example.com/api"
   $env:CLOCKIN_DEVICE_ID = "<device-id>"
   $env:CLOCKIN_DEVICE_SECRET = "<one-time-device-secret>"
   ```
3. Run the gateway:
   ```powershell
   python clockin_gateway.py
   ```
4. For production deployments, run as a supervised Windows Service (NSSM) or Linux `systemd` service with least-privilege file permissions on the SQLite queue file.

## Vendor Adapter Status

- `generic_json`: Tested via automated simulated events.
- `essl_adms`, `zkteco_push`, `matrix_cosec`: Protocol payload adapters implemented; **unverified on physical hardware**. Vendor SDK/polling integration requires physical device testing and applicable vendor licenses.
