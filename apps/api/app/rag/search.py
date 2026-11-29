"""
Hybrid retrieval via PostgreSQL ``hybrid_category_rag_search`` (v2).

Dense (HNSW halfvec cosine) + lexical (dual-numeral FTS + escaped ILIKE)
fused with RRF inside SQL, returning ``effective_from``, ``document_kind``,
``trust_level``, and ``uploader_role`` for authority- and date-aware synthesis.
"""

from __future__ import annotations

import logging
import re
import time
from dataclasses import dataclass, field
from typing import Any
from uuid import UUID

import asyncpg

from app.db import get_pool
from app.embedding import aembed_queries, aembed_query, to_halfvec
from app.ingestion.normalize import canonicalize_bengali

log = logging.getLogger(__name__)

RRF_K = 60


@dataclass
class Hit:
    chunk_id: UUID
    document_id: UUID
    title_en: str
    title_bn: str | None
    file_url: str
    file_type: str
    page_number: int
    section_title: str | None
    content: str
    score: float
    ranks: dict[str, int] = field(default_factory=dict)
    dense_score: float = 0.0
    reranked: bool = False
    effective_from: str | None = None
    document_kind: str | None = None
    trust_level: str | None = None
    uploader_role: str | None = None
    uploader_name: str | None = None

    def citation(self, index: int) -> dict:
        return {
            "index": index,
            "chunk_id": str(self.chunk_id),
            "document_id": str(self.document_id),
            "title_en": self.title_en,
            "title_bn": self.title_bn,
            "page_number": self.page_number,
            "section_title": self.section_title,
            "snippet": _snippet(self.content),
            "file_url": self.file_url,
            "file_type": self.file_type,
            "score": round(self.score, 6),
            "effective_from": self.effective_from,
            "document_kind": self.document_kind,
            "trust_level": self.trust_level,
            "uploader_role": self.uploader_role,
        }


def _snippet(text: str, limit: int = 260) -> str:
    # Strip leading contextual header line `[...]` if present so user snippets stay clean
    body = text
    if body.startswith("[") and "\n" in body:
        first, rest = body.split("\n", 1)
        if first.endswith("]"):
            body = rest
    clean = " ".join(body.split())
    if len(clean) <= limit:
        return clean
    return clean[:limit].rsplit(" ", 1)[0] + "…"


async def search_once(
    query: str,
    *,
    category_ids: list[UUID] | None = None,
    department_id: UUID | None = None,
    document_kinds: list[str] | None = None,
    include_community: bool = True,
    uploader_id: UUID | None = None,
    limit: int = 50,
    pool: asyncpg.Pool | None = None,
    precomputed_vector: list[float] | None = None,
) -> list[Hit]:
    """One RPC call for one query string."""
    query = canonicalize_bengali(query).strip()
    if not query:
        return []

    pool = pool or get_pool()
    started = time.perf_counter()
    vector = precomputed_vector if precomputed_vector is not None else await aembed_query(query)
    embedded = time.perf_counter()

    rows = await pool.fetch(
        """
        SELECT h.chunk_id, h.document_id, h.title_en, h.title_bn, h.file_url, h.file_type,
               h.page_number, h.section_title, h.content_markdown, h.rrf_score, h.dense_score,
               h.effective_from, h.document_kind, h.trust_level, h.uploader_role,
               up.full_name AS uploader_name
        FROM hybrid_category_rag_search(
            $1::halfvec,
            $2,
            $3::uuid[],
            $4,
            $5,
            $6,
            $7::document_kind[],
            $8,
            $9
        ) h
        LEFT JOIN documents d ON d.id = h.document_id
        LEFT JOIN profiles up ON up.id = d.uploaded_by
        """,
        to_halfvec(vector),
        query,
        [str(c) for c in (category_ids or [])],
        str(department_id) if department_id else None,
        limit,
        RRF_K,
        list(document_kinds) if document_kinds else None,
        include_community,
        str(uploader_id) if uploader_id else None,
    )
    finished = time.perf_counter()
    log.info(
        "search_once: embed=%.2fs db=%.2fs hits=%d",
        embedded - started,
        finished - embedded,
        len(rows),
    )

    return [
        Hit(
            chunk_id=row["chunk_id"],
            document_id=row["document_id"],
            title_en=row["title_en"],
            title_bn=row["title_bn"],
            file_url=row["file_url"],
            file_type=str(row["file_type"]),
            page_number=row["page_number"],
            section_title=row["section_title"],
            content=row["content_markdown"],
            score=float(row["rrf_score"]),
            dense_score=float(row["dense_score"]),
            effective_from=(
                row["effective_from"].isoformat() if row["effective_from"] else None
            ),
            document_kind=str(row["document_kind"]) if row["document_kind"] else None,
            trust_level=str(row["trust_level"]) if row["trust_level"] else None,
            uploader_role=str(row["uploader_role"]) if row["uploader_role"] else None,
            uploader_name=str(row["uploader_name"]) if row.get("uploader_name") else None,
        )
        for row in rows
    ]


