import os
import time
from contextlib import asynccontextmanager

import redis.asyncio as redis
from fastapi import Depends, FastAPI, HTTPException, Request, Response
from fastapi.responses import StreamingResponse

from app.admin import router as admin_router
from app.auth import ApiKey
from app.breaker import CircuitBreaker
from app.cache import ResponseCache, cache_key, is_cacheable, semantic_parts
from app.config import ModelRoute, load_config
from app.db import create_db_pool
from app.providers.base import (
    ChatRequest,
    Message,
    Provider,
    ProviderAuthError,
    ProviderError,
    ProviderTimeoutError,
    ProviderUnavailableError,
    RateLimitError,
    Usage,
)
from app.providers.registry import build_providers
from app.ratelimit import RateLimiter, rate_limit, reconcile_tokens, reserve_tokens
from app.resilience import call_with_fallbacks
from app.schemas.openai import (
    ChatCompletionRequest,
    ChatCompletionResponse,
    ChatMessage,
    Choice,
    CompletionUsage,
)
from app.semantic import SemanticStore
from app.stats import router as stats_router
from app.streaming import openai_sse
from app.tokens import estimate_request_tokens
from app.usage import ProviderErrorRecord, UsageLogger, UsageRecord


# Runs on startup (before yield) and shutdown (after yield).
@asynccontextmanager
async def lifespan(app:FastAPI):
    # Config first: the vector size decides the semantic_cache table
    app.state.config = load_config(os.environ.get("CONFIG_PATH", "config/models.yaml"))
    emb = app.state.config.embeddings
    # Open a reusable pool of Postgres connections and a Redis client
    app.state.db = await create_db_pool(os.environ["DATABASE_URL"], emb.dimensions if emb else None)
    app.state.usage = UsageLogger(app.state.db)
    app.state.usage.start()
    app.state.redis = redis.from_url(os.environ["REDIS_URL"], decode_responses=True)
    app.state.limiter = RateLimiter(app.state.redis)
    app.state.providers = build_providers(app.state.config)
    app.state.breaker = CircuitBreaker(app.state.redis, app.state.config.circuit_breaker)
    app.state.cache = ResponseCache(app.state.redis, app.state.config.cache)
    app.state.semantic = SemanticStore(app.state.db, app.state.providers[emb.provider], emb) if emb else None
    if app.state.semantic:
        await app.state.semantic.warm_up()
    yield
    # Close connections on shutdown
    await app.state.usage.stop()
    await app.state.db.close()
    await app.state.redis.aclose()
    for p in app.state.providers.values():
        await p.aclose()

app = FastAPI(title="LLM Gateway", lifespan=lifespan)
app.include_router(admin_router)
app.include_router(stats_router)

# Runs around every request: adds the rate-limit headers set by the rate_limit dependency
@app.middleware("http")
async def add_rate_limit_headers(request: Request, call_next):
    response = await call_next(request)
    response.headers.update(getattr(request.state, "rate_limit_headers", {}))
    return response

# GET /health: checks that Postgres (with pgvector) and Redis are reachable.
@app.get('/health')

async def health():
    async with app.state.db.acquire() as conn:
        pgvector = await conn.fetchval(
            "SELECT extversion FROM pg_extension WHERE extname = 'vector'"
        )
        redis_ok = await app.state.redis.ping()
        return {"status": "ok", "pgvector":pgvector, "redis":redis_ok}

@app.post("/v1/chat/completions", response_model=ChatCompletionResponse)

