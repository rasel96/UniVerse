from __future__ import annotations

import json
import time
from collections import defaultdict, deque
from typing import Any
from uuid import UUID

import asyncpg
from fastapi import Depends, HTTPException, Request, status

from app.config import settings
from app.db import get_pool
from app.security import AuthError, decode_access_token

PROFILE_SELECT = """
    SELECT p.id, p.email, p.full_name, p.university_id, p.role, p.status,
           p.department_id, p.batch_session, p.current_semester,
           p.preferred_lang, p.email_verified, p.token_version, p.created_at,
           p.designation, p.office_room, p.consultation_hours,
           p.availability_status, p.courses_taught, p.bio,
           d.code AS department_code, d.name_en AS department_name
    FROM profiles p
    LEFT JOIN departments d ON d.id = p.department_id
"""


def escape_ilike(text: str) -> str:
    """Escape PostgreSQL ILIKE wildcards (\\, %, _) so user queries are literal."""
    return (
        text.replace("\\", "\\\\")
        .replace("%", "\\%")
        .replace("_", "\\_")
    )


async def write_audit_log(
    conn_or_pool: asyncpg.Connection | asyncpg.Pool,
    *,
    actor: dict[str, Any] | None,
    action: str,
    entity_type: str,
    entity_id: UUID | None = None,
    metadata: dict[str, Any] | None = None,
) -> None:
    """Record a security-relevant mutation in audit_logs."""
    try:
        await conn_or_pool.execute(
            """
            INSERT INTO audit_logs (actor_id, actor_role, action, entity_type, entity_id, metadata)
            VALUES ($1, $2, $3, $4, $5, $6::jsonb)
            """,
            actor["id"] if actor else None,
            actor.get("role") if actor else None,
            action[:80],
            entity_type[:40],
            entity_id,
            json.dumps(metadata or {}, ensure_ascii=False, default=str),
        )
    except Exception:  # noqa: BLE001 - never break primary request if audit table missing in tests
        pass


async def _resolve_user_from_token(
    token: str,
    pool: asyncpg.Pool,
    *,
    allow_file_purpose: bool = False,
) -> dict[str, Any]:
    try:
        payload = decode_access_token(token)
    except AuthError as exc:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail=str(exc),
            headers={"WWW-Authenticate": "Bearer"},
        ) from exc

    purpose = payload.get("purpose")
    if purpose == "file" and not allow_file_purpose:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="File tokens cannot access API endpoints",
            headers={"WWW-Authenticate": "Bearer"},
        )

    subject = payload.get("sub")
    if not subject:
        raise HTTPException(status_code=401, detail="Invalid token")
    try:
        subject_uuid = UUID(str(subject))
    except ValueError as exc:
        raise HTTPException(status_code=401, detail="Invalid token subject") from exc

    row = await pool.fetchrow(f"{PROFILE_SELECT} WHERE p.id = $1", subject_uuid)
    if row is None:
        raise HTTPException(status_code=401, detail="User no longer exists")

    user = dict(row)
    current_tv = int(user.get("token_version") or 1)
    token_tv = payload.get("tv")
    if token_tv is not None and int(token_tv) != current_tv:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Session has been revoked. Please sign in again.",
            headers={"WWW-Authenticate": "Bearer"},
        )
    if token_tv is None and current_tv > 1:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Session has been revoked. Please sign in again.",
            headers={"WWW-Authenticate": "Bearer"},
        )

    return user


async def get_current_user(
    request: Request,
    pool: asyncpg.Pool = Depends(get_pool),
) -> dict[str, Any]:
    token: str | None = None

    header = request.headers.get("authorization")
    if header and header.lower().startswith("bearer "):
        token = header[7:].strip()
    if not token:
        token = request.cookies.get("access_token")
    if not token:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Not authenticated",
            headers={"WWW-Authenticate": "Bearer"},
        )
    return await _resolve_user_from_token(token, pool, allow_file_purpose=False)


async def get_file_user(
    request: Request,
    pool: asyncpg.Pool = Depends(get_pool),
) -> dict[str, Any]:
    """
    Auth dependency for read-only file download & image preview routes.
    Supports Bearer header, HttpOnly cookie, OR short-lived ``?ft=<file_token>``
    so cross-origin ``<img src>`` / ``<a href>`` works even when Safari/Incognito
    blocks third-party cookies.
    """
    token: str | None = None
    allow_file = False

    header = request.headers.get("authorization")
    if header and header.lower().startswith("bearer "):
        token = header[7:].strip()
    if not token:
        token = request.cookies.get("access_token")
    if not token:
        ft = request.query_params.get("ft")
        if ft:
            token = ft.strip()
            allow_file = True
    if not token:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Not authenticated",
            headers={"WWW-Authenticate": "Bearer"},
        )

    user = await _resolve_user_from_token(token, pool, allow_file_purpose=allow_file)
    if user["status"] != "ACTIVE":
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Account inactive")
    return user


async def get_active_user(
    user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    if user["status"] != "ACTIVE":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=(
                "Your account is awaiting administrator approval."
                if user["status"] == "PENDING"
                else "Your account has been suspended."
            ),
        )
    return user


def require_roles(*roles: str):
    """Dependency factory. Always allows ADMIN unless explicitly excluded."""

    async def _dep(user: dict[str, Any] = Depends(get_active_user)) -> dict[str, Any]:
        allowed = set(roles)
        if not allowed:
            return user
        if user["role"] == "ADMIN" or user["role"] in allowed:
            return user
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=f"Requires one of: {', '.join(sorted(allowed))}",
        )

    return _dep


require_uploader = require_roles("TEACHER", "STAFF")
require_moderator = require_roles("TEACHER", "STAFF")
require_admin = require_roles("ADMIN")


# ---------------------------------------------------------------------------
# Sliding-window rate limiter with trusted-proxy guard (P-004)
# ---------------------------------------------------------------------------

_buckets: dict[str, deque[float]] = defaultdict(deque)


def _client_ip(request: Request) -> str:
    direct_ip = request.client.host if request.client else "unknown"
    if direct_ip in settings.trusted_proxy_set:
        xff = request.headers.get("x-forwarded-for", "")
        if xff:
            # Walk right-to-left skipping trusted proxies to prevent client spoofing
            hops = [h.strip() for h in xff.split(",") if h.strip()]
            for hop in reversed(hops):
                if hop not in settings.trusted_proxy_set:
                    return hop
            if hops:
                return hops[0]
    return direct_ip


def check_rate_bucket(
    key: str,
    *,
    max_requests: int,
    window_seconds: int = 60,
    record: bool = True,
) -> None:
    """Enforce a sliding-window bucket (used for IP limits and per-email login throttling)."""
    if settings.app_env.lower() == "test":
        return
    now = time.monotonic()
    cutoff = now - window_seconds
    q = _buckets[key]
    while q and q[0] <= cutoff:
        q.popleft()
    if len(q) >= max_requests:
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail="Too many requests. Please wait a moment and try again.",
        )
    if record:
        q.append(now)


def record_rate_hit(key: str) -> None:
    if settings.app_env.lower() == "test":
        return
    _buckets[key].append(time.monotonic())


def clear_rate_bucket(key: str) -> None:
    _buckets.pop(key, None)


def rate_limit(name: str, *, max_requests: int, window_seconds: int = 60):
    """Per-client IP sliding-window limiter for abuse-sensitive endpoints."""

    async def _limit(request: Request) -> None:
        client_ip = _client_ip(request)
        check_rate_bucket(
            f"{name}:{client_ip}",
            max_requests=max_requests,
            window_seconds=window_seconds,
            record=True,
        )

    return _limit
