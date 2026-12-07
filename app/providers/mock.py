"""Fake provider for tests: no network, configurable latency and errors."""

import asyncio
import hashlib
import math
import random
from collections.abc import AsyncIterator

from app.providers.base import (
    BadRequestError,
    ChatRequest,
    ChatResponse,
    EmbedResponse,
    Provider,
    ProviderAuthError,
    ProviderError,
    ProviderUnavailableError,
    RateLimitError,
    StreamChunk,
    Usage,
)

# Map the `error` setting to the real error class
ERRORS: dict[str, type[ProviderError]] = {
    "rate_limit": RateLimitError,
    "unavailable": ProviderUnavailableError,
    "bad_request": BadRequestError,
    "auth": ProviderAuthError
}


class MockProvider(Provider):
    supports_embeddings=True

    def __init__(
            self,
            name: str = "mock",
            latency_ms:int = 0,
            error_rate:float = 0.0,
            error: str = "rate_limit",
            reply: str = "Hello from the mock provider",
            seed: int | None = None,
            embed_dim: int = 768
            ):

        self.name = name
        self.latency_ms = latency_ms
        self.error_rate = error_rate
        self.error = ERRORS[error]
        self.reply = reply
        self.random = random.Random(seed)
        self.embed_dim = embed_dim

    # Sleep like a real provider, then maybe fail
    async def _simulate(self) -> None:
        await asyncio.sleep(self.latency_ms / 1000)
        if self.random.random() < self.error_rate:
            raise self.error(f"mock {self.name} failure")

    # Fake token count: 1 word = 1 token
    def _usage(self, req: ChatRequest) -> Usage:
        prompt_words = sum(len(m.content.split()) for m in req.messages)
        return Usage(input_tokens=prompt_words, output_tokens=len(self.reply.split()))

    async def chat(self, req: ChatRequest) -> ChatResponse:
        await self._simulate()
        return ChatResponse(
            content=self.reply, model=req.model, provider=self.name, usage=self._usage(req)
        )



    # Yield the reply word by word, then a final chunk with finish_reason + usage
    async def stream(self, req: ChatRequest) -> AsyncIterator[StreamChunk]:
        await self._simulate()
        for i, word in enumerate(self.reply.split()):
            yield StreamChunk(delta=word if i == 0 else " " + word)
        yield StreamChunk(delta="", finish_reason="stop", usage=self._usage(req))

    # Fake embedding: each word adds 1 to a bucket picked by its hash; texts sharing words point the same way
    def _vector(self, text: str) -> list[float]:
        v = [0.0] * self.embed_dim
        for word in text.lower().split():
            bucket = int(hashlib.md5(word.encode()).hexdigest(), 16) % self.embed_dim
            v[bucket] += 1.0
        norm = math.sqrt(sum(x * x for x in v)) or 1.0
        return [x / norm for x in v]

    async def embed(self, texts: list[str], model: str) -> EmbedResponse:
        await self._simulate()
        return EmbedResponse(
            embeddings=[self._vector(t) for t in texts],
            model=model,
            usage=Usage(input_tokens=sum(len(t.split()) for t in texts)),
        )