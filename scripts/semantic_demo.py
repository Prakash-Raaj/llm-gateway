"""Semantic demo: embed prompts with Ollama, store them in pgvector, query nearest neighbours.

Run from the project root: python -m scripts.semantic_demo
"""

import asyncio
import os
import time

from dotenv import load_dotenv

from app.config import load_config
from app.db import create_db_pool
from app.providers.registry import build_providers
from app.semantic import SemanticStore

load_dotenv()

# Runs on the Mac, so reach Postgres and Ollama via localhost instead of Docker hostnames
DB_URL = os.environ["DATABASE_URL"].replace("@postgres:", "@localhost:")
os.environ["OLLAMA_BASE_URL"] = "http://localhost:11434"

MODEL = "semantic-demo"  # own label, so the demo never touches real cache rows

STORED = [
    "What is Redis?",
    "How do I create an index in PostgreSQL?",
    "Explain the difference between TCP and UDP.",
    "What is a circuit breaker in microservices?",
    "How do I bake a chocolate cake?",
    "What is the capital of France?",
]

QUERIES = [
    "Can you explain what Redis is?",           # paraphrase of a stored prompt
    "Which city is France's capital?",          # paraphrase, different words
    "How does the circuit breaker pattern work?",
    "Best way to learn the guitar?",            # nothing similar stored
]


async def main():
    cfg = load_config()
    emb = cfg.embeddings
    pool = await create_db_pool(DB_URL, emb.dimensions)
    store = SemanticStore(pool, build_providers(cfg)[emb.provider], emb)
    try:
        start = time.perf_counter()
        for prompt in STORED:
            await store.insert(MODEL, prompt, {"answer": f"(cached answer to: {prompt})"})
        print(f"Inserted {len(STORED)} prompts in {(time.perf_counter() - start) * 1000:.0f} ms\n")

        for query in QUERIES:
            start = time.perf_counter()
            matches = await store.nearest(MODEL, query, k=3)
            ms = (time.perf_counter() - start) * 1000
            print(f"{query!r}  ({ms:.0f} ms: embed + search)")
            for m in matches:
                print(f"   {m.similarity:.3f}  {m.prompt}")
            print()
    finally:
        await pool.execute("DELETE FROM semantic_cache WHERE model = $1", MODEL)
        await pool.close()


asyncio.run(main())