async def hybrid_search(
    queries: list[str],
    *,
    category_ids: list[UUID] | None = None,
    department_id: UUID | None = None,
    document_kinds: list[str] | None = None,
    include_community: bool = True,
    uploader_id: UUID | None = None,
    limit: int = 50,
    per_query_limit: int = 50,
    pool: asyncpg.Pool | None = None,
) -> list[Hit]:
    """Run every query variant and fuse the result lists by RRF."""
    variants = [q.strip() for q in dict.fromkeys(queries) if q and q.strip()]
    if not variants:
        return []

    pool = pool or get_pool()
    canonical_variants = [canonicalize_bengali(v).strip() for v in variants if v.strip()]
    if not canonical_variants:
        return []

    # Embed all variants in a single batched ONNX call instead of N sequential passes.
    vectors = await aembed_queries(canonical_variants)
    result_lists = [
        await search_once(
            variant,
            category_ids=category_ids,
            department_id=department_id,
            document_kinds=document_kinds,
            include_community=include_community,
            uploader_id=uploader_id,
            limit=per_query_limit,
            pool=pool,
            precomputed_vector=vec,
        )
        for variant, vec in zip(canonical_variants, vectors)
    ]

    fused: dict[UUID, Hit] = {}
    scores: dict[UUID, float] = {}

    for idx, hits in enumerate(result_lists):
        label = f"v{idx}"
        for rank, hit in enumerate(hits, start=1):
            if hit.chunk_id in fused:
                existing = fused[hit.chunk_id]
                existing.ranks[label] = rank
                existing.dense_score = max(existing.dense_score, hit.dense_score)
            else:
                hit.ranks = {label: rank}
                fused[hit.chunk_id] = hit
            scores[hit.chunk_id] = scores.get(hit.chunk_id, 0.0) + 1.0 / (RRF_K + rank)

    for chunk_id, hit in fused.items():
        hit.score = scores[chunk_id]

    ranked = sorted(fused.values(), key=lambda h: h.score, reverse=True)

    # Diversify: at most 2 chunks from the same document page
    per_page: dict[tuple[UUID, int], int] = {}
    out: list[Hit] = []
    for hit in ranked:
        key = (hit.document_id, hit.page_number)
        if per_page.get(key, 0) >= 2:
            continue
        per_page[key] = per_page.get(key, 0) + 1
        out.append(hit)
        if len(out) >= limit:
            break

    return out


def _row_to_hit(row: asyncpg.Record, *, score: float = 1.0, dense_score: float = 1.0) -> Hit:
    return Hit(
        chunk_id=row["chunk_id"],
        document_id=row["document_id"],
        title_en=row["title_en"],
        title_bn=row["title_bn"],
        file_url=row["file_url"],
        file_type=str(row["file_type"]),
        page_number=row["page_number"],
        section_title=row["section_title"],
        content=row["content_markdown"],
        score=score,
        dense_score=dense_score,
        effective_from=(
            row["effective_from"].isoformat() if row["effective_from"] else None
        ),
        document_kind=str(row["document_kind"]) if row["document_kind"] else None,
        trust_level=str(row["trust_level"]) if row["trust_level"] else None,
        uploader_role=str(row["uploader_role"]) if row["uploader_role"] else None,
        uploader_name=str(row["uploader_name"]) if row.get("uploader_name") else None,
    )


_HONORIFIC_STOP = frozenset({
    "dr", "prof", "professor", "mr", "mrs", "ms", "miss", "md", "engr", "eng",
    "sir", "mam", "maam", "madam", "teacher", "staff", "admin", "system",
    "administrator", "dept", "department", "lecturer", "assistant", "associate",
})

