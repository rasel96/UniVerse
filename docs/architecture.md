# UniVerse RAG — Final System Architecture (`v2.0`)

> **Status:** Final Target Architecture (supersedes MVP v1)
> **Last updated:** 2026-11-28
> **Companions:** [`implementation.md`](implementation.md) (execution plan & feature audit) · [`database.md`](database.md) (schema) · [`prd.md`](prd.md) (requirements) · [`agent.md`](agent.md) (coding rules)

---

## 1. Executive Summary

**UniVerse RAG** is a bilingual (**Bengali + English + Banglish**) university knowledge and operations platform designed to turn scattered institutional documents — digital PDFs, legacy Bijoy Bengali circulars, photographed noticeboards, Word files, lecture slides, and spreadsheets — into a **verified, page-cited conversational knowledge hub**.

Four roles participate in one unified workspace (`ADMIN`, `TEACHER`, `STAFF`, `STUDENT`):
- **All four roles can upload and categorize documents** using an AI-assisted multi-axis categorization studio, protected by an institutional **Authority & Moderation boundary** so student-contributed study materials never masquerade as official Registrar/Accounts notices.
- **Every user can choose their LLM model** from the curated **TokenHarbor** catalog (`deepseek-v4.1-flash:free`, `deepseek-v4.1-flash-1017`, `gpt-6-luna`) per session or per message.
- **High-accuracy bilingual ingestion** combines layout-aware digital extraction (`pymupdf4llm`), Bengali script-health / Bijoy detection, adaptive image preprocessing, local OCR, and **TokenHarbor Multimodal Vision VLM verification** so scanned notices, dense tables, and complex Bengali conjuncts (`যুক্তবর্ণ`) extract cleanly.
- **Grounded retrieval with honest refusals** pairs PostgreSQL `pgvector` HNSW cosine search with bilingual lexical/trigram search (including Bengali↔Arabic numeral normalization), a local multilingual cross-encoder reranker, and a calibrated confidence gate that logs unanswered questions as **knowledge gaps**.
- **Editorial, tactile frontend** built with Next.js 15, Tailwind v4, native top-layer `<dialog>` / Popover APIs, CSS `linear()` spring physics, and `motion` choreography — intentionally calm, refined, and free of generic AI-slop visuals.

---

## 2. Core Design Principles

1. **Ingestion Accuracy Is Product Quality:** Most RAG failures in Bangladeshi universities happen before embedding (garbled Bijoy fonts, crooked noticeboard photos, shattered fee tables). Every page goes through a script-health gate and automatic visual escalation when digital text or local OCR is untrustworthy.
2. **Institutional Trust Boundary:** Enabling all 4 roles (`ADMIN`, `TEACHER`, `STAFF`, `STUDENT`) to upload requires explicit provenance (`trust_level`: `OFFICIAL` vs `COMMUNITY`) and moderation (`review_status`: `APPROVED`, `PENDING_REVIEW`, `REJECTED`). Official circulars cannot be spoofed by student uploads.
3. **Single Unified Provider Gateway (`TokenHarbor`):** All LLM and Vision calls flow through one lightweight async `httpx` OpenAI-compatible client targeting `https://tokenharbor.ai/v1` — zero `litellm` bloat, full streaming cancellation control, strict allowlist validation, and deterministic extractive fallback if the API is unreachable.
4. **One Database (`PostgreSQL 16 + pgvector`):** Relational RBAC, documents, vector chunks (`halfvec(1024)`), dual-script FTS, ingestion job queue, query cache, chat history, citations, and knowledge gaps live in one transactional database.
5. **Degrade Gracefully, Never 500:** Missing local OCR binary → Vision VLM; Vision/LLM unreachable → cited extractive fallback; missing reranker → calibrated RRF gate. Every active degradation is surfaced honestly in `/health` and the UI.
6. **60fps Compositor-First UI:** Native HTML `<dialog>` and Popover APIs, GPU-only `transform`/`opacity`/`clip-path` transitions, physics-based `linear()` spring easings, and full `prefers-reduced-motion` compliance.

---

## 3. Technology Stack

| Layer | Technology | Role & Justification |
| :--- | :--- | :--- |
| **Web Frontend** | Next.js 15 (App Router), React 19, TypeScript (strict), Tailwind CSS v4 | SSR shell + same-origin `/api/*` rewrite keeping JWT cookies first-party (`SameSite=Lax`). |
| **Motion & UI Primitives** | Native `<dialog>` & Popover API + CSS `linear()` springs + `@starting-style` + `motion` (Framer Motion) + `lucide-react` | Tactile editorial UI, shared-element tab/pill morphing, smooth top-layer drawers, zero bloated component frameworks. |
| **Backend API** | FastAPI (Python 3.11+, async), Pydantic v2, `uvicorn` | Async REST + SSE streaming (`StreamingResponse`), in-process crash-safe worker loop. |
| **LLM & Vision Gateway** | **TokenHarbor API** (`https://tokenharbor.ai/v1`) via async `httpx` | User-selectable models: `deepseek-v4.1-flash:free`, `deepseek-v4.1-flash-1017`, `gpt-6-luna`. Multimodal vision transcription + auto-categorization + synthesis. |
| **Local Embeddings** | `Qwen/Qwen3-Embedding-0.6B-Q` via `fastembed` ONNX (1024-dim, int8, L2-normalized) | Zero-cost, CPU-friendly multilingual embeddings (strong Bengali/English/Banglish cross-lingual recall). |
| **Local Reranker** | `BAAI/bge-reranker-v2-m3-int8` via `fastembed` ONNX | Cross-encoder relevance scoring driving the calibrated refusal gate (`T_LOW` / `T_HIGH`). |
| **Universal Extractors** | `pymupdf` + `pymupdf4llm`, `python-docx`, `python-pptx`, `openpyxl`, `beautifulsoup4` + `markdownify`, `Pillow` + `pillow-heif` | Covers PDF, DOCX, PPTX, XLSX, CSV, TXT, MD, HTML, JSON, JPG, PNG, WEBP, BMP, TIFF, HEIC. |
| **OCR & Vision Engine** | Single-pass `pytesseract` (Tesseract 5 `ben+eng`) or `rapidocr-onnxruntime` → **TokenHarbor Vision VLM** (`gpt-6-luna`) | Local fast path for clean prints; automatic VLM escalation on low confidence, tables, Bijoy/broken fonts, or phone notice photos. |
| **Database & Vector Store** | PostgreSQL 16 + `pgvector >= 0.7` (`halfvec` HNSW) + `pg_trgm` | Single ACID store for all app state, vector search, lexical search, job queue (`SKIP LOCKED`), and answer cache. |
| **File Storage** | `LocalStorage` (dev) → Supabase Storage / S3-compatible signed URLs (prod) | Private storage behind authenticated `GET /documents/{id}/file` with `nosniff` + sandbox headers (or 900s signed URLs in prod). |
| **Auth** | Self-hosted `bcrypt` (cost 12) + HS256 JWT in `httpOnly` cookie | DB-backed role/status verification on every request so admin approvals and suspensions apply immediately. |

