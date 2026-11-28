"""
Embeddings.

One module owns the vector representation of text; nothing else may import an
embedding library or know how a vector is produced.

Backends (``EMBEDDING_BACKEND``):

    auto                sentence-transformers if importable, else fastembed,
                        else the hashed fallback
    sentence-transformers
                        ``BAAI/bge-m3`` (1024-dim), the documented default.
                        Requires torch (~250 MB CPU wheel) + a 2.2 GB model.
    fastembed           ONNX Runtime, no torch. Any model fastembed supports;
                        ``Qwen/Qwen3-Embedding-0.6B-Q`` (1024-dim, int8,
                        multilingual incl. Bengali) is the demo default.
    hash                deterministic hashed n-gram vectors. Lexical, not
                        semantic, and clearly labelled in /health. It exists so
                        ingestion, retrieval and the UI work before any model
                        has been downloaded.

All vectors are L2-normalised, so cosine similarity == dot product.

Switching backend or model changes the vector space: existing chunks become
meaningless. ``ensure_index_compatible`` records the active signature in
``app_meta`` and refuses to add documents under a different one.
"""

from __future__ import annotations

import asyncio
import hashlib
import logging
import math
import os
import re
import threading
import time
import unicodedata
from collections import OrderedDict

import httpx

from app.config import settings

log = logging.getLogger(__name__)

_model = None
_backend: str | None = None
_active_name: str | None = None
_load_lock = threading.Lock()
_http_client: httpx.Client | None = None
# Serialize background ingestion batches so they never starve live chat queries (P-008)
_ingest_sem = threading.Semaphore(1)
_query_cache_lock = threading.Lock()
_query_cache: OrderedDict[str, list[float]] = OrderedDict()
_QUERY_CACHE_MAX = 512

_WORD_WEIGHT = 1.0
_NGRAM_WEIGHT = 0.45
_BENGALI_RANGE = re.compile(r"[\u0980-\u09FF]")
_TOKEN_RE = re.compile(r"[\w\u0980-\u09FF]+", re.UNICODE)

# Qwen3-Embedding was trained with this instruction format for retrieval.
_QWEN_QUERY_PREFIX = (
    "Instruct: Given a Bangladeshi university question, retrieve the official "
    "documents that answer it.\nQuery: "
)
_BGE_EN_QUERY_PREFIX = "Represent this sentence for searching relevant passages: "


class EmbeddingError(Exception):
    pass


# ---------------------------------------------------------------------------
# Backend selection
# ---------------------------------------------------------------------------

def _importable(module: str) -> bool:
    try:
        __import__(module)
        return True
    except Exception:  # noqa: BLE001 - missing or broken native dependency
        return False


def backend() -> str:
    """'sentence-transformers' | 'fastembed' | 'gemini' | 'openai_compat' | 'hash'. Resolved once."""
    global _backend
    if _backend is not None:
        return _backend

    requested = (settings.embedding_backend or "auto").lower()

    if requested == "hash":
        _backend = "hash"
    elif requested == "gemini":
        if not settings.gemini_api_key.strip():
            raise EmbeddingError(
                "EMBEDDING_BACKEND=gemini requires GEMINI_API_KEY (free on Google AI Studio)."
            )
        _backend = "gemini"
    elif requested in ("openai_compat", "openai", "jina", "api"):
        if not settings.embedding_api_key.strip() or not settings.embedding_api_base_url.strip():
            raise EmbeddingError(
                "EMBEDDING_BACKEND=openai_compat requires EMBEDDING_API_BASE_URL and EMBEDDING_API_KEY."
            )
        _backend = "openai_compat"
    elif requested == "sentence-transformers":
        if not _importable("sentence_transformers"):
            raise EmbeddingError(
                "EMBEDDING_BACKEND=sentence-transformers but the package is not "
                "importable. Install requirements-ml.txt or switch to fastembed/gemini."
            )
        _backend = "sentence-transformers"
    elif requested == "fastembed":
        if not _importable("fastembed"):
            raise EmbeddingError(
                "EMBEDDING_BACKEND=fastembed but the package is not installed"
            )
        _backend = "fastembed"
    else:  # auto
        if _importable("sentence_transformers"):
            _backend = "sentence-transformers"
        elif _importable("fastembed"):
            _backend = "fastembed"
        elif settings.gemini_api_key.strip():
            _backend = "gemini"
        elif settings.embedding_api_key.strip() and settings.embedding_api_base_url.strip():
            _backend = "openai_compat"
        else:
            _backend = "hash"
            log.warning(
                "No embedding backend installed or configured — using the hashed n-gram "
                "fallback. Set GEMINI_API_KEY (free, 0 MB RAM) or install fastembed."
            )

    return _backend


