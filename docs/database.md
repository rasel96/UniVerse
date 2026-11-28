# UniVerse RAG — Database Schema & Vector Store Design

> **Status:** MVP v1 (Historical — see `supabase/migrations/0001`–`0011` for authoritative v2.1 schema including `audit_logs`, `token_version`, `document_kind`, `trust_level`, `review_status`, and `hybrid_category_rag_search` v3) · **Engine:** PostgreSQL 16 + pgvector (Docker locally, Supabase-compatible) · **Vector:** pgvector ≥ 0.7 (`halfvec` + HNSW)
> Companion: `architecture.md` §7 and §11.4 explain *why* these choices.

---

## 1. Extensions & Conventions

```sql
CREATE EXTENSION IF NOT EXISTS "pgcrypto";   -- gen_random_uuid()
CREATE EXTENSION IF NOT EXISTS "vector";     -- pgvector, >= 0.7.0 for halfvec + halfvec HNSW
CREATE EXTENSION IF NOT EXISTS "pg_trgm";    -- fuzzy match for course codes / Bengali
```

Conventions:
- All PKs are `uuid` from `gen_random_uuid()`.
- All timestamps are `timestamptz`, default `NOW()`.
- `updated_at` is maintained by a single trigger (defined once, attached per table).
- Enums are used for closed vocabularies; `varchar + CHECK` only where the vocabulary is likely to grow.
- Denormalization on `document_chunks` (`category_id`, `department_id`) is intentional: it removes a join from the hot retrieval path.

---

## 2. Entity-Relationship Diagram

```mermaid
erDiagram
    DEPARTMENTS ||--o{ PROFILES : "belongs_to"
    DEPARTMENTS ||--o{ DOCUMENTS : "scoped_to"
    PROFILES ||--o{ DOCUMENTS : "uploads"
    CATEGORIES ||--o{ CATEGORIES : "parent_of"
    CATEGORIES ||--o{ DOCUMENTS : "categorizes"
    DOCUMENTS ||--o{ DOCUMENT_CHUNKS : "split_into"
    DOCUMENTS ||--o{ INGEST_JOBS : "processed_by"
    DOCUMENTS ||--o| DOCUMENTS : "supersedes"
    PROFILES ||--o{ CHAT_SESSIONS : "initiates"
    CHAT_SESSIONS ||--o{ CHAT_MESSAGES : "contains"
    CHAT_MESSAGES ||--o{ MESSAGE_CITATIONS : "references"
    DOCUMENT_CHUNKS ||--o{ MESSAGE_CITATIONS : "cited_in"
    CATEGORIES ||--o{ KNOWLEDGE_GAPS : "missing_in"

    DEPARTMENTS {
        uuid id PK
        varchar code UK
        varchar name_en
        varchar name_bn
    }
    PROFILES {
        uuid id PK
        varchar email UK
        text password_hash
        varchar university_id UK
        user_role role
        account_status status
        uuid department_id FK
        varchar batch_session
        int current_semester
        varchar preferred_lang
    }
    CATEGORIES {
        uuid id PK
        uuid parent_id FK
        varchar slug UK
        varchar name_en
        varchar name_bn
        user_role[] allowed_upload_roles
        boolean is_active
        int display_order
    }
    DOCUMENTS {
        uuid id PK
        varchar title_en
        varchar title_bn
        uuid category_id FK
        uuid department_id FK
        uuid uploaded_by FK
        file_format file_type
        text file_url
        text content_hash
        varchar target_batch
        varchar course_code
        doc_status status
        uuid supersedes_doc_id FK
        date expires_at
        jsonb ocr_metadata
    }
    DOCUMENT_CHUNKS {
        uuid id PK
        uuid document_id FK
        uuid category_id FK
        uuid department_id FK
        int page_number
        int chunk_index
        text content_markdown
        halfvec embedding
        tsvector fts_tokens
        jsonb bbox_coords
    }
    INGEST_JOBS {
        uuid id PK
        uuid document_id FK
        job_status status
        varchar stage
        smallint progress
        text error
    }
    CHAT_SESSIONS {
        uuid id PK
        uuid user_id FK
        uuid[] selected_category_ids
        uuid scoped_department_id FK
        varchar scoped_batch
        varchar lang
    }
    CHAT_MESSAGES {
        uuid id PK
        uuid session_id FK
        varchar sender
        text content
        varchar detected_language
        int latency_ms
        varchar model_used
    }
    MESSAGE_CITATIONS {
        uuid id PK
        uuid message_id FK
        uuid chunk_id FK
        uuid document_id FK
        int page_number
        float similarity_score
    }
    KNOWLEDGE_GAPS {
        uuid id PK
        uuid user_id FK
        uuid category_id FK
        text raw_query
        text translated_query_en
        varchar status
        uuid resolved_by_doc_id FK
    }
    QUERY_CACHE {
        uuid id PK
        text cache_key UK
        text answer_markdown
        jsonb citations
        uuid[] scope_category_ids
        timestamptz expires_at
    }
```

