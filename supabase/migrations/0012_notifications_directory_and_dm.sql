-- 0012 — Notifications, Faculty/Staff Directory Profiles, Closed-Loop Gap Watchers,
--        Direct Messaging (with Attachments & Archive Publishing), and Teacher-Scoped Search v4
-- UniVerse RAG · v2.2

-- 1. Faculty & Staff Directory extensions on profiles ------------------------

ALTER TABLE profiles
    ADD COLUMN IF NOT EXISTS designation         VARCHAR(120),
    ADD COLUMN IF NOT EXISTS office_room         VARCHAR(80),
    ADD COLUMN IF NOT EXISTS consultation_hours  VARCHAR(160),
    ADD COLUMN IF NOT EXISTS availability_status VARCHAR(20) NOT NULL DEFAULT 'AVAILABLE',
    ADD COLUMN IF NOT EXISTS courses_taught      TEXT[]      NOT NULL DEFAULT '{}',
    ADD COLUMN IF NOT EXISTS bio                 TEXT;

DO $$
BEGIN
    IF NOT EXISTS (
        SELECT 1 FROM pg_constraint WHERE conname = 'chk_profiles_availability'
    ) THEN
        ALTER TABLE profiles
            ADD CONSTRAINT chk_profiles_availability
            CHECK (availability_status IN ('AVAILABLE', 'BUSY', 'AWAY'));
    END IF;
END $$;

CREATE INDEX IF NOT EXISTS idx_profiles_directory
    ON profiles (role, status, department_id);

-- 2. Closed-Loop Knowledge Gaps & Watchers -----------------------------------

ALTER TABLE knowledge_gaps
    ADD COLUMN IF NOT EXISTS query_embedding HALFVEC(1024),
    ADD COLUMN IF NOT EXISTS resolved_at     TIMESTAMPTZ;

CREATE INDEX IF NOT EXISTS idx_knowledge_gaps_embedding
    ON knowledge_gaps USING hnsw (query_embedding halfvec_cosine_ops)
    WHERE status = 'OPEN' AND query_embedding IS NOT NULL;

CREATE TABLE IF NOT EXISTS knowledge_gap_watchers (
    gap_id     UUID NOT NULL REFERENCES knowledge_gaps(id) ON DELETE CASCADE,
    user_id    UUID NOT NULL REFERENCES profiles(id) ON DELETE CASCADE,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    PRIMARY KEY (gap_id, user_id)
);

CREATE INDEX IF NOT EXISTS idx_gap_watchers_user
    ON knowledge_gap_watchers (user_id, created_at DESC);

-- Backfill existing gap askers as watchers
INSERT INTO knowledge_gap_watchers (gap_id, user_id, created_at)
SELECT id, user_id, created_at
FROM knowledge_gaps
WHERE user_id IS NOT NULL
ON CONFLICT DO NOTHING;

ALTER TABLE knowledge_gap_watchers ENABLE ROW LEVEL SECURITY;

-- Optional explicit link when Staff/Teacher uploads to fulfill a specific gap
ALTER TABLE documents
    ADD COLUMN IF NOT EXISTS fulfills_gap_id UUID REFERENCES knowledge_gaps(id) ON DELETE SET NULL;

CREATE INDEX IF NOT EXISTS idx_documents_uploaded_by_active
    ON documents (uploaded_by, status, review_status, created_at DESC);

-- Persist optional teacher/staff scope on chat sessions
ALTER TABLE chat_sessions
    ADD COLUMN IF NOT EXISTS scoped_uploader_id UUID REFERENCES profiles(id) ON DELETE SET NULL;

-- 3. Unified Real-Time Notifications -----------------------------------------

