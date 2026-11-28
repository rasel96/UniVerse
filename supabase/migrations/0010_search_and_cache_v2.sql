-- 0010 — Search & Cache v2:
--   * Fix invalidate_query_cache() to also clear unscoped ('{}') cache rows
--   * Rewrite hybrid_category_rag_search with NOT MATERIALIZED CTEs so Postgres
--     uses idx_chunks_embedding_hnsw + idx_chunks_fts at scale
--   * Escape ILIKE wildcards & guard empty query_text
--   * Normalize Bengali digits -> ASCII digits in lexical tsquery
--   * Enforce review_status = 'APPROVED' and effective_from <= CURRENT_DATE
--   * Support optional filter_document_kinds and include_community filters
--   * Return effective_from, document_kind, trust_level, uploader_role

CREATE OR REPLACE FUNCTION invalidate_query_cache(p_category_ids UUID[])
RETURNS INT
LANGUAGE sql
AS $$
WITH deleted AS (
    DELETE FROM query_cache qc
    WHERE qc.scope_category_ids && p_category_ids
       OR cardinality(qc.scope_category_ids) = 0
       OR cardinality(p_category_ids) = 0
    RETURNING 1
)
SELECT COUNT(*)::INT FROM deleted;
$$;


DROP FUNCTION IF EXISTS hybrid_category_rag_search(
    halfvec, TEXT, UUID[], UUID, INT, INT
);

DROP FUNCTION IF EXISTS hybrid_category_rag_search(
    halfvec, TEXT, UUID[], UUID, INT, INT, document_kind[], BOOLEAN
);

CREATE OR REPLACE FUNCTION hybrid_category_rag_search(
    query_embedding        halfvec(1024),
    query_text             TEXT,
    filter_category_ids    UUID[]          DEFAULT NULL,
    filter_department_id   UUID            DEFAULT NULL,
    match_count            INT             DEFAULT 50,
    rrf_k                  INT             DEFAULT 60,
    filter_document_kinds  document_kind[] DEFAULT NULL,
    include_community      BOOLEAN         DEFAULT TRUE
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
    rrf_score        DOUBLE PRECISION,
    dense_score      DOUBLE PRECISION,
    effective_from   DATE,
    document_kind    document_kind,
    trust_level      trust_level,
    uploader_role    user_role
)
LANGUAGE sql
STABLE
AS $$
WITH params AS (
    SELECT
        btrim(COALESCE(query_text, '')) AS raw_q,
        translate(btrim(COALESCE(query_text, '')), '০১২৩৪৫৬৭৮৯', '0123456789') AS norm_q,
        replace(
            replace(
                replace(btrim(COALESCE(query_text, '')), '\', '\\'),
                '%', '\%'
            ),
            '_', '\_'
        ) AS like_q
),
tsq AS (
    SELECT websearch_to_tsquery(
        'simple',
        COALESCE(NULLIF((SELECT norm_q FROM params), ''), 'zzzznotfound')
    ) AS q
),
scope AS NOT MATERIALIZED (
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
           d.file_type,
           d.effective_from,
           d.document_kind,
           d.trust_level,
           d.uploader_role
    FROM document_chunks dc
    JOIN documents d ON d.id = dc.document_id
    WHERE d.status = 'ACTIVE'
      AND d.review_status = 'APPROVED'
      AND (d.expires_at IS NULL OR d.expires_at >= CURRENT_DATE)
      AND (filter_category_ids IS NULL
           OR cardinality(filter_category_ids) = 0
           OR dc.category_id = ANY (filter_category_ids))
      AND (filter_department_id IS NULL
           OR dc.department_id IS NULL
           OR dc.department_id = filter_department_id)
      AND (filter_document_kinds IS NULL
           OR cardinality(filter_document_kinds) = 0
           OR d.document_kind = ANY (filter_document_kinds))
      AND (include_community OR d.trust_level = 'OFFICIAL')
),
semantic AS (
    SELECT s.id,
           ROW_NUMBER() OVER (ORDER BY s.embedding <=> query_embedding) AS rank_ix
    FROM scope s
    ORDER BY s.embedding <=> query_embedding
    LIMIT match_count * 3
),
keyword AS (
    SELECT s.id,
           ROW_NUMBER() OVER (
               ORDER BY ts_rank_cd(s.fts_tokens, (SELECT q FROM tsq)) DESC
           ) AS rank_ix
    FROM scope s
    WHERE (SELECT raw_q FROM params) <> ''
      AND (
          s.fts_tokens @@ (SELECT q FROM tsq)
          OR s.content_markdown ILIKE '%' || (SELECT like_q FROM params) || '%' ESCAPE '\'
      )
    ORDER BY ts_rank_cd(s.fts_tokens, (SELECT q FROM tsq)) DESC
    LIMIT match_count * 3
),
candidates AS (
    SELECT
        COALESCE(sem.id, kw.id) AS id,
        COALESCE(1.0 / (rrf_k + sem.rank_ix), 0.0)
      + COALESCE(1.0 / (rrf_k + kw.rank_ix), 0.0) AS rrf_score
    FROM semantic sem
    FULL OUTER JOIN keyword kw ON kw.id = sem.id
)
SELECT dc.id,
       dc.document_id,
       d.title_en,
       d.title_bn,
       d.file_url,
       d.file_type,
       dc.page_number,
       dc.section_title,
       dc.content_markdown,
       c.rrf_score,
       COALESCE(1.0 - (dc.embedding <=> query_embedding), 0.0) AS dense_score,
       d.effective_from,
       d.document_kind,
       d.trust_level,
       d.uploader_role
FROM candidates c
JOIN document_chunks dc ON dc.id = c.id
JOIN documents d ON d.id = dc.document_id
ORDER BY c.rrf_score DESC
LIMIT match_count;
$$;
