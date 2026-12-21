# Progress Log

A running log of what I've built in this LLM gateway, the decisions behind it, and the results I measured. Newest phase at the bottom; I add to it as I go.

## Highlights (results I measured)

- **Chaos test:** with the primary provider hanging for 2 s under 10 concurrent clients, the gateway kept **100% success** (351/351 requests during the outage). Thanks to the circuit breaker, p50 latency during the outage stayed at **35 ms** (vs 654 ms without it), and the dead provider received **63% fewer calls** (37 vs 100).
- **Retries:** against a mock provider failing 30% of calls, success went from **64/100 without retries to 96/100** with 3 attempts (exponential backoff + full jitter). Math: a request only fails if all 3 attempts fail, 0.3³ = 2.7%.
- **Fallbacks:** with Groq's API key disabled, requests for `groq-gpt-oss` were **transparently served by Gemini** (200 OK, `X-Gateway-Provider: gemini`, logged with `fallback = true` and Gemini's prices).
- **Rate limiting:** a burst of 20 simultaneous requests on a 5 RPM key gave **exactly 5 × 200 and 15 × 429** with `Retry-After: 12s`, proving the Lua token bucket is race-free.
- **Timeouts:** a provider that hangs for 2 s is cut off and answered with **504 in under 1 s** (0.2 s timeout × 3 attempts).
- **Quality:** 244 Python tests (unit + integration with real Postgres and Redis via testcontainers) plus 8 dashboard tests (Vitest), ruff linting, and GitHub Actions CI on every push (backend and dashboard jobs).
- **Semantic cache:** paraphrased prompts ("Which city is France's capital?" after "What is the capital of France?") are answered from pgvector at 0.972 similarity in **20–50 ms instead of ~0.5–1.3 s** from llama3.2, with exact repeats served from Redis in ~4 ms.
- **Hidden failures made visible:** in a 200-request seeded run, clients saw **0 errors** on the 22 requests that a fallback rescued, while the new per-attempt log recorded **21 failed attempts and 24 circuit-open skips** on the provider behind them. A request-level log alone would have shown a perfectly healthy provider.
- **Semantic cache threshold:** chosen from a 100-pair labelled eval with 40 hard negatives instead of guessed. **0.92** caps wrong cached answers at **≤5%** (precision 89%); the original 0.90 guess turned out to be strictly worse than 0.88. Per-key overrides go up to 74% hit rate for tolerant workloads.
---

## Phase 1: Foundation

### 2026-11-11: Project setup
- Docker Compose with **FastAPI**, **Postgres + pgvector**, and **Redis**; `GET /health` checks both.
- `.env` for secrets (gitignored), `.env.example` committed.

### 2026-11-12: Architecture and provider interface
- Architecture diagram in the README: client → gateway → auth → rate limit → cache → router → providers, with Postgres for logs and Redis for state.
- `Provider` abstract base class (`chat`, `stream`, `embed`), so every LLM provider plugs in the same way.

### 2026-11-16: OpenAI-compatible endpoint
- `POST /v1/chat/completions` in OpenAI's request/response format (Pydantic schemas).
- Ollama adapter (local models). The official OpenAI Python SDK works against the gateway's `base_url`.

---

## Phase 2: Providers and core API

### 2026-11-17: More providers and routing
- Groq and Gemini through one `OpenAICompatibleProvider` adapter.
- `config/models.yaml` maps the model name a client sends to a provider and that provider's real model ID.

### 2026-11-18: Streaming
- `stream=true` via Server-Sent Events for all providers, normalized to OpenAI's `delta` chunk format, ending with `[DONE]`.

### 2026-11-23: Auth and usage logging
- Gateway API keys stored **hashed** (SHA-256) in Postgres; `Authorization: Bearer` auth; admin endpoints to create, list and revoke keys. Missing or invalid key → 401.
- Every request logged to `usage_logs`: key, model, provider, tokens, latency, status, cost (price table in config). Written **asynchronously** through a queue, so logging adds no latency. Streamed requests are logged too.