---

## 4. High-Level System Architecture

```mermaid
flowchart TB
    subgraph Client ["Next.js 15 Editorial Web App (:3000)"]
        UI_Chat["Chat Workspace<br/>Model Picker · Scope/Kind Filters · Split Citation Drawer"]
        UI_Upload["Upload & Categorization Studio<br/>Dropzone · AI Auto-Classify · Progress Tracker"]
        UI_Dash["Role Dashboard<br/>Document Library · Search · Archive/Manage"]
        UI_Admin["Admin Console<br/>Approvals · Doc Moderation · Taxonomy · Gaps"]
    end

    subgraph Proxy ["Same-Origin Proxy (/api/*)"]
        NextRW["Next.js Rewrite<br/>First-Party httpOnly JWT Cookie"]
    end

    subgraph API ["FastAPI Backend (:8000)"]
        AuthMW["DB-Backed Auth & RBAC<br/>ADMIN · TEACHER · STAFF · STUDENT"]
        CatAPI["Taxonomy & Kind API"]
        DocAPI["Upload, Analyze & Moderation API"]
        ChatAPI["SSE Chat & Model Catalog API"]
        AdminAPI["Admin, Moderation & Gaps API"]
        Worker["Async Crash-Safe Ingest Worker<br/>SKIP LOCKED + Heartbeat Recovery"]
    end

    subgraph Ingestion ["Universal Bilingual Ingestion Engine (v2)"]
        Detect["Format & Security Sniffer<br/>Magic Bytes · Zip-Bomb Guard"]
        Health["Script & Bijoy Health Gate<br/>Font Scan · Unicode Integrity"]
        Digital["Layout-Aware Extractors<br/>PyMuPDF4LLM · DOCX · PPTX · XLSX · HTML"]
        Visual["Image Preproc + Hybrid OCR<br/>Tesseract/RapidOCR → Vision VLM"]
        Verify["Bengali Normalizer & Quality Gate<br/>NFC · Nukta Fix · Table Repair"]
        Chunk["Contextual Chunker + Embedder<br/>Section Path · Atomic Tables · Qwen3 ONNX"]
    end

    subgraph RAG ["Bilingual Agentic RAG Pipeline"]
        ST["Small-Talk Short-Circuit"]
        Cache["Model & Scope-Aware Cache"]
        Lang["Strict BN/EN/Banglish Detector<br/>+ Explicit Lang Override"]
        Expand["Conditional Query Rewriter<br/>Multi-turn + Banglish → EN/BN"]
        Search["SQL Hybrid Search<br/>HNSW Cosine + Dual-Numeral FTS + RRF"]
        Rerank["Cross-Encoder Reranker<br/>Dense Top-3 Force-Include + Margin Rescue"]
        Gate["Calibrated Confidence Gate<br/>Grounded · Weak · No Evidence"]
    end

    subgraph External ["External API (Single Boundary)"]
        TH["TokenHarbor API<br/>https://tokenharbor.ai/v1<br/>deepseek-v4.1-flash:free · deepseek-v4.1-flash-1017 · gpt-6-luna"]
    end

    subgraph Data ["Persistence"]
        PG[("PostgreSQL 16 + pgvector<br/>Tables · halfvec HNSW · FTS · Queue · Cache")]
        FS[("Private Object Storage<br/>uploads/{doc_id}/original.{ext}")]
    end

    Client --> NextRW --> API
    DocAPI --> Detect
    DocAPI --> FS
    DocAPI --> PG
    DocAPI -. "AI Auto-Classify (Page 1)" .-> TH
    Worker --> PG
    Worker --> FS
    Worker --> Health
    Health -->|Clean Digital| Digital
    Health -->|Scan / Photo / Bijoy / Broken CMap| Visual
    Visual <-->|Low Conf / Tables / Vision Mode| TH
    Digital & Visual --> Verify --> Chunk --> PG

    ChatAPI --> ST --> Cache --> Lang --> Expand --> Search --> Rerank --> Gate
    Expand -. "Banglish / Multi-turn" .-> TH
    Gate <-->|"User-Selected Model Stream"| TH
    Gate -->|Refusal| PG
    Search <--> PG
    Cache <--> PG
```

---

## 5. TokenHarbor LLM Gateway & User Model Selection

### 5.1 Provider Specification
- **Base URL:** `https://tokenharbor.ai/v1` (configurable via `TOKENHARBOR_BASE_URL`)
- **Authentication:** `Authorization: Bearer ${TOKENHARBOR_API_KEY}`
- **Protocol:** Standard OpenAI-compatible `/chat/completions` (JSON + SSE `stream: true`, multimodal `image_url` payloads) using async `httpx.AsyncClient` with HTTP/2 connection pooling.

### 5.2 Curated Model Catalog (User-Selectable)

All authenticated users (`STUDENT`, `TEACHER`, `STAFF`, `ADMIN`) can select their preferred model in the chat composer. The backend exposes `GET /chat/models` so the UI stays strictly synchronized with server-side allowlists:

