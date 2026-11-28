"""
Chat: TokenHarbor multi-model SSE streaming, multi-turn history, citations, and honest refusals.

Stream contract (``POST /chat/stream``, ``text/event-stream``):

    event: meta    {"session_id", "language", "verdict", "top_score", "model", "citations", "cached"}
    event: token   {"text": "..."}            (repeated)
    event: error   {"message": "..."}         (only on provider/stream failure)
    event: done    {"message_id", "session_id", "verdict", "provider", "model", "latency_ms", ...}
"""

from __future__ import annotations

import asyncio
import json
import logging
import time
from typing import Any, AsyncIterator
from uuid import UUID

import asyncpg
from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import StreamingResponse

from app.config import settings
from app.db import get_pool
from app.deps import get_active_user, rate_limit
from app.embedding import aembed_query, to_halfvec
from app.rag import graph, llm
from app.rag.cache import normalize_query
from app.rag.language import detect_language
from app.rag.models import allowed_models, default_model_id, resolve_chat_model
from app.services.notify import route_gap_to_staff
from app.schemas import (
    ChatAnswerOut,
    ChatMessageOut,
    ChatRequest,
    ChatSessionDetail,
    ChatSessionOut,
    CitationOut,
    MessageOut,
    ModelsCatalogOut,
    ModelSpecOut,
)

log = logging.getLogger(__name__)

router = APIRouter(prefix="/chat", tags=["chat"])

SSE_HEADERS = {
    "Cache-Control": "no-cache, no-transform",
    "Connection": "keep-alive",
    "X-Accel-Buffering": "no",
}


# ---------------------------------------------------------------------------
# Model catalog
# ---------------------------------------------------------------------------

@router.get("/models", response_model=ModelsCatalogOut)
async def list_chat_models(
    _user: dict[str, Any] = Depends(get_active_user),
) -> ModelsCatalogOut:
    """Return the user-selectable TokenHarbor model catalog."""
    specs = allowed_models()
    return ModelsCatalogOut(
        provider="tokenharbor",
        available=llm.available(),
        default_model=default_model_id(),
        models=[ModelSpecOut(**spec.to_dict()) for spec in specs],
    )


# ---------------------------------------------------------------------------
# Turn preparation (with multi-turn history loading)
# ---------------------------------------------------------------------------

