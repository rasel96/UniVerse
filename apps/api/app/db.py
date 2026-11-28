from __future__ import annotations

import logging
from typing import Any
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

import asyncpg

from app.config import settings

log = logging.getLogger(__name__)

_pool: asyncpg.Pool | None = None


def clean_database_url(dsn: str) -> str:
    """
    Normalize PostgreSQL URLs for asyncpg (e.g. Neon strings sometimes append
    ``channel_binding=require`` which older libpq/asyncpg builds reject).
    """
    parts = urlsplit(dsn)
    if not parts.query:
        return dsn
    filtered = [
        (k, v)
        for k, v in parse_qsl(parts.query, keep_blank_values=True)
        if k.lower() != "channel_binding"
    ]
    return urlunsplit(
        (parts.scheme, parts.netloc, parts.path, urlencode(filtered), parts.fragment)
    )


async def init_pool() -> asyncpg.Pool:
    """Create the process-wide connection pool. Called from the app lifespan."""
    global _pool
    if _pool is not None:
        return _pool

    dsn = clean_database_url(settings.database_url)
    kwargs: dict[str, Any] = {
        "dsn": dsn,
        "min_size": settings.db_min_pool,
        "max_size": settings.db_max_pool,
        "command_timeout": 60,
        # Recycle idle connections before Neon's 5-minute scale-to-zero suspend window
        "max_inactive_connection_lifetime": 240.0,
    }
    # PgBouncer transaction poolers (Neon -pooler / Supabase :6543) do not support
    # prepared statements. Auto-enable statement_cache_size=0 when DB_POOLED=true
    # or when a Neon "-pooler" hostname is detected.
    if settings.db_pooled or "-pooler." in dsn:
        kwargs["statement_cache_size"] = 0

    _pool = await asyncpg.create_pool(**kwargs)
    log.info(
        "database pool ready (min=%s max=%s pooled=%s)",
        settings.db_min_pool,
        settings.db_max_pool,
        kwargs.get("statement_cache_size") == 0,
    )
    return _pool


async def close_pool() -> None:
    global _pool
    if _pool is not None:
        await _pool.close()
        _pool = None
        log.info("database pool closed")


def get_pool() -> asyncpg.Pool:
    if _pool is None:
        raise RuntimeError("Database pool is not initialised")
    return _pool


async def fetch_one(query: str, *args: Any) -> asyncpg.Record | None:
    async with get_pool().acquire() as conn:
        return await conn.fetchrow(query, *args)


async def fetch_all(query: str, *args: Any) -> list[asyncpg.Record]:
    async with get_pool().acquire() as conn:
        return await conn.fetch(query, *args)


async def execute(query: str, *args: Any) -> str:
    async with get_pool().acquire() as conn:
        return await conn.execute(query, *args)
