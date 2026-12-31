import asyncio
import base64
from concurrent.futures import ThreadPoolExecutor
import hashlib
import hmac
import json
import logging
import math
import os
import random
import secrets
import string
import uuid
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any, List, Optional
from zoneinfo import ZoneInfo

import bcrypt
import jwt
from cryptography.fernet import Fernet
from dotenv import load_dotenv
from fastapi import Depends, HTTPException, Request
from motor.motor_asyncio import AsyncIOMotorClient

ROOT_DIR = Path(__file__).parent
load_dotenv(ROOT_DIR / ".env")

mongo_url = os.environ["MONGO_URL"]
client = AsyncIOMotorClient(
    mongo_url,
    maxPoolSize=max(5, int(os.environ.get("MONGO_MAX_POOL_SIZE", "25"))),
    minPoolSize=max(0, int(os.environ.get("MONGO_MIN_POOL_SIZE", "2"))),
    maxIdleTimeMS=max(10000, int(os.environ.get("MONGO_MAX_IDLE_MS", "60000"))),
    connectTimeoutMS=max(1000, int(os.environ.get("MONGO_CONNECT_TIMEOUT_MS", "5000"))),
    serverSelectionTimeoutMS=max(1000, int(os.environ.get("MONGO_SERVER_SELECTION_TIMEOUT_MS", "5000"))),
    socketTimeoutMS=max(5000, int(os.environ.get("MONGO_SOCKET_TIMEOUT_MS", "20000"))),
)
db = client[os.environ["DB_NAME"]]

JWT_SECRET = os.environ["JWT_SECRET"]
JWT_ALG = "HS256"
APP_ENV = (os.environ.get("APP_ENV") or "development").strip().lower()
IS_PROD = APP_ENV == "production"
MIN_AUTH_SECRET_LEN = 32


def validate_jwt_secret_config() -> None:
    """
    Stage 5D.5C.9C (SEC-2): Validate JWT_SECRET at application startup for
    production and staging environments. Rejects missing, blank/whitespace-only,
    or < 32-character values without logging any secret material.
    """
    app_env = (os.environ.get("APP_ENV") or APP_ENV or "development").strip().lower()
    if app_env not in ("production", "staging") and not IS_PROD:
        return
    raw_env = os.environ.get("JWT_SECRET")
    val = (raw_env if raw_env is not None else JWT_SECRET or "").strip()
    if not val:
        logger.error("JWT_SECRET startup validation failed (error_code=JwtSecretMissing)")
        raise RuntimeError("JWT_SECRET must be configured and non-empty in production/staging.")
    if len(val) < MIN_AUTH_SECRET_LEN:
        logger.error("JWT_SECRET startup validation failed (error_code=JwtSecretTooShort)")
        raise RuntimeError(f"JWT_SECRET must be at least {MIN_AUTH_SECRET_LEN} characters in production/staging.")
TOKEN_HOURS = max(1, int(os.environ.get("JWT_EXPIRY_HOURS") or (24 if IS_PROD else 168)))
TOKEN_DAYS = TOKEN_HOURS / 24.0
IST = ZoneInfo("Asia/Kolkata")
APP_NAME = os.environ.get("APP_NAME", "clock-in-hrms")
DEFAULT_ORG_ID = "org_default"

# Derive a deterministic 32-byte Fernet key from BIOMETRIC_SECRET or JWT_SECRET
_bio_seed = (os.environ.get("BIOMETRIC_SECRET") or f"bio:{JWT_SECRET}").encode()
_fernet = Fernet(base64.urlsafe_b64encode(hashlib.sha256(_bio_seed).digest()))

logging.basicConfig(level=logging.INFO, format="%(asctime)s - %(name)s - %(levelname)s - %(message)s")
logger = logging.getLogger("clockin")

NO_ID = {"_id": 0}

ORG_CATEGORIES = [
    "School / College",
    "University",
    "IT & Corporate",
    "Hospital & Healthcare",
    "Manufacturing",
    "Government / Public Sector",
    "Private Organisation",
    "Small & Medium Business",
]

