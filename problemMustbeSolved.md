# Problems That Must Be Solved — UniVerse RAG

Living review log. Each entry is written **as soon as it is found** and verified against the code.

**Severity:** 🔴 Critical (security / data loss / broken core flow) · 🟠 High (wrong answers, major perf) · 🟡 Medium (degraded UX / maintainability) · 🟢 Low (polish)

**Status:** `OPEN` · `FIXED` · `WONTFIX`

---

## P-001 🟠 Reranker sees mostly the chunk header, not the content
- **Where:** `apps/api/app/rag/rerank.py` (`pairs = [(query, hit.content[: settings.rerank_max_chars]) ...]`), `.env` `RERANK_MAX_CHARS=350`, `apps/api/app/ingestion/chunker.py` (`ChunkContext.header_line`)
- **Problem:** Every chunk starts with a contextual header like
  `[Whatsapp Image 2026 11 15 At 8.24.43 Am | Exam Schedule | Course: IMAGE-2026 | Effective: 2026-11-28 | Page 1 | Section: জামালপুর বিজ্ঞান ও প্রযুক্তি বিশ্ববিদ্যালয়]`
  That header alone is ~170 characters. The cross-encoder only gets the first 350 characters, so it scores roughly 180 characters of real text. For Bengali, that is only about 30 words.
- **Evidence:** Live logs show `reranked 6 candidates ... (top 0.002)` and `(top 0.000)` for questions the document clearly answers. That pushed answerable questions into the refusal branch.
- **Solution:**
  1. Strip the leading `[...]` header before reranking, and add back only a short `Title — Section` prefix.
  2. Raise `RERANK_MAX_CHARS` to about `1200`. `bge-reranker-v2-m3` accepts 512 tokens, and benchmarks put 6 pairs at about 0.45 s on this machine.
  3. Re-check `RERANK_T_LOW` and `RERANK_T_HIGH` afterwards using `scripts/eval_retrieval.py`.
- **Status:** FIXED

## P-002 🟠 Follow-up turns only get one chunk per cited page
- **Where:** `apps/api/app/rag/graph.py` → `group_hits_by_page()` (stores only `lead.citation(idx)`), `apps/api/app/routers/chat.py` → `_save_assistant()` / `_prepare_turn()` (`previous_chunk_ids`)
- **Problem:** When 4 chunks from the same page are merged into one citation `[1]`, only the **lead chunk id** goes into `message_citations`. The next turn (for example "bangla te bolo") reloads its context from those ids, so it only gets one chunk of the notice. Fee tables, dates and signatures in the sibling chunks drop out. Full-document re-expansion only happens when all cited chunks belong to one document. That fails whenever other documents were also cited (see P-003).
- **Evidence:** Live log `followup_transform: reused 3 chunks -> 3 citations`. The detail turn had 4 sibling chunks of the WhatsApp notice plus 2 other documents. Only 1 chunk of the notice came back.
- **Solution:** On follow-up, expand by `(document_id, page_number)` pairs instead of chunk ids. Load all chunks of each cited page, or the whole document when it has 6 chunks or fewer. Alternatively, store `merged_chunk_ids uuid[]` alongside each citation.
- **Status:** FIXED

## P-003 🟡 Unrelated documents attached as sources to a single-document question
- **Where:** `apps/api/app/rag/graph.py` → `retrieve_node()` full-document expansion: `other_hits = [h for h in hits if h.document_id != lead_doc][:2]`
- **Problem:** When the user names a specific document ("Whatsapp Image … tell me details"), the answer still lists *Final Examination Schedule* and *Holiday Circular* as sources [2] and [3]. That looks wrong to users, and it blocks the single-document follow-up expansion in P-002.
- **Evidence:** Live test turn 3 returned citations `[(1, 'Whatsapp Image…'), (2, 'Final Examination Schedule — Spring 2026'), (3, 'Holiday Circular — Eid-ul-Fitr 2026')]`.
- **Solution:** When `title_matched` is true, or the reranker's lead score beats the next document by at least 0.3, keep only the lead document's chunks. Only keep other documents if their own rerank score is at least `RERANK_T_HIGH`.
- **Status:** FIXED

## P-004 🔴 Rate limiter can be bypassed by spoofing `X-Forwarded-For`
- **Where:** `apps/api/app/deps.py` → `rate_limit()`: `forwarded = request.headers.get("x-forwarded-for", "").split(",")[0].strip()`
- **Problem:** Any client can send a random `X-Forwarded-For` value on every request and get a fresh rate-limit bucket. That defeats the brute-force protection on `/auth/login` (25/min) and the cost protection on `/chat/stream` (45/min), which bills paid TokenHarbor models.
- **Solution:** Only trust `X-Forwarded-For` when the direct peer (`request.client.host`) is in a configured `TRUSTED_PROXIES` list, such as `127.0.0.1` for the Next.js rewrite proxy. Otherwise use `request.client.host`. For logins, also add a per-email bucket (for example 10 failures per 15 minutes) so rotating IPs cannot brute-force one account.
- **Status:** FIXED

## P-005 🔴 PostgreSQL is reachable from the network with password `postgres`
- **Where:** `docker-compose.yml` → `ports: - "54322:5432"`, `POSTGRES_PASSWORD: postgres`
- **Problem:** Docker publishes on `0.0.0.0` by default. Live check: `0.0.0.0:54322->5432/tcp, [::]:54322->5432/tcp`. Anyone on the same Wi-Fi or LAN (the Next.js log shows the machine on `192.168.0.105`) can connect as superuser `postgres/postgres`. They can read every profile, password hash, and document, or drop the database.
- **Solution:** Bind to loopback with `"127.0.0.1:54322:5432"`. Move the password to an env var: `POSTGRES_PASSWORD: ${POSTGRES_PASSWORD:?set in .env}`. Use a non-superuser app role for `DATABASE_URL`.
- **Status:** FIXED

## P-006 🟡 Batched query embedding skips the query cache
- **Where:** `apps/api/app/embedding.py` → `_embed_queries_sync()`
- **Problem:** The docstring says it reuses the cache, but every variant is re-embedded. Repeated Bengali/Banglish questions pay about 1.1 s of CPU per variant, even when `embed_query`'s `lru_cache` already holds the vector.
- **Solution:** Keep a small dict cache keyed by query text (or call `embed_query.cache_info()`-compatible storage), embed only the misses in one batch, then fill the cache.
- **Status:** FIXED

