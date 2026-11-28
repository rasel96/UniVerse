# agent.md — Operating Manual for AI Agents

> **Note:** Written for MVP v1; current v2.1 architecture uses TokenHarbor (`TOKENHARBOR_API_KEY`), 7 category groups, student Study Hub + moderated official uploads, and migrations `0001`–`0011`.
>
> This file is the contract between the human and any AI agent working on this repository.
> Read it before touching code. If a rule here conflicts with a request, **say so** rather than silently breaking the rule.
>
> Companion documents (read in this order): `prd.md` → `architecture.md` → `database.md` → `dfd.md`.
>
> *Note: many agent harnesses auto-load `AGENTS.md`. Rename or symlink this file to `AGENTS.md` if that is your tool's convention.*

---

## 0. What we are building

A bilingual (Bengali + English + Banglish) university RAG assistant. Teachers and Staff upload documents; students ask category-scoped questions and receive streamed, cited answers.

**Current milestone:** see `prd.md` §9. Do not build ahead of the stated milestone.

---

## 1. Golden Rules

1. **Scope is frozen.** Features in `prd.md` §8 are deferred. Do not add them, do not partially add them, do not "prepare for" them with unused abstraction.
2. **No public file URLs, ever.** All document access goes through backend-minted signed URLs with a 900 s TTL.
3. **Authorization is server-side and database-backed.** Role and status come from `profiles`, never from the JWT payload, never from the client.
4. **Vectors only through `asyncpg`.** Never PostgREST, never `supabase-py`, never a JSON array passed as a string to a `halfvec` column without an explicit `::halfvec` cast.
5. **Retrieval always filters `status='ACTIVE'` and `expires_at`.** If you write a new query path, it inherits these predicates. No exceptions for "admin preview" — that is a different function.
6. **A failing provider must never produce a 500.** Degrade: fallback model → extractive answer → explicit error event. The demo must never show a stack trace.
7. **Chunks are immutable after write.** To fix a bad extraction, delete the document and re-ingest. Never `UPDATE document_chunks`.
8. **All model calls go through `rag/llm.py`.** No node, router, or script imports `groq`, `google-genai`, or `openai` directly.
9. **Schema changes are migrations.** A `supabase/migrations/NNNN_*.sql` file, applied in order. No manual edits to a live DB.
10. **Update the docs in the same change.** See §8.
11. **Greetings are answered, not searched.** Small talk short-circuits before the cache, retrieval and gap log (`verdict=conversational`). A bare `hi` must never produce a passage dump or a knowledge-gap row, and must never be cached.

---

## 2. Stack Quick Reference

| Layer | Choice | Do not substitute without asking |
| :--- | :--- | :--- |
| Web | Next.js 15 App Router, TS, Tailwind | ✅ locked |
| API | FastAPI, Python 3.11+, async | ✅ locked |
| Graph | LangGraph (5 nodes + 1 conditional), sequential fallback | ✅ locked |
| LLM gateway | LiteLLM model-string chain | ✅ locked |
| Embeddings | `Qwen/Qwen3-Embedding-0.6B-Q` via fastembed ONNX, 1024-d, `halfvec` | ⚠️ ask before changing dimension |
| Reranker | `BAAI/bge-reranker-v2-m3-int8` via fastembed, enabled by default | ⚠️ must degrade gracefully |
| OCR | Tesseract 5 `ben+eng` / EasyOCR, vision-model fallback | ✅ locked |
| DB | PostgreSQL 16 + pgvector ≥ 0.7 (Docker locally, Supabase-compatible) | ✅ locked |
| Storage | `LocalStorage` → Supabase Storage (same interface) | ⚠️ production must swap |
| Auth | Self-hosted bcrypt + JWT in httpOnly cookie | ⚠️ ask before switching providers |

**Banned:** LangChain high-level chains/agents/retrievers, Celery/Redis (for v1), any dedicated vector DB, any paid API.

---

## 3. Repo Map

See `architecture.md` §5 for the full tree. The files you will touch most:

