"""
Crash-safe, non-blocking Universal Bilingual Ingestion Pipeline (v2.0).

    claim job -> extract (off-loop) -> unified visual OCR / Vision VLM ->
    Bengali normalize -> contextual chunk -> batch embed ->
    single ACID commit (chunks + ACTIVE + atomic supersede + cache invalidation)

Every stage updates ``ingest_jobs`` (stage, progress, heartbeat_at) so the UI
can render smooth real-time progress and crashed ``RUNNING`` jobs automatically
recover on restart.
"""

from __future__ import annotations

import asyncio
import json
import logging
import time
from typing import Any
from uuid import UUID

import asyncpg

from app.config import settings
from app.db import get_pool
from app.embedding import (
    aembed_texts,
    backend as embedding_backend,
    ensure_index_compatible,
    record_limited_quality,
    to_halfvec,
)
from app.ingestion.chunker import ChunkContext, chunk_pages
from app.ingestion.extract import (
    ExtractedPage,
    ExtractionError,
    extract,
    render_pdf_page_png,
)
from app.ingestion.normalize import normalize_markdown
from app.ingestion.ocr import (
    OcrError,
    ocr_image,
    prepare_for_vision,
    should_escalate_to_vision,
)
from app.rag import llm
from app.services.notify import (
    auto_resolve_gaps_for_document,
    notify_followers_of_upload,
)
from app.storage import StorageError, storage

log = logging.getLogger(__name__)

EMBED_BATCH = 4
EMBED_BATCH_API = 24
MAX_JOB_ATTEMPTS = 3
_poll_wakeup = asyncio.Event()


def _embed_batch_size() -> int:
    """Use 24-chunk HTTP batches for cloud API embeddings; keep 4 for local CPU."""
    try:
        if embedding_backend() in ("gemini", "openai_compat"):
            return EMBED_BATCH_API
    except Exception:  # noqa: BLE001
        pass
    return EMBED_BATCH


# ---------------------------------------------------------------------------
# Job queue bookkeeping & crash recovery
# ---------------------------------------------------------------------------

async def _job(conn: asyncpg.Connection, job_id: UUID, **fields: Any) -> None:
    if not fields:
        return
    assignments: list[str] = ["heartbeat_at = NOW()"]
    args: list[Any] = []
    for column, value in fields.items():
        args.append(value)
        assignments.append(f"{column} = ${len(args)}")
    args.append(job_id)
    await conn.execute(
        f"UPDATE ingest_jobs SET {', '.join(assignments)} WHERE id = ${len(args)}",
        *args,
    )


async def _stage(pool: asyncpg.Pool, job_id: UUID, stage: str, progress: int) -> None:
    await pool.execute(
        """
        UPDATE ingest_jobs
        SET stage = $2, progress = $3, heartbeat_at = NOW()
        WHERE id = $1
        """,
        job_id,
        stage,
        progress,
    )


async def enqueue(document_id: UUID) -> UUID:
    """Create a QUEUED job and wake the worker."""
    pool = get_pool()
    job_id = await pool.fetchval(
        "INSERT INTO ingest_jobs (document_id, status) VALUES ($1, 'QUEUED') RETURNING id",
        document_id,
    )
    _poll_wakeup.set()
    return job_id


async def recover_stale_jobs(pool: asyncpg.Pool) -> int:
    """
    Re-queue ``RUNNING`` jobs left behind by a crashed/restarted API process.
    Exhausted jobs (``attempts >= MAX_JOB_ATTEMPTS``) are marked FAILED cleanly.
    """
    stale_minutes = max(2, int(settings.worker_stale_minutes))
    requeued = await pool.fetch(
        """
        UPDATE ingest_jobs
        SET status = 'QUEUED',
            stage = 'recovered',
            heartbeat_at = NOW()
        WHERE status = 'RUNNING'
          AND COALESCE(heartbeat_at, started_at, created_at)
              < NOW() - make_interval(mins => $1::int)
          AND attempts < $2
        RETURNING id
        """,
        stale_minutes,
        MAX_JOB_ATTEMPTS,
    )

    failed = await pool.fetch(
        """
        UPDATE ingest_jobs
        SET status = 'FAILED',
            stage = 'timeout',
            error = 'Job exceeded maximum retries after worker interruption',
            finished_at = NOW()
        WHERE status = 'RUNNING'
          AND COALESCE(heartbeat_at, started_at, created_at)
              < NOW() - make_interval(mins => $1::int)
          AND attempts >= $2
        RETURNING document_id
        """,
        stale_minutes,
        MAX_JOB_ATTEMPTS,
    )
    for row in failed:
        await pool.execute(
            """
            UPDATE documents
            SET status = 'FAILED',
                ingest_error = 'Ingestion timed out after worker interruption. Use Retry to re-run.'
            WHERE id = $1 AND status = 'PROCESSING'
            """,
            row["document_id"],
        )

    if requeued or failed:
        log.warning(
            "recovered stale jobs: requeued=%d failed=%d", len(requeued), len(failed)
        )
    return len(requeued)


