import asyncio

import pytest
import redis.asyncio as redis

from app.cache import ResponseCache
from app.config import CacheConfig
from app.schemas.openai import ChatCompletionResponse, ChatMessage, Choice, CompletionUsage

KEY = "cache:chat:v1:test"


def reply(text: str = "hi") -> ChatCompletionResponse:
    return ChatCompletionResponse(
        model="mock-model",
        choices=[Choice(message=ChatMessage(role="assistant", content=text))],
        usage=CompletionUsage(prompt_tokens=2, completion_tokens=3, total_tokens=5),
    )


@pytest.fixture
async def redis_client(redis_url):
    client = redis.from_url(redis_url, decode_responses=True)
    await client.flushdb()
    yield client
    await client.aclose()


async def test_miss_then_hit(redis_client):
    cache = ResponseCache(redis_client, CacheConfig())
    assert await cache.get(KEY) is None

    original = reply("hello")
    await cache.set(KEY, original)
    hit = await cache.get(KEY)

    assert hit.choices[0].message.content == "hello"
    assert hit.usage == original.usage
    assert hit.id != original.id  # every hit gets a fresh id


async def test_entry_expires_after_ttl(redis_client):
    cache = ResponseCache(redis_client, CacheConfig(ttl_s=1))
    await cache.set(KEY, reply())
    assert 0 < await redis_client.ttl(KEY) <= 1

    await asyncio.sleep(1.1)
    assert await cache.get(KEY) is None


async def test_disabled_cache_never_stores(redis_client):
    cache = ResponseCache(redis_client, CacheConfig(enabled=False))
    await cache.set(KEY, reply())
    assert await redis_client.exists(KEY) == 0
    assert await cache.get(KEY) is None


async def test_redis_down_fails_open():
    dead = redis.from_url("redis://localhost:1", decode_responses=True)  # nothing listens here
    cache = ResponseCache(dead, CacheConfig())
    await cache.set(KEY, reply())  # no exception
    assert await cache.get(KEY) is None
    await dead.aclose()