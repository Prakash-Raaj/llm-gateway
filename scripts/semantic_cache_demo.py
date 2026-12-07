"""Semantic cache demo: a paraphrased prompt is answered from the cache instead of the model.

Run from the project root while the gateway is up: python -m scripts.semantic_cache_demo [model]
"""

import asyncio
import os
import sys
import time
import uuid

import httpx
from dotenv import load_dotenv

load_dotenv()

BASE_URL = "http://localhost:8000"
ADMIN = {"Authorization": f"Bearer {os.environ['ADMIN_API_KEY']}"}
MODEL = sys.argv[1] if len(sys.argv) > 1 else "llama3.2"

# A new system prompt per run gives a new cache context, so every run starts with empty caches
SYSTEM = f"You are a helpful assistant. Answer in at most two sentences. (demo run {uuid.uuid4().hex[:8]})"

QUESTIONS = [
    "What is Redis?",
    "Can you explain what Redis is?",      # paraphrase -> SEMANTIC_HIT
    "Can you explain what Redis is?",      # same wording again -> HIT (copied to Redis)
    "How does Redis persistence work?",    # related topic, different question -> MISS
    "What is the capital of France?",
    "Which city is France's capital?",     # paraphrase, different words -> SEMANTIC_HIT
]


async def main():
    async with httpx.AsyncClient(base_url=BASE_URL, timeout=120) as client:
        res = await client.post("/admin/keys", json={"name": "semantic-cache-demo"}, headers=ADMIN)
        res.raise_for_status()
        key = res.json()
        headers = {"Authorization": f"Bearer {key['key']}"}
        try:
            for question in QUESTIONS:
                body = {
                    "model": MODEL,
                    "temperature": 0,
                    "messages": [{"role": "system", "content": SYSTEM}, {"role": "user", "content": question}],
                }
                start = time.perf_counter()
                r = await client.post("/v1/chat/completions", json=body, headers=headers)
                r.raise_for_status()
                ms = (time.perf_counter() - start) * 1000
                cache = r.headers["X-Cache"]
                similarity = r.headers.get("X-Cache-Similarity", "")
                answer = r.json()["choices"][0]["message"]["content"].replace("\n", " ")
                print(f"{cache:<13} {similarity:>5}  {ms:>6.0f} ms  {question}")
                print(f"{'':>30}-> {answer[:90]}")
        finally:
            await client.delete(f"/admin/keys/{key['id']}", headers=ADMIN)


asyncio.run(main())