async def claim_next_job(pool: asyncpg.Pool) -> dict[str, Any] | None:
    """Atomically claim the oldest QUEUED job using SKIP LOCKED."""
    row = await pool.fetchrow(
        """
        UPDATE ingest_jobs
        SET status = 'RUNNING',
            attempts = attempts + 1,
            started_at = COALESCE(started_at, NOW()),
            heartbeat_at = NOW(),
            stage = 'claim',
            progress = 5
        WHERE id = (
            SELECT id FROM ingest_jobs
            WHERE status = 'QUEUED'
            ORDER BY created_at
            LIMIT 1
            FOR UPDATE SKIP LOCKED
        )
        RETURNING id, document_id, attempts
        """
    )
    return dict(row) if row else None


# ---------------------------------------------------------------------------
# Unified visual OCR + TokenHarbor Vision VLM pass
# ---------------------------------------------------------------------------

async def _process_visual_pages(
    pool: asyncpg.Pool,
    job_id: UUID,
    pages: list[ExtractedPage],
    *,
    extraction_mode: str,
    doc_title: str,
    raw_file_bytes: bytes | None = None,
    file_type: str = "",
) -> tuple[list[ExtractedPage], dict[str, Any]]:
    """
    Process ALL visual pages (scanned PDFs, Bijoy/broken-CMap PDFs, uploaded
    photos, and embedded DOCX/PPTX images) off the event loop with:
      * On-demand 300 DPI PDF rendering (P-028: prevents OOM on 150-page scans)
      * Bounded parallel Vision transcription (P-026: ~3x faster multi-page scans)
    """
    visual_indices = [
        idx
        for idx, page in enumerate(pages)
        if page.method == "pending-visual"
        and (page.image_bytes is not None or (page.meta.get("render_from_pdf") and raw_file_bytes))
    ]

    meta: dict[str, Any] = {
        "pages": len(pages),
        "visual_pages": len(visual_indices),
        "extraction_mode": extraction_mode,
        "engines": sorted({p.method for p in pages if p.method != "pending-visual"}),
        "vision_pages": [],
        "low_confidence_pages": [],
        "page_reports": [],
    }

    if not visual_indices:
        meta["page_reports"] = [
            {
                "page": p.page_number,
                "method": p.method,
                "confidence": round(p.confidence, 3),
                "chars": len(p.markdown),
                "warnings": p.meta.get("warnings", []),
            }
            for p in pages
        ]
        return pages, meta

    await _stage(pool, job_id, "ocr", 22)
    sem = asyncio.Semaphore(max(1, int(settings.vision_max_concurrency)))
    progress_lock = asyncio.Lock()
    completed = 0
    total_visual = len(visual_indices)

    async def _handle_one(idx: int) -> None:
        nonlocal completed
        async with sem:
            page = pages[idx]
            warnings: list[str] = list(page.meta.get("warnings", []))

            img_bytes = page.image_bytes
            if img_bytes is None and raw_file_bytes and file_type == "PDF":
                try:
                    img_bytes = await asyncio.to_thread(
                        render_pdf_page_png,
                        raw_file_bytes,
                        page.page_number,
                        dpi=settings.ocr_render_dpi,
                    )
                except Exception as exc:  # noqa: BLE001
                    log.warning("on-demand PDF render failed page %s: %s", page.page_number, exc)
                    warnings.append(f"PDF page render failed: {exc}")
                    page.method = "pymupdf" if page.markdown.strip() else "ocr-unavailable"
                    page.meta["warnings"] = warnings
                    return

            if not img_bytes:
                page.method = "ocr-unavailable"
                page.meta["warnings"] = warnings
                return

            local_text = ""
            local_engine = "ocr-unavailable"
            local_conf = 0.0

            skip_local = extraction_mode == "accurate" and llm.available()
            if not skip_local:
                try:
                    local_text, local_engine, local_conf = await asyncio.to_thread(
                        ocr_image, img_bytes, engine=settings.ocr_engine
                    )
                except OcrError as exc:
                    log.info("local OCR skipped on page %s: %s", page.page_number, exc)
                    warnings.append(str(exc))

            escalate, reason = should_escalate_to_vision(
                local_text,
                engine_used=local_engine,
                confidence=local_conf,
                extraction_mode=extraction_mode,
                visual_reason=page.visual_reason,
            )

            used_vision = False
            if escalate and llm.available():
                async with progress_lock:
                    await _stage(
                        pool,
                        job_id,
                        "vision",
                        22 + int(28 * (completed + 0.4) / max(1, total_visual)),
                    )
                try:
                    jpg_bytes, mime = await asyncio.to_thread(prepare_for_vision, img_bytes)
                    vision_text = await llm.vision_transcribe(
                        jpg_bytes,
                        mime=mime,
                        page_hint=f"Document: {doc_title}, page {page.page_number} ({reason})",
                    )
                    if vision_text.strip():
                        page.markdown = vision_text.strip()
                        page.method = "vision"
                        page.confidence = 0.96
                        page.needs_vision = False
                        used_vision = True
                        async with progress_lock:
                            meta["vision_pages"].append(page.page_number)
                            meta["engines"].append("vision")
                except Exception as exc:  # noqa: BLE001
                    log.warning(
                        "vision transcription failed on page %s (%s): %s",
                        page.page_number,
                        reason,
                        exc,
                    )
                    warnings.append(f"Vision escalation failed: {exc}")

            if not used_vision:
                if local_text.strip():
                    page.markdown = local_text
                    page.method = local_engine
                    page.confidence = local_conf
                    async with progress_lock:
                        meta["engines"].append(local_engine)
                        if escalate:
                            meta["low_confidence_pages"].append(page.page_number)
                            warnings.append(
                                f"Kept {local_engine} output ({reason}); Vision unavailable."
                            )
                else:
                    page.method = "ocr-unavailable"
                    page.confidence = 0.0
                    async with progress_lock:
                        meta["low_confidence_pages"].append(page.page_number)
                    warnings.append(
                        "No text extracted. Configure TOKENHARBOR_API_KEY (Vision VLM) or install Tesseract ben+eng."
                    )

            # Free image bytes immediately to keep RAM flat
            page.image_bytes = None
            page.meta["warnings"] = warnings
            page.meta["escalation_reason"] = reason if escalate else None

            async with progress_lock:
                completed += 1
                await _stage(
                    pool,
                    job_id,
                    "ocr",
                    22 + int(28 * completed / max(1, total_visual)),
                )

    await asyncio.gather(*(_handle_one(idx) for idx in visual_indices))

    meta["vision_pages"] = sorted(meta["vision_pages"])
    meta["low_confidence_pages"] = sorted(meta["low_confidence_pages"])
    meta["engines"] = sorted(set(meta["engines"]))
    meta["page_reports"] = [
        {
            "page": p.page_number,
            "method": p.method,
            "confidence": round(p.confidence, 3),
            "chars": len(p.markdown),
            "warnings": p.meta.get("warnings", []),
        }
        for p in pages
    ]
    return pages, meta


