"""
Unified Notification & Closed-Loop Knowledge Gap Automation Service.

Handles:
  * Persistent notification insertion + instant SSE push via ``app.realtime.hub``
  * Routing unanswered student queries (Knowledge Gaps) to relevant Staff/Teachers/Admins
  * Auto-resolving OPEN Knowledge Gaps (explicit ``fulfills_gap_id`` OR semantic
    pgvector + LLM YES/NO verification) when a document becomes ACTIVE + APPROVED,
    notifying **ONLY** the exact watching student(s)
  * Follower alerts when a followed Teacher/Staff member uploads new material
  * Study-note moderation notifications (submitted -> staff/teachers; reviewed -> student)
"""

from __future__ import annotations

import logging
import re
from collections.abc import Iterable
from typing import Any
from urllib.parse import quote_plus
from uuid import UUID

import asyncpg

from app.rag import llm
from app.realtime import hub

log = logging.getLogger(__name__)

_COURSE_OR_ACADEMIC_RE = re.compile(
    r"(?:\b[A-Za-z]{2,5}[\s-]?\d{3,4}\b|\b(?:syllabus|lecture|slide|notes?|lab|assignment|"
    r"midterm|final|exam|thesis|project|curriculum|course|class|classes|routine|fail|failed|"
    r"retake|grade|cgpa|teacher|professor)\b)",
    re.IGNORECASE,
)


def _serialize_notification(row: asyncpg.Record) -> dict[str, Any]:
    return {
        "id": str(row["id"]),
        "user_id": str(row["user_id"]),
        "kind": str(row["kind"]),
        "title": str(row["title"]),
        "body": str(row["body"]),
        "link_url": row["link_url"],
        "entity_type": row["entity_type"],
        "entity_id": str(row["entity_id"]) if row["entity_id"] else None,
        "is_read": bool(row["is_read"]),
        "created_at": row["created_at"].isoformat() if row["created_at"] else None,
    }


async def notify_users(
    pool: asyncpg.Pool,
    user_ids: Iterable[UUID | str],
    *,
    kind: str,
    title: str,
    body: str,
    link_url: str | None = None,
    entity_type: str | None = None,
    entity_id: UUID | None = None,
) -> list[dict[str, Any]]:
    """Insert notification rows for each unique user and push live SSE events."""
    unique_ids: list[UUID] = []
    seen: set[str] = set()
    for raw_id in user_ids:
        uid = raw_id if isinstance(raw_id, UUID) else UUID(str(raw_id))
        key = str(uid)
        if key not in seen:
            seen.add(key)
            unique_ids.append(uid)

    if not unique_ids:
        return []

    rows = await pool.fetch(
        """
        INSERT INTO notifications (
            user_id, kind, title, body, link_url, entity_type, entity_id
        )
        SELECT uid, $2, $3, $4, $5, $6, $7
        FROM unnest($1::uuid[]) AS uid
        RETURNING id, user_id, kind, title, body, link_url, entity_type, entity_id,
                  is_read, created_at
        """,
        unique_ids,
        kind,
        title[:200],
        body[:1000],
        link_url[:400] if link_url else None,
        entity_type[:40] if entity_type else None,
        entity_id,
    )

    emitted: list[dict[str, Any]] = []
    for row in rows:
        payload = _serialize_notification(row)
        emitted.append(payload)
        hub.publish(row["user_id"], "notification", payload)
    return emitted