async def _prepare_turn(
    pool: asyncpg.Pool,
    user: dict[str, Any],
    payload: ChatRequest,
) -> tuple[
    UUID,
    str,
    str,
    list[dict[str, str]],
    list[UUID],
    list[tuple[UUID, int]],
    list[dict[str, Any]],
]:
    """
    Validate model & session, fetch last 6 turns + last grounded turn's cited
    chunk IDs, (document_id, page_number) pairs, and titles BEFORE inserting the
    new user message, record the user message, and return turn context.
    """
    try:
        model_spec = resolve_chat_model(payload.model)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc

    language = (
        payload.lang
        if payload.lang in ("bn", "en")
        else detect_language(payload.message)
    )

    history: list[dict[str, str]] = []
    previous_chunk_ids: list[UUID] = []
    previous_doc_pages: list[tuple[UUID, int]] = []
    previous_docs: list[dict[str, Any]] = []
    if payload.session_id is not None:
        session_row = await pool.fetchrow(
            "SELECT id, selected_model FROM chat_sessions WHERE id = $1 AND user_id = $2",
            payload.session_id,
            user["id"],
        )
        if session_row is None:
            raise HTTPException(status_code=404, detail="Chat session not found")
        session_id = session_row["id"]

        # If caller didn't pass an explicit model on this turn, honor session's saved model.
        selected_model = (
            model_spec.id
            if payload.model is not None
            else (session_row["selected_model"] or model_spec.id)
        )
        try:
            selected_model = resolve_chat_model(selected_model).id
        except ValueError:
            selected_model = default_model_id()

        prev_rows = await pool.fetch(
            """
            SELECT sender, content, verdict
            FROM chat_messages
            WHERE session_id = $1
            ORDER BY created_at DESC, id DESC
            LIMIT 6
            """,
            session_id,
        )
        for row in reversed(prev_rows):
            history.append(
                {
                    "role": "user" if row["sender"] == "USER" else "assistant",
                    "content": row["content"],
                    "verdict": row["verdict"] or "",
                }
            )

        cite_rows = await pool.fetch(
            """
            SELECT mc.citation_index, mc.chunk_id, mc.document_id, mc.page_number,
                   d.title_en, d.title_bn
            FROM message_citations mc
            JOIN documents d ON d.id = mc.document_id
            WHERE mc.message_id = (
                SELECT m.id
                FROM chat_messages m
                WHERE m.session_id = $1
                  AND m.sender = 'ASSISTANT'
                  AND m.verdict IN ('grounded', 'weak', 'cached', 'extractive')
                ORDER BY m.created_at DESC, m.id DESC
                LIMIT 1
            )
            ORDER BY mc.citation_index ASC
            """,
            session_id,
        )
        previous_chunk_ids = [r["chunk_id"] for r in cite_rows]
        previous_doc_pages = [
            (r["document_id"], int(r["page_number"])) for r in cite_rows
        ]
        previous_docs = [
            {
                "index": int(r["citation_index"]),
                "document_id": r["document_id"],
                "page_number": int(r["page_number"]),
                "title_en": r["title_en"],
                "title_bn": r["title_bn"],
            }
            for r in cite_rows
        ]

        await pool.execute(
            """
            UPDATE chat_sessions
            SET selected_category_ids = $2::uuid[],
                scoped_department_id = $3,
                scoped_uploader_id = $4,
                selected_document_kinds = $5::document_kind[],
                include_community = $6,
                lang = $7,
                selected_model = $8,
                updated_at = NOW()
            WHERE id = $1
            """,
            session_id,
            [str(c) for c in payload.category_ids],
            str(payload.department_id) if payload.department_id else None,
            str(payload.uploader_id) if payload.uploader_id else None,
            list(payload.document_kinds),
            payload.include_community,
            payload.lang,
            selected_model,
        )
    else:
        selected_model = model_spec.id
        title = " ".join(payload.message.strip().split())[:80] or "New Inquiry"
        session_id = await pool.fetchval(
            """
            INSERT INTO chat_sessions (
                user_id, title, selected_category_ids, scoped_department_id,
                scoped_uploader_id, selected_document_kinds, include_community,
                lang, selected_model
            )
            VALUES ($1, $2, $3::uuid[], $4, $5, $6::document_kind[], $7, $8, $9)
            RETURNING id
            """,
            user["id"],
            title,
            [str(c) for c in payload.category_ids],
            str(payload.department_id) if payload.department_id else None,
            str(payload.uploader_id) if payload.uploader_id else None,
            list(payload.document_kinds),
            payload.include_community,
            payload.lang,
            selected_model,
        )

    await pool.execute(
        """
        INSERT INTO chat_messages (session_id, sender, content, detected_language)
        VALUES ($1, 'USER', $2, $3)
        """,
        session_id,
        payload.message.strip(),
        language,
    )

    return (
        session_id,
        language,
        selected_model,
        history,
        previous_chunk_ids,
        previous_doc_pages,
        previous_docs,
    )


# ---------------------------------------------------------------------------
# Persistence helpers
# ---------------------------------------------------------------------------

async def _save_assistant(
    pool: asyncpg.Pool,
    session_id: UUID,
    *,
    content: str,
    language: str,
    verdict: str,
    top_score: float | None,
    provider: str | None,
    model: str | None,
    latency_ms: int,
    cached: bool,
    citations: list[dict[str, Any]],
) -> UUID:
    async with pool.acquire() as conn:
        async with conn.transaction():
            message_id = await conn.fetchval(
                """
                INSERT INTO chat_messages (
                    session_id, sender, content, detected_language, provider,
                    model_used, verdict, top_score, cached, latency_ms
                ) VALUES ($1, 'ASSISTANT', $2, $3, $4, $5, $6, $7, $8, $9)
                RETURNING id
                """,
                session_id,
                content,
                language,
                provider,
                model,
                verdict,
                top_score,
                cached,
                latency_ms,
            )

            if citations:
                await conn.executemany(
                    """
                    INSERT INTO message_citations (
                        message_id, chunk_id, document_id, page_number,
                        citation_index, similarity_score
                    )
                    SELECT $1, dc.id, dc.document_id, $2, $3, $4
                    FROM document_chunks dc
                    WHERE dc.id = $5
                    ON CONFLICT (message_id, citation_index) DO NOTHING
                    """,
                    [
                        (
                            message_id,
                            int(item.get("page_number", 1)),
                            int(item.get("index", 1)),
                            float(item.get("score", 0.0)),
                            str(item.get("chunk_id")),
                        )
                        for item in citations
                    ],
                )

            await conn.execute(
                "UPDATE chat_sessions SET updated_at = NOW() WHERE id = $1", session_id
            )
    return message_id


