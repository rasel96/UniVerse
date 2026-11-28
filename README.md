# UniVerse RAG

Bilingual (Bengali + English + Banglish) university knowledge and operations
agent.

Teachers and staff upload PDFs, noticeboard photos, and Word documents. Students
ask category-scoped questions in their own language and get streamed answers
with citations that open the exact PDF page or notice.

**Status:** working demo. Auth/RBAC, upload, background ingestion, hybrid
retrieval, local reranking, cited chat (SSE), conversation history, cache and
knowledge-gap logging are implemented. Answer synthesis uses an LLM when a key
is configured and degrades to a cited extractive answer when it is not.

---

## Documentation

Read these before changing anything:

| Doc | Covers |
| :--- | :--- |
| [`docs/prd.md`](docs/prd.md) | Scope, personas, user stories, milestones |
| [`docs/architecture.md`](docs/architecture.md) | Stack, pipelines, agent graph, trade-offs |
| [`docs/database.md`](docs/database.md) | Schema, indexes, RRF search function |
| [`docs/dfd.md`](docs/dfd.md) | Data flow diagrams, state machines, data dictionary |
| [`docs/agent.md`](docs/agent.md) | Build rules, invariants, pitfalls |

---

## Requirements

| Tool | Version | Notes |
| :--- | :--- | :--- |
| Python | 3.11+ | 3.13 verified |
| Node | 20+ | 24 verified |
| pnpm | 9+ | `npm i -g pnpm` |
| Docker | any recent | for local Postgres + pgvector |

You do **not** need the Supabase CLI, `psql`, or a cloud account. No GPU is
required; the default embedding and reranking models are int8 ONNX running on
the CPU.

---

## Quickstart

```bash
# 1. Environment
cp .env.example .env          # defaults work out of the box

# 2. Database (Postgres 16 + pgvector in Docker, port 54322)
docker compose up -d

# 3. Python
python -m venv .venv
# Windows:  .venv\Scripts\activate
source .venv/bin/activate
pip install -r apps/api/requirements.txt

# 4. Schema + demo accounts + taxonomy
python apps/api/scripts/db.py reset
python apps/api/scripts/seed.py

# 5. Demo corpus: 18 synthetic bilingual PDFs/DOCX/TXT, then ingest
python apps/api/scripts/make_corpus.py
python apps/api/scripts/ingest_dir.py --reset

# 6. API  (http://127.0.0.1:8000/docs)
cd apps/api && uvicorn app.main:app --reload --port 8000

# 7. Web  (http://localhost:3000)
cd apps/web && pnpm install && pnpm dev
```

### First-run model download

`ingest_dir.py` loads two local models on first use and caches them under
`models/fastembed/` (gitignored):

| Model | Size | Role |
| :--- | ---: | :--- |
| `Qwen/Qwen3-Embedding-0.6B-Q` | ~1.1 GB | multilingual embeddings (1024-dim) |
| `BAAI/bge-reranker-v2-m3-int8` | ~0.57 GB | relevance score for the confidence gate |

Nothing else is downloaded at runtime. If you need a zero-download boot, set
`EMBEDDING_BACKEND=hash` and `RERANK_ENABLED=false`; retrieval becomes lexical
only and `/health` says so.

The internet is then only needed for answer synthesis, and only if a key is
set. Without `GROQ_API_KEY` / `GOOGLE_API_KEY` / `OPENROUTER_API_KEY` the chat
still answers with the retrieved passages, clearly labelled and cited.

### Demo accounts

Password pattern is `<Role>@12345`.

| Email | Role | Status |
| :--- | :--- | :--- |
| `admin@university.edu` | ADMIN | active |
| `teacher@university.edu` | TEACHER | active |
| `staff@university.edu` | STAFF | active |
| `pending.teacher@university.edu` | TEACHER | pending (approval demo) |
| `student1@university.edu` | STUDENT | active |
| `student2@university.edu` | STUDENT | active |

---

## Five-minute demo script

Sign in as `student1@university.edu` and open **Ask the agent**.

1. **Bengali, cross-document conflict.** Ask
   `সিএসই ৩০১ ফাইনাল পরীক্ষা কোন কক্ষে হবে?`
   The schedule says Room 402; the newer room-change notice says Room 305. The
   answer must cite the notice, not the schedule.
2. **Banglish, fees.** Ask `semester fee late korle koto fine?` — BDT 500 flat,
   then BDT 100/day from the eighth day.