## P-007 🟡 A 400 rejection of `response_format` wastes a retry and can skip the model
- **Where:** `apps/api/app/rag/llm.py` → `complete()`; the `if response.status_code == 400 and response_format is not None: ... continue` branch
- **Problem:** The retry without `response_format` uses up one of the `_MAX_RETRIES_PER_MODEL + 1` attempts. If retries are configured as 0, which the tests do, the loop ends before the clean retry runs. The model is then skipped with no error recorded.
- **Solution:** Make the strip-and-retry a separate inner retry that does not count against the transient-error budget. Also record the 400 error message when the second attempt fails.
- **Status:** FIXED

## P-008 🟠 Ingestion and chat compete for the same CPU embedding model
- **Where:** `apps/api/app/ingestion/pipeline.py` (embed stage) and `apps/api/app/rag/search.py` (query embed). Both call the same `fastembed` model through `asyncio.to_thread`.
- **Problem:** While a document is being embedded, chat queries wait on the same ONNX session and CPU threads. Earlier logs show query embeds of `14.19s` and `11.90s` during and after ingestion, against `~1.1s` when idle. Users feel this as "chat is slow after I upload".
- **Solution:**
  - Give query embedding priority: a `threading.Semaphore(1)` for ingestion batches, and yield between batches (`await asyncio.sleep(0)`) so chat requests can interleave.
  - Optionally load a second, smaller ONNX session with `threads=2` for ingestion so queries keep 4 threads.
- **Status:** FIXED

## P-009 🟢 Dead code and duplicate values left in recent edits
- **Where:**
  - `chunker.py`: `_NON_LATIN_HEAVY_MAX_CHARS` is never used.
  - `classify.py`: `_NON_COURSE_PREFIXES` lists `"MEMO"` twice.
  - `main.py`: the startup log still says `v2.0`.
- **Solution:** Remove the unused constant and the duplicate, and bump the version string, or read it from one `__version__`.
- **Status:** FIXED

## P-010 🟡 The existing WhatsApp notice is still chunked the old way
- **Where:** Database, document `32389f85-cb2c-43e8-a763-19a4e6321ac9` (9 chunks)
- **Problem:** The Bengali-aware token counter only applies to new ingestions. The notice uploaded earlier is still split into 9 fragments, so its effective date sits apart from its fee table. That hurts retrieval and answer completeness.
- **Solution:** Re-run ingestion for every document. Use `POST /documents/{id}/retry` per document, or add an admin "Re-index all" action that re-queues every `ACTIVE` document. Also fix its metadata: course code `IMAGE-2026` and kind `OTHER` came from the old heuristic.
- **Status:** FIXED

## P-011 🟡 Citations are saved with one `INSERT` per row inside the transaction
- **Where:** `apps/api/app/routers/chat.py` → `_save_assistant()` (a `for item in citations: await conn.execute(...)` loop)
- **Problem:** That is up to 6 sequential database round trips on every answer, and it happens after streaming, so the `done` event arrives later.
- **Solution:** Replace the loop with one `conn.executemany(...)`, or a single `INSERT ... SELECT FROM unnest($ids, $pages, $idx, $scores)`.
- **Status:** FIXED

---

## P-012 🔴 Any teacher or staff member can take down any document via "moderation"
- **Where:** `apps/api/app/routers/documents.py` → `moderate_document()`. It is guarded by `require_moderator` (TEACHER/STAFF/ADMIN).
- **Problem:** The endpoint never checks that the document is actually a student submission in `PENDING_REVIEW`. Any teacher or staff member can call `POST /documents/{id}/moderate {"decision":"REJECTED"}` on any **ACTIVE official document**, including an ADMIN's, from any department. The code then sets `status = 'ARCHIVED'` and the document vanishes from every answer. They can also flip any REJECTED document back to APPROVED.
- **Solution:**
  1. Require `doc.review_status = 'PENDING_REVIEW'`, or `uploader_role = 'STUDENT'` for re-review. Otherwise return `409`.
  2. Non-admins may only moderate documents in categories where their role is in `allowed_upload_roles`. Optionally also require the same department (or a university-wide document).
  3. Forbid self-moderation (`uploaded_by = moderator.id`).
  4. Write an audit row for every decision (see the audit log entry below if one gets added).
- **Status:** FIXED

## P-013 🔴 Any teacher or staff member can supersede and silently archive any document
- **Where:** `apps/api/app/routers/documents.py` → `upload_document()`: `if supersedes_doc_id is not None: old_exists = SELECT 1 FROM documents WHERE id = $1`
- **Problem:** The only check is that the old document exists. A STAFF user in ACCOUNTS can upload any file with `supersedes_doc_id = <CSE curriculum id>`. When ingestion finishes, the atomic-supersede step archives the real curriculum, so a wrong file can replace any official document.
- **Solution:** Allow superseding only when the uploader is ADMIN, or uploaded the old document, or has upload rights to the old document's category (and same department when it has one). Also require the new document to stay in the same category, or at least a category the uploader may upload into. Log every supersede.
- **Status:** FIXED

## P-014 🟢 Duplicate-upload error reveals hidden documents' titles and IDs
- **Where:** `upload_document()` → `409 This file already exists as '{title}' ({id})`
- **Problem:** A STUDENT who uploads a file that matches someone else's `PROCESSING` or `PENDING_REVIEW` document learns that document's title and UUID, even though they cannot see it in the library.
- **Solution:** For students, return a generic "This file has already been submitted" unless they own the existing document or it is `ACTIVE + APPROVED`.
- **Status:** FIXED

## P-015 🟡 Blocking file I/O inside async request handlers
- **Where:** `upload_document()` (`storage.save(storage_key, data)` writes up to 25 MB synchronously, `hashlib.sha256(data)`, `sniff_file_type`); `delete_document()` (`storage.delete`); `download_document()` (`storage.path`)
- **Problem:** These calls run on the event loop. A 25 MB upload stalls every other request: chat streams, status polling, login. Uploads feel slow, and live chat stutters while someone uploads.
- **Solution:** Wrap them in `await asyncio.to_thread(storage.save, key, data)`, and do the same for hashing, sniffing and delete. Ideally stream the upload to disk in 1 MB chunks while hashing, instead of reading `max_bytes + 1` into memory.
- **Status:** FIXED

## P-016 🟡 No way to re-index ACTIVE documents; restoring a REJECTED document leaves it invisible
- **Where:** `retry_document()` (`if status != 'FAILED': 409`) and `restore_document()`
- **Problem:**
  - After any chunker or embedding upgrade (for example the Bengali token counter), existing documents can never be re-processed from the UI. See P-010.
  - `restore` sets `status = 'ACTIVE'` but leaves `review_status = 'REJECTED'`. Search requires `APPROVED`, so the document looks restored but never appears in answers.
- **Solution:**
  - Allow retry for `ACTIVE` documents, renaming it "Re-index", for the owner or an admin. Add `POST /admin/reindex-all`.
  - In `restore`, either require `review_status <> 'REJECTED'` or reset it to `PENDING_REVIEW` / `APPROVED` explicitly, with a confirmation prompt in the admin UI.
