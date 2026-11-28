from __future__ import annotations

import asyncpg
from fastapi import APIRouter, Depends, Response, status

from app.config import settings
from app.db import get_pool
from app.embedding import backend as embedding_backend
from app.embedding import model_name as embedding_model_name
from app.rag.llm import provider_status

router = APIRouter(tags=["health"])


@router.get("/health")
async def health(
    response: Response,
    pool: asyncpg.Pool = Depends(get_pool),
) -> dict[str, object]:
    db_ok = True
    db_error: str | None = None
    try:
        await pool.fetchval("SELECT 1")
    except Exception as exc:  # noqa: BLE001 - health must never raise
        db_ok = False
        db_error = str(exc) if settings.is_local else "Database unreachable"

    providers = provider_status()
    try:
        resolved_backend = embedding_backend()
        active_embedding = embedding_model_name()
    except Exception:  # noqa: BLE001 - health must never raise
        resolved_backend = "unavailable"
        active_embedding = settings.embedding_model

    if not db_ok:
        response.status_code = status.HTTP_503_SERVICE_UNAVAILABLE

    return {
        "status": "ok" if db_ok else "degraded",
        "env": settings.app_env,
        "database": "up" if db_ok else "down",
        "database_error": db_error,
        "embedding_model": active_embedding,
        "embedding_backend": resolved_backend,
        "rerank_enabled": settings.rerank_enabled,
        "worker_enabled": settings.worker_enabled,
        "llm": providers,
        "version": "2.2.0",
    }


@router.get("/health/live")
async def live() -> dict[str, str]:
    """Liveness probe — does not touch the database."""
    return {"status": "alive"}