_UPLOADER_QUERY_INTENT_RE = re.compile(
    r"(?:\b(?:upload|uploads|uploaded|file|files|doc|docs|document|documents|"
    r"note|notes|slide|slides|pdf|notice|notices|circular|summary|summarry|summari[sz]e|"
    r"overview|material|materials|routine|syllabus|lecture|assignment|lab|paper|"
    r"by|from|kora|korse|koreche|korche|dise|diyeche|diyesen)\b|"
    r"আপলোড|ডকুমেন্ট|ফাইল|নোট|স্লাইড|নোটিশ|সারাংশ)",
    re.IGNORECASE,
)

_EXPLICIT_PERSON_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(
        r"\b((?:dr|prof|professor|mr|mrs|ms|md|engr)\.?\s+[A-Za-z]{3,24}(?:\s+[A-Za-z]{3,24})?)",
        re.IGNORECASE,
    ),
    re.compile(
        r"\b([A-Za-z]{3,24})\s+(?:sir|mam|ma'?am|madam)\b",
        re.IGNORECASE,
    ),
)

_NON_PERSON_AFTER_TITLE = frozenset({
    "upload", "uploads", "uploaded", "summary", "summarry", "summarize",
    "document", "documents", "file", "files", "note", "notes", "notice",
    "notices", "mam", "madam", "sir", "ar", "er", "ki", "kora", "korse",
    "about", "from", "with", "the", "and", "for", "amake", "deo", "dao",
})


def _clean_extracted_person_phrase(raw: str) -> str | None:
    words = raw.strip().split()
    kept: list[str] = []
    for idx, w in enumerate(words):
        lw = w.strip(".,;:?!'\"").lower()
        if idx > 0 and lw in _NON_PERSON_AFTER_TITLE:
            break
        kept.append(w.strip(",;:?!'\""))
    # Must contain at least one non-honorific name word of >= 3 chars
    name_words = [
        w for w in kept
        if w.rstrip(".").lower() not in _HONORIFIC_STOP and len(w.rstrip(".")) >= 3
    ]
    if not name_words:
        return None
    return " ".join(kept)


def match_uploader_in_profiles(
    query: str,
    profiles: list[dict[str, Any]],
) -> tuple[UUID | None, str | None, str | None]:
    """
    Pure matcher returning ``(matched_id, matched_full_name, unmatched_mentioned_name)``.

    Only runs when the query expresses document/upload/summary intent so normal
    policy questions never misfire.
    """
    q = (query or "").strip()
    if not q or not _UPLOADER_QUERY_INTENT_RE.search(q):
        return None, None, None

    q_tokens = {
        t.lower()
        for t in re.findall(r"[A-Za-z\u0980-\u09FF]{3,}", q)
        if t.lower() not in _HONORIFIC_STOP and t.lower() not in _NON_PERSON_AFTER_TITLE
    }

    scored: list[tuple[int, UUID, str]] = []
    if q_tokens:
        for prof in profiles:
            full_name = str(prof.get("full_name") or "").strip()
            if not full_name:
                continue
            name_tokens = [
                t.lower()
                for t in re.findall(r"[A-Za-z\u0980-\u09FF]{3,}", full_name)
                if t.lower() not in _HONORIFIC_STOP
            ]
            if not name_tokens:
                continue
            hits = sum(1 for nt in name_tokens if nt in q_tokens)
            if hits > 0:
                scored.append((hits, prof["id"], full_name))

    if scored:
        scored.sort(key=lambda item: item[0], reverse=True)
        best_hits, best_id, best_name = scored[0]
        second_hits = scored[1][0] if len(scored) > 1 else 0
        if best_hits > second_hits:
            return best_id, best_name, None

    # No active profile matched — check if the user explicitly named someone (e.g. "Mr. Rahim")
    for pat in _EXPLICIT_PERSON_PATTERNS:
        m = pat.search(q)
        if not m:
            continue
        cleaned = _clean_extracted_person_phrase(m.group(1))
        if cleaned:
            return None, None, cleaned

    return None, None, None


async def resolve_mentioned_uploader(
    query: str,
    *,
    pool: asyncpg.Pool | None = None,
) -> tuple[UUID | None, str | None, str | None]:
    """
    Fast (<2ms) lookup of an uploader mentioned by name in an unscoped query
    (e.g. 'Dr. Farhana upload summary' or 'Mr. Rahim upload summarry').
    """
    q = (query or "").strip()
    if not q or not _UPLOADER_QUERY_INTENT_RE.search(q):
        return None, None, None
    pool = pool or get_pool()
    rows = await pool.fetch(
        """
        SELECT id, full_name, role
        FROM profiles
        WHERE status = 'ACTIVE'
          AND role IN ('ADMIN', 'TEACHER', 'STAFF')
        """
    )
    return match_uploader_in_profiles(q, [dict(r) for r in rows])


