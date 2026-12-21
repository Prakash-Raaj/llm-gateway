from datetime import datetime, timedelta
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import BaseModel

from app.auth import require_admin

# Read-only dashboard endpoints; every route requires the admin key
router = APIRouter(prefix="/admin", tags=["stats"], dependencies=[Depends(require_admin)])

BUCKETS = {"minute": timedelta(minutes=1), "hour": timedelta(hours=1), "day": timedelta(days=1)}
MAX_BUCKETS = 1000
Hours = Annotated[int, Query(gt=0, le=24 * 30, description="Look back this many hours (max 30 days)")]



class UsageBucket(BaseModel):
    bucket: datetime
    requests: int
    prompt_tokens: int
    completion_tokens: int
    cost_usd: float
    errors: int
    cache_lookups: int
    cache_hits: int
    p50_ms: int | None
    p95_ms: int | None
    provider_failures: int


# Login check for the dashboard: 200 if admin key is valid, 401 otherwise

@router.get("/me")
async def me():
    return {"admin": True}

# Requests, tokems, cost per time bucket over the last `hours`; empty buckets come back as zeroes
@router.get("/stats/usage", response_model=list[UsageBucket])
async def usage_over_time(
    request: Request,
    hours: Hours = 24,
    bucket: Literal["minute", "hour", "day"] = "hour"
):

    step = BUCKETS[bucket]
    if timedelta(hours=hours) / step > MAX_BUCKETS:
        raise HTTPException(422, f"Too many buckets: use a larger bucket or fewer hours (max {MAX_BUCKETS})")
    rows = await request.app.state.db.fetch(
        """
        WITH window_start AS (SELECT now() - make_interval(hours => $1) AS t),
        buckets AS (
            SELECT generate_series(date_trunc($2, (SELECT t FROM window_start)), date_trunc($2, now()), $3) AS bucket
        ),
        usage AS (
            SELECT date_trunc($2, created_at) AS bucket,
                   count(*)                                                      AS requests,
                   coalesce(sum(prompt_tokens), 0)                               AS prompt_tokens,
                   coalesce(sum(completion_tokens), 0)                           AS completion_tokens,
                   coalesce(sum(cost_usd), 0)                                    AS cost_usd,
                   count(*) FILTER (WHERE status_code >= 400)                    AS errors,
                   count(*) FILTER (WHERE cache_status IN ('HIT', 'SEMANTIC_HIT', 'MISS')) AS cache_lookups,
                   count(*) FILTER (WHERE cache_status IN ('HIT', 'SEMANTIC_HIT'))         AS cache_hits,
                   percentile_disc(0.5)  WITHIN GROUP (ORDER BY latency_ms)
                       FILTER (WHERE status_code = 200 AND NOT cache_hit)        AS p50_ms,
                   percentile_disc(0.95) WITHIN GROUP (ORDER BY latency_ms)
                       FILTER (WHERE status_code = 200 AND NOT cache_hit)        AS p95_ms
            FROM usage_logs
            WHERE created_at >= (SELECT t FROM window_start)
            GROUP BY 1
        ),
        failures AS (
            SELECT date_trunc($2, created_at) AS bucket, count(*) AS provider_failures
            FROM provider_errors
            WHERE created_at >= (SELECT t FROM window_start) AND error_type <> 'CircuitOpenError'
            GROUP BY 1
        )
        SELECT b.bucket,
               coalesce(u.requests, 0)          AS requests,
               coalesce(u.prompt_tokens, 0)     AS prompt_tokens,
               coalesce(u.completion_tokens, 0) AS completion_tokens,
               coalesce(u.cost_usd, 0)          AS cost_usd,
               coalesce(u.errors, 0)            AS errors,
               coalesce(u.cache_lookups, 0)     AS cache_lookups,
               coalesce(u.cache_hits, 0)        AS cache_hits,
               u.p50_ms, u.p95_ms,
               coalesce(f.provider_failures, 0) AS provider_failures
        FROM buckets b
        LEFT JOIN usage u    USING (bucket)
        LEFT JOIN failures f USING (bucket)
        ORDER BY b.bucket
        """,
        hours, bucket, step,
    )

    return [UsageBucket(**dict(r)) for r in rows]

class CostTotals(BaseModel):
    requests: int
    cache_hits: int
    billed_prompt_tokens: int
    billed_completion_tokens: int
    cost_usd: float

class KeyCost(CostTotals):
    api_key_id: int | None
    key_name: str| None
    key_prefix: str | None
    revoked: bool

# Grouped by who served the request (after fallbacks); provider is None for unknown models
class ModelCost(CostTotals):
    provider: str | None
    provider_model: str | None

class CostReport(BaseModel):
    total: CostTotals
    by_key: list[KeyCost]
    by_model: list[ModelCost]

