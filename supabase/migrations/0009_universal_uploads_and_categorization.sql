-- 0009 — Universal uploads, rich categorization, trust/moderation, and model selection
-- UniVerse RAG · v2.0

-- 1. Extend file_format enum for universal document intake -------------------

ALTER TYPE file_format ADD VALUE IF NOT EXISTS 'PPTX';
ALTER TYPE file_format ADD VALUE IF NOT EXISTS 'XLSX';
ALTER TYPE file_format ADD VALUE IF NOT EXISTS 'CSV';
ALTER TYPE file_format ADD VALUE IF NOT EXISTS 'MD';
ALTER TYPE file_format ADD VALUE IF NOT EXISTS 'HTML';
ALTER TYPE file_format ADD VALUE IF NOT EXISTS 'JSON';
ALTER TYPE file_format ADD VALUE IF NOT EXISTS 'IMAGE_TIFF';
ALTER TYPE file_format ADD VALUE IF NOT EXISTS 'IMAGE_BMP';
ALTER TYPE file_format ADD VALUE IF NOT EXISTS 'IMAGE_HEIC';

-- 2. New enums for document kind, institutional trust, and moderation --------

DO $$ BEGIN
    CREATE TYPE document_kind AS ENUM (
        'OFFICIAL_NOTICE',
        'EXAM_SCHEDULE',
        'CLASS_ROUTINE',
        'SYLLABUS_CURRICULUM',
        'FEE_POLICY',
        'SCHOLARSHIP_CIRCULAR',
        'ADMIN_SOP',
        'FORM_TEMPLATE',
        'PAST_PAPER',
        'LECTURE_NOTE',
        'LAB_MANUAL',
        'CAMPUS_GUIDE',
        'OTHER'
    );
EXCEPTION WHEN duplicate_object THEN NULL;
END $$;

DO $$ BEGIN
    CREATE TYPE trust_level AS ENUM ('OFFICIAL', 'COMMUNITY');
EXCEPTION WHEN duplicate_object THEN NULL;
END $$;

DO $$ BEGIN
    CREATE TYPE review_status AS ENUM ('APPROVED', 'PENDING_REVIEW', 'REJECTED');
EXCEPTION WHEN duplicate_object THEN NULL;
END $$;

-- 3. Documents table: allow all roles, categorization, trust, review ---------

ALTER TABLE documents
    DROP CONSTRAINT IF EXISTS documents_uploader_role_check;

ALTER TABLE documents
    ADD COLUMN IF NOT EXISTS document_kind   document_kind NOT NULL DEFAULT 'OTHER',
    ADD COLUMN IF NOT EXISTS trust_level     trust_level   NOT NULL DEFAULT 'OFFICIAL',
    ADD COLUMN IF NOT EXISTS review_status   review_status NOT NULL DEFAULT 'APPROVED',
    ADD COLUMN IF NOT EXISTS extraction_mode VARCHAR(20)   NOT NULL DEFAULT 'standard',
    ADD COLUMN IF NOT EXISTS tags            TEXT[]        NOT NULL DEFAULT '{}',
    ADD COLUMN IF NOT EXISTS reviewed_by     UUID REFERENCES profiles(id) ON DELETE SET NULL,
    ADD COLUMN IF NOT EXISTS reviewed_at     TIMESTAMPTZ,
    ADD COLUMN IF NOT EXISTS review_note     TEXT;

DO $$ BEGIN
    ALTER TABLE documents
        ADD CONSTRAINT documents_extraction_mode_check
        CHECK (extraction_mode IN ('standard', 'accurate'));
EXCEPTION WHEN duplicate_object THEN NULL;
END $$;

-- Allow re-uploading a previously FAILED or ARCHIVED file without hard-delete
ALTER TABLE documents DROP CONSTRAINT IF EXISTS uq_documents_hash;

CREATE UNIQUE INDEX IF NOT EXISTS uq_documents_active_hash
    ON documents (content_hash)
    WHERE status IN ('PROCESSING', 'ACTIVE');