# ---------------------------------------------------------------------------
# Document processing
# ---------------------------------------------------------------------------

async def process_document(
    document_id: UUID,
    *,
    job_id: UUID | None = None,
    pool: asyncpg.Pool | None = None,
) -> dict[str, Any]:
    """
    Run a document through extraction, visual OCR/Vision, Bengali normalization,
    contextual chunking, embedding, and atomic storage.
    """
    pool = pool or get_pool()
    started = time.perf_counter()

    doc = await pool.fetchrow(
        """
        SELECT d.id, d.title_en, d.title_bn, d.file_type, d.file_url,
               d.category_id, d.department_id, d.course_code,
               d.effective_from, d.document_kind, d.trust_level,
               d.review_status, d.extraction_mode, d.supersedes_doc_id,
               c.name_en AS category_name,
               dep.code  AS department_code
        FROM documents d
        JOIN categories c ON c.id = d.category_id
        LEFT JOIN departments dep ON dep.id = d.department_id
        WHERE d.id = $1
        """,
        document_id,
    )
    if doc is None:
        raise LookupError(f"Document {document_id} does not exist")

    if job_id is None:
        job_id = await pool.fetchval(
            """
            INSERT INTO ingest_jobs (document_id, status, started_at, heartbeat_at, stage, progress)
            VALUES ($1, 'RUNNING', NOW(), NOW(), 'start', 5)
            RETURNING id
            """,
            document_id,
        )

    try:
        await ensure_index_compatible(pool)
        await pool.execute(
            "UPDATE documents SET status = 'PROCESSING', ingest_error = NULL WHERE id = $1",
            document_id,
        )
        await _stage(pool, job_id, "extract", 10)

        try:
            data = await storage.aread(doc["file_url"])
        except StorageError as exc:
            raise ExtractionError(f"Stored file is missing: {exc}") from exc

        extraction_mode = str(doc["extraction_mode"] or "standard")
        pages = await asyncio.to_thread(
            extract,
            data,
            str(doc["file_type"]),
            dpi=settings.ocr_render_dpi,
            extraction_mode=extraction_mode,
        )

        # --- Unified visual OCR / Vision VLM stage -------------------------
        pages, ocr_meta = await _process_visual_pages(
            pool,
            job_id,
            pages,
            extraction_mode=extraction_mode,
            doc_title=doc["title_en"],
            raw_file_bytes=data,
            file_type=str(doc["file_type"]),
        )

        # --- Post-extraction Bengali canonicalization & table repair -------
        await _stage(pool, job_id, "normalize", 52)
        for page in pages:
            if page.markdown:
                cleaned, norm_warnings = normalize_markdown(page.markdown)
                page.markdown = cleaned
                if norm_warnings:
                    page.meta.setdefault("warnings", []).extend(norm_warnings)

        # --- Contextual hierarchical chunking ------------------------------
        await _stage(pool, job_id, "chunk", 58)
        chunk_ctx = ChunkContext(
            title_en=doc["title_en"],
            title_bn=doc["title_bn"],
            category_name=doc["category_name"],
            document_kind=str(doc["document_kind"] or "OTHER"),
            department_code=doc["department_code"],
            course_code=doc["course_code"],
            effective_from=doc["effective_from"].isoformat() if doc["effective_from"] else None,
        )
        chunks = await asyncio.to_thread(chunk_pages, pages, context=chunk_ctx)
        if not chunks:
            raise ExtractionError(
                "No readable text was extracted. For scanned or photographed Bengali "
                "notices, configure TOKENHARBOR_API_KEY (Vision VLM) or install Tesseract ben+eng."
            )

        # --- Batch embed (off event loop, yielding between batches for chat P-008) ---
        await _stage(pool, job_id, "embed", 66)
        batch_size = _embed_batch_size()
        vectors: list[list[float]] = []
        for offset in range(0, len(chunks), batch_size):
            batch = [c.markdown for c in chunks[offset : offset + batch_size]]
            vectors.extend(await aembed_texts(batch, batch_size=batch_size))
            progress = 66 + int(24 * min(1.0, (offset + len(batch)) / len(chunks)))
            await _stage(pool, job_id, "embed", progress)
            await asyncio.sleep(0)

        if len(vectors) != len(chunks):
            raise RuntimeError(
                f"embedding count mismatch: {len(vectors)} vectors for {len(chunks)} chunks"
            )

        # --- Single ACID commit --------------------------------------------
        await _stage(pool, job_id, "store", 92)
        page_count = max(page.page_number for page in pages)
        async with pool.acquire() as conn:
            async with conn.transaction():
                await conn.execute(
                    "DELETE FROM document_chunks WHERE document_id = $1", document_id
                )
                await conn.executemany(
                    """
                    INSERT INTO document_chunks (
                        document_id, category_id, department_id, page_number,
                        chunk_index, section_title, content_markdown, embedding
                    ) VALUES ($1, $2, $3, $4, $5, $6, $7, $8::halfvec)
                    """,
                    [
                        (
                            document_id,
                            doc["category_id"],
                            doc["department_id"],
                            chunk.page_number,
                            chunk.index,
                            chunk.section_title,
                            chunk.markdown,
                            to_halfvec(vector),
                        )
                        for chunk, vector in zip(chunks, vectors)
                    ],
                )
                await conn.execute(
                    """
                    UPDATE documents
                    SET status = 'ACTIVE',
                        page_count = $2,
                        chunk_count = $3,
                        ingest_error = NULL,
                        ocr_metadata = $4::jsonb
                    WHERE id = $1
                    """,
                    document_id,
                    page_count,
                    len(chunks),
                    json.dumps(ocr_meta, ensure_ascii=False),
                )

                # Atomic supersede swap: archive the older doc ONLY after the
                # replacement has succeeded and is approved.
                affected_categories = [doc["category_id"]]
                if (
                    doc["supersedes_doc_id"] is not None
                    and str(doc["review_status"]) == "APPROVED"
                ):
                    old_cat = await conn.fetchval(
                        """
                        UPDATE documents
                        SET status = 'ARCHIVED'
                        WHERE id = $1 AND id <> $2
                        RETURNING category_id
                        """,
                        doc["supersedes_doc_id"],
                        document_id,
                    )
                    if old_cat is not None and old_cat not in affected_categories:
                        affected_categories.append(old_cat)

                if str(doc["review_status"]) == "APPROVED":
                    await conn.execute(
                        "SELECT invalidate_query_cache($1::uuid[])",
                        affected_categories,
                    )

                await _job(
                    conn,
                    job_id,
                    status="SUCCEEDED",
                    stage="done",
                    progress=100,
                    error=None,
                )
                await conn.execute(
                    "UPDATE ingest_jobs SET finished_at = NOW() WHERE id = $1", job_id
                )

        elapsed = time.perf_counter() - started
        await record_limited_quality(pool)
        if str(doc["review_status"]) == "APPROVED":
            try:
                await auto_resolve_gaps_for_document(pool, document_id)
            except Exception:  # noqa: BLE001 - never fail completed ingestion
                log.exception("auto gap resolution failed for doc %s", document_id)
            try:
                await notify_followers_of_upload(pool, document_id)
            except Exception:  # noqa: BLE001 - never fail completed ingestion
                log.exception("follower notification failed for doc %s", document_id)
        log.info(
            "ingested %s (%s pages -> %s chunks, mode=%s) in %.1fs using %s",
            document_id,
            page_count,
            len(chunks),
            extraction_mode,
            elapsed,
            embedding_backend(),
        )
        return {
            "document_id": str(document_id),
            "job_id": str(job_id),
            "pages": page_count,
            "chunks": len(chunks),
            "seconds": round(elapsed, 2),
            "ocr": ocr_meta,
        }

    except Exception as exc:  # noqa: BLE001 - record, never crash worker
        message = f"{type(exc).__name__}: {exc}"
        log.exception("ingestion failed for %s", document_id)
        try:
            await pool.execute(
                "UPDATE documents SET status = 'FAILED', ingest_error = $2 WHERE id = $1",
                document_id,
                message[:2000],
            )
            await pool.execute(
                """
                UPDATE ingest_jobs
                SET status = 'FAILED', stage = 'error', error = $2, finished_at = NOW()
                WHERE id = $1
                """,
                job_id,
                message[:2000],
            )
        except Exception:  # noqa: BLE001
            log.exception("could not record ingestion failure")
        return {"document_id": str(document_id), "job_id": str(job_id), "error": message}