# Spend per key, per served model and overall, in one scan with GROUPING SETS
@router.get("/stats/cost", response_model=CostReport)
async def cost_breakdown(request: Request, hours: Hours = 24):
    rows = await request.app.state.db.fetch(
        """
        SELECT GROUPING(u.api_key_id) AS g_key,
               GROUPING(u.provider)   AS g_model,
               u.api_key_id, k.name AS key_name, k.key_prefix, k.revoked_at IS NOT NULL AS revoked,
               u.provider, u.provider_model,
               count(*)                                                       AS requests,
               count(*) FILTER (WHERE u.cache_hit)                            AS cache_hits,
               coalesce(sum(u.prompt_tokens) FILTER (WHERE NOT u.cache_hit), 0)     AS billed_prompt_tokens,
               coalesce(sum(u.completion_tokens) FILTER (WHERE NOT u.cache_hit), 0) AS billed_completion_tokens,
               coalesce(sum(u.cost_usd), 0)                                   AS cost_usd
        FROM usage_logs u
        LEFT JOIN api_keys k ON k.id = u.api_key_id
        WHERE u.created_at >= now() - make_interval(hours => $1)
        GROUP BY GROUPING SETS (
            (u.api_key_id, k.name, k.key_prefix, k.revoked_at),
            (u.provider, u.provider_model),
            ()
        )
        ORDER BY cost_usd DESC, requests DESC, u.api_key_id, u.provider, u.provider_model
        """,
        hours,
    )
    total = CostTotals(requests=0, cache_hits=0, billed_prompt_tokens=0, billed_completion_tokens=0, cost_usd=0)
    by_key, by_model = [], []
    for r in rows:
        row = dict(r)
        if row["g_key"] and row["g_model"]:
            total = CostTotals(**row)
        elif row["g_model"]:
            by_key.append(KeyCost(**row))
        else:
            by_model.append(ModelCost(**row))
    return CostReport(total=total, by_key=by_key, by_model=by_model)

# Latency of successful requests from one source; no requests means no row (None), not zeros
class LatencyStats(BaseModel):
    requests: int
    avg_ms: float
    p50_ms: int
    p95_ms: int
    p99_ms: int
    max_ms: int


class ModelLatency(LatencyStats):
    provider: str | None
    provider_model: str | None


class LatencyReport(BaseModel):
    provider: LatencyStats | None  # all successful provider calls
    cache: LatencyStats | None     # answered from a cache (exact or semantic)
    by_model: list[ModelLatency]   # provider calls per served model, slowest p95 first


# p50/p95/p99 of successful requests: overall, cache hits, and per served model
@router.get("/stats/latency", response_model=LatencyReport)
async def latency_percentiles(request: Request, hours: Hours = 24):
    rows = await request.app.state.db.fetch(
        """
        SELECT GROUPING(u.provider) AS g_model,
               u.cache_hit, u.provider, u.provider_model,
               count(*)                       AS requests,
               round(avg(u.latency_ms), 1)    AS avg_ms,
               percentile_disc(ARRAY[0.5, 0.95, 0.99]) WITHIN GROUP (ORDER BY u.latency_ms) AS pct,
               max(u.latency_ms)              AS max_ms
        FROM usage_logs u
        WHERE u.created_at >= now() - make_interval(hours => $1)
          AND u.status_code = 200
        GROUP BY GROUPING SETS ((u.cache_hit), (u.cache_hit, u.provider, u.provider_model))
        HAVING GROUPING(u.provider) = 1 OR NOT u.cache_hit  -- per-model rows only for provider calls
        ORDER BY u.provider, u.provider_model
        """,
        hours,
    )
    report = LatencyReport(provider=None, cache=None, by_model=[])
    for r in rows:
        row = dict(r)
        row["p50_ms"], row["p95_ms"], row["p99_ms"] = row.pop("pct")
        if row["g_model"] == 0:
            report.by_model.append(ModelLatency(**row))
        elif row["cache_hit"]:
            report.cache = LatencyStats(**row)
        else:
            report.provider = LatencyStats(**row)
    report.by_model.sort(key=lambda m: m.p95_ms, reverse=True)  # stable: ties keep provider order
    return report

# Cache outcomes; hit_rate = hits / lookups (bypassed requests never looked), None with no lookups
class CacheStats(BaseModel):
    lookups: int
    exact_hits: int
    semantic_hits: int
    misses: int
    bypassed: int
    hit_rate: float | None


class ModelCache(CacheStats):
    model: str  # the model the client asked for: cache entries are keyed by it


class CacheReport(BaseModel):
    total: CacheStats
    by_model: list[ModelCache]


