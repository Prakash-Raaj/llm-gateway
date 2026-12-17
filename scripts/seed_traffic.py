"""Send a realistic mix of traffic through the gateway so the dashboard has numbers to show.

Uses only mock models (no provider keys or cost). Creates a temporary high-limit API key with the admin key,
sends the requests, then revokes the key (its usage stays in the stats).

    python scripts/seed_traffic.py              # 200 requests
    python scripts/seed_traffic.py 500 --seed 7
"""

import argparse
import asyncio
import os
import random
from collections import Counter

import httpx
from dotenv import load_dotenv

load_dotenv()

BASE_URL = os.environ.get("GATEWAY_URL", "http://localhost:8000")
QUESTIONS = ["What is Redis?", "Explain a circuit breaker", "What is pgvector?", "Why use exponential backoff?"]
PARAPHRASES = ["What exactly is Redis?", "Explain the circuit breaker pattern", "What is pgvector used for?"]


def chat(model: str, question: str, **extra) -> dict:
    return {"model": model, "messages": [{"role": "user", "content": question}], **extra}


# (weight, description, request body); weights are relative
def scenarios(rng: random.Random) -> list[tuple[int, str, dict]]:
    return [
        (30, "normal (cache bypass)", chat("mock", f"Tell me something #{rng.randint(1, 10_000)}")),
        (25, "cacheable repeat", chat("mock", rng.choice(QUESTIONS), temperature=0)),
        (10, "paraphrase (semantic)", chat("mock", rng.choice(PARAPHRASES), temperature=0)),
        (10, "stream", chat("mock", "Stream me a story", stream=True)),
        (10, "flaky provider", chat("mock-flaky", "hi")),
        (8, "rescued by fallback", chat("mock-fallback", "hi")),
        (4, "always fails", chat("mock-fail", "hi")),
        (3, "unknown model", chat("no-such-model", "hi")),
    ]


async def send(client: httpx.AsyncClient, key: str, body: dict, sem: asyncio.Semaphore) -> tuple[int, str]:
    async with sem:
        res = await client.post("/v1/chat/completions", json=body, headers={"Authorization": f"Bearer {key}"})
        await res.aread()  # finish streams so usage is logged
        return res.status_code, res.headers.get("X-Cache", "-")


async def main(total: int, seed: int, concurrency: int) -> None:
    rng = random.Random(seed)
    admin = {"Authorization": f"Bearer {os.environ['ADMIN_API_KEY']}"}
    async with httpx.AsyncClient(base_url=BASE_URL, timeout=60) as client:
        res = await client.post("/admin/keys", headers=admin,
                                json={"name": "seed-traffic", "rpm_limit": 100_000, "tpm_limit": 100_000_000})
        res.raise_for_status()
        key = res.json()
        try:
            picks = []
            for _ in range(total):
                options = scenarios(rng)
                picks.append(rng.choices(options, weights=[w for w, _, _ in options])[0])
            sem = asyncio.Semaphore(concurrency)
            results = await asyncio.gather(*(send(client, key["key"], body, sem) for _, _, body in picks))
        finally:
            await client.delete(f"/admin/keys/{key['id']}", headers=admin)

    by_scenario = Counter((name, status) for (_, name, _), (status, _) in zip(picks, results, strict=True))
    print(f"Sent {total} requests to {BASE_URL} with key {key['key'][:10]}... (now revoked)\n")
    for (name, status), n in sorted(by_scenario.items()):
        print(f"  {name:24} {status}  x{n}")
    print("\nX-Cache:", dict(Counter(cache for _, cache in results)))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("total", nargs="?", type=int, default=200)
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--concurrency", type=int, default=10)
    args = parser.parse_args()
    asyncio.run(main(args.total, args.seed, args.concurrency))