async def route_gap_to_staff(
    pool: asyncpg.Pool,
    *,
    gap_id: UUID,
    raw_query: str,
    asker_id: UUID,
    asker_name: str,
    department_id: UUID | None = None,
    uploader_id: UUID | None = None,
) -> int:
    """Notify the most relevant Staff/Teacher/Admin members about a newly opened gap."""
    recipients: set[UUID] = set()

    if uploader_id is not None:
        # Student specifically scoped AI chat to one Teacher/Staff member
        recipients.add(uploader_id)

    if department_id is not None:
        dept_rows = await pool.fetch(
            """
            SELECT id FROM profiles
            WHERE status = 'ACTIVE'
              AND role IN ('STAFF', 'TEACHER')
              AND department_id = $1
            """,
            department_id,
        )
        recipients.update(r["id"] for r in dept_rows)

    is_academic_query = bool(_COURSE_OR_ACADEMIC_RE.search(raw_query))
    if not recipients:
        if is_academic_query:
            rows = await pool.fetch(
                """
                SELECT id FROM profiles
                WHERE status = 'ACTIVE' AND role IN ('ADMIN', 'STAFF', 'TEACHER')
                """
            )
        else:
            rows = await pool.fetch(
                """
                SELECT id FROM profiles
                WHERE status = 'ACTIVE' AND role IN ('ADMIN', 'STAFF')
                """
            )
        recipients.update(r["id"] for r in rows)
    else:
        # Always include active ADMINs and STAFF so central university offices
        # never miss a student's missing-info request even when scoped to a department
        admin_staff_rows = await pool.fetch(
            "SELECT id FROM profiles WHERE status = 'ACTIVE' AND role IN ('ADMIN', 'STAFF')"
        )
        recipients.update(r["id"] for r in admin_staff_rows)

    recipients.discard(asker_id)
    if not recipients:
        return 0

    snippet = " ".join(raw_query.split())[:160]
    created = await notify_users(
        pool,
        recipients,
        kind="GAP_REPORTED",
        title="Missing info requested by student",
        body=f'{asker_name} asked: "{snippet}". Upload the relevant document to auto-notify them.',
        link_url=f"/dashboard?fulfill_gap={gap_id}",
        entity_type="knowledge_gap",
        entity_id=gap_id,
    )
    return len(created)


async def _verify_gap_answered_by_llm(
    question: str,
    doc_title: str,
    excerpts: list[str],
    *,
    best_similarity: float,
) -> bool:
    """Fast YES/NO verification that a newly uploaded document answers an open gap."""
    if not excerpts:
        return False

    if not llm.available():
        return best_similarity >= 0.64

    joined = "\n---\n".join(ex[:750] for ex in excerpts[:2])
    try:
        res = await llm.complete(
            [
                {
                    "role": "system",
                    "content": (
                        "You check whether a newly uploaded university document directly "
                        "answers or provides the missing information for a student's question. "
                        "Reply ONLY with YES or NO."
                    ),
                },
                {
                    "role": "user",
                    "content": (
                        f"Student question: {question}\n\n"
                        f"New document title: {doc_title}\n"
                        f"Document excerpts:\n{joined}\n\n"
                        "Does this document answer the student's question? (YES or NO)"
                    ),
                },
            ],
            tier="fast",
            temperature=0.0,
            max_tokens=8,
            timeout=10.0,
        )
        verdict = res.text.strip().upper()
        return verdict.startswith("YES")
    except Exception as exc:  # noqa: BLE001 - fall back to conservative vector threshold
        log.warning("gap LLM verification failed (sim=%.3f): %s", best_similarity, exc)
        return best_similarity >= 0.68


