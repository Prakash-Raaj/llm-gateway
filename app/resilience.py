"""Timeouts and retries around provider calls."""

import asyncio
import logging
import random
from collections.abc import Awaitable, Callable
from functools import partial

from app.breaker import CircuitBreaker
from app.config import ModelRoute, RetryConfig
from app.providers.base import (
    BadRequestError,
    Provider,
    ProviderAuthError,
    ProviderError,
    ProviderTimeoutError,
    ProviderUnavailableError,
    RateLimitError,
)

log = logging.getLogger(__name__)

# Temporary failures worth another try (timeouts are a ProviderUnavailableError too).
# BadRequestError is not here: the same bad input would fail again.
RETRYABLE = (RateLimitError, ProviderUnavailableError)
FALLBACK_ON = (*RETRYABLE, ProviderAuthError)

# Wait for a provider call, but give up after the provider's timeout
async def with_timeout[T](call: Awaitable[T], provider: Provider) -> T:
    try:
        async with asyncio.timeout(provider.timeout_s):
            return await call
    except TimeoutError as e:
        raise ProviderTimeoutError(f"{provider.name} timed out after {provider.timeout_s}s") from e


# Exponential backoff with full jitter: a random wait between 0 and base * 2^(attempt-1), capped
def backoff_delay(attempt: int, cfg: RetryConfig) -> float:
    ceiling_ms = min(cfg.max_delay_ms, cfg.base_delay_ms * 2 ** (attempt - 1))
    return random.uniform(0, ceiling_ms) / 1000  # seconds


# Run a provider call with a timeout; on a temporary failure, wait and try again.
# `make_call` creates a NEW call each time, because an awaited call can't be awaited again.
async def with_retries[T](make_call: Callable[[], Awaitable[T]], provider: Provider, cfg: RetryConfig) -> T:
    for attempt in range(1, cfg.max_attempts + 1):
        try:
            return await with_timeout(make_call(), provider)
        except RETRYABLE as e:
            if attempt == cfg.max_attempts:
                raise  # out of attempts: let the caller turn it into an HTTP error
            delay = backoff_delay(attempt, cfg)
            log.warning(
                "%s failed (%s); retry %d of %d in %.2fs",
                provider.name, e, attempt, cfg.max_attempts - 1, delay,
            )
            await asyncio.sleep(delay)
    raise AssertionError("unreachable")  # the loop always returns or raises

# Try each route in order, each with its own retries; return the result and the route that served it.
# Providers whose circuit is open are skipped without being called.
async def call_with_fallbacks[T](
    routes: list[ModelRoute],
    providers: dict[str, Provider],
    cfg: RetryConfig,
    make_call: Callable[[ModelRoute, Provider], Awaitable[T]],
    *,
    breaker: CircuitBreaker,
) -> tuple[T, ModelRoute]:
    last_error: ProviderError | None = None
    for route in routes:
        provider = providers[route.provider]
        if not await breaker.allow(route.provider):
            last_error = ProviderUnavailableError(f"{route.provider} circuit open (failing recently)")
            log.info("%s circuit open; skipping to next fallback", route.provider)
            continue
        try:
            result = await with_retries(partial(make_call, route, provider), provider, cfg)
        except FALLBACK_ON as e:
            await breaker.record_failure(route.provider)
            last_error = e
            log.warning("%s failed (%s); trying next fallback", provider.name, e)
            continue
        except BadRequestError:
            await breaker.record_success(route.provider)  # it answered; the input was the problem
            raise
        await breaker.record_success(route.provider)
        return result, route
    assert last_error is not None  # routes always has at least the requested model
    raise last_error  # every route failed or was skipped: report the last error