### 2026-11-24 to 11-25: Testing and CI
- Configurable **mock provider** (latency, error rate, error type) for tests without API keys.
- **pytest** unit tests and **integration tests** against a real Postgres (testcontainers), the app called in-process via `httpx.ASGITransport`.
- **ruff** linting and **GitHub Actions** CI on every push; green CI badge in the README.

---

## Phase 3: Reliability

### 2026-11-27: Requests-per-minute rate limiting
- **Token bucket per API key in Redis**, implemented as an **atomic Lua script** (no race conditions between concurrent requests or gateway instances).
- Per-key `rpm_limit` in Postgres, settable by the admin. Over the limit → 429 with `Retry-After`.
- Fails open: if Redis is down, requests are served rather than blocked.
- Burst script (`scripts/burst_test.py`) proves the limit against the running gateway.

### 2026-11-27: Rate-limit headers
- `X-RateLimit-Limit/Remaining/Reset-Requests` on **every** response (added by middleware, so streaming responses get them too).

### 2026-11-28: Tokens-per-minute limit
- Per-key `tpm_limit`. Before calling a provider, the gateway **estimates** the request's tokens (~4 chars per token + `max_tokens`) and **reserves** them; after the response it **reconciles** with the real usage (refund or extra charge, which can go into debt).
- Requests that could never fit the limit get 400 (not 429), so clients don't retry forever.
- `X-RateLimit-*-Tokens` headers. Failed and streamed requests are reconciled too.

### 2026-11-30: Timeouts and retries
- **Per-provider timeouts** from config (Ollama 120 s, Groq/Gemini 30 s); a timeout returns **504**.
- **Retries** on 429, 5xx and timeouts with **exponential backoff + full jitter**; `max_attempts` in config. Bad requests (400) are never retried. Streams are retried only before the first chunk.

### 2026-12-01: Fallbacks
- **Fallback list per model** in `models.yaml` (e.g. `groq-gpt-oss` → `gemini-flash` → `llama3.2`), validated at startup.
- Bad provider keys (401/403) are **not retried but do fall back**; bad requests never fall back.
- `usage_logs` records the provider that **actually served** the request, priced at **its** rates, with a `fallback` flag; clients see `X-Gateway-Provider`.

### 2026-12-02: Circuit breaker and chaos test
- **Circuit breaker per provider** (closed → open → half-open) with state in Redis, as an atomic Lua script. Opens after 5 consecutive failed requests, skips the provider for 30 s, then lets **one** trial request through.
- **Chaos test** (`tests/integration/test_chaos.py`): 10 clients for 4 s, primary provider hangs from 1 s to 3 s; measured with and without the breaker. Result in the highlights above.

---

## Open items
- Remove the hard-coded gateway key from `scripts/test_openai_sdk.py` and read it from `.env` instead.
- ~~Consider logging retry attempts per request~~: done in Phase 5 as the `provider_errors` table (one row per failed attempt).
- Log time to first token for streams; `latency_ms` is currently the whole stream.
- Stats queries filter on `created_at` alone, which the `(api_key_id, created_at)` index can't serve; add a `created_at` (or BRIN) index when `usage_logs` gets large. Measure it in the load test.
- Dashboard auth keeps the admin key in `sessionStorage`; move to an httpOnly session cookie (+ CSRF) before deploying anywhere shared.
- nomic-embed-text was trained with `search_query:` / `search_document:` prefixes; the gateway sends raw text. Re-run the sweep with prefixes to see if they separate hard negatives better.
- Grow the eval set from real traffic (prompts from `usage_logs`), since the current set over-represents near-misses.


## Phase 4: Caching

### 2026-12-03: Redis response cache
- Identical **temperature-0** requests (or `X-Gateway-Cache: force`) are answered from Redis; key = SHA-256 of model + normalized messages + params.
- `X-Cache: HIT/MISS` header; hits are logged with `cache_hit = true` and cost $0. Fails open if Redis is down.

