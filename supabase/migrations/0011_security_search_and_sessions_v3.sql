-- 0011 — Security, Audit Log, Bilingual Lexical Search v3, Parent Category Expansion,
--        Nullable Effective Dates, JWT Revocation, and Chat Session Filters
-- UniVerse RAG · v2.1

-- 1. JWT revocation counter on profiles (P-043) ------------------------------

ALTER TABLE profiles
    ADD COLUMN IF NOT EXISTS token_version INT NOT NULL DEFAULT 1;

-- 2. Institutional Audit Log (P-023) -----------------------------------------

CREATE TABLE IF NOT EXISTS audit_logs (
    id          UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    actor_id    UUID REFERENCES profiles(id) ON DELETE SET NULL,
    actor_role  VARCHAR(20),
    action      VARCHAR(80) NOT NULL,
    entity_type VARCHAR(40) NOT NULL,
    entity_id   UUID,
    metadata    JSONB NOT NULL DEFAULT '{}'::jsonb,
    created_at  TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_audit_logs_created
    ON audit_logs (created_at DESC);
CREATE INDEX IF NOT EXISTS idx_audit_logs_entity
    ON audit_logs (entity_type, entity_id, created_at DESC);

ALTER TABLE audit_logs ENABLE ROW LEVEL SECURITY;

-- 3. Allow effective_from to be NULL when document date is unknown (P-021) ---

ALTER TABLE documents
    ALTER COLUMN effective_from DROP DEFAULT,
    ALTER COLUMN effective_from DROP NOT NULL;

-- 4. Persist per-session document_kinds and include_community (P-040) --------

ALTER TABLE chat_sessions
    ADD COLUMN IF NOT EXISTS selected_document_kinds document_kind[] NOT NULL DEFAULT '{}',
    ADD COLUMN IF NOT EXISTS include_community       BOOLEAN         NOT NULL DEFAULT TRUE;

-- 5. Parent-aware query cache invalidation (P-020, P-022) --------------------

CREATE OR REPLACE FUNCTION invalidate_query_cache(p_category_ids UUID[])
RETURNS INT
LANGUAGE sql
AS $$
WITH expanded AS (
    SELECT id FROM categories
    WHERE id = ANY(p_category_ids)
       OR parent_id = ANY(p_category_ids)
    UNION
    SELECT parent_id FROM categories
    WHERE id = ANY(p_category_ids) AND parent_id IS NOT NULL
),
target_ids AS (
    SELECT COALESCE(array_agg(DISTINCT id), '{}'::uuid[]) AS ids FROM expanded
),
deleted AS (
    DELETE FROM query_cache qc
    WHERE qc.scope_category_ids && (SELECT ids FROM target_ids)
       OR cardinality(qc.scope_category_ids) = 0
       OR cardinality(p_category_ids) = 0
    RETURNING 1
)
SELECT COUNT(*)::INT FROM deleted;
$$;

-- 6. Bilingual stop-word-filtered OR tsquery helper (P-019) ------------------

CREATE OR REPLACE FUNCTION bilingual_or_tsquery(src TEXT)
RETURNS TSQUERY
LANGUAGE sql
IMMUTABLE
AS $$
WITH normalized AS (
    SELECT lower(translate(COALESCE(src, ''), '০১২৩৪৫৬৭৮৯', '0123456789')) AS txt
),
tokens AS (
    SELECT DISTINCT m[1] AS tok
    FROM normalized,
         regexp_matches(txt, '[a-z0-9\u0980-\u09FF]{2,}', 'g') AS m
    WHERE m[1] NOT IN (
        -- English question & function stop words
        'what', 'whats', 'when', 'where', 'which', 'who', 'whom', 'whose', 'why', 'how',
        'is', 'are', 'was', 'were', 'be', 'been', 'being', 'am', 'do', 'does', 'did',
        'the', 'an', 'and', 'or', 'of', 'to', 'in', 'on', 'at', 'for', 'from', 'by',
        'with', 'about', 'into', 'this', 'that', 'these', 'those', 'it', 'its', 'my',
        'our', 'your', 'me', 'us', 'you', 'we', 'they', 'can', 'could', 'will', 'would',
        'should', 'may', 'might', 'have', 'has', 'had', 'there', 'here', 'tell', 'give',
        'show', 'please', 'pls', 'details', 'detail', 'explain', 'info', 'information',
        -- Banglish interrogatives & particles
        'ki', 'kii', 'koto', 'kobe', 'kothay', 'kothae', 'kokhon', 'keno', 'kano',
        'kivabe', 'kibhabe', 'kemne', 'korle', 'korte', 'korbo', 'kore', 'hobe', 'hoy',
        'ache', 'achhe', 'nai', 'nei', 'bolo', 'bolen', 'dao', 'den', 'er', 'te', 'ta',
        'theke', 'jonno', 'janno', 'ami', 'amar', 'amader', 'eta', 'ota', 'tar', 'ar',
        'ektu', 'aro', 'bangla', 'bengali', 'english',
        -- Bengali interrogatives & function words
        'কী', 'কি', 'কত', 'কবে', 'কোথায়', 'কোথায়', 'কখন', 'কেন', 'কিভাবে', 'কীভাবে',
        'হবে', 'হয়', 'হয়', 'আছে', 'নেই', 'নাই', 'বলো', 'বলুন', 'দিন', 'দাও', 'এর', 'তে',
        'থেকে', 'জন্য', 'আমি', 'আমার', 'আমাদের', 'এই', 'সেই', 'এটা', 'ওটা', 'কোন', 'কোনো',
        'এবং', 'অথবা', 'বা', 'না', 'করে', 'করতে', 'করলে', 'করব', 'করবো', 'জানতে', 'চাই',
        'বিস্তারিত', 'বল'
    )
    LIMIT 16
)
SELECT COALESCE(
    to_tsquery('simple', string_agg(tok, ' | ')),
    to_tsquery('simple', 'zzzznotfound')
)
FROM tokens;
$$;

-- 7. Hybrid Search v3: Parent Category Expansion + Active Category Guard +
--    OR-based Bilingual FTS + pg_trgm word_similarity (P-019, P-020, P-021, P-027)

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
-- Note: future effective_from dates (e.g. upcoming exam schedules / holidays) are
-- intentionally searchable immediately; expired documents (expires_at < CURRENT_DATE)
-- are excluded.
WITH params AS (
    SELECT
        btrim(COALESCE(query_text, '')) AS raw_q,
        translate(btrim(COALESCE(query_text, '')), '০১২৩৪৫৬৭৮৯', '0123456789') AS norm_q
),
tsq AS (
    SELECT bilingual_or_tsquery((SELECT norm_q FROM params)) AS q
),
expanded_cats AS (
    SELECT c.id
    FROM categories c
    WHERE filter_category_ids IS NOT NULL
      AND cardinality(filter_category_ids) > 0
      AND c.is_active
      AND (c.id = ANY(filter_category_ids) OR c.parent_id = ANY(filter_category_ids))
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
    JOIN categories cat ON cat.id = d.category_id AND cat.is_active
    WHERE d.status = 'ACTIVE'
      AND d.review_status = 'APPROVED'
      AND (d.expires_at IS NULL OR d.expires_at >= CURRENT_DATE)
      AND (filter_category_ids IS NULL
           OR cardinality(filter_category_ids) = 0
           OR dc.category_id IN (SELECT id FROM expanded_cats))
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
               ORDER BY (
                   ts_rank_cd(s.fts_tokens, (SELECT q FROM tsq)) * 2.0
                   + word_similarity((SELECT norm_q FROM params), s.content_markdown)
               ) DESC
           ) AS rank_ix
    FROM scope s
    WHERE (SELECT norm_q FROM params) <> ''
      AND (
          s.fts_tokens @@ (SELECT q FROM tsq)
          OR word_similarity((SELECT norm_q FROM params), s.content_markdown) >= 0.42
      )
    ORDER BY (
        ts_rank_cd(s.fts_tokens, (SELECT q FROM tsq)) * 2.0
        + word_similarity((SELECT norm_q FROM params), s.content_markdown)
    ) DESC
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
