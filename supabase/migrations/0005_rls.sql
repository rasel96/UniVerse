-- 0005 — Row Level Security
-- UniVerse RAG · MVP v1
--
-- The Next.js client never talks to Postgres: every query goes through FastAPI
-- using the database owner role. RLS is enabled with no policies, which denies
-- `anon` / `authenticated` by default. This is defence-in-depth in case a
-- connection string ever leaks into a client bundle.

ALTER TABLE profiles          ENABLE ROW LEVEL SECURITY;
ALTER TABLE documents         ENABLE ROW LEVEL SECURITY;
ALTER TABLE document_chunks   ENABLE ROW LEVEL SECURITY;
ALTER TABLE ingest_jobs       ENABLE ROW LEVEL SECURITY;
ALTER TABLE chat_sessions     ENABLE ROW LEVEL SECURITY;
ALTER TABLE chat_messages     ENABLE ROW LEVEL SECURITY;
ALTER TABLE message_citations ENABLE ROW LEVEL SECURITY;
ALTER TABLE knowledge_gaps    ENABLE ROW LEVEL SECURITY;
ALTER TABLE query_cache       ENABLE ROW LEVEL SECURITY;
ALTER TABLE categories        ENABLE ROW LEVEL SECURITY;
ALTER TABLE departments       ENABLE ROW LEVEL SECURITY;

-- On Supabase, allow a signed-in user to read their own profile row.
-- Guarded because the local Docker database has no `auth` schema.
DO $$
BEGIN
    IF EXISTS (SELECT 1 FROM pg_namespace WHERE nspname = 'auth') THEN
        DROP POLICY IF EXISTS "profiles_self_read" ON profiles;
        EXECUTE $policy$
            CREATE POLICY "profiles_self_read" ON profiles
                FOR SELECT TO authenticated
                USING (auth.uid() = id)
        $policy$;
    END IF;
END $$;

-- Public reference data (taxonomy) is readable by any signed-in user.
DO $$
BEGIN
    IF EXISTS (SELECT 1 FROM pg_namespace WHERE nspname = 'auth') THEN
        DROP POLICY IF EXISTS "categories_read" ON categories;
        EXECUTE $policy$
            CREATE POLICY "categories_read" ON categories
                FOR SELECT TO authenticated USING (is_active)
        $policy$;
        DROP POLICY IF EXISTS "departments_read" ON departments;
        EXECUTE $policy$
            CREATE POLICY "departments_read" ON departments
                FOR SELECT TO authenticated USING (TRUE)
        $policy$;
    END IF;
END $$;