- **Status:** FIXED

## P-017 🟢 Every download is named `original.pdf` / `original.jpg`
- **Where:** `download_document()` → `filename=path.name`
- **Problem:** Users who download several notices end up with `original.pdf`, `original (1).pdf`, and so on.
- **Solution:** Use a slugified `title_en` plus the extension, for example `filename=f"{slugify(row['title_en'])}{path.suffix}"`. Starlette encodes non-ASCII names with RFC 5987 `filename*`.
- **Status:** FIXED

## P-018 🟢 Stale legacy documentation and generator script at the repo root
- **Where:** `all.py` (42 KB; it writes README/architecture/prd/database docs that describe the old **Groq + Supabase Auth + LangGraph** stack), and probably `HANDOFF.md`, `docs/prd.md`, `docs/database.md`, `docs/dfd.md`, `docs/agent.md`
- **Problem:** These contradict the current TokenHarbor / FastAPI-JWT / local-storage design in `docs/architecture.md` and `docs/implementation.md`. A teammate or examiner reading them gets the wrong picture, and running `all.py` would overwrite the docs with stale content.
- **Solution:** Delete `all.py`, or move it to `docs/archive/`. Add a banner such as "Superseded by architecture.md v2" to the outdated docs, or update them.
- **Status:** FIXED

## P-019 🟠 Hybrid search's lexical (FTS + ILIKE) leg returns 0 hits on natural-language, Bengali, and Banglish questions
- **Where:** `supabase/migrations/0010_search_and_cache_v2.sql` → `hybrid_category_rag_search()` (`websearch_to_tsquery('simple', norm_q)` and `content_markdown ILIKE '%' || like_q || '%'`)
- **Problem:**
  1. `websearch_to_tsquery('simple', ...)` combines **every single word with AND (`&`)** and removes **no stop words** (because the `'simple'` dictionary has no stop-word list).
  2. `content_markdown ILIKE '%' || like_q || '%'` looks for the **entire question verbatim as a contiguous substring**.
  3. As a result, any natural question containing `"what"`, `"is"`, `"the"`, `"কত"`, `"কবে"`, `"korle"`, `"koto"`, etc. fails both FTS and ILIKE completely.
- **Evidence (verified live against PostgreSQL):**
  - `'What is the CSE semester fee?'` → `tsq = 'what' & 'is' & 'the' & 'cse' & 'semester' & 'fee'` → `fts_hits=1`, `ilike_hits=0`
  - `'semester fee late korle koto fine?'` → `fts_hits=0`, `ilike_hits=0`
  - `'সিএসই সেমিস্টার ফি কত?'` → `fts_hits=0`, `ilike_hits=0`
  - `'hall fee'` → `fts_hits=0`, `ilike_hits=0`
  The lexical leg of RRF hybrid search is effectively dead for real questions, so retrieval degrades to dense-only search and loses exact course-code / memo-number / room-number boosts.
- **Solution:**
  1. Build a bilingual stop-word stripper (English + Bengali + Banglish interrogatives/particles like `what/is/the/how/when/কত/কবে/কী/কি/হবে/koto/kobe/korle/bolo`) in Python or SQL, and build an **OR-joined `tsquery`** (`term1 | term2 | ...`) ranked by `ts_rank_cd(fts_tokens, or_tsq)` — chunks matching more distinct keywords automatically rank highest without failing when a single question word is absent.
  2. Replace the useless full-sentence `ILIKE` with **trigram word similarity** (`pg_trgm` is already installed and `idx_chunks_trgm` already exists!) or per-keyword matching on significant tokens (course codes, memo numbers, Bengali nouns).
- **Status:** FIXED

## P-020 🟠 `hybrid_category_rag_search` does not expand parent categories to children — scoping by a parent category returns 0 hits
- **Where:** `supabase/migrations/0010_search_and_cache_v2.sql` lines 103–105 (`dc.category_id = ANY (filter_category_ids)`) vs. `apps/api/app/rag/search.py` `fetch_recent_hits()` (which DOES expand `id = ANY($1) OR parent_id = ANY($1)`).
- **Problem:** Verified in live DB: `0/19` documents sit on parent categories (`19/19` sit on child sub-categories). Passing a parent category UUID (e.g., `fees`, `notices`, `study-hub`) to `/chat/stream` or `/chat/query` returns **0 hits** from `hybrid_category_rag_search`. Furthermore, the Chat UI works around this by adding every child UUID individually, which hits the `MAX_SCOPE = 8` cap as soon as the user selects 2–3 parent groups (silently dropping the remaining sub-categories!).
- **Solution:**
  1. Add an `expanded_cats` CTE inside `hybrid_category_rag_search`: `SELECT id FROM categories WHERE id = ANY(filter_category_ids) OR parent_id = ANY(filter_category_ids)`.
  2. Update `invalidate_query_cache(p_category_ids)` to also invalidate cache rows scoped to any parent of `p_category_ids`.
  3. Let the Chat UI Scope Popover select a parent category by its single parent UUID when all its children are chosen (avoiding the 8-slot cap).
- **Status:** FIXED

## P-021 🟡 `effective_from` fakes `CURRENT_DATE` on upload, corrupting conflict-resolution priority; misleading SQL comment
- **Where:** `apps/api/app/routers/documents.py:377` (`COALESCE($21, CURRENT_DATE)`), `supabase/migrations/0002_tables.sql:77`, `supabase/migrations/0010_search_and_cache_v2.sql:7`
- **Problem:**
  1. Verified live in DB: **10 of 19** active documents have `effective_from == uploaded_date` because leaving `Effective from` blank silently stamps today's date (`CURRENT_DATE`). For example, the uploaded WhatsApp notice is dated **21 April 2026**, yet it was stamped `Effective: 2026-11-28`, causing the LLM to report a date conflict. Worse, if an admin uploads an *older* archival PDF today without filling the date, Conflict Priority will falsely treat it as newer than a more recent notice uploaded last week!
  2. Migration `0010` claims in its header comment to enforce `effective_from <= CURRENT_DATE`, but the `WHERE` clause never checks it. (Note: university notices like upcoming exam schedules or holiday circulars *should* remain searchable before their effective date, so the comment itself is misleading.)
- **Solution:**
  1. Allow `effective_from` to be `NULL` in `documents` when not explicitly provided or extracted by AI auto-categorize.
  2. In `compose_node`, show `Effective: YYYY-MM-DD` only when known, and `Uploaded: YYYY-MM-DD` separately so conflict priority only overrides based on real document dates.
  3. Fix the misleading comment in `0010` (or add an explicit `published_at` vs `effective_from` distinction).
