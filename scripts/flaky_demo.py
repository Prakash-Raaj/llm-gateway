"""Watch retries live: send requests to a 30%-flaky mock and print each result."""

import os
import time

import httpx
from dotenv import load_dotenv

load_dotenv()

HEADERS = {"Authorization": f"Bearer {os.environ['GATEWAY_API_KEY']}"}
BODY = {"model": "mock-flaky", "messages": [{"role": "user", "content": "hi"}]}

ok = 0
with httpx.Client(base_url="http://localhost:8000", timeout=30) as client:
    for i in range(1, 21):
        start = time.perf_counter()
        r = client.post("/v1/chat/completions", json=BODY, headers=HEADERS)
        ms = (time.perf_counter() - start) * 1000
        ok += r.status_code == 200
        print(f"request {i:2}: {r.status_code}  {ms:5.0f} ms")

print(f"\n{ok}/20 succeeded")