DEFAULT_ATTENDANCE_METHODS = {
    "gps": True,
    "geofence": True,
    "selfie": True,
    "face_verification": False,
    "dynamic_qr": True,
    "manual_approval": True,
    "biometric_api": False,
    "on_duty": True,
    "wfh": True,
}

DEFAULT_ATTENDANCE_POLICY = {
    "allow_multiple_punches": True,
    "reject_mock_gps": True,
    "reject_low_gps_accuracy": False,
    "max_gps_accuracy_m": 150,
    "block_punch_without_campus": True,
    "overtime_after_hours": 9.0,
    "overtime_payout_mode": "approved_only",  # disabled | approved_only | auto
    "overtime_hourly_multiplier": "1.50",
    "allow_overtime_self_approval": False,
    "overtime_policy_effective_from": None,
    "legacy_overtime_payout_mode": None,
    "comp_off_enabled": False,
    "comp_off_min_hours_half_day": 4.0,
    "comp_off_min_hours_full_day": 8.0,
    "comp_off_expiry_days": 90,
    "comp_off_requires_hr_approval": True,
    "weekly_off_compensation_mode": "record_for_review",  # record_for_review | comp_off | overtime | hr_decision
    "holiday_compensation_mode": "record_for_review",     # record_for_review | comp_off | overtime | hr_decision
    "half_day_hours": 4.5,
    "early_departure_grace_min": 15,
    "weekly_off_days": [5, 6],  # 0=Mon .. 6=Sun (Sat, Sun)
    "weekly_off_work_exempt_penalties": True,
    "holiday_work_exempt_penalties": True,
    "offline_max_sync_delay_hours": 12,
    "face_match_threshold": 0.78,
    "require_liveness": True,
}


def now_utc() -> datetime:
    return datetime.now(timezone.utc)


def now_ist() -> datetime:
    return datetime.now(IST)


def today_ist() -> date:
    return now_ist().date()


def org_now(tz_name: Optional[str] = None) -> datetime:
    try:
        return datetime.now(ZoneInfo(tz_name or "Asia/Kolkata"))
    except Exception:
        return now_ist()


def new_id() -> str:
    return str(uuid.uuid4())


def new_joining_code(prefix: str = "CI") -> str:
    chars = string.ascii_uppercase + string.digits
    return f"{prefix}-{''.join(secrets.choice(chars) for _ in range(6))}"


def new_activation_code() -> str:
    return f"{random.SystemRandom().randint(0, 999999):06d}"


_BCRYPT_MAX_CONCURRENCY = max(1, int(os.environ.get("BCRYPT_MAX_CONCURRENCY", "4")))
_BCRYPT_EXECUTOR = ThreadPoolExecutor(max_workers=_BCRYPT_MAX_CONCURRENCY, thread_name_prefix="clockin-bcrypt")


def hash_pw(pw: str) -> str:
    return bcrypt.hashpw(pw.encode(), bcrypt.gensalt()).decode()


def verify_pw(pw: str, hashed: Optional[str]) -> bool:
    if not hashed:
        return False
    try:
        return bcrypt.checkpw(pw.encode(), hashed.encode())
    except Exception:
        return False


async def hash_pw_async(pw: str) -> str:
    """Offload CPU-bound bcrypt hashing to a bounded thread pool without blocking the event loop."""
    loop = asyncio.get_running_loop()
    return await loop.run_in_executor(_BCRYPT_EXECUTOR, hash_pw, pw)


async def verify_pw_async(pw: str, hashed: Optional[str]) -> bool:
    """Offload CPU-bound bcrypt verification to a bounded thread pool without blocking the event loop."""
    if not hashed:
        return False
    loop = asyncio.get_running_loop()
    return await loop.run_in_executor(_BCRYPT_EXECUTOR, verify_pw, pw, hashed)


DEFAULT_LEAVE_WORKFLOW = ["hod", "principal"]

ALL_ROLES = ("employee", "hod", "manager", "hr_admin", "org_admin", "principal", "super_admin")


