"""Token bucket rate limiter, one bucket per API key, stored in Redis."""
import logging
import math

from fastapi import Depends, HTTPException, Request
from pydantic import BaseModel
from redis.exceptions import RedisError

from app.auth import ApiKey, require_api_key

log = logging.getLogger(__name__)

# Runs inside Redis as one atomic step, so concurrent requests can't race.
# KEYS[1] = bucket key
# ARGV[1] = capacity (max tokens), ARGV[2] = refill rate (tokens per ms)
# ARGV[3] = cost (tokens to take; negative gives tokens back)
# ARGV[4] = "1" to force: apply even if the bucket is short (used to reconcile)
TOKEN_BUCKET_LUA = """
local capacity = tonumber(ARGV[1])
local rate = tonumber(ARGV[2])
local cost = tonumber(ARGV[3])
local force = ARGV[4] == "1"

-- Current time from Redis itself, in milliseconds
local t = redis.call("TIME")
local now = t[1] * 1000 + math.floor(t[2] / 1000)

-- Load the bucket; a new key starts full
local bucket = redis.call("HMGET", KEYS[1], "tokens", "ts")
local tokens = tonumber(bucket[1]) or capacity
local ts = tonumber(bucket[2]) or now

-- Add the tokens earned since the last request, capped at capacity
tokens = math.min(capacity, tokens + (now - ts) * rate)

-- Spend `cost` tokens if we have them (or if forced); otherwise work out the wait
local allowed = 0
local retry_ms = 0
if force or tokens >= cost then
  tokens = math.min(capacity, tokens - cost)  -- a refund can't overfill the bucket
  allowed = 1
else
  retry_ms = math.ceil((cost - tokens) / rate)
end

-- How long until the bucket is full again (longer if a forced charge left it below 0)
local reset_ms = math.ceil((capacity - tokens) / rate)

-- Save the bucket; delete it once it would be full again anyway
redis.call("HSET", KEYS[1], "tokens", tokens, "ts", now)
redis.call("PEXPIRE", KEYS[1], math.max(reset_ms, 1))

return {allowed, math.floor(tokens), retry_ms, reset_ms}
"""


class RateLimitResult(BaseModel):
    allowed: bool
    remaining: int       # whole tokens left after this request
    retry_after_ms: int  # 0 if allowed
    reset_ms: int        # time until the bucket is full again


class RateLimiter:

    def __init__(self, redis):
        # Loads the script into Redis once; later calls send only its hash (EVALSHA)
        self.script = redis.register_script(TOKEN_BUCKET_LUA)

    #  Run the script on one bucket, the limit is per minute, so refill = limit / 60, 000 per ms
    async def _run(self, bucket: str, per_minute: int, cost: int, force: bool = False) -> RateLimitResult:
        allowed, remaining, retry_ms, reset_ms = await self.script(
            keys = [bucket],
            args = [per_minute, per_minute/60_000, cost, int(force)]
        )
        return RateLimitResult(
            allowed=bool(allowed), remaining=max(remaining, 0), retry_after_ms=retry_ms, reset_ms= reset_ms
        )


     # RPM: take one request from this key's request bucket
    async def hit(self, key_id: int, rpm: int)-> RateLimitResult:
        return await self._run(f"ratelimit:rpm:{key_id}", rpm, cost=1)

     # TPM: reserve an estimated number of LLM tokens; refused if the bucket is short
    async def take_tokens(self, key_id: int, tpm: int, amount: int) -> RateLimitResult:
        return await self._run(f"ratelimit:tpm:{key_id}", tpm, cost=amount)

    # TPM reconcile: positive delta charges more, negative refunds; always applied
    async def adjust_tokens(self, key_id: int, tpm: int, delta: int) -> RateLimitResult:
        return await self._run(f"ratelimit:tpm:{key_id}", tpm, cost=delta, force=True)
    

# Dependency for limited routes: a valid key (checked first) plus a token from its bucket

async def rate_limit(request: Request, api_key: ApiKey = Depends(require_api_key))-> ApiKey:
    try:
        result = await request.app.state.limiter.hit(api_key.id, api_key.rpm_limit)
    except RedisError:
        # Fail open: if Redis is down, serve the request rather than block everyone
        log.exception("Rate limiter unavailable; allowing request")
        return api_key

    request.state.rate_limit_headers = {
        "X-RateLimit-Limit-Requests": str(api_key.rpm_limit),
        "X-RateLimit-Remaining-Requests": str(result.remaining),
        "X-RateLimit-Reset-Requests": str(math.ceil(result.reset_ms / 1000)),  # seconds
    }

    if not result.allowed:
        raise HTTPException(
            429,
            f"Rate limit exceeded: {api_key.rpm_limit} requests per minute",
            headers={"Retry-After": str(math.ceil(result.retry_after_ms / 1000))},  # seconds
        )
    return api_key


# TPM: reserve the request's estimated tokens before calling the provider.
# Returns how many tokens were reserved (0 if the limiter is down).
async def reserve_tokens(request: Request, api_key: ApiKey, estimate: int) -> int:
    if estimate > api_key.tpm_limit:
        # Could never fit, even in a full bucket: waiting won't help, so no 429
        raise HTTPException(
            400,
            f"Request needs about {estimate} tokens but this key allows {api_key.tpm_limit} per minute; "
            "lower max_tokens or shorten the prompt",
        )
    try:
        result = await request.app.state.limiter.take_tokens(api_key.id, api_key.tpm_limit, estimate)
    except RedisError:
        log.exception("Rate limiter unavailable; allowing request")  # fail open, like RPM
        return 0

    # Add the token headers next to the request headers set by rate_limit()
    request.state.rate_limit_headers = {
        **getattr(request.state, "rate_limit_headers", {}),
        "X-RateLimit-Limit-Tokens": str(api_key.tpm_limit),
        "X-RateLimit-Remaining-Tokens": str(result.remaining),
        "X-RateLimit-Reset-Tokens": str(math.ceil(result.reset_ms / 1000)),  # seconds
    }

    if not result.allowed:
        raise HTTPException(
            429,
            f"Rate limit exceeded: {api_key.tpm_limit} tokens per minute",
            headers={"Retry-After": str(math.ceil(result.retry_after_ms / 1000))},  # seconds
        )
    return estimate

# TPM: after the call, swap the reservation for the real usage (refund or charge the difference)
async def reconcile_tokens(request: Request, api_key: ApiKey, reserved: int, used: int) -> None:
    if not reserved:
        return  # nothing was reserved (limiter was down), so nothing to settle
    try:
        result = await request.app.state.limiter.adjust_tokens(api_key.id, api_key.tpm_limit, used - reserved)
    except RedisError:
        log.exception("Could not reconcile token usage")
        return

    # Show the settled balance (only reaches the client if headers aren't sent yet, i.e. not streaming)
    headers = getattr(request.state, "rate_limit_headers", {})
    headers["X-RateLimit-Remaining-Tokens"] = str(result.remaining)
    headers["X-RateLimit-Reset-Tokens"] = str(math.ceil(result.reset_ms / 1000))