async def _log_gap(
    pool: asyncpg.Pool,
    user: dict[str, Any],
    payload: ChatRequest,
    language: str,
    expanded: str | None,
) -> None:
    """
    Log or attach to an open knowledge gap, store its query_embedding for
    closed-loop auto-resolution, add the asking student as a watcher, and
    notify relevant Staff/Teachers/Admins.
    """
    normalized = normalize_query(payload.message)
    if not normalized:
        return

    query_vec: str | None = None
    try:
        vec = await aembed_query(expanded or payload.message)
        query_vec = to_halfvec(vec)
    except Exception as exc:  # noqa: BLE001 - best-effort embedding
        log.warning("could not embed knowledge gap query: %s", exc)

    primary_cat = str(payload.category_ids[0]) if payload.category_ids else None
    all_cats = [str(c) for c in payload.category_ids]
    dept_str = str(payload.department_id) if payload.department_id else None

    existing = await pool.fetchrow(
        """
        SELECT id, query_embedding IS NOT NULL AS has_vec
        FROM knowledge_gaps
        WHERE status = 'OPEN'
          AND normalized_query = $1
          AND created_at > NOW() - INTERVAL '7 days'
        ORDER BY created_at DESC
        LIMIT 1
        """,
        normalized,
    )

    if existing is not None:
        gap_id = existing["id"]
        if query_vec and not existing["has_vec"]:
            await pool.execute(
                "UPDATE knowledge_gaps SET query_embedding = $2::halfvec WHERE id = $1",
                gap_id,
                query_vec,
            )
        await pool.execute(
            """
            INSERT INTO knowledge_gap_watchers (gap_id, user_id)
            VALUES ($1, $2)
            ON CONFLICT (gap_id, user_id) DO NOTHING
            """,
            gap_id,
            user["id"],
        )
        return

    gap_id = await pool.fetchval(
        """
        INSERT INTO knowledge_gaps (
            user_id, category_id, category_ids, department_id, raw_query,
            normalized_query, translated_query_en, detected_language,
            query_embedding, status
        )
        VALUES ($1, $2, $3::uuid[], $4, $5, $6, $7, $8, $9::halfvec, 'OPEN')
        RETURNING id
        """,
        user["id"],
        primary_cat,
        all_cats,
        dept_str,
        payload.message.strip(),
        normalized,
        expanded,
        language,
        query_vec,
    )
    if gap_id is None:
        return

    await pool.execute(
        """
        INSERT INTO knowledge_gap_watchers (gap_id, user_id)
        VALUES ($1, $2)
        ON CONFLICT (gap_id, user_id) DO NOTHING
        """,
        gap_id,
        user["id"],
    )

    try:
        await route_gap_to_staff(
            pool,
            gap_id=gap_id,
            raw_query=payload.message.strip(),
            asker_id=user["id"],
            asker_name=str(user.get("full_name") or "A student"),
            department_id=payload.department_id,
            uploader_id=payload.uploader_id,
        )
    except Exception:  # noqa: BLE001 - never fail chat stream on notification error
        log.exception("failed to notify staff about gap %s", gap_id)


# ---------------------------------------------------------------------------
# Event pipeline
# ---------------------------------------------------------------------------

def _split(text: str, size: int = 48) -> list[str]:
    return [text[i : i + size] for i in range(0, len(text), size)] or [""]


