# UniVerse RAG — Product Requirements Document

> **Version:** MVP v1 (Historical — superseded by v2.1 TokenHarbor + 7-group taxonomy + student moderation policy in `README.md` and `docs/architecture.md`) · **Last updated:** 2026-10-25
> Companion: `architecture.md` (how) · `database.md` (data) · `dfd.md` (flows) · `agent.md` (build rules)

---

## 1. Product Overview

**Name:** UniVerse RAG — Bilingual University Knowledge & Operations Agent
**One-liner:** Ask the university a question in Bengali, English, or Banglish, pick the category you care about, and get an answer with a clickable link to the exact PDF page or noticeboard photo it came from.

### 1.1 Problem

University information is scattered across PDFs on departmental websites, scanned notices on physical boards, Facebook groups, and staff memory. Students ask the same 50 questions each semester; the answers already exist in documents nobody can search, especially when the document is a phone photo of a Bengali notice.

### 1.2 Insight

The bottleneck is not retrieval quality — it is **ingestion quality**. A Bengali notice photographed at an angle, or a legacy PDF with broken font encoding, is invisible to every search system. Fix extraction and categorisation, and retrieval becomes almost easy.

### 1.3 Non-goals

- Not a general-purpose chatbot. If a question is outside the uploaded corpus, the system says so.
- Not a student information system. No grades, no registration, no payments.
- Not multilingual beyond Bengali/English/Banglish.
- No voice, no document generation, no analytics dashboards in v1 (see §9).

---

## 2. Personas

### 2.1 `STAFF` — Registrar, Accounts, Exam Controller, Hall Provost
**Today:** answers the same questions by phone all day; uploads scans that nobody can find again.
**Needs:** put a document in one place, tag it once, stop repeating themselves.
**Wins if:** they can upload a notice photo from their phone in under 30 seconds and it becomes answerable.

### 2.2 `TEACHER` — Faculty, Course Coordinator, Curriculum Committee
**Today:** students ask about syllabus changes and prerequisites; old vs new curriculum documents are indistinguishable.
**Needs:** versioning ("this supersedes the 2021 curriculum"), batch/semester scoping.
**Wins if:** a student asking "is Machine Learning in the new curriculum?" gets the right document version.

### 2.3 `STUDENT` — Undergraduate / Postgraduate
**Today:** hunts through Facebook groups and noticeboards; doesn't know which office to ask.
**Needs:** ask in their own words (often Banglish), get a cited answer, see the proof.
**Wins if:** they never have to trust the AI — they can click and read the source themselves.

### 2.4 `ADMIN` — IT / Department Head
**Today:** can't tell who is a real teacher; has no visibility into what students ask that the university fails to document.
**Needs:** approvals, taxonomy control, a list of unanswered questions.
**Wins if:** the knowledge-gap list becomes a to-do list for the registrar.

---

## 3. Goals & Success Metrics

| Goal | Metric | Target |
| :--- | :--- | :--- |
| Answers are grounded | Citation-validity rate (manual spot check, 30 samples) | ≥ 95% |
| Retrieval works | `recall@6` on golden set | ≥ 0.80 |
| Retrieval works (bilingual) | `recall@6` on Bengali-only and Banglish subsets | ≥ 0.75 each |
| No hallucination on gaps | Refusal correctness on 5 unanswerable queries | 5/5 |
| Fast enough to feel instant | Time to first token | < 1.5 s (warm) |
| Upload is not scary | Scan → searchable | < 3 min for a 2-page photo |
| Cheap enough to keep | Groq calls per chat turn | ≤ 2 (goal: 1) |
| Repeat questions are free | Query-cache hit rate after 2 weeks | ≥ 25% |

---

## 4. User Stories & Acceptance Criteria

### 4.1 Authentication

**US-01** — As a new user I can register with my email and ID so that I am recognised by role.
- [ ] Registration accepts any well-formed email (domain restrictions deferred).
- [ ] `STUDENT` becomes `ACTIVE` immediately.
- [ ] `TEACHER`/`STAFF` become `PENDING` and see a "waiting for approval" screen, not an error.
- [ ] `PENDING` users cannot upload or chat.

**US-02** — As an admin I can approve or reject pending staff/teacher accounts.
- [ ] List shows name, ID, requested role, department, timestamp.
- [ ] Approving grants access **without requiring the user to log out and back in**.
- [ ] Rejection sets `SUSPENDED` with a reason stored.

### 4.2 Upload & Ingestion

**US-03** — As a teacher I can upload a PDF or a photo of a notice and tag it once.
- [ ] Accepts `.pdf .jpg .jpeg .png .webp .docx .txt`, ≤25 MB each, ≤10 files per request.
- [ ] Rejects wrong extension, wrong MIME, and file-size overflow with a specific message.
- [ ] Requires category, department (or "All"), batch (or "All") before submit.
- [ ] Returns immediately; UI shows per-file progress (`queued → extracting → embedding → active`).
- [ ] Duplicate file (same SHA-256) is rejected with "this document already exists" + link to it.