async def fetch_recent_hits(
    *,
    category_ids: list[UUID] | None = None,
    department_id: UUID | None = None,
    document_kinds: list[str] | None = None,
    include_community: bool = True,
    uploader_id: UUID | None = None,
    limit: int = 6,
    pool: asyncpg.Pool | None = None,
) -> list[Hit]:
    """Fetch opening chunks of the most recently uploaded / effective documents (0ms embed)."""
    pool = pool or get_pool()
    rows = await pool.fetch(
        """
        WITH expanded_cats AS (
            SELECT id FROM categories
            WHERE cardinality($1::uuid[]) > 0
              AND (id = ANY($1::uuid[]) OR parent_id = ANY($1::uuid[]))
        ),
        recent_docs AS (
            SELECT d.id, d.title_en, d.title_bn, d.file_url, d.file_type,
                   d.effective_from, d.document_kind, d.trust_level, d.uploader_role,
                   up.full_name AS uploader_name,
                   d.created_at
            FROM documents d
            JOIN categories cat ON cat.id = d.category_id AND cat.is_active
            LEFT JOIN profiles up ON up.id = d.uploaded_by
            WHERE d.status = 'ACTIVE'
              AND d.review_status = 'APPROVED'
              AND (d.expires_at IS NULL OR d.expires_at >= CURRENT_DATE)
              AND (cardinality($1::uuid[]) = 0 OR d.category_id IN (SELECT id FROM expanded_cats))
              AND ($2::uuid IS NULL OR d.department_id IS NULL OR d.department_id = $2::uuid)
              AND ($3::document_kind[] IS NULL OR cardinality($3::document_kind[]) = 0
                   OR d.document_kind = ANY($3::document_kind[]))
              AND ($4::boolean = TRUE OR d.trust_level = 'OFFICIAL')
              AND ($6::uuid IS NULL OR d.uploaded_by = $6::uuid)
            ORDER BY d.created_at DESC, COALESCE(d.effective_from, d.created_at::date) DESC
            LIMIT $5
        )
        SELECT DISTINCT ON (rd.id)
               dc.id AS chunk_id,
               rd.id AS document_id,
               rd.title_en,
               rd.title_bn,
               rd.file_url,
               rd.file_type,
               dc.page_number,
               dc.section_title,
               dc.content_markdown,
               rd.effective_from,
               rd.document_kind,
               rd.trust_level,
               rd.uploader_role,
               rd.uploader_name,
               rd.created_at
        FROM recent_docs rd
        JOIN document_chunks dc ON dc.document_id = rd.id
        ORDER BY rd.id, dc.chunk_index ASC
        """,
        [str(c) for c in (category_ids or [])],
        str(department_id) if department_id else None,
        list(document_kinds) if document_kinds else None,
        include_community,
        max(1, min(limit, 12)),
        str(uploader_id) if uploader_id else None,
    )
    # Re-sort chronologically (DISTINCT ON required ORDER BY rd.id first)
    sorted_rows = sorted(
        rows,
        key=lambda r: (r["created_at"], r["effective_from"] or r["created_at"].date()),
        reverse=True,
    )
    return [_row_to_hit(r, score=1.0, dense_score=1.0) for r in sorted_rows]


async def fetch_document_chunks(
    document_id: UUID,
    *,
    max_chunks: int = 6,
    pool: asyncpg.Pool | None = None,
) -> list[Hit]:
    """Load ordered chunks of a specific active document for full-notice synthesis."""
    pool = pool or get_pool()
    rows = await pool.fetch(
        """
        SELECT dc.id AS chunk_id,
               d.id AS document_id,
               d.title_en,
               d.title_bn,
               d.file_url,
               d.file_type,
               dc.page_number,
               dc.section_title,
               dc.content_markdown,
               d.effective_from,
               d.document_kind,
               d.trust_level,
               d.uploader_role,
               up.full_name AS uploader_name
        FROM document_chunks dc
        JOIN documents d ON d.id = dc.document_id
        LEFT JOIN profiles up ON up.id = d.uploaded_by
        WHERE d.id = $1 AND d.status = 'ACTIVE' AND d.review_status = 'APPROVED'
        ORDER BY dc.chunk_index ASC
        LIMIT $2
        """,
        document_id,
        max(1, min(max_chunks, 20)),
    )
    return [_row_to_hit(r, score=0.95, dense_score=0.95) for r in rows]