async def _run(
    pool: asyncpg.Pool,
    user: dict[str, Any],
    payload: ChatRequest,
    session_id: UUID,
    language: str,
    selected_model: str,
    history: list[dict[str, str]],
    previous_chunk_ids: list[UUID],
    previous_doc_pages: list[tuple[UUID, int]],
    previous_docs: list[dict[str, Any]],
) -> AsyncIterator[tuple[str, dict[str, Any]]]:
    started = time.perf_counter()

    # --- Model- & Scope-Aware Cache (single-turn only) --------------------
    if not history:
        cached = await graph.cached_answer(
            payload.message,
            category_ids=payload.category_ids,
            department_id=payload.department_id,
            uploader_id=payload.uploader_id,
            document_kinds=list(payload.document_kinds),
            include_community=payload.include_community,
            language=language,
            model_id=selected_model,
        )
        if cached is not None:
            yield "meta", {
                "session_id": str(session_id),
                "language": language,
                "verdict": "cached",
                "top_score": 1.0,
                "model": selected_model,
                "citations": cached.citations,
                "cached": True,
            }
            for piece in _split(cached.answer):
                yield "token", {"text": piece}
                await asyncio.sleep(0)

            latency_ms = int((time.perf_counter() - started) * 1000)
            message_id = await _save_assistant(
                pool,
                session_id,
                content=cached.answer,
                language=language,
                verdict="cached",
                top_score=1.0,
                provider="tokenharbor" if llm.available() else None,
                model=selected_model if llm.available() else None,
                latency_ms=latency_ms,
                cached=True,
                citations=cached.citations,
            )
            yield "done", {
                "message_id": str(message_id),
                "session_id": str(session_id),
                "verdict": "cached",
                "provider": "tokenharbor" if llm.available() else None,
                "model": selected_model if llm.available() else None,
                "latency_ms": latency_ms,
                "cached": True,
                "language": language,
                "citations": cached.citations,
            }
            return

    # --- Retrieve, Rerank, Grade & Compose --------------------------------
    plan = await graph.prepare(
        payload.message,
        category_ids=payload.category_ids,
        department_id=payload.department_id,
        uploader_id=payload.uploader_id,
        document_kinds=list(payload.document_kinds),
        include_community=payload.include_community,
        preferred_lang=payload.lang,
        history=history,
        previous_chunk_ids=previous_chunk_ids,
        previous_doc_pages=previous_doc_pages,
        previous_docs=previous_docs,
    )

    emitted_citations = [] if plan.verdict == "no_evidence" else plan.citations
    plan.citations = emitted_citations

    yield "meta", {
        "session_id": str(session_id),
        "language": plan.language,
        "verdict": plan.verdict,
        "top_score": plan.top_score,
        "model": selected_model,
        "citations": emitted_citations,
        "cached": False,
    }

    provider: str | None = None
    model: str | None = None
    text = ""
    stream_error: str | None = None
    llm_signaled_no_evidence = False

    if plan.verdict == "conversational" and not plan.should_call_llm:
        text = plan.answer or "Hi! Ask me about fees, exams, notices, or campus services."
        for piece in _split(text):
            yield "token", {"text": piece}
    elif plan.verdict == "no_evidence":
        text = plan.refusal or graph.REFUSALS.get(plan.language, graph.REFUSALS["en"])
        for piece in _split(text):
            yield "token", {"text": piece}
        await _log_gap(pool, user, payload, plan.language, plan.expanded_query)
    elif plan.should_call_llm and llm.available():
        sentinel = graph.NO_EVIDENCE_SENTINEL
        prefix_buf = ""
        prefix_resolved = plan.verdict not in ("grounded", "weak")
        try:
            async for token, provider_name, model_name in llm.stream(
                plan.messages, model=selected_model, tier="smart"
            ):
                provider = provider_name
                model = model_name
                if not prefix_resolved:
                    prefix_buf += token
                    leading = prefix_buf.lstrip()
                    if leading.startswith(sentinel):
                        llm_signaled_no_evidence = True
                        prefix_resolved = True
                        remainder = leading[len(sentinel) :].lstrip()
                        if remainder:
                            text += remainder
                            yield "token", {"text": remainder}
                    elif (leading and not sentinel.startswith(leading)) or (
                        len(prefix_buf) >= len(sentinel) + 6
                    ):
                        prefix_resolved = True
                        text += prefix_buf
                        yield "token", {"text": prefix_buf}
                    continue
                text += token
                yield "token", {"text": token}
            if not prefix_resolved and prefix_buf:
                leading = prefix_buf.lstrip()
                if leading.startswith(sentinel):
                    llm_signaled_no_evidence = True
                    remainder = leading[len(sentinel) :].lstrip()
                    if remainder:
                        text += remainder
                        yield "token", {"text": remainder}
                else:
                    text += prefix_buf
                    yield "token", {"text": prefix_buf}
        except llm.LLMError as exc:
            stream_error = str(exc) if settings.is_local else "AI provider temporarily unavailable"
            log.warning("answer generation failed (model=%s): %s", selected_model, exc)
        except Exception as exc:  # noqa: BLE001 - never break the SSE stream
            stream_error = (
                f"{type(exc).__name__}: {exc}"
                if settings.is_local
                else "Unexpected stream interruption"
            )
            log.exception("answer stream crashed")

        if not text.strip():
            if llm_signaled_no_evidence:
                text = graph.REFUSALS.get(plan.language, graph.REFUSALS["en"])
            elif plan.verdict == "conversational":
                text = (
                    "আমি ভালো আছি! বিশ্ববিদ্যালয়ের নোটিশ, পড়াশোনা বা অন্য যেকোনো বিষয়ে কথা বলতে পারেন।"
                    if plan.language in ("bn", "banglish")
                    else "I'm doing great! Feel free to chat or ask about university notices, study topics, or anything else."
                )
            else:
                text = graph.extractive_answer(plan)
            for piece in _split(text):
                yield "token", {"text": piece}
            if stream_error:
                yield "error", {"message": stream_error}
        elif stream_error:
            yield "error", {"message": stream_error}
    else:
        if plan.verdict == "conversational":
            text = (
                "আমি ভালো আছি! বিশ্ববিদ্যালয়ের নোটিশ, ফি বা পরীক্ষার রুটিন নিয়ে জিজ্ঞাসা করতে পারেন।"
                if plan.language in ("bn", "banglish")
                else "I'm here! Ask me about university notices, fees, exams, or campus services."
            )
        else:
            text = graph.extractive_answer(plan)
        for piece in _split(text):
            yield "token", {"text": piece}

    latency_ms = int((time.perf_counter() - started) * 1000)
    verdict = plan.verdict
    if (
        plan.verdict in ("grounded", "weak")
        and not stream_error
        and text.strip()
        and (llm_signaled_no_evidence or graph.detect_llm_no_evidence(text))
    ):
        verdict = "no_evidence"
        plan.verdict = "no_evidence"
        plan.citations = []
        await _log_gap(pool, user, payload, plan.language, plan.expanded_query)
    elif provider is None and verdict not in ("no_evidence", "conversational"):
        verdict = "extractive"

    if text.strip():
        message_id = await _save_assistant(
            pool,
            session_id,
            content=text,
            language=plan.language,
            verdict=verdict,
            top_score=plan.top_score,
            provider=provider,
            model=model,
            latency_ms=latency_ms,
            cached=False,
            citations=plan.citations,
        )
        # Cache only clean, single-turn, non-errored grounded/weak answers
        if not history and not stream_error and plan.verdict in ("grounded", "weak"):
            try:
                await graph.remember(
                    payload.message,
                    text,
                    plan,
                    category_ids=payload.category_ids,
                    department_id=payload.department_id,
                    uploader_id=payload.uploader_id,
                    document_kinds=list(payload.document_kinds),
                    include_community=payload.include_community,
                    mode="extractive" if provider is None else "llm",
                    model_id=model or selected_model,
                )
            except Exception:  # noqa: BLE001 - cache is best-effort
                log.exception("could not cache answer")
    else:
        message_id = await _save_assistant(
            pool,
            session_id,
            content=graph.REFUSALS.get(plan.language, graph.REFUSALS["en"]),
            language=plan.language,
            verdict="no_evidence",
            top_score=plan.top_score,
            provider=None,
            model=None,
            latency_ms=latency_ms,
            cached=False,
            citations=[],
        )
        verdict = "no_evidence"

    yield "done", {
        "message_id": str(message_id),
        "session_id": str(session_id),
        "verdict": verdict,
        "provider": provider,
        "model": model,
        "latency_ms": latency_ms,
        "cached": False,
        "language": plan.language,
        "citations": plan.citations,
    }


