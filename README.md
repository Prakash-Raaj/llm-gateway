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