| Model ID | Display Name | Tier / Role | Capabilities | Default Usage |
| :--- | :--- | :--- | :--- | :--- |
| `deepseek-v4.1-flash:free` | **DeepSeek v4.1 Flash (Free)** | `free` / Fast default | Fast bilingual chat, zero cost | Default chat model, query normalization, borderline grading, upload auto-categorization |
| `deepseek-v4.1-flash-1017` | **DeepSeek v4.1 Flash 1017** | `balanced` | Strong bilingual reasoning & markdown tables | High-throughput user synthesis, fallback #1 |
| `gpt-6-luna` | **GPT-6 Luna** | `flagship` / Vision | Deep multi-document reasoning, conflict resolution, multimodal vision OCR | User-selected flagship synthesis, Vision OCR transcription |

### 5.3 Selection, Fallback & Mid-Stream Contract
- **Validation:** `ChatRequest.model` (optional) is validated against `ALLOWED_CHAT_MODELS`. Unknown model IDs return `422 Unprocessable Entity` (preventing arbitrary paid model injection).
- **Session Persistence:** `chat_sessions.selected_model` remembers the user's chosen model per conversation; switching mid-session updates the session and applies immediately to the next turn.
- **Fallback Ordering:** If the user selects `gpt-6-luna`, the gateway attempts:
  1. `gpt-6-luna` (with 1 transient retry on 429/5xx with jittered backoff)
  2. `deepseek-v4.1-flash-1017`
  3. `deepseek-v4.1-flash:free`
  4. **Cited Extractive Fallback** (zero-LLM, clearly badged `verdict = "extractive"`, never a 500 error).
- **Mid-Stream Safety Invariant:** Once the first token chunk (`started == True`) has been yielded to the client, a mid-stream network/provider exception **must NOT** fall through to the next model (which would concatenate two half-answers). Instead, it immediately emits a sanitized SSE `error` event and finalizes cleanly.
- **Cache Isolation:** `query_cache` keys include `model_id` (or `"extractive"`), so switching from `deepseek-v4.1-flash:free` to `gpt-6-luna` on the same question runs the chosen model rather than returning a cached answer from another model.

---

## 6. Universal Document Categorization & All-Role Upload System

Every role (`ADMIN`, `TEACHER`, `STAFF`, `STUDENT`) can upload documents, classify exactly what kind of document it is, and track ingestion live.

### 6.1 Institutional Trust & Moderation Model

Allowing students to upload study materials and notice photos without compromising official university truth requires separating **who can upload** from **what authority the document carries**:

| Uploader Role | Target Category Type | `trust_level` | Initial Post-Ingest Status | Visible in Default Search? | Citation Badge |
| :--- | :--- | :--- | :--- | :---: | :--- |
| `ADMIN` | Any active category | `OFFICIAL` | `ACTIVE` (`APPROVED`) | Yes | **Official** |
| `TEACHER` | Academic / Curriculum / Notices / Past Papers / Study Hub | `OFFICIAL` | `ACTIVE` (`APPROVED`) | Yes | **Official · Faculty** |
| `STAFF` | Fees / Admin SOPs / Notices / Campus Life | `OFFICIAL` | `ACTIVE` (`APPROVED`) | Yes | **Official · Office** |
| `STUDENT` | **Student Study Hub** (*Lecture Notes, Lab Guides, Shared Past Papers, Student Tips*) | `COMMUNITY` | `ACTIVE` (`APPROVED`) | Yes (opt-outable filter) | **Student Contributed** |
| `STUDENT` | **Official University Categories** (e.g., submitting a noticeboard photo they spotted) | `OFFICIAL` (pending) | `PENDING_REVIEW` | **No — until Teacher/Staff/Admin approves** | **Pending Review → Official** |

> **Why this works:** A student can freely upload class notes or past papers to help peers (clearly labelled *Student Contributed*), AND can snap a photo of a new physical noticeboard circular to help the university — which lands in the **Moderation Queue** for 1-click Staff/Teacher/Admin approval before entering official answers!

### 6.2 Four-Axis Document Categorization Schema

When uploading, users classify documents across four structured axes:

1. **Category & Sub-Category (`category_id`):** Two-level institutional tree (6 official parent groups + 1 new `study-hub` parent group with *Lecture Notes*, *Lab Guides*, *Shared Past Papers*, *Campus Tips*).
2. **Document Kind (`document_kind` enum):** Explicitly states *what kind of document this is*, independent of folder:
   - `OFFICIAL_NOTICE` (Official Notice / Circular)
   - `EXAM_SCHEDULE` (Exam Schedule / Seat Plan)
   - `CLASS_ROUTINE` (Class / Lab Routine)
   - `SYLLABUS_CURRICULUM` (Curriculum / Course Outline)
   - `FEE_POLICY` (Fee Structure / Fine / Payment Policy)
   - `SCHOLARSHIP_CIRCULAR` (Scholarship / Waiver / Stipend)
   - `ADMIN_SOP` (Administrative Procedure / Rulebook)
   - `FORM_TEMPLATE` (Application Form / Template)
   - `PAST_PAPER` (Midterm / Final Question Paper / Rubric)
   - `LECTURE_NOTE` (Lecture Slides / Class Notes)
   - `LAB_MANUAL` (Lab Manual / Assignment Guide)
   - `CAMPUS_GUIDE` (Library / Hostel / Transport / Holiday Guide)
   - `OTHER` (General Reference)
3. **Institutional Scope & Lifecycle:**
   - `department_id` (Specific Department or *University-wide*)
   - `target_batch` (e.g. `2023-24` or `ALL`), `target_semester` (`1–12` or `ALL`), `course_code` (e.g. `CSE-301`)
   - `effective_from` (used to resolve cross-document conflicts — e.g. newer room change overriding older exam schedule)
   - `expires_at` (automatically excluded from retrieval past expiry date)
   - `supersedes_doc_id` (older document is archived **atomically only after** the new version succeeds ingestion!)
