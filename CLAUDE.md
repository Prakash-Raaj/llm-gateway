# LLM Gateway

An OpenAI-compatible gateway in front of several LLM providers (Groq, Gemini, Ollama, plus a mock for tests). Built phase by phase as a learning and portfolio project. **What's done so far, with dates and measured results: see [PROGRESS.md](PROGRESS.md).**

## Stack
FastAPI (async), asyncpg + Postgres 17 with pgvector, Redis, httpx, Pydantic v2, Python 3.12. Runs via Docker Compose (`api`, `postgres`, `redis`); Ollama runs natively on the Mac (`host.docker.internal:11434`).

## Code map
- `app/main.py`: lifespan (DB pool, Redis, config, providers, limiter, breaker), `POST /v1/chat/completions`, `/health`, rate-limit header middleware, `to_http_error`.
- `app/config.py`: Pydantic models for `config/models.yaml` (providers, models with `fallbacks`, `retry`, `circuit_breaker`); `GatewayConfig.chain()`.
- `app/providers/`: `Provider` ABC and error types (`base.py`), Ollama, OpenAI-compatible, mock, registry.
- `app/resilience.py`: `with_timeout`, `with_retries` (exponential backoff + full jitter), `call_with_fallbacks` (uses the breaker).
- `app/breaker.py`: circuit breaker per provider, state in Redis (Lua script).
- `app/ratelimit.py`: token bucket in Redis (Lua): RPM dependency, TPM reserve and reconcile, `X-RateLimit-*` headers.
- `app/tokens.py`: token estimate (~4 chars/token + `max_tokens`).
- `app/auth.py`, `app/admin.py`: hashed API keys, Bearer auth, admin key endpoints (`rpm_limit`, `tpm_limit`).
- `app/usage.py`, `app/db.py`: async usage logging to `usage_logs`; schema with `ALTER ... IF NOT EXISTS` migrations.
- `app/stats.py`: admin-only read endpoints for the dashboard (`/admin/me`, `/admin/stats/usage|cost|latency|cache|errors`); `provider_errors` holds one row per failed provider attempt.
- `dashboard/`: React + Vite admin dashboard (`npm run dev`, `npm test`, `npm run build`); Vite proxies `/admin` to the gateway. Pages in the URL hash (`page.ts`): Stats (`Dashboard.tsx`, Recharts via `Charts.tsx`, data shaped in `chartData.ts`) and API keys (`Keys.tsx`, form logic in `keyForm.ts`). Logic lives in pure, Vitest-tested modules; charts are checked by eye.
- `app/streaming.py`: provider chunks → OpenAI SSE; `on_finish` (async) logs usage and reconciles TPM.
- `tests/`: unit tests; `tests/integration/`: real Postgres + Redis via testcontainers, app called through `httpx.ASGITransport`, mock-only config in `models.test.yaml`, chaos test.
- `scripts/`: manual demos against the running gateway (burst test, flaky demo, OpenAI SDK); `seed_traffic.py --spread N` fills the dashboard with mock traffic over N minutes.

## Commands
```bash
source .venv/bin/activate
ruff check .                                   # lint (CI fails on any error; line length 120)
pytest                                         # all tests; Docker Desktop must be running
pytest --ignore=tests/integration              # unit tests only, no Docker
docker compose up -d                           # run the gateway on localhost:8000 (/docs for Swagger)
docker compose restart api                     # after editing config/models.yaml (.py files hot-reload)
docker compose up -d --force-recreate api      # after editing .env
```

## Conventions
- Keep code comments brief: one line per function or section; explanations go in chat, not in code.
- Every feature gets tests; timing assertions use ranges, randomness uses a seeded mock.
- Redis state that must be correct under concurrency uses an atomic Lua script.
- Rate limiter and breaker fail open if Redis is down.
- Never commit `.env` or real keys; the repo is public.
- After finishing a step, add a dated entry (and any measured numbers) to `PROGRESS.md`.
