"""
Employee PII Field-Level Encryption & Masking Utilities (Stage 4B.3).

Uses Fernet (AES-128-CBC + HMAC-SHA256) from the maintained `cryptography` library.
Encrypted values are prefixed with `enc:v1:` so plaintext legacy values remain
transparently readable during zero-downtime migration.

Key management:
- Reads `PII_ENCRYPTION_KEY` from environment (Fernet base64 key or passphrase).
- Falls back to SHA-256 derived key from `BIOMETRIC_SECRET` or `JWT_SECRET` in
  development/staging only if `PII_ENCRYPTION_KEY` is unset.
"""
from __future__ import annotations

import base64
import hashlib
import json
import os
from typing import Any, Optional

from cryptography.fernet import Fernet, InvalidToken

ENC_PREFIX = "enc:v1:"


def _get_fernet() -> Fernet:
    env_mode = os.environ.get("APP_ENV", "development").strip().lower()
    raw_key = (
        os.environ.get("PII_ENCRYPTION_KEY")
        or os.environ.get("BIOMETRIC_SECRET")
        or ("" if env_mode == "production" else os.environ.get("JWT_SECRET") or "clockin-dev-fallback-key")
    ).strip()
    if not raw_key:
        raise RuntimeError("PII_ENCRYPTION_KEY (or BIOMETRIC_SECRET) must be configured in production")
    # If already a valid 32-byte urlsafe base64 Fernet key, use directly
    try:
        return Fernet(raw_key.encode("utf-8"))
    except Exception:
        digest = hashlib.sha256(f"clockin:pii:v1:{raw_key}".encode("utf-8")).digest()
        return Fernet(base64.urlsafe_b64encode(digest))


def is_encrypted(val: Any) -> bool:
    return isinstance(val, str) and val.startswith(ENC_PREFIX)


def encrypt_pii_str(val: Optional[str]) -> str:
    if not val:
        return ""
    if is_encrypted(val):
        return val
    token = _get_fernet().encrypt(val.encode("utf-8")).decode("utf-8")
    return f"{ENC_PREFIX}{token}"


def decrypt_pii_str(val: Any) -> str:
    if not val:
        return ""
    if not isinstance(val, str):
        return str(val)
    if not is_encrypted(val):
        return val
    try:
        return _get_fernet().decrypt(val[len(ENC_PREFIX):].encode("utf-8")).decode("utf-8")
    except (InvalidToken, RuntimeError, ValueError):
        return "[UNDECRYPTABLE]"


def encrypt_pii_dict(d: Optional[dict[str, Any]]) -> Any:
    if not d:
        return {}
    if isinstance(d, str) and is_encrypted(d):
        return d
    payload = json.dumps(d, sort_keys=True, separators=(",", ":"))
    return encrypt_pii_str(payload)


def decrypt_pii_dict(val: Any) -> dict[str, Any]:
    if not val:
        return {}
    if isinstance(val, dict):
        return val
    if isinstance(val, str):
        raw = decrypt_pii_str(val)
        if raw == "[UNDECRYPTABLE]":
            return {}
        try:
            parsed = json.loads(raw)
            return parsed if isinstance(parsed, dict) else {}
        except Exception:
            return {}
    return {}


def mask_pan(pan: Optional[str]) -> str:
    s = decrypt_pii_str(pan).strip()
    if not s:
        return ""
    if s == "[UNDECRYPTABLE]" or is_encrypted(s):
        return "[UNAVAILABLE]"
    if len(s) < 5:
        return "****"
    return f"{s[:2]}{'*' * (len(s) - 4)}{s[-2:]}"


def mask_uan(uan: Optional[str]) -> str:
    s = decrypt_pii_str(uan).strip()
    if not s:
        return ""
    if s == "[UNDECRYPTABLE]" or is_encrypted(s):
        return "[UNAVAILABLE]"
    if len(s) < 4:
        return "****"
    return f"{'*' * (len(s) - 4)}{s[-4:]}"


def mask_phone(phone: Optional[str]) -> str:
    s = str(phone or "").strip()
    if len(s) < 4:
        return "****" if s else ""
    return f"{'*' * max(4, len(s) - 4)}{s[-4:]}"


def mask_bank_details(bank: Any) -> dict[str, Any]:
    if not bank:
        return {}
    if isinstance(bank, str) and is_encrypted(bank):
        raw = decrypt_pii_str(bank)
        if raw == "[UNDECRYPTABLE]":
            return {"status": "[UNAVAILABLE]"}
    d = decrypt_pii_dict(bank)
    out = dict(d)
    acct = str(out.get("account_number") or out.get("acct") or "").strip()
    if acct:
        masked = f"{'*' * max(4, len(acct) - 4)}{acct[-4:]}"
        if "account_number" in out:
            out["account_number"] = masked
        if "acct" in out:
            out["acct"] = masked
    return out