def user_roles(user: dict) -> list[str]:
    roles = list(user.get("roles") or [])
    primary = user.get("role")
    if primary and primary not in roles:
        roles.insert(0, primary)
    return roles or ["employee"]


def make_token(user: dict, active_role: Optional[str] = None) -> str:
    role = active_role or user["role"]
    return jwt.encode(
        {
            "sub": user["id"],
            "role": role,
            "roles": user_roles(user),
            "org_id": user.get("org_id", DEFAULT_ORG_ID),
            "tv": int(user.get("token_version", 1)),
            "iat": now_utc(),
            "exp": now_utc() + timedelta(hours=TOKEN_HOURS),
        },
        JWT_SECRET,
        algorithm=JWT_ALG,
    )


def make_resource_token(user: dict, scope: str, resource_id: str, ttl_sec: int = 120) -> str:
    """Create a short-lived, resource-scoped signed token bound to user's token_version (never a general session JWT)."""
    exp = int(now_utc().timestamp()) + ttl_sec
    oid = user.get("org_id") or ""
    tv = int(user.get("token_version", 1))
    payload = f"{user['id']}|{oid}|{user['role']}|{scope}|{resource_id}|{exp}|{tv}"
    sig = hmac.new(JWT_SECRET.encode(), payload.encode(), hashlib.sha256).hexdigest()[:24]
    raw = f"{payload}|{sig}".encode()
    return base64.urlsafe_b64encode(raw).decode()


def verify_resource_token(rt: str, expected_scope: str, expected_resource_id: Optional[str] = None) -> Optional[dict]:
    try:
        decoded = base64.urlsafe_b64decode(rt.encode()).decode()
        parts = decoded.split("|")
        if len(parts) != 8:
            return None
        uid, oid, role, scope, res_id, exp_str, tv_str, sig = parts
        if scope != expected_scope:
            return None
        if expected_resource_id is not None and res_id != expected_resource_id:
            return None
        if int(exp_str) < int(now_utc().timestamp()):
            return None
        payload = f"{uid}|{oid}|{role}|{scope}|{res_id}|{exp_str}|{tv_str}"
        expected_sig = hmac.new(JWT_SECRET.encode(), payload.encode(), hashlib.sha256).hexdigest()[:24]
        if not hmac.compare_digest(sig, expected_sig):
            return None
        return {"id": uid, "org_id": oid or None, "role": role, "scope": scope, "resource_id": res_id, "tv": int(tv_str)}
    except Exception:
        return None


def encrypt_biometric(payload: dict) -> str:
    raw = json.dumps(payload, separators=(",", ":")).encode()
    return _fernet.encrypt(raw).decode()


def decrypt_biometric(token: str) -> dict:
    raw = _fernet.decrypt(token.encode())
    return json.loads(raw.decode())


