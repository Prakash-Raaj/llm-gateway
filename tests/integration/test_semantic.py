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