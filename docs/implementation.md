# UniVerse RAG — Feature Audit & Final Implementation Plan (`v2.0`)

> **Companion to:** [`architecture.md`](architecture.md)
> **Purpose:** Complete ground-truth audit of the existing codebase (every working, partial, broken, and missing feature) followed by the exact phased implementation plan to upgrade UniVerse RAG to `v2.0`.

---

## 1. Exhaustive Feature-by-Feature Codebase Audit

Every feature previously described or specified in `README.md`, `docs/prd.md`, and `HANDOFF.md` was verified line-by-line against the actual source files and local Python/Node environment.

### 1.1 Feature Reality Matrix

| # | Core Feature | Current State | Verified Findings & Exact Gaps |
| :-: | :--- | :---: | :--- |
| **1** | **Auth & 4-Role RBAC** | 🟡 **Partial** | **Works:** Self-hosted bcrypt + HS256 JWT httpOnly cookie (`auth.py`), DB-backed `get_active_user` + `require_roles` (`deps.py`), student auto-active & teacher/staff pending approval.<br>**Broken / Missing:**<br>• No startup guard against default 18-byte `JWT_SECRET="change-me-dev-only"` in prod (`config.py:43`).<br>• No rate limiting; login skips bcrypt on unknown email (timing oracle, `auth.py:108`).<br>• `PENDING` users receive a live JWT cookie on login/register (`auth.py:94,119`), leaving `/dashboard` at a 403 dead-end.<br>• `STUDENT` can list & download `ARCHIVED`/`PROCESSING`/`FAILED` documents (`documents.py:54-100,245-274`).<br>• Register UI omits department/batch/semester; demo passwords (`Admin@12345`) are hardcoded unconditionally in client bundle (`login/page.tsx:13-18`). |
| **2** | **All-Role Upload & Rich Categorization** | 🔴 **Missing / Broken** | **Works:** Single-file upload by `ADMIN`/`TEACHER`/`STAFF` with leaf category dropdown + SHA-256 duplicate check (`documents.py`).<br>**Broken / Missing:**<br>• `STUDENT` upload is blocked in DB (`0002_tables.sql:65`) and API (`deps.py:91`).<br>• No `document_kind` taxonomy, no tags, no trust tier (`OFFICIAL` vs `COMMUNITY`), no moderation queue (`PENDING_REVIEW`).<br>• No AI auto-categorization (`POST /documents/analyze`).<br>• No multi-file upload UI (despite `MAX_FILES_PER_REQUEST=10` in config).<br>• **`PATCH /documents/{id}` RBAC & Sync Bug (`documents.py:277-313`):** Never checks `allowed_upload_roles`/`is_active` when changing `category_id`, never updates denormalized `document_chunks`, and crashes `500` on explicit `null` fields. |
| **3** | **Multi-Format Bilingual Document Processing** | 🔴 **Broken for Scans/Images; Limited Formats** | **Works:** Digital UTF-8 `.txt`, clean `.docx` body + tables, clean English `.pdf` text.<br>**Broken / Missing:**<br>• **Uploaded images NEVER trigger Vision LLM (`pipeline.py:312-319`):** `extract_image()` sets `method="tesseract"|"easyocr"`, so `pending` is empty and `_ocr_pages()` returns early before the Vision block!<br>• **Local OCR is completely unusable out of the box:** `tesseract` binary is not installed, `easyocr` is not installed, and **`pytesseract` is missing from both `requirements.txt` and `requirements-ml.txt`** despite `ocr.py:64` importing it!<br>• **Blocks FastAPI event loop (`pipeline.py:155`):** `extract()` runs synchronously without `asyncio.to_thread`.<br>• **PDF tables discarded (`extract.py:174`):** Runs expensive `page.find_tables()` and throws away the result, extracting raw flat text instead of Markdown tables (`pymupdf4llm` is installed but unused!).<br>• **Legacy Bijoy / broken-CMap Bengali PDFs silently corrupt the index:** Pass `len(text) >= 30` and embed mojibake gibberish.<br>• **Missing formats:** No `PPTX`, `XLSX`, `CSV`, `MD`, `HTML`, `TIFF`, `BMP`, `HEIC`; DOCX ignores headers/footers & embedded images and imports unused `markdownify` (`extract.py:74`).<br>• **Chunker bugs (`chunker.py:160,200-215`):** Never splits paragraphs larger than `CHUNK_TOKENS`; resets `section_title` on every page break.<br>• **Worker reliability (`pipeline.py:389-420`, `main.py:29`):** Crashed `RUNNING` jobs remain stuck forever; `WORKER_POLL_SECONDS` is ignored; `ocr.py` runs Tesseract twice per image and lacks a lock on EasyOCR. |
| **4** | **Document Versioning & Expiry** | 🟡 **Half Built** | **Works:** SQL `expires_at >= CURRENT_DATE` filter works.<br>**Broken / Missing:**<br>• Upload modal (`upload-dialog.tsx`) has **no inputs** for `effective_from`, `expires_at`, or `supersedes_doc_id`.<br>• `supersedes_doc_id` archives the old doc *before* the new doc finishes ingesting (`documents.py:201-206`) — if ingestion fails, both versions are gone.<br>• `effective_from` is never returned by `hybrid_category_rag_search` or passed to LLM synthesis for conflict resolution.<br>• Dashboard has **no UI** to view, archive, restore, edit, delete, or retry failed documents. |
| **5** | **Bilingual Hybrid Search, Reranking & Gate** | 🟡 **Working on 18 Demo Docs; Silent Bugs** | **Works:** Local Qwen3 ONNX embeddings + BGE-M3 ONNX reranker + SQL RRF + small-talk short-circuit.<br>**Broken / Missing:**<br>• **Confirmed live bug (`language.py:18-57`):** Plain English queries (`"What is the CSE semester fee?"`, `"When is the class routine?"`, `"Where do I get the admission form?"`) are misclassified as `"banglish"` → forces Bengali answers and wastes expansion calls!<br>• **Dead code (`graph.py:186-195`):** Dense top-3 force-inclusion loop breaks at `len(shortlist) >= 6` before ever reading `dense_sorted[:3]`.<br>• **Score corruption (`graph.py:213-227`):** Promoting dense winner to `hits[0]` overwrites `top_score` with the promoted hit's lower cross-encoder score.<br>• **SQL scaling bug (`0007_dense_score.sql:39-103`):** Multi-referenced `scope` CTE materializes by default in Postgres, defeating HNSW & GIN indexes at scale; `ILIKE` doesn't escape `%`/`_`.<br>• **No Bengali↔Arabic numeral cross-matching** (`৩০১` vs `301`).<br>• **`rerank.py` lacks thread lock** on model load and latches `_failed = True` permanently. |
| **6** | **LLM Gateway & Model Selection** | 🔴 **Needs Complete Replacement** | **Current state:** Uses `litellm` (not even installed in `.venv`) with Groq/Gemini/OpenRouter. Contains 2 latent bugs: `google/gemini-2.5-flash` + `GOOGLE_API_KEY` is invalid for LiteLLM (needs `gemini/` + `GEMINI_API_KEY`), and `llm.stream()` falls through on mid-stream error, duplicating output (`llm.py:222-225`).<br>**Target:** Replace with direct async `httpx` **TokenHarbor** gateway (`https://tokenharbor.ai/v1`) supporting user-selectable `deepseek-v4.1-flash:free`, `deepseek-v4.1-flash-1017`, and `gpt-6-luna`. |
| **7** | **Streamed Chat, Citations, History & Cache** | 🟡 **Partial / Buggy** | **Works:** SSE streaming through Next proxy, session persistence, citation persistence.<br>**Broken / Missing:**<br>• **Cache invalidation bug (`0004_functions.sql:106`):** Unscoped queries (`scope_category_ids = '{}'`) are **never invalidated** on document upload; archive/delete/update/category-deactivate never invalidate cache at all.<br>• **`payload.lang` override bug (`chat.py:64,285`, `graph.py:108`):** Explicit `bn`/`en` choice is ignored by `graph.prepare()` AND causes permanent cache key mismatch.<br>• Single-turn only (no conversation memory passed to rewrite/synthesis).<br>• `chat_messages.top_score` is hardcoded `NULL` (`chat.py:144`); whitespace messages crash mid-stream (`schemas.py:261`); `/chat/query` returns `200` with fake `message_id` on error (`chat.py:462`).<br>• Inline `/documents/{id}/file` lacks `X-Content-Type-Options: nosniff` and sandbox CSP headers.<br>• Chat UI: inline `[n]` markers are not clickable, no split preview drawer, no department/kind filter, `openSession` has stale-response race & ignores saved scope/lang, `MarkdownLite` lacks tables/italics/numbered lists/code. |
| **8** | **Admin Console & Knowledge Gaps** | 🟡 **Half Wired** | **Works:** User approvals, suspend/reactivate, basic gap list, basic stats.<br>**Broken / Missing:**<br>• `TaxonomyPanel` (`apps/web/app/admin/taxonomy-panel.tsx`) is **not wired** into `admin/page.tsx`.<br>• `categories.py` crashes `500` on explicit `null` updates and allows active children under inactive parents (promoting orphans to root).<br>• No `/admin` link on Dashboard; hidden on mobile in Chat.<br>• No Document Moderation tab for student uploads; `resolved_by_doc_id` never written; multi-category gaps drop `category_id`; invalid `?status=`/`?role=` query params crash `500`; `/admin/stats` omits `embedding_quality` & failed docs. |
| **9** | **Frontend Polish, Motion & Hygiene** | 🔴 **Needs Redesign & Cleanup** | **Issues:** Barebones utility styling; zero smooth transitions; `<details>` scope dropdown; `window.confirm()` popups; **`UploadDialog` polling leak** continues up to 4 min after dialog closes (`upload-dialog.tsx:46,131`); zero unit tests; zero git commits; 1.17 GB dead model caches (`jina`, `minilm`) in `models/fastembed/`; dangerous obsolete `all.py` at repo root; `config.py` `.env.local` override order inverted; `/health` returns `200` when DB is down and reports `"auto"` instead of resolved `backend()`. |

