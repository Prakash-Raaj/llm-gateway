import time

from app.main import app
from tests.integration.test_api import URL, auth, wait_for_usage

BODY = {"model": "mock", "messages": [{"role": "user", "content": "Say hello"}], "temperature": 0}


async def post(client, api_key, body=BODY, headers=None):
    start = time.perf_counter()
    res = await client.post(URL, json=body, headers={**auth(api_key["key"]), **(headers or {})})
    return res, time.perf_counter() - start


async def test_repeat_request_is_a_fast_hit_and_logged(client, api_key):
    slow = {**BODY, "model": "mock-slow"}  # provider takes 300 ms
    first, first_s = await post(client, api_key, slow)
    second, second_s = await post(client, api_key, slow)

    assert first.headers["X-Cache"] == "MISS"
    assert second.headers["X-Cache"] == "HIT"
    assert second.json()["choices"] == first.json()["choices"]
    assert second.json()["id"] != first.json()["id"]
    assert first_s >= 0.3
    assert second_s < 0.1

    miss, hit = await wait_for_usage(2)
    assert (miss["cache_hit"], hit["cache_hit"]) == (False, True)
    assert hit["status_code"] == 200
    assert hit["prompt_tokens"] == miss["prompt_tokens"]
    assert float(hit["cost_usd"]) == 0


async def test_default_temperature_bypasses_cache(client, api_key):
    body = {k: v for k, v in BODY.items() if k != "temperature"}
    for _ in range(2):
        res, _ = await post(client, api_key, body)
        assert res.headers["X-Cache"] == "BYPASS"
    rows = await wait_for_usage(2)
    assert not any(r["cache_hit"] for r in rows)


async def test_random_temperature_needs_opt_in(client, api_key):
    body = {**BODY, "temperature": 0.7}
    await post(client, api_key, body)
    res, _ = await post(client, api_key, body)
    assert res.headers["X-Cache"] == "BYPASS"

    force = {"X-Gateway-Cache": "force"}
    await post(client, api_key, body, force)
    res, _ = await post(client, api_key, body, force)
    assert res.headers["X-Cache"] == "HIT"


async def test_whitespace_differences_still_hit(client, api_key):
    await post(client, api_key)
    padded = {**BODY, "messages": [{"role": "user", "content": "  Say hello\n"}]}
    res, _ = await post(client, api_key, padded)
    assert res.headers["X-Cache"] == "HIT"


async def test_streams_bypass_cache(client, api_key):
    res, _ = await post(client, api_key, {**BODY, "stream": True})
    assert res.headers["X-Cache"] == "BYPASS"


async def test_fallback_answers_are_not_cached(client, api_key):
    body = {**BODY, "model": "fail-then-mock"}
    for _ in range(2):
        res, _ = await post(client, api_key, body)
        assert res.headers["X-Gateway-Provider"] == "mock"
        assert res.headers["X-Cache"] == "MISS"


async def test_hit_skips_token_reservation(client, api_key):
    await post(client, api_key)
    res, _ = await post(client, api_key)
    assert res.headers["X-Cache"] == "HIT"
    assert "X-RateLimit-Remaining-Tokens" not in res.headers  # TPM never touched
    assert "X-RateLimit-Remaining-Requests" in res.headers    # RPM still counts


async def test_entry_is_stored_with_ttl(client, api_key):
    await post(client, api_key)
    keys = await app.state.redis.keys("cache:chat:v1:*")
    assert len(keys) == 1
    assert 0 < await app.state.redis.ttl(keys[0]) <= app.state.config.cache.ttl_s