async def resolve_gap_and_notify_watchers(
    pool: asyncpg.Pool,
    *,
    gap_id: UUID,
    document_id: UUID,
    doc_title: str,
    uploader_id: UUID | None = None,
) -> int:
    """
    Atomically mark an OPEN gap RESOLVED_BY_UPLOAD and notify ONLY its exact
    watchers in ``knowledge_gap_watchers``.
    """
    gap_row = await pool.fetchrow(
        """
        UPDATE knowledge_gaps
        SET status = 'RESOLVED_BY_UPLOAD',
            resolved_by_doc_id = $2,
            resolved_at = NOW()
        WHERE id = $1 AND status = 'OPEN'
        RETURNING id, raw_query, user_id
        """,
        gap_id,
        document_id,
    )
    if gap_row is None:
        return 0

    watcher_rows = await pool.fetch(
        "SELECT user_id FROM knowledge_gap_watchers WHERE gap_id = $1",
        gap_id,
    )
    watcher_ids: set[UUID] = {r["user_id"] for r in watcher_rows}
    if gap_row["user_id"] is not None:
        watcher_ids.add(gap_row["user_id"])
    if uploader_id is not None:
        watcher_ids.discard(uploader_id)

    if not watcher_ids:
        return 0

    raw_q = str(gap_row["raw_query"] or "").strip()
    short_q = " ".join(raw_q.split())[:120]
    link = f"/chat?ask={quote_plus(raw_q[:300])}" if raw_q else "/chat"
    emitted = await notify_users(
        pool,
        watcher_ids,
        kind="GAP_RESOLVED",
        title="Your requested info is now available!",
        body=f'"{doc_title}" was just uploaded and answers your question: "{short_q}"',
        link_url=link,
        entity_type="document",
        entity_id=document_id,
    )
    log.info(
        "gap %s resolved by doc %s -> notified %d watcher(s)",
        gap_id,
        document_id,
        len(emitted),
    )
    return len(emitted)


async def auto_resolve_gaps_for_document(
    pool: asyncpg.Pool,
    document_id: UUID,
) -> int:
    """
    Called when a document becomes ACTIVE + APPROVED.
      1. Resolves explicit ``documents.fulfills_gap_id`` if set.
      2. Vector-matches newly indexed chunks against remaining OPEN gaps and
         verifies with the fast LLM before notifying ONLY exact watchers.
    """
    doc = await pool.fetchrow(
        """
        SELECT id, title_en, status, review_status, uploaded_by, fulfills_gap_id
        FROM documents
        WHERE id = $1
        """,
        document_id,
    )
    if doc is None:
        return 0
    if str(doc["status"]) != "ACTIVE" or str(doc["review_status"]) != "APPROVED":
        return 0

    total_notified = 0

    # 1. Explicit gap fulfillment link
    if doc["fulfills_gap_id"] is not None:
        total_notified += await resolve_gap_and_notify_watchers(
            pool,
            gap_id=doc["fulfills_gap_id"],
            document_id=document_id,
            doc_title=doc["title_en"],
            uploader_id=doc["uploaded_by"],
        )

    # 2. Automatic semantic matching against remaining OPEN gaps
    candidates = await pool.fetch(
        """
        SELECT g.id AS gap_id,
               g.raw_query,
               g.translated_query_en,
               MAX(1.0 - (dc.embedding <=> g.query_embedding)) AS best_sim
        FROM knowledge_gaps g
        JOIN document_chunks dc ON dc.document_id = $1
        WHERE g.status = 'OPEN'
          AND g.query_embedding IS NOT NULL
        GROUP BY g.id, g.raw_query, g.translated_query_en
        HAVING MAX(1.0 - (dc.embedding <=> g.query_embedding)) >= 0.48
        ORDER BY best_sim DESC
        LIMIT 12
        """,
        document_id,
    )

    for cand in candidates:
        sim = float(cand["best_sim"] or 0.0)
        excerpts = await pool.fetch(
            """
            SELECT dc.content_markdown
            FROM document_chunks dc
            JOIN knowledge_gaps g ON g.id = $2
            WHERE dc.document_id = $1
              AND g.query_embedding IS NOT NULL
            ORDER BY dc.embedding <=> g.query_embedding ASC
            LIMIT 2
            """,
            document_id,
            cand["gap_id"],
        )
        question_for_check = str(cand["raw_query"])
        if cand["translated_query_en"]:
            question_for_check = f"{question_for_check} ({cand['translated_query_en']})"

        is_match = await _verify_gap_answered_by_llm(
            question_for_check,
            str(doc["title_en"]),
            [str(r["content_markdown"]) for r in excerpts],
            best_similarity=sim,
        )
        if is_match:
            total_notified += await resolve_gap_and_notify_watchers(
                pool,
                gap_id=cand["gap_id"],
                document_id=document_id,
                doc_title=str(doc["title_en"]),
                uploader_id=doc["uploaded_by"],
            )

    return total_notified