3. **Scoping.** Choose the *Library Rules* category and ask the fee question
   again. The agent refuses instead of borrowing an answer from another
   category, and the question is logged as a knowledge gap.
4. **Unanswerable.** Ask `What is the Wi-Fi password for the library?` — refusal,
   not a guess.
5. **Citations.** Click a source card; it opens the PDF at the cited page.

---

## Handy commands

```bash
python apps/api/scripts/db.py status        # row counts per table
python apps/api/scripts/db.py migrate       # apply new migration files
python apps/api/scripts/db.py reset         # destructive: rebuild schema + taxonomy

python apps/api/scripts/ingest_dir.py --only cse301   # one document
python apps/api/scripts/ingest_dir.py --force         # re-ingest duplicates
python apps/api/scripts/eval_rag.py --scores          # retrieval + gate evaluation

# End-to-end checks (servers must be running)
python apps/api/scripts/smoke_stream.py               # SSE contract on :8000
python apps/api/scripts/smoke_web.py                  # proxy, cache, upload on :3000

cd apps/web && pnpm typecheck && pnpm build
```

`eval_rag.py` is the regression suite for retrieval: 17 bilingual questions
covering room changes, fees, scholarships, procedures, curriculum, campus and
two refusal cases. Run it after changing chunking, embeddings or thresholds.

---

## Layout

```
apps/api/app/          FastAPI: auth, taxonomy, documents, chat, admin
apps/api/app/rag/      language, LLM gateway, hybrid search, rerank, cache, graph
apps/api/app/ingestion/ extract, OCR, chunk, queue worker
apps/api/scripts/      db.py, seed.py, make_corpus.py, ingest_dir.py, eval_rag.py, smoke_*.py
apps/web/app/          Next.js App Router: landing, login, dashboard, chat
apps/web/lib/          typed API client + SSE reader
supabase/migrations/   numbered SQL, applied in order
docs/                  the five design documents
demo_corpus/           generated demo documents + manifest
models/                local model cache (gitignored)
uploads/               local object storage (gitignored)
```

---

## Design decisions worth knowing

- **Self-hosted auth** (bcrypt + JWT in an httpOnly cookie). No cloud auth
  dependency; Supabase Auth can be layered on later.
- **Local filesystem storage** behind a tiny `LocalStorage` interface, so
  Supabase Storage is a drop-in replacement rather than a rewrite.
- **Postgres-only.** One database for documents, vectors, citations, cache, and
  jobs. No vector DB, no Redis, no message broker.
- **Local embeddings, reranker and OCR.** Only answer synthesis depends on an
  external LLM, and that has a multi-provider fallback chain.
- **Same-origin web proxy.** The browser calls `/api/*`; Next rewrites it to
  FastAPI. The JWT stays in a first-party `SameSite=Lax` httpOnly cookie, so no
  CORS/credential dance is needed.
- **Reranker cost control.** The cross-encoder scores a 6-passage shortlist,
  truncated to 350 characters each. Scoring full 600-token chunks took ~25 s per
  question on CPU; this keeps the gate affordable.
- **Two score scales, two gates.** RRF decides order but its absolute value
  cannot express confidence (rank 1 is always `1/(k+1)`). When the cross-encoder
  runs, its sigmoid relevance drives `T_LOW`/`T_HIGH` instead. This is what makes
  the refusal path real rather than decorative.
- **Degrade, don't fail.** Missing model → hashed lexical embeddings; missing
  reranker → RRF order; missing LLM → extractive cited answer. The API reports
  which mode is active in `/health`.
- **Vector-space guard.** `app_meta.embedding_signature` refuses to ingest under
  a different embedder, because mixing vector spaces silently ruins retrieval.

---

## Milestones

| # | Milestone | State |
| :-: | :--- | :--- |
| M0 | Skeleton, schema, seeds | done |
| M1 | Auth, roles, taxonomy, upload intake | done |
| M2 | Extraction + chunking + embeddings | done |
| M3 | Hybrid search + local reranker + confidence gate | done |
| M4 | Chat graph, SSE streaming, citations, history | done |
| M5 | OCR pipeline (Tesseract/EasyOCR, vision escalation) | code complete; binary not bundled |
| M6 | Admin console (users, gaps, stats) | API done; UI basic |
| M7 | Cache, provider fallbacks, evaluation harness | done |
