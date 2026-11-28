-- 0004 — Functions
-- UniVerse RAG · MVP v1
--
-- hybrid_category_rag_search: the single retrieval entry point.
-- Dense (HNSW cosine) + lexical (tsvector / trigram) fused with RRF.
-- Called from Python via asyncpg with explicit ::halfvec casts.

CREATE OR REPLACE FUNCTION hybrid_category_rag_search(
    query_embedding      halfvec(1024),
    query_text           TEXT,
    filter_category_ids  UUID[] DEFAULT NULL,
    filter_department_id UUID   DEFAULT NULL,
    match_count          INT    DEFAULT 30,
    rrf_k                INT    DEFAULT 60
)
RETURNS TABLE (
    chunk_id         UUID,
    document_id      UUID,
    title_en         VARCHAR,
    title_bn         VARCHAR,
    file_url         TEXT,
    file_type        file_format,
    page_number      INT,
    section_title    VARCHAR,
    content_markdown TEXT,
    rrf_score        DOUBLE PRECISION
)
LANGUAGE sql
STABLE
AS $$
WITH scope AS (
    SELECT dc.id,
           dc.document_id,
           dc.page_number,
           dc.section_title,
           dc.content_markdown,
           dc.embedding,
           dc.fts_tokens,
           d.title_en,
           d.title_bn,
           d.file_url,
           d.file_type
    FROM document_chunks dc
    JOIN documents d ON d.id = dc.document_id
    WHERE d.status = 'ACTIVE'
      AND (d.expires_at IS NULL OR d.expires_at >= CURRENT_DATE)
      AND (filter_category_ids IS NULL
           OR cardinality(filter_category_ids) = 0
           OR dc.category_id = ANY (filter_category_ids))
      AND (filter_department_id IS NULL
           OR dc.department_id IS NULL
           OR dc.department_id = filter_department_id)
),
semantic AS (
    SELECT s.id,
           ROW_NUMBER() OVER (ORDER BY s.embedding <=> query_embedding) AS rank_ix
    FROM scope s
    ORDER BY s.embedding <=> query_embedding
    LIMIT match_count * 3
),
tsq AS (
    SELECT websearch_to_tsquery(
               'simple',
               COALESCE(NULLIF(btrim(query_text), ''), 'zzzznotfound')
           ) AS q
),
keyword AS (
    SELECT s.id,
           ROW_NUMBER() OVER (
               ORDER BY ts_rank_cd(s.fts_tokens, (SELECT q FROM tsq)) DESC
           ) AS rank_ix
    FROM scope s
    WHERE s.fts_tokens @@ (SELECT q FROM tsq)
       OR s.content_markdown ILIKE '%' || query_text || '%'
    ORDER BY ts_rank_cd(s.fts_tokens, (SELECT q FROM tsq)) DESC
    LIMIT match_count * 3
)
SELECT sc.id,
       sc.document_id,
       sc.title_en,
       sc.title_bn,
       sc.file_url,
       sc.file_type,
       sc.page_number,
       sc.section_title,
       sc.content_markdown,
       COALESCE(1.0 / (rrf_k + sem.rank_ix), 0.0)
     + COALESCE(1.0 / (rrf_k + kw.rank_ix), 0.0) AS rrf_score
FROM scope sc
LEFT JOIN semantic sem ON sem.id = sc.id
LEFT JOIN keyword  kw  ON kw.id  = sc.id
WHERE sem.id IS NOT NULL OR kw.id IS NOT NULL
ORDER BY rrf_score DESC
LIMIT match_count;
$$;


-- Invalidate cached answers that overlap a category set.
-- Called after a successful ingest.
CREATE OR REPLACE FUNCTION invalidate_query_cache(p_category_ids UUID[])
RETURNS INT
LANGUAGE sql
AS $$
WITH deleted AS (
    DELETE FROM query_cache qc
    WHERE qc.scope_category_ids && p_category_ids
       OR cardinality(p_category_ids) = 0
    RETURNING 1
)
SELECT COUNT(*)::INT FROM deleted;
$$;


-- Expired-cache sweep (optional; retrieval ignores expired rows anyway).
CREATE OR REPLACE FUNCTION purge_expired_query_cache()
RETURNS INT
LANGUAGE sql
AS $$
WITH deleted AS (
    DELETE FROM query_cache WHERE expires_at < NOW() RETURNING 1
)
SELECT COUNT(*)::INT FROM deleted;
$$;
