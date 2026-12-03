import asyncio

import pytest
import redis.asyncio as redis

from app.breaker import CircuitBreaker
from app.config import BreakerConfig

COOLDOWN = 0.1  # seconds; short so tests can wait it out


@pytest.fixture
async def breaker(redis_url):
    client = redis.from_url(redis_url, decode_responses=True)
    await client.flushdb()
    yield CircuitBreaker(client, BreakerConfig(failure_threshold=3, cooldown_s=COOLDOWN))
    await client.aclose()


async def fail(breaker, times: int, provider: str = "groq"):
    for _ in range(times):
        await breaker.record_failure(provider)


async def test_starts_closed(breaker):
    assert await breaker.allow("groq") is True


async def test_opens_after_threshold_failures(breaker):
    await fail(breaker, 2)
    assert await breaker.allow("groq") is True   # 2 failures: still closed

    await fail(breaker, 1)
    assert await breaker.allow("groq") is False  # 3rd failure: open, provider skipped


async def test_success_resets_the_count(breaker):
    await fail(breaker, 2)
    await breaker.record_success("groq")
    await fail(breaker, 2)
    assert await breaker.allow("groq") is True  # never 3 failures IN A ROW


async def test_each_provider_has_its_own_breaker(breaker):
    await fail(breaker, 3, provider="groq")
    assert await breaker.allow("groq") is False
    assert await breaker.allow("gemini") is True


async def test_after_cooldown_exactly_one_trial_is_allowed(breaker):
    await fail(breaker, 3)
    await asyncio.sleep(COOLDOWN + 0.05)

    # 10 requests arrive together: only one gets to test the provider
    results = await asyncio.gather(*[breaker.allow("groq") for _ in range(10)])
    assert results.count(True) == 1


async def test_successful_trial_closes_the_circuit(breaker):
    await fail(breaker, 3)
    await asyncio.sleep(COOLDOWN + 0.05)
    assert await breaker.allow("groq") is True  # the trial (half-open)

    await breaker.record_success("groq")
    assert await breaker.allow("groq") is True  # closed: everyone allowed again
    assert await breaker.allow("groq") is True


async def test_failed_trial_opens_the_circuit_again(breaker):
    await fail(breaker, 3)
    await asyncio.sleep(COOLDOWN + 0.05)
    assert await breaker.allow("groq") is True  # the trial

    await breaker.record_failure("groq")         # one failure is enough in half-open
    assert await breaker.allow("groq") is False  # open again, new cooldown


async def test_lost_trial_does_not_block_forever(breaker):
    await fail(breaker, 3)
    await asyncio.sleep(COOLDOWN + 0.05)
    assert await breaker.allow("groq") is True   # trial starts, but never reports back
    assert await breaker.allow("groq") is False  # others still wait...

    await asyncio.sleep(COOLDOWN + 0.05)
    assert await breaker.allow("groq") is True   # ...until a cooldown passes: new trial


async def test_redis_down_fails_open():
    broken = redis.from_url("redis://localhost:1")  # nothing listens here
    breaker = CircuitBreaker(broken, BreakerConfig())
    assert await breaker.allow("groq") is True
    await broken.aclose()