**US-04** — As staff uploading a photo, I get the text extracted without retyping it.
- [ ] Bengali + English text both extracted from a photographed notice.
- [ ] Tables (exam schedules, fee structures) survive as markdown tables, not run-on text.
- [ ] If OCR confidence is low, the system retries with the vision model automatically.
- [ ] Original image is preserved and viewable from any citation.

**US-05** — As a teacher I can mark a new curriculum as superseding an old one.
- [ ] Selecting a document to supersede auto-archives it (`status='ARCHIVED'`).
- [ ] Archived documents never appear in default retrieval.
- [ ] The old document remains downloadable from the archive list.

**US-06** — As staff I can set an expiry date so a stale notice stops appearing.
- [ ] After `expires_at`, the document is excluded from retrieval automatically.
- [ ] No cron job required — the filter is in the retrieval query.

### 4.3 Chat

**US-07** — As a student I pick categories, then ask a question.
- [ ] Category pills are shown before the first message and remain toggleable mid-conversation.
- [ ] Empty selection = search all categories (clearly labelled).
- [ ] Optional department + semester filters narrow results.
- [ ] Changing filters mid-conversation is reflected in the next answer.

**US-08** — As a student I can ask in Banglish and get a Bengali answer.
- [ ] `"CSE 2nd year er notun curriculum e ML ache?"` retrieves the ML curriculum chunk.
- [ ] Response language follows the session toggle (BN/EN/auto).
- [ ] A language toggle in the composer overrides per message.

**US-09** — As a student I can verify every claim.
- [ ] Each factual sentence carries `[n]`.
- [ ] Clicking `[n]` opens a drawer on the exact PDF page or the original image.
- [ ] Drawer shows document title, category, upload date, uploader role.
- [ ] Signed URL expires; no public link is ever exposed.

**US-10** — As a student asking about something undocumented, I get an honest answer.
- [ ] Response states no official document in the selected categories covers this.
- [ ] Suggests broadening the category filter.
- [ ] A `knowledge_gaps` row is written with the query and scope.
- [ ] No invented fee, date, room number, or course code.

**US-11** — As any user, my conversation persists.
- [ ] Sessions are listed in a sidebar with an auto-generated title.
- [ ] Reopening a session restores messages and citations.
- [ ] Deleting a session removes its messages and citations.

### 4.4 Admin

**US-12** — As an admin I manage the taxonomy.
- [ ] Create/edit/reorder/deactivate categories and sub-categories (BN + EN names).
- [ ] Set which roles may upload into a category.
- [ ] Deactivating a category hides it from upload and filters but does not delete documents.

**US-13** — As an admin I see what students ask that we cannot answer.
- [ ] List of open gaps sorted by frequency and recency, grouped by category.
- [ ] Mark as `RESOLVED_BY_UPLOAD` (linking the document that fixed it) or `DISMISSED`.
- [ ] Filter by category and date range.

**US-14** — As an admin I can remove a bad document.
- [ ] Archive (reversible) or hard-delete (removes chunks + storage object).
- [ ] Hard delete shows a warning that existing citations will break and be removed.

---

## 5. Functional Requirements (numbered)

### 5.1 Auth & RBAC
- **FR-01** Register/login with email + password. Validation is deliberately minimal in v1 (email shape + email/ID uniqueness); email verification and institutional-domain allow-lists are deferred, and the `email_verified` column already exists for when they are switched on.
- **FR-02** Roles: `ADMIN`, `TEACHER`, `STAFF`, `STUDENT`. Teacher/Staff require approval.
- **FR-03** Authorisation enforced server-side on every endpoint, reading role/status from the database, not the JWT.

### 5.2 Ingestion
- **FR-04** Multi-format upload: PDF, JPG, JPEG, PNG, WEBP, DOCX, TXT. Max 25 MB/file, 10 files/request.
- **FR-05** Mandatory categorisation: primary category, sub-category, department (or All), batch (or All).
- **FR-06** Metadata autofill: on file drop, suggest title (BN/EN), course code, and expiry date; the uploader confirms.
- **FR-07** Bilingual extraction: digital Unicode PDF, scanned PDF, photographed notice, DOCX tables.
- **FR-08** Versioning: "supersedes" archives the previous document.
- **FR-09** Expiry: documents past `expires_at` are excluded from retrieval.
- **FR-10** Ingestion is asynchronous; the client polls job status and never blocks on OCR.

### 5.3 Retrieval & Chat
- **FR-11** Category + department + semester scoping, selectable before and during chat.
- **FR-12** Accept English, Bengali, and Banglish input; detect script automatically.
- **FR-13** Hybrid retrieval (dense + lexical) fused with RRF, then reranked.
- **FR-14** Streaming answers over SSE.
- **FR-15** Inline citations resolving to PDF page or image.
- **FR-16** Zero-hallucination fallback with knowledge-gap logging.
- **FR-17** Multi-turn context: the last 6 messages are supplied to synthesis.

