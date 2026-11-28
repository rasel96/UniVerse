from __future__ import annotations

import asyncio
import logging
from contextlib import asynccontextmanager, suppress
from uuid import uuid4

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware

from app.config import settings
from app.db import close_pool, init_pool
from app.embedding import warm_up as warm_embeddings
from app.ingestion.pipeline import worker_loop
from app.rag.llm import close_client as close_llm_client
from app.rag.rerank import warm_up as warm_reranker
from app.routers import (
    admin,
    auth,
    categories,
    chat,
    directory,
    documents,
    health,
    messages,
    notifications,
)

API_VERSION = "2.2.0"

logging.basicConfig(
    level=settings.log_level.upper(),
    format="%(asctime)s %(levelname)-8s %(name)s :: %(message)s",
)
log = logging.getLogger("universe")


@asynccontextmanager
async def lifespan(_app: FastAPI):
    settings.assert_production_safety()
    await init_pool()

    worker_task: asyncio.Task | None = None
    if settings.worker_enabled:
        worker_task = asyncio.create_task(
            worker_loop(poll_seconds=settings.worker_poll_seconds),
            name="ingest-worker",
        )

    # Model load is slow and optional; warm both embeddings & reranker off-loop
    # so the first chat message never pays a 10s cold-start stall.
    def _warm_all() -> None:
        warm_embeddings()
        warm_reranker()

    warm_task = asyncio.create_task(asyncio.to_thread(_warm_all), name="model-warmup")

    log.info("UniVerse RAG API v%s ready (env=%s)", API_VERSION, settings.app_env)
    try:
        yield
    finally:
        warm_task.cancel()
        with suppress(asyncio.CancelledError):
            await warm_task
        if worker_task is not None:
            worker_task.cancel()
            with suppress(asyncio.CancelledError):
                await worker_task
        await close_llm_client()
        await close_pool()


app = FastAPI(
    title="UniVerse RAG API",
    description="Bilingual university knowledge & operations agent",
    version=API_VERSION,
    lifespan=lifespan,
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origin_list,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.middleware("http")
async def request_id_middleware(request: Request, call_next):
    """Attach a correlation X-Request-ID header to every response (P-046)."""
    req_id = request.headers.get("x-request-id") or uuid4().hex[:12]
    response = await call_next(request)
    response.headers["X-Request-ID"] = req_id
    return response


app.include_router(health.router)
app.include_router(auth.router)
app.include_router(categories.router)
app.include_router(documents.router)
app.include_router(chat.router)
app.include_router(admin.router)
app.include_router(notifications.router)
app.include_router(directory.router)
app.include_router(messages.router)


@app.get("/", tags=["meta"])
async def root() -> dict[str, object]:
    return {
        "name": "UniVerse RAG API",
        "version": API_VERSION,
        "docs": "/docs",
        "health": "/health",
        "llm_provider": "tokenharbor",
    }