async def _sse(
    pool: asyncpg.Pool,
    user: dict[str, Any],
    payload: ChatRequest,
    session_id: UUID,
    language: str,
    selected_model: str,
    history: list[dict[str, str]],
    previous_chunk_ids: list[UUID],
    previous_doc_pages: list[tuple[UUID, int]],
    previous_docs: list[dict[str, Any]],
    request: Request,
) -> AsyncIterator[str]:
    try:
        async for event, data in _run(
            pool,
            user,
            payload,
            session_id,
            language,
            selected_model,
            history,
            previous_chunk_ids,
            previous_doc_pages,
            previous_docs,
        ):
            if await request.is_disconnected():
                log.info("client disconnected mid-stream (session %s)", session_id)
                break
            yield f"event: {event}\ndata: {json.dumps(data, ensure_ascii=False)}\n\n"
    except asyncio.CancelledError:
        raise
    except Exception as exc:  # noqa: BLE001
        log.exception("chat stream failed")
        msg = f"{type(exc).__name__}: {exc}" if settings.is_local else "Internal stream error"
        yield f"event: error\ndata: {json.dumps({'message': msg}, ensure_ascii=False)}\n\n"


# ---------------------------------------------------------------------------
# Routes
# ---------------------------------------------------------------------------

@router.post(
    "/stream",
    dependencies=[Depends(rate_limit("chat_stream", max_requests=45, window_seconds=60))],
)
async def chat_stream(
    payload: ChatRequest,
    request: Request,
    user: dict[str, Any] = Depends(get_active_user),
    pool: asyncpg.Pool = Depends(get_pool),
) -> StreamingResponse:
    (
        session_id,
        language,
        selected_model,
        history,
        previous_chunk_ids,
        previous_doc_pages,
        previous_docs,
    ) = await _prepare_turn(pool, user, payload)
    return StreamingResponse(
        _sse(
            pool,
            user,
            payload,
            session_id,
            language,
            selected_model,
            history,
            previous_chunk_ids,
            previous_doc_pages,
            previous_docs,
            request,
        ),
        media_type="text/event-stream",
        headers=SSE_HEADERS,
    )


