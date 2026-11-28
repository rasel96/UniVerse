-- 0013 — Cloud-Persistent File Blob Storage (zero-extra-account fallback for Render + Neon)
-- UniVerse RAG · v2.3
--
-- Used when STORAGE_BACKEND=postgres (so uploaded documents and DM attachments
-- survive Render container restarts inside Neon without needing a paid disk or
-- separate S3/R2 bucket). When STORAGE_BACKEND=s3 (Cloudflare R2 / Supabase S3)
-- or STORAGE_BACKEND=local, this table remains empty with zero overhead.

CREATE TABLE IF NOT EXISTS stored_files (
    namespace   VARCHAR(20) NOT NULL CHECK (namespace IN ('documents', 'dm')),
    storage_key TEXT        NOT NULL,
    content     BYTEA       NOT NULL,
    size_bytes  BIGINT      NOT NULL,
    created_at  TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    PRIMARY KEY (namespace, storage_key)
);

ALTER TABLE stored_files ENABLE ROW LEVEL SECURITY;