4. **Freeform Tags (`tags TEXT[]`):** Up to 10 normalized bilingual tags (e.g., `["spring-2026", "room-change", "final-exam"]`).

### 6.3 AI-Assisted Pre-Upload Auto-Categorization (`POST /documents/analyze`)
1. User drops 1–10 files into the Upload Studio.
2. Client sends a lightweight preview request to `POST /documents/analyze` (or auto-triggers on file drop).
3. Server extracts up to ~2,000 characters from page 1 (or thumbnail image if photo/scan) and calls TokenHarbor (`deepseek-v4.1-flash:free`, JSON mode, 8s timeout) with the active category list, department codes, and `document_kind` vocabulary.
4. Returns pre-filled suggestions (`title_en`, `title_bn`, `category_id`, `document_kind`, `department_id`, `course_code`, `effective_from`, `expires_at`, `tags`, `detected_script`, `recommended_extraction_mode`) — uploader confirms or tweaks in 1 click. If TokenHarbor is offline, falls back cleanly to filename/extension heuristics.

---

## 7. High-Accuracy Universal Bilingual Document Processing Pipeline (`Ingestion v2`)

This pipeline is engineered for **near-100% extraction fidelity across messy real-world Bangladeshi university documents** (English, Bengali Unicode, legacy Bijoy/SutonnyMJ PDFs, angled mobile photos, multi-column fee tables, slides, and spreadsheets).

```mermaid
flowchart LR
    File["Uploaded File<br/>PDF · DOCX · PPTX · XLSX · CSV<br/>JPG · PNG · WEBP · TIFF · HEIC<br/>TXT · MD · HTML"] --> S1

    subgraph S1 ["Stage 1: Intake & Security Guard"]
        Sniff["Extension + Magic Bytes<br/>UTF-8 / NUL Check · Zip-Bomb Guard<br/>SHA-256 Dedupe (Active/Proc)"]
    end

    S1 --> S2

    subgraph S2 ["Stage 2: Per-Page / Per-Unit Extraction Router"]
        direction TB
        PDF_Inspect["PDF Page Inspector<br/>Font Scan (Bijoy/ANSI) · Char Count<br/>Unicode Integrity · Embedded Image Area"]
        Digital_PDF["Clean Digital PDF<br/>PyMuPDF4LLM Layout + GFM Tables"]
        Office["Office & Structured<br/>DOCX (body+hdr+ftr+imgs)<br/>PPTX (slides+notes+imgs)<br/>XLSX/CSV (GFM sheets)<br/>HTML/MD/TXT"]
        Visual_Route["Visual / Scan / Photo / Bijoy Route<br/>300 DPI Render + Adaptive Preproc"]
    end

    PDF_Inspect -->|"Healthy Unicode Text"| Digital_PDF
    PDF_Inspect -->|"Scan / Bijoy / Garbled / Complex Table / Image >35%"| Visual_Route

    Visual_Route --> S3

    subgraph S3 ["Stage 3: Hybrid OCR + Vision VLM"]
        LocalOCR["Fast Local OCR (Optional)<br/>Single-Pass Tesseract ben+eng<br/>or RapidOCR"]
        VLM["TokenHarbor Vision VLM (gpt-6-luna)<br/>Verbatim BN+EN Markdown + GFM Tables<br/>Bounded Semaphore(3) + Backoff"]
        LocalOCR -->|"Conf < 0.78 BN / < 0.70 EN<br/>or Table / Uninstalled / Max-Accuracy"| VLM
    end

    Digital_PDF & Office & LocalOCR & VLM --> S4

    subgraph S4 ["Stage 4: Post-Processing & Quality Gate"]
        Norm["Bengali Unicode Canonicalizer<br/>NFC · Nukta/Matra Fix · Loop Strip<br/>GFM Table Validator · Quality Score"]
    end

    S4 --> S5

    subgraph S5 ["Stage 5: Contextual Chunking & Dual Indexing"]
        Chunker["Hierarchical Chunker (550 tok / 90 overlap)<br/>Cross-Page Section Path · Atomic Tables<br/>Recursive Sentence Split (English + Bengali '।')"]
        Prefix["Contextual Header Injection<br/>Doc · Kind · Cat · Dept · Course · Effective Date"]
        Embed["Batch Embed (Qwen3-0.6B ONNX, off-loop)<br/>+ Dual-Numeral FTS ('৩০১' ↔ '301')"]
        Commit["Single ACID Transaction<br/>Chunks + ACTIVE/PENDING_REVIEW +<br/>Atomic Supersede + Cache Invalidation"]
    end

    Norm --> Chunker --> Prefix --> Embed --> Commit
```

### 7.1 Format Coverage Matrix

| Format Group | Extensions | Extractor Strategy | Page Citation Mapping |
| :--- | :--- | :--- | :--- |
| **PDF (Digital Unicode)** | `.pdf` | `pymupdf4llm.to_markdown(page_chunks=True)` preserving reading order, headings, and GFM tables. | Exact PDF page (`#page=N`) |
| **PDF (Scanned / Bijoy / Broken CMap)** | `.pdf` | Automatically detected by Font + Unicode Health Gate → rendered at **300 DPI PNG** → Hybrid OCR / TokenHarbor Vision VLM. | Exact PDF page (`#page=N`) |
| **Images & Mobile Photos** | `.jpg`, `.jpeg`, `.png`, `.webp`, `.bmp`, `.tif`, `.tiff`, `.heic`, `.heif` | `Pillow` (+ `pillow-heif`), multi-frame TIFF iteration, EXIF auto-rotate, illumination flattening → Local OCR → Vision VLM escalation. | Frame number (`1` for single photo, `1..N` for multi-page TIFF) |
| **Word Documents** | `.docx` | `python-docx` walking body **plus headers & footers** in document order, converting merged tables to GFM Markdown, and extracting **embedded images** (`word/media/*`) through Stage 3 OCR/VLM! | Logical page/section (`1` or page-break split) |
| **PowerPoint Slides** | `.pptx` | `python-pptx` extracting slide title, text frames, tables, speaker notes, and embedded diagram images per slide. | Slide number (`#page=SlideN`) |
| **Spreadsheets** | `.xlsx`, `.csv` | `openpyxl` (`data_only=True`) / `csv`: per-sheet Markdown tables with automatic header detection and row-group splitting with repeated headers. | Sheet index (`1..N`) |
| **Plain & Rich Text** | `.txt`, `.md`, `.html`, `.htm`, `.json` | Multi-encoding decode (`utf-8-sig`, `utf-8`, `utf-16`, `cp1252`), HTML cleaned via `BeautifulSoup` (strip `<script>/<style>/<nav>`) → `markdownify`. | Page `1` |

