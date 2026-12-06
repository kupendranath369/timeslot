import base64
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
client = AsyncIOMotorClient(mongo_url)
db = client[os.environ["DB_NAME"]]

JWT_SECRET = os.environ["JWT_SECRET"]
JWT_ALG = "HS256"
TOKEN_DAYS = 7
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
    "max_gps_accuracy_m": 150,
    "overtime_after_hours": 9.0,
    "half_day_hours": 4.5,
    "early_departure_grace_min": 15,
    "weekly_off_days": [5, 6],  # 0=Mon .. 6=Sun (Sat, Sun)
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


def hash_pw(pw: str) -> str:
    return bcrypt.hashpw(pw.encode(), bcrypt.gensalt()).decode()


def verify_pw(pw: str, hashed: Optional[str]) -> bool:
    return bool(hashed) and bcrypt.checkpw(pw.encode(), hashed.encode())


DEFAULT_LEAVE_WORKFLOW = ["hod", "hr_admin", "principal"]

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
            "exp": now_utc() + timedelta(days=TOKEN_DAYS),
        },
        JWT_SECRET,
        algorithm=JWT_ALG,
    )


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


def org_id_of(user: dict) -> str:
    return user.get("org_id") or DEFAULT_ORG_ID


def org_filter(user: dict, extra: Optional[dict] = None) -> dict:
    q: dict[str, Any] = {"org_id": org_id_of(user)}
    if extra:
        q.update(extra)
    return q


def public_user(u: dict, admin: bool = False) -> dict:
    hidden = ("password_hash", "_id") if admin else ("password_hash", "_id", "activation_code")
    out = {k: v for k, v in u.items() if k not in hidden}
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


async def current_user(request: Request) -> dict:
    auth = request.headers.get("authorization", "")
    token = auth[7:] if auth.lower().startswith("bearer ") else request.query_params.get("token")
    if not token:
        raise HTTPException(401, "Not authenticated")
    try:
        claims = jwt.decode(token, JWT_SECRET, algorithms=[JWT_ALG])
    except jwt.InvalidTokenError:
        raise HTTPException(401, "Invalid or expired token")
    user = await db.users.find_one({"id": claims.get("sub")}, NO_ID)
    if not user or not user.get("active", True):
        raise HTTPException(401, "Invalid or expired token")
    # Check organisation status for non-super-admin users
    if user.get("role") != "super_admin":
        oid = org_id_of(user)
        org = await db.organisations.find_one({"id": oid}, {"_id": 0, "status": 1, "name": 1})
        if org and org.get("status") == "suspended":
            raise HTTPException(403, f"Organisation '{org.get('name', oid)}' is currently suspended. Contact Clock-In support.")
        if org and org.get("status") == "pending":
            raise HTTPException(403, f"Organisation '{org.get('name', oid)}' is awaiting Super Admin activation.")
        user["org_id"] = oid
    # Honour active_role from JWT only if it is in the user's backend-authorized roles
    token_role = claims.get("role")
    auth_roles = user_roles(user)
    if token_role and token_role in auth_roles:
        user["role"] = token_role
    user["roles"] = auth_roles
    return user


def require_roles(*roles: str):
    async def dep(user: dict = Depends(current_user)):
        allowed = set(roles)
        if user["role"] not in allowed and not (set(user_roles(user)) & allowed):
            raise HTTPException(403, "You don't have access to this resource")
        return user

    return dep


def require_org_admin():
    return require_roles("hr_admin", "org_admin")