def _fastembed_name() -> str:
    """
    fastembed only accepts models from its registry. If EMBEDDING_MODEL is not
    one of them (the documented default is bge-m3), use FASTEMBED_MODEL.
    """
    try:
        from fastembed import TextEmbedding  # type: ignore

        supported = {m["model"] for m in TextEmbedding.list_supported_models()}
    except Exception:  # noqa: BLE001
        supported = set()

    if settings.embedding_model in supported:
        return settings.embedding_model
    fallback = settings.fastembed_model
    if fallback not in supported:
        raise EmbeddingError(
            f"Neither {settings.embedding_model!r} nor {fallback!r} is a fastembed "
            "model. Run: python -c \"from fastembed import TextEmbedding; "
            "print([m['model'] for m in TextEmbedding.list_supported_models()])\""
        )
    log.info(
        "fastembed does not support %s; using %s instead",
        settings.embedding_model,
        fallback,
    )
    return fallback


def model_name() -> str:
    """Cheap, side-effect-free label for logs and /health."""
    global _active_name
    if _active_name is not None:
        return _active_name

    which = backend()
    if which == "sentence-transformers":
        _active_name = settings.embedding_model
    elif which == "fastembed":
        _active_name = _fastembed_name()
    elif which == "gemini":
        _active_name = settings.gemini_embedding_model
    elif which == "openai_compat":
        _active_name = settings.embedding_api_model
    else:
        _active_name = "hash-ngram-1024"
    return _active_name


def _get_http_client() -> httpx.Client:
    global _http_client
    if _http_client is None:
        _http_client = httpx.Client(
            timeout=httpx.Timeout(30.0, connect=8.0),
            limits=httpx.Limits(max_connections=20, max_keepalive_connections=10),
        )
    return _http_client


def _post_with_retry(
    client: httpx.Client,
    url: str,
    *,
    headers: dict[str, str],
    payload: dict,
    provider: str,
) -> httpx.Response:
    """POST with automatic exponential backoff on 429 / 503 transient limits."""
    delays = (2.0, 5.0, 12.0)
    resp: httpx.Response | None = None
    for attempt in range(len(delays) + 1):
        resp = client.post(url, headers=headers, json=payload)
        if resp.status_code not in (429, 500, 502, 503, 504):
            return resp
        if attempt >= len(delays):
            break
        retry_after = resp.headers.get("retry-after", "").strip()
        wait_s = delays[attempt]
        if retry_after.isdigit():
            wait_s = min(30.0, max(1.0, float(retry_after)))
        log.warning(
            "%s embedding API returned %s; retrying in %.1fs (%d/%d)",
            provider,
            resp.status_code,
            wait_s,
            attempt + 1,
            len(delays),
        )
        time.sleep(wait_s)
    assert resp is not None
    return resp