```
apps/api/app/rag/graph.py          # LangGraph wiring — small, read it fully before editing
apps/api/app/rag/search.py         # the single RPC call
apps/api/app/rag/rerank.py         # cross-encoder scoring
apps/api/app/rag/smalltalk.py      # greeting short-circuit — no retrieval
apps/api/app/rag/llm.py            # tiers + fallbacks
apps/api/app/ingestion/pipeline.py # stage orchestration
supabase/migrations/*.sql          # schema
apps/api/scripts/seed.py           # taxonomy + demo users
apps/web/app/chat/page.tsx         # streaming UI
apps/web/app/dashboard/upload-dialog.tsx
```

---

## 4. Commands

```bash
# --- Setup ---
cp .env.example .env                       # then fill in keys
python -m venv .venv && source .venv/bin/activate   # Windows: .venv\Scripts\activate
pip install -r apps/api/requirements.txt
pnpm --dir apps/web install

# --- Database (Docker Postgres + pgvector; no psql / Supabase CLI needed) ---
docker compose up -d                       # start Postgres on port 54322
python apps/api/scripts/db.py migrate      # apply migrations/*.sql in order
python apps/api/scripts/db.py reset        # destructive: rebuild schema + taxonomy
python apps/api/scripts/db.py seed         # taxonomy only (idempotent)
python apps/api/scripts/seed.py            # demo accounts (idempotent)

# --- Models (first run downloads ~1.7 GB into models/fastembed/) ---
python apps/api/scripts/ingest_dir.py --reset   # loads both models on first use

# --- Run ---
uvicorn app.main:app --reload --port 8000  # from apps/api
pnpm --dir apps/web dev                      # from repo root

# --- Verify ---
python apps/api/scripts/eval_rag.py --scores   # retrieval + gate regression
python apps/api/scripts/smoke_stream.py        # SSE contract (API on :8000)
python apps/api/scripts/smoke_web.py           # Next proxy, cache, upload (both up)
pnpm --dir apps/web typecheck && pnpm --dir apps/web build
```

Windows note: the project targets PowerShell/bash on Windows. Prefer `python -m ...` over bare `python3`.

---

## 5. Environment Variables

Never commit real values. `.env.example` must stay current.

| Var | Purpose | Required |
| :--- | :--- | :--- |
| `DATABASE_URL` | `asyncpg` DSN (Docker: port 54322; Supabase pooler: 6543) | ✅ |
| `DB_POOLED` | `true` when the DSN points at pgbouncer | ✅ |
| `JWT_SECRET` | HS256 signing key, ≥32 random bytes | ✅ |
| `GROQ_API_KEY` | Primary LLM provider | ✅ |
| `GOOGLE_API_KEY` | Fallback provider | recommended |
| `OPENROUTER_API_KEY` | Second fallback | optional |
| `EMBEDDING_BACKEND` | `auto` / `fastembed` / `sentence-transformers` / `hash` | ✅ |
| `EMBEDDING_MODEL` | documented default `BAAI/bge-m3` | ✅ |
| `FASTEMBED_MODEL` | actual model when backend is fastembed, default `Qwen/Qwen3-Embedding-0.6B-Q` | ✅ |
| `FASTEMBED_CACHE_DIR` | vendored model cache, default `models/fastembed` | ✅ |
| `RERANK_ENABLED` | `true`/`false` | ✅ |
| `RERANK_MODEL` | default `BAAI/bge-reranker-v2-m3-int8` | ✅ |
| `RETRIEVAL_CANDIDATES` | fused pool size, default `50` | ✅ |
| `RERANK_CANDIDATES` | cross-encoder shortlist, default `6` | ✅ |
| `RERANK_MAX_CHARS` | passage truncation for scoring, default `350` | ✅ |
| `RERANK_T_LOW`, `RERANK_T_HIGH` | sigmoid gate thresholds (`0.005`, `0.55`) | ✅ |
| `RERANK_MIN_MARGIN`, `RERANK_DENSE_FLOOR` | dense-margin rescue (`0.07`, `0.50`) | ✅ |
| `T_LOW`, `T_HIGH` | raw-RRF gate when the reranker is off (`0.012`, `0.028`) | ✅ |
| `VISION_FALLBACK_CONFIDENCE` | default `0.60` | ✅ |
| `MAX_UPLOAD_MB` | default `25` | ✅ |
| `OCR_ENGINE` | `auto` / `tesseract` / `easyocr` | ✅ |

