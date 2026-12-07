import math

import httpx
import pytest

from app.providers.base import BadRequestError, ProviderUnavailableError
from app.providers.mock import MockProvider
from app.providers.ollama import OllamaProvider


# Cosine similarity of two vectors (1 = same direction, 0 = unrelated)
def cosine(a: list[float], b: list[float]) -> float:
    dot = sum(x * y for x, y in zip(a, b, strict=True))
    return dot / (math.sqrt(sum(x * x for x in a)) * math.sqrt(sum(y * y for y in b)))


# An Ollama provider whose HTTP calls go to `handler` instead of the network
def ollama_with(handler) -> OllamaProvider:
    p = OllamaProvider("http://ollama.test", timeout_s=5)
    p.client = httpx.AsyncClient(base_url="http://ollama.test", transport=httpx.MockTransport(handler))
    return p


async def test_ollama_embed_sends_batch_and_parses_vectors():
    seen = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["path"] = request.url.path
        seen["body"] = request.read()
        return httpx.Response(200, json={
            "model": "nomic-embed-text",
            "embeddings": [[0.1, 0.2], [0.3, 0.4]],
            "prompt_eval_count": 6,
        })

    res = await ollama_with(handler).embed(["hello", "world"], "nomic-embed-text")
    assert seen["path"] == "/api/embed"
    assert b'"input":["hello","world"]' in seen["body"].replace(b" ", b"")
    assert res.embeddings == [[0.1, 0.2], [0.3, 0.4]]
    assert res.usage.input_tokens == 6
    assert b'"keep_alive":-1' in seen["body"].replace(b" ", b"")  # model stays loaded


async def test_ollama_embed_unknown_model_is_bad_request():
    p = ollama_with(lambda r: httpx.Response(404, json={"error": "model not found"}))
    with pytest.raises(BadRequestError):
        await p.embed(["hi"], "no-such-model")


async def test_ollama_embed_unreachable_is_unavailable():
    def handler(request):
        raise httpx.ConnectError("connection refused")

    with pytest.raises(ProviderUnavailableError):
        await ollama_with(handler).embed(["hi"], "nomic-embed-text")


async def test_mock_embed_shape_and_unit_length():
    res = await MockProvider().embed(["what is redis", "hello"], "fake")
    assert len(res.embeddings) == 2
    assert all(len(v) == 768 for v in res.embeddings)
    assert all(math.isclose(sum(x * x for x in v), 1.0) for v in res.embeddings)


async def test_mock_embed_is_deterministic():
    a = (await MockProvider().embed(["what is redis"], "fake")).embeddings[0]
    b = (await MockProvider().embed(["what is redis"], "fake")).embeddings[0]
    assert a == b


async def test_mock_embed_similar_texts_are_closer():
    [q, near, far] = (await MockProvider().embed(
        ["what is redis", "what is redis used for", "bake a chocolate cake"], "fake"
    )).embeddings
    assert cosine(q, near) > cosine(q, far)