def _embed_gemini(texts: list[str], *, query: bool) -> list[list[float]]:
    """
    Google Gemini Embedding API (``gemini-embedding-001``, 1024-dim Matryoshka).
    100% free tier on Google AI Studio, ~120-200ms latency, 0 MB local RAM,
    strong multilingual Bengali + English accuracy.
    Batches 24 chunks per request (stays well under the 30k TPM free-tier ceiling)
    with automatic 429/503 backoff retry.
    """
    model_id = (settings.gemini_embedding_model or "gemini-embedding-001").strip()
    model_path = model_id if model_id.startswith("models/") else f"models/{model_id}"
    url = f"https://generativelanguage.googleapis.com/v1beta/{model_path}:batchEmbedContents"
    task_type = "RETRIEVAL_QUERY" if query else "RETRIEVAL_DOCUMENT"
    client = _get_http_client()
    out: list[list[float]] = []

    for offset in range(0, len(texts), 24):
        batch = texts[offset : offset + 24]
        payload = {
            "requests": [
                {
                    "model": model_path,
                    "content": {"parts": [{"text": t[:8000]}]},
                    "taskType": task_type,
                    "outputDimensionality": int(settings.embedding_dim),
                }
                for t in batch
            ]
        }
        resp = _post_with_retry(
            client,
            url,
            headers={"x-goog-api-key": settings.gemini_api_key.strip()},
            payload=payload,
            provider="Gemini",
        )
        if resp.status_code >= 400:
            raise EmbeddingError(
                f"Gemini embedding API error ({resp.status_code}): {resp.text[:300]}"
            )
        data = resp.json()
        embeddings = data.get("embeddings") or []
        if len(embeddings) != len(batch):
            raise EmbeddingError(
                f"Gemini returned {len(embeddings)} embeddings for {len(batch)} inputs"
            )
        for item in embeddings:
            values = item.get("values") or []
            if len(values) != settings.embedding_dim:
                raise EmbeddingError(
                    f"Gemini returned {len(values)}-dim vector, expected {settings.embedding_dim}"
                )
            out.append(_l2(values))
    return out


def _embed_openai_compat(texts: list[str], *, query: bool) -> list[list[float]]:
    """
    OpenAI-compatible ``/embeddings`` API (works with Jina AI ``jina-embeddings-v3``,
    OpenAI, OpenRouter, Together, Voyage, etc.) with 0 MB local RAM.
    """
    base = settings.embedding_api_base_url.rstrip("/")
    url = base if base.endswith("/embeddings") else f"{base}/embeddings"
    model_id = (settings.embedding_api_model or "jina-embeddings-v3").strip()
    client = _get_http_client()
    out: list[list[float]] = []

    for offset in range(0, len(texts), 32):
        batch = texts[offset : offset + 32]
        payload: dict = {
            "model": model_id,
            "input": [t[:8000] for t in batch],
            "dimensions": int(settings.embedding_dim),
        }
        if "jina" in model_id.lower():
            payload["task"] = "retrieval.query" if query else "retrieval.passage"

        resp = _post_with_retry(
            client,
            url,
            headers={"Authorization": f"Bearer {settings.embedding_api_key.strip()}"},
            payload=payload,
            provider="Embedding",
        )
        if resp.status_code >= 400:
            raise EmbeddingError(
                f"Embedding API error ({resp.status_code}): {resp.text[:300]}"
            )
        rows = sorted(resp.json().get("data") or [], key=lambda r: int(r.get("index", 0)))
        if len(rows) != len(batch):
            raise EmbeddingError(
                f"Embedding API returned {len(rows)} vectors for {len(batch)} inputs"
            )
        for row in rows:
            values = row.get("embedding") or []
            if len(values) != settings.embedding_dim:
                raise EmbeddingError(
                    f"Embedding API returned {len(values)}-dim vector, expected {settings.embedding_dim}"
                )
            out.append(_l2(values))
    return out


