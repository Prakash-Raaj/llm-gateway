import asyncio
import time

import pytest

from app.main import app

ANSWER = {"choices": [{"message": {"role": "assistant", "content": "an in-memory store"}}]}


@pytest.fixture
def store(client):
    return app.state.semantic


async def test_insert_saves_prompt_vector_and_response(store):
    row_id = await store.insert("mock", "what is redis", ANSWER)
    row = await app.state.db.fetchrow("SELECT * FROM semantic_cache WHERE id = $1", row_id)
    assert row["model"] == "mock"
    assert row["prompt"] == "what is redis"
    assert len(row["embedding"].to_list()) == 768
    assert row["created_at"] is not None


async def test_same_prompt_is_distance_zero_and_returns_response(store):
    await store.insert("mock", "what is redis", ANSWER)
    [match] = await store.nearest("mock", "what is redis", k=1)
    assert match.distance == pytest.approx(0, abs=1e-6)
    assert match.similarity == pytest.approx(1, abs=1e-6)
    assert match.response == ANSWER


async def test_nearest_orders_by_meaning(store):
    for prompt in ["bake a chocolate cake", "what is redis used for", "what is postgres"]:
        await store.insert("mock", prompt, {"prompt": prompt})
    matches = await store.nearest("mock", "what is redis", k=3)
    assert [m.prompt for m in matches] == ["what is redis used for", "what is postgres", "bake a chocolate cake"]
    assert matches[0].distance < matches[1].distance < matches[2].distance


async def test_nearest_only_searches_the_same_model(store):
    await store.insert("other-model", "what is redis", ANSWER)
    assert await store.nearest("mock", "what is redis") == []


async def test_nearest_returns_at_most_k(store):
    for i in range(5):
        await store.insert("mock", f"prompt number {i}", ANSWER)
    assert len(await store.nearest("mock", "prompt number 0", k=2)) == 2


async def test_wrong_vector_size_from_provider_is_rejected(store, monkeypatch):
    monkeypatch.setattr(store.provider, "embed_dim", 16)
    with pytest.raises(ValueError, match="returned 16 dimensions, expected 768"):
        await store.insert("mock", "what is redis", ANSWER)


# --- context and lookup (semantic cache) ---

async def test_nearest_only_searches_the_same_context(store):
    await store.insert("mock", "what is redis", ANSWER, context="system-prompt-a")
    assert await store.nearest("mock", "what is redis", context="system-prompt-b") == []
    assert len(await store.nearest("mock", "what is redis", context="system-prompt-a")) == 1


async def test_given_vector_is_used_instead_of_embedding(store, monkeypatch):
    vector = await store.embed("what is redis")

    async def no_embedding(text):
        raise AssertionError("should not embed again")

    monkeypatch.setattr(store, "embed", no_embedding)
    await store.insert("mock", "what is redis", ANSWER, vector=vector)
    [match] = await store.nearest("mock", "what is redis", vector=vector)
    assert match.prompt == "what is redis"


async def test_lookup_hits_at_or_above_threshold(store):
    await store.insert("mock", "what is redis", ANSWER)
    match, vector = await store.lookup("mock", "", "what is redis exactly", threshold=0.8, timeout_s=1)
    assert match is not None and match.similarity >= 0.8
    assert len(vector) == 768


async def test_lookup_below_threshold_is_a_miss_but_returns_vector(store):
    await store.insert("mock", "what is redis", ANSWER)
    match, vector = await store.lookup("mock", "", "what is redis exactly", threshold=0.95, timeout_s=1)
    assert match is None
    assert vector is not None  # so the gateway can save the new answer without embedding again


async def test_lookup_fails_open_on_errors(store, monkeypatch):
    async def broken(text):
        raise ConnectionError("embedding service down")

    monkeypatch.setattr(store, "embed", broken)
    assert await store.lookup("mock", "", "what is redis", threshold=0.8, timeout_s=1) == (None, None)


async def test_lookup_fails_open_on_timeout(store, monkeypatch):
    async def slow(text):
        await asyncio.sleep(1)

    monkeypatch.setattr(store, "embed", slow)
    start = time.perf_counter()
    assert await store.lookup("mock", "", "what is redis", threshold=0.8, timeout_s=0.1) == (None, None)
    assert time.perf_counter() - start < 0.5


async def test_connections_use_iterative_index_scans(client):
    assert await app.state.db.fetchval("SHOW hnsw.iterative_scan") == "strict_order"


async def test_warm_up_embeds_once(store, monkeypatch):
    calls = []

    async def record(text):
        calls.append(text)
        return [0.0] * 768

    monkeypatch.setattr(store, "embed", record)
    await store.warm_up()
    assert len(calls) == 1


async def test_warm_up_fails_open(store, monkeypatch):
    async def broken(text):
        raise ConnectionError("Ollama is not running")

    monkeypatch.setattr(store, "embed", broken)
    await store.warm_up()  # logs a warning, does not raise
