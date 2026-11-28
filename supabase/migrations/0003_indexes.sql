-- 0003 — Indexes
-- UniVerse RAG · MVP v1
--
-- The HNSW index is the hot path. Everything else exists to make the
-- pre-filter and the admin views cheap.

-- Vector search --------------------------------------------------------------

CREATE INDEX IF NOT EXISTS idx_chunks_embedding_hnsw
    ON document_chunks USING hnsw (embedding halfvec_cosine_ops)
    WITH (m = 16, ef_construction = 64);

-- Lexical leg ----------------------------------------------------------------

CREATE INDEX IF NOT EXISTS idx_chunks_fts
    ON document_chunks USING gin (fts_tokens);

CREATE INDEX IF NOT EXISTS idx_chunks_trgm
    ON document_chunks USING gin (content_markdown gin_trgm_ops);

-- Pre-filter ----------------------------------------------------------------

CREATE INDEX IF NOT EXISTS idx_chunks_cat_dept
    ON document_chunks (category_id, department_id);

-- Documents ------------------------------------------------------------------

CREATE INDEX IF NOT EXISTS idx_docs_active_lookup
    ON documents (status, category_id, department_id, expires_at);

CREATE INDEX IF NOT EXISTS idx_docs_uploader
    ON documents (uploaded_by, created_at DESC);

CREATE INDEX IF NOT EXISTS idx_docs_course_code
    ON documents (course_code) WHERE course_code IS NOT NULL;

-- Identity -------------------------------------------------------------------

CREATE INDEX IF NOT EXISTS idx_profiles_role_status ON profiles (role, status);
CREATE INDEX IF NOT EXISTS idx_profiles_department  ON profiles (department_id);

-- Taxonomy -------------------------------------------------------------------

CREATE INDEX IF NOT EXISTS idx_categories_parent
    ON categories (parent_id, display_order);

-- Jobs -----------------------------------------------------------------------

CREATE INDEX IF NOT EXISTS idx_jobs_status ON ingest_jobs (status, created_at);
CREATE INDEX IF NOT EXISTS idx_jobs_doc    ON ingest_jobs (document_id);

-- Chat -----------------------------------------------------------------------

CREATE INDEX IF NOT EXISTS idx_sessions_user
    ON chat_sessions (user_id, updated_at DESC);

CREATE INDEX IF NOT EXISTS idx_messages_session
    ON chat_messages (session_id, created_at);

CREATE INDEX IF NOT EXISTS idx_citations_message
    ON message_citations (message_id);

-- Gaps -----------------------------------------------------------------------

CREATE INDEX IF NOT EXISTS idx_gaps_open
    ON knowledge_gaps (status, category_id, created_at DESC);

-- Cache ----------------------------------------------------------------------

CREATE INDEX IF NOT EXISTS idx_cache_expiry ON query_cache (expires_at);