CREATE INDEX IF NOT EXISTS idx_docs_review_queue
    ON documents (review_status, created_at DESC)
    WHERE review_status = 'PENDING_REVIEW';

CREATE INDEX IF NOT EXISTS idx_docs_kind_trust
    ON documents (document_kind, trust_level, status);

-- 4. Crash-safe worker heartbeats --------------------------------------------

ALTER TABLE ingest_jobs
    ADD COLUMN IF NOT EXISTS heartbeat_at TIMESTAMPTZ;

CREATE INDEX IF NOT EXISTS idx_jobs_running_heartbeat
    ON ingest_jobs (status, heartbeat_at)
    WHERE status = 'RUNNING';

-- 5. Dual-numeral Bengali <-> Arabic FTS normalization -----------------------

CREATE OR REPLACE FUNCTION bilingual_fts_text(src TEXT)
RETURNS TEXT
LANGUAGE sql
IMMUTABLE
STRICT
AS $$
    SELECT src || ' ' || translate(src, '০১২৩৪৫৬৭৮৯', '0123456789');
$$;

ALTER TABLE document_chunks DROP COLUMN IF EXISTS fts_tokens;
ALTER TABLE document_chunks
    ADD COLUMN fts_tokens TSVECTOR GENERATED ALWAYS AS
    (to_tsvector('simple', bilingual_fts_text(content_markdown))) STORED;

CREATE INDEX IF NOT EXISTS idx_chunks_fts
    ON document_chunks USING gin (fts_tokens);

-- 6. User-selectable model persistence & multi-category gaps -----------------

ALTER TABLE chat_sessions
    ADD COLUMN IF NOT EXISTS selected_model VARCHAR(120) NOT NULL DEFAULT 'deepseek-v4.1-flash:free';

ALTER TABLE query_cache
    ADD COLUMN IF NOT EXISTS model_id VARCHAR(120) NOT NULL DEFAULT 'extractive';

ALTER TABLE knowledge_gaps
    ADD COLUMN IF NOT EXISTS category_ids UUID[] NOT NULL DEFAULT '{}';

-- 7. Seed student-enabled Study Hub taxonomy (idempotent) --------------------

INSERT INTO categories (slug, name_en, name_bn, description_en, allowed_upload_roles, display_order)
VALUES (
    'study-hub',
    'Study Hub & Peer Resources',
    'স্টাডি হাব ও শিক্ষার্থী রিসোর্স',
    'Lecture notes, lab guides, shared past papers, and student-contributed study materials.',
    '{ADMIN,TEACHER,STAFF,STUDENT}',
    70
)
ON CONFLICT (slug) DO NOTHING;

INSERT INTO categories (slug, parent_id, name_en, name_bn, description_en, allowed_upload_roles, display_order)
SELECT v.slug, p.id, v.name_en, v.name_bn, v.desc_en, v.roles::user_role[], v.ord
FROM (VALUES
    ('lecture-notes',      'study-hub', 'Lecture Notes & Slides', 'লেকচার নোট ও স্লাইড',      'Class notes, slide decks, and topic summaries.',     '{ADMIN,TEACHER,STAFF,STUDENT}', 10),
    ('lab-guides',         'study-hub', 'Lab Guides & Reports',   'ল্যাব গাইড ও রিপোর্ট',     'Lab instructions, sample setups, and reference code.','{ADMIN,TEACHER,STAFF,STUDENT}', 20),
    ('shared-past-papers', 'study-hub', 'Shared Past Questions',  'শেয়ার্ড পুরনো প্রশ্ন',     'Student-shared question banks and practice sets.',    '{ADMIN,TEACHER,STAFF,STUDENT}', 30),
    ('student-guides',     'study-hub', 'Student Guides & Tips',  'শিক্ষার্থী গাইড ও টিপস',  'Orientation guides, club handbooks, and peer tips.',  '{ADMIN,TEACHER,STAFF,STUDENT}', 40)
) AS v(slug, parent_slug, name_en, name_bn, desc_en, roles, ord)
JOIN categories p ON p.slug = v.parent_slug
ON CONFLICT (slug) DO NOTHING;
