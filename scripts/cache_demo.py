"""Cache demo: send the same temperature-0 request several times; the first is a MISS, the rest are HITs."""

import asyncio
import os
import statistics
import sys
import time
import uuid

import httpx
from dotenv import load_dotenv

load_dotenv()

BASE_URL = "http://localhost:8000"
ADMIN = {"Authorization": f"Bearer {os.environ['ADMIN_API_KEY']}"}
MODEL = sys.argv[1] if len(sys.argv) > 1 else "mock"  # e.g. `python scripts/cache_demo.py llama3.2`
REPEATS = 10


async def main():
    # A unique prompt, so the first request is a guaranteed miss on every run
    prompt = f"In one short sentence, what is a cache? (run {uuid.uuid4().hex[:8]})"
    body = {"model": MODEL, "messages": [{"role": "user", "content": prompt}], "temperature": 0}

    async with httpx.AsyncClient(base_url=BASE_URL, timeout=120) as client:
        res = await client.post("/admin/keys", json={"name": "cache-demo"}, headers=ADMIN)
        res.raise_for_status()
        key = res.json()
        headers = {"Authorization": f"Bearer {key['key']}"}

        results = []
        try:
            for _ in range(REPEATS):
                start = time.perf_counter()
                r = await client.post("/v1/chat/completions", json=body, headers=headers)
                r.raise_for_status()
                results.append((r.headers["X-Cache"], (time.perf_counter() - start) * 1000, r.json()))
        finally:
            await client.delete(f"/admin/keys/{key['id']}", headers=ADMIN)

    for i, (cache, ms, _) in enumerate(results, 1):
        print(f"  #{i:<2} X-Cache: {cache:<6} {ms:8.1f} ms")

    miss_ms = results[0][1]
    hit_ms = [ms for cache, ms, _ in results if cache == "HIT"]
    same = all(data["choices"] == results[0][2]["choices"] for _, _, data in results)
    print(f"\nModel: {MODEL}")
    print(f"Answer: {results[0][2]['choices'][0]['message']['content']!r}")
    if hit_ms:
        print(f"Miss: {miss_ms:.0f} ms | hits: median {statistics.median(hit_ms):.1f} ms "
              f"({miss_ms / statistics.median(hit_ms):.0f}x faster)")

    passed = results[0][0] == "MISS" and len(hit_ms) == REPEATS - 1 and same
    print("PASS ✅" if passed else "FAIL ❌")
    sql = f"SELECT cache_hit, latency_ms, cost_usd FROM usage_logs WHERE api_key_id = {key['id']} ORDER BY id"
    psql = f"docker compose exec postgres psql -U {os.environ['POSTGRES_USER']} -d {os.environ['POSTGRES_DB']}"
    print(f'\nCheck the log:\n{psql} -c "{sql}"')


asyncio.run(main())