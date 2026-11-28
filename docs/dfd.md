# UniVerse RAG — Data Flow Diagrams

> **Version:** MVP v1 (Historical — superseded by v2.1 TokenHarbor gateway & concurrent ingestion architecture) · Notations are Mermaid; every process maps to a real module in `architecture.md` §5.
> Companion: `architecture.md` · `database.md` · `prd.md` · `agent.md`

---

## 1. Level 0 — Context Diagram

System boundary and external entities. Only five external actors, and only one third-party service is reachable directly (the LLM gateway), which is the point of the design.

```mermaid
flowchart LR
    Student(["👨‍🎓 Student"])
    Teacher(["👩‍🏫 Teacher"])
    Staff(["🧑‍💼 Staff"])
    Admin(["🛡️ Admin"])
    LLM(["⚡ LLM Gateway<br/>(Groq → Gemini → OpenRouter)"])
    Storage(["🗄️ Supabase Storage<br/>(originals)"])

    System(("🏛️ UniVerse RAG"))

    Student -- "1. Category scope + query (BN/EN/Banglish)" --> System
    System -- "2. Streamed answer + citations" --> Student

    Teacher -- "3. Academic docs + category tags" --> System
    Teacher -- "4. Questions / scope" --> System
    System -- "5. Ingest status + answers" --> Teacher

    Staff -- "6. Admin docs, notice photos + tags" --> System
    System -- "7. Ingest status + answers" --> Staff

    Admin -- "8. Approvals, taxonomy, archive" --> System
    System -- "9. Gap report + audit info" --> Admin

    System -- "10. Low-confidence OCR / borderline grading / synthesis" --> LLM
    LLM -- "11. Extracted text, verdicts, tokens" --> System

    System -- "12. Presigned read / write" --> Storage
```

Note that embeddings and OCR do **not** leave the system — that is a deliberate boundary, not an omission.

---

## 2. Level 1 — System Overview

Five processes, six stores.

```mermaid
flowchart TB
    Student(["👨‍🎓 Student"])
    Teacher(["👩‍🏫 Teacher"])
    Staff(["🧑‍💼 Staff"])
    Admin(["🛡️ Admin"])
    LLM(["⚡ LLM Gateway"])

    P1["P1: Auth, RBAC<br/>& Taxonomy"]
    P2["P2: Ingestion<br/>(extract → chunk → embed)"]
    P3["P3: Retrieval<br/>(normalize → hybrid search → rerank)"]
    P4["P4: Answer Synthesis<br/>& Citations"]
    P5["P5: Gap Logging<br/>& Admin Review"]

    D1[("D1: profiles, departments,<br/>categories")]
    D2[("D2: Storage — originals")]
    D3[("D3: documents, document_chunks<br/>(pgvector)")]
    D4[("D4: chat_sessions, chat_messages,<br/>message_citations")]
    D5[("D5: knowledge_gaps")]
    D6[("D6: query_cache, ingest_jobs")]

    Admin -->|approve, taxonomy| P1
    Student & Teacher & Staff -->|login| P1
    P1 <--> D1

    Teacher & Staff -->|file + category| P2
    P2 -->|original bytes| D2
    P2 <-->|vision fallback| LLM
    P2 -->|chunks + vectors| D3
    P2 -->|job progress| D6
    P2 -->|invalidate scope| D6

    Student & Teacher & Staff -->|query + filters| P3
    P3 <-->|"normalize (conditional)"| LLM
    P3 <-->|RRF top-50 pool| D3
    P3 -->|top-6 chunks| P4

    P4 <-->|synthesize| LLM
    P4 -->|citations| D3
    P4 -->|signed URL request| D2
    P4 -->|answer + citations| Student & Teacher & Staff
    P4 --> D4

    P4 -->|low score| P5
    P5 --> D5
    D5 -->|gap report| Admin
    Admin -->|assign / resolve| P5
```

---

## 3. Level 2A — Ingestion Pipeline (P2 expanded)