- **Status:** FIXED

## P-022 🟡 `query_cache` never purges expired rows & misses invalidation on category reactivation/re-parenting
- **Where:** `apps/api/app/rag/cache.py`, `apps/api/app/ingestion/pipeline.py`, `apps/api/app/routers/categories.py:249`
- **Problem:**
  1. Expired rows (`expires_at <= NOW()`) are never deleted from `query_cache`, causing unbounded table & index growth.
  2. `categories.py` only calls `invalidate_query_cache` when `is_active` is set to `False` — reactivating a category (`False -> True`) or changing `parent_id` leaves stale cached answers/refusals alive for up to 14 days.
- **Solution:** Add `DELETE FROM query_cache WHERE expires_at <= NOW()` to the worker's periodic 120-second maintenance sweep in `pipeline.py`, and call `invalidate_query_cache` whenever `is_active` or `parent_id` changes in `update_category()`.
- **Status:** FIXED

## P-023 🟠 Admin endpoints allow approving SUSPENDED users, use unescaped `ILIKE` wildcards, and lack an audit log
- **Where:** `apps/api/app/routers/admin.py:45, 92, 102`, `apps/api/app/routers/documents.py:162`
- **Problem:**
  1. `approve_user` only checks `if target["status"] == "ACTIVE": 409`, allowing `/approve` to accidentally un-suspend a `SUSPENDED` account and change its role without going through `/reactivate`.
  2. Search filters in `list_users` (`admin.py:45`) and `list_documents` (`documents.py:162`) pass raw user input into `ILIKE '%q%'` without escaping `%`, `_`, or `\` (typing `_` or `%` matches every row and can trigger slow scans).
  3. No `audit_logs` table exists for institutional accountability (who approved/suspended a user, moderated/deleted/superseded an official notice, or changed taxonomy permissions).
- **Solution:**
  1. Require `target["status"] == "PENDING"` in `approve_user` (return `409` for `SUSPENDED` too).
  2. Add a shared `escape_ilike(q)` helper and use `ILIKE $n ESCAPE '\'` across `admin.py` and `documents.py`.
  3. Add an append-only `audit_logs` migration + helper called on auth/admin/moderation/supersede/delete actions.
- **Status:** FIXED

## P-024 🟠 `scripts/db.py reset` drops the entire `public` schema with zero safety guard; `migrate()` has no advisory lock
- **Where:** `apps/api/scripts/db.py:56-105`
- **Problem:**
  1. Running `python apps/api/scripts/db.py reset` executes `DROP SCHEMA IF EXISTS public CASCADE` immediately with no `APP_ENV` check and no confirmation flag — one accidental command with a production/Supabase `.env` wipes the entire database.
  2. `migrate()` runs without a PostgreSQL advisory lock (`pg_advisory_lock`), so concurrent deploys can race on DDL.
- **Solution:** Refuse `cmd_reset` unless `settings.is_local` is True AND `--force` (or interactive `"yes"`) is provided. Wrap `migrate()` in `SELECT pg_advisory_lock(72839104)` / `pg_advisory_unlock`.
- **Status:** FIXED

## P-025 🟠 `PATCH /documents/{id}` lets students mutate already-approved official docs & leaves stale chunk headers/embeddings
- **Where:** `apps/api/app/routers/documents.py:509-605`
- **Problem:**
  1. Once a student submission into an official category is approved by a moderator (`trust_level='OFFICIAL', review_status='APPROVED'`), the student (`uploaded_by == user.id`) can still `PATCH` its `title_en`, `effective_from`, `course_code`, and `document_kind` without triggering re-review!
  2. Every chunk in `document_chunks.content_markdown` embeds the contextual header `[Title | Kind | Category | Dept | Course | Effective | Page | Section]` at ingestion time. Updating metadata via `PATCH` updates `documents` (and `category_id`/`department_id` columns on chunks) but leaves the **old title, course code (e.g. `IMAGE-2026`), and effective date baked inside `content_markdown` and the vector embeddings**!
- **Solution:**
  1. Forbid students from editing `OFFICIAL + APPROVED` documents (return `403`, or reset `review_status = 'PENDING_REVIEW'` upon edit).
  2. When header-bearing fields (`title_en`, `title_bn`, `category_id`, `department_id`, `course_code`, `document_kind`, `effective_from`) change, either rewrite the `[...]` header line on existing chunks + trigger async re-embedding, or automatically enqueue a lightweight re-embed job.
- **Status:** FIXED

## P-026 🟠 Multi-page scanned PDFs process Vision pages sequentially (3× slower than intended) & single worker blocks quick uploads
- **Where:** `apps/api/app/ingestion/pipeline.py:224-312` (`for idx in visual_indices: ... await llm.vision_transcribe(...)`) and `worker_loop()` (`pipeline.py:575-611`)
- **Problem:**
  1. Even though `config.py` defines `VISION_MAX_CONCURRENCY = 3` and `llm.py` enforces `_vision_semaphore()`, `_process_visual_pages()` awaits each page inside a sequential `for` loop — so concurrency is effectively **1**. A 12-page scanned PDF takes `12 × ~20s = 4 minutes` instead of `~80s`.
  2. `worker_loop()` processes only 1 job at a time. While one multi-page PDF waits on Vision API network I/O, small `.txt`/`.docx`/`.md` uploads sit stuck in `QUEUED`.
- **Solution:**
  1. Process `visual_indices` with `asyncio.gather` bounded by `asyncio.Semaphore(settings.vision_max_concurrency)` (protecting progress updates cleanly), immediately delivering a **~3× speedup** on multi-page scans.
  2. Run 2 concurrent job slots in `worker_loop` (using `asyncio.TaskGroup` / bounded task set) paired with the embedding semaphore from P-008.
- **Status:** FIXED

## P-027 🟡 Deactivating a category hides it from UI filters while its documents remain searchable in unscoped chat
- **Where:** `apps/api/app/routers/categories.py:214-253` and `supabase/migrations/0010_search_and_cache_v2.sql:98-112`
- **Problem:** An admin can deactivate (`is_active = false`) a leaf category that still holds `ACTIVE` documents. The category vanishes from `/categories` (so neither Chat nor Dashboard can filter by it), yet `hybrid_category_rag_search` and `fetch_recent_hits` never check `categories.is_active`, so those hidden-category documents continue to surface in unscoped chat answers.
- **Solution:** Join `categories c ON c.id = d.category_id AND c.is_active` inside `hybrid_category_rag_search` and `fetch_recent_hits`, OR warn/block deactivation in `update_category` while `ACTIVE` documents are still assigned to that category.
- **Status:** FIXED