### 2026-12-06: Embeddings + pgvector
- `embed()` on the Ollama provider (`/api/embed`, batched) with **nomic-embed-text** (768 dimensions); the mock provider makes deterministic fake vectors (hashed words) so tests need no model.
- `embeddings:` section in `models.yaml`, checked at startup: unknown provider, a provider that can't embed, or more than 2000 dimensions (HNSW's limit) stops the gateway.
- `semantic_cache` table (`vector(768)`, model, prompt, response JSONB, created_at) with an **HNSW index** (`vector_cosine_ops`); startup fails if the column size differs from the config.
- `SemanticStore.insert()` / `nearest()`: k nearest prompts by cosine distance, filtered by model.
- Demo (`scripts/semantic_demo.py`, real Ollama): paraphrases score **0.97** similarity, a related but different question **0.72**, unrelated text **≤ 0.39**; embed + search takes **~15 ms**.

### 2026-12-09: Measured semantic cache threshold
- Labelled set of **100 prompt pairs** (`evals/semantic_pairs.jsonl`): 50 paraphrases, 40 hard negatives (same topic, different answer), 10 unrelated; validated by tests.
- Pure metrics (`evals/metrics.py`): hit rate, false-hit rate, precision, cost saved per threshold; `pick_threshold` = lowest threshold within a false-hit budget. Unit-tested with hand-checked data.
- `scripts/threshold_sweep.py` embeds the 152 distinct prompts through the gateway's embedding provider (~7 ms each, batched) and writes `evals/results.md`.
- **Decision: threshold 0.92** (≤5% false hits → 32% of paraphrases served, precision 89%), per-key override for tolerant workloads (0.86 → 74% hits at 10% false hits). The old guess 0.90 was strictly worse than 0.88.
- Finding: no threshold gets 0% false hits; "Celsius→Fahrenheit" vs "Fahrenheit→Celsius" scores 0.991. Embeddings miss direction and qualifiers.


### 2026-12-07: Semantic cache in the request path
- Lookup chain, cheapest first: **exact cache (Redis) → semantic cache (pgvector, cosine ≥ threshold) → provider**; `X-Cache: HIT / SEMANTIC_HIT / MISS` plus `X-Cache-Similarity`.
- Each request is split into a **context** (system prompt, history, temperature, max_tokens: hashed, must match exactly) and a **question** (last user message: embedded, matched by meaning), so an answer is never reused across different system prompts.
- Threshold 0.9 by default (from measured similarities), **overridable per API key** via the admin API; a semantic hit is also copied to Redis.
- Fails open: embedding errors or lookups slower than `semantic_timeout_s` (1 s) count as a miss. HNSW **iterative index scans** so model/context filters don't starve the search.
- Found on real hardware: Ollama unloads idle models after 5 min, and a cold load (5.6 s) made every lookup time out. Fixed with `keep_alive: -1` for embeddings and a warm-up at startup.
- Demo (`scripts/semantic_cache_demo.py`, llama3.2): paraphrases served from the semantic cache at similarity **0.972** in **20–50 ms vs 460–1290 ms** from the model; a related but different question correctly missed.

---

## Phase 5: Dashboard and observability (part 1: dashboard)

### 2026-12-15: Stats API, usage over time
- `app/stats.py`: read-only router under `/admin` (admin key required). `GET /admin/me` is the dashboard's login check.
- `GET /admin/stats/usage?hours=&bucket=minute|hour|day`: requests, tokens and cost per bucket. `generate_series` + `LEFT JOIN` zero-fills empty buckets; capped at 1000 buckets and 30 days. DB sessions pinned to UTC so buckets don't depend on the server's time zone.