```mermaid
flowchart LR
    Uploader(["👩‍🏫 Teacher / 🧑‍💼 Staff"])
    P2_0("2.1 Validate<br/>ext / MIME / size / hash")
    P2_1("2.2 Store original<br/>& create job")
    P2_2{"2.3 Route by type<br/>& encoding"}
    P2_3A("2.4a PyMuPDF<br/>digital text")
    P2_3B("2.4b Tesseract 5<br/>ben+eng OCR")
    P2_3C("2.4c python-docx / txt")
    P2_4("2.5 Vision fallback<br/>(confidence < 0.60)")
    P2_5("2.6 Markdown normalize<br/>table preservation")
    P2_6("2.7 Structural chunking<br/>600 / 100")
    P2_7("2.8 Batch embed<br/>Qwen3-Embedding")
    P2_8("2.9 Transactional write<br/>chunks + ACTIVE")

    D2[("D2: Storage")]
    D3[("D3: documents, chunks")]
    D6[("D6: ingest_jobs, query_cache")]
    Groq(["⚡ Vision model"])

    Uploader -->|file + metadata| P2_0
    P2_0 -->|reject: reason| Uploader
    P2_0 -->|accepted| P2_1
    P2_1 -->|original| D2
    P2_1 -->|job row QUEUED| D6
    P2_1 --> P2_2
    P2_2 -->|text PDF| P2_3A
    P2_2 -->|scanned PDF / image| P2_3B
    P2_2 -->|docx / txt| P2_3C
    P2_3B -->|low confidence| P2_4
    P2_4 <-->|page image| Groq
    P2_3A --> P2_5
    P2_3C --> P2_5
    P2_4 -->|high-fidelity markdown| P2_5
    P2_5 --> P2_6
    P2_6 -->|chunks| P2_7
    P2_7 -->|vectors| P2_8
    P2_8 --> D3
    P2_8 -->|progress 100| D6
    P2_8 -->|evict stale cache| D6
    P2_8 -->|status ACTIVE| Uploader
```

### 3.1 Job state machine

```mermaid
stateDiagram-v2
    [*] --> QUEUED
    QUEUED --> RUNNING: worker picks up
    RUNNING --> SUCCEEDED: chunks committed
    RUNNING --> QUEUED: retryable error (attempts < 3)
    RUNNING --> FAILED: attempts = 3 / fatal error
    FAILED --> QUEUED: manual retry by owner/admin
    SUCCEEDED --> [*]
```

Document status moves in lockstep:

```mermaid
stateDiagram-v2
    [*] --> PROCESSING
    PROCESSING --> ACTIVE: ingestion succeeded
    PROCESSING --> FAILED: ingestion failed
    ACTIVE --> ARCHIVED: superseded by newer doc / manual archive
    ARCHIVED --> ACTIVE: restored
    FAILED --> PROCESSING: retry
    ACTIVE --> [*]: hard delete
```

`EXPIRED` is **not** a status. Expiry is time-based (`expires_at < CURRENT_DATE`) and evaluated at query time, so no scheduler is needed.

---

## 4. Level 2B — Chat & Retrieval (P3 + P4 expanded)

```mermaid
flowchart LR
    User(["👨‍🎓 Student / 👩‍🏫 Teacher / 🧑‍💼 Staff"])
    P3_0("3.1 Resolve scope<br/>categories / dept / batch / lang")
    P3_1("3.2 Cache lookup")
    P3_2("3.3 Detect script<br/>(BN / EN / Banglish)")
    P3_3("3.4 Normalize query<br/>(conditional LLM)")
    P3_4("3.5 Hybrid RRF search<br/>top 50")
    P3_5("3.6 Rerank<br/>shortlist → top 6")
    P4_1{"3.7 Score gate"}
    P4_2("3.8 LLM grade<br/>(borderline only)")
    P4_3("3.9 Log knowledge gap")
    P4_4("3.10 Stream synthesis<br/>with [n] markers")
    P4_5("3.11 Persist message<br/>+ citations")

    Groq(["⚡ LLM Gateway"])
    D3[("D3: chunks + docs")]
    D4[("D4: chat tables")]
    D5[("D5: knowledge_gaps")]
    D6[("D6: query_cache")]

    User -->|"query + filters"| P3_0
    P3_0 --> P3_1
    P3_1 -->|HIT| P4_4
    P3_1 -->|MISS| P3_2
    P3_2 --> P3_3
    P3_3 <-->|Banglish only| Groq
    P3_3 --> P3_4
    P3_4 <-->|RRF SQL| D3
    P3_4 --> P3_5
    P3_5 -->|"ranked 6"| P4_1
    P4_1 -->|"score ≥ T_HIGH"| P4_4
    P4_1 -->|"T_LOW ≤ score < T_HIGH"| P4_2
    P4_2 <-->|verify grounding| Groq
    P4_2 -->|answerable| P4_4
    P4_2 -->|not answerable| P4_3
    P4_1 -->|"score < T_LOW"| P4_3
    P4_3 --> D5
    P4_3 --> P4_4
    P4_4 <-->|token stream| Groq
    P4_4 -->|"SSE tokens + citations"| User
    P4_4 --> P4_5
    P4_5 --> D4
    P4_5 -->|store answer| D6
```

### 4.1 SSE event sequence