**Rule:** `JWT_SECRET` and `DATABASE_URL` must never appear in any `NEXT_PUBLIC_*` variable or any file under `apps/web/`. Check before every commit:

```bash
grep -rn "JWT_SECRET\|DATABASE_URL\|password_hash" apps/web/ && echo "LEAK — fix before committing"
```

---

## 6. RAG Invariants (the part that is easy to get wrong)

### 6.1 Retrieval

- One entry point: `hybrid_category_rag_search(...)`. Do not write a second search path.
- Filters are applied **in SQL**, not in Python. Post-filtering breaks pagination and ranking.
- `filter_category_ids = NULL` or `{}` means "all categories". Both must work.
- Department filter semantics: `dc.department_id IS NULL` (university-wide) **OR** equal to the filter. Never exclude university-wide documents.
- `match_count` is the fused candidate count (`RETRIEVAL_CANDIDATES=50`, not the old 30). The cross-encoder shortlist is 6; the final context is 6.
- The dense top-3 is force-included in the rerank shortlist. RRF can rank a correct dense top-1 outside the first 6 for short Banglish queries.

### 6.2 Scoring

- `rrf_score` is roughly `≤ 0.033`. It orders results; it does **not** express confidence.
- When the cross-encoder runs, `score` is `sigmoid(logit)` in 0..1 and drives `RERANK_T_LOW=0.005` / `RERANK_T_HIGH=0.55`.
- When the reranker is unavailable, the gate uses `T_HIGH ≈ 0.028`, `T_LOW ≈ 0.012` on raw RRF. Never compare an RRF score to a reranker threshold.
- A below-`T_LOW` rerank score is accepted as `weak` only when `dense_score_top1 ≥ 0.50` **and** `dense_margin ≥ 0.07` and that document is in the context. This rescues Banglish hits without answering the Wi-Fi-password case (dense 0.494, margin 0.053).
- Never hardcode a threshold in a node. Read from config.
- If you change `rrf_k`, the candidate pool, chunk size, passage truncation, or either model, **recalibrate and re-run the eval**.

### 6.3 Prompts

- Live in `apps/api/app/rag/prompts/`, versioned as files. No inline f-string prompts longer than three lines.
- The synthesis prompt must include: numbered context, the conversation's last 6 turns, language instruction, and the "cite or refuse" rule.
- Never weaken "answer only from the provided context." If the answer feels terse, add documents, not loosen the prompt.

### 6.4 Extraction

- A page with `< 30` characters of text from PyMuPDF is a scanned page → image route. This constant is in `ingestion/detect.py`.
- Tesseract: `--psm 6 -l ben+eng`, after EXIF rotate, grayscale, adaptive threshold, deskew. Always record mean word confidence.
- Vision fallback triggers on confidence `< VISION_FALLBACK_CONFIDENCE` **or** a detected table that OCR mangled. Never call vision on a clean digital PDF.
- Every extraction writes `documents.ocr_metadata` (`{engine, confidence, pages: [...]}`). You will need it when a chunk looks wrong.

### 6.5 Caching

- Cache key = `sha256(normalized_query | sorted(category_ids) | department_id | lang)`.
- Bypass cache when conversation history length > 1 turn.
- On successful ingest, delete cache rows whose `scope_category_ids` overlap the new document's category.

### 6.6 Extractive fallback

If all LLM providers fail, return the top 3 chunks verbatim under a heading like "Here is what the documents say (formatting unavailable)". Flag `verdict='degraded'`. Do not apologise in a loop.

---

## 7. Coding Conventions

### Python
- `ruff` + `black`, line length 100. Type hints on every public function.
- Async everywhere in request paths. No blocking model calls without `run_in_executor`.
- Pydantic v2 models at the API boundary; plain dataclasses internally.
- One responsibility per module. `nodes/` functions take and return `AgentState` fragments only.
- Exceptions: raise typed errors (`IngestError`, `ProviderError`, `AuthzError`); translate to HTTP at the router layer.

