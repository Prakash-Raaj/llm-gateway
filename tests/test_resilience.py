import asyncio

import pytest

from app.config import RetryConfig
from app.providers.base import (
    BadRequestError,
    ChatRequest,
    Message,
    ProviderTimeoutError,
    ProviderUnavailableError,
    RateLimitError,
)
from app.providers.mock import MockProvider
from app.resilience import backoff_delay, with_retries, with_timeout

REQ = ChatRequest(model="m", messages=[Message(role="user", content="hi")])


def mock(latency_ms: int, timeout_s: float) -> MockProvider:
    provider = MockProvider(latency_ms=latency_ms)
    provider.timeout_s = timeout_s
    return provider


async def test_fast_call_returns_normally():
    provider = mock(latency_ms=10, timeout_s=1)
    res = await with_timeout(provider.chat(REQ), provider)
    assert res.content


async def test_slow_call_raises_timeout_error():
    provider = mock(latency_ms=1000, timeout_s=0.05)
    with pytest.raises(ProviderTimeoutError, match="timed out after 0.05s"):
        await with_timeout(provider.chat(REQ), provider)


async def test_timeout_counts_as_provider_unavailable():
    # Subclass, so code that handles "unavailable" (like retries) handles timeouts too
    assert issubclass(ProviderTimeoutError, ProviderUnavailableError)



# --- Retries ---

FAST = RetryConfig(max_attempts=3, base_delay_ms=1, max_delay_ms=5)  # tiny waits keep tests fast


# A fake call that fails `fails` times, then succeeds; counts how often it was made
class Flaky:
    def __init__(self, fails: int, error: Exception):
        self.fails = fails
        self.error = error
        self.calls = 0

    async def __call__(self) -> str:
        self.calls += 1
        if self.calls <= self.fails:
            raise self.error
        return "ok"


async def test_succeeds_after_temporary_failures():
    call = Flaky(fails=2, error=RateLimitError("busy"))
    assert await with_retries(call, mock(0, 1), FAST) == "ok"
    assert call.calls == 3


async def test_gives_up_after_max_attempts():
    call = Flaky(fails=10, error=ProviderUnavailableError("down"))
    with pytest.raises(ProviderUnavailableError, match="down"):
        await with_retries(call, mock(0, 1), FAST)
    assert call.calls == 3


async def test_bad_request_is_not_retried():
    call = Flaky(fails=10, error=BadRequestError("bad input"))
    with pytest.raises(BadRequestError):
        await with_retries(call, mock(0, 1), FAST)
    assert call.calls == 1


async def test_timeout_is_retried():
    calls = 0

    async def slow_then_fast() -> str:
        nonlocal calls
        calls += 1
        if calls == 1:
            await asyncio.sleep(1)  # first try hangs past the 0.05 s timeout
        return "ok"

    assert await with_retries(slow_then_fast, mock(0, 0.05), FAST) == "ok"
    assert calls == 2


async def test_max_attempts_one_means_no_retry():
    call = Flaky(fails=1, error=RateLimitError("busy"))
    with pytest.raises(RateLimitError):
        await with_retries(call, mock(0, 1), RetryConfig(max_attempts=1))
    assert call.calls == 1


def test_backoff_grows_and_is_capped():
    cfg = RetryConfig(base_delay_ms=100, max_delay_ms=1000)
    # The ceiling doubles each attempt (100, 200, 400, 800 ms), then stays at the 1000 ms cap
    for attempt, ceiling in [(1, 0.1), (2, 0.2), (3, 0.4), (4, 0.8), (5, 1.0), (10, 1.0)]:
        delays = [backoff_delay(attempt, cfg) for _ in range(200)]
        assert all(0 <= d <= ceiling for d in delays)


def test_backoff_is_random():
    cfg = RetryConfig(base_delay_ms=1000)
    delays = {backoff_delay(1, cfg) for _ in range(20)}
    assert len(delays) > 1  # jitter: not the same wait every time

# --- Failure reporting (feeds the provider_errors table) ---

async def test_on_error_hears_every_failed_attempt():
    seen = []
    call = Flaky(fails=2, error=RateLimitError("busy"))
    assert await with_retries(call, mock(0, 1), FAST, seen.append) == "ok"
    assert [type(e) for e in seen] == [RateLimitError, RateLimitError]  # the success isn't reported


async def test_on_error_hears_timeouts_and_the_final_failure():
    seen = []

    async def hang() -> str:
        await asyncio.sleep(1)
        return "never"

    with pytest.raises(ProviderTimeoutError):
        await with_retries(hang, mock(0, 0.02), FAST, seen.append)
    assert len(seen) == 3 and all(isinstance(e, ProviderTimeoutError) for e in seen)


async def test_on_error_ignores_bad_requests():
    seen = []
    with pytest.raises(BadRequestError):
        await with_retries(Flaky(fails=1, error=BadRequestError("bad input")), mock(0, 1), FAST, seen.append)
    assert seen == []  # the provider worked; the client's input didn't