### 5.4 Admin
- **FR-18** Approve/suspend Teacher and Staff accounts.
- **FR-19** CRUD + reorder categories and sub-categories.
- **FR-20** Archive, restore, or delete any document.
- **FR-21** Knowledge-gap dashboard with status management.

---

## 6. Category Taxonomy

| # | Parent | Upload roles | Sub-categories |
| :-: | :--- | :--- | :--- |
| 1 | Curriculum & Syllabus | `TEACHER` | New Curriculum, Course Outline, Prerequisites, Lab Manual |
| 2 | Academic Notices & Routine | `TEACHER`, `STAFF` | Class Routine, Exam Schedule, Room Change, Makeup Class |
| 3 | Accounts, Fees & Waivers | `STAFF` | Semester Fee, Fine Policy, Payment Slip, Scholarship |
| 4 | Administrative SOPs & Forms | `STAFF` | Transcript, ID Card, Semester Drop, Medical Leave |
| 5 | Exam Prep & Past Papers | `TEACHER` | Midterm, Final, Rubric, Thesis Guideline |
| 6 | Campus Life & Facilities | `STAFF` | Transport, Hostel, Library, Holiday |

Taxonomy is data, not code. The seed above is a starting point an admin can change.

---

## 7. Non-Functional Requirements

| ID | Requirement |
| :--- | :--- |
| NFR-01 | **Zero recurring cost.** Everything runs inside free tiers or locally. |
| NFR-02 | **TTFT < 1.5 s** warm, measured from request to first token. |
| NFR-03 | **Provider resilience.** Groq outage must not take the system down; LiteLLM falls back to Gemini/OpenRouter, and a final extractive fallback always returns *something*. |
| NFR-04 | **Extraction accuracy** ≥ 95% character accuracy on clean printed Bengali/English; tables preserved as tables. |
| NFR-05 | **Upload never blocks the UI**; a 40-page PDF must not time out the HTTP request. |
| NFR-06 | **No public file URLs.** All document access is via short-lived signed URLs. |
| NFR-07 | **No cross-role data leakage.** A student cannot read another student's sessions; only admins see all gaps. |
| NFR-08 | **Banglish LLM calls are conditional**, not mandatory (see `architecture.md` §7.3). |
| NFR-09 | **Repeat queries are served from cache** where session context allows. |
| NFR-10 | **All schema changes are migrations.** No manual production edits. |

---

## 8. Out of Scope / Deferred

| Feature | Rationale | Revisit when |
| :--- | :--- | :--- |
| Voice input (Whisper) | Demo-decorative; adds an audio path | Core chat is stable |
| Bijoy → Unicode conversion | Affects only pre-Unicode archives | Old PDFs are actually in the corpus |
| Application-letter generator | Useful, but a prompt preset on top of chat | After evaluation shows answers are reliable |
| Notice / quiz drafter | Same | Same |
| Analytics dashboards | Charts on data we already store | If the report needs a screenshot |
| Dedicated vector DB | Not needed at this scale | > 10M chunks |
| Mobile app | Responsive web suffices | Never, for this project |

> Anything in this table requires an explicit decision to un-defer. Do not quietly build it.

---

## 9. Milestones

| # | Milestone | Exit criteria |
| :-: | :--- | :--- |
| M0 | Skeleton | Repo runs; Next.js ↔ FastAPI hello world; Supabase project up; migrations applied; seeds loaded |
| M1 | Auth | Register, verify, login, role guard, admin approval end-to-end |
| M2 | Ingestion (text) | Upload a digital PDF → chunks + embeddings in DB → document `ACTIVE` |
| M3 | Retrieval | `hybrid_category_rag_search` returns sensible chunks for 10 hand-written queries |
| M4 | Chat | LangGraph + SSE + citations + category pills working end-to-end |
| M5 | OCR | Photographed Bengali notice ingestible; vision fallback verified |
| M6 | Admin + gaps | Approvals, taxonomy CRUD, gap list |
| M7 | Hardening | Cache, fallbacks, eval script green, seed corpus loaded, demo rehearsed twice |

M4 is the point at which the project is provably real. Everything before it is plumbing; everything after is polish.

---

## 10. Resolved Decisions

| Question | Decision |
| :--- | :--- |
| Email domain restriction | Deferred. Accept any well-formed email for v1; add an allow-list after project acceptance. |
| Demo corpus | Synthetic but realistic documents (BN + EN notices, curricula, fee tables). Real registrar PDFs can be dropped in at any time. |
| Admin UI language | English. The chat surface remains bilingual; staff screens do not need Bengali. |
| Category taxonomy | The 6-category seed in §6 stands. Admin CRUD exists so it can be changed without a code deploy. |