@router.post(
    "/query",
    response_model=ChatAnswerOut,
    dependencies=[Depends(rate_limit("chat_query", max_requests=45, window_seconds=60))],
)
async def chat_query(
    payload: ChatRequest,
    user: dict[str, Any] = Depends(get_active_user),
    pool: asyncpg.Pool = Depends(get_pool),
) -> ChatAnswerOut:
    """Non-streaming variant used by scripts and the evaluation harness."""
    (
        session_id,
        language,
        selected_model,
        history,
        previous_chunk_ids,
        previous_doc_pages,
        previous_docs,
    ) = await _prepare_turn(pool, user, payload)

    answer = ""
    meta: dict[str, Any] = {}
    done: dict[str, Any] = {}
    err_msg: str | None = None

    async for event, data in _run(
        pool,
        user,
        payload,
        session_id,
        language,
        selected_model,
        history,
        previous_chunk_ids,
        previous_doc_pages,
        previous_docs,
    ):
        if event == "token":
            answer += data.get("text", "")
        elif event == "meta":
            meta = data
        elif event == "done":
            done = data
        elif event == "error":
            err_msg = data.get("message")

    if not done:
        raise HTTPException(
            status_code=502,
            detail=err_msg or "Chat pipeline did not produce a completed answer",
        )

    return ChatAnswerOut(
        message_id=done["message_id"],
        session_id=session_id,
        answer=answer,
        citations=done.get("citations", meta.get("citations", [])),
        language=done.get("language", language),
        verdict=done.get("verdict", meta.get("verdict", "grounded")),
        provider=done.get("provider"),
        model=done.get("model"),
        latency_ms=done.get("latency_ms", 0),
        cached=done.get("cached", meta.get("cached", False)),
    )


@router.get("/sessions", response_model=list[ChatSessionOut])
async def list_sessions(
    user: dict[str, Any] = Depends(get_active_user),
    pool: asyncpg.Pool = Depends(get_pool),
    limit: int = 50,
) -> list[ChatSessionOut]:
    rows = await pool.fetch(
        """
        SELECT s.id, s.title, s.selected_category_ids, s.scoped_department_id,
               s.scoped_uploader_id, s.selected_document_kinds, s.include_community,
               s.selected_model, s.lang, s.created_at, s.updated_at,
               (SELECT COUNT(*) FROM chat_messages m WHERE m.session_id = s.id)::int
                   AS message_count
        FROM chat_sessions s
        WHERE s.user_id = $1
        ORDER BY s.updated_at DESC
        LIMIT $2
        """,
        user["id"],
        max(1, min(limit, 200)),
    )
    return [
        ChatSessionOut(
            **{
                **dict(row),
                "selected_category_ids": [
                    UUID(str(c)) for c in row["selected_category_ids"]
                ],
                "selected_document_kinds": [
                    str(k) for k in (row["selected_document_kinds"] or [])
                ],
            }
        )
        for row in rows
    ]


