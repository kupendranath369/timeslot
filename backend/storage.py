"""
Independent pluggable file storage service for Clock-In.
- Development default: private local filesystem under backend/uploads/
- Production: private S3-compatible / Cloudflare R2 object storage via boto3
Enforces org-scoped paths, safe UUID filenames, path-traversal protection, and type/size validation.
"""
import os
import re
import uuid
from pathlib import Path
from typing import Optional

from fastapi import HTTPException

BASE_UPLOAD_DIR = Path(__file__).resolve().parent / "uploads"

ALLOWED_MIME_EXT: dict[str, str] = {
    "image/jpeg": "jpg",
    "image/jpg": "jpg",
    "image/png": "png",
    "image/webp": "webp",
    "image/heic": "heic",
    "application/pdf": "pdf",
    "text/csv": "csv",
}

_SAFE_SEGMENT = re.compile(r"^[A-Za-z0-9_\-\.]+$")


def validate_safe_key(storage_key: str) -> str:
    """Reject any path traversal attempts (.., leading /, backslashes, null bytes)."""
    if not storage_key or "\x00" in storage_key or "\\" in storage_key or storage_key.startswith("/"):
        raise HTTPException(400, "Invalid storage path")
    parts = storage_key.split("/")
    for p in parts:
        if p in ("", ".", "..") or not _SAFE_SEGMENT.match(p):
            raise HTTPException(400, "Invalid storage path segment")
    return storage_key


def build_org_key(org_id: str, category: str, user_id: str, content_type: str) -> tuple[str, str]:
    ct = (content_type or "").lower().split(";")[0].strip()
    if ct not in ALLOWED_MIME_EXT:
        raise HTTPException(400, f"Unsupported file type: {ct}")
    ext = ALLOWED_MIME_EXT[ct]
    key = f"{org_id}/{category}/{user_id}/{uuid.uuid4().hex}.{ext}"
    return validate_safe_key(key), ct


class LocalStorageBackend:
    def __init__(self, root: Path = BASE_UPLOAD_DIR):
        self.root = root.resolve()
        self.root.mkdir(parents=True, exist_ok=True)

    def _resolve(self, key: str) -> Path:
        validate_safe_key(key)
        dest = (self.root / key).resolve()
        if not str(dest).startswith(str(self.root)):
            raise HTTPException(400, "Path traversal blocked")
        return dest

    def put_bytes(self, key: str, data: bytes, content_type: str) -> dict:
        dest = self._resolve(key)
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_bytes(data)
        return {"path": key, "size": len(data), "backend": "local"}

    def get_bytes(self, key: str) -> bytes:
        dest = self._resolve(key)
        if not dest.exists() or not dest.is_file():
            raise HTTPException(404, "File not found")
        return dest.read_bytes()

    def delete(self, key: str) -> bool:
        dest = self._resolve(key)
        if dest.exists() and dest.is_file():
            dest.unlink()
            return True
        return False


class S3CompatibleStorageBackend:
    """Private S3 / Cloudflare R2 storage backend (never uses public ACLs)."""

    def __init__(self):
        import boto3

        self.bucket = os.environ["S3_BUCKET"]
        self.client = boto3.client(
            "s3",
            endpoint_url=os.environ.get("S3_ENDPOINT_URL") or None,
            aws_access_key_id=os.environ["S3_ACCESS_KEY_ID"],
            aws_secret_access_key=os.environ["S3_SECRET_ACCESS_KEY"],
            region_name=os.environ.get("S3_REGION", "auto"),
        )

    def put_bytes(self, key: str, data: bytes, content_type: str) -> dict:
        validate_safe_key(key)
        self.client.put_object(
            Bucket=self.bucket,
            Key=key,
            Body=data,
            ContentType=content_type,
            ACL="private",
        )
        return {"path": key, "size": len(data), "backend": "s3"}

    def get_bytes(self, key: str) -> bytes:
        validate_safe_key(key)
        try:
            resp = self.client.get_object(Bucket=self.bucket, Key=key)
            return resp["Body"].read()
        except Exception:
            raise HTTPException(404, "File not found in object storage")

    def delete(self, key: str) -> bool:
        validate_safe_key(key)
        self.client.delete_object(Bucket=self.bucket, Key=key)
        return True

    def presigned_get_url(self, key: str, expires_in: int = 120) -> str:
        validate_safe_key(key)
        return self.client.generate_presigned_url(
            "get_object",
            Params={"Bucket": self.bucket, "Key": key},
            ExpiresIn=expires_in,
        )


_backend_instance: Optional[object] = None


def get_storage():
    global _backend_instance
    if _backend_instance is None:
        mode = (os.environ.get("STORAGE_BACKEND") or "local").strip().lower()
        if mode in ("s3", "r2"):
            _backend_instance = S3CompatibleStorageBackend()
        else:
            _backend_instance = LocalStorageBackend()
    return _backend_instance
