# Session Handoff — UniVerse RAG

> **Historical v1 Handoff:** Superseded by UniVerse RAG v2.1 (`README.md`, `docs/architecture.md`, `supabase/migrations/0009`–`0011`, and `problemMustbeSolved.md`). Kept for historical context.

**Last updated:** 2026-10-25 (evening)
**Repo:** `D:\Varsity Project`
**Branch:** `main` — **no commits yet**, everything is untracked.

This file is the resume point. Read it first, then continue with the checklist at the end.

---

## Where we stopped

The core MVP works end-to-end:

- bilingual retrieval (Bengali / English / Banglish), citations, SSE chat, history
- local embeddings + local reranker + confidence gate
- upload → extraction → chunking → embedding → background ingest
- auth/RBAC, admin approvals, knowledge-gap list
- **21/21 retrieval eval**, **8/8 SSE checks**, **18/18 web-proxy checks**

The last piece in progress is **admin taxonomy CRUD**:
the API and a new taxonomy panel are written and compile/typecheck clean, but the panel is **not wired into the admin page yet**, and the running API process is **older than the taxonomy code**.

```text
Done today: latency tuning, cache fixes, inline file downloads, SSE/web smoke tests, docs
Half done:  taxonomy CRUD (API + component written, not wired/tested)
Not done:   final eval after taxonomy, baseline git commit
```

---

## Running services at handoff

| Service | Where | Status / command |
| :--- | :--- | :--- |
| Postgres 16 + pgvector | Docker, `127.0.0.1:54322` | `docker compose up -d` |
| FastAPI | `127.0.0.1:8000` | running, but **started before the taxonomy edits** |
| Next.js dev | `http://localhost:3000` | running (`pnpm --dir apps/web dev`) |
| API log | `.api.log` | server-side timings + errors |
| Web log | `.web.log` | Next dev output |

Restart the API before testing taxonomy:

```bash
cd apps/api
"D:/Varsity Project/.venv/Scripts/python.exe" -m uvicorn app.main:app --host 127.0.0.1 --port 8000
```

Web:

```bash
pnpm --dir apps/web dev
```

Migrations:

```bash
.venv/Scripts/python.exe apps/api/scripts/db.py migrate
```

`.env` is active locally; `.env.example` is the committed template. Do **not** commit `.env`.

---

## Completed today

### 1. Reranker latency + eval

- Shortlist reduced to **6 candidates × 350 characters** (`RERANK_CANDIDATES=6`, `RERANK_MAX_CHARS=350`).
- Eval remains **17/17** at 6×350 (also verified 4×400).
- Warm fresh question: ~**7 s** (embedding ~3.4 s + rerank ~3.5 s).
- Repeated cached question: ~**0.24 s**.
- First question after boot: ~14–18 s because both ONNX models load.
- Added timing logs:
  - `search_once: embed=… db=… hits=…` in `apps/api/app/rag/search.py`
  - `retrieved: pool=… shortlist=… search=… rerank=…` in `apps/api/app/rag/graph.py`

### 2. SSE verification

`apps/api/scripts/smoke_stream.py` — **5/5**:

- Bengali grounded answer, 6 citations, meta → tokens → done
- Banglish weak/extractive answer
- out-of-corpus English refusal (`no_evidence`)
- wrong-category scoped refusal
- history round-trip with citation persistence

### 3. Browser/proxy verification

`apps/api/scripts/smoke_web.py` — **18/18** through `http://127.0.0.1:3000`:

- login via `/api/*` rewrite + httpOnly cookie
- page shells: `/`, `/login`, `/dashboard`, `/chat`, `/admin`
- SSE through the Next proxy
- answer cache hit
- citation file download (inline, correct media type)
- admin stats + knowledge gaps
- upload → ingest → `ACTIVE` → retrievable → delete

### 4. Answer-cache fixes

Three real bugs found while testing:

1. **Extractive answers were never cached.** The display verdict was rewritten to `"extractive"` before the cache check, so the demo repeated the expensive retrieval every time.
   - Fixed in `apps/api/app/routers/chat.py`: cache check now uses `plan.verdict`.
   - Cache keys now include a **mode** (`llm` or `extractive`), so adding an API key later cannot serve stale fallback text.
2. **`Plan` had no `answer` field**, so the first genuine cache hit crashed with `AttributeError`.
   - Added `answer: str = ""` to `Plan` and set it in `cached_answer`.