async def fetch_hits_by_chunk_ids(
    chunk_ids: list[UUID],
    *,
    pool: asyncpg.Pool | None = None,
) -> list[Hit]:
    """Reload previously cited chunks in order for zero-retrieval conversational follow-ups."""
    if not chunk_ids:
        return []
    pool = pool or get_pool()
    rows = await pool.fetch(
        """
        SELECT dc.id AS chunk_id,
               d.id AS document_id,
               d.title_en,
               d.title_bn,
               d.file_url,
               d.file_type,
               dc.page_number,
               dc.section_title,
               dc.content_markdown,
               d.effective_from,
               d.document_kind,
               d.trust_level,
               d.uploader_role,
               up.full_name AS uploader_name
        FROM document_chunks dc
        JOIN documents d ON d.id = dc.document_id
        LEFT JOIN profiles up ON up.id = d.uploaded_by
        WHERE dc.id = ANY($1::uuid[])
          AND d.status = 'ACTIVE'
        """,
        [str(cid) for cid in chunk_ids],
    )
    by_id = {r["chunk_id"]: _row_to_hit(r, score=0.95, dense_score=0.95) for r in rows}
    return [by_id[cid] for cid in chunk_ids if cid in by_id]


async def fetch_hits_by_doc_pages(
    doc_pages: list[tuple[UUID, int]],
    *,
    max_total_chunks: int = 32,
    per_page_limit: int | None = None,
    pool: asyncpg.Pool | None = None,
) -> list[Hit]:
    """
    Reload chunks for every previously cited `(document_id, page_number)` pair
    in their exact citation order, using a per-page cap so earlier multi-chunk
    documents can NEVER push later cited documents (e.g., #8) out of context.
    """
    if not doc_pages:
        return []
    ordered_pairs = list(dict.fromkeys(doc_pages))
    pool = pool or get_pool()
    doc_ids = [str(d) for d, _ in ordered_pairs]
    page_nums = [int(p) for _, p in ordered_pairs]

    if per_page_limit is None:
        if len(ordered_pairs) <= 2:
            per_page_limit = 6
        elif len(ordered_pairs) <= 4:
            per_page_limit = 4
        else:
            per_page_limit = 3

    effective_total = max(len(ordered_pairs), min(max_total_chunks, 40))

    rows = await pool.fetch(
        """
        WITH wanted AS (
            SELECT ord, doc_id, page_num
            FROM unnest($1::uuid[], $2::int[]) WITH ORDINALITY AS t(doc_id, page_num, ord)
        ),
        ranked AS (
            SELECT w.ord,
                   dc.id AS chunk_id,
                   d.id AS document_id,
                   d.title_en,
                   d.title_bn,
                   d.file_url,
                   d.file_type,
                   dc.page_number,
                   dc.section_title,
                   dc.content_markdown,
                   d.effective_from,
                   d.document_kind,
                   d.trust_level,
                   d.uploader_role,
                   up.full_name AS uploader_name,
                   dc.chunk_index,
                   ROW_NUMBER() OVER (
                       PARTITION BY w.ord ORDER BY dc.chunk_index ASC
                   ) AS rn
            FROM wanted w
            JOIN document_chunks dc
              ON dc.document_id = w.doc_id AND dc.page_number = w.page_num
            JOIN documents d ON d.id = dc.document_id
            LEFT JOIN profiles up ON up.id = d.uploaded_by
            WHERE d.status = 'ACTIVE'
        )
        SELECT chunk_id,
               document_id,
               title_en,
               title_bn,
               file_url,
               file_type,
               page_number,
               section_title,
               content_markdown,
               effective_from,
               document_kind,
               trust_level,
               uploader_role,
               uploader_name
        FROM ranked
        WHERE rn <= $3
        ORDER BY ord ASC, chunk_index ASC
        LIMIT $4
        """,
        doc_ids,
        page_nums,
        max(1, per_page_limit),
        effective_total,
    )
    return [_row_to_hit(r, score=0.95, dense_score=0.95) for r in rows]
