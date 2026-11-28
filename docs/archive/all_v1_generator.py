import os
import zipfile

DOCS = {
    "README.md": """# UniVerse RAG — Bilingual University Knowledge & Operations Agent

This archive contains the complete system specification and database design documents for the **Bilingual (Bengali + English) University RAG Agent** built with **Next.js 15**, **FastAPI**, **LangGraph**, **Groq API (Free Tier)**, and **Supabase (`pgvector`)**.

## Included Documentation
1. **`architecture.md`** — Zero-budget tech stack, high-level system architecture, bilingual PDF/Image (`.pdf`, `.jpg`, `.png`, legacy Bijoy) ingestion pipeline, and LangGraph agentic workflow.
2. **`dfd.md`** — Data Flow Diagrams (Level 0 Context, Level 1 System Overview, Level 2 Ingestion & Category-Scoped Chat) and Data Dictionary.
3. **`prd.md`** — Product Requirements Document covering all 4 user roles (`ADMIN`, `TEACHER`, `STAFF`, `STUDENT`), category taxonomy, functional requirements, and non-functional requirements.
4. **`database.md`** — Entity-Relationship Diagram (ERD), complete PostgreSQL + `pgvector` DDL schema, indexes, and the Reciprocal Rank Fusion (RRF) hybrid search RPC function.
""",

    "architecture.md": """# University Bilingual Agentic RAG System — System Architecture (`architecture.md`)

## 1. Executive Summary
A zero-budget, production-grade bilingual (Bengali + English) Retrieval-Augmented Generation (RAG) platform built for university operations. The system supports four distinct roles (`ADMIN`, `TEACHER`, `STAFF`, `STUDENT`), processes digital PDFs, legacy Bijoy Bengali PDFs, and camera images (`JPG`/`PNG`/`WEBP`), and provides category-scoped conversational intelligence powered by the Groq LPU inference engine.

---

## 2. Zero-Budget Technology Stack

| Layer | Technology | Purpose & Justification |
| :--- | :--- | :--- |
| **Frontend** | Next.js 15 (App Router, TypeScript, Tailwind CSS, shadcn/ui) | SSR, role-based dashboards, Category Filter selector, streaming chat UI, and side-by-side PDF/Image citation viewer. |
| **Backend API** | FastAPI (Python 3.11+) | High-performance async REST + Server-Sent Events (SSE) streaming for chat and background document ingestion workers. |
| **Agent Orchestration** | LangGraph | Stateful cyclic graph managing Query Normalization (Banglish -> BN/EN), Category-Scoped Retrieval, Hallucination Grading, and Answer Synthesis. |
| **LLM & Vision API** | **Groq Cloud API** (Free Tier) | • **Vision & Multimodal OCR:** `meta-llama/llama-4-scout-17b-16e-instruct`<br>• **RAG Synthesis & Reasoning:** `openai/gpt-oss-120b` or `meta-llama/llama-4-maverick-17b-128e-instruct`<br>• **Fast Routing / Metadata Tagging:** `openai/gpt-oss-20b`<br>• **Voice-to-Text (Bangla/English):** `whisper-large-v3-turbo` |
| **OCR & PDF Pipeline** | `PyMuPDF` + `PaddleOCR` / `Tesseract 5 (ben+eng)` + `Llama 4 Scout Vision` | Hybrid pipeline handling digital Unicode PDFs, legacy ANSI/Bijoy Bengali PDFs, and skewed mobile photos of noticeboards. |
| **Embedding Model** | `BAAI/bge-m3` (Local CPU/ONNX or HuggingFace Free Inference) | 1024-dim cross-lingual dense + sparse vectors supporting Bengali, English, and code-mixed semantics in a unified vector space. |
| **Database & Vector Store** | Supabase (PostgreSQL 16 + `pgvector` + `pg_trgm`) | Free-tier managed Postgres hosting relational user/role tables, document metadata, chat sessions, and HNSW vector indexes. |
| **File Storage** | Supabase Storage / Cloudflare R2 (Free Tier) | Stores original uploaded PDFs and noticeboard images (`JPG`/`PNG`) for inline citation previews. |
| **Authentication** | Supabase Auth / NextAuth.js (JWT + RBAC) | Role-based access control (`ADMIN`, `TEACHER`, `STAFF`, `STUDENT`) with institutional email verification. |

---

## 3. High-Level System Architecture

```mermaid
graph TB
    subgraph Client_Layer ["Next.js 15 Frontend (Client Layer)"]
        UI_Student["Student Portal<br/>(Category Picker + Chat + Citation Viewer)"]
        UI_Teacher["Teacher Portal<br/>(Curriculum/Notice Upload + Category Tag + Chat)"]
        UI_Staff["Staff Portal<br/>(Admin Docs/SOP Upload + Category Tag + Chat)"]
        UI_Admin["Admin Console<br/>(Role Verification + Taxonomy + Gap Analytics)"]
    end

    subgraph API_Gateway ["FastAPI Backend Server"]
        Auth_MW["JWT & RBAC Middleware"]
        Upload_API["Document Ingestion Controller"]
        Chat_API["SSE Streaming Chat Controller"]
        Admin_API["Taxonomy & Analytics Controller"]
    end

    subgraph Ingestion_Pipeline ["Bilingual Document & Image Ingestion Pipeline"]
        File_Router{"File Type & Encoding Detector"}
        Unicode_PDF["PyMuPDF Markdown Extractor<br/>(Digital Unicode BN/EN)"]
        Bijoy_Conv["Bijoy ANSI-to-Unicode Converter<br/>(Legacy SutonnyMJ PDFs)"]
        Vision_OCR["Hybrid OCR + Groq Llama-4-Scout Vision<br/>(Scanned PDFs, JPG/PNG Photos, Tables)"]
        Chunker["Semantic & Table-Aware Chunker"]
        Auto_Tagger["Groq Metadata Extractor<br/>(Auto-detects Dates, Course Codes, Summary)"]
        Embedder["BAAI/bge-m3 Multilingual Embedder<br/>(1024-dim Dense + Sparse Vectors)"]
    end

    subgraph Agentic_RAG ["LangGraph Agentic Workflow (Groq API)"]
        Node_Norm["1. Query Normalizer & Banglish Translator<br/>(Groq gpt-oss-20b)"]
        Node_Retrieve["2. Category-Scoped Hybrid Retriever<br/>(pgvector Cosine + Full-Text BM25)"]
        Node_Grade["3. Context & Hallucination Grader<br/>(Groq llama-4-scout)"]
        Node_Synth["4. Bilingual Response Synthesizer<br/>(Groq gpt-oss-120b / llama-4-maverick)"]
        Node_Log["5. Knowledge Gap Logger<br/>(Logs unanswered queries for Staff/Teachers)"]
    end

    subgraph Data_Storage ["Supabase Persistence Layer"]
        PG_DB[("PostgreSQL Relational Tables<br/>(Users, Categories, Docs, Chat)")]
        PG_Vec[("pgvector HNSW Store<br/>(Bilingual Document Chunks)")]
        Obj_Store[("Object Storage Bucket<br/>(Raw PDFs & Notice Images)")]
    end

    UI_Student & UI_Teacher & UI_Staff & UI_Admin --> Auth_MW
    Auth_MW --> Upload_API & Chat_API & Admin_API

    Upload_API --> Obj_Store
    Upload_API --> File_Router
    File_Router -->|Digital Unicode PDF| Unicode_PDF
    File_Router -->|Legacy Bijoy PDF| Bijoy_Conv
    File_Router -->|Image JPG/PNG or Scanned PDF| Vision_OCR
    Unicode_PDF & Bijoy_Conv & Vision_OCR --> Chunker
    Chunker --> Auto_Tagger
    Auto_Tagger --> Embedder
    Embedder --> PG_Vec
    Auto_Tagger --> PG_DB

    Chat_API --> Node_Norm
    Node_Norm --> Node_Retrieve
    Node_Retrieve <--> PG_Vec & PG_DB
    Node_Retrieve --> Node_Grade
    Node_Grade -->|Relevant Context Found| Node_Synth
    Node_Grade -->|No Relevant Context| Node_Log
    Node_Log --> Node_Synth
    Node_Synth --> Chat_API
```

---

## 4. Deep-Dive: Bilingual PDF & Image ("Pic") Processing Pipeline

To ensure 99% reliability across English and Bengali university files, every file uploaded by a **Teacher** or **Staff** member passes through a 4-stage pipeline:

### Stage 1: Format & Font Inspection
1. **Image Files (`.jpg`, `.jpeg`, `.png`, `.webp`):** Routed directly to the Vision-OCR Engine.
2. **PDF Files (`.pdf`):**
   - Inspected page-by-page using `PyMuPDF` (`fitz`).
   - If text length on a page is `< 30` characters, the page is flagged as a **Scanned Image Page** and rendered at `250 DPI` as a `.png` for Vision-OCR.
   - If embedded font names match legacy patterns (`SutonnyMJ`, `Sulekha`, `Kalpurush-ANSI`), the text stream is routed through the `bijoy2unicode` parser before chunking.

### Stage 2: Hybrid Vision-OCR (PaddleOCR + Groq `llama-4-scout-17b-16e-instruct`)
- Scanned notice pages and mobile photos often contain complex tables (exam schedules, fee structures), signatures, and mixed Bengali/English text.
- The rendered page image is encoded as compressed Base64 (`max 1568x1568 px`) and sent to Groq's `meta-llama/llama-4-scout-17b-16e-instruct` with a strict system prompt:
  > *"Extract all Bengali and English text from this university document image with 100% fidelity. Preserve all tables as GitHub Flavored Markdown tables. Do not summarize or omit course codes, dates, memos, or signatures."*
- If Groq Vision rate limits are reached during bulk uploads, the worker automatically falls back to local `PaddleOCR` / `Tesseract 5 (lang='ben+eng')`.

### Stage 3: Category-Enforced Semantic Chunking
- Markdown text is split by structural headers (`#`, `##`, `###`) and table boundaries so a grading table or exam routine is never sliced down the middle.
- Chunk size: `600 tokens` with `100 tokens` overlap.
- Every chunk inherits the **uploader's metadata**: `category_id`, `sub_category`, `department_id`, `target_batch`, `uploader_role` (`TEACHER` or `STAFF`), and `academic_session`.

### Stage 4: Rate-Limit-Safe Groq Queue
- Because the project uses Groq's free tier (~30 requests/minute depending on model), FastAPI uses an `asyncio.Semaphore` + token bucket queue with exponential backoff so a teacher uploading a 40-page curriculum PDF processes smoothly in the background without triggering HTTP `429 Too Many Requests`.

---

## 5. Deep-Dive: Category-Scoped Agentic RAG Loop (LangGraph)

When a **Student**, **Teacher**, or **Staff** starts a conversation:
1. **Category Pre-Filtering:** The user selects one or more categories in the UI (e.g., `Category: Curriculum & Syllabus`, `Department: CSE`, `Semester: 3rd`) or selects `"All Categories"`.
2. **Node 1 — Banglish & Bilingual Query Expansion (`openai/gpt-oss-20b` on Groq):**
   - Input: *"CSE 2nd year er new curriculum e ki Machine Learning ache?"* + Category Filter: `Curriculum`.
   - Output JSON:
     - `detected_language`: `"banglish"`
     - `preferred_response_language`: `"bn"` (or `"en"` based on user toggle)
     - `search_query_en`: `"Machine Learning course in CSE 2nd year new curriculum syllabus"`
     - `search_query_bn`: `"সিএসই ২য় বর্ষের নতুন কারিকুলামে মেশিন লার্নিং কোর্স"`
     - `extracted_course_codes`: `[]`
3. **Node 2 — Metadata-Filtered Hybrid Search (`Supabase pgvector`):**
   - Executes a pre-filtered SQL query restricted to `category_id IN (...)` and `status = 'ACTIVE'`.
   - Combines **Dense Cosine Similarity** (`bge-m3` vector) + **Sparse Keyword Search** (`tsvector` / trigram match for course codes, room numbers, and Bengali terms) using **Reciprocal Rank Fusion (RRF)**.
4. **Node 3 — Self-Reflective Hallucination Grader (`llama-4-scout`):**
   - Checks if the top-5 retrieved chunks actually contain the answer.
   - If the chunks do not answer the query, it triggers the **Knowledge Gap Logger** (recording the missing info for Admin/Staff/Teachers) and instructs the synthesizer to politely state that no official notice/document covers this yet.
5. **Node 4 — Grounded Answer & Citation Streamer (`openai/gpt-oss-120b`):**
   - Streams the answer back to Next.js via SSE with inline citation markers (`[Doc 1, Page 2]`), allowing the user to click and view the original uploaded PDF or notice photo.
""",

    "dfd.md": """# Data Flow Diagrams (`dfd.md`)

## 1. DFD Level 0 — Context Diagram
The Context Diagram defines the boundary of the **University Bilingual RAG Agent** and its interactions with the four external user entities (`Student`, `Teacher`, `Staff`, `Admin`) and external services (`Groq Cloud API`).

```mermaid
flowchart LR
    Student(["👨‍🎓 Student"])
    Teacher(["👩‍🏫 Teacher / Faculty"])
    Staff(["🧑‍💼 University Staff"])
    Admin(["🛡️ System Admin"])
    Groq(["⚡ Groq Cloud API<br/>(Llama 4 Scout / GPT-OSS / Whisper)"])

    System(("🏛️ University Bilingual<br/>RAG Agent System"))

    Student -- "1. Selected Categories + Query (BN/EN/Banglish/Voice)" --> System
    System -- "2. Cited Answer + Original Notice PDF/Image Preview" --> Student

    Teacher -- "3. Academic Docs (Curriculum, Syllabus, Notices) + Category Tags" --> System
    Teacher -- "4. Chat Queries / Notice & Quiz Generation Prompts" --> System
    System -- "5. Ingestion Status + Grounded Responses / Drafts" --> Teacher

    Staff -- "6. Admin Docs (Fees, Schedules, SOPs, Forms) + Category Tags" --> System
    Staff -- "7. Chat Queries / Circular Drafting Prompts" --> System
    System -- "8. Ingestion Status + Grounded Responses" --> Staff

    Admin -- "9. Role Approvals, Category Taxonomy & Audit Rules" --> System
    System -- "10. System Logs, Knowledge Gap Reports & Usage Analytics" --> Admin

    System -- "11. Image/PDF OCR Prompts & RAG Context Payloads" --> Groq
    Groq -- "12. Extracted Markdown, Query Translations & Streamed Tokens" --> System
```

---

## 2. DFD Level 1 — System Overview Diagram
Breaks the core system down into five major processes (`P1` to `P5`) and four primary data stores (`D1` to `D4`).

```mermaid
flowchart TB
    %% External Entities
    Student(["👨‍🎓 Student"])
    Teacher(["👩‍🏫 Teacher"])
    Staff(["🧑‍💼 Staff"])
    Admin(["🛡️ Admin"])
    Groq(["⚡ Groq LPU API"])

    %% Processes
    P1["P1: Auth, RBAC &<br/>Taxonomy Management"]
    P2["P2: Bilingual Document &<br/>Image Ingestion Engine"]
    P3["P3: Category-Scoped<br/>Query Router & Retriever"]
    P4["P4: Grounded Answer<br/>Synthesizer & Citation Engine"]
    P5["P5: Knowledge Gap &<br/>Audit Analytics"]

    %% Data Stores
    D1[("D1: Users, Roles &<br/>Categories DB")]
    D2[("D2: Raw File Storage<br/>(PDFs & Notice Images)")]
    D3[("D3: Document Metadata &<br/>pgvector Embeddings DB")]
    D4[("D4: Chat History &<br/>Unanswered Logs DB")]

    %% Flows for P1
    Admin -->|Approve Teacher/Staff, Manage Categories| P1
    Student & Teacher & Staff -->|Login / Profile Scope| P1
    P1 <-->|Read/Write Roles & Category Tree| D1

    %% Flows for P2
    Teacher -->|Upload Curriculum/Notice PDF or Image + Category| P2
    Staff -->|Upload Admin SOP/Fee PDF or Image + Category| P2
    P2 -->|Store Original PDF/JPG| D2
    P2 <-->|Vision OCR & Auto-Metadata Tagging| Groq
    P2 -->|Save Metadata + 1024d BGE-M3 Chunks| D3

    %% Flows for P3
    Student & Teacher & Staff -->|Select Category Filter + Submit Query| P3
    P3 <-->|Translate Banglish & Expand Query| Groq
    P3 <-->|Metadata Filter + Hybrid Vector/BM25 Search| D3

    %% Flows for P4
    P3 -->|Top-K Ranked Chunks + Citation Refs| P4
    P4 <-->|Grade Context & Stream Bilingual Response| Groq
    D2 -->|Fetch Signed Preview URL for Citation| P4
    P4 -->|Stream Cited Answer + PDF/Pic Preview| Student & Teacher & Staff
    P4 -->|Save Conversation Turn| D4

    %% Flows for P5
    P4 -->|Log Low-Confidence / Missing Doc Queries| D4
    D4 -->|Fetch Knowledge Gaps| P5
    D3 -->|Fetch Upload Statistics| P5
    P5 -->|Gap Reports & Missing Notice Alerts| Admin & Teacher & Staff
```

---

## 3. DFD Level 2 — Detailed Sub-Processes

### 3.1 Level 2A: Document & Image Ingestion Pipeline (`P2`)
Traces how a Teacher's new curriculum PDF or a Staff member's noticeboard photo (`JPG`/`PNG`) is transformed into searchable bilingual vectors.

```mermaid
flowchart LR
    Uploader(["👩‍🏫 Teacher / 🧑‍💼 Staff"])
    P2_1("P2.1: Validate File &<br/>Assign Category Metadata")
    P2_2("P2.2: Inspect Format<br/>(Digital PDF vs Legacy Bijoy vs Image)")
    P2_3("P2.3: Vision OCR &<br/>Bijoy-to-Unicode Conversion")
    P2_4("P2.4: Table-Aware<br/>Markdown Chunking")
    P2_5("P2.5: Generate BGE-M3<br/>Dense + Sparse Embeddings")

    D2[("D2: Object Storage")]
    D3[("D3: pgvector DB")]
    Groq(["⚡ Groq Llama-4-Scout Vision"])

    Uploader -->|File + Category + Dept + Batch| P2_1
    P2_1 -->|Upload Binary File| D2
    P2_1 -->|File Stream + File URL| P2_2
    P2_2 -->|Scanned Pages / JPG / Legacy Font| P2_3
    P2_3 <-->|Page Image Base64| Groq
    P2_2 -->|Clean Unicode Text| P2_4
    P2_3 -->|Extracted Bilingual Markdown| P2_4
    P2_4 -->|600-Token Contextual Chunks| P2_5
    P2_5 -->|Insert Vectors + Category Metadata| D3
```

### 3.2 Level 2B: Category-Scoped Conversational Inquiry (`P3` & `P4`)
Traces how a user selects a category and converses with the RAG agent.

```mermaid
flowchart LR
    User(["👨‍🎓 Student / 👩‍🏫 Teacher / 🧑‍💼 Staff"])
    P3_1("P3.1: Apply Category &<br/>Department Scope Filter")
    P3_2("P3.2: Voice ASR &<br/>Banglish Query Expansion")
    P3_3("P3.3: Hybrid RRF Search<br/>(pgvector + BM25)")
    P4_1("P4.1: Relevance &<br/>Hallucination Grader")
    P4_2("P4.2: Bilingual Answer<br/>& Citation Streamer")

    Groq(["⚡ Groq API"])
    D3[("D3: pgvector DB")]
    D4[("D4: Chat & Gap DB")]

    User -->|1. Select Category Pills + Query| P3_1
    P3_1 -->|2. Scoped Query Payload| P3_2
    P3_2 <-->|Whisper ASR / Query Translation| Groq
    P3_2 -->|3. Formal BN + EN Queries + Filters| P3_3
    P3_3 <-->|4. SQL WHERE category_id + Cosine/FTS| D3
    P3_3 -->|5. Top-K Chunks + Page Coords| P4_1
    P4_1 <-->|6. Verify Grounding| Groq
    P4_1 -->|7a. Grounded Context| P4_2
    P4_1 -->|7b. Flag Missing Info| D4
    P4_2 <-->|8. Stream Answer Tokens| Groq
    P4_2 -->|9. Answer + Clickable PDF/Image Citations| User
```

---

## 4. Data Dictionary (Key Data Flows)

| Data Flow Name | Source | Destination | Data Structure / Payload |
| :--- | :--- | :--- | :--- |
| `IngestionPayload` | Teacher / Staff | `P2.1` | `{ file: Binary(PDF/JPG/PNG), title: String, category_id: UUID, sub_category: String, department_id: UUID, batch: String, effective_from: Date, expires_at: Date, supersedes_doc_id: UUID? }` |
| `OCRMarkdownStream` | `P2.3` (Groq Vision / OCR) | `P2.4` | `{ doc_id: UUID, page_number: Int, markdown_text: String (UTF-8 BN/EN), has_tables: Boolean, ocr_confidence: Float }` |
| `ScopedChatRequest` | Student / Teacher / Staff | `P3.1` | `{ session_id: UUID, user_id: UUID, query_text: String, audio_blob: Binary?, selected_categories: UUID[], department_filter: UUID?, batch_filter: String?, language_pref: Enum('auto','bn','en') }` |
| `CitedChatResponse` | `P4.2` | Client UI | `{ message_id: UUID, answer_markdown: String, citations: [{ doc_id: UUID, title: String, category_name: String, file_url: String, file_type: Enum('pdf','image'), page_number: Int, snippet: String }] }` |
""",

    "prd.md": """# Product Requirements Document (`prd.md`)

## 1. Product Overview & Vision
**Product Name:** UniVerse RAG — Bilingual University Knowledge & Operations Agent  
**Vision:** Eliminate campus information chaos by giving Students, Teachers, Staff, and Administrators a unified, category-driven bilingual (Bengali + English) AI assistant that understands official PDFs, legacy Bengali notices, and camera photos of physical noticeboards—built entirely on a zero-budget infrastructure using Next.js, FastAPI, Supabase, and the Groq API.

---

## 2. Target User Roles & Personas

### Role 1: University Staff (`STAFF`)
- **Who they are:** Registrar office clerks, Accounts officers, Exam controller staff, Hall provost staff, Transport officers.
- **Pain Points:** Answering the same 50 questions daily ("How much is the late registration fee?", "Which room do I submit my transcript form to?"); uploading scanned circular photos that nobody can search later.
- **Core Capabilities:**
  - Upload administrative PDFs and images (`.pdf`, `.jpg`, `.png`, `.webp`).
  - Categorize documents under administrative categories (`Fees & Accounts`, `Exam & Hall Schedules`, `Registration & Admissions`, `Scholarships`, `Transport & Hostel`, `Official Forms & SOPs`).
  - Set document expiry dates (e.g., a bus schedule notice or fee deadline).
  - Converse with the RAG agent to verify policies or auto-draft bilingual circulars.

### Role 2: Teachers / Faculty (`TEACHER`)
- **Who they are:** Professors, Lecturers, Course Coordinators, Thesis Supervisors, Curriculum Committee members.
- **Pain Points:** Students repeatedly asking about syllabus changes, prerequisites, or exam rubrics; difficulty comparing old vs. new curriculum documents.
- **Core Capabilities:**
  - Upload academic documents (`New Curriculum`, `Course Syllabus`, `Class/Lab Notices`, `Academic Calendar`, `Research/Thesis Guidelines`, `Past Question Papers`).
  - Categorize uploads with granular academic tags (`Department`, `Batch/Session`, `Semester`, `Course Code`).
  - Mark a new curriculum or syllabus as **Superseding** an older document version.
  - Converse with the RAG agent across any category, generate quizzes/rubrics from uploaded syllabi, and check academic policies.

### Role 3: Students (`STUDENT`)
- **Who they are:** Undergraduate and Postgraduate students across all departments and batches.
- **Pain Points:** Missing urgent notices buried in Facebook groups or noticeboards; confusion over credit requirements, prerequisites, and administrative paperwork; language barriers between formal English/Bengali notices and casual Banglish queries.
- **Core Capabilities:**
  - **Category-First Inquiry:** Select one or more Categories (and optionally Department/Semester) from interactive filter pills before or during a conversation.
  - Ask questions in **English, Bengali (বাংলা), or Banglish** via text or voice.
  - View **exact visual proof** (cropped PDF page or original noticeboard image) alongside every AI response.
  - Generate pre-filled administrative application letters (e.g., Medical Leave, Late Fee Waiver, Course Drop) grounded in official university rules.

### Role 4: System Admin / Department Head (`ADMIN`)
- **Who they are:** IT Administrators, Department Heads, or Super Admins.
- **Pain Points:** Ensuring unauthorized users cannot impersonate teachers/staff; maintaining a clean category structure; knowing which student questions are failing due to missing documents.
- **Core Capabilities:**
  - Approve and assign `TEACHER` and `STAFF` roles upon registration.
  - Create, edit, and reorder the master **Category & Sub-Category Taxonomy**.
  - Review, archive, or delete any uploaded document across the platform.
  - View the **Knowledge Gap Dashboard** (top unanswered student queries by category) and assign document requests to Staff or Teachers.

---

## 3. Master Category Taxonomy (Selectable by Uploaders & Inquirers)

| Parent Category | Uploaded Primarily By | Example Sub-Categories |
| :--- | :--- | :--- |
| **1. Curriculum & Syllabus** | `TEACHER` | New Curriculum, Course Outlines, Prerequisite Trees, Lab Manuals |
| **2. Academic Notices & Routine** | `TEACHER` / `STAFF` | Class Routines, Exam Schedules, Room Changes, Makeup Classes |
| **3. Accounts, Fees & Waivers** | `STAFF` | Semester Fees, Fine Policies, Bank Payment Slips, Scholarship/Stipend |
| **4. Administrative SOPs & Forms** | `STAFF` | Transcript/Certificate Rules, ID Card Replacement, Semester Drop, Medical Leave |
| **5. Exam Prep & Past Papers** | `TEACHER` | Midterm/Final Past Questions, Grading Rubrics, Thesis/Project Guidelines |
| **6. Campus Life & Facilities** | `STAFF` | Bus/Transport Routes, Hall/Hostel Notices, Library Rules, Holiday Circulars |

---

## 4. Detailed Functional Requirements (FR)

### 4.1 Authentication & Role-Based Access Control (RBAC)
- **FR-01:** Users shall sign up using their university email or Student/Employee ID.
- **FR-02:** New `STUDENT` accounts are activated immediately upon email verification; `TEACHER` and `STAFF` accounts enter a `PENDING_APPROVAL` state until verified by an `ADMIN` (or matched against a pre-approved institutional email whitelist).
- **FR-03:** Role permissions shall be strictly enforced on both Next.js routes and FastAPI endpoints via JWT claims.

### 4.2 Bilingual Document & Image Ingestion (Teachers & Staff)
- **FR-04 (Multi-Format Upload):** Teachers and Staff shall upload `.pdf`, `.png`, `.jpg`, `.jpeg`, and `.webp` files (up to 25 MB per file, batch upload up to 10 files).
- **FR-05 (Mandatory & Assisted Categorization):** During upload, the uploader must select a **Primary Category**, **Sub-Category**, **Target Department** (or `All Departments`), and **Target Batch/Semester** (or `All`).
- **FR-06 (AI Auto-Fill Metadata):** Upon dropping a file, a fast Groq `llama-4-scout` preview pass shall automatically suggest the Document Title (in BN/EN), Category, Course Code, and Expiry Date so the Teacher/Staff only has to click "Confirm".
- **FR-07 (Bilingual OCR & Legacy Font Handling):** The system must accurately extract text and tables from:
  1. Standard English & Unicode Bengali PDFs.
  2. Legacy Bijoy (`SutonnyMJ`) Bengali PDFs (auto-converted to Unicode).
  3. Camera photos of physical noticeboards and scanned PDFs with stamps/signatures.
- **FR-08 (Curriculum Versioning):** Teachers uploading a new curriculum can toggle `"Supersedes Previous Version"`, which automatically marks the older curriculum as `ARCHIVED` for default searches while keeping it queryable for older student batches.

### 4.3 Category-Scoped Conversational RAG (Students, Teachers, Staff)
- **FR-09 (Pre-Chat & In-Chat Category Selector):** Before starting a conversation (and toggleable anytime at the top of the chat), users shall select one or more **Category Pills** (e.g., `Curriculum & Syllabus` + `Academic Notices`) and optional scope filters (`Department`, `Semester`).
- **FR-10 (Trilingual Input Support):** The chat agent must understand queries written in **English**, **Bengali (বাংলা)**, and **Romanized Bengali (Banglish)**, and respond in the user's preferred language.
- **FR-11 (Voice Inquiry):** Users can record voice queries in Bengali or English, transcribed via Groq `whisper-large-v3-turbo`.
- **FR-12 (Inline Visual Citations):** Every factual claim in the AI response must include a clickable citation badge (`[1]`). Clicking the badge opens a side drawer displaying the **exact page of the PDF or the uploaded noticeboard image** with the relevant section highlighted.
- **FR-13 (Zero-Hallucination Fallback):** If no uploaded document within the selected category contains the answer, the agent must explicitly state that no official document was found, suggest broadening the category filter, and log the query to the Knowledge Gap table.

### 4.4 Role-Specific Productivity Tools in Chat
- **FR-14 (Student Application Generator):** When a student asks how to apply for an administrative action (e.g., semester drop, fee installment, medical leave), the agent provides a **"Generate Application PDF/Markdown"** button pre-filled with the student's Name, ID, Department, and official recipient title.
- **FR-15 (Teacher & Staff Notice Drafter):** Teachers and Staff can switch the chat mode to **"Draft Official Notice / Quiz"** to generate formatted bilingual notices or syllabus-aligned exam questions.

---

## 5. Non-Functional Requirements (NFR)
- **NFR-01 (Zero-Cost Operation):** The entire system must run within the free tiers of Groq API, Supabase, Cloudflare R2, and Vercel/Render.
- **NFR-02 (Inference Speed):** First-token latency (TTFT) for chat responses must be `< 1.2 seconds` using Groq LPU streaming.
- **NFR-03 (Rate-Limit Resiliency):** The backend must implement a token-bucket rate limiter and automatic model fallback (`openai/gpt-oss-120b` -> `meta-llama/llama-4-maverick` -> `meta-llama/llama-4-scout`) if a specific Groq model hits per-minute token limits.
- **NFR-04 (Bilingual OCR Accuracy):** Extraction accuracy on clear printed Bengali and English PDFs/images must exceed `95%` character accuracy and preserve table row/column alignment.
""",

    "database.md": """# Database Schema & Vector Store Design (`database.md`)

## 1. Database Engine & Extensions
- **Database:** PostgreSQL 16 (Hosted on Supabase Free Tier)
- **Required Extensions:**
  - `vector` (`pgvector` for 1024-dimensional `BAAI/bge-m3` embeddings)
  - `pg_trgm` (Trigram matching for fuzzy Bengali/English text and course codes like `CSE-301`)
  - `uuid-ossp` (UUID generation)

---

## 2. Entity-Relationship Diagram (ERD)

```mermaid
erDiagram
    DEPARTMENTS ||--o{ USERS : "belongs_to"
    DEPARTMENTS ||--o{ DOCUMENTS : "scoped_to"
    USERS ||--o{ DOCUMENTS : "uploads"
    CATEGORIES ||--o{ CATEGORIES : "parent_of"
    CATEGORIES ||--o{ DOCUMENTS : "categorizes"
    DOCUMENTS ||--o{ DOCUMENT_CHUNKS : "split_into"
    DOCUMENTS ||--o| DOCUMENTS : "supersedes"
    USERS ||--o{ CHAT_SESSIONS : "initiates"
    CHAT_SESSIONS ||--o{ CHAT_MESSAGES : "contains"
    CHAT_MESSAGES ||--o{ MESSAGE_CITATIONS : "references"
    DOCUMENT_CHUNKS ||--o{ MESSAGE_CITATIONS : "cited_in"
    CATEGORIES ||--o{ KNOWLEDGE_GAPS : "missing_in"

    DEPARTMENTS {
        uuid id PK
        varchar code UK "e.g., CSE, EEE, BBA, ADMIN"
        varchar name_en
        varchar name_bn
    }

    USERS {
        uuid id PK
        varchar email UK
        varchar full_name
        varchar university_id UK "Student ID or Employee ID"
        user_role role "ADMIN | TEACHER | STAFF | STUDENT"
        account_status status "PENDING | ACTIVE | SUSPENDED"
        uuid department_id FK
        varchar batch_session "e.g., 2023-24 (for Students)"
        int current_semester
        varchar preferred_lang "bn | en"
        timestamptz created_at
    }

    CATEGORIES {
        uuid id PK
        uuid parent_id FK "Nullable for Sub-Categories"
        varchar slug UK
        varchar name_en
        varchar name_bn
        user_role[] allowed_upload_roles "e.g., {TEACHER, STAFF}"
        boolean is_active
        int display_order
    }

    DOCUMENTS {
        uuid id PK
        varchar title_en
        varchar title_bn
        uuid category_id FK
        uuid department_id FK "NULL means University-Wide"
        uuid uploaded_by FK
        user_role uploader_role "TEACHER | STAFF | ADMIN"
        file_format file_type "PDF | IMAGE_JPG | IMAGE_PNG | IMAGE_WEBP"
        text file_url "Supabase Storage URL"
        int page_count
        varchar target_batch "e.g., ALL, 2024, 3rd_Year"
        varchar course_code "e.g., CSE-302 (Nullable)"
        doc_status status "PROCESSING | ACTIVE | ARCHIVED | FAILED"
        uuid supersedes_doc_id FK "Self-ref for new curriculum"
        date effective_from
        date expires_at "Nullable auto-expiry for notices"
        jsonb ocr_metadata "Engine used, confidence, Bijoy flag"
        timestamptz created_at
    }

    DOCUMENT_CHUNKS {
        uuid id PK
        uuid document_id FK
        uuid category_id FK "Denormalized for fast pre-filtering"
        uuid department_id FK "Denormalized for fast pre-filtering"
        int page_number
        int chunk_index
        text content_markdown "Clean UTF-8 BN/EN Markdown"
        vector_1024 embedding "BAAI/bge-m3 1024-dim vector"
        tsvector fts_tokens "Full-text search vector"
        jsonb bbox_coords "Optional bounding box for image/PDF highlight"
    }

    CHAT_SESSIONS {
        uuid id PK
        uuid user_id FK
        varchar title
        uuid[] selected_category_ids "Categories scoped by user"
        uuid scoped_department_id FK
        varchar scoped_batch
        timestamptz updated_at
    }

    CHAT_MESSAGES {
        uuid id PK
        uuid session_id FK
        varchar sender "USER | ASSISTANT"
        text content
        varchar detected_language "bn | en | banglish"
        int latency_ms
        varchar groq_model_used
        timestamptz created_at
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
        varchar status "OPEN | RESOLVED_BY_UPLOAD | DISMISSED"
        uuid resolved_by_doc_id FK
        timestamptz created_at
    }
```

---

## 3. Production SQL DDL Script (PostgreSQL + `pgvector`)

```sql
-- 1. Enable Extensions
CREATE EXTENSION IF NOT EXISTS "uuid-ossp";
CREATE EXTENSION IF NOT EXISTS "vector";
CREATE EXTENSION IF NOT EXISTS "pg_trgm";

-- 2. Define Enums for the 4 Roles & Document States
CREATE TYPE user_role AS ENUM ('ADMIN', 'TEACHER', 'STAFF', 'STUDENT');
CREATE TYPE account_status AS ENUM ('PENDING', 'ACTIVE', 'SUSPENDED');
CREATE TYPE file_format AS ENUM ('PDF', 'IMAGE_JPG', 'IMAGE_PNG', 'IMAGE_WEBP');
CREATE TYPE doc_status AS ENUM ('PROCESSING', 'ACTIVE', 'ARCHIVED', 'FAILED');

-- 3. Departments Table
CREATE TABLE departments (
    id UUID PRIMARY KEY DEFAULT uuid_generate_v4(),
    code VARCHAR(20) UNIQUE NOT NULL, -- e.g., 'CSE', 'EEE', 'BBA', 'REGISTRAR'
    name_en VARCHAR(150) NOT NULL,
    name_bn VARCHAR(150) NOT NULL,
    created_at TIMESTAMPTZ DEFAULT NOW()
);

-- 4. Users Table (Supports all 4 User Types)
CREATE TABLE users (
    id UUID PRIMARY KEY DEFAULT uuid_generate_v4(),
    email VARCHAR(255) UNIQUE NOT NULL,
    full_name VARCHAR(150) NOT NULL,
    university_id VARCHAR(50) UNIQUE NOT NULL, -- Student ID or Staff/Faculty ID
    role user_role NOT NULL DEFAULT 'STUDENT',
    status account_status NOT NULL DEFAULT 'ACTIVE', -- TEACHER/STAFF default to PENDING in app logic
    department_id UUID REFERENCES departments(id) ON DELETE SET NULL,
    batch_session VARCHAR(30), -- e.g., '2024-25' (for students)
    current_semester INT CHECK (current_semester BETWEEN 1 AND 12),
    preferred_lang VARCHAR(5) DEFAULT 'en' CHECK (preferred_lang IN ('bn', 'en')),
    created_at TIMESTAMPTZ DEFAULT NOW(),
    updated_at TIMESTAMPTZ DEFAULT NOW()
);

-- 5. Hierarchical Categories Table
CREATE TABLE categories (
    id UUID PRIMARY KEY DEFAULT uuid_generate_v4(),
    parent_id UUID REFERENCES categories(id) ON DELETE CASCADE,
    slug VARCHAR(100) UNIQUE NOT NULL,
    name_en VARCHAR(120) NOT NULL,
    name_bn VARCHAR(120) NOT NULL,
    description_en TEXT,
    description_bn TEXT,
    allowed_upload_roles user_role[] NOT NULL DEFAULT '{ADMIN,TEACHER,STAFF}',
    is_active BOOLEAN DEFAULT TRUE,
    display_order INT DEFAULT 0,
    created_at TIMESTAMPTZ DEFAULT NOW()
);

-- 6. Documents Table (Uploaded by Teachers & Staff)
CREATE TABLE documents (
    id UUID PRIMARY KEY DEFAULT uuid_generate_v4(),
    title_en VARCHAR(300) NOT NULL,
    title_bn VARCHAR(300),
    category_id UUID NOT NULL REFERENCES categories(id) ON DELETE RESTRICT,
    department_id UUID REFERENCES departments(id) ON DELETE SET NULL, -- NULL = All Departments
    uploaded_by UUID NOT NULL REFERENCES users(id) ON DELETE RESTRICT,
    uploader_role user_role NOT NULL CHECK (uploader_role IN ('ADMIN', 'TEACHER', 'STAFF')),
    file_type file_format NOT NULL,
    file_url TEXT NOT NULL,
    file_size_bytes BIGINT,
    page_count INT DEFAULT 1,
    target_batch VARCHAR(50) DEFAULT 'ALL', -- e.g., 'ALL', '2023-24'
    target_semester INT, -- NULL = All semesters
    course_code VARCHAR(30), -- e.g., 'CSE-301'
    status doc_status NOT NULL DEFAULT 'PROCESSING',
    supersedes_doc_id UUID REFERENCES documents(id) ON DELETE SET NULL,
    effective_from DATE DEFAULT CURRENT_DATE,
    expires_at DATE, -- Auto-hide expired notices when < CURRENT_DATE
    ocr_metadata JSONB DEFAULT '{}'::JSONB, -- {"engine": "llama-4-scout", "bijoy_converted": false}
    created_at TIMESTAMPTZ DEFAULT NOW(),
    updated_at TIMESTAMPTZ DEFAULT NOW()
);

-- 7. Document Chunks Table (Bilingual Vector + Keyword Store)
CREATE TABLE document_chunks (
    id UUID PRIMARY KEY DEFAULT uuid_generate_v4(),
    document_id UUID NOT NULL REFERENCES documents(id) ON DELETE CASCADE,
    -- Denormalized filter columns for ultra-fast Category & Department pre-filtering
    category_id UUID NOT NULL REFERENCES categories(id) ON DELETE CASCADE,
    department_id UUID REFERENCES departments(id) ON DELETE SET NULL,
    page_number INT NOT NULL DEFAULT 1,
    chunk_index INT NOT NULL,
    content_markdown TEXT NOT NULL,
    embedding VECTOR(1024) NOT NULL, -- BAAI/bge-m3 1024 dimensions
    fts_tokens TSVECTOR GENERATED ALWAYS AS (to_tsvector('simple', content_markdown)) STORED,
    bbox_coords JSONB, -- Optional [{"x1":0, "y1":0, "x2":100, "y2":100}]
    created_at TIMESTAMPTZ DEFAULT NOW()
);

-- 8. Chat Sessions (Scoped by Selected Categories)
CREATE TABLE chat_sessions (
    id UUID PRIMARY KEY DEFAULT uuid_generate_v4(),
    user_id UUID NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    title VARCHAR(200) DEFAULT 'New Inquiry',
    selected_category_ids UUID[] NOT NULL DEFAULT '{}', -- Empty array = Search All Categories
    scoped_department_id UUID REFERENCES departments(id) ON DELETE SET NULL,
    scoped_batch VARCHAR(50),
    created_at TIMESTAMPTZ DEFAULT NOW(),
    updated_at TIMESTAMPTZ DEFAULT NOW()
);

-- 9. Chat Messages
CREATE TABLE chat_messages (
    id UUID PRIMARY KEY DEFAULT uuid_generate_v4(),
    session_id UUID NOT NULL REFERENCES chat_sessions(id) ON DELETE CASCADE,
    sender VARCHAR(15) NOT NULL CHECK (sender IN ('USER', 'ASSISTANT')),
    content TEXT NOT NULL,
    detected_language VARCHAR(15) DEFAULT 'en',
    groq_model_used VARCHAR(100),
    latency_ms INT,
    created_at TIMESTAMPTZ DEFAULT NOW()
);

-- 10. Message Citations (Links AI Answers to Exact PDF Page / Image)
CREATE TABLE message_citations (
    id UUID PRIMARY KEY DEFAULT uuid_generate_v4(),
    message_id UUID NOT NULL REFERENCES chat_messages(id) ON DELETE CASCADE,
    chunk_id UUID NOT NULL REFERENCES document_chunks(id) ON DELETE CASCADE,
    document_id UUID NOT NULL REFERENCES documents(id) ON DELETE CASCADE,
    page_number INT NOT NULL,
    similarity_score FLOAT NOT NULL
);

-- 11. Knowledge Gaps (Tracks Unanswered Student Queries for Staff/Teachers)
CREATE TABLE knowledge_gaps (
    id UUID PRIMARY KEY DEFAULT uuid_generate_v4(),
    user_id UUID REFERENCES users(id) ON DELETE SET NULL,
    category_id UUID REFERENCES categories(id) ON DELETE SET NULL,
    department_id UUID REFERENCES departments(id) ON DELETE SET NULL,
    raw_query TEXT NOT NULL,
    translated_query_en TEXT,
    status VARCHAR(30) DEFAULT 'OPEN' CHECK (status IN ('OPEN', 'RESOLVED_BY_UPLOAD', 'DISMISSED')),
    resolved_by_doc_id UUID REFERENCES documents(id) ON DELETE SET NULL,
    created_at TIMESTAMPTZ DEFAULT NOW()
);

-- 12. Performance Indexes
-- HNSW Vector Index for fast cosine similarity search
CREATE INDEX idx_chunks_embedding_hnsw ON document_chunks 
USING hnsw (embedding vector_cosine_ops) WITH (m = 16, ef_construction = 64);

-- GIN Indexes for Hybrid Full-Text & Trigram Search (Bengali + English + Course Codes)
CREATE INDEX idx_chunks_fts ON document_chunks USING gin (fts_tokens);
CREATE INDEX idx_chunks_trgm ON document_chunks USING gin (content_markdown gin_trgm_ops);

-- Composite B-Tree Indexes for Category & Department Pre-Filtering
CREATE INDEX idx_chunks_cat_dept ON document_chunks (category_id, department_id);
CREATE INDEX idx_docs_active_lookup ON documents (status, category_id, department_id, expires_at);
```

---

## 4. Category-Scoped Hybrid Search RPC Function (Supabase / Postgres)

This SQL function runs inside PostgreSQL and performs **Reciprocal Rank Fusion (RRF)** combining `bge-m3` semantic vector search with exact keyword/course-code matching, strictly filtered by the categories the Student, Teacher, or Staff selected in the Next.js UI:

```sql
CREATE OR REPLACE FUNCTION hybrid_category_rag_search(
    query_embedding VECTOR(1024),
    query_text TEXT,
    filter_category_ids UUID[] DEFAULT NULL,
    filter_department_id UUID DEFAULT NULL,
    match_count INT DEFAULT 6,
    rrf_k INT DEFAULT 60
)
RETURNS TABLE (
    chunk_id UUID,
    document_id UUID,
    title_en VARCHAR,
    title_bn VARCHAR,
    file_url TEXT,
    file_type file_format,
    uploader_role user_role,
    page_number INT,
    content_markdown TEXT,
    rrf_score FLOAT
)
LANGUAGE sql STABLE
AS $$ WITH semantic_search AS ( SELECT dc.id, ROW_NUMBER() OVER (ORDER BY dc.embedding <=> query_embedding) AS rank_ix FROM document_chunks dc JOIN documents d ON d.id = dc.document_id WHERE d.status = 'ACTIVE' AND (d.expires_at IS NULL OR d.expires_at >= CURRENT_DATE) AND (filter_category_ids IS NULL OR cardinality(filter_category_ids) = 0 OR dc.category_id = ANY(filter_category_ids)) AND (filter_department_id IS NULL OR dc.department_id IS NULL OR dc.department_id = filter_department_id) ORDER BY dc.embedding <=> query_embedding LIMIT match_count * 3 ), keyword_search AS ( SELECT dc.id, ROW_NUMBER() OVER (ORDER BY ts_rank_cd(dc.fts_tokens, plainto_tsquery('simple', query_text)) DESC) AS rank_ix FROM document_chunks dc JOIN documents d ON d.id = dc.document_id WHERE d.status = 'ACTIVE' AND (d.expires_at IS NULL OR d.expires_at >= CURRENT_DATE) AND (filter_category_ids IS NULL OR cardinality(filter_category_ids) = 0 OR dc.category_id = ANY(filter_category_ids)) AND (filter_department_id IS NULL OR dc.department_id IS NULL OR dc.department_id = filter_department_id) AND ( dc.fts_tokens @@ plainto_tsquery('simple', query_text) OR dc.content_markdown ILIKE '\%' \vert{}\vert{} query_text \vert{}\vert{} '\%' ) LIMIT match_count * 3 ) SELECT dc.id AS chunk_id, d.id AS document_id, d.title_en, d.title_bn, d.file_url, d.file_type, d.uploader_role, dc.page_number, dc.content_markdown, COALESCE(1.0 / (rrf_k + s.rank_ix), 0.0) + COALESCE(1.0 / (rrf_k + k.rank_ix), 0.0) AS rrf_score FROM semantic_search s FULL OUTER JOIN keyword_search k ON s.id = k.id JOIN document_chunks dc ON dc.id = COALESCE(s.id, k.id) JOIN documents d ON d.id = dc.document_id ORDER BY rrf_score DESC LIMIT match_count; $$;
```
"""
}

def build_zip(zip_filename="university_rag_docs.zip", output_dir="docs"):
    os.makedirs(output_dir, exist_ok=True)
    with zipfile.ZipFile(zip_filename, "w", zipfile.ZIP_DEFLATED) as zf:
        for filename, content in DOCS.items():
            clean_content = content.strip() + "\n"
            # Write to ./docs/ folder
            filepath = os.path.join(output_dir, filename)
            with open(filepath, "w", encoding="utf-8") as f:
                f.write(clean_content)
            # Add to .zip archive
            zf.writestr(filename, clean_content)
            print(f"✔ Added: {filename} ({len(clean_content.encode('utf-8')):,} bytes)")
    print(f"\n🎉 Successfully created '{zip_filename}' and extracted files into './{output_dir}/'!")

if __name__ == "__main__":
    build_zip()