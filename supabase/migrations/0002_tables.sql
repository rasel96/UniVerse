-- 0002 — Tables
-- UniVerse RAG · MVP v1

-- Academic / administrative units -------------------------------------------

CREATE TABLE IF NOT EXISTS departments (
    id          UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    code        VARCHAR(20)  UNIQUE NOT NULL,
    name_en     VARCHAR(150) NOT NULL,
    name_bn     VARCHAR(150) NOT NULL,
    is_academic BOOLEAN NOT NULL DEFAULT TRUE,
    created_at  TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

-- Identity + authorization ---------------------------------------------------
-- Password auth is self-hosted (bcrypt + JWT) so the stack runs without any
-- cloud auth provider. Swapping to Supabase Auth later means: drop
-- password_hash, add a FK to auth.users(id), and verify the provider JWT.

CREATE TABLE IF NOT EXISTS profiles (
    id               UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    email            VARCHAR(255) UNIQUE NOT NULL,
    password_hash    TEXT NOT NULL,
    full_name        VARCHAR(150) NOT NULL,
    university_id    VARCHAR(50) UNIQUE NOT NULL,
    role             user_role NOT NULL DEFAULT 'STUDENT',
    status           account_status NOT NULL DEFAULT 'ACTIVE',
    department_id    UUID REFERENCES departments(id) ON DELETE SET NULL,
    batch_session    VARCHAR(30),
    current_semester INT CHECK (current_semester BETWEEN 1 AND 12),
    preferred_lang   VARCHAR(5) NOT NULL DEFAULT 'en'
                     CHECK (preferred_lang IN ('bn', 'en')),
    -- Verification is intentionally deferred; column reserved for later.
    email_verified   BOOLEAN NOT NULL DEFAULT TRUE,
    created_at       TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at       TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

-- Hierarchical taxonomy ------------------------------------------------------

CREATE TABLE IF NOT EXISTS categories (
    id                   UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    parent_id            UUID REFERENCES categories(id) ON DELETE CASCADE,
    slug                 VARCHAR(100) UNIQUE NOT NULL,
    name_en              VARCHAR(120) NOT NULL,
    name_bn              VARCHAR(120) NOT NULL,
    description_en       TEXT,
    description_bn       TEXT,
    allowed_upload_roles user_role[] NOT NULL DEFAULT '{ADMIN,TEACHER,STAFF}',
    is_active            BOOLEAN NOT NULL DEFAULT TRUE,
    display_order        INT NOT NULL DEFAULT 0,
    created_at           TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

-- Documents ------------------------------------------------------------------

CREATE TABLE IF NOT EXISTS documents (
    id               UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    title_en         VARCHAR(300) NOT NULL,
    title_bn         VARCHAR(300),
    category_id      UUID NOT NULL REFERENCES categories(id) ON DELETE RESTRICT,
    department_id    UUID REFERENCES departments(id) ON DELETE SET NULL,
    uploaded_by      UUID NOT NULL REFERENCES profiles(id) ON DELETE RESTRICT,
    uploader_role    user_role NOT NULL
                     CHECK (uploader_role IN ('ADMIN', 'TEACHER', 'STAFF')),
    file_type        file_format NOT NULL,
    file_url         TEXT NOT NULL,
    file_size_bytes  BIGINT,
    content_hash     CHAR(64) NOT NULL,
    page_count       INT NOT NULL DEFAULT 1,
    chunk_count      INT NOT NULL DEFAULT 0,
    target_batch     VARCHAR(50) NOT NULL DEFAULT 'ALL',
    target_semester  INT,
    course_code      VARCHAR(30),
    status           doc_status NOT NULL DEFAULT 'PROCESSING',
    supersedes_doc_id UUID REFERENCES documents(id) ON DELETE SET NULL,
    effective_from   DATE NOT NULL DEFAULT CURRENT_DATE,
    expires_at       DATE,
    ocr_metadata     JSONB NOT NULL DEFAULT '{}'::jsonb,
    ingest_error     TEXT,
    created_at       TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at       TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    CONSTRAINT uq_documents_hash UNIQUE (content_hash)
);

-- Chunks: the vector store ---------------------------------------------------

CREATE TABLE IF NOT EXISTS document_chunks (
    id               UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    document_id      UUID NOT NULL REFERENCES documents(id) ON DELETE CASCADE,
    -- Denormalized so retrieval never joins categories/departments
    category_id      UUID NOT NULL REFERENCES categories(id) ON DELETE CASCADE,
    department_id    UUID REFERENCES departments(id) ON DELETE SET NULL,
    page_number      INT NOT NULL DEFAULT 1,
    chunk_index      INT NOT NULL,
    section_title    VARCHAR(300),
    content_markdown TEXT NOT NULL,
    embedding        halfvec(1024) NOT NULL,
    fts_tokens       TSVECTOR GENERATED ALWAYS AS
                     (to_tsvector('simple', content_markdown)) STORED,
    bbox_coords      JSONB,
    created_at       TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    CONSTRAINT uq_chunk_position UNIQUE (document_id, chunk_index)
);

-- Ingestion jobs -------------------------------------------------------------

CREATE TABLE IF NOT EXISTS ingest_jobs (
    id          UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    document_id UUID NOT NULL REFERENCES documents(id) ON DELETE CASCADE,
    status      job_status NOT NULL DEFAULT 'QUEUED',
    stage       VARCHAR(40),
    progress    SMALLINT NOT NULL DEFAULT 0 CHECK (progress BETWEEN 0 AND 100),
    attempts    SMALLINT NOT NULL DEFAULT 0,
    error       TEXT,
    started_at  TIMESTAMPTZ,
    finished_at TIMESTAMPTZ,
    created_at  TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

-- Chat -----------------------------------------------------------------------

CREATE TABLE IF NOT EXISTS chat_sessions (
    id                    UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    user_id               UUID NOT NULL REFERENCES profiles(id) ON DELETE CASCADE,
    title                 VARCHAR(200) NOT NULL DEFAULT 'New Inquiry',
    selected_category_ids UUID[] NOT NULL DEFAULT '{}',
    scoped_department_id  UUID REFERENCES departments(id) ON DELETE SET NULL,
    scoped_batch          VARCHAR(50),
    lang                  VARCHAR(5) NOT NULL DEFAULT 'auto'
                          CHECK (lang IN ('auto', 'bn', 'en')),
    created_at            TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at            TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS chat_messages (
    id                UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    session_id        UUID NOT NULL REFERENCES chat_sessions(id) ON DELETE CASCADE,
    sender            VARCHAR(15) NOT NULL CHECK (sender IN ('USER', 'ASSISTANT')),
    content           TEXT NOT NULL,
    detected_language VARCHAR(15) NOT NULL DEFAULT 'en'
                      CHECK (detected_language IN ('bn', 'en', 'banglish')),
    provider          VARCHAR(40),
    model_used        VARCHAR(120),
    verdict           VARCHAR(20),
    top_score         DOUBLE PRECISION,
    cached            BOOLEAN NOT NULL DEFAULT FALSE,
    latency_ms        INT,
    created_at        TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS message_citations (
    id               UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    message_id       UUID NOT NULL REFERENCES chat_messages(id) ON DELETE CASCADE,
    chunk_id         UUID NOT NULL REFERENCES document_chunks(id) ON DELETE CASCADE,
    document_id      UUID NOT NULL REFERENCES documents(id) ON DELETE CASCADE,
    page_number      INT NOT NULL,
    citation_index   INT NOT NULL,
    similarity_score DOUBLE PRECISION NOT NULL,
    CONSTRAINT uq_citation_index UNIQUE (message_id, citation_index)
);

-- Knowledge gaps -------------------------------------------------------------

CREATE TABLE IF NOT EXISTS knowledge_gaps (
    id                  UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    user_id             UUID REFERENCES profiles(id) ON DELETE SET NULL,
    category_id         UUID REFERENCES categories(id) ON DELETE SET NULL,
    department_id       UUID REFERENCES departments(id) ON DELETE SET NULL,
    raw_query           TEXT NOT NULL,
    normalized_query    TEXT,
    translated_query_en TEXT,
    detected_language   VARCHAR(15) DEFAULT 'en',
    status              VARCHAR(30) NOT NULL DEFAULT 'OPEN'
                        CHECK (status IN ('OPEN', 'RESOLVED_BY_UPLOAD', 'DISMISSED')),
    resolved_by_doc_id  UUID REFERENCES documents(id) ON DELETE SET NULL,
    created_at          TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

-- Query cache ----------------------------------------------------------------

CREATE TABLE IF NOT EXISTS query_cache (
    id                  UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    cache_key           TEXT UNIQUE NOT NULL,
    normalized_query    TEXT NOT NULL,
    answer_markdown     TEXT NOT NULL,
    citations           JSONB NOT NULL DEFAULT '[]'::jsonb,
    scope_category_ids  UUID[] NOT NULL DEFAULT '{}',
    scope_department_id UUID REFERENCES departments(id) ON DELETE CASCADE,
    lang                VARCHAR(5) NOT NULL DEFAULT 'en',
    hits                INT NOT NULL DEFAULT 0,
    created_at          TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    expires_at          TIMESTAMPTZ NOT NULL DEFAULT (NOW() + INTERVAL '14 days')
);

-- Triggers -------------------------------------------------------------------

DROP TRIGGER IF EXISTS trg_profiles_updated ON profiles;
CREATE TRIGGER trg_profiles_updated BEFORE UPDATE ON profiles
    FOR EACH ROW EXECUTE FUNCTION set_updated_at();

DROP TRIGGER IF EXISTS trg_documents_updated ON documents;
CREATE TRIGGER trg_documents_updated BEFORE UPDATE ON documents
    FOR EACH ROW EXECUTE FUNCTION set_updated_at();

DROP TRIGGER IF EXISTS trg_sessions_updated ON chat_sessions;
CREATE TRIGGER trg_sessions_updated BEFORE UPDATE ON chat_sessions
    FOR EACH ROW EXECUTE FUNCTION set_updated_at();
