# Deploying UniVerse RAG on 100% Free Tier (Fast, < 1.5s Responses)

This guide deploys **UniVerse RAG** on:
- **Database:** **Neon** (Free Postgres 16 + `pgvector` + `pg_trgm`)
- **Backend API:** **Render** (Free Web Service — 512 MB RAM, **~120 MB used**, `< 4s` boot)
- **Frontend:** **Vercel** (Free Hobby Plan — Next.js 15)
- **Embeddings:** **Google Gemini Embedding API** (`gemini-embedding-001`, 100% free on Google AI Studio, **no credit card**, ~150 ms latency, top Bengali + English accuracy)
- **File Storage:** Built-in **Neon Postgres blob storage** (`STORAGE_BACKEND=postgres`, zero extra accounts) OR upgrade anytime to **Cloudflare R2 / Supabase Storage** (`STORAGE_BACKEND=s3`) with 4 env vars!
- **Zero Cold Starts:** Free 10-minute keepalive ping to `/health/live` (Cron-job.org / UptimeRobot).

> **Speed Rule #1:** Choose the **SAME region** for Neon and Render (recommended: **Singapore** for fastest response from Bangladesh / South Asia, or **US East**).

---

## Step 1 — Create Free Neon PostgreSQL Database (~2 min)

1. Sign up at [neon.tech](https://neon.tech) and create a new project (`universe-rag`) in **Singapore (`ap-southeast-1`)**.
2. Copy **two** connection strings from the Neon dashboard:
   - **Direct connection URL** (no `-pooler` in hostname) — used **once** to run migrations.
   - **Pooled connection URL** (has `-pooler` in hostname) — used by Render in `DATABASE_URL`.
3. From your local machine, run migrations + seed taxonomy + seed demo profiles against Neon's **Direct URL**:

```powershell
$env:DATABASE_URL="postgresql://USER:PASS@ep-xxxx.ap-southeast-1.aws.neon.tech/neondb?sslmode=require"
python apps/api/scripts/db.py migrate
python apps/api/scripts/db.py seed
python apps/api/scripts/seed.py
```

*(Note: `db.py` automatically cleans Neon's `channel_binding=require` parameter if present.)*

---

## Step 2 — Get a Free Google AI Studio Key (~1 min, no credit card)

Why? Render Free only gives **512 MB RAM**, whereas local embedding models use ~1.8 GB RAM and take ~3–5 seconds per question on CPU. Google's free `gemini-embedding-001` API converts Bengali/English text into search vectors in **~150 ms** using **0 MB** of Render RAM!

1. Visit [aistudio.google.com/apikey](https://aistudio.google.com/apikey).
2. Click **Create API key** (free tier, no billing card required).
3. Copy the key — you'll paste it into Render as `GEMINI_API_KEY`.

*(Alternative: You can also use Jina AI `EMBEDDING_BACKEND=openai_compat` with `EMBEDDING_API_BASE_URL=https://api.jina.ai/v1`, `EMBEDDING_API_MODEL=jina-embeddings-v3`, and `EMBEDDING_API_KEY=...`.)*

---

## Step 3 — Deploy Backend on Render Free (~3 min)

1. Push your repository to GitHub (make sure `.env` and `uploads/` are gitignored).
2. In [render.com](https://render.com), click **New + → Blueprint** and select your repo. Render automatically reads `render.yaml`!
   - *(Or create a **Web Service** manually with Build: `pip install --no-cache-dir -r apps/api/requirements-prod.txt`, Start: `cd apps/api && uvicorn app.main:app --host 0.0.0.0 --port $PORT --workers 1`, Health Check Path: `/health/live`, Region: **Singapore**.)*
3. Fill in the 4 secret environment variables in Render:
   - `DATABASE_URL` → your **Neon Pooled URL** (with `-pooler`)
   - `TOKENHARBOR_API_KEY` → your TokenHarbor API key
   - `GEMINI_API_KEY` → your free Google AI Studio key from Step 2
   - `CORS_ORIGINS` → your Vercel URL (set a placeholder first, then update right after Step 4, e.g. `https://universe-rag.vercel.app`)
4. Deploy and test `https://<your-render-service>.onrender.com/health` — verify `"status": "ok"`, `"database": "up"`, `"embedding_backend": "gemini"`.

---

## Step 4 — Deploy Frontend on Vercel Free (~2 min)

1. Go to [vercel.com/new](https://vercel.com/new) and import your GitHub repo.
2. Set **Root Directory** to `apps/web`.
3. Add **one** Environment Variable:
   - `NEXT_PUBLIC_API_URL` = `https://<your-render-service>.onrender.com` *(no trailing slash!)*
4. Click **Deploy**.
5. Copy your live Vercel domain (`https://your-app.vercel.app`), go back to Render → Environment → set `CORS_ORIGINS=https://your-app.vercel.app`, and let Render redeploy (~20s).

> Because the browser calls Render directly via `NEXT_PUBLIC_API_URL` using Bearer + fetch-SSE + scoped 15-minute file tokens, **15–25 MB uploads never hit Vercel's 4.5 MB limit**, **live Notification Bell & DM SSE never time out**, and **Safari / Chrome Incognito work without third-party cookie issues**.

---

## Step 5 — Eliminate Render Cold Starts (0-Second Wakeup, \$0)

Render Free spins down after 15 minutes without traffic, causing a 40s delay for the next visitor. Render gives **750 free hours/month** (more than an entire 31-day month = 744 hours!).

1. Create a free account at [cron-job.org](https://cron-job.org) (or [uptimerobot.com](https://uptimerobot.com)).
2. Create a job that sends `GET` every **10 minutes** to:
   ```
   https://<your-render-service>.onrender.com/health/live
   ```
3. Because `/health/live` does **not** touch PostgreSQL, Render stays warm **24/7 (0s cold start)** while Neon still auto-suspends cleanly to stay well within its free compute tier!

---

## Optional: Upgrade File Storage to Cloudflare R2 / Supabase Storage (10 GB / 1 GB Free)

By default, `render.yaml` uses `STORAGE_BACKEND=postgres` (stored inside Neon — zero extra accounts needed, up to Neon's 512 MB free limit).

Whenever you want **10 GB free** (Cloudflare R2) or **1 GB free without a credit card** (Supabase Storage S3) plus instant edge CDN downloads, just change these env vars in Render:

```env
STORAGE_BACKEND=s3
S3_ENDPOINT_URL=https://<account-id>.r2.cloudflarestorage.com
S3_BUCKET=universe-files
S3_ACCESS_KEY_ID=<your-key>
S3_SECRET_ACCESS_KEY=<your-secret>
S3_REGION=auto
```