---

## 3. DDL

### 3.1 Enums

```sql
CREATE TYPE user_role      AS ENUM ('ADMIN', 'TEACHER', 'STAFF', 'STUDENT');
CREATE TYPE account_status AS ENUM ('PENDING', 'ACTIVE', 'SUSPENDED');
CREATE TYPE file_format    AS ENUM ('PDF', 'IMAGE_JPG', 'IMAGE_PNG', 'IMAGE_WEBP', 'DOCX', 'TXT');
CREATE TYPE doc_status     AS ENUM ('PROCESSING', 'ACTIVE', 'ARCHIVED', 'FAILED');
CREATE TYPE job_status     AS ENUM ('QUEUED', 'RUNNING', 'SUCCEEDED', 'FAILED');
```

### 3.2 Departments

```sql
CREATE TABLE departments (
    id          UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    code        VARCHAR(20) UNIQUE NOT NULL,        -- 'CSE', 'EEE', 'BBA', 'REGISTRAR'
    name_en     VARCHAR(150) NOT NULL,
    name_bn     VARCHAR(150) NOT NULL,
    is_academic BOOLEAN NOT NULL DEFAULT TRUE,
    created_at  TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
```

### 3.3 Profiles (self-hosted identity)

```sql
-- Identity is self-hosted (bcrypt + JWT) so the whole stack runs without a
-- cloud auth provider. To move to Supabase Auth later: drop password_hash,
-- add REFERENCES auth.users(id), and verify the provider's JWT in deps.py.
CREATE TABLE profiles (
    id               UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    email            VARCHAR(255) UNIQUE NOT NULL,
    password_hash    TEXT NOT NULL,
    full_name        VARCHAR(150) NOT NULL,
    university_id    VARCHAR(50) UNIQUE NOT NULL,   -- Student ID or Employee ID
    role             user_role NOT NULL DEFAULT 'STUDENT',
    status           account_status NOT NULL DEFAULT 'ACTIVE',
    department_id    UUID REFERENCES departments(id) ON DELETE SET NULL,
    batch_session    VARCHAR(30),
    current_semester INT CHECK (current_semester BETWEEN 1 AND 12),
    preferred_lang   VARCHAR(5) NOT NULL DEFAULT 'en' CHECK (preferred_lang IN ('bn','en')),
    created_at       TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at       TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX idx_profiles_role_status ON profiles (role, status);
```

> **Note:** `role` and `status` are read from this table on every request — never trusted from the JWT payload. This makes admin approval instant rather than waiting for token expiry.

### 3.4 Categories (hierarchical)

```sql
CREATE TABLE categories (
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

CREATE INDEX idx_categories_parent ON categories (parent_id, display_order);
```

### 3.5 Documents