```mermaid
sequenceDiagram
    participant C as Next.js client
    participant A as FastAPI
    participant G as LangGraph
    participant D as Postgres
    participant L as LLM Gateway

    C->>A: POST /chat/stream {query, filters}
    A->>D: load session + last 6 messages
    A->>D: cache lookup
    D-->>A: MISS
    A->>G: invoke(state)
    G->>G: normalize (skip if EN/BN)
    G->>D: hybrid_category_rag_search
    D-->>G: top 50 chunks + rrf/dense scores
    G->>G: rerank → top 6
    alt top_score ≥ T_HIGH
        G->>L: synthesize stream
    else borderline
        G->>L: grade chunks
        L-->>G: answerable
        G->>L: synthesize stream
    else below T_LOW
        G->>D: INSERT knowledge_gaps
        G->>L: synthesize refusal (grounded)
    end
    L-->>G: token deltas
    G-->>A: token deltas
    A-->>C: event: token
    G-->>A: citations[]
    A-->>C: event: citations
    A->>D: persist message + citations + cache
    A-->>C: event: done
```

---

## 5. Level 2C — Admin Operations (P1 + P5)

```mermaid
flowchart LR
    Admin(["🛡️ Admin"])
    A1("5.1 Approve / suspend<br/>account")
    A2("5.2 Category CRUD<br/>& reorder")
    A3("5.3 Archive / delete<br/>document")
    A4("5.4 Review gap list")
    A5("5.5 Assign gap to<br/>staff/teacher")

    D1[("D1: profiles, categories")]
    D3[("D3: documents, chunks")]
    D5[("D5: knowledge_gaps")]
    D2[("D2: Storage")]

    Admin --> A1
    Admin --> A2
    Admin --> A3
    Admin --> A4
    A1 --> D1
    A2 --> D1
    A3 -->|status / delete| D3
    A3 -->|delete object| D2
    A4 --> D5
    A4 --> A5
    A5 --> D5
    D5 -->|"resolve on matching new doc"| A3
```

---

## 6. Data Dictionary

### 6.1 Inbound payloads

| Flow | Source → Destination | Shape |
| :--- | :--- | :--- |
| `UploadRequest` | Teacher/Staff → `POST /documents` | `{ file: Binary, title_en: str, title_bn?: str, category_id: uuid, department_id?: uuid, target_batch: str, target_semester?: int, course_code?: str, effective_from?: date, expires_at?: date, supersedes_doc_id?: uuid }` |
| `ChatRequest` | Client → `POST /chat/stream` | `{ session_id?: uuid, query: str, selected_category_ids: uuid[], department_id?: uuid, batch?: str, lang: "auto"\|"bn"\|"en" }` |
| `ScopeUpdate` | Client → `PATCH /sessions/{id}` | `{ selected_category_ids: uuid[], department_id?: uuid, batch?: str, lang: str }` |
| `ApprovalRequest` | Admin → `POST /admin/users/{id}/approve` | `{ role: "TEACHER"\|"STAFF", department_id?: uuid }` |

### 6.2 Internal flows

| Flow | Shape | Notes |
| :--- | :--- | :--- |
| `ExtractedPage` | `{ doc_id, page_number, markdown, method: "pymupdf"\|"tesseract"\|"vision"\|"docx", confidence: float, has_tables: bool }` | `confidence` is `1.0` for text-native sources |
| `Chunk` | `{ document_id, category_id, department_id, page_number, chunk_index, section_title, content_markdown }` | embeddings generated separately, batch of 32 |
| `RetrievedChunk` | `{ chunk_id, document_id, title_en, title_bn, file_url, file_type, page_number, section_title, content_markdown, rrf_score, dense_score, rerank_score? }` | `file_url` is a storage path, never a URL |
| `AgentState` | `{ messages[], raw_query, search_queries[], filters, chunks[], top_score, verdict, answer, citations[] }` | LangGraph `TypedDict` |

### 6.3 Outbound payloads

| Flow | Shape |
| :--- | :--- |
| `CitationEvent` | `[{ n: int, doc_id: uuid, chunk_id: uuid, title: str, category: str, file_type: "pdf"\|"image", page: int, snippet: str }]` |
| `DocumentStatus` | `{ doc_id, status, stage, progress, error? }` |
| `GapReport` | `{ category, count, top_queries: [{ raw_query, language, last_seen }] }` |
| `SignedUrl` | `{ url, expires_in: 900 }` |

### 6.4 Retention rules

| Data | Retention | Reason |
| :--- | :--- | :--- |
| Raw uploads | Until document deleted | Citation viewer needs the original forever |
| Chunks | Cascade with document | No orphan vectors |
| Chat sessions | 12 months, then purge (manual for MVP) | Privacy |
| Knowledge gaps | Indefinite | They are the product insight |
| Query cache | 14 days TTL | Stale answers are worse than slow ones |
| Ingest jobs | 30 days | Debugging only |