async def chat_completions(body: ChatCompletionRequest, 
                           request: Request, 
                           response: Response,
                           api_key : ApiKey = Depends(rate_limit)):
    start = time.perf_counter()
    # Find which provider handles this model name
    route = app.state.config.models.get(body.model)

    cache_status: str | None = None  # set once the cache has been checked
    # Queue one usage row (instant; written to postgres in the background)
    def record(status: int, usage: Usage|None = None, 
               error: str | None = None, 
               served: ModelRoute | None = None,
               cache_hit:bool=False)-> None:
        usage = usage or Usage()
        used = served or route  # who answered; if nobody did, the requested route
        app.state.usage.log(UsageRecord(
            api_key_id= api_key.id,
            model= body.model,
            provider= used.provider if used else None,
            provider_model=used.model if used else None,
            stream = body.stream,
            status_code=status,
            prompt_tokens=usage.input_tokens,
            completion_tokens=usage.output_tokens,
            latency_ms=int((time.perf_counter()-start) * 1000),
            cost_usd=used.cost(usage.input_tokens, usage.output_tokens) if used and not cache_hit else 0.0,
            error=error,
            fallback=served is not None and served is not route,
            cache_hit=cache_hit,
            cache_status=cache_status
        ))

    # Queue one provider_errors row per failed attempt, including ones a fallback rescues
    def attempt_failed(r: ModelRoute, e: ProviderError) -> None:
        app.state.usage.log(ProviderErrorRecord(
            api_key_id=api_key.id, model=body.model, provider=r.provider, provider_model=r.model,
            error_type=type(e).__name__, error=str(e)[:500],
        ))

    if route is None:
        record(404, error="unknown model")
        raise HTTPException(404, f"Unknown model '{body.model}'")
    # provider = app.state.providers[route.provider]
    routes = app.state.config.chain(body.model)
    # cache check comes before the TPM reservation: a hit uses no provider tokens
    opt_in = request.headers.get("X-Gateway-Cache") == "force"
    key = cache_key(body) if is_cacheable(body, opt_in) else None
    cache_status = "MISS" if key else "BYPASS"  # a hit below overrides this

    # Answer from a cache: log it as a free hit and say which cache answered
    def cache_hit(cached: ChatCompletionResponse, kind: str) -> ChatCompletionResponse:
        nonlocal cache_status
        cache_status = kind
        record(200, Usage(input_tokens=cached.usage.prompt_tokens,
                          output_tokens=cached.usage.completion_tokens), cache_hit=True)
        response.headers["X-Cache"] = cache_status
        return cached

    # 1. Exact cache (Redis): same request, word for word
    if key and (cached := await app.state.cache.get(key)):
        return cache_hit(cached, "HIT")

    # 2. Semantic cache (pgvector): same context, a question close enough in meaning
    cache_cfg = app.state.config.cache
    use_semantic = key and app.state.semantic and cache_cfg.enabled
    parts = semantic_parts(body) if use_semantic else None
    vector = None  # the question's vector, reused to save the answer after a miss
    if parts:
        context, question = parts
        threshold = api_key.semantic_threshold or cache_cfg.semantic_threshold
        match, vector = await app.state.semantic.lookup(
            body.model, context, question, threshold, cache_cfg.semantic_timeout_s
        )
        if match:
            cached = ChatCompletionResponse.model_validate(match.response)
            await app.state.cache.set(key, cached)  # this exact wording becomes an exact hit next time
            response.headers["X-Cache-Similarity"] = f"{match.similarity:.3f}"
            return cache_hit(cached, "SEMANTIC_HIT")


    reserved = await reserve_tokens(request, api_key, estimate_request_tokens(body))

    # Replace the reservation with what was really used (refund if the call failed)
    async def settle(usage: Usage | None) -> None:
        used = usage.input_tokens + usage.output_tokens if usage else 0
        await reconcile_tokens(request, api_key, reserved, used)

    req = ChatRequest(
        model=route.model,   # provider's real model ID, not the client's name
        messages= [Message(**m.model_dump()) for m in body.messages],
        temperature=body.temperature,
        max_tokens=body.max_tokens
    )


    def request_for(r:ModelRoute) -> ChatRequest:
        return req.model_copy(update={"model":r.model})

    if body.stream:
    # Start a fresh stream and wait for its first chunk (so early errors get a real status code)
        async def open_stream(r:ModelRoute, p:Provider):
            chunks = p.stream(request_for(r))
            return await anext(chunks), chunks

        try:
            # Retry only up to the first chunk: once text reaches the client, we can't start over
            (first, chunks), served = await call_with_fallbacks(routes, 
                                    app.state.providers, 
                                    app.state.config.retry, open_stream,
                                    breaker=app.state.breaker, on_error=attempt_failed)
        except ProviderError as e:
            http_error = to_http_error(e)
            record(http_error.status_code, error=str(e))
            await settle(None)
            raise to_http_error(e) from e

        async def on_finish(usage:Usage|None, error:ProviderError|None)-> None:
            if error is None:
                record(200, usage, served=served)
            else:
                attempt_failed(served, error)  # failed mid-stream: no retry possible, still a provider failure
                record(to_http_error(error).status_code, usage, str(error), served=served)
            await settle(usage)

        include_usage = bool(body.stream_options and body.stream_options.include_usage)
        return StreamingResponse(
            openai_sse(first, chunks, served.model, include_usage, on_finish),
            media_type="text/event-stream",
            headers={"X-Gateway-Provider": served.provider,
                     "X-Cache": "BYPASS"}
        )

    try:
        # res, served = await ca(lambda: provider.chat(req), provider, app.state.config.retry)

        res, served = await call_with_fallbacks(
            routes, 
            app.state.providers, 
            app.state.config.retry, 
            lambda r, p: p.chat(request_for(r)),
            breaker=app.state.breaker,
            on_error=attempt_failed,
        )
    except ProviderError as e:
        http_error = to_http_error(e)
        record(http_error.status_code, error=str(e))
        await settle(None)
        raise http_error from e

    record(200, res.usage, served=served)
    response.headers["X-Gateway-Provider"] = served.provider
    response.headers["X-Cache"] = "MISS" if key else "BYPASS"
    await settle(res.usage)
    result = ChatCompletionResponse(
        model=res.model,
        choices=[Choice(message=ChatMessage(role="assistant", content=res.content))],
        usage=CompletionUsage(
            prompt_tokens=res.usage.input_tokens,
            completion_tokens=res.usage.output_tokens,
            total_tokens=res.usage.input_tokens + res.usage.output_tokens,
        )
    )
    # Only the requested model's own answers are cached, not a fallback's
    if key and served is route:
        await app.state.cache.set(key, result)
        if parts and vector is not None:
            context, question = parts
            stored = result.model_dump(exclude={"id", "created"})  # each hit gets a fresh id and timestamp
            await app.state.semantic.save(body.model, context, question, stored, vector)
    return result


# Map our provider errors to HTTP errors
def to_http_error(e: ProviderError) -> HTTPException:
    if isinstance(e, RateLimitError):
        return HTTPException(429, str(e))
    if isinstance(e, ProviderAuthError):  # our key for the provider is bad: not the client's fault
        return HTTPException(502, str(e))
    if isinstance(e, ProviderTimeoutError):
        return HTTPException(504, str(e))
    if isinstance(e, ProviderUnavailableError):
        return HTTPException(503, str(e))
    return HTTPException(400, str(e))