# Cache hit rate overall and per requested model; rows from before cache_status existed are skipped
@router.get("/stats/cache", response_model=CacheReport)
async def cache_hit_rate(request: Request, hours: Hours = 24):
    rows = await request.app.state.db.fetch(
        """
        WITH counts AS (
            SELECT GROUPING(u.model) AS g_model, u.model,
                   count(*) FILTER (WHERE u.cache_status = 'HIT')          AS exact_hits,
                   count(*) FILTER (WHERE u.cache_status = 'SEMANTIC_HIT') AS semantic_hits,
                   count(*) FILTER (WHERE u.cache_status = 'MISS')         AS misses,
                   count(*) FILTER (WHERE u.cache_status = 'BYPASS')       AS bypassed
            FROM usage_logs u
            WHERE u.created_at >= now() - make_interval(hours => $1)
              AND u.cache_status IS NOT NULL
            GROUP BY GROUPING SETS ((), (u.model))
        )
        SELECT *, exact_hits + semantic_hits + misses AS lookups,
               round((exact_hits + semantic_hits)::numeric / NULLIF(exact_hits + semantic_hits + misses, 0), 4)
                   AS hit_rate
        FROM counts
        ORDER BY model
        """,
        hours,
    )
    total = CacheStats(lookups=0, exact_hits=0, semantic_hits=0, misses=0, bypassed=0, hit_rate=None)
    by_model = []
    for r in rows:
        if r["g_model"]:
            total = CacheStats(**dict(r))
        else:
            by_model.append(ModelCache(**dict(r)))
    return CacheReport(total=total, by_model=by_model)

# What clients experienced: final outcome of each request
class ErrorSummary(BaseModel):
    requests: int
    errors: int
    error_rate: float | None
    fallback_served: int  # succeeded only because a fallback answered


class ClientErrors(BaseModel):
    provider: str | None  # None: failed before any provider was chosen (e.g. unknown model)
    status_code: int
    count: int
    last_error: str | None


# What each provider did: every attempt, including ones a retry or fallback rescued
class ProviderHealth(BaseModel):
    provider: str
    successful_calls: int
    failed_calls: int
    failure_rate: float | None
    circuit_open_skips: int  # not calls: skipped because the breaker was open
    failures_by_type: dict[str, int]


class ErrorReport(BaseModel):
    summary: ErrorSummary
    client_errors: list[ClientErrors]
    providers: list[ProviderHealth]


# Errors two ways: what clients saw (usage_logs) and what providers did (provider_errors)
@router.get("/stats/errors", response_model=ErrorReport)
async def errors_by_provider(request: Request, hours: Hours = 24):
    db = request.app.state.db
    since = "created_at >= now() - make_interval(hours => $1)"
    summary = await db.fetchrow(
        f"""
        SELECT count(*) AS requests,
               count(*) FILTER (WHERE status_code >= 400) AS errors,
               count(*) FILTER (WHERE fallback AND status_code = 200) AS fallback_served
        FROM usage_logs WHERE {since}
        """,
        hours,
    )
    client_rows = await db.fetch(
        f"""
        SELECT provider, status_code, count(*) AS count,
               (array_agg(error ORDER BY created_at DESC))[1] AS last_error
        FROM usage_logs WHERE {since} AND status_code >= 400
        GROUP BY provider, status_code
        ORDER BY count DESC, provider, status_code
        """,
        hours,
    )
    # Successes: provider answers (cache hits never reached a provider)
    ok_rows = await db.fetch(
        f"""
        SELECT provider, count(*) AS n FROM usage_logs
        WHERE {since} AND status_code = 200 AND NOT cache_hit AND provider IS NOT NULL
        GROUP BY provider
        """,
        hours,
    )
    fail_rows = await db.fetch(
        f"SELECT provider, error_type, count(*) AS n FROM provider_errors WHERE {since} GROUP BY provider, error_type",
        hours,
    )

    ok = {r["provider"]: r["n"] for r in ok_rows}
    failures: dict[str, dict[str, int]] = {}
    for r in fail_rows:
        failures.setdefault(r["provider"], {})[r["error_type"]] = r["n"]
    providers = []
    for name in sorted(ok.keys() | failures.keys()):
        by_type = failures.get(name, {})
        skips = by_type.get("CircuitOpenError", 0)
        failed = sum(by_type.values()) - skips
        calls = ok.get(name, 0) + failed
        providers.append(ProviderHealth(
            provider=name, successful_calls=ok.get(name, 0), failed_calls=failed,
            failure_rate=round(failed / calls, 4) if calls else None,
            circuit_open_skips=skips, failures_by_type=by_type,
        ))
    providers.sort(key=lambda p: p.failed_calls + p.circuit_open_skips, reverse=True)  # stable: ties by name

    requests, errors = summary["requests"], summary["errors"]
    return ErrorReport(
        summary=ErrorSummary(requests=requests, errors=errors, fallback_served=summary["fallback_served"],
                             error_rate=round(errors / requests, 4) if requests else None),
        client_errors=[ClientErrors(**dict(r)) for r in client_rows],
        providers=providers,
    )
