from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any

import bcrypt
import jwt

from app.config import settings

_MAX_BCRYPT_BYTES = 72
# Precomputed valid bcrypt hash (cost 12) used to equalize login response time
# when an email does not exist, preventing user-enumeration timing attacks.
_DUMMY_BCRYPT_HASH = bcrypt.hashpw(b"universe-timing-dummy", bcrypt.gensalt(rounds=12)).decode(
    "utf-8"
)


class AuthError(Exception):
    """Raised when a credential or token cannot be trusted."""


def hash_password(password: str) -> str:
    raw = password.encode("utf-8")
    if len(raw) > _MAX_BCRYPT_BYTES:
        raise ValueError("Password must be at most 72 bytes")
    return bcrypt.hashpw(raw, bcrypt.gensalt(rounds=12)).decode("utf-8")


def verify_password(password: str, password_hash: str) -> bool:
    raw = password.encode("utf-8")
    if len(raw) > _MAX_BCRYPT_BYTES:
        return False
    try:
        return bcrypt.checkpw(raw, password_hash.encode("utf-8"))
    except (ValueError, TypeError):
        return False


def dummy_password_check(password: str) -> None:
    """Spend the same bcrypt work factor when an email is unknown."""
    verify_password(password[:_MAX_BCRYPT_BYTES], _DUMMY_BCRYPT_HASH)


def create_access_token(subject: str, extra: dict[str, Any] | None = None) -> str:
    now = datetime.now(timezone.utc)
    payload: dict[str, Any] = {
        "sub": subject,
        "iat": int(now.timestamp()),
        "exp": int((now + timedelta(minutes=settings.jwt_expire_minutes)).timestamp()),
        "iss": "universe-rag",
    }
    if extra:
        payload.update(extra)
    return jwt.encode(payload, settings.jwt_secret, algorithm=settings.jwt_algorithm)


def create_file_token(subject: str, *, tv: int, minutes: int = 15) -> str:
    """Short-lived read-only JWT valid ONLY on file download/preview routes."""
    now = datetime.now(timezone.utc)
    payload: dict[str, Any] = {
        "sub": subject,
        "purpose": "file",
        "tv": int(tv),
        "iat": int(now.timestamp()),
        "exp": int((now + timedelta(minutes=minutes)).timestamp()),
        "iss": "universe-rag",
    }
    return jwt.encode(payload, settings.jwt_secret, algorithm=settings.jwt_algorithm)


def decode_access_token(token: str) -> dict[str, Any]:
    try:
        return jwt.decode(
            token,
            settings.jwt_secret,
            algorithms=[settings.jwt_algorithm],
            issuer="universe-rag",
        )
    except jwt.ExpiredSignatureError as exc:
        raise AuthError("Token expired") from exc
    except jwt.InvalidTokenError as exc:
        raise AuthError("Invalid token") from exc
