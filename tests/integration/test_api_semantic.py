import asyncio
import time

from app.main import app
from tests.integration.test_api import URL, auth, wait_for_usage


def body(question: str, model: str = "mock", system: str | None = None) -> dict:
    messages = [{"role": "system", "content": system}] if system else []
    return {"model": model, "messages": messages + [{"role": "user", "content": question}], "temperature": 0}


async def ask(client, key: dict, question: str, **kwargs):
    return await client.post(URL, json=body(question, **kwargs), headers=auth(key["key"]))


async def test_paraphrase_returns_cached_answer(client, api_key):
    first = await ask(client, api_key, "what is redis", model="mock-slow")
    start = time.perf_counter()
    second = await ask(client, api_key, "what is redis exactly", model="mock-slow")

    assert first.headers["X-Cache"] == "MISS"
    assert second.headers["X-Cache"] == "SEMANTIC_HIT"
    assert 0.8 <= float(second.headers["X-Cache-Similarity"]) < 1
    assert second.json()["choices"] == first.json()["choices"]
    assert second.json()["id"] != first.json()["id"]
    assert time.perf_counter() - start < 0.2  # no 300 ms provider call

    miss, hit = await wait_for_usage(2)
    assert (miss["cache_hit"], hit["cache_hit"]) == (False, True)
    assert float(hit["cost_usd"]) == 0


async def test_different_question_is_a_miss(client, api_key):
    await ask(client, api_key, "what is redis")
    res = await ask(client, api_key, "what is postgres")  # similarity 0.67 < 0.8
    assert res.headers["X-Cache"] == "MISS"


async def test_different_system_prompt_is_a_miss(client, api_key):
    await ask(client, api_key, "what is redis", system="Answer in English.")
    res = await ask(client, api_key, "what is redis exactly", system="Answer in French.")
    assert res.headers["X-Cache"] == "MISS"


async def test_per_key_threshold_overrides_default(client, admin_headers):
    res = await client.post("/admin/keys", json={"name": "strict", "semantic_threshold": 0.95}, headers=admin_headers)
    strict = res.json()
    await ask(client, strict, "what is redis")
    res = await ask(client, strict, "what is redis exactly")  # 0.87: hit for the default 0.8, not for 0.95
    assert res.headers["X-Cache"] == "MISS"


async def test_semantic_hit_is_copied_to_exact_cache(client, api_key):
    await ask(client, api_key, "what is redis")
    assert (await ask(client, api_key, "what is redis exactly")).headers["X-Cache"] == "SEMANTIC_HIT"
    assert (await ask(client, api_key, "what is redis exactly")).headers["X-Cache"] == "HIT"


async def test_uncacheable_requests_skip_semantic_cache(client, api_key):
    no_temp = {k: v for k, v in body("what is redis").items() if k != "temperature"}
    for _ in range(2):
        res = await client.post(URL, json=no_temp, headers=auth(api_key["key"]))
        assert res.headers["X-Cache"] == "BYPASS"
    assert await app.state.db.fetchval("SELECT count(*) FROM semantic_cache") == 0


async def test_fallback_answers_are_not_stored(client, api_key):
    await ask(client, api_key, "what is redis", model="fail-then-mock")
    assert await app.state.db.fetchval("SELECT count(*) FROM semantic_cache") == 0


async def test_embedding_failure_fails_open(client, api_key, monkeypatch):
    async def broken(text):
        raise ConnectionError("embedding service down")

    monkeypatch.setattr(app.state.semantic, "embed", broken)
    res = await ask(client, api_key, "what is redis")
    assert res.status_code == 200
    assert res.headers["X-Cache"] == "MISS"


async def test_slow_embedding_fails_open_quickly(client, api_key, monkeypatch):
    async def slow(text):
        await asyncio.sleep(2)

    monkeypatch.setattr(app.state.semantic, "embed", slow)
    start = time.perf_counter()
    res = await ask(client, api_key, "what is redis")
    assert res.status_code == 200
    assert time.perf_counter() - start < 0.5  # gave up after semantic_timeout_s (0.2 s)