---

## 2. Database Migration Plan (`0009` → `0011`)

All schema changes are strictly additive, idempotent SQL migrations applied via `python apps/api/scripts/db.py migrate`.

### Migration `0009_search_and_cache_v2.sql`
1. **Bengali↔Arabic Numeral Normalizer SQL Function:**
   ```sql
   CREATE OR REPLACE FUNCTION bilingual_fts_text(src TEXT) RETURNS TEXT
   LANGUAGE sql IMMUTABLE STRICT AS $$
       SELECT src || ' ' || translate(src, '০১২৩৪৫৬৭৮৯', '0123456789');
   $$;
   ```
   - Update `document_chunks.fts_tokens` (or add a functional GIN index on `to_tsvector('simple', bilingual_fts_text(content_markdown))`) so `সিএসই ৩০১` matches `CSE 301` in both directions.
2. **Fix `invalidate_query_cache(p_category_ids UUID[])`:**
   ```sql
   DELETE FROM query_cache qc
   WHERE qc.scope_category_ids && p_category_ids
      OR cardinality(qc.scope_category_ids) = 0
      OR cardinality(p_category_ids) = 0
   ```
3. **Fix & Upgrade `hybrid_category_rag_search`:**
   - Replace materialized multi-use `scope` CTE with `NOT MATERIALIZED` / inlined predicates so PostgreSQL uses `idx_chunks_embedding_hnsw` and GIN indexes.
   - Escape `%`, `_`, `\` in `ILIKE` and skip `ILIKE` when `btrim(query_text) = ''`.
   - Enforce `d.status = 'ACTIVE' AND d.review_status = 'APPROVED' AND (d.expires_at IS NULL OR d.expires_at >= CURRENT_DATE) AND d.effective_from <= CURRENT_DATE`.
   - Add optional filters: `filter_document_kinds document_kind[] DEFAULT NULL` and `include_community BOOLEAN DEFAULT TRUE`.
   - Return `effective_from`, `document_kind`, `trust_level`, `uploader_role` alongside existing columns.

### Migration `0010_universal_uploads_and_categorization.sql`
1. **Extend `file_format` enum** (`ADD VALUE IF NOT EXISTS`):
   `'PPTX'`, `'XLSX'`, `'CSV'`, `'MD'`, `'HTML'`, `'JSON'`, `'IMAGE_TIFF'`, `'IMAGE_BMP'`, `'IMAGE_HEIC'`.
2. **Create new enums:**
   - `document_kind`: `'OFFICIAL_NOTICE'`, `'EXAM_SCHEDULE'`, `'CLASS_ROUTINE'`, `'SYLLABUS_CURRICULUM'`, `'FEE_POLICY'`, `'SCHOLARSHIP_CIRCULAR'`, `'ADMIN_SOP'`, `'FORM_TEMPLATE'`, `'PAST_PAPER'`, `'LECTURE_NOTE'`, `'LAB_MANUAL'`, `'CAMPUS_GUIDE'`, `'OTHER'`.
   - `trust_level`: `'OFFICIAL'`, `'COMMUNITY'`.
   - `review_status`: `'APPROVED'`, `'PENDING_REVIEW'`, `'REJECTED'`.
3. **Update `documents` table:**
   - Drop restrictive `CHECK (uploader_role IN ('ADMIN','TEACHER','STAFF'))` so `STUDENT` can upload.
   - Add columns:
     - `document_kind document_kind NOT NULL DEFAULT 'OTHER'`
     - `trust_level trust_level NOT NULL DEFAULT 'OFFICIAL'`
     - `review_status review_status NOT NULL DEFAULT 'APPROVED'`
     - `extraction_mode VARCHAR(20) NOT NULL DEFAULT 'standard' CHECK (extraction_mode IN ('standard', 'accurate'))`
     - `tags TEXT[] NOT NULL DEFAULT '{}'`
     - `reviewed_by UUID REFERENCES profiles(id) ON DELETE SET NULL`
     - `reviewed_at TIMESTAMPTZ`
     - `review_note TEXT`
   - Replace global `uq_documents_hash` with a partial unique index:
     `CREATE UNIQUE INDEX uq_documents_active_hash ON documents (content_hash) WHERE status IN ('PROCESSING', 'ACTIVE');` (so failed/archived docs never permanently block re-uploads!).
   - Add composite index `idx_docs_review_queue ON documents (review_status, created_at DESC) WHERE review_status = 'PENDING_REVIEW'`.
4. **Update `ingest_jobs` table:**
   - Add `heartbeat_at TIMESTAMPTZ` for crash-safe stale-job recovery.
5. **Seed `study-hub` Student-Uploadable Categories (idempotent):**
   - Parent `study-hub` (*Study Hub & Peer Resources* / *স্টাডি হাব ও শিক্ষার্থী রিসোর্স*, `allowed_upload_roles = '{ADMIN,TEACHER,STAFF,STUDENT}'`).
   - Children: `lecture-notes`, `lab-guides`, `shared-past-papers`, `student-guides`.

### Migration `0011_model_selection_and_gaps.sql`
1. `ALTER TABLE chat_sessions ADD COLUMN IF NOT EXISTS selected_model VARCHAR(120) NOT NULL DEFAULT 'deepseek-v4.1-flash:free';`
2. `ALTER TABLE query_cache ADD COLUMN IF NOT EXISTS model_id VARCHAR(120) NOT NULL DEFAULT 'extractive';`
3. `ALTER TABLE knowledge_gaps ADD COLUMN IF NOT EXISTS category_ids UUID[] NOT NULL DEFAULT '{}';` (preserves multi-category scope instead of dropping it to `NULL`).

---

## 3. Phased Execution Plan

We will execute this in **7 structured, testable phases**, verifying every phase before advancing to the next.

### Phase 0 — Hygiene, Environment & Test Harness
**Goal:** Clean foundation, safe config, and fast automated unit testing before modifying core logic.

- [ ] **0.1 Environment & Config ([config.py](file:///d:/Varsity%20Project/apps/api/app/config.py), [.env.example](file:///d:/Varsity%20Project/.env.example)):**
  - Add `TOKENHARBOR_API_KEY`, `TOKENHARBOR_BASE_URL=https://tokenharbor.ai/v1`, `DEFAULT_CHAT_MODEL=deepseek-v4.1-flash:free`, `FAST_MODEL=deepseek-v4.1-flash:free`, `VISION_MODEL=gpt-6-luna`.
  - Fix `env_file=(REPO_ROOT / ".env", REPO_ROOT / ".env.local")` so `.env.local` properly overrides `.env`.
  - Add startup assertion in `main.py` refusing to boot in non-local `APP_ENV` if `JWT_SECRET` is weak (`< 32` bytes) or equals `"change-me-dev-only"`.
  - Fix `main.py` to pass `poll_seconds=settings.worker_poll_seconds` to `worker_loop` and update root metadata.
  - Fix `health.py`: return HTTP `503` when DB is down, report resolved `embedding.backend()` & `embedding.model_name()`, report TokenHarbor availability, hide raw `database_error` when `not settings.is_local`.
