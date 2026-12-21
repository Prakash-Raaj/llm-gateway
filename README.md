![CI](https://github.com/Prakash-Raaj/llm-gateway/actions/workflows/ci.yml/badge.svg)
# llm-gateway
An LLM Gateway that routes requests according to the task, and can be called using a single API endpoint.

## Architecture

```mermaid
flowchart TB
    Client(["Client<br/>app or SDK"])

    subgraph GW["Gateway (FastAPI)"]
        Auth["1. Auth<br/>checks API key"]
        RL["2. Rate limit<br/>per API key"]
        Cache["3. Cache check<br/>hit → return early"]
        Router["4. Router<br/>fallback + circuit breaker"]
        Adapters["5. Adapters<br/>one per provider"]
        Logger["6. Log usage (async)<br/>tokens · latency · cost"]
    end

    Redis[("Redis<br/>API key cache · rate limits<br/>response cache")]
    Postgres[("Postgres<br/>providers · models · routes<br/>API keys · usage logs")]

    subgraph P["LLM providers"]
        Groq
        Cerebras
        OpenRouter
        Gemini["Google Gemini"]
        Ollama["Ollama (local)"]
    end

    subgraph OBS["Observability"]
        Prom["Prometheus + Grafana<br/>health metrics"]
        Langfuse["Langfuse (optional)<br/>LLM traces"]
    end

    Client <-->|"request / response (SSE)"| Auth
    Auth --> RL --> Cache --> Router --> Adapters
    Adapters -->|HTTPS| P
    Adapters --> Logger

    Auth -.-> Redis
    RL -.-> Redis
    Cache -.-> Redis
    Router -.->|"config (cached)"| Postgres
    Logger -->|usage| Postgres
    Logger --> Prom
    Logger -.-> Langfuse

    classDef step fill:#dbeafe,stroke:#3b82f6,color:#111
    classDef store fill:#ede9fe,stroke:#8b5cf6,color:#111
    classDef ext fill:#ffedd5,stroke:#f97316,color:#111
    classDef obs fill:#dcfce7,stroke:#22c55e,color:#111
    classDef client fill:#ffffff,stroke:#333,color:#111
    class Auth,RL,Cache,Router,Adapters,Logger step
    class Redis,Postgres store
    class Groq,Cerebras,OpenRouter,Gemini,Ollama ext
    class Prom,Langfuse obs
    class Client client
```

## Admin dashboard

A React + Vite app ([dashboard/](dashboard/)) that shows what the gateway is doing and manages API keys.
The **Stats** page charts requests, cost, p50/p95 latency, cache hit rate and errors over time (Recharts), with
tables for the breakdowns. The **API keys** page creates, edits and revokes keys. Everything comes from
admin-only endpoints that aggregate `usage_logs` and `provider_errors` in SQL.

![Dashboard showing seeded mock traffic](docs/dashboard.png)

**Run it**

```bash
docker compose up -d                  # the gateway on localhost:8000
python scripts/seed_traffic.py 600 --spread 20   # optional: mock traffic over 20 minutes, with a rush hour
cd dashboard && npm install && npm run dev   # http://localhost:5173, sign in with ADMIN_API_KEY from .env
```

The Vite dev server proxies `/admin` to the gateway (`GATEWAY_URL`, default `http://localhost:8000`), so the
browser talks to a single origin and no CORS setup is needed. `seed_traffic.py` creates its own high-limit key
with the admin key, uses only mock models (no provider keys, no cost) and revokes the key when done. Without
`--spread` it sends everything at once, which shows up as a single spike on the charts.

**Endpoints** (all take `?hours=` for the time window, max 30 days, and require the admin key)

| Endpoint | Returns |
|---|---|
| `GET /admin/me` | 200 if the admin key is valid (the login check) |
| `GET /admin/stats/usage?bucket=minute\|hour\|day` | per time bucket: requests, tokens, cost, errors, cache lookups and hits, p50/p95 latency, failed provider attempts; empty buckets are zero-filled |
| `GET /admin/stats/cost` | spend per API key and per *served* model (after fallbacks), plus the total, from one `GROUPING SETS` scan |
| `GET /admin/stats/latency` | p50 / p95 / p99 / max of successful requests: provider calls, cache hits and per model, kept apart |
| `GET /admin/stats/cache` | exact hits, semantic hits, misses and bypasses; hit rate = hits / lookups |
| `GET /admin/stats/errors` | what clients saw (final status per request) and what providers did (every failed attempt) |

**Design notes**
- **Errors are counted twice, on purpose.** `usage_logs` has one row per request with the final outcome, so a
  failure that a retry or fallback rescued never appears there. Every failed provider attempt (and every skip
  because a circuit was open) is also written to `provider_errors`. In the seeded demo, clients saw 0 errors
  from the 22 requests to `mock-fallback`, while `provider_errors` showed 21 failed attempts and 24
  circuit-open skips on the provider behind it.
- **Hit rate excludes bypasses.** Requests that can never be cached (default temperature, streams) are logged
  as `BYPASS`, not `MISS`, so they don't drag the hit rate down.
- **No data is `null`, not `0`.** A p99 or a hit rate with nothing to measure is shown as "—", and on the
  charts as a gap in the line (a lone data point gets a dot so it stays visible).
- **Counts per bucket, ratios in the browser.** The usage endpoint returns cache hits and lookups, not a hit
  rate: counts can be summed across buckets, rates can't. Each bucket's numbers come from per-table
  aggregates joined on the bucket, which avoids the row multiplication a direct `usage_logs` x
  `provider_errors` join would cause.
- **Percentiles, not averages.** One test has 98 requests at 100 ms and 2 at 5 s: the average says 198 ms, the
  p99 says 5 s.

**API keys page.** Lists active keys newest first (revoked ones behind a toggle). A new key is shown once,
with a copy button: the gateway stores only its hash. Editing sends only the changed fields to
`PATCH /admin/keys/{id}`, where `"semantic_threshold": null` resets the key to the gateway default and leaving
the field out keeps it (Pydantic's `model_fields_set` tells the two apart). Revoking asks for confirmation.

![API keys page](docs/dashboard-keys.png)

**Auth.** The login form takes the gateway's `ADMIN_API_KEY`, checks it against `/admin/me` and keeps it in
`sessionStorage`. Every request sends it as a Bearer token, and any 401 signs you out. This is fine for a single
admin running the dashboard locally. Script on the page can read `sessionStorage`, though, so a production
deployment should use an httpOnly session cookie with CSRF protection instead.

## Semantic cache: choosing the similarity threshold

The semantic cache reuses an answer when a new question's embedding (nomic-embed-text) is close enough to a
stored one. Too low a threshold serves wrong answers; too high and the cache rarely hits. I measured it
instead of guessing.

**Method.** 100 labelled prompt pairs ([evals/semantic_pairs.jsonl](evals/semantic_pairs.jsonl)): 50 true
paraphrases, 40 *hard negatives* (same topic, different answer, e.g. "sort a dict by value" vs "by key") and
10 unrelated pairs. [scripts/threshold_sweep.py](scripts/threshold_sweep.py) embeds them through the gateway's
own embedding provider and sweeps thresholds from 0.70 to 0.98. Full output: [evals/results.md](evals/results.md).

| threshold | paraphrases served from cache | different questions wrongly served | precision | provider calls skipped* |
|---|---|---|---|---|
| 0.80 | 96% | 34% | 74% | 65% |
| 0.86 | 74% | 10% | 88% | 42% |
| 0.88 | 56% | 8% | 88% | 32% |
| 0.90 (old guess) | 50% | 8% | 86% | 29% |
| **0.92 (default)** | **32%** | **4%** | **89%** | **18%** |
| 0.96 | 10% | 2% | 83% | 6% |

\* on this set's 50% repeat mix.

**Decision: 0.92.** Rule: at most 5% of different questions may get a wrong cached answer; 0.92 is the lowest
threshold within that budget. The old guess, 0.90, was strictly worse than 0.88 (same false hits, fewer hits).
Workloads that tolerate approximate answers can opt in per API key, e.g. 0.86 for 74% hits at 10% false hits.

**Findings.**
- No threshold reaches 0% false hits: "Celsius → Fahrenheit" vs "Fahrenheit → Celsius" scores **0.991**.
  Embeddings capture the topic but barely register direction or qualifiers (key/value, soft/hard).
- Every false hit above 0.80 is a hard negative; unrelated pairs never score above 0.36. A test set of easy
  negatives would have made any threshold look safe.
- Caveats: 50 negatives, so each false hit moves the rate by 2 points; hard negatives are over-represented
  compared with real traffic, so the real false-hit rate should be lower.