```sql
CREATE TABLE documents (
    id              UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    title_en        VARCHAR(300) NOT NULL,
    title_bn        VARCHAR(300),
    category_id     UUID NOT NULL REFERENCES categories(id) ON DELETE RESTRICT,
    department_id   UUID REFERENCES departments(id) ON DELETE SET NULL,  -- NULL = university-wide
    uploaded_by     UUID NOT NULL REFERENCES profiles(id) ON DELETE RESTRICT,
    uploader_role   user_role NOT NULL CHECK (uploader_role IN ('ADMIN','TEACHER','STAFF')),
    file_type       file_format NOT NULL,
    file_url        TEXT NOT NULL,                    -- storage object path, never a public URL
    file_size_bytes BIGINT,
    content_hash    CHAR(64) NOT NULL,                -- sha256 of original bytes
    page_count      INT NOT NULL DEFAULT 1,
    chunk_count     INT NOT NULL DEFAULT 0,
    target_batch    VARCHAR(50) NOT NULL DEFAULT 'ALL',
    target_semester INT,                              -- NULL = all semesters
    course_code     VARCHAR(30),
    status          doc_status NOT NULL DEFAULT 'PROCESSING',
    supersedes_doc_id UUID REFERENCES documents(id) ON DELETE SET NULL,
    effective_from  DATE NOT NULL DEFAULT CURRENT_DATE,
    expires_at      DATE,                             -- NULL = never expires
    ocr_metadata    JSONB NOT NULL DEFAULT '{}'::jsonb,
    ingest_error    TEXT,
    created_at      TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at      TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    CONSTRAINT uq_documents_hash UNIQUE (content_hash)
);

CREATE INDEX idx_docs_active_lookup ON documents (status, category_id, department_id, expires_at);
CREATE INDEX idx_docs_uploader      ON documents (uploaded_by, created_at DESC);
CREATE INDEX idx_docs_course_code   ON documents (course_code) WHERE course_code IS NOT NULL;
```

`uq_documents_hash` is what makes duplicate uploads a friendly error rather than a silent corpus bloat. If a legitimate re-upload of identical bytes is ever needed, delete the old row first.

### 3.6 Document Chunks (the vector store)

```sql
CREATE TABLE document_chunks (
    id               UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    document_id      UUID NOT NULL REFERENCES documents(id) ON DELETE CASCADE,
    -- Denormalized for the hot filter path
    category_id      UUID NOT NULL REFERENCES categories(id) ON DELETE CASCADE,
    department_id    UUID REFERENCES departments(id) ON DELETE SET NULL,
    page_number      INT NOT NULL DEFAULT 1,
    chunk_index      INT NOT NULL,
    section_title    VARCHAR(300),
    content_markdown TEXT NOT NULL,
    embedding        halfvec(1024) NOT NULL,          -- Qwen3-Embedding-0.6B / bge-m3, L2-normalized
    fts_tokens       TSVECTOR GENERATED ALWAYS AS
                     (to_tsvector('simple', content_markdown)) STORED,
    bbox_coords      JSONB,                           -- [{"x1":..,"y1":..,"x2":..,"y2":..}]
    created_at       TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    CONSTRAINT uq_chunk_position UNIQUE (document_id, chunk_index)
);

-- HNSW for cosine similarity (halfvec opclass requires pgvector >= 0.7)
CREATE INDEX idx_chunks_embedding_hnsw
    ON document_chunks USING hnsw (embedding halfvec_cosine_ops)
    WITH (m = 16, ef_construction = 64);

-- Lexical leg: full-text + trigram (course codes, Bengali tokens, typos)
CREATE INDEX idx_chunks_fts  ON document_chunks USING gin (fts_tokens);
CREATE INDEX idx_chunks_trgm ON document_chunks USING gin (content_markdown gin_trgm_ops);

-- Pre-filter composite
CREATE INDEX idx_chunks_cat_dept ON document_chunks (category_id, department_id);
```

Why `simple` for `to_tsvector`: Bengali has no usable Postgres stemmer. `simple` lowercases and tokenizes without stemming — correct for both Bengali and for course codes like `CSE-301`.

### 3.7 Ingest Jobs

