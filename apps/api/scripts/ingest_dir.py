"""
Ingest the demo corpus directly (no HTTP, no auth dance).

    python apps/api/scripts/make_corpus.py
    python apps/api/scripts/ingest_dir.py                 # skip duplicates
    python apps/api/scripts/ingest_dir.py --force         # re-ingest everything
    python apps/api/scripts/ingest_dir.py --only cse301-outline
    python apps/api/scripts/ingest_dir.py --reset         # delete all documents first

Reads ``<dir>/manifest.json`` produced by ``make_corpus.py``. Files without a
manifest entry are still ingested using folder/filename defaults, so real
registrar PDFs can simply be dropped into a category folder.

Run it while the API is stopped, or with ``WORKER_ENABLED=false``, so two
processes do not race on the queue. This script processes jobs inline.
"""

from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
import sys
from datetime import date
from pathlib import Path
from typing import Any
from uuid import uuid4

REPO_ROOT = Path(__file__).resolve().parents[3]
API_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(API_ROOT))

import asyncpg  # noqa: E402

from app.config import settings  # noqa: E402
from app.db import close_pool, get_pool, init_pool  # noqa: E402
from app.ingestion.detect import sniff_file_type  # noqa: E402
from app.ingestion.pipeline import process_document  # noqa: E402
from app.storage import storage  # noqa: E402

DEFAULT_DIR = REPO_ROOT / "demo_corpus"


def sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _date(value: str | None) -> date | None:
    """asyncpg wants date objects, not ISO strings, for DATE columns."""
    if not value:
        return None
    try:
        return date.fromisoformat(value)
    except ValueError:
        return None


async def delete_all_documents(pool: asyncpg.Pool) -> None:
    rows = await pool.fetch("SELECT id, file_url FROM documents")
    for row in rows:
        try:
            storage.delete(row["file_url"])
        except Exception:  # noqa: BLE001 - already gone
            pass
    await pool.execute("DELETE FROM documents")
    print(f"  deleted {len(rows)} documents and their chunks")


async def ingest_file(
    pool: asyncpg.Pool,
    path: Path,
    entry: dict[str, Any],
    *,
    admin_id: Any,
    categories: dict[str, Any],
    departments: dict[str, Any],
) -> str:
    data = path.read_bytes()
    digest = sha256(data)

    sniffed = sniff_file_type(path.name, data)
    if not sniffed.ok:
        return f"SKIP  {path.name}: {sniffed.reason}"

    category_slug = entry.get("category") or path.parent.name
    category_id = categories.get(category_slug)
    if category_id is None:
        return f"SKIP  {path.name}: unknown category {category_slug!r}"

    department_id = departments.get(entry.get("department") or "")

    existing = await pool.fetchrow(
        "SELECT id, file_url, title_en FROM documents WHERE content_hash = $1", digest
    )
    if existing is not None:
        return f"EXISTS {existing['title_en'][:44]:<44} ({existing['id']})"

    doc_id = uuid4()
    storage_key = f"{doc_id}/original{sniffed.extension}"
    storage.save(storage_key, data)

    async with pool.acquire() as conn:
        async with conn.transaction():
            await conn.execute(
                """
                INSERT INTO documents (
                    id, title_en, title_bn, category_id, department_id, uploaded_by,
                    uploader_role, file_type, file_url, file_size_bytes, content_hash,
                    target_batch, target_semester, course_code, status,
                    effective_from, expires_at
                ) VALUES (
                    $1, $2, $3, $4, $5, $6,
                    'ADMIN'::user_role, $7::file_format, $8, $9, $10,
                    $11, $12, $13, 'PROCESSING',
                    COALESCE($14, CURRENT_DATE), $15
                )
                """,
                doc_id,
                entry.get("title_en") or path.stem.replace("-", " ").title(),
                entry.get("title_bn"),
                category_id,
                department_id,
                admin_id,
                sniffed.file_type,
                storage_key,
                len(data),
                digest,
                entry.get("batch") or "ALL",
                entry.get("semester"),
                entry.get("course_code"),
                _date(entry.get("effective_from")),
                _date(entry.get("expires_at")),
            )
            job_id = await conn.fetchval(
                "INSERT INTO ingest_jobs (document_id, status, started_at, heartbeat_at) "
                "VALUES ($1, 'RUNNING', NOW(), NOW()) RETURNING id",
                doc_id,
            )

    result = await process_document(doc_id, job_id=job_id, pool=pool)
    if "error" in result:
        return f"FAIL  {entry.get('title_en', path.name)[:44]:<44} {result['error'][:90]}"
    return (
        f"OK    {entry.get('title_en', path.name)[:44]:<44} "
        f"{result['pages']}p -> {result['chunks']} chunks "
        f"in {result['seconds']}s"
    )


