import asyncpg
from pgvector.asyncpg import register_vector

# Tables the app needs; IF NOT EXISTS makes this safe to run on every startup
SCHEMA = """
CREATE EXTENSION IF NOT EXISTS vector;
CREATE TABLE IF NOT EXISTS api_keys (
    id          BIGSERIAL PRIMARY KEY,
    name        TEXT NOT NULL,               -- label, e.g. "my-laptop"
    key_prefix  TEXT NOT NULL,               -- first chars of the key, to recognize it in lists
    key_hash    TEXT NOT NULL UNIQUE,        -- SHA-256 of the full key (never the key itself)
    created_at  TIMESTAMPTZ NOT NULL DEFAULT now(),
    revoked_at  TIMESTAMPTZ                  -- NULL = active; set = revoked
);

ALTER TABLE api_keys ADD COLUMN IF NOT EXISTS rpm_limit INT NOT NULL DEFAULT 60;
ALTER TABLE api_keys ADD COLUMN IF NOT EXISTS tpm_limit INT NOT NULL DEFAULT 100000;

-- Added in Phase 4: per-key semantic cache threshold; NULL = use the config default
ALTER TABLE api_keys ADD COLUMN IF NOT EXISTS semantic_threshold DOUBLE PRECISION;

CREATE TABLE IF NOT EXISTS usage_logs (
    id                BIGSERIAL PRIMARY KEY,
    created_at        TIMESTAMPTZ NOT NULL DEFAULT now(),
    api_key_id        BIGINT REFERENCES api_keys(id),  -- who called
    model             TEXT NOT NULL,                   -- name the client asked for
    provider          TEXT,                            -- NULL if the model was unknown
    provider_model    TEXT,                            -- provider's real model ID
    stream            BOOLEAN NOT NULL,
    status_code       INT NOT NULL,
    prompt_tokens     INT NOT NULL DEFAULT 0,
    completion_tokens INT NOT NULL DEFAULT 0,
    latency_ms        INT NOT NULL,
    cost_usd          NUMERIC(12, 8) NOT NULL DEFAULT 0,
    error             TEXT
);

-- Added in Phase 3: true when a fallback (not the requested model) served the request
ALTER TABLE usage_logs ADD COLUMN IF NOT EXISTS fallback BOOLEAN NOT NULL DEFAULT false;

-- Added in Phase 4: true when the answer came from the response cache (no provider call)
ALTER TABLE usage_logs ADD COLUMN IF NOT EXISTS cache_hit BOOLEAN NOT NULL DEFAULT false;

-- Added in Phase 5: HIT, SEMANTIC_HIT, MISS or BYPASS; NULL if the request ended before the cache check
ALTER TABLE usage_logs ADD COLUMN IF NOT EXISTS cache_status TEXT;

-- Added in Phase 5: one row per failed provider attempt (retries and fallbacks included), so failures a
-- fallback rescued are still visible; usage_logs only has the request's final outcome
CREATE TABLE IF NOT EXISTS provider_errors (
    id              BIGSERIAL PRIMARY KEY,
    created_at      TIMESTAMPTZ NOT NULL DEFAULT now(),
    api_key_id      BIGINT REFERENCES api_keys(id),
    model           TEXT NOT NULL,          -- name the client asked for
    provider        TEXT NOT NULL,          -- provider that failed (or was skipped)
    provider_model  TEXT NOT NULL,
    error_type      TEXT NOT NULL,          -- e.g. RateLimitError, ProviderTimeoutError, CircuitOpenError
    error           TEXT
);
CREATE INDEX IF NOT EXISTS provider_errors_time ON provider_errors (created_at);

-- Fast lookups like "usage for key X this month"
CREATE INDEX IF NOT EXISTS usage_logs_key_time ON usage_logs (api_key_id, created_at);

"""


# Semantic cache: one row per answered prompt; {dims} must match the embedding model
SEMANTIC_SCHEMA = """
CREATE TABLE IF NOT EXISTS semantic_cache (
    id          BIGSERIAL PRIMARY KEY,
    model       TEXT NOT NULL,              -- chat model the client asked for
    prompt      TEXT NOT NULL,              -- the text that was embedded (for debugging and demos)
    embedding   vector({dims}) NOT NULL,    -- the prompt as a vector
    response    JSONB NOT NULL,             -- the chat response to replay
    created_at  TIMESTAMPTZ NOT NULL DEFAULT now()
);

-- Added for the semantic cache: hash of everything except the question (see cache.semantic_parts)
ALTER TABLE semantic_cache ADD COLUMN IF NOT EXISTS context TEXT NOT NULL DEFAULT '';

-- HNSW graph index: fast approximate nearest-neighbour search by cosine distance (<=>)
CREATE INDEX IF NOT EXISTS semantic_cache_embedding_hnsw
    ON semantic_cache USING hnsw (embedding vector_cosine_ops);
"""


# Create tables if they don't exist yet; fail if the vector column has a different size than configured
async def init_db(conn, dims: int | None = None) -> None:
    await conn.execute(SCHEMA)
    if dims is None:
        return
    await conn.execute(SEMANTIC_SCHEMA.format(dims=dims))
    existing = await conn.fetchval(
        "SELECT atttypmod FROM pg_attribute WHERE attrelid = 'semantic_cache'::regclass AND attname = 'embedding'"
    )
    if existing != dims:
        raise RuntimeError(f"semantic_cache.embedding is vector({existing}) but config says {dims} dimensions")


# Set up the schema on one connection, then open the pool; each connection learns Python list <-> vector
async def create_db_pool(dsn: str, dims: int | None = None) -> asyncpg.Pool:
    conn = await asyncpg.connect(dsn)
    try:
        await init_db(conn, dims)
    finally:
        await conn.close()
    settings = {"hnsw.iterative_scan": "strict_order", "timezone": "UTC"}
    return await asyncpg.create_pool(dsn, init=register_vector, server_settings=settings)