3. **`query_cache.lang` was `VARCHAR(5)`**, but `"banglish"` is 8 characters → every Banglish cache write failed.
   - Migration `supabase/migrations/0008_cache_lang_width.sql` widens it to `VARCHAR(10)` (already applied).
   - `docs/database.md` updated.

### 5. Citation file links

- `GET /documents/{id}/file` now returns PDF/image/TXT as `Content-Disposition: inline`; DOCX stays an attachment.
- This makes the existing `#page=N` citation deep-links actually usable.
- Changed in `apps/api/app/routers/documents.py`.

### 6. Docs updated

- `docs/architecture.md`: fastembed/Qwen3, dense score, reranker 6×350, cache modes, 17-case eval.
- `docs/agent.md`: new env vars/defaults, verification commands including smoke scripts.
- `docs/database.md`: `dense_score`, `VARCHAR(10)` cache lang, engine wording.
- `README.md`: reranker cost control, smoke commands, script layout.

---

## In progress: admin taxonomy CRUD

### API — written, compiles, not exercised

`apps/api/app/schemas.py`:

- `UploadRole = Literal["ADMIN","TEACHER","STAFF"]`
- `CategoryCreate`
- `CategoryUpdate`

`apps/api/app/routers/categories.py` — rewritten:

- `GET /categories?include_inactive=true` — admin-only; default still returns the active tree
- `POST /categories` — create (admin)
- `PATCH /categories/{id}` — update name/slug/roles/display order/active/parent (admin)
- `DELETE /categories/{id}` — hard delete only when the category has **no documents and no children**; otherwise `409` telling the admin to deactivate
- two-level taxonomy enforced; cannot parent itself
- deactivating a parent with active children is refused
- unique slug violations return `409`

**Review points before trusting it:**

- `CategoryUpdate` allows explicit `null` for `slug` / `name_en` / `name_bn` (because the fields are optional), which would hit a NOT NULL column and produce a 500. The UI never sends null, but the API should reject or filter it.
- Creating/moving a child under an **inactive** parent is currently allowed. If later the parent stays inactive, the public tree (`WHERE is_active`) will promote the active child to a root. Either forbid inactive parents or filter such orphans.
- The API has not been restarted since these routes were added, so they are **not live yet**.

### Web — component written, not wired

`apps/web/app/admin/taxonomy-panel.tsx` — new client component:

- flattened two-level table with name/slug/roles/order/status
- create/edit form (parent, EN/BN names, slug, description, upload roles, order, active)
- deactivate / restore / delete actions
- `onChanged` callback triggers an admin reload

**It is not imported anywhere yet.** `pnpm typecheck` passes because it is a standalone valid module.

---

## Exact next steps (tomorrow)

### 1. Wire the taxonomy tab

In `apps/web/app/admin/page.tsx`:

- import `TaxonomyPanel` and `Category`
- add `categories` state
- in `load()`, add `api<Category[]>("/categories?include_inactive=true")` to the `Promise.all`
- extend `type Tab` with `"taxonomy"`
- add a nav entry, e.g. `["taxonomy", \`Taxonomy (${flatCount})\`]`
- render:
  ```tsx
  {tab === "taxonomy" ? (
    <TaxonomyPanel categories={categories} onChanged={load} />
  ) : null}
  ```
- update the header copy to mention taxonomy

Then:

```bash
pnpm --dir apps/web typecheck
pnpm --dir apps/web build
```

### 2. Restart the API and exercise the taxonomy routes

```bash
# kill the :8000 process, then
cd apps/api
"D:/Varsity Project/.venv/Scripts/python.exe" -m uvicorn app.main:app --host 127.0.0.1 --port 8000
```

Manual checks with `httpx` (or curl):

- admin `GET /categories?include_inactive=true` → includes inactive
- student `GET /categories?include_inactive=true` → **403**
- create a test child under `notices`, update name/order/roles
- deactivate it → absent from public `GET /categories`
- restore it
- delete it (empty) → 200
- delete a seeded category with documents → **409**
- try to parent a category under one of its own children → **422**

### 3. Extend `smoke_web.py`

Add a taxonomy block that:

1. creates a `smoke-taxonomy-<hex>` category under `notices`
2. patches its name/display order
3. deactivates it and verifies the public tree excludes it
4. restores it
5. deletes it
6. attempts to delete the seeded `Library Rules` category and expects `409`