@router.get("/sessions/{session_id}", response_model=ChatSessionDetail)
async def session_detail(
    session_id: UUID,
    user: dict[str, Any] = Depends(get_active_user),
    pool: asyncpg.Pool = Depends(get_pool),
) -> ChatSessionDetail:
    session = await pool.fetchrow(
        """
        SELECT s.id, s.title, s.selected_category_ids, s.scoped_department_id,
               s.scoped_uploader_id, s.selected_document_kinds, s.include_community,
               s.selected_model, s.lang, s.created_at, s.updated_at,
               (SELECT COUNT(*) FROM chat_messages m WHERE m.session_id = s.id)::int
                   AS message_count
        FROM chat_sessions s
        WHERE s.id = $1 AND s.user_id = $2
        """,
        session_id,
        user["id"],
    )
    if session is None:
        raise HTTPException(status_code=404, detail="Chat session not found")

    messages = await pool.fetch(
        """
        SELECT id, sender, content, detected_language, verdict, provider,
               model_used, top_score, cached, latency_ms, created_at
        FROM chat_messages
        WHERE session_id = $1
        ORDER BY created_at, id
        """,
        session_id,
    )
    citations = await pool.fetch(
        """
        SELECT c.message_id, c.citation_index, c.chunk_id, c.document_id,
               c.page_number, c.similarity_score,
               d.title_en, d.title_bn, d.file_url, d.file_type,
               d.effective_from, d.document_kind, d.trust_level, d.uploader_role,
               dc.section_title, dc.content_markdown
        FROM message_citations c
        JOIN documents d ON d.id = c.document_id
        JOIN document_chunks dc ON dc.id = c.chunk_id
        JOIN chat_messages m ON m.id = c.message_id
        WHERE m.session_id = $1
        ORDER BY c.citation_index
        """,
        session_id,
    )

    grouped: dict[UUID, list[CitationOut]] = {}
    for row in citations:
        raw_md = row["content_markdown"]
        if raw_md.startswith("[") and "\n" in raw_md:
            first, rest = raw_md.split("\n", 1)
            if first.endswith("]"):
                raw_md = rest
        grouped.setdefault(row["message_id"], []).append(
            CitationOut(
                index=row["citation_index"],
                chunk_id=row["chunk_id"],
                document_id=row["document_id"],
                title_en=row["title_en"],
                title_bn=row["title_bn"],
                page_number=row["page_number"],
                section_title=row["section_title"],
                snippet=" ".join(raw_md.split())[:260],
                file_url=row["file_url"],
                file_type=str(row["file_type"]),
                score=float(row["similarity_score"]),
                effective_from=(
                    row["effective_from"].isoformat() if row["effective_from"] else None
                ),
                document_kind=(
                    str(row["document_kind"]) if row["document_kind"] else None
                ),
                trust_level=str(row["trust_level"]) if row["trust_level"] else None,
                uploader_role=(
                    str(row["uploader_role"]) if row["uploader_role"] else None
                ),
            )
        )

    return ChatSessionDetail(
        **{
            **dict(session),
            "selected_category_ids": [
                UUID(str(c)) for c in session["selected_category_ids"]
            ],
            "selected_document_kinds": [
                str(k) for k in (session["selected_document_kinds"] or [])
            ],
        },
        messages=[
            ChatMessageOut(**dict(row), citations=grouped.get(row["id"], []))
            for row in messages
        ],
    )


@router.delete("/sessions/{session_id}", response_model=MessageOut)
async def delete_session(
    session_id: UUID,
    user: dict[str, Any] = Depends(get_active_user),
    pool: asyncpg.Pool = Depends(get_pool),
) -> MessageOut:
    result = await pool.execute(
        "DELETE FROM chat_sessions WHERE id = $1 AND user_id = $2",
        session_id,
        user["id"],
    )
    if result == "DELETE 0":
        raise HTTPException(status_code=404, detail="Chat session not found")
    return MessageOut(message="Chat session deleted")