async def notify_followers_of_upload(
    pool: asyncpg.Pool,
    document_id: UUID,
) -> int:
    """Notify followers when a Teacher, Staff, or Admin publishes an approved document."""
    doc = await pool.fetchrow(
        """
        SELECT d.id, d.title_en, d.document_kind, d.course_code, d.status,
               d.review_status, d.uploaded_by, d.uploader_role,
               p.full_name AS uploader_name
        FROM documents d
        JOIN profiles p ON p.id = d.uploaded_by
        WHERE d.id = $1
        """,
        document_id,
    )
    if doc is None:
        return 0
    if str(doc["status"]) != "ACTIVE" or str(doc["review_status"]) != "APPROVED":
        return 0
    if str(doc["uploader_role"]) not in ("ADMIN", "TEACHER", "STAFF"):
        return 0

    rows = await pool.fetch(
        "SELECT follower_id FROM profile_follows WHERE target_user_id = $1",
        doc["uploaded_by"],
    )
    follower_ids = [r["follower_id"] for r in rows if r["follower_id"] != doc["uploaded_by"]]
    if not follower_ids:
        return 0

    kind_label = str(doc["document_kind"] or "Document").replace("_", " ").title()
    course = f" ({doc['course_code']})" if doc["course_code"] else ""
    emitted = await notify_users(
        pool,
        follower_ids,
        kind="FOLLOWED_UPLOAD",
        title=f"New upload from {doc['uploader_name']}",
        body=f"{doc['uploader_name']} uploaded {kind_label}{course}: {doc['title_en']}",
        link_url=f"/profiles/{doc['uploaded_by']}",
        entity_type="document",
        entity_id=document_id,
    )
    return len(emitted)


async def notify_study_note_submitted(
    pool: asyncpg.Pool,
    *,
    document_id: UUID,
    title_en: str,
    course_code: str | None,
    uploader_id: UUID,
    uploader_name: str,
    department_id: UUID | None,
) -> int:
    """Notify moderators when a student uploads a study note awaiting review."""
    if department_id is not None:
        rows = await pool.fetch(
            """
            SELECT id FROM profiles
            WHERE status = 'ACTIVE'
              AND (role = 'ADMIN' OR (role IN ('TEACHER', 'STAFF') AND department_id = $1))
            """,
            department_id,
        )
    else:
        rows = await pool.fetch(
            "SELECT id FROM profiles WHERE status = 'ACTIVE' AND role IN ('ADMIN', 'TEACHER', 'STAFF')"
        )
    targets = [r["id"] for r in rows if r["id"] != uploader_id]
    if not targets:
        return 0

    subj = f" [{course_code}]" if course_code else ""
    emitted = await notify_users(
        pool,
        targets,
        kind="NOTE_REVIEW_PENDING",
        title="New student study note awaiting review",
        body=f'{uploader_name} submitted{subj} "{title_en}" for Study Hub approval.',
        link_url="/dashboard?tab=reviews",
        entity_type="document",
        entity_id=document_id,
    )
    return len(emitted)


async def notify_study_note_reviewed(
    pool: asyncpg.Pool,
    *,
    document_id: UUID,
    title_en: str,
    uploader_id: UUID,
    decision: str,
    reviewer_name: str,
    review_note: str | None = None,
) -> int:
    """Notify the student who submitted a study note once moderated."""
    approved = decision == "APPROVED"
    title = (
        "Your study note was approved!"
        if approved
        else "Update on your submitted study note"
    )
    extra = f" Note: {review_note}" if review_note else ""
    body = (
        f'{reviewer_name} approved "{title_en}". It is now live in Study Hub search.{extra}'
        if approved
        else f'{reviewer_name} declined "{title_en}".{extra}'
    )
    emitted = await notify_users(
        pool,
        [uploader_id],
        kind="NOTE_REVIEWED",
        title=title,
        body=body,
        link_url="/dashboard",
        entity_type="document",
        entity_id=document_id,
    )
    return len(emitted)
