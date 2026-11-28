"""
Database utility — no psql or Supabase CLI required.

Usage (from the repo root):

    python apps/api/scripts/db.py reset     # drop everything, migrate, seed taxonomy
    python apps/api/scripts/db.py migrate   # apply pending migration files
    python apps/api/scripts/db.py seed      # seed taxonomy only (idempotent)
    python apps/api/scripts/db.py status    # table row counts

Reads DATABASE_URL from <repo>/.env (see .env.example).
"""

from __future__ import annotations

import asyncio
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[3]
API_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(API_ROOT))

import asyncpg  # noqa: E402

from app.config import settings  # noqa: E402
from app.db import clean_database_url  # noqa: E402

MIGRATIONS_DIR = REPO_ROOT / "supabase" / "migrations"
SEED_FILE = REPO_ROOT / "supabase" / "seed.sql"

TABLES = [
    "departments",
    "profiles",
    "categories",
    "documents",
    "document_chunks",
    "ingest_jobs",
    "chat_sessions",
    "chat_messages",
    "message_citations",
    "knowledge_gaps",
    "knowledge_gap_watchers",
    "query_cache",
    "notifications",
    "profile_follows",
    "dm_conversations",
    "dm_messages",
    "stored_files",
    "app_meta",
]


async def _connect() -> asyncpg.Connection:
    # Always prefer DATABASE_URL_UNPOOLED (direct Neon endpoint) for schema
    # migrations & session-level pg_advisory_lock(), falling back to DATABASE_URL.
    direct_dsn = clean_database_url(settings.effective_direct_database_url)
    return await asyncpg.connect(direct_dsn, statement_cache_size=0)


async def run_sql_file(conn: asyncpg.Connection, path: Path) -> None:
    sql = path.read_text(encoding="utf-8")
    await conn.execute(sql)


_MIGRATE_ADVISORY_LOCK_ID = 72839104


async def migrate(conn: asyncpg.Connection) -> None:
    files = sorted(MIGRATIONS_DIR.glob("*.sql"))
    if not files:
        print("no migration files found")
        return

    await conn.execute("SELECT pg_advisory_lock($1)", _MIGRATE_ADVISORY_LOCK_ID)
    try:
        await conn.execute(
            """
            CREATE TABLE IF NOT EXISTS schema_migrations (
                filename   TEXT PRIMARY KEY,
                applied_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
            )
            """
        )
        applied = {
            r["filename"] for r in await conn.fetch("SELECT filename FROM schema_migrations")
        }

        applied_count = 0
        for path in files:
            if path.name in applied:
                print(f"  = {path.name}")
                continue
            print(f"  -> {path.name}")
            async with conn.transaction():
                await run_sql_file(conn, path)
                await conn.execute(
                    "INSERT INTO schema_migrations (filename) VALUES ($1)", path.name
                )
            applied_count += 1

        print(f"  {applied_count} applied, {len(files) - applied_count} already up to date")
    finally:
        await conn.execute("SELECT pg_advisory_unlock($1)", _MIGRATE_ADVISORY_LOCK_ID)


async def seed_taxonomy(conn: asyncpg.Connection) -> None:
    print(f"  -> {SEED_FILE.name}")
    await run_sql_file(conn, SEED_FILE)


async def cmd_reset(conn: asyncpg.Connection, *, force: bool = False) -> None:
    if not settings.is_local:
        raise SystemExit(
            f"REFUSED: db.py reset is disabled when APP_ENV={settings.app_env!r}. "
            "Never drop schemas outside local/dev/test."
        )
    if not force:
        raise SystemExit(
            "REFUSED: db.py reset destroys ALL data. Pass --force to confirm: "
            "python apps/api/scripts/db.py reset --force"
        )
    print("dropping schema public ...")
    await conn.execute("DROP SCHEMA IF EXISTS public CASCADE")
    await conn.execute("CREATE SCHEMA public")
    await conn.execute("GRANT ALL ON SCHEMA public TO public")
    print("applying migrations ...")
    await migrate(conn)
    print("seeding taxonomy ...")
    await seed_taxonomy(conn)
    print("done")


async def cmd_migrate(conn: asyncpg.Connection) -> None:
    print("applying migrations ...")
    await migrate(conn)
    print("done")


async def cmd_seed(conn: asyncpg.Connection) -> None:
    print("seeding taxonomy ...")
    await seed_taxonomy(conn)
    print("done")


async def cmd_status(conn: asyncpg.Connection) -> None:
    print(f"{'table':<20} {'rows':>8}")
    print("-" * 30)
    for table in TABLES:
        try:
            count = await conn.fetchval(f"SELECT COUNT(*) FROM {table}")
            print(f"{table:<20} {count:>8}")
        except asyncpg.UndefinedTableError:
            print(f"{table:<20} {'missing':>8}")


async def main() -> None:
    args = sys.argv[1:]
    force = "--force" in args
    positional = [a for a in args if not a.startswith("--")]
    command = positional[0] if positional else "status"
    handlers = {
        "reset": lambda c: cmd_reset(c, force=force),
        "migrate": cmd_migrate,
        "seed": cmd_seed,
        "status": cmd_status,
    }
    if command not in handlers:
        print(__doc__)
        sys.exit(1)

    conn = await _connect()
    try:
        await handlers[command](conn)
    finally:
        await conn.close()


if __name__ == "__main__":
    asyncio.run(main())