## P-028 🟠 `extract_pdf` buffers all 300-DPI PNG page renders in RAM at once — OOM risk on large scanned PDFs
- **Where:** `apps/api/app/ingestion/extract.py:558-592` (`extract_pdf`) and `extract.py:627-647` (`extract_image` for multi-frame TIFF)
- **Problem:** A 150-page scanned PDF (`MAX_PAGES_PER_DOC=150`) rendered at 300 DPI produces ~3–6 MB of uncompressed PNG per page. `extract_pdf()` renders and stores **all 150 pages' `image_bytes` in RAM simultaneously (450–900 MB)** before `_process_visual_pages()` even starts processing page 1 and freeing memory. Two concurrent uploads on a 1–2 GB container will OOM-kill the API process.
- **Solution:** Do not render PNG bytes inside `extract_pdf()`. During the initial scan, mark visual pages with `method="pending-visual"` and `image_bytes=None`, then render each PDF page **on demand** inside `_process_visual_pages()` right before OCR/Vision and discard the pixmap immediately after. Keeps peak RAM under ~25 MB regardless of PDF length.
- **Status:** FIXED

## P-029 🟠 Standard-mode RapidOCR can silently corrupt or drop Bengali text on bilingual notices without escalating to Vision
- **Where:** `apps/api/app/ingestion/ocr.py:325-344` (`should_escalate_to_vision`) and `apps/api/app/ingestion/script_health.py`
- **Problem:** RapidOCR's default ONNX weights only support **English + Chinese** (zero Bengali support). On a bilingual Bangladeshi notice (English letterhead/headings + Bengali body/table), RapidOCR can extract >60 characters of clean English header at ≥0.85 confidence while dropping or garbling the Bengali body into CJK/Latin artifacts—passing `should_escalate_to_vision()` without escalating to `gpt-6-luna` Vision!
- **Solution:**
  1. Detect spurious CJK characters (`[\u4E00-\u9FFF]`) in `assess_text_health()` and `should_escalate_to_vision()` — a telltale sign RapidOCR misread Bengali glyphs as Chinese.
  2. When Tesseract `ben+eng` is unavailable and `engine_used == "rapidocr"`, escalate `uploaded-image` and `large-embedded-image` pages to Vision whenever `llm.available()` is True unless the user explicitly forced `OCR_ENGINE=rapidocr` (or verify recognized character density against RapidOCR's detected text box count).
- **Status:** FIXED

## P-030 🟠 `normalize.py` `_repair_tables` breaks Markdown tables containing escaped pipes `\|`
- **Where:** `apps/api/app/ingestion/normalize.py:89-90` (`trimmed.split("|")`) vs. `apps/api/app/ingestion/extract.py:76` (`replace("|", "\\|")`)
- **Problem:** `extract.py` escapes literal `|` characters inside DOCX/XLSX/CSV table cells as `\|`, but `normalize.py` then splits every table row with plain `trimmed.split("|")`. Any cell containing `\|` splits into two bogus columns, misaligning all subsequent cells in that row and inflating table width.
- **Solution:** Split pipe cells with a negative lookbehind: `re.split(r"(?<!\\)\|", trimmed)`. Add a unit test in `test_ingestion_v2.py` verifying escaped pipes stay inside a single cell.
- **Status:** FIXED

## P-031 🟡 DOCX text boxes / content controls & PPTX grouped shapes are skipped; PPTX has no embedded-image cap or logo deduplication
- **Where:** `apps/api/app/ingestion/extract.py:298-336` (`extract_docx`), `extract.py:371-408` (`extract_pptx`)
- **Problem:**
  1. `extract_docx()` iterates direct children of `body` for `p` and `tbl` only, silently skipping Word **Content Controls (`w:sdt`)** and standalone **Text Boxes (`w:txbxContent`)** where university memo numbers, dates, and callout boxes often live. It also collapses the entire DOCX to `page_number=1` even when explicit `<w:br w:type="page"/>` breaks exist.
  2. `extract_pptx()` never recurses into **grouped shapes (`shape.shape_type == 6`)**, silently dropping text/tables inside grouped diagrams.
  3. `extract_pptx()` has **no `_MAX_EMBEDDED_IMAGES_PER_DOC` limit and no hash deduplication** — a 40-slide deck with a university logo picture on every slide triggers **40 redundant Vision API calls** for the exact same logo!
- **Solution:**
  1. Traverse `w:sdt`/`w:sdtContent` (and `w:txbxContent`) in `extract_docx()`, incrementing `page_number` on explicit page breaks.
  2. Recursively walk grouped shapes in `extract_pptx()`, deduplicate embedded image blobs by SHA-256 hash across slides/DOCX media, and enforce `_MAX_EMBEDDED_IMAGES_PER_DOC`.
- **Status:** FIXED

## P-032 🟡 `extract_xlsx` has no row/column ceiling; `extract_html` regex fallback skips HTML entity unescaping
- **Where:** `apps/api/app/ingestion/extract.py:179-185` (`extract_html`), `extract.py:447-465` (`extract_xlsx`)
- **Problem:**
  1. `extract_xlsx()` reads every row/column without bounds; an Excel workbook with 50,000 rows or 100 trailing formatted columns builds a multi-megabyte Markdown string and stalls CPU embedding, and it does not cap sheet count with `settings.max_pages_per_doc`.
  2. In `extract_html()`, while `markdownify` is listed in `requirements.txt`, the `ImportError` fallback uses `re.sub(r"<[^>]+>", " ", cleaned_html)` without `html.unescape()`, which would leave raw `&amp;`, `&nbsp;`, and numeric Bengali HTML entities unescaped if `markdownify` is absent.
- **Solution:**
  1. Cap `extract_xlsx()` at e.g. `5,000` non-empty rows and `50` columns per sheet (recording a truncation warning in `page.meta["warnings"]`) and cap sheets at `settings.max_pages_per_doc`.
  2. Call `html.unescape()` in the `extract_html()` fallback path.
- **Status:** FIXED

## P-033 🟡 `detect.py` skips JSON validation for files ≤ 256 bytes and lets binary blobs pass as CP1252 text
- **Where:** `apps/api/app/ingestion/detect.py:85-103` (`_check_text_bytes`)
- **Problem:**
  1. `cp1252` decodes almost any byte sequence without NUL bytes, so non-NUL binary payloads renamed to `.txt`/`.csv` pass sniffing.
  2. Invalid `.json` files ≤ 256 bytes (e.g., `{"broken":`) bypass `json.loads()` because of the `if len(data) > 256:` heuristic.
  3. BigTIFF magic headers (`II+\x00`, `MM\x00+`) are not recognized.
- **Solution:** Add an explicit `is_full: bool = True` parameter to `sniff_file_type()` so small JSON files are validated properly; reject text files with >5% non-whitespace control characters (`< 0x20` excluding `\n\r\t`); add BigTIFF magic bytes.
- **Status:** FIXED

## P-034 🟡 `script_health.py` misses mixed Unicode-header + Bijoy-body PDFs and leaves `"mj"` marker dead
- **Where:** `apps/api/app/ingestion/script_health.py:40, 89-93, 113`
- **Problem:** Real Bangladeshi university circulars often have a Unicode Bengali letterhead (so `has_bengali == True` because the header alone has ≥ 8 Bengali characters) combined with a **SutonnyMJ/Bijoy** body typed by a clerk. Line 113 checks `if strict_bijoy_hit and not has_bengali:`, which skips visual routing whenever the header is Unicode! Additionally, `"mj"` in `_BIJOY_FONT_MARKERS` is sliced off by `[:-1]` on line 92 and never evaluated.
- **Solution:** Route to visual extraction whenever `strict_bijoy_hit` is True AND (`not has_bengali` OR `mojibake_ratio >= 0.008` OR Bengali glyph share is below 25% of non-ASCII/extended characters). Either evaluate `"mj"` cleanly (with a mojibake check) or remove it from `_BIJOY_FONT_MARKERS`.
- **Status:** FIXED

## P-035 🟠 `MarkdownRich` fails to render `---` rules, breaks `[n]` citations inside `**bold**`, mangles `snake_case`, and breaks escaped table pipes
- **Where:** `apps/web/components/chat/markdown-rich.tsx:79, 167, 200-217, 235-239, 250-314`
- **Problem:**
  1. **No horizontal rule (`---`):** Models regularly emit `---` between sections (observed live in Turn 2 `"whats the latest update"`), which renders as literal raw `---` text.
  2. **Citations inside bold/italic are NOT clickable:** `Inline` splits with a single non-recursive regex, so `**1. JSTU Notice — [1]**` matches as bold text and renders `[1]` as plain text instead of a clickable citation button!
  3. **`snake_case` identifiers mangled:** `_[^_\n]+_` turns `effective_from` or `user_id` into italicized text with underscores stripped (`effective*from*`).
  4. **Escaped table pipes `\|` split cells:** Line 79 uses `.split("|")` instead of `/(?<!\\)\|/`.
  5. **Python typo `line.lstrip?.()` + `declare global { interface String { lstrip?: () => string; } }`** (lines 167, 235–239) pollutes the global `String` interface.
  6. **Markdown links `[label](https://...)`** are not rendered as safe `<a>` links.
- **Solution:**
  1. Render `/^[-*_]{3,}$/` as `<hr className="my-2.5 border-[var(--border)]" />`.
  2. Parse `[n]` citation buttons recursively inside `<strong>` and `<em>` spans.
  3. Guard underscore italics with word boundaries (`/(?<![\w])_[^_\n]+_(?![\w])/`) and split table cells with `/(?<!\\)\|/` (unescaping `\\|` → `|`).
  4. Remove the `lstrip` global hack and add safe `https?://` link rendering (`rel="noopener noreferrer" target="_blank"`).
- **Status:** FIXED

## P-036 🟠 No Edit Metadata UI on Dashboard; Teachers & Staff have NO UI to moderate pending student uploads; Dashboard hard-caps at 100 docs
- **Where:** `apps/web/app/dashboard/page.tsx:56, 203-211, 309-342, 454-529`
- **Problem:**
  1. The backend implements `PATCH /documents/{id}`, but the frontend has **no Edit button or modal**. Users cannot fix a wrong title, course code (`IMAGE-2026`), category, effective date, or tags after upload without deleting and re-uploading from scratch.
  2. The backend's `POST /documents/{id}/moderate` allows **`ADMIN`, `TEACHER`, and `STAFF`** (`require_moderator`), yet the moderation UI only lives inside `/admin` (which is strictly `ADMIN`-only and only linked when `user.role === "ADMIN"`). Teachers and Staff have **zero UI access** to the moderation queue!
  3. `GET /documents?limit=100` has no pagination ("Load more") and no Status (`ACTIVE`/`FAILED`/`ARCHIVED`) or Department filter in the Dashboard toolbar.
- **Solution:**
  1. Add an **Edit Document** modal in Dashboard wired to `PATCH /documents/{id}` (visible to admins and eligible owners).
  2. Expose a **Pending Reviews** queue view accessible to `TEACHER`, `STAFF`, and `ADMIN` (either as a Dashboard tab or `/moderation` route) so faculty/staff can actually moderate student submissions.
  3. Add offset pagination ("Load more") + Status & Department filters in Dashboard.
- **Status:** FIXED

## P-037 🟡 `UploadDialog` leaks stale metadata when replacing files and ignores re-selecting the same file
- **Where:** `apps/web/app/dashboard/upload-dialog.tsx:202-215, 240-253, 392-399`
- **Problem:**
  1. If a user picks File A (e.g., `CSE-301 Syllabus`), then drops File B (`Bus Routes`) in the same open modal, lines 203–214 only overwrite `titleBn`, `departmentId`, `courseCode`, `semester`, `effectiveFrom`, `expiresAt`, and `tags` when `suggestion.<field>` is truthy (`if (suggestion.course_code) setCourseCode(...)`). **Stale metadata from File A silently stays attached to File B!**
  2. `<input type="file">` never clears `e.target.value = ""` after selection, so re-selecting the same file (e.g., after fixing an error or editing a file on disk) does not trigger `onChange`.
- **Solution:** Reset all optional metadata fields to defaults inside `handleSelectFile` (or unconditionally assign `suggestion.course_code ?? ""`, `suggestion.tags ?? []`, etc.) and set `e.target.value = ""` inside the file input's `onChange`.
- **Status:** FIXED

## P-038 🟡 `CitationDrawer` lacks mobile backdrop / Escape-key close, re-animates the whole panel on citation switch, and cannot preview HEIC/TIFF photos inline
- **Where:** `apps/web/components/chat/citation-drawer.tsx:16-21, 37-44, 104-119`
- **Problem:**
  1. Below `xl:` screens, the fixed slide-over drawer has **no backdrop** and **no `Escape` key handler**, making dismissal awkward on laptops/tablets.
  2. Putting `key={`${citation.document_id}-${citation.page_number}-${citation.index}`}` on `<motion.aside>` causes the entire drawer to unmount and re-slide from the right every time you click from citation `[1]` to `[2]`.
  3. Uploaded iPhone photos (`IMAGE_HEIC`) and multi-page scans (`IMAGE_TIFF`) cannot render inside browser `<img>` tags, falling back to a plain snippet card.
- **Solution:**
  1. Keep `<motion.aside>` mounted with a stable key and put `key={`${citation.document_id}-${citation.page_number}`}` on the `<iframe>` / `<img>` so switching citations transitions cleanly while still forcing Chromium's PDF viewer to jump to `#page=N`.
  2. Add an `Escape` listener and a mobile/tablet backdrop (`xl:hidden`).
  3. Add a `GET /documents/{id}/preview?page=N` endpoint that serves browser-renderable JPEG for `IMAGE_HEIC` / `IMAGE_TIFF`.
- **Status:** FIXED

## P-039 🟢 `ModalDialog` renders an `<h1>` heading inside every mounted dialog
- **Where:** `apps/web/components/ui/dialog.tsx:141`
- **Problem:** Every page using `ModalDialog` or `ConfirmDialog` mounts extra `<h1>` elements in the DOM even while closed, breaking semantic heading hierarchy (`one <h1> per page`) for screen readers and accessibility audits.
- **Solution:** Change `<h1 id={titleId}>` to `<h2 id={titleId}>` inside `ModalDialog`.
- **Status:** FIXED

## P-040 🟠 `chat/page.tsx` bleeds filter state across sessions, yanks scroll position during streaming, and lacks non-Chromium textarea auto-grow
- **Where:** `apps/web/app/chat/page.tsx:224-226, 246-256, 383-405, 634`
- **Problem:**
  1. **Filter leakage across sessions:** `openSession()` restores `scope`, `departmentId`, `lang`, and `selectedModel`, but does **not** persist or reset `selectedKinds` and `includeCommunity`. Filters set in Session A silently restrict Session B.
  2. **Aggressive scroll-yank during streaming:** `useEffect(() => bottomRef.current?.scrollIntoView(...), [messages, streaming])` fires on every single streamed token, fighting the user if they scroll up to read an earlier passage or table while an answer streams.
  3. **Orphan user messages on disconnect:** If the user clicks Stop or disconnects mid-stream before `done`, `_prepare_turn` already saved the `USER` row in `chat_messages`, while no `ASSISTANT` row is saved (or saved only on clean completion) — reopening the session shows an unanswered user message with no retry/regenerate button.
  4. **Browser compatibility:** Composer `<textarea>` relies solely on CSS `field-sizing-content`, which is not yet supported in Firefox/Safari (staying 1 line tall on multi-line input).
- **Solution:**
  1. Persist `document_kinds` and `include_community` on `chat_sessions` (or reset both in `openSession` and `newChat`).
  2. Only auto-scroll when the scroll container is already within ~120 px of the bottom (`isNearBottomRef`).
  3. Add a **Regenerate** button on failed/stopped turns and a small `scrollHeight` fallback for browsers lacking `field-sizing: content`.
- **Status:** FIXED

## P-041 🟡 Admin console hardcodes rejection reasons, suspends accounts without confirmation, and cannot reject spam pending registrations
- **Where:** `apps/web/app/admin/page.tsx:305-326, 400-417, 488-525, 585-600`
- **Problem:**
  1. **Hardcoded rejection note:** Clicking **Reject** on a student submission immediately sends `{ decision: "REJECTED", review_note: "Declined by admin" }` with no confirmation and no way to give feedback to the student.
  2. **No confirmation on Suspend:** Clicking **Suspend** immediately locks out a teacher/staff/student account in one accidental click (unlike destructive actions elsewhere that use `ConfirmDialog`).
  3. **No Reject/Remove on pending registrations:** Spam or mistaken teacher/staff registrations sit in the Approvals queue forever because the only action is **Approve**.
  4. **Knowledge Gap resolution:** The backend accepts `resolved_by_doc_id` on `PATCH /admin/gaps/{id}`, but the UI never lets the admin link the resolving document.
- **Solution:**
  1. Open a `ModalDialog` on document rejection to enter a real `review_note` (required or optional with clear default).
  2. Guard **Suspend** with `ConfirmDialog`.
  3. Add a **Reject** action on pending registrations (calling `/suspend` or a dedicated reject endpoint) and an optional resolving-document picker on Knowledge Gaps.
- **Status:** FIXED

## P-042 🟡 `UploadDialog` progress stepper jumps backwards at 92% (`store` stage), and `Supersedes` dropdown only lists filtered dashboard docs
- **Where:** `apps/web/app/dashboard/upload-dialog.tsx:47-54, 360-363, 623-642`
- **Problem:**
  1. `STAGES` contains `extract`, `ocr`, `normalize`, `chunk`, `embed`, `done` — it omits `"store"` (emitted at `92%` by `pipeline.py:446`). When `stage === "store"`, `STAGES.findIndex(...)` returns `-1` and `Math.max(0, -1)` resets the stepper highlight **back to step 0 (`Extract`)** right before completion!
  2. The `Supersedes older document` `<select>` reads `existingDocs` from the Dashboard's current filtered view (capped at 40). If the user searched or filtered the Dashboard before clicking Upload, the document they want to supersede isn't listed; conversely, non-admins see documents from categories they cannot supersede (see P-013).
- **Solution:**
  1. Map `"claim"`/`"start"` → `0`, `"vision"` → `"ocr"`, and `"store"` → `"embed"` (or add `"store"` to `STAGES`) so the stepper only moves forward.
  2. Fetch active supersede candidates for the selected `categoryId` directly inside `UploadDialog` when `categoryId` changes.
- **Status:** FIXED

## P-043 🟠 Auth lacks password change/reset and server-side JWT revocation on logout
- **Where:** `apps/api/app/routers/auth.py`, `apps/api/app/security.py`, `apps/api/app/deps.py`
- **Problem:**
  1. **No password change or admin password reset:** Users cannot update their password, and admins cannot issue a password reset if someone forgets theirs.
  2. **7-day unrevocable JWTs on logout:** `POST /auth/logout` only clears the browser cookie; any copied token (e.g., from a shared university lab machine) remains accepted for up to 7 days (`JWT_EXPIRE_MINUTES=10080`) unless the account is suspended.
- **Solution:**
  1. Add `token_version INT NOT NULL DEFAULT 1` to `profiles`, include `"tv"` in JWT claims, check it in `get_current_user()` (zero extra queries since `PROFILE_SELECT` already reads `profiles`), and bump `token_version` on password change and "Sign out all sessions".
  2. Add `POST /auth/change-password` (verifying current password) and an admin password-reset endpoint + UI dialog.
- **Status:** FIXED

## P-044 🟡 `scripts/smoke.py` fails against v2.0 and leaves permanent junk test users in PostgreSQL
- **Where:** `apps/api/scripts/smoke.py:57, 73-96`
- **Problem:**
  1. Asserts `len(tree) == 6` — fails unconditionally because v2.0 added the 7th parent category (`study-hub`).
  2. Asserts `student cannot upload (403)` by sending empty `data={}` — fails because v2.0 allows student uploads (and empty form fields return `422`, not `403`).
  3. Registers a random `smoke.<suffix>@university.edu` user on every run and never deletes it (verified live: `smoke.np39u6@university.edu` is still sitting in `profiles`).
- **Solution:** Update `smoke.py` to expect `len(tree) >= 7`, test the actual v2.0 student upload policy (Study Hub → `COMMUNITY + APPROVED`, Official category → `OFFICIAL + PENDING_REVIEW`), and clean up created test rows at the end.
- **Status:** FIXED

## P-045 🟡 `pnpm lint` in `apps/web` is broken (`eslint` missing) and there are zero API/RBAC integration tests
- **Where:** `apps/web/package.json:9`, `apps/api/tests/`
- **Problem:**
  1. `apps/web/package.json` defines `"lint": "next lint"`, but `eslint` / `eslint-config-next` are not installed (verified: `apps/web/node_modules/.bin/eslint.cmd` does not exist).
  2. Existing `pytest` tests (`39` unit tests) test pure helpers and mocked LLM calls, with **zero FastAPI router/RBAC integration tests** — which allowed severe authorization bugs like P-012 and P-013 to go undetected.
- **Solution:** Install `eslint` + `eslint-config-next` (with a minimal flat config), and add `apps/api/tests/test_api_rbac.py` testing all 4 roles across auth, upload, edit, moderate, supersede, archive, restore, delete, taxonomy, and chat endpoints.
- **Status:** FIXED

## P-046 🟢 Deployment & repo hygiene: stray root `.log` files, hardcoded Windows path in `.env`, no CI workflow or request-ID tracing
- **Where:** repo root (`.api.log`, `.web.log`, `.jina.log`, `.minilm.log`, `.model.log`, `.rerank.log`), `.env` (`FASTEMBED_CACHE_DIR=D:/Varsity Project/models/fastembed`), `apps/api/app/main.py`
- **Problem:**
  1. Six stale root `.log` files clutter the repository root.
  2. `.env` uses a machine-specific absolute Windows path for `FASTEMBED_CACHE_DIR` even though `config.py` resolves relative `models/fastembed` portably from `REPO_ROOT`.
  3. No GitHub Actions CI workflow (`.github/workflows/ci.yml`) running `pytest`, `tsc --noEmit`, and `next build`, and no `X-Request-ID` middleware for correlating logs across Next.js proxy and FastAPI.
- **Solution:** Delete stale root `.log` files, switch `FASTEMBED_CACHE_DIR=models/fastembed`, add a lightweight `X-Request-ID` middleware in `main.py`, and add a CI workflow + optional Dockerfiles.
- **Status:** FIXED

---

## Summary & Recommended Fix Order

| Priority | Count | IDs | Focus |
| :--- | :---: | :--- | :--- |
| 🔴 **Critical** | **4** | `P-004`, `P-005`, `P-012`, `P-013` | Security & RBAC: Postgres loopback bind + password, `X-Forwarded-For` rate-limit spoofing, moderation & supersede authorization holes |
| 🟠 **High** | **16** | `P-001`, `P-002`, `P-008`, `P-019`, `P-020`, `P-023`, `P-024`, `P-025`, `P-026`, `P-028`, `P-029`, `P-030`, `P-035`, `P-036`, `P-040`, `P-043` | Retrieval accuracy (reranker header stripping, FTS OR/stop-words, parent-category expansion, follow-up full-page reload), performance (parallel Vision, embedding contention, on-demand PDF rendering), ingestion correctness (RapidOCR Bengali escalation, `\|` table bug), UX & auth (`MarkdownRich`, Edit/Moderation UI for Teachers/Staff, chat filter/scroll fixes, JWT revocation + password change) |
| 🟡 **Medium** | **20** | `P-003`, `P-006`, `P-007`, `P-010`, `P-011`, `P-015`, `P-016`, `P-021`, `P-022`, `P-027`, `P-031`, `P-032`, `P-033`, `P-034`, `P-037`, `P-038`, `P-041`, `P-042`, `P-044`, `P-045` | Reliability, edge-case extraction, admin ergonomics, re-indexing, test coverage |
| 🟢 **Low** | **6** | `P-009`, `P-014`, `P-017`, `P-018`, `P-039`, `P-046` | Cleanup, accessibility, download filenames, docs & repo hygiene |

> **Total verified issues logged:** **46** (`P-001` through `P-046`), every one confirmed directly against source code and/or live database & runtime behavior.

---

## Resolution & Verification Ledger (2026-11-28)

All **46 / 46** issues (`P-001` through `P-046`) have been implemented and verified end-to-end:

- **Database Migration `0011` (`supabase/migrations/0011_security_search_and_sessions_v3.sql`):** Applied cleanly (`profiles.token_version`, `audit_logs` + RLS, nullable `documents.effective_from`, `chat_sessions.selected_document_kinds` / `include_community`, `bilingual_or_tsquery`, `hybrid_category_rag_search` v3 with parent-category expansion + active category join + `pg_trgm`, parent-aware `invalidate_query_cache`).
- **Docker Security (`P-005`):** Verified `universe-db` bound strictly to `127.0.0.1:54322->5432/tcp`.
- **Backend Automated Suite (`P-045`):** `python -m compileall` + `pytest -q` → **51 passed, 0 failed** (including 12 new security, RBAC, search, and ingestion regression tests in `apps/api/tests/test_security_and_fixes.py`).
- **Frontend Verification (`P-045`):** `pnpm typecheck` (`0` errors) · `pnpm lint` (`0` warnings, `0` errors) · `pnpm build` (all 8 routes compiled cleanly).
- **Live Stack & Smoke Suite (`P-044`):** `python apps/api/scripts/smoke.py` → **14 / 14 checks passed**, zero orphaned users or documents.
- **Live RAG & Re-Index Verification (`P-001`–`P-003`, `P-010`, `P-016`, `P-019`, `P-020`):**
  - Re-indexed WhatsApp Hall Fee notice (`32389f85-cb2c-43e8-a763-19a4e6321ac9`) via `PATCH` + `POST /retry`: cleaned title/category/effective date (`2026-04-21`), cleared false `IMAGE-2026` course code, reduced fragmentation from `9` → `4` chunks.
  - Reranker top score rose from `0.002` → `0.993`; FTS v3 hits rose from `0` → `6–20` on natural English/Banglish/Bengali queries; parent-category search returned `3` hits (previously `0`).
  - Live 4-turn chat (`"hi"` → `"whats the latest update"` → `"JSTU Hall Fee Notice tell me details"` → `"bangla te bolo"`): all grounded with `1` clean citation on single-doc and follow-up turns and complete Bengali fee totals.
