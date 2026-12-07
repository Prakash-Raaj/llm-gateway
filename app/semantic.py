"""Semantic store: save prompts as vectors and find the most similar earlier prompts."""
import asyncio
import json
import logging
from dataclasses import dataclass

from app.config import EmbeddingConfig
from app.providers.base import Provider

log = logging.getLogger(__name__)


# One stored prompt and how far it is from the query
@dataclass
class Match:
    id: int
    prompt: str
    response: dict
    distance: float  # cosine distance: 0 = same meaning, 1 = unrelated, 2 = opposite

    @property
    def similarity(self) -> float:
        return 1 - self.distance


class SemanticStore:
    def __init__(self, pool, provider: Provider, cfg: EmbeddingConfig):
        self.pool = pool
        self.provider = provider
        self.cfg = cfg

    # Text -> one vector, checked against the table's size
    async def embed(self, text: str) -> list[float]:
        res = await self.provider.embed([text], self.cfg.model)
        vector = res.embeddings[0]
        if len(vector) != self.cfg.dimensions:
            raise ValueError(f"{self.cfg.model} returned {len(vector)} dimensions, expected {self.cfg.dimensions}")
        return vector

    # Save the prompt with its response (embeds it unless a vector is given); returns the new row id
    async def insert(
        self, model: str, prompt: str, response: dict, context: str = "", vector: list[float] | None = None
    ) -> int:
        vector = vector or await self.embed(prompt)
        return await self.pool.fetchval(
            """INSERT INTO semantic_cache (model, context, prompt, embedding, response)
               VALUES ($1, $2, $3, $4, $5) RETURNING id""",
            model, context, prompt, vector, json.dumps(response),
        )

    # The k stored prompts for this model and context closest in meaning to `prompt`, closest first
    async def nearest(
        self, model: str, prompt: str, k: int = 5, context: str = "", vector: list[float] | None = None
    ) -> list[Match]:
        vector = vector or await self.embed(prompt)
        rows = await self.pool.fetch(
            """
            SELECT id, prompt, response, embedding <=> $3 AS distance
            FROM semantic_cache
            WHERE model = $1 AND context = $2
            ORDER BY embedding <=> $3
            LIMIT $4
            """,
            model, context, vector, k,
        )
        return [Match(r["id"], r["prompt"], json.loads(r["response"]), r["distance"]) for r in rows]

    # Closest match if similar enough, plus the question's vector for saving later; never raises (errors = miss)
    async def lookup(
        self, model: str, context: str, question: str, threshold: float, timeout_s: float
    ) -> tuple[Match | None, list[float] | None]:
        try:
            async with asyncio.timeout(timeout_s):
                vector = await self.embed(question)
                matches = await self.nearest(model, question, k=1, context=context, vector=vector)
        except Exception:
            log.exception("Semantic cache lookup failed; treating as a miss")
            return None, None
        best = matches[0] if matches and matches[0].similarity >= threshold else None
        return best, vector

    # Load the embedding model before the first request (a cold Ollama load takes seconds); never raises
    async def warm_up(self, timeout_s: float = 30) -> None:
        try:
            async with asyncio.timeout(timeout_s):
                await self.embed("warm-up")
        except Exception:
            log.warning("Embedding warm-up failed; early semantic lookups may miss", exc_info=True)


    # Store an answer for future lookups; never raises (a failed save only costs a future hit)
    async def save(self, model: str, context: str, question: str, response: dict, vector: list[float]) -> None:
        try:
            await self.insert(model, question, response, context=context, vector=vector)
        except Exception:
            log.exception("Could not save to semantic cache")