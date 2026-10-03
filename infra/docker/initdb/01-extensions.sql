-- Runs once, on first initialisation of the postgres volume.
--
-- The application itself does NOT require pgvector to start: the Vector column type degrades to a
-- JSON-encoded TEXT column and similarity search falls back to an exact scan in Python. That keeps
-- the dev-lite profile working on SQLite. But for production, pgvector is what makes retrieval
-- scale, so it is created here rather than left as an undocumented manual step.

CREATE EXTENSION IF NOT EXISTS vector;

-- Trigram index support for fuzzy contact/company search (e.g. "Meier" vs "Mayer").
CREATE EXTENSION IF NOT EXISTS pg_trgm;

-- gen_random_uuid() without requiring the application to supply an id for every row.
CREATE EXTENSION IF NOT EXISTS pgcrypto;

-- Verify what actually got created. If `vector` is missing, retrieval will degrade to a brute-force
-- scan and `GET /api/v1/system/health` will say so instead of silently being slow.
DO $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_extension WHERE extname = 'vector') THEN
        RAISE EXCEPTION 'pgvector extension failed to install — retrieval would degrade silently';
    END IF;
END
$$;