```sql
CREATE TABLE ingest_jobs (
    id          UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    document_id UUID NOT NULL REFERENCES documents(id) ON DELETE CASCADE,
    status      job_status NOT NULL DEFAULT 'QUEUED',
    stage       VARCHAR(40),                          -- validate|extract|ocr|chunk|embed|done
    progress    SMALLINT NOT NULL DEFAULT 0 CHECK (progress BETWEEN 0 AND 100),
    attempts    SMALLINT NOT NULL DEFAULT 0,
    error       TEXT,
    started_at  TIMESTAMPTZ,
    finished_at TIMESTAMPTZ,
    created_at  TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX idx_jobs_status ON ingest_jobs (status, created_at);
CREATE INDEX idx_jobs_doc    ON ingest_jobs (document_id);
```

### 3.8 Chat

```sql
CREATE TABLE chat_sessions (
    id                   UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    user_id              UUID NOT NULL REFERENCES profiles(id) ON DELETE CASCADE,
    title                VARCHAR(200) NOT NULL DEFAULT 'New Inquiry',
    selected_category_ids UUID[] NOT NULL DEFAULT '{}',   -- empty = all categories
    scoped_department_id UUID REFERENCES departments(id) ON DELETE SET NULL,
    scoped_batch         VARCHAR(50),
    lang                 VARCHAR(5) NOT NULL DEFAULT 'auto'
                         CHECK (lang IN ('auto','bn','en')),
    created_at           TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at           TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX idx_sessions_user ON chat_sessions (user_id, updated_at DESC);

CREATE TABLE chat_messages (
    id                UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    session_id        UUID NOT NULL REFERENCES chat_sessions(id) ON DELETE CASCADE,
    sender            VARCHAR(15) NOT NULL CHECK (sender IN ('USER','ASSISTANT')),
    content           TEXT NOT NULL,
    detected_language VARCHAR(15) NOT NULL DEFAULT 'en'
                      CHECK (detected_language IN ('bn','en','banglish')),
    provider          VARCHAR(40),
    model_used        VARCHAR(120),
    verdict           VARCHAR(20),                    -- answer|borderline|gap
    top_score         DOUBLE PRECISION,
    cached            BOOLEAN NOT NULL DEFAULT FALSE,
    latency_ms        INT,
    created_at        TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX idx_messages_session ON chat_messages (session_id, created_at);

CREATE TABLE message_citations (
    id               UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    message_id       UUID NOT NULL REFERENCES chat_messages(id) ON DELETE CASCADE,
    chunk_id         UUID NOT NULL REFERENCES document_chunks(id) ON DELETE CASCADE,
    document_id      UUID NOT NULL REFERENCES documents(id) ON DELETE CASCADE,
    page_number      INT NOT NULL,
    citation_index   INT NOT NULL,                    -- the [n] shown to the user
    similarity_score DOUBLE PRECISION NOT NULL,
    CONSTRAINT uq_citation_index UNIQUE (message_id, citation_index)
);

CREATE INDEX idx_citations_message ON message_citations (message_id);
```

`chunk_id` and `document_id` both carry `ON DELETE CASCADE`, so archiving-then-deleting a document cannot leave a dangling citation.

### 3.9 Knowledge Gaps

```sql
CREATE TABLE knowledge_gaps (
    id                  UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    user_id             UUID REFERENCES profiles(id) ON DELETE SET NULL,
    category_id         UUID REFERENCES categories(id) ON DELETE SET NULL,
    department_id       UUID REFERENCES departments(id) ON DELETE SET NULL,
    raw_query           TEXT NOT NULL,
    normalized_query    TEXT,
    translated_query_en TEXT,
    detected_language   VARCHAR(15) DEFAULT 'en',
    status              VARCHAR(30) NOT NULL DEFAULT 'OPEN'
                        CHECK (status IN ('OPEN','RESOLVED_BY_UPLOAD','DISMISSED')),
    resolved_by_doc_id  UUID REFERENCES documents(id) ON DELETE SET NULL,
    created_at          TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX idx_gaps_open ON knowledge_gaps (status, category_id, created_at DESC);
```

### 3.10 Query Cache