### 4. Re-run the full verification

```bash
PYTHONIOENCODING=utf-8 .venv/Scripts/python.exe apps/api/scripts/eval_rag.py --scores
PYTHONIOENCODING=utf-8 .venv/Scripts/python.exe apps/api/scripts/smoke_stream.py
PYTHONIOENCODING=utf-8 .venv/Scripts/python.exe apps/api/scripts/smoke_web.py
pnpm --dir apps/web typecheck && pnpm --dir apps/web build
```

Expected: 17/17, 5/5, 18/18 (+ new taxonomy checks).

### 5. Test the approval flow (optional but recommended)

The seeded `pending.teacher@university.edu` is the approval demo. If you exercise it:

1. admin approves
2. login as that user works
3. admin suspends
4. reset it to `PENDING` with SQL afterwards so the demo still has a pending account:
   ```sql
   UPDATE profiles SET status = 'PENDING'
   WHERE email = 'pending.teacher@university.edu';
   ```

### 6. Baseline git commit

Repo is initialized but has **zero commits**. Do **not** `git add .` blindly.

Suggested:

```bash
git add .gitignore .env.example README.md docker-compose.yml \
  apps docs supabase demo_corpus
git status --short
git commit -m "UniVerse RAG MVP: bilingual scoped retrieval, citations, admin taxonomy"
```

Exclude:

- `.env`, `*.log`, `.venv/`, `models/`, `uploads/`, `.next/`
- `all.py` — an outdated 758-line doc-bundle generator at the repo root. It would overwrite the current docs if run. Decide later whether to archive or delete it; do not commit it as-is.

---

## Current test/data state

- Documents: **18 active**, **23 chunks**
- Taxonomy: **9 departments**, **30 categories** (before the taxonomy CRUD test)
- Demo users: **6** (admin, teacher, staff, pending teacher, 2 students)
- `query_cache` may contain a couple of smoke-test rows; harmless. Clear with:
  ```sql
  DELETE FROM query_cache;
  ```
- The web smoke test creates and deletes its own upload; the corpus is back to 18 docs.
- Reranker/embedding cache: `models/fastembed/` (~1.7 GB), gitignored.
  It also contains downloaded-but-unused MiniLM and Jina models.

---

## Constraints / known issues

- **No LLM keys configured** (`GROQ_API_KEY`, `GOOGLE_API_KEY`, `OPENROUTER_API_KEY`, `OLLAMA_BASE_URL` absent).
  Answers use the extractive fallback; `done.verdict` is reported as `extractive`, even when the gate says `grounded`/`weak`.
- **OCR is untested**: no Tesseract binary or EasyOCR installed.
- Optional packages (`torch`, `sentence-transformers`, `easyocr`, `litellm`, `langgraph`) are **not installed**; the sequential graph fallback is active.
- `JWT_SECRET=change-me-dev-only` is 18 bytes and triggers `InsecureKeyLengthWarning`. Generate a 32+ byte secret before deployment.
- The graph is **single-turn**: history is stored and displayed, but previous turns are not injected into retrieval.
- Admin taxonomy API is the newest, least-tested code.
- The gateway/provider chain is unexercised without keys; only the extractive path has been tested.

---

## Resume prompt (copy-paste)

> Resume the UniVerse RAG project in `D:\Varsity Project`. Read `HANDOFF.md` first. The API on :8000 is running pre-taxonomy code, so restart it before testing. Finish wiring `apps/web/app/admin/taxonomy-panel.tsx` into `apps/web/app/admin/page.tsx`, exercise the taxonomy CRUD endpoints, extend `smoke_web.py`, re-run eval + smoke tests + typecheck/build, update the docs, then create the first git commit. Do not commit `all.py`, `.env`, logs, models, uploads, or `.venv`.

---

## Demo accounts

| Email | Password | Role |
| :--- | :--- | :--- |
| `admin@university.edu` | `Admin@12345` | ADMIN |
| `teacher@university.edu` | `Teacher@12345` | TEACHER |
| `staff@university.edu` | `Staff@12345` | STAFF |
| `pending.teacher@university.edu` | `Teacher@12345` | PENDING |
| `student1@university.edu` | `Student@12345` | STUDENT |
| `student2@university.edu` | `Student@12345` | STUDENT |
