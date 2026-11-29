import asyncio

import pytest
import redis.asyncio as redis

from app.ratelimit import RateLimiter


@pytest.fixture
async def limiter(redis_url):
    client = redis.from_url(redis_url, decode_responses=True)
    await client.flushdb()  # empty buckets so every test starts clean
    yield RateLimiter(client)
    await client.aclose()


async def test_allows_up_to_the_limit_then_blocks(limiter):
    results = [await limiter.hit(key_id=1, rpm=5) for _ in range(6)]

    assert [r.allowed for r in results] == [True] * 5 + [False]
    assert [r.remaining for r in results[:5]] == [4, 3, 2, 1, 0]
    assert results[-1].retry_after_ms > 0


async def test_each_key_has_its_own_bucket(limiter):
    for _ in range(3):
        await limiter.hit(key_id=1, rpm=3)

    assert (await limiter.hit(key_id=1, rpm=3)).allowed is False
    assert (await limiter.hit(key_id=2, rpm=3)).allowed is True

async def test_tokens_refill_over_time(limiter):
    # 120 rpm = 2 per second = 1 token every 500 ms
    for _ in range(120):
        await limiter.hit(key_id=1, rpm=120)
    assert (await limiter.hit(key_id=1, rpm=120)).allowed is False

    await asyncio.sleep(0.6)
    assert (await limiter.hit(key_id=1, rpm=120)).allowed is True


async def test_concurrent_burst_never_exceeds_limit(limiter):
    # 50 requests at the same moment against a limit of 10
    results = await asyncio.gather(*[limiter.hit(key_id=1, rpm=10) for _ in range(50)])
    assert sum(r.allowed for r in results) == 10


async def test_reset_time_grows_as_bucket_empties(limiter):
    # 60 rpm = 1 token per second, so each used token adds ~1 s until full
    first = await limiter.hit(key_id=1, rpm=60)
    for _ in range(9):
        last = await limiter.hit(key_id=1, rpm=60)

    assert 900 <= first.reset_ms <= 1000
    assert 9_000 <= last.reset_ms <= 10_000


# --- TPM: take N tokens and reconcile ---

async def test_take_tokens_spends_the_amount(limiter):
    result = await limiter.take_tokens(key_id=1, tpm=1000, amount=300)
    assert result.allowed is True
    assert result.remaining == 700


async def test_take_tokens_refused_when_short(limiter):
    await limiter.take_tokens(key_id=1, tpm=1000, amount=700)
    result = await limiter.take_tokens(key_id=1, tpm=1000, amount=400)

    assert result.allowed is False
    assert result.remaining == 300  # a refused request takes nothing
    # 100 tokens short at 1000/min (1 token per 60 ms) -> about 6 seconds
    assert 5_900 <= result.retry_after_ms <= 6_000



async def test_refund_gives_tokens_back(limiter):
    await limiter.take_tokens(key_id=1, tpm=1000, amount=500)
    result = await limiter.adjust_tokens(key_id=1, tpm=1000, delta=-300)
    assert result.remaining == 800

async def test_refund_cannot_overfill(limiter):
    await limiter.take_tokens(key_id=1, tpm=1000, amount=100)
    result = await limiter.adjust_tokens(key_id=1, tpm=1000, delta=-500)
    assert result.remaining == 1000


async def test_extra_charge_can_go_into_debt(limiter):
    await limiter.take_tokens(key_id=1, tpm=1000, amount=900)
    result = await limiter.adjust_tokens(key_id=1, tpm=1000, delta=300)  # used more than reserved

    assert result.allowed is True  # a forced charge always applies
    assert result.remaining == 0   # bucket is at -200, shown as 0
    # Paying off the debt: even 1 token needs ~201 tokens of refill (~12 s)
    blocked = await limiter.take_tokens(key_id=1, tpm=1000, amount=1)
    assert blocked.allowed is False
    assert blocked.retry_after_ms > 12_000


async def test_concurrent_reservations_never_exceed_limit(limiter):
    # 20 requests of 100 tokens at once against 1000 TPM -> exactly 10 fit
    results = await asyncio.gather(*[limiter.take_tokens(key_id=1, tpm=1000, amount=100) for _ in range(20)])
    assert sum(r.allowed for r in results) == 10


async def test_rpm_and_tpm_buckets_are_separate(limiter):
    await limiter.take_tokens(key_id=1, tpm=1000, amount=1000)  # TPM empty
    assert (await limiter.hit(key_id=1, rpm=60)).allowed is True  # RPM unaffected