def haversine_m(lat1: float, lng1: float, lat2: float, lng2: float) -> float:
    r = 6371000.0
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp, dl = math.radians(lat2 - lat1), math.radians(lng2 - lng1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * r * math.asin(math.sqrt(a))


def point_in_polygon(lat: float, lng: float, vertices: List[List[float]]) -> bool:
    """Ray-casting point-in-polygon test. vertices = [[lat, lng], ...]."""
    if len(vertices) < 3:
        return False
    inside = False
    n = len(vertices)
    j = n - 1
    for i in range(n):
        yi, xi = vertices[i][0], vertices[i][1]
        yj, xj = vertices[j][0], vertices[j][1]
        intersect = ((yi > lat) != (yj > lat)) and (
            lng < (xj - xi) * (lat - yi) / ((yj - yi) or 1e-12) + xi
        )
        if intersect:
            inside = not inside
        j = i
    return inside


def sign_qr_payload(org_id: str, branch_id: str, window_ts: int) -> str:
    msg = f"{org_id}:{branch_id}:{window_ts}".encode()
    sig = hmac.new(JWT_SECRET.encode(), msg, hashlib.sha256).hexdigest()[:16]
    return f"CLOCKIN|{org_id}|{branch_id}|{window_ts}|{sig}"


def verify_qr_payload(token: str, expected_org_id: str, max_age_sec: int = 120) -> Optional[dict]:
    try:
        parts = token.strip().split("|")
        if len(parts) != 5 or parts[0] != "CLOCKIN":
            return None
        _, org_id, branch_id, ts_str, sig = parts
        if org_id != expected_org_id:
            return None
        window_ts = int(ts_str)
        now_ts = int(now_utc().timestamp())
        if abs(now_ts - window_ts) > max_age_sec:
            return None
        expected = sign_qr_payload(org_id, branch_id, window_ts).split("|")[-1]
        if not hmac.compare_digest(sig, expected):
            return None
        return {"org_id": org_id, "branch_id": branch_id, "window_ts": window_ts}
    except Exception:
        return None


def get_client_ip(request: Request) -> str:
    """
    Spoof-resistant client IP extraction behind Cloudflare / Render reverse proxies.
    1. Prefer CF-Connecting-IP (overwritten by Cloudflare edge; cannot be forged by clients).
    2. Otherwise use the rightmost entry in X-Forwarded-For (appended by the trusted proxy, never the client-controlled leftmost entry).
    3. Fallback to request.client.host.
    """
    cf_ip = (request.headers.get("cf-connecting-ip") or "").strip()
    if cf_ip:
        return cf_ip
    xff = (request.headers.get("x-forwarded-for") or "").strip()
    if xff:
        hops = [h.strip() for h in xff.split(",") if h.strip()]
        if hops:
            return hops[-1]
    return request.client.host if request.client else "unknown"


def org_id_of(user: dict) -> str:
    oid = user.get("org_id")
    if not oid or not isinstance(oid, str) or not oid.strip():
        raise HTTPException(403, "Account is not associated with a valid organisation")
    return oid


def org_filter(user: dict, extra: Optional[dict] = None) -> dict:
    q: dict[str, Any] = {"org_id": org_id_of(user)}
    if extra:
        # Never allow caller-supplied extra dict to override tenant org_id
        for k, v in extra.items():
            if k != "org_id":
                q[k] = v
    return q


def public_user(u: dict, admin: bool = False, include_masked_pii: bool = False) -> dict:
    # Stage 4C.3A Fix 1: Never expose raw plaintext or raw `enc:v1:` ciphertext for
    # sensitive financial/tax identifiers (`pan`, `uan`, `bank_details`) in general
    # user/profile responses. Full values are restricted exclusively to the audited
    # `/api/hr/employees/{emp_id}/sensitive` endpoint.
    hidden = (
        ("password_hash", "_id", "pan", "uan", "bank_details")
        if admin
        else ("password_hash", "_id", "activation_code", "pan", "uan", "bank_details")
    )
    out = {k: v for k, v in u.items() if k not in hidden}
    # Defensive scrub: ensure no accidental `enc:v1:` ciphertext leaks through any stray field
    for k, v in list(out.items()):
        if isinstance(v, str) and v.startswith("enc:v1:"):
            out.pop(k, None)
    if admin or include_masked_pii:
        from utils.pii_crypto import mask_bank_details, mask_pan, mask_uan
        if u.get("pan"):
            out["pan_masked"] = mask_pan(u.get("pan"))
        if u.get("uan"):
            out["uan_masked"] = mask_uan(u.get("uan"))
        if u.get("bank_details"):
            out["bank_details_masked"] = mask_bank_details(u.get("bank_details"))
    out["has_password"] = bool(u.get("password_hash"))
    out["roles"] = user_roles(u)
    out.setdefault("org_id", DEFAULT_ORG_ID)
    return out


async def create_notification(
    org_id: Optional[str],
    user_id: str,
    title: str,
    body: str,
    kind: str = "general",
    ref_id: Optional[str] = None,
) -> dict:
    doc = {
        "id": new_id(),
        "org_id": org_id,
        "user_id": user_id,
        "title": title,
        "body": body,
        "kind": kind,
        "ref_id": ref_id,
        "read": False,
        "created_at": now_utc().isoformat(),
    }
    await db.notifications.insert_one(dict(doc))
    doc.pop("_id", None)
    return doc


async def record_audit(
    org_id: Optional[str],
    actor_id: str,
    action: str,
    entity_type: str,
    entity_id: str,
    before: Any = None,
    after: Any = None,
    meta: Optional[dict] = None,
) -> None:
    await db.audit_logs.insert_one(
        {
            "id": new_id(),
            "org_id": org_id,
            "actor_id": actor_id,
            "action": action,
            "entity_type": entity_type,
            "entity_id": entity_id,
            "before": before,
            "after": after,
            "meta": meta or {},
            "created_at": now_utc().isoformat(),
        }
    )


_ORG_AUTH_PROJECTION = {
    "_id": 0,
    "id": 1,
    "name": 1,
    "status": 1,
    "timezone": 1,
    "attendance_config": 1,
    "attendance_methods": 1,
    "attendance_policy": 1,
    "policy_updated_at": 1,
}


def invalidate_org_status_cache(oid: Optional[str] = None) -> None:
    """No-op hook retained for compatibility: org status is always read fresh for multi-worker safety (Stage 4B.3)."""
    return None


async def current_user(request: Request) -> dict:
    # Strictly require Authorization: Bearer header; general session JWTs in query params are rejected
    auth = request.headers.get("authorization", "")
    token = auth[7:].strip() if auth.lower().startswith("bearer ") else ""
    if not token:
        raise HTTPException(401, "Not authenticated")
    try:
        claims = jwt.decode(token, JWT_SECRET, algorithms=[JWT_ALG])
    except jwt.InvalidTokenError:
        raise HTTPException(401, "Invalid or expired token")
    claim_oid = claims.get("org_id")
    if claim_oid and claims.get("role") != "super_admin":
        import asyncio as _aio
        import inspect as _ins
        u_call = db.users.find_one({"id": claims.get("sub")}, NO_ID)
        o_call = db.organisations.find_one({"id": claim_oid}, _ORG_AUTH_PROJECTION)
        if _ins.isawaitable(u_call) and _ins.isawaitable(o_call):
            user, prefetched_org = await _aio.gather(u_call, o_call)
        else:
            user = await u_call if _ins.isawaitable(u_call) else u_call
            prefetched_org = await o_call if _ins.isawaitable(o_call) else None
    else:
        user = await db.users.find_one({"id": claims.get("sub")}, NO_ID)
        prefetched_org = None
    if not user or not user.get("active", True):
        raise HTTPException(401, "Invalid or expired token")
    # Invalidate previously issued sessions when password/credentials are rotated (token_version incremented)
    if int(claims.get("tv", 1)) != int(user.get("token_version", 1)):
        raise HTTPException(401, "Session expired due to credential rotation. Please sign in again.")
    if user.get("role") != "super_admin":
        oid = org_id_of(user)
        # Stage 4C.1: Use parallel-fetched org ONLY if its id matches the authoritative user.org_id (zero stale cache, 1 fewer RTT).
        org = prefetched_org if (prefetched_org and prefetched_org.get("id") == oid) else await db.organisations.find_one({"id": oid}, _ORG_AUTH_PROJECTION)
        if not org:
            raise HTTPException(403, "Organisation record not found or deactivated")
        if org.get("status") == "suspended":
            raise HTTPException(403, f"Organisation '{org.get('name', oid)}' is currently suspended. Contact Clock-In support.")
        if org.get("status") == "pending":
            raise HTTPException(403, f"Organisation '{org.get('name', oid)}' is awaiting Super Admin activation.")
        if org.get("status") != "active":
            raise HTTPException(403, "Organisation is not active")
        user["org_id"] = oid
        user["_org_doc"] = org
    # Honour active_role from JWT only if it is in the user's backend-authorized roles
    token_role = claims.get("role")
    auth_roles = user_roles(user)
    if token_role and token_role in auth_roles:
        user["role"] = token_role
    user["roles"] = auth_roles
    return user


MIN_PASSWORD_LEN = 10
MAX_PASSWORD_LEN = 128


def validate_new_password(password: str) -> None:
    """Enforce standardised strong password policy for new passwords."""
    if not password or len(password) < MIN_PASSWORD_LEN or len(password) > MAX_PASSWORD_LEN:
        raise HTTPException(400, f"Password must be between {MIN_PASSWORD_LEN} and {MAX_PASSWORD_LEN} characters.")
    if not any(c.isupper() for c in password) or not any(c.islower() for c in password) or not any(c.isdigit() for c in password):
        raise HTTPException(400, "Password must include at least one uppercase letter, one lowercase letter, and one number.")


def require_roles(*roles: str):
    async def dep(user: dict = Depends(current_user)):
        allowed = set(roles)
        active_role = user.get("role")
        # Stage 4B.1: Strictly enforce active role validated against backend-authorised assignments.
        auth_roles = set(user["roles"]) if user.get("roles") else set(user_roles(user))
        if active_role not in allowed or active_role not in auth_roles:
            raise HTTPException(403, "You don't have access to this resource")
        return user

    return dep


def require_org_admin():
    return require_roles("hr_admin", "org_admin")


async def resolve_user_or_rt(request: Request, scope: str, resource_id: Optional[str] = None) -> dict:
    """Authenticate via Authorization: Bearer header OR a short-lived signed ?rt= resource token (never ?token=)."""
    if request.headers.get("authorization", "").lower().startswith("bearer "):
        return await current_user(request)
    rt = request.query_params.get("rt", "").strip()
    if not rt:
        raise HTTPException(401, "Not authenticated")
    claims = verify_resource_token(rt, expected_scope=scope, expected_resource_id=resource_id)
    if not claims:
        raise HTTPException(401, "Invalid or expired download token")
    user = await db.users.find_one({"id": claims["id"]}, NO_ID)
    if not user or not user.get("active", True):
        raise HTTPException(401, "Invalid or expired download token")
    if int(claims.get("tv", -1)) != int(user.get("token_version", 1)):
        raise HTTPException(401, "Download token revoked due to credential rotation")
    if user.get("role") != "super_admin":
        oid = org_id_of(user)
        if claims.get("org_id") != oid:
            raise HTTPException(403, "Organisation mismatch on download token")
        org = await db.organisations.find_one({"id": oid}, {"_id": 0, "status": 1})
        if not org or org.get("status") != "active":
            raise HTTPException(403, "Organisation is not active")
    return user


async def reserve_org_employee_slot(org_id: str) -> int:
    """Atomically reserve one employee slot for an organisation without exceeding max_employees.
    Uses a single-document MongoDB find_one_and_update guard so concurrent creations cannot exceed the limit.
    """
    org = await db.organisations.find_one(
        {"id": org_id},
        {"_id": 0, "id": 1, "name": 1, "max_employees": 1, "subscription": 1, "employee_slots_used": 1},
    )
    if not org:
        raise HTTPException(404, "Organisation not found")
    max_emp = int(org.get("max_employees") or (org.get("subscription") or {}).get("max_employees") or 100000)

    # Lazily initialize employee_slots_used for legacy organisation records
    if org.get("employee_slots_used") is None:
        actual = await db.users.count_documents({"org_id": org_id, "role": {"$ne": "super_admin"}})
        await db.organisations.update_one(
            {"id": org_id, "employee_slots_used": {"$exists": False}},
            {"$set": {"employee_slots_used": actual}},
        )

    reserved = await db.organisations.find_one_and_update(
        {"id": org_id, "employee_slots_used": {"$lt": max_emp}},
        {"$inc": {"employee_slots_used": 1}},
        projection={"_id": 0, "employee_slots_used": 1},
    )
    if not reserved:
        raise HTTPException(
            400,
            f"Maximum employee limit ({max_emp}) reached for '{org.get('name', 'this organisation')}'. Contact the platform administrator to increase the limit.",
        )
    return max_emp


async def release_org_employee_slot(org_id: str) -> None:
    """Release a reserved employee slot if user creation fails or an employee is removed."""
    await db.organisations.update_one(
        {"id": org_id, "employee_slots_used": {"$gt": 0}},
        {"$inc": {"employee_slots_used": -1}},
    )