### 7.2 Why This Achieves Near-100% Accuracy on Bengali + English Documents

1. **Legacy Bijoy / Broken-CMap Detection (Eliminates Silent Gibberish):**
   - Many Bangladeshi university PDFs are exported from Bijoy Bayanno (`SutonnyMJ`, `SutonnyOMJ`) or broken-CMap Bangla fonts where `page.get_text()` returns 500+ characters of mojibake (`evsjv‡` / `\ufffd` / Private Use Area `\uE000-\uF8FF`).
   - `script_health.py` scores every digital PDF page on:
     1. **Font audit:** checks `page.get_fonts()` against known ANSI/Bijoy font patterns.
     2. **Unicode sanity:** flags `\ufffd`, PUA codepoints, orphaned Bengali dependent vowel signs (`কার`), or high density of extended-Latin garbage (`‡`, `†`, `©`, `ª`, `ï`, `æ`).
     3. **Visual density check:** if embedded raster images cover >35% of the page area alongside little text (e.g., a notice whose fee table was pasted as a screenshot!), renders the page for visual extraction.
   - Any failing page is rendered at 300 DPI and read visually — completely bypassing corrupt font encodings!

2. **Adaptive Photo Preprocessing (`ocr.py`):**
   - Phone noticeboard photos suffer from skew, harsh shadows, low contrast, and EXIF rotation.
   - Preprocessing applies: `ImageOps.exif_transpose()` → border-safe resize (longest edge capped at `2048px` for VLM / minimum `1200px` width for local OCR) → background illumination normalization (morphological/box-blur division so shadows vanish without destroying thin Bengali `মাত্রা` strokes) → mild sharpening.

3. **Unified Hybrid OCR + TokenHarbor Vision VLM:**
   - **Fixes the MVP bug** where uploaded images skipped Vision escalation entirely: ALL visual inputs (scanned PDF pages, Bijoy pages, uploaded photos, embedded DOCX/PPTX images) flow through one unified `_extract_visual_pages()` stage.
   - **Single-pass Tesseract** (`image_to_data` only — reconstructing layout lines + confidence in one pass instead of running Tesseract twice) or **`rapidocr-onnxruntime`** (pip-only ONNX OCR, zero system binary needed!) serves as the fast Tier-1 path.
   - **Automatic Vision VLM Escalation (`gpt-6-luna` via TokenHarbor):** Triggers whenever:
     - Extraction mode is `accurate` (user toggle for critical fee tables/notices), OR
     - Local OCR is unavailable, OR
     - Confidence `< 0.78` (for Bengali/mixed script) or `< 0.70` (for English), OR
     - Text fails Bengali Unicode health check or contains mangled table rows.
   - **Strict Verbatim Vision Prompt:** Instructs the VLM to transcribe **100% verbatim** in GitHub-Flavored Markdown (preserving Bengali spelling, conjuncts, tables, headers, notice numbers, dates, signatures/seals as `[Seal: ...]`, never summarizing or translating).

4. **Bengali Unicode Canonicalization & Automated Sanity Gate:**
   - Applies Unicode `NFC`, normalizes decomposed nukta characters (`ব\u09bc` → `র`, `ড\u09bc` → `ড়`, `ঢ\u09bc` → `ঢ়`, `য\u09bc` → `য়`), repairs stray zero-width characters, validates Markdown table column alignment, and rejects hallucinated VLM repetition loops (`n-gram` repetition detector).
   - Stores rich per-page telemetry in `documents.ocr_metadata` (`pages: [{page, method, confidence, script_health, escalated_to_vision, char_count, warnings}]`) so admins and uploaders can inspect extraction quality per page.

5. **Contextual Hierarchical Chunking + Dual-Numeral Search:**
   - `section_path` (`H1 > H2`) persists **across page breaks**.
   - Oversized paragraphs (> `CHUNK_TOKENS`, default 550) are **recursively split** on Bengali dari (`।`), English sentence boundaries (`. ! ?`), newlines, and token windows — eliminating unbounded chunk truncation.
   - Oversized Markdown tables split cleanly by row groups with repeated header + separator rows.
   - Every chunk gets a compact deterministic **Contextual Prefix** embedded alongside its text (`[Document: ... | Kind: ... | Category: ... | Dept: ... | Course: ... | Effective: ... | Page N | Section: ...]`), dramatically lifting precision for short fragments like isolated table rows.
   - A lightweight SQL normalization function (`normalize_bilingual_fts(text)`) appends ASCII equivalents for Bengali digits (`০-৯` → `0-9`) into `fts_tokens`, guaranteeing exact lexical cross-matches between `সিএসই ৩০১` and `CSE 301`.

6. **Non-Blocking, Crash-Safe Job Queue:**
   - All CPU-heavy work (`extract`, `preprocess`, `ocr`, `chunk`, `embed`) runs off the FastAPI event loop via `asyncio.to_thread` with bounded concurrency.
   - `ingest_jobs` tracks `heartbeat_at`, `stage`, `progress`, `attempts`, and `error`.
   - On API startup (and periodically), a reaper automatically re-queues stale `RUNNING` jobs (heartbeat older than 10 min, `attempts < 3`) and marks exhausted jobs `FAILED` with a 1-click admin/uploader **Retry** endpoint (`POST /documents/{id}/retry`).
   - `supersedes_doc_id` archives the replaced document **inside the final commit transaction** only when the new document reaches `ACTIVE`.

---

