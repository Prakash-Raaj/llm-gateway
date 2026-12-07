"""Semantic store: save prompts as vectors and find the most similar earlier prompts."""
import json
from dataclasses import dataclass

from app.config import EmbeddingConfig
from app.providers.base import Provider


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

    # Embed the prompt and save it with its response; returns the new row id
    async def insert(self, model: str, prompt: str, response: dict) -> int:
        vector = await self.embed(prompt)
        return await self.pool.fetchval(
            "INSERT INTO semantic_cache (model, prompt, embedding, response) VALUES ($1, $2, $3, $4) RETURNING id",
            model, prompt, vector, json.dumps(response),
        )

    
    # The k stored prompts for this model closest in meaning to `prompt`, closest first
    async def nearest(self, model: str, prompt: str, k: int = 5) -> list[Match]:
        vector = await self.embed(prompt)
        rows = await self.pool.fetch(
            """
            SELECT id, prompt, response, embedding <=> $2 AS distance
            FROM semantic_cache
            WHERE model = $1
            ORDER BY embedding <=> $2
            LIMIT $3
            """,
            model, vector, k,
        )
        return [Match(r["id"], r["prompt"], json.loads(r["response"]), r["distance"]) for r in rows]