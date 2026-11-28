-- 0006 — app_meta
-- Deployment-level key/value state that is not user data.
--
-- Used today for:
--   embedding_signature  backend|model|dim — refuses to mix vector spaces
--   embedding_quality    lexical-fallback when the hashed embedder built the corpus
--
-- Server-only: RLS on, no policies, like every other table.

CREATE TABLE IF NOT EXISTS app_meta (
    key        TEXT PRIMARY KEY,
    value      TEXT NOT NULL,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

ALTER TABLE app_meta ENABLE ROW LEVEL SECURITY;