## 8. Upgraded Bilingual RAG & Agent Pipeline

```mermaid
flowchart TD
    Req["POST /chat/stream<br/>{message, session_id, category_ids, department_id,<br/>document_kinds, include_community, lang, model}"]
    Req --> ST{"Small talk?<br/>(exact normalized match)"}
    ST -->|Yes| STReply["Direct Reply<br/>verdict=conversational<br/>(no search, no cache, no gap)"]
    ST -->|No| Hist["Load Session + Last 6 Turns"]
    Hist --> CacheCheck{"Single-turn &<br/>Cache Hit?<br/>(key includes model + scope + lang)"}
    CacheCheck -->|Hit| StreamCache["Stream Cached Answer + Citations"]
    CacheCheck -->|Miss| LangDet["Resolve Language<br/>1. Explicit UI Override (bn/en)<br/>2. Strict Script + Unambiguous Banglish Detector"]
    LangDet --> Rewrite{"Multi-turn coreference<br/>OR Banglish/BN?"}
    Rewrite -->|Yes| FastLLM["TokenHarbor Fast Model<br/>Standalone Rewrite + Dual BN/EN Keywords"]
    Rewrite -->|No| Ret
    FastLLM --> Ret["SQL Hybrid Search (NOT MATERIALIZED)<br/>HNSW Cosine + Dual-Numeral FTS + Trigram<br/>Pool=50 · Filters: ACTIVE, APPROVED, Expiry, Scope, Kind, Trust"]
    Ret --> Short["Shortlist Builder (Fixed)<br/>Dense Top-3 Force-Included + Top Fused → Cap 6"]
    Short --> Rerank["Local Cross-Encoder Rerank<br/>(Thread-Safe Singleton, Scores Expanded + Raw Query)"]
    Rerank --> Gate{"Confidence Gate<br/>(True Max Score + Dense Margin Rescue)"}
    Gate -->|"score >= T_HIGH"| Synth["Synthesize Stream<br/>User-Selected TokenHarbor Model<br/>Effective-Date Conflict Priority + [n] Validation"]
    Gate -->|"T_LOW <= score < T_HIGH"| Grade["Fast Model Grader (YES/NO)"]
    Grade -->|YES| Synth
    Grade -->|NO| Gap["Log Knowledge Gap<br/>(Preserves Multi-Category Scope)"]
    Gate -->|"< T_LOW & No Dense Rescue"| Gap
    Gap --> Refusal["Honest Refusal in Target Language"]
    Synth --> Persist["Persist Message (with top_score, model, latency)<br/>+ Validated Citations + Model-Aware Cache"]
```

### Key Fixes Built Into RAG v2
1. **Strict Banglish Detector (`language.py`):** Removes pure English university vocabulary (`semester`, `fee`, `class`, `routine`, `form`, `department`, `teacher`, `student`, `admission`) from `_BANGLISH`. Requires unambiguous romanised Bengali tokens (`koto`, `kobe`, `kothay`, `hobe`, `lagbe`, `taka`, `porikkha`, `kivabe`, `korbo`, `er`, `ache`, `nai`, etc.).
2. **Explicit Language Override Pass-Through:** `payload.lang` (`bn` / `en`) overrides detected response language cleanly inside `graph.prepare()`, while keeping script detection available for query expansion and aligning cache read/write keys.
3. **True Dense Top-3 Force-Inclusion:** `shortlist` takes `dense_sorted[:3]` **first**, then fills up to `RERANK_CANDIDATES` from RRF-fused hits.
4. **Uncorrupted `top_score`:** `top_score = max(hit.score for hit in hits)` is computed independently of display reordering when a dense winner is promoted to rank 1.
5. **High-Scale SQL Index Usage:** `hybrid_category_rag_search` uses `NOT MATERIALIZED` / inlined predicates so PostgreSQL actively uses `idx_chunks_embedding_hnsw` and `idx_chunks_fts` at 100k+ chunks, escapes `ILIKE` wildcards, and returns `effective_from`, `document_kind`, `trust_level`, and `uploader_role`.
6. **Date-Aware Conflict Resolution:** `compose_node` includes `Effective: YYYY-MM-DD` and `Authority: Official / Student Contributed` in every numbered source header, instructing the LLM to prioritize newer `effective_from` notices when official documents conflict (e.g., a May 7 room-change notice overriding a May 1 exam schedule) while noting the superseded detail.
7. **Multi-Turn Memory (Last 6 Messages):** Prior conversation turns are injected into query rewriting (resolving follow-ups like *"and what if I pay 10 days late?"*) and synthesis; query cache automatically bypasses on follow-up turns (`turn_count > 1`).

---

## 9. Security, Privacy & Access Control

| Control | Implementation |
| :--- | :--- |
| **Production Secret Guard** | API refuses to boot if `not settings.is_local` and `len(JWT_SECRET) < 32` or equals default dev string. |
| **DB-Backed RBAC** | Every authenticated request fetches `role` and `status` from `profiles`. Admin approvals & suspensions apply immediately. |
| **Student Document Visibility** | `STUDENT` queries on `GET /documents`, `GET /documents/{id}`, and `GET /documents/{id}/file` only return `status = 'ACTIVE' AND review_status = 'APPROVED'` (plus their own pending/failed uploads so they can monitor their submissions). |
| **Upload & Patch Integrity** | `PATCH /documents/{id}` validates category `is_active` + `allowed_upload_roles`, rejects explicit `null` for required columns, synchronizes `document_chunks` inside one transaction, and invalidates `query_cache` for both old & new categories. |
| **Safe Inline File Serving** | `GET /documents/{id}/file` emits `X-Content-Type-Options: nosniff`, `Content-Security-Policy: default-src 'none'; sandbox` (for text/HTML/untrusted files), and strict `Cache-Control: private, max-age=300`. Production swaps `LocalStorage` for 900s signed Supabase/S3 URLs. |
| **Auth Hardening** | Timing-equalized login (constant-time dummy bcrypt check on unknown email), per-IP rate limiting on `/auth/*`, `/documents`, and `/chat/stream`, and demo credential quick-fill gated strictly behind `NEXT_PUBLIC_DEMO_MODE=true`. |
| **Sanitized Errors** | Unauthenticated `/health` returns HTTP `503` when DB is down (and omits raw `db_error` outside local env). SSE `error` events emit user-safe messages with a `request_id` logged server-side. |