- [ ] **0.2 Dependencies ([requirements.txt](file:///d:/Varsity%20Project/apps/api/requirements.txt)):**
  - Add `python-pptx>=1.0`, `openpyxl>=3.1`, `beautifulsoup4>=4.12`, `pillow-heif>=0.18`, `pytesseract>=0.3.10`, `rapidocr-onnxruntime>=1.4` (CPU ONNX OCR with zero system binaries!), `pytest>=8.3`, `pytest-asyncio>=0.24`.
- [ ] **0.3 Repo Cleanup:**
  - Remove or archive obsolete `all.py` (with user confirmation), prune unused `jina-reranker` & `ms-marco-MiniLM` caches from `models/fastembed/` (~1.17 GB recovered), create `apps/api/tests/` directory.

---

### Phase 1 — TokenHarbor LLM Gateway & Multi-Model Selector
**Goal:** Zero-bloat, rock-solid TokenHarbor OpenAI-compatible client with user model selection, streaming safety, and vision support.

- [ ] **1.1 Model Catalog (`apps/api/app/rag/models.py`):**
  - Define immutable catalog for:
    - `deepseek-v4.1-flash:free` (default, `tier="free"`, badge `"Fast · Free"`)
    - `deepseek-v4.1-flash-1017` (`tier="balanced"`, badge `"Balanced"`)
    - `gpt-6-luna` (`tier="flagship"`, `supports_vision=True`, badge `"Flagship · Vision"`)
  - Validation helper `resolve_chat_model(requested: str | None) -> ModelSpec` (rejects unknown IDs with `422`).
- [ ] **1.2 Direct Async `httpx` Gateway ([llm.py](file:///d:/Varsity%20Project/apps/api/app/rag/llm.py)):**
  - Shared `httpx.AsyncClient` lifecycle (`close_client()` in `main.py` lifespan) targeting `{TOKENHARBOR_BASE_URL}/chat/completions`.
  - `complete(messages, *, model, temperature, max_tokens, response_format=None, timeout)` with retry + jittered backoff on `429`/`502`/`503`/`504` and ordered fallback across the 3 models.
  - `stream(messages, *, model, temperature, max_tokens, timeout)` parsing OpenAI SSE frames (`data: {...}` / `data: [DONE]`). **Mid-stream invariant:** if `started` is `True` when a stream fails, immediately raise `LLMError` without retrying another model!
  - `vision_transcribe(image_bytes, *, mime="image/png", page_hint="")` sending high-detail image + strict verbatim Bengali/English GFM transcription prompt to `VISION_MODEL` (`gpt-6-luna`), guarded by `asyncio.Semaphore(3)`.
  - `classify_json(messages)` for fast structured upload categorization.
- [ ] **1.3 Chat Model Endpoint ([chat.py](file:///d:/Varsity%20Project/apps/api/app/routers/chat.py), [schemas.py](file:///d:/Varsity%20Project/apps/api/app/schemas.py)):**
  - Add `GET /chat/models` returning `{default_model, available, models: [...]}`.
  - Add `model: str | None = None` to `ChatRequest`, persist on `chat_sessions.selected_model`, return `selected_model` on `ChatSessionOut`, and include `model_id` in `query_cache` keys.
- [ ] **1.4 Unit Tests (`tests/test_llm.py`):** Mock `httpx` transport to verify model allowlist, fallback ordering, mid-stream no-duplication guarantee, and extractive fallback.

---

### Phase 2 — High-Accuracy Universal Bilingual Ingestion Pipeline (`Ingestion v2`)
**Goal:** Turn any university file (PDF, Bijoy PDF, scan, phone photo, DOCX, PPTX, XLSX/CSV, HTML/MD/TXT) in Bengali or English into clean, table-preserved, contextualized chunks with near-100% fidelity.

- [ ] **2.1 Security & Universal Sniffer ([detect.py](file:///d:/Varsity%20Project/apps/api/app/ingestion/detect.py)):**
  - Support all 15 extensions/formats (`PDF`, `DOCX`, `PPTX`, `XLSX`, `CSV`, `TXT`, `MD`, `HTML`, `JSON`, `IMAGE_JPG`, `IMAGE_PNG`, `IMAGE_WEBP`, `IMAGE_TIFF`, `IMAGE_BMP`, `IMAGE_HEIC`).
  - Validate magic bytes for containers (including ZIP internal entries: verify `word/document.xml` for DOCX, `ppt/presentation.xml` for PPTX, `xl/workbook.xml` for XLSX!), reject NUL bytes / non-UTF text in `.txt`/`.csv`/`.md`/`.html`, and enforce zip-bomb / max-decompressed-size & max-page caps.
- [ ] **2.2 Bengali Script & Bijoy Health Gate (`apps/api/app/ingestion/script_health.py`):**
  - Inspect PDF embedded fonts (`page.get_fonts()`) for Bijoy/ANSI families (`Sutonny`, `Bijoy`, `Tonny`, `Boishakhi`, `AdorshoLipi` broken maps).
  - Score extracted text for `\ufffd`, PUA chars (`\uE000-\uF8FF`), broken Bengali vowel/hasanta sequences, and abnormal Latin-punctuation ratios.
  - Detect high-area embedded raster images on PDF pages (`image_area / page_area > 0.35`).
  - Output `PageHealth(healthy: bool, reason: str, is_bijoy: bool, has_bengali: bool, score: float)` driving the digital vs. visual routing decision.
- [ ] **2.3 Multi-Format Layout Extractors ([extract.py](file:///d:/Varsity%20Project/apps/api/app/ingestion/extract.py)):**
  - **PDF:** Clean pages via `pymupdf4llm` (preserving headings, reading order, and GFM tables) with PyMuPDF `find_tables()` fallback; unhealthy/scanned/Bijoy pages rendered at **300 DPI PNG** as `method="pending-visual"`.
  - **DOCX:** Extract body paragraphs + headings + merged-cell Markdown tables + **headers & footers** + **embedded images** (`word/media/*` emitted as visual sub-pages!). Remove unused `markdownify` import from `extract_docx`.
  - **PPTX:** Per-slide extraction (slide title, shapes, tables, speaker notes, embedded images) preserving slide numbers as `page_number`.
  - **XLSX / CSV:** Per-sheet GFM tables (`openpyxl` `data_only=True`), clean empty-row trimming, automatic header detection.
  - **HTML / MD / TXT / JSON:** Clean semantic Markdown conversion (`BeautifulSoup` stripping script/style/nav + `markdownify` for HTML).
  - **Images:** Multi-frame TIFF support + `pillow-heif` registration for iPhone `.heic` photos; emit `method="pending-visual"` so ALL visual inputs flow cleanly through the unified OCR + Vision stage!
- [ ] **2.4 Adaptive Preprocessing, Single-Pass OCR & Unified Vision VLM ([ocr.py](file:///d:/Varsity%20Project/apps/api/app/ingestion/ocr.py)):**
  - Adaptive shadow/illumination flattening + EXIF transpose + smart resize (no noise blowup) + mild sharpening.
  - Single-pass Tesseract (`image_to_data` reconstructing reading order + mean confidence) OR `rapidocr-onnxruntime` (thread-safe locked singleton).
  - Unified `_process_visual_pages()` in `pipeline.py` that escalates **both scanned PDFs AND uploaded photos AND embedded DOCX/PPTX images** to TokenHarbor Vision (`gpt-6-luna`) whenever: `extraction_mode == "accurate"`, local OCR missing, confidence below script-aware threshold (`0.78` BN / `0.70` EN), table/complex layout detected, or Bijoy/broken-CMap PDF page.
- [ ] **2.5 Bengali Unicode Normalizer & Quality Verifier (`apps/api/app/ingestion/normalize.py`):**
  - NFC + decomposed nukta canonicalization (`ব়`→`র`, `ড়`, `ঢ়`, `য়`), strip VLM repetition loops, repair uneven GFM table row widths, compute per-page extraction quality summary stored in `documents.ocr_metadata`.
- [ ] **2.6 Contextual Hierarchical Chunker ([chunker.py](file:///d:/Varsity%20Project/apps/api/app/ingestion/chunker.py)):**
  - Persist `section_path` (`H1 > H2`) across page breaks.
  - Add recursive sentence/clause splitter (aware of Bengali dari `।`, English `. ! ?`, newlines) so oversized paragraphs never exceed `CHUNK_TOKENS`.
  - Inject deterministic **Contextual Header** (`[Document | Kind | Category | Dept | Course | Effective | Page | Section]`) for embedding & FTS indexing while keeping clean display text for snippets.
- [ ] **2.7 Crash-Safe Non-Blocking Pipeline ([pipeline.py](file:///d:/Varsity%20Project/apps/api/app/ingestion/pipeline.py)):**
  - Wrap `extract()` and `chunk_pages()` in `asyncio.to_thread(...)`.
  - Add `heartbeat_at` updates during long jobs + startup stale-job recovery reaper (`RUNNING` > 10 min → re-queue if `attempts < 3`, else `FAILED`).
  - Move `supersedes_doc_id` archiving into the **final commit transaction** after chunks succeed.
  - Honor `review_status` (`PENDING_REVIEW` stays off default search until approved, while chunks are already embedded and ready for instant activation on 1-click approval!).
- [ ] **2.8 AI Auto-Categorizer (`apps/api/app/ingestion/classify.py`):**
  - Given file bytes + filename + active taxonomy + departments, extracts lightweight page-1 preview and prompts TokenHarbor (`deepseek-v4.1-flash:free`) to suggest `title_en`, `title_bn`, `category_id`, `document_kind`, `department_id`, `course_code`, `effective_from`, `expires_at`, `tags`, and recommended `extraction_mode`.
- [ ] **2.9 Unit Tests (`tests/test_ingestion.py`):** Test magic-byte sniffing, zip-bomb/NUL rejection, Bijoy health detection, Bengali nukta normalization, oversized Bengali+English paragraph chunking, cross-page section tracking, and DOCX/PPTX/XLSX extraction.

---

### Phase 3 — All-Role Upload, Categorization, Moderation & Router Hardening
**Goal:** Complete, secure, 500-free CRUD APIs across auth, categories, documents, and admin.

- [ ] **3.1 Documents API ([documents.py](file:///d:/Varsity%20Project/apps/api/app/routers/documents.py)):**
  - Allow all active roles (`get_active_user`) on `POST /documents` and `POST /documents/analyze`.
  - Apply Trust & Moderation rules:
    - `ADMIN`/`TEACHER`/`STAFF` in allowed category → `trust_level='OFFICIAL'`, `review_status='APPROVED'`.
    - `STUDENT` in student-allowed category (`study-hub` children) → `trust_level='COMMUNITY'`, `review_status='APPROVED'`.
    - `STUDENT` in official category → `trust_level='OFFICIAL'`, `review_status='PENDING_REVIEW'` (ingested & ready, hidden from general search until approved).
  - Clean up saved disk file if DB transaction fails (fix orphan leak).
  - Add `POST /documents/{id}/retry` (uploader/admin retries a `FAILED` job).
  - Add `POST /documents/{id}/moderate` (`ADMIN`/`TEACHER`/`STAFF` approve or reject a `PENDING_REVIEW` student upload with optional `review_note`, invalidating cache on approve).
  - Fix `PATCH /documents/{id}`: enforce RBAC on `category_id`, reject explicit `null` for non-nullable columns, update `document_chunks` (`category_id`, `department_id`) inside the same transaction, and invalidate `query_cache` for both old & new categories.
  - Invalidate `query_cache` on `archive`, `restore`, `delete`, and `moderate`.
  - Enforce student visibility (`status='ACTIVE' AND review_status='APPROVED' OR uploaded_by=user.id`) on `GET /documents`, `GET /documents/{id}`, and `GET /documents/{id}/file`.
  - Add `X-Content-Type-Options: nosniff` + sandbox CSP headers on `GET /documents/{id}/file`.
  - Validate enum query params (`status`, `document_kind`, `review_status`) via Pydantic `Literal` (no 500 Postgres cast crashes).
- [ ] **3.2 Taxonomy API ([categories.py](file:///d:/Varsity%20Project/apps/api/app/routers/categories.py)):**
  - Reject explicit `null` for required fields in `CategoryUpdate`.
  - Forbid creating, moving, or reactivating a child under an inactive parent.
  - Invalidate `query_cache` when a category is deactivated.
  - Add `GET /document-kinds` returning the localized (`name_en`, `name_bn`, `description`, `icon`) document-kind catalog.
  - Wrap check-then-write mutations in transactions; fix `result == "UPDATE 0"` checks across all routers.
- [ ] **3.3 Auth & Admin Hardening ([auth.py](file:///d:/Varsity%20Project/apps/api/app/routers/auth.py), [admin.py](file:///d:/Varsity%20Project/apps/api/app/routers/admin.py)):**
  - Constant-time dummy bcrypt check on unknown login email; do not set auth cookie for `PENDING` users (return explicit `{status: "PENDING", ...}` or `403` cleanly so UI shows a dedicated pending screen).
  - Validate `department_id` before insert/update (422 instead of 500 FK error).
  - Add lightweight in-memory sliding-window rate limiter on `/auth/login`, `/auth/register`, `/documents`, `/documents/analyze`, and `/chat/stream`.
  - Update `/admin/stats` to include `pending_reviews`, `failed_documents`, and `embedding_quality` from `app_meta`.
  - Update `PATCH /admin/gaps/{gap_id}` to accept JSON body `{status, resolved_by_doc_id?}` (keeping query param fallback for backwards compatibility).

---

### Phase 4 — RAG Engine & Retrieval Correctness Fixes
**Goal:** Eliminate every retrieval, gating, caching, and language bug found in the audit.

- [ ] **4.1 Language Detector ([language.py](file:///d:/Varsity%20Project/apps/api/app/rag/language.py)):**
  - Remove pure English university words (`semester`, `fee`, `fees`, `class`, `routine`, `form`, `from`, `department`, `dept`, `teacher`, `sir`, `madam`, `student`, `admission`, `result`) from `_BANGLISH`.
  - Add unambiguous romanised Bengali vocabulary (`er`, `ta`, `te`, `tay`, `chole`, `jabe`, `dite`, `nibo`, `korle`, `korbo`, `kobe`, `kothay`, `koto`, `kivabe`, `porikkha`, `taka`, `lagbe`, `dorkar`, `shuru`, `shesh`, `bondho`, `khola`, `harano`, `harale`, etc.).
- [ ] **4.2 Retrieval, Shortlist, Rerank & Multi-Turn Graph ([search.py](file:///d:/Varsity%20Project/apps/api/app/rag/search.py), [rerank.py](file:///d:/Varsity%20Project/apps/api/app/rag/rerank.py), [graph.py](file:///d:/Varsity%20Project/apps/api/app/rag/graph.py)):**
  - Pass `document_kinds` and `include_community` through `hybrid_search` → `hybrid_category_rag_search`.
  - Fix dense top-3 force-inclusion (`dense_sorted[:3]` seeded FIRST, then fused hits up to `rerank_candidates`).
  - Fix `top_score` to always reflect true max cross-encoder score before display reordering.
  - Add `threading.Lock` around `_load()` in `rerank.py` and replace permanent `_failed` latch with a cooldown retry (e.g. 60s).
  - Honor explicit `preferred_lang` (`bn` / `en`) in `graph.prepare()` and align with cache lookup/write keys.
  - Inject last 6 conversation turns into `expand_node` (multi-turn standalone rewrite) and `compose_node` (bypass cache on follow-up turns).
  - Include `effective_from`, `document_kind`, and `trust_level` in numbered context blocks; instruct LLM to prefer newer `effective_from` official notices on conflicts and distinguish `Student Contributed` material from `Official` documents.
  - Implement genuine conditional edge in `_build_langgraph()` (`grade → compose | refuse`).
  - Persist `top_score` in `chat_messages` (`chat.py`), strip/reject whitespace-only `ChatRequest.message` (422), handle error events cleanly in `POST /chat/query`, preserve multi-category `category_ids` in `knowledge_gaps`, and sanitize SSE `error` payloads.
- [ ] **4.3 Unit Tests (`tests/test_rag.py`):** Cover English vs Banglish detection (25+ phrases), dense top-3 shortlist inclusion, `top_score` invariance, `payload.lang` override + cache key parity, and confidence gate thresholds.

---

### Phase 5 — Editorial Frontend Redesign & Smooth Motion System (`apps/web/`)
**Goal:** Transform the UI into an unmistakable, warm academic editorial studio with buttery 60fps physics animations, rich document categorization, model switching, and a split-screen citation viewer.

- [ ] **5.1 Design System & Motion Foundation:**
  - Install `motion` (`framer-motion` successor, React 19 compatible) and `lucide-react`.
  - Configure `next/font/google` in `app/layout.tsx`: `Instrument Serif`, `Plus Jakarta Sans`, `Noto Sans Bengali`, `JetBrains Mono`.
  - Build `app/globals.css`: Warm archival paper palette, hairline tokens, CSS `linear()` physics spring curves (`--ease-spring-snappy`, `--ease-spring-gentle`) with `cubic-bezier` fallbacks, native `<dialog>` & `[popover]` `@starting-style` + `transition-behavior: allow-discrete` + `overlay` rules, `overscroll-behavior: contain` modal scroll containment, and nested `@media (prefers-reduced-motion: ...)` support.
  - Create reusable `components/ui/`: `ModalDialog` (native `<dialog>` with Firefox/Safari `data-closing` + `getAnimations()` exit fallback), `PopoverPanel`, `ToastProvider` (replacing `window.confirm` & harsh banners), and `MotionPrimitives`.
- [ ] **5.2 Landing (`/`) & Auth (`/login`):**
  - Calm editorial hero with live system badge (sanitized), architectural capability showcase with subtle compositor entrance animations.
  - Refined Sign In / Register flow adding optional Department/Batch/Semester fields on registration, dedicated "Pending Admin Approval" screen (instead of an error banner), and demo quick-fill gated on `NEXT_PUBLIC_DEMO_MODE`.
- [ ] **5.3 Upload & AI Categorization Studio (`components/upload/upload-studio.tsx`):**
  - Available to **all 4 roles** (with clear authority notice for Students: *Study Hub = instant publish · Official Category = sent for Staff/Teacher approval*).
  - Multi-file drag-and-drop queue (`PDF, DOCX, PPTX, XLSX, CSV, JPG, PNG, WEBP, TIFF, HEIC, TXT, MD, HTML`) with client-side 25 MB validation.
  - Live **AI Auto-Categorize** button & automatic page-1 analysis pre-filling EN/BN titles, Category tree, visual **Document Kind** chip grid, Department, Batch, Semester, Course Code, Effective From, Expires At, Supersedes Doc picker, and Tags.
  - Extraction accuracy toggle (*Standard* vs *High Accuracy Vision AI*).
  - Smooth animated stage progress bar + **fixed polling cleanup** (abort/increment `runRef` in cleanup on close/unmount).
- [ ] **5.4 Chat Workspace (`app/chat/page.tsx` + `components/chat/`):**
  - **Model Selector Pill** powered by `GET /chat/models` (`DeepSeek Flash Free` · `DeepSeek 1017` · `GPT-6 Luna`) with smooth `layoutId` spring highlight.
  - **Scope Popover** (native popover / animated menu): 2-level Category picker + Document Kind filter + Department dropdown + *Include student contributions* toggle; restores session scope, model, and language on `openSession` with stale-request cancellation guard.
  - **Rich Safe Markdown Renderer (`MarkdownRich`):** Renders GFM tables, numbered & bullet lists, inline/fenced code, blockquotes, bold, italics, and **clickable `[n]` citation pills**.
  - **Smooth Split-Screen Citation Drawer:** Clicking any `[n]` pill or source card glides open an inline side viewer showing the exact PDF page (`#page=N`) or zoomable notice photo, document authority badge (`Official` vs `Student Contributed`), effective date, and highlighted snippet.
  - Resilient SSE parser (`lib/api.ts`) with safe JSON parsing, trailing-frame flush, and 422 validation error extraction.
- [ ] **5.5 Role Dashboard (`app/dashboard/page.tsx`):**
  - Live search bar + Category / Document Kind / Status filter chips + pagination.
  - Document action menu: Preview/Open, Edit Metadata, Archive/Restore, Retry Failed (with inline `ingest_error` popover & per-page OCR quality report), Delete (admin).
  - Prominent **Upload Document** button for all roles + **Admin Console** button for admins.
- [ ] **5.6 Admin Console (`app/admin/page.tsx` + `components/admin/`):**
  - Shared-element `layoutId` tab bar with 5 tabs:
    1. **Approvals** (Pending Teacher/Staff accounts)
    2. **Moderation** (Pending Student submissions to official categories — preview extracted text + 1-click Approve / Reject with note)
    3. **Taxonomy** (Wired & upgraded `TaxonomyPanel` supporting `STUDENT` upload role toggle)
    4. **Knowledge Gaps** (Open/All filter + link resolving document + dismiss)
    5. **Accounts** (Searchable table, suspend/reactivate)

---

### Phase 6 — End-to-End Verification, Eval & Baseline Commit
**Goal:** Prove every fix and feature works live with zero regressions.

- [ ] **6.1 Automated Unit Tests:** `pytest apps/api/tests` → **100% PASS**.
- [ ] **6.2 Database & Corpus Rebuild:** Apply migrations `0009..0011`, update `make_corpus.py` & `ingest_dir.py` (to also include `.jpg`/`.png`/`.pptx`/`.xlsx` synthetic fixtures, including a photographed/rendered Bengali notice test case!), and run `ingest_dir.py --reset`.
- [ ] **6.3 Retrieval & RAG Eval (`eval_rag.py`):** Expand from 21 to **28+ cases** verifying:
  - English university queries stay `en` (never `banglish`)
  - Bengali↔Arabic numeral cross-match (`সিএসই ৩০১` ↔ `CSE 301`)
  - Newer `effective_from` overrides older conflicting document
  - Multi-format retrieval (PDF, DOCX, PPTX, XLSX, rendered Bengali notice image)
  - Student-contributed vs Official filtering & moderation gating
- [ ] **6.4 Live End-to-End Smoke Tests:**
  - `smoke_stream.py` (TokenHarbor streaming across all 3 models, language override, multi-turn follow-up, cache isolation by model)
  - `smoke_web.py` (login, all-role upload + AI analyze + moderation, taxonomy CRUD, inline citation headers, cache invalidation on upload/archive/delete)
- [ ] **6.5 Frontend Build & Hygiene:** `pnpm --dir apps/web typecheck && pnpm --dir apps/web build` → **0 errors**, zero secret leaks in `apps/web/`, and create the clean baseline git commit on `main`.

---

## 4. Dependency Delta Summary

### Python (`apps/api/requirements.txt`)
```text
# Add to requirements.txt:
python-pptx>=1.0             # .pptx slide + speaker notes + image extraction
openpyxl>=3.1                # .xlsx spreadsheet extraction
beautifulsoup4>=4.12         # .html semantic cleanup
pillow-heif>=0.18            # iPhone .heic / .heif photo support
pytesseract>=0.3.10          # Tesseract wrapper (when binary is present)
rapidocr-onnxruntime>=1.4    # Zero-system-binary CPU ONNX local OCR
pytest>=8.3                  # Automated unit testing
pytest-asyncio>=0.24         # Async test support
```
*(No `litellm`, `torch`, or `easyocr` required for the core stack — TokenHarbor runs directly over `httpx`, embeddings/reranking/OCR run on ONNX Runtime!)*

### Web (`apps/web/package.json`)
```json
"dependencies": {
  "lucide-react": "^0.511.0",
  "motion": "^12.12.0",
  "next": "^15.5.0",
  "react": "^19.1.0",
  "react-dom": "^19.1.0"
}
```

---

## 5. Immediate Start Order

When you say **"let's start"**, we begin cleanly with **Phase 0 + Phase 1** (migrations `0009`–`0011` + TokenHarbor gateway + user-selectable 3-model catalog + unit tests), then move straight into **Phase 2** (the high-accuracy universal bilingual ingestion pipeline) — testing each phase live as we go.