# ---------------------------------------------------------------------------
# Worker loop
# ---------------------------------------------------------------------------

async def worker_loop(poll_seconds: float = 2.0, *, max_concurrency: int = 2) -> None:
    """
    Run until cancelled. Recovers stale jobs, purges expired cache rows (P-022),
    and processes up to ``max_concurrency`` documents concurrently so slow Vision
    PDFs never block quick text/DOCX uploads (P-026).
    """
    pool = get_pool()
    log.info("ingestion worker started (poll=%ss concurrency=%d)", poll_seconds, max_concurrency)

    try:
        await recover_stale_jobs(pool)
    except Exception:  # noqa: BLE001
        log.exception("initial stale-job recovery failed")

    last_sweep = time.monotonic()
    active_tasks: set[asyncio.Task[Any]] = set()

    def _on_done(task: asyncio.Task[Any]) -> None:
        active_tasks.discard(task)
        _poll_wakeup.set()

    try:
        while True:
            try:
                if time.monotonic() - last_sweep > 120.0:
                    await recover_stale_jobs(pool)
                    # P-022: periodic expired query_cache cleanup
                    await pool.execute("DELETE FROM query_cache WHERE expires_at <= NOW()")
                    last_sweep = time.monotonic()

                while len(active_tasks) < max(1, max_concurrency):
                    job = await claim_next_job(pool)
                    if job is None:
                        break
                    task = asyncio.create_task(
                        process_document(job["document_id"], job_id=job["id"], pool=pool),
                        name=f"ingest-{job['document_id']}",
                    )
                    active_tasks.add(task)
                    task.add_done_callback(_on_done)

                _poll_wakeup.clear()
                try:
                    await asyncio.wait_for(_poll_wakeup.wait(), timeout=poll_seconds)
                except asyncio.TimeoutError:
                    pass
            except asyncio.CancelledError:
                raise
            except Exception:  # noqa: BLE001
                log.exception("worker iteration failed")
                await asyncio.sleep(poll_seconds)
    except asyncio.CancelledError:
        log.info("ingestion worker stopping (%d active jobs)", len(active_tasks))
        for task in list(active_tasks):
            task.cancel()
        if active_tasks:
            await asyncio.gather(*active_tasks, return_exceptions=True)
        raise


def wake_worker() -> None:
    _poll_wakeup.set()