---

## 10. Editorial Frontend Architecture & Smooth Motion System

### 10.1 Aesthetic Direction — *Warm Archival Studio* (Anti-AI-Slop)
Instead of generic dark-purple gradients, glowing neon borders, or sterile default cards, UniVerse RAG adopts a **refined academic editorial aesthetic**:
- **Color Palette (Light Default + Optional Ink Dark Mode):**
  - Canvas: Warm archival paper `#F8F6F1`, elevated card surface `#FFFFFF`, subtle warm wash `#F1EEE7`
  - Ink: Deep charcoal `#16161A`, secondary ink `#5A5A64`, hairline borders `rgba(22, 22, 26, 0.09)`
  - Primary Accent: Botanical Varsity Emerald `#145C4A` (hover `#0F493B`, soft tint `#E9F3EF`)
  - Secondary / Citation Accent: Warm Terracotta Ochre `#B85A3A` (for highlights, pending indicators, and editorial accents)
- **Typography:**
  - Display / Headings: `Instrument Serif` (editorial warmth) paired with `Plus Jakarta Sans` (clean geometric UI)
  - Bengali Script: `Noto Sans Bengali` loaded via `next/font/google` with tailored line-height (`1.7`) for crisp conjunct legibility
  - Code / Metadata / Course IDs / Scores: `JetBrains Mono` with `tabular-nums`
- **Iconography:** Crisp `1.5px`-stroke `lucide-react` icons (zero raw emoji UI clutter).

### 10.2 Fluid, 60fps Motion Architecture

All motion adheres to modern web standards (compositor-only `transform`, `opacity`, `clip-path`, plus full `prefers-reduced-motion` compliance):

1. **CSS Physics-Based Spring Curves (`linear()`):**
   - Defined in `globals.css` as reusable design tokens (`--ease-spring-snappy`, `--ease-spring-gentle`) with `cubic-bezier(0.22, 1, 0.36, 1)` fallbacks for older engines. Never applied to `opacity` bounces.
2. **Native Top-Layer Overlays (`<dialog>` & Popover API):**
   - Upload Studio, Confirmations, and Citation Viewer use native `<dialog>` (`showModal()` / `<dialog popover>`) — giving built-in top-layer stacking, focus trapping, `Esc` dismissal, and `overscroll-behavior: contain` scroll containment without layout-shifting `overflow: hidden` body hacks.
   - Smooth entry/exit via `@starting-style`, `transition-behavior: allow-discrete` (declared separately after `transition` shorthand), and `overlay`, paired with a lightweight `data-closing` + `getAnimations()` exit fallback for Firefox/Safari.
3. **Choreographed Layout Transitions (`motion/react`):**
   - Shared-element `layoutId` spring pills on Admin tabs, Chat model selector, Upload document-kind chips, and active conversation item in the sidebar.
   - Staggered subtle entrance (`12ms` stagger, `y: 8px → 0`, `opacity: 0 → 1`) for document rows, citation cards, and dashboard stats — skipped cleanly under `prefers-reduced-motion: reduce`.
4. **Core Workspace UX Upgrades:**
   - **Chat Workspace (`/chat`):**
     - **Model Selector Pill** in the composer (`DeepSeek Flash Free` · `DeepSeek 1017` · `GPT-6 Luna`) with speed/capability sublabels.
     - **Structured Scope Popover** (Category tree + Document Kind chips + Department filter + *Include student contributions* toggle), persisted and restored when switching sessions.
     - **Rich Safe Markdown Renderer:** Supports GFM tables, ordered/unordered lists, blockquotes, inline code, bold, italics, and **clickable `[n]` citation pills**.
     - **Slide-Over Split Citation Viewer:** Clicking any `[1]` inline pill or source card smoothly splits the viewport to preview the exact PDF page (`#page=N`) or zoomable noticeboard photo alongside the answer, displaying `Official` vs `Student Contributed` authority badge, effective date, and extraction confidence.
   - **Upload & Categorization Studio (All 4 Roles):**
     - Tactile drag-and-drop multi-file zone with instant file-type icons & client-side 25 MB validation.
     - Automatic **AI Pre-Fill Banner** (`Analyzing page 1…` → pre-populates EN/BN titles, Category, Document Kind chips, Department, Course Code, Effective/Expiry Dates, Tags).
     - Extraction Accuracy toggle: *Standard (Fast)* vs *High Accuracy (Vision AI for complex Bengali scans/tables)*.
     - Live animated stage stepper (`Validate → Extract → OCR/Vision → Chunk → Embed → Active`) with clean cancellation when dialog closes (fixing the polling leak).
   - **Role Dashboard (`/dashboard`):**
     - Full document library with live search, category/kind/status filters, clickable preview, failed-ingestion error inspector + Retry button, Archive/Restore/Delete actions (role-scoped), and prominent Admin Console shortcut for admins.
   - **Admin Console (`/admin`):**
     - Four tabs with shared-element indicator: **Approvals**, **Document Moderation** (1-click approve/reject student official-category submissions), **Taxonomy CRUD** (wired `TaxonomyPanel`), **Knowledge Gaps** (with linked resolution doc), and **Accounts**.

---

## 11. Repository Layout (Target v2)

