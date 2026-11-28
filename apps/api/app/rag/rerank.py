"""
Thread-safe cross-encoder reranking with automatic recovery cooldown.

Fixes from v1:
  * Guards model loading with a ``threading.Lock`` so concurrent cold-start
    requests never load duplicate 560 MB ONNX models into RAM.
  * Replaces permanent ``_failed = True`` latch with a 60-second cooldown so
    transient load errors recover automatically.
"""

from __future__ import annotations

import asyncio
import logging
import math
import os
import threading
import time

import httpx

from app.config import settings
from app.rag.search import Hit

log = logging.getLogger(__name__)

_model = None
_model_backend: str | None = None
_load_lock = threading.Lock()
_jina_client: httpx.Client | None = None
_failed_until: float = 0.0
_RETRY_COOLDOWN_SECONDS = 60.0


def _sigmoid(value: float) -> float:
    if value >= 0:
        z = math.exp(-value)
        return 1.0 / (1.0 + z)
    z = math.exp(value)
    return z / (1.0 + z)


def _load():
    """Load a cross-encoder once (thread-safe). fastembed first, ST second."""
    global _model, _model_backend
    if _model is not None:
        return _model

    with _load_lock:
        if _model is not None:
            return _model

        try:
            from fastembed.rerank.cross_encoder import TextCrossEncoder  # type: ignore

            cpu_threads = min(6, max(2, (os.cpu_count() or 4) // 2))
            kwargs: dict = {"model_name": settings.rerank_model, "threads": cpu_threads}
            cache = settings.fastembed_cache_path
            if cache:
                kwargs["cache_dir"] = cache
            log.info("loading fastembed reranker %s (threads=%d)", settings.rerank_model, cpu_threads)
            _model = TextCrossEncoder(**kwargs)
            _model_backend = "fastembed"
            return _model
        except Exception as exc:  # noqa: BLE001
            log.info(
                "fastembed reranker unavailable (%s), trying sentence-transformers", exc
            )

        from sentence_transformers import CrossEncoder  # type: ignore

        log.info("loading sentence-transformers reranker %s", settings.rerank_model)
        _model = CrossEncoder(settings.rerank_model, device=settings.embedding_device)
        _model_backend = "sentence-transformers"
        return _model


def _rerank_passage(hit: Hit, max_chars: int) -> str:
    """
    Strip the verbose `[Title | Kind | Category | ...]` chunk prefix before
    cross-encoder scoring so `max_chars` goes to actual document text (P-001).
    """
    body = hit.content or ""
    if body.startswith("[") and "\n" in body:
        first, rest = body.split("\n", 1)
        if first.endswith("]"):
            body = rest.lstrip()
    prefix = hit.title_en
    if hit.section_title and hit.section_title.lower() not in prefix.lower():
        prefix = f"{prefix} — {hit.section_title[:80]}"
    combined = f"{prefix}\n{body}" if prefix else body
    return combined[:max_chars]


def _rerank_jina_sync(query: str, hits: list[Hit], top_n: int) -> list[Hit]:
    """Zero-RAM multilingual cross-encoder reranking via Jina Reranker API (~180ms)."""
    global _jina_client, _failed_until
    if _jina_client is None:
        _jina_client = httpx.Client(timeout=httpx.Timeout(15.0, connect=5.0))

    max_chars = max(400, int(settings.rerank_max_chars))
    docs = [_rerank_passage(hit, max_chars) for hit in hits]
    started = time.perf_counter()
    try:
        resp = _jina_client.post(
            "https://api.jina.ai/v1/rerank",
            headers={"Authorization": f"Bearer {settings.jina_api_key.strip()}"},
            json={
                "model": settings.jina_rerank_model,
                "query": query,
                "documents": docs,
                "top_n": len(hits),
            },
        )
        if resp.status_code >= 400:
            raise RuntimeError(f"Jina rerank error {resp.status_code}: {resp.text[:200]}")
        for item in resp.json().get("results") or []:
            idx = int(item["index"])
            if 0 <= idx < len(hits):
                hits[idx].score = float(item["relevance_score"])
                hits[idx].reranked = True
    except Exception as exc:  # noqa: BLE001
        _failed_until = time.monotonic() + _RETRY_COOLDOWN_SECONDS
        log.warning("Jina reranker unavailable, keeping RRF order: %s", exc)
        return hits[:top_n]

    ordered = sorted(hits, key=lambda h: h.score, reverse=True)
    log.info(
        "reranked %s candidates via Jina API in %.2fs (top %.3f)",
        len(hits),
        time.perf_counter() - started,
        ordered[0].score if ordered else 0.0,
    )
    return ordered[:top_n]


def _use_jina() -> bool:
    mode = (settings.rerank_backend or "auto").strip().lower()
    if mode == "jina":
        return bool(settings.jina_api_key.strip())
    if mode == "auto" and settings.jina_api_key.strip():
        try:
            __import__("fastembed")
            return False
        except Exception:  # noqa: BLE001
            return True
    return False


def _rerank_sync(query: str, hits: list[Hit], top_n: int) -> list[Hit]:
    global _failed_until
    mode = (settings.rerank_backend or "auto").strip().lower()
    if mode == "none":
        return hits[:top_n]
    if _use_jina():
        return _rerank_jina_sync(query, hits, top_n)
    try:
        model = _load()
    except Exception as exc:  # noqa: BLE001
        _failed_until = time.monotonic() + _RETRY_COOLDOWN_SECONDS
        log.warning("reranker unavailable, keeping RRF order: %s", exc)
        return hits[:top_n]

    max_chars = max(400, int(settings.rerank_max_chars))
    pairs = [(query, _rerank_passage(hit, max_chars)) for hit in hits]
    started = time.perf_counter()

    if _model_backend == "fastembed":
        raw = list(model.rerank(query, [content for _, content in pairs]))
    else:
        raw = model.predict(pairs, batch_size=8, show_progress_bar=False)

    for hit, value in zip(hits, raw):
        hit.score = _sigmoid(float(value))
        hit.reranked = True

    ordered = sorted(hits, key=lambda h: h.score, reverse=True)
    log.info(
        "reranked %s candidates in %.2fs (top %.3f)",
        len(hits),
        time.perf_counter() - started,
        ordered[0].score if ordered else 0.0,
    )
    return ordered[:top_n]


def warm_up() -> bool:
    """Pre-load the local cross-encoder at startup (no-op for API or disabled reranker)."""
    mode = (settings.rerank_backend or "auto").strip().lower()
    if not settings.rerank_enabled or mode == "none":
        return False
    if _use_jina():
        log.info("reranker ready via Jina API (%s, 0 MB local RAM)", settings.jina_rerank_model)
        return True
    try:
        _load()
        return True
    except Exception as exc:  # noqa: BLE001
        log.warning("reranker warm-up skipped: %s", exc)
        return False


async def rerank(query: str, hits: list[Hit], *, top_n: int | None = None) -> list[Hit]:
    if not hits:
        return []
    if not settings.rerank_enabled or time.monotonic() < _failed_until:
        return hits[: top_n or len(hits)]

    limit = top_n or settings.final_context_chunks
    candidates = hits[: max(limit, settings.rerank_candidates)]
    return await asyncio.to_thread(_rerank_sync, query, candidates, limit)