CREATE TABLE IF NOT EXISTS notifications (
    id          UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    user_id     UUID NOT NULL REFERENCES profiles(id) ON DELETE CASCADE,
    kind        VARCHAR(40) NOT NULL
                CHECK (kind IN (
                    'GAP_REPORTED',
                    'GAP_RESOLVED',
                    'DM_RECEIVED',
                    'NOTE_REVIEW_PENDING',
                    'NOTE_REVIEWED',
                    'FOLLOWED_UPLOAD'
                )),
    title       VARCHAR(200) NOT NULL,
    body        TEXT NOT NULL,
    link_url    VARCHAR(400),
    entity_type VARCHAR(40),
    entity_id   UUID,
    is_read     BOOLEAN NOT NULL DEFAULT FALSE,
    created_at  TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_notifications_user_unread
    ON notifications (user_id, is_read, created_at DESC);

ALTER TABLE notifications ENABLE ROW LEVEL SECURITY;

-- 4. Faculty & Staff Following -----------------------------------------------

CREATE TABLE IF NOT EXISTS profile_follows (
    follower_id    UUID NOT NULL REFERENCES profiles(id) ON DELETE CASCADE,
    target_user_id UUID NOT NULL REFERENCES profiles(id) ON DELETE CASCADE,
    created_at     TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    PRIMARY KEY (follower_id, target_user_id),
    CHECK (follower_id <> target_user_id)
);

CREATE INDEX IF NOT EXISTS idx_profile_follows_target
    ON profile_follows (target_user_id, created_at DESC);

ALTER TABLE profile_follows ENABLE ROW LEVEL SECURITY;

-- 5. Direct Messaging (1-to-1 Threads + Attachments + Archive Promotion) -----

CREATE TABLE IF NOT EXISTS dm_conversations (
    id                   UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    user_a_id            UUID NOT NULL REFERENCES profiles(id) ON DELETE CASCADE,
    user_b_id            UUID NOT NULL REFERENCES profiles(id) ON DELETE CASCADE,
    last_message_at      TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    last_message_preview TEXT,
    created_at           TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    CHECK (user_a_id < user_b_id),
    CONSTRAINT uq_dm_pair UNIQUE (user_a_id, user_b_id)
);

CREATE INDEX IF NOT EXISTS idx_dm_conv_user_a
    ON dm_conversations (user_a_id, last_message_at DESC);
CREATE INDEX IF NOT EXISTS idx_dm_conv_user_b
    ON dm_conversations (user_b_id, last_message_at DESC);

ALTER TABLE dm_conversations ENABLE ROW LEVEL SECURITY;

CREATE TABLE IF NOT EXISTS dm_messages (
    id                    UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    conversation_id       UUID NOT NULL REFERENCES dm_conversations(id) ON DELETE CASCADE,
    sender_id             UUID NOT NULL REFERENCES profiles(id) ON DELETE CASCADE,
    body                  TEXT NOT NULL DEFAULT '',
    attachment_url        TEXT,
    attachment_name       VARCHAR(255),
    attachment_type       VARCHAR(30),
    attachment_size_bytes BIGINT,
    published_doc_id      UUID REFERENCES documents(id) ON DELETE SET NULL,
    read_at               TIMESTAMPTZ,
    created_at            TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    CHECK (length(btrim(body)) > 0 OR attachment_url IS NOT NULL)
);

CREATE INDEX IF NOT EXISTS idx_dm_messages_conv_created
    ON dm_messages (conversation_id, created_at ASC);
CREATE INDEX IF NOT EXISTS idx_dm_messages_unread
    ON dm_messages (conversation_id, sender_id, read_at)
    WHERE read_at IS NULL;

ALTER TABLE dm_messages ENABLE ROW LEVEL SECURITY;

-- 6. Hybrid Search v4: adds optional filter_uploader_id for teacher/staff RAG --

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
    include_community      BOOLEAN         DEFAULT TRUE,
    filter_uploader_id     UUID            DEFAULT NULL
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
      AND (filter_uploader_id IS NULL OR d.uploaded_by = filter_uploader_id)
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