```text
universe-rag/
├── apps/
│   ├── api/
│   │   ├── app/
│   │   │   ├── main.py                     # FastAPI app, lifespan, worker + warmup, security guard
│   │   │   ├── config.py                   # Pydantic Settings (TokenHarbor, RAG, OCR, Security)
│   │   │   ├── db.py                       # asyncpg pool (statement_cache_size=0)
│   │   │   ├── deps.py                     # DB-backed auth, RBAC, rate-limit dependencies
│   │   │   ├── security.py                 # bcrypt (timing-safe), HS256 JWT
│   │   │   ├── storage.py                  # Private LocalStorage interface
│   │   │   ├── embedding.py                # fastembed Qwen3 ONNX / ST / hash singleton
│   │   │   ├── schemas.py                  # Pydantic v2 API contracts
│   │   │   ├── routers/
│   │   │   │   ├── auth.py
│   │   │   │   ├── categories.py           # Full 2-level taxonomy CRUD + kind catalog
│   │   │   │   ├── documents.py            # All-role upload, /analyze, retry, moderate, CRUD, safe file serve
│   │   │   │   ├── chat.py                 # /models, /stream SSE, /query, sessions
│   │   │   │   ├── admin.py                # Approvals, moderation queue, gaps, stats
│   │   │   │   └── health.py               # 503 on DB down, resolved backend/model status
│   │   │   ├── ingestion/
│   │   │   │   ├── detect.py               # Magic bytes, multi-format sniff, zip-bomb & UTF-8 guard
│   │   │   │   ├── script_health.py        # Bijoy/ANSI font detector + Bengali Unicode integrity scorer
│   │   │   │   ├── extract.py              # PyMuPDF4LLM, DOCX (+hdr/ftr/imgs), PPTX, XLSX/CSV, HTML/MD/TXT
│   │   │   │   ├── ocr.py                  # Adaptive image preproc, single-pass Tesseract / RapidOCR, Vision VLM
│   │   │   │   ├── normalize.py            # Bengali NFC/nukta canonicalizer, GFM table repair, loop guard
│   │   │   │   ├── chunker.py              # Cross-page section path, atomic tables, Bengali/EN recursive split, contextual header
│   │   │   │   ├── classify.py             # AI auto-categorization (page-1 sample → TokenHarbor JSON)
│   │   │   │   └── pipeline.py             # Crash-safe worker, heartbeat recovery, atomic commit + supersede
│   │   │   └── rag/
│   │   │       ├── llm.py                  # Direct async httpx TokenHarbor client (chat, stream, vision, json)
│   │   │       ├── models.py               # Curated TokenHarbor model catalog & allowlist
│   │   │       ├── language.py             # Strict BN/EN/Banglish detection + explicit override
│   │   │       ├── smalltalk.py            # Greeting short-circuit
│   │   │       ├── search.py               # SQL hybrid_category_rag_search wrapper
│   │   │       ├── rerank.py               # Thread-safe fastembed cross-encoder singleton
│   │   │       ├── cache.py                # Model- & scope-aware Postgres cache
│   │   │       └── graph.py                # Multi-turn RAG graph (rewrite → retrieve → rerank → gate → compose)
│   │   ├── tests/                          # Fast pytest unit + contract suite (no GPU/live DB needed)
│   │   ├── scripts/                        # db.py, seed.py, make_corpus.py, ingest_dir.py, eval_rag.py, smoke_*.py
│   │   └── requirements.txt
│   └── web/
│       ├── app/
│       │   ├── layout.tsx                  # Editorial Google Fonts (Instrument Serif, Plus Jakarta Sans, Noto Sans Bengali, JetBrains Mono)
│       │   ├── globals.css                 # Archival design tokens, linear() spring curves, @starting-style top-layer animations
│       │   ├── page.tsx                    # Editorial landing page
│       │   ├── login/page.tsx              # Refined auth flow + gated demo fill
│       │   ├── dashboard/page.tsx          # Searchable library, document actions, status/error inspector
│       │   ├── chat/page.tsx               # Streaming chat, model picker, scope/kind/dept filters, split citation viewer
│       │   └── admin/page.tsx              # Approvals, doc moderation, taxonomy CRUD, gaps, accounts
│       ├── components/
│       │   ├── ui/                         # Native animated Dialog, Popover, Toast, MotionPrimitives
│       │   ├── upload/                     # Multi-file Upload & AI Categorization Studio
│       │   ├── chat/                       # ModelPicker, ScopePopover, MarkdownRich, CitationDrawer
│       │   └── admin/                      # TaxonomyPanel, ModerationQueue
│       └── lib/                            # Typed API client, resilient SSE parser, domain types
├── supabase/migrations/                    # 0001..0011 sequential SQL migrations
└── docs/                                   # architecture.md, implementation.md, database.md, prd.md, dfd.md, agent.md
```

---

## 12. Definition of Done (v2.0 Release Gate)

- [ ] **TokenHarbor Live & Selectable:** All 3 models (`deepseek-v4.1-flash:free`, `deepseek-v4.1-flash-1017`, `gpt-6-luna`) stream cleanly, switchable by any user in the UI, with zero output duplication on mid-stream failure and clean extractive fallback when offline.
- [ ] **All-Role Upload + Categorization:** `ADMIN`, `TEACHER`, `STAFF`, and `STUDENT` can upload and categorize documents with AI pre-fill; student submissions to official categories land in Moderation Queue (`PENDING_REVIEW`), while student study-hub uploads are clearly badged *Student Contributed*.
- [ ] **Universal Bilingual Ingestion:** Verified end-to-end on digital English PDF, digital Bengali DOCX with tables, legacy/scanned Bengali notice PDF, photographed noticeboard JPG, PPTX lecture slides, and XLSX fee/routine spreadsheet — with ≥95% character & table accuracy and non-blocking event loop.
- [ ] **RAG Correctness:** `detect_language()` scores 100% on English vs Banglish test cases; `eval_rag.py` passes **100%** (including Bengali numeral cross-match, newer `effective_from` conflict override, multi-turn follow-up, and scoped refusals); `invalidate_query_cache` clears unscoped entries.
- [ ] **Editorial UI & Motion:** Zero layout shifts, native `<dialog>`/popover animations with reduced-motion support, clickable inline citations opening the split preview drawer, `pnpm typecheck && pnpm build` clean.
- [ ] **Automated Tests & Git Baseline:** `pytest` unit suite green, `smoke_stream.py` + `smoke_web.py` green, zero secrets in `apps/web/`, clean baseline commit on `main`.