### 2026-12-16: Cost, latency, cache and errors
- **Cost** (`/admin/stats/cost`): per API key (name from a join, revoked keys keep their history), per *served* model (fallback cost belongs to the provider that answered) and total, in one `GROUPING SETS` scan; `GROUPING()` tells "not grouped" apart from a real NULL (unknown models). Billed tokens exclude cache hits.
- **Latency** (`/admin/stats/latency`): p50/p95/p99/max with `percentile_disc` (real observed values, one sort for all three) over successful requests only; cache hits reported separately so they don't flatter provider latency. No data gives `null`, not 0 ms.
- **Cache** (`/admin/stats/cache`): new `cache_status` column (`HIT`, `SEMANTIC_HIT`, `MISS`, `BYPASS`). Hit rate = hits / lookups, so never-cacheable requests (default temperature, streams) no longer count as misses; `NULLIF` makes "no lookups" `null` instead of a division error.
- **Errors** (`/admin/stats/errors`): new `provider_errors` table with one row per failed provider attempt, fed by an `on_error` hook in `with_retries` / `call_with_fallbacks` and written through the existing background logger. It includes retries, fallback-rescued failures, mid-stream failures and `CircuitOpenError` skips (bad client input is excluded, matching the breaker). The endpoint reports both what clients saw and each provider's failure rate.

### 2026-12-16: Seed traffic + React dashboard
- `scripts/seed_traffic.py`: weighted mix of normal, cacheable, paraphrased, streaming, flaky, fallback, failing and unknown-model requests through mock models only, using a temporary high-limit key that is revoked afterwards. New `mock-fallback` model (always fails, rescued by `mock`) in `models.yaml`.
- `dashboard/` (React 19 + Vite + TypeScript): login with the admin key (checked against `/admin/me`, kept in `sessionStorage`, any 401 signs out), a time-range picker, five stat tiles and tables for all five endpoints. Vite proxies `/admin`, so no CORS. Light and dark themes; failure rates carry an icon + word, not color alone.
- Seeded run (200 requests, mock models): error rate **6.5%** as seen by clients, cache hit rate **82%** (50 exact hits / 61 lookups; semantic hits 0 because Ollama wasn't running, and the lookups failed open), provider p50 **304 ms / p95 682 ms** vs cache p50 **0 ms**; `mock-flaky` failed **45%** of attempts while clients saw just 1 error from it.
- Tests: 244 Python (194 at the start of the phase) + 8 Vitest tests for the API client and formatting; CI gained a `dashboard` job (npm ci, test, type-check + build).


### 2026-12-21: Charts and API key management
- **Time series in one query**: `/admin/stats/usage` buckets now also carry errors, cache lookups and hits, p50/p95 of successful provider calls (`percentile_disc ... FILTER`) and failed provider attempts. `usage_logs` and `provider_errors` are aggregated per bucket in separate CTEs and then joined, because joining the raw tables would multiply rows (join fan-out). Empty buckets have `null` latency, not 0 ms.
- **Charts (Recharts)**: requests and cost per bucket, provider p50/p95, cache hit rate and errors (seen by clients vs failed provider attempts), all through one `TimeChart` component. Hit rate is computed in the browser from counts (counts sum across buckets, rates don't). Gaps stay gaps, and a lone point gets a dot so it isn't invisible. One y axis per chart, series colors kept apart from status colors, and the tables stay as the exact-numbers view.
- **API keys page** (`#/keys`): list (active first, revoked behind a toggle), create with the full key shown once plus a copy button, edit limits (only changed fields are sent), and a two-step revoke. `api()` now does POST/PATCH/DELETE and shows FastAPI's `detail`, including field names from 422s.
- **PATCH fix**: `"semantic_threshold": null` now resets a key to the default, while omitting the field keeps it (`model_fields_set`); `COALESCE` couldn't tell the two apart.
- **Demo polish**: `seed_traffic.py --spread N` sends the traffic over N minutes with a rush hour (a seeded schedule, tested). React and the chart libraries are in their own chunks: app code 20 kB, no build-size warning. New README screenshots.
- Spread run (600 mock requests over 20 minutes, 4 to 73 requests per minute): client error rate **7.2%** (43, mostly `mock-fail` and unknown models), cache hit rate **96.6%** (200 exact hits / 207 lookups; semantic 0, Ollama not running), provider p50 **305 ms / p95 512 ms / p99 857 ms** vs cache p50 **0 ms**. `mock-flaky` failed **35%** of attempts, and `mock-fail` was skipped **42** times by its open circuit, which is why clients saw more errors than providers recorded.
- Tests: 254 Python (+6) and 32 Vitest (+24).