def _load_model():
    """Load the active model once. Blocking."""
    global _model
    if _model is not None:
        return _model

    with _load_lock:
        if _model is not None:
            return _model

        which = backend()
        if which == "sentence-transformers":
            from sentence_transformers import SentenceTransformer  # type: ignore

            log.info("loading %s on %s", settings.embedding_model, settings.embedding_device)
            model = SentenceTransformer(
                settings.embedding_model, device=settings.embedding_device
            )
            dim = model.get_sentence_embedding_dimension()
            label = settings.embedding_model

        elif which == "fastembed":
            from fastembed import TextEmbedding  # type: ignore

            name = _fastembed_name()
            cpu_threads = min(6, max(2, (os.cpu_count() or 4) // 2))
            kwargs: dict = {"model_name": name, "threads": cpu_threads}
            cache = settings.fastembed_cache_path
            if cache:
                kwargs["cache_dir"] = cache
            log.info("loading fastembed model %s (threads=%d)", name, cpu_threads)
            model = TextEmbedding(**kwargs)
            probe = list(model.embed(["dimension probe"]))[0]
            dim = len(probe)
            label = name

        else:
            _model = "hash"
            _active_name = "hash-ngram-1024"
            return _model

        if int(dim) != settings.embedding_dim:
            raise EmbeddingError(
                f"{label} produces {dim}-dim vectors but EMBEDDING_DIM="
                f"{settings.embedding_dim}. Change the setting and the halfvec "
                "column together, then re-ingest."
            )

        _model = model
        _active_name = label
        return _model


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------

def _prepare(text: str, *, query: bool, name: str) -> str:
    lowered = name.lower()
    if short_backend() == "hash":
        return text
    if "qwen3" in lowered:
        return (_QWEN_QUERY_PREFIX + text) if query else text
    if "e5" in lowered:
        return ("query: " if query else "passage: ") + text
    if "bge" in lowered and "m3" not in lowered and query:
        return _BGE_EN_QUERY_PREFIX + text
    return text


def short_backend() -> str:
    return backend()


def _embed_sync(texts: list[str], *, query: bool, batch_size: int) -> list[list[float]]:
    which = backend()
    name = model_name()

    if which == "hash":
        return [_hash_embed(text) for text in texts]
    if which == "gemini":
        return _embed_gemini(texts, query=query)
    if which == "openai_compat":
        return _embed_openai_compat(texts, query=query)

    model = _load_model()
    prepared = [_prepare(text, query=query, name=name) for text in texts]

    if which == "sentence-transformers":
        vectors = model.encode(
            prepared,
            batch_size=batch_size,
            normalize_embeddings=True,
            show_progress_bar=False,
            convert_to_numpy=True,
        )
        return [[float(x) for x in row] for row in vectors]

    raw = list(model.embed(prepared, batch_size=batch_size))
    return [_l2(row) for row in raw]


def embed_texts(texts: list[str], *, batch_size: int = 16) -> list[list[float]]:
    """Embed documents/chunks (serialized via _ingest_sem to protect chat latency)."""
    if not texts:
        return []
    with _ingest_sem:
        return _embed_sync(texts, query=False, batch_size=batch_size)


def embed_query(text: str) -> list[float]:
    """Embed a search query with LRU caching shared across single & batch paths (P-006)."""
    if not text or not text.strip():
        raise EmbeddingError("Cannot embed an empty query")
    with _query_cache_lock:
        cached = _query_cache.get(text)
        if cached is not None:
            _query_cache.move_to_end(text)
            return cached
    vec = _embed_sync([text], query=True, batch_size=1)[0]
    with _query_cache_lock:
        _query_cache[text] = vec
        _query_cache.move_to_end(text)
        if len(_query_cache) > _QUERY_CACHE_MAX:
            _query_cache.popitem(last=False)
    return vec


async def aembed_texts(texts: list[str], *, batch_size: int = 16) -> list[list[float]]:
    """Run the blocking encoder in a worker thread so the event loop stays free."""
    return await asyncio.to_thread(embed_texts, texts, batch_size=batch_size)


async def aembed_query(text: str) -> list[float]:
    return await asyncio.to_thread(embed_query, text)


def _embed_queries_sync(texts: list[str]) -> list[list[float]]:
    """Batch-embed only uncached query variants in one ONNX pass, reusing _query_cache (P-006)."""
    if not texts:
        return []
    if len(texts) == 1:
        return [embed_query(texts[0])]

    results: list[list[float] | None] = [None] * len(texts)
    missing_idx: list[int] = []
    missing_texts: list[str] = []

    with _query_cache_lock:
        for i, t in enumerate(texts):
            if not t or not t.strip():
                raise EmbeddingError("Cannot embed an empty query")
            hit = _query_cache.get(t)
            if hit is not None:
                _query_cache.move_to_end(t)
                results[i] = hit
            else:
                missing_idx.append(i)
                missing_texts.append(t)

    if missing_texts:
        vecs = _embed_sync(missing_texts, query=True, batch_size=len(missing_texts))
        with _query_cache_lock:
            for i, text_val, vec in zip(missing_idx, missing_texts, vecs):
                results[i] = vec
                _query_cache[text_val] = vec
                _query_cache.move_to_end(text_val)
                while len(_query_cache) > _QUERY_CACHE_MAX:
                    _query_cache.popitem(last=False)

    return [v for v in results if v is not None]


async def aembed_queries(texts: list[str]) -> list[list[float]]:
    """Embed 1+ query strings in a single worker-thread batch."""
    if len(texts) == 1:
        return [await aembed_query(texts[0])]
    return await asyncio.to_thread(_embed_queries_sync, texts)


def to_halfvec(vector: list[float]) -> str:
    """
    Format a vector for asyncpg with an explicit cast.

    asyncpg has no codec for pgvector's ``halfvec``; the supported route is a
    text literal plus ``$n::halfvec`` in the SQL. Values are rounded to 5
    decimals — half precision cannot represent more, and it halves the payload.
    """
    if len(vector) != settings.embedding_dim:
        raise EmbeddingError(
            f"vector has {len(vector)} dims, expected {settings.embedding_dim}"
        )
    return "[" + ",".join(f"{x:.5f}" for x in vector) + "]"


def warm_up() -> str:
    """
    Load local models at startup (no-op for zero-RAM API backends). Returns the
    active model name or 'unavailable'.
    """
    try:
        which = backend()
        name = model_name()
        if which in ("gemini", "openai_compat", "hash"):
            log.info("embedding backend ready: %s (%s, 0 MB local RAM)", which, name)
            return name
        _load_model()
        return name
    except Exception as exc:  # noqa: BLE001
        log.error("embedding warm-up failed: %s", exc)
        return "unavailable"


# ---------------------------------------------------------------------------
# Index compatibility
# ---------------------------------------------------------------------------

def signature() -> str:
    return f"{backend()}|{model_name()}|{settings.embedding_dim}"


async def ensure_index_compatible(pool) -> None:
    """
    Refuse to mix vector spaces.

    The first ingestion records the active signature. A later ingestion under a
    different backend or model fails loudly instead of silently producing
    meaningless cosine scores. Fix by re-ingesting: `db.py reset` + ingest_dir.
    """
    sig = signature()
    row = await pool.fetchrow("SELECT value FROM app_meta WHERE key = 'embedding_signature'")
    if row is None:
        await pool.execute(
            """
            INSERT INTO app_meta (key, value) VALUES ('embedding_signature', $1)
            ON CONFLICT (key) DO NOTHING
            """,
            sig,
        )
        row = await pool.fetchrow(
            "SELECT value FROM app_meta WHERE key = 'embedding_signature'"
        )

    if row is not None and row["value"] != sig:
        raise EmbeddingError(
            f"Vector index was built with {row['value']!r} but the active model is "
            f"{sig!r}. Re-ingest the corpus after clearing it, or restore the "
            "original EMBEDDING_BACKEND/EMBEDDING_MODEL."
        )


async def record_limited_quality(pool) -> None:
    """Flag a corpus built with the lexical fallback (shown in admin stats)."""
    if backend() == "hash":
        await pool.execute(
            """
            INSERT INTO app_meta (key, value) VALUES ('embedding_quality', 'lexical-fallback')
            ON CONFLICT (key) DO UPDATE SET value = EXCLUDED.value, updated_at = NOW()
            """
        )


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _l2(vector) -> list[float]:
    values = [float(x) for x in vector]
    norm = math.sqrt(sum(x * x for x in values))
    if norm == 0.0:
        values[0] = 1.0
        return values
    return [x / norm for x in values]


def _normalise(text: str) -> str:
    text = unicodedata.normalize("NFC", text).lower()
    return " ".join(_TOKEN_RE.findall(text))


def _bucket(token: str, dim: int) -> tuple[int, float]:
    digest = hashlib.blake2b(token.encode("utf-8"), digest_size=8).digest()
    value = int.from_bytes(digest, "big")
    return value % dim, (1.0 if (value >> 63) & 1 else -1.0)


def _hash_embed(text: str) -> list[float]:
    dim = settings.embedding_dim
    vec = [0.0] * dim

    for token in _normalise(text).split():
        index, sign = _bucket("w:" + token, dim)
        vec[index] += sign * _WORD_WEIGHT

        # Character n-grams: 3 for Bengali (short, dense words), 4 for Latin.
        n = 3 if _BENGALI_RANGE.search(token) else 4
        if len(token) >= n:
            padded = f"<{token}>"
            for i in range(len(padded) - n + 1):
                index, sign = _bucket("c:" + padded[i : i + n], dim)
                vec[index] += sign * _NGRAM_WEIGHT

    return _l2(vec)
