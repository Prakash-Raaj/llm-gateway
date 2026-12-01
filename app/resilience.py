"""Timeouts and retries around provider calls."""

import asyncio
import logging
import random
from collections.abc import Awaitable, Callable

from app.config import RetryConfig
from app.providers.base import Provider, ProviderTimeoutError, ProviderUnavailableError, RateLimitError

log = logging.getLogger(__name__)

# Temporary failures worth another try (timeouts are a ProviderUnavailableError too).
# BadRequestError is not here: the same bad input would fail again.
RETRYABLE = (RateLimitError, ProviderUnavailableError)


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