### TypeScript
- Strict mode. No `any` in `components/chat/` or `lib/api.ts`.
- Server components unless state/streaming is needed.
- SSE parsed with `fetch` + `ReadableStream`, not `EventSource` (we need POST + auth headers).
- All API types generated or mirrored from the pydantic schemas — keep `lib/api.ts` in sync.

### Database
- Snake_case, plural table names, `uuid` PKs, `timestamptz`.
- Every FK declares `ON DELETE` explicitly.
- Indexes are added with the migration that needs them, not "later".
- `EXPLAIN ANALYZE` any new retrieval query before merging.

---

## 8. Documentation Sync Rule

| If you change… | You must also update… |
| :--- | :--- |
| A table, column, index, or RPC | `database.md` §3/§4 **and** the migration |
| A pipeline stage or node | `architecture.md` §6/§7 **and** `dfd.md` §3/§4 |
| A requirement or scope decision | `prd.md` §5 and/or §8 |
| A convention or invariant | this file |
| A threshold, model, or provider | `architecture.md` §8 and `.env.example` |

A change that touches behaviour without touching docs will be asked to fix the docs before review.

---

## 9. Definition of Done (per feature)

- [ ] Works on a clean database (`supabase db reset` then exercise the flow)
- [ ] Role guard tested: the 3 wrong roles get `403`, not a hidden UI
- [ ] Failure path tested (provider down, bad file, empty result)
- [ ] No secret in client bundle (`grep -r "SERVICE_ROLE" apps/web/`)
- [ ] Structured log line emitted with `request_id`
- [ ] Docs updated per §8
- [ ] `eval_rag.py` not regressed

---

## 10. Known Pitfalls

| Pitfall | Symptom | Fix |
| :--- | :--- | :--- |
| pgbouncer + asyncpg prepared statements | `prepared statement already exists` | `statement_cache_size=0` in the pool |
| Passing a Python list to `halfvec` via PostgREST | silent bad vectors or a cast error | `asyncpg` + `'[...]'::halfvec` |
| Cold-start model load | first request 60 s+, timeout | see `architecture.md` §12.3 |
| Tesseract binary not installed | `TesseractNotFoundError` on upload | set `OCR_ENGINE=easyocr` (pip-only) |
| EasyOCR first-run download | upload stalls on first image | pre-warm in `scripts/download_models.py` |
| `tsvector` stemming Bengali | queries return nothing | use the `simple` config, never `english` |
| Post-filtering by role/category in Python | wrong page counts, leaks | filter in SQL |
| Reranker loaded on every request | OOM / 2 GB churn | module-level singleton, lazy, guarded by `RERANK_ENABLED` |
| Chunking tables by character count | broken schedules | table is atomic; split by rows and repeat header |
| Vision called on every image | rate-limit wall | confidence gate only |
| Citation `[n]` out of range | broken drawer | validate `n ≤ len(chunks)` before persisting |
| Trusting `role` from JWT | revoked access still works | load `profiles` per request |

---

## 11. What to Do When Blocked

1. Re-read the relevant section of the companion doc — the answer is usually specified.
2. If the spec is genuinely ambiguous, **stop and ask** with two concrete options and a recommendation.
3. If the spec is wrong (e.g. a threshold cannot work at this scale), say so explicitly, propose the change, and update the docs *after* agreement.
4. Never resolve ambiguity by adding a feature from the deferred list.

---

## 12. Demo Checklist (run before any presentation)

- [ ] Corpus seeded: ≥ 30 documents across all 6 categories, including ≥ 5 photographed Bengali notices
- [ ] One upload demonstrated live from a phone photo
- [ ] Banglish question answered with a Bengali response and a working citation
- [ ] Unanswerable question refused + gap row visible in admin
- [ ] Groq key disabled mid-demo → answer still returns (fallback path)
- [ ] API warm (ping `/health` 60 s before)
- [ ] No browser console errors; no network tab 500s
- [ ] `eval_rag.py` result visible in a slide