```sql
CREATE TABLE query_cache (
    id                 UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    cache_key          TEXT UNIQUE NOT NULL,          -- sha256(mode|query|cat_ids|dept|lang)
    normalized_query   TEXT NOT NULL,
    answer_markdown    TEXT NOT NULL,
    citations          JSONB NOT NULL DEFAULT '[]'::jsonb,
    scope_category_ids UUID[] NOT NULL DEFAULT '{}',
    scope_department_id UUID REFERENCES departments(id) ON DELETE CASCADE,
    lang               VARCHAR(10) NOT NULL DEFAULT 'en',
    hits               INT NOT NULL DEFAULT 0,
    created_at         TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    expires_at         TIMESTAMPTZ NOT NULL DEFAULT (NOW() + INTERVAL '14 days')
);

CREATE INDEX idx_cache_expiry ON query_cache (expires_at);
```

### 3.11 `updated_at` trigger

```sql
CREATE OR REPLACE FUNCTION set_updated_at() RETURNS TRIGGER AS $$
BEGIN
    NEW.updated_at = NOW();
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;

CREATE TRIGGER trg_profiles_updated  BEFORE UPDATE ON profiles
    FOR EACH ROW EXECUTE FUNCTION set_updated_at();
CREATE TRIGGER trg_documents_updated BEFORE UPDATE ON documents
    FOR EACH ROW EXECUTE FUNCTION set_updated_at();
CREATE TRIGGER trg_sessions_updated  BEFORE UPDATE ON chat_sessions
    FOR EACH ROW EXECUTE FUNCTION set_updated_at();
```

---

## 4. Hybrid Search RPC (RRF)

The single retrieval entry point. Dense cosine (HNSW) + lexical (`tsvector` / trigram) fused with Reciprocal Rank Fusion. Categories default to `NULL` meaning "all".

```sql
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
    rrf_score        DOUBLE PRECISION,
    dense_score      DOUBLE PRECISION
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
     + COALESCE(1.0 / (rrf_k + kw.rank_ix), 0.0) AS rrf_score,
       COALESCE(1.0 - (sc.embedding <=> query_embedding), 0.0) AS dense_score
FROM scope sc
LEFT JOIN semantic sem ON sem.id = sc.id
LEFT JOIN keyword  kw  ON kw.id  = sc.id
WHERE sem.id IS NOT NULL OR kw.id IS NOT NULL
ORDER BY rrf_score DESC
LIMIT match_count;
$$;
```

Notes:
- `1.0 / (60 + rank)` yields a maximum of ~0.0164 per leg, so a perfect two-leg hit scores ~0.033. RRF is for **ordering**, not confidence: rank 1 is always `1/(k+1)` even when the corpus contains nothing relevant.
- `dense_score` is the cosine similarity behind the dense leg. It is returned so the Python gate can use an absolute relevance signal and a margin (`top1 - best other document`) when the cross-encoder is uncertain. Migration `0007_dense_score.sql` adds it; the return type changed, so the function is dropped and recreated.
- `WHERE sem.id IS NOT NULL OR kw.id IS NOT NULL` drops scope rows that matched neither leg; without it you would return arbitrary chunks with score 0.
- For very large corpora, replace the outer `scope` join with `FULL OUTER JOIN` over the two CTEs to avoid scanning the whole scope. At MVP scale, readability wins.
- Korean/Chinese-style tokenization issues do not apply here; Bengali is whitespace-separated.

### 4.1 Calling it safely from Python

```python
# rag/search.py — asyncpg, explicit casts, no PostgREST
rows = await conn.fetch(
    """
    SELECT * FROM hybrid_category_rag_search(
        $1::halfvec, $2::text, $3::uuid[], $4::uuid, $5::int
    )
    """,
    vec_literal,          # '[0.013,-0.44,...]' string form
    query_text,
    category_ids or None,
    department_id,
    30,
)
```

`vec_literal` is `"[" + ",".join(f"{x:.6f}" for x in vec) + "]"`. Always cast `$1::halfvec` — the driver has no native halfvec codec.

> **Do not** put `LIKE '%' || query_text || '%'` in application code string-formatted into SQL. The RPC above is parameterized; keep it that way.

---

## 5. Row Level Security

The Next.js client never talks to Postgres directly — every read and write goes through FastAPI using the service-role key. Therefore:

```sql
ALTER TABLE profiles         ENABLE ROW LEVEL SECURITY;
ALTER TABLE documents        ENABLE ROW LEVEL SECURITY;
ALTER TABLE document_chunks  ENABLE ROW LEVEL SECURITY;
ALTER TABLE chat_sessions    ENABLE ROW LEVEL SECURITY;
ALTER TABLE chat_messages    ENABLE ROW LEVEL SECURITY;
ALTER TABLE message_citations ENABLE ROW LEVEL SECURITY;
ALTER TABLE knowledge_gaps   ENABLE ROW LEVEL SECURITY;
ALTER TABLE query_cache      ENABLE ROW LEVEL SECURITY;
```

RLS is enabled with **no policies**, which denies all access to `anon` and `authenticated` roles. This is deliberate defence-in-depth: if the service-role key ever leaks into a client bundle, the anon key still cannot read student chats. FastAPI bypasses RLS because the service role has `BYPASSRLS`.

Add one exception so a signed-in user can read their own profile through Supabase directly if a future client needs it:

```sql
CREATE POLICY "profiles_self_read" ON profiles
    FOR SELECT TO authenticated
    USING (auth.uid() = id);
```

---

## 6. Storage Buckets

| Bucket | Visibility | Path convention | Max size |
| :--- | :--- | :--- | :--- |
| `documents` | **private** | `{document_id}/original.{ext}` | 25 MB |

- Public URLs are disabled. All access is via `createSignedUrl(path, 900)`.
- Path is generated server-side from the document UUID; the client never supplies a path.
- Deleting a document deletes its object via a background cleanup, not inline in the request.

---

## 7. Seeds

`scripts/seed.py` inserts:

**Departments:** `CSE`, `EEE`, `BBA`, `ENG`, `BBA→(skip)`, `REGISTRAR`, `ACCOUNTS`, `EXAM`, `LIBRARY`, `HOSTEL`.

**Categories** (6 parents + sub-categories):

| Parent slug | Upload roles | Sub-categories |
| :--- | :--- | :--- |
| `curriculum` | TEACHER | `new-curriculum`, `course-outline`, `prerequisites`, `lab-manual` |
| `notices` | TEACHER, STAFF | `class-routine`, `exam-schedule`, `room-change`, `makeup-class` |
| `fees` | STAFF | `semester-fee`, `fine-policy`, `payment-slip`, `scholarship` |
| `admin-sop` | STAFF | `transcript`, `id-card`, `semester-drop`, `medical-leave` |
| `past-papers` | TEACHER | `midterm`, `final`, `rubric`, `thesis-guideline` |
| `campus` | STAFF | `transport`, `hostel`, `library`, `holiday` |

**Users:** one `ADMIN` (active), one `TEACHER` + one `STAFF` (`PENDING`, to demo approval), 10 `STUDENT`s across departments.

Seed is idempotent (`ON CONFLICT DO NOTHING` on `slug`, `code`, `email`).

---

## 8. Migration Strategy

- All schema changes are numbered SQL files in `supabase/migrations/` (`0001_init.sql`, `0002_...`).
- Applied with `supabase db push` locally, and by CI on merge.
- **Never** hand-edit a deployed database. If you do it once during debugging, immediately write the equivalent migration and reconcile.
- Changing the embedding dimension or `halfvec` → `vector` requires a full re-embed. Keep `scripts/ingest_dir.py` able to rebuild the corpus from storage in one command.

---

## 9. Practical Constraints

| Constraint | Value | Consequence |
| :--- | :--- | :--- |
| Supabase free DB | 500 MB | `halfvec(1024)` ≈ 2 KB/chunk → ~150k chunks before pressure, minus indexes |
| HNSW build memory | roughly `rows × dims × 4` bytes | building on >200k rows may need `maintenance_work_mem` tuning |
| `ef_search` | default 40 | raise to 100 for better recall at ~2× latency |
| Connection pooling | port 6543 = transaction mode | must set `statement_cache_size=0` in asyncpg |

**Storage estimate:** 20k chunks × 2 KB ≈ 40 MB of vectors + ~40 MB of text + indexes ≈ well under 200 MB. Comfortable.