async def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--dir", default=str(DEFAULT_DIR))
    parser.add_argument("--only", default=None, help="substring of filename or slug")
    parser.add_argument("--reset", action="store_true", help="delete all documents first")
    parser.add_argument("--force", action="store_true", help="re-ingest duplicates")
    args = parser.parse_args()

    root = Path(args.dir)
    if not root.exists():
        print(f"corpus directory not found: {root}\nrun make_corpus.py first")
        return 1

    manifest_path = root / "manifest.json"
    entries: list[dict[str, Any]] = []
    if manifest_path.exists():
        entries = json.loads(manifest_path.read_text(encoding="utf-8"))
    by_file = {e["file"]: e for e in entries}

    supported_exts = {
        ".pdf", ".docx", ".pptx", ".xlsx", ".csv", ".txt", ".md", ".html", ".htm",
        ".jpg", ".jpeg", ".png", ".webp", ".tif", ".tiff", ".bmp", ".heic", ".heif",
    }
    paths = sorted(
        p for p in root.rglob("*") if p.suffix.lower() in supported_exts
    )
    if args.only:
        needle = args.only.lower()
        paths = [p for p in paths if needle in p.name.lower() or needle in str(p).lower()]
    if not paths:
        print("no documents matched")
        return 1

    await init_pool()
    pool = get_pool()
    try:
        admin = await pool.fetchrow(
            "SELECT id FROM profiles WHERE role = 'ADMIN' AND status = 'ACTIVE' ORDER BY created_at LIMIT 1"
        )
        if admin is None:
            print("no active admin found — run scripts/seed.py first")
            return 1

        if args.reset:
            print("resetting documents ...")
            await delete_all_documents(pool)

        categories = {
            r["slug"]: r["id"] for r in await pool.fetch("SELECT slug, id FROM categories")
        }
        departments = {
            r["code"]: r["id"] for r in await pool.fetch("SELECT code, id FROM departments")
        }

        if args.force:
            # Only remove the hashes we are about to re-ingest.
            for path in paths:
                digest = sha256(path.read_bytes())
                old = await pool.fetchrow(
                    "SELECT id, file_url, title_en FROM documents WHERE content_hash = $1",
                    digest,
                )
                if old is not None:
                    try:
                        storage.delete(old["file_url"])
                    except Exception:  # noqa: BLE001
                        pass
                    await pool.execute("DELETE FROM documents WHERE id = $1", old["id"])
                    print(f"  removed previous copy of {old['title_en']}")

        print(f"\ningesting {len(paths)} documents from {root}\n")
        for path in paths:
            relative = str(path.relative_to(root)).replace("\\", "/")
            entry = by_file.get(relative)
            if entry is None:
                entry = {
                    "title_en": path.stem.replace("-", " ").replace("_", " ").title(),
                    "category": path.parent.name,
                }
            line = await ingest_file(
                pool,
                path,
                entry,
                admin_id=admin["id"],
                categories=categories,
                departments=departments,
            )
            print("  " + line)

        print("\nsummary")
        print(f"  documents : {await pool.fetchval('SELECT COUNT(*) FROM documents')}")
        active = await pool.fetchval(
            "SELECT COUNT(*) FROM documents WHERE status = 'ACTIVE'"
        )
        print(f"  active    : {active}")
        print(f"  chunks    : {await pool.fetchval('SELECT COUNT(*) FROM document_chunks')}")
        print(f"  jobs      : {await pool.fetchval('SELECT COUNT(*) FROM ingest_jobs')}")
        print(f"  embeddings: {settings.embedding_backend}")
        return 0
    finally:
        await close_pool()


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
