"""Chaos test: a provider dies in the middle of steady traffic. How many requests still succeed?"""

import asyncio
import statistics
import time
from dataclasses import dataclass

from app.config import BreakerConfig
from app.main import app

URL = "/v1/chat/completions"
BODY = {"model": "chaos", "messages": [{"role": "user", "content": "hi"}]}
CLIENTS = 10          # requests in flight at the same time
DURATION = 4.0        # seconds of traffic
OUTAGE = (1.0, 3.0)   # the primary is dead (hangs) between these two times


@dataclass
class Result:
    started: float  # seconds after the test began
    status: int
    latency: float  # seconds


@dataclass
class Stats:
    total: int
    success_pct: float
    outage_requests: int
    outage_success_pct: float
    outage_p50_ms: float
    outage_p95_ms: float
    primary_calls_in_outage: int


async def run_chaos(client, admin_headers, monkeypatch) -> tuple[list[Result], list[float]]:
    # A key with huge limits, so our own rate limiter doesn't get in the way
    res = await client.post(
        "/admin/keys",
        json={"name": "chaos", "rpm_limit": 1_000_000, "tpm_limit": 100_000_000},
        headers=admin_headers,
    )
    headers = {"Authorization": f"Bearer {res.json()['key']}"}

    primary = app.state.providers["chaos-primary"]
    healthy_latency = primary.latency_ms
    results: list[Result] = []
    primary_calls: list[float] = []  # when each call reached the primary
    t0 = time.perf_counter()

    # Record every call that reaches the primary, to see how much the breaker spares it
    real_chat = primary.chat

    async def counting_chat(req):
        primary_calls.append(time.perf_counter() - t0)
        return await real_chat(req)

    monkeypatch.setattr(primary, "chat", counting_chat)

    # One client: send requests back to back until time is up
    async def client_loop():
        while (started := time.perf_counter() - t0) < DURATION:
            r = await client.post(URL, json=BODY, headers=headers)
            results.append(Result(started, r.status_code, time.perf_counter() - t0 - started))

    # The chaos: kill the primary mid-traffic (it hangs until its timeout), then bring it back
    async def kill_primary():
        await asyncio.sleep(OUTAGE[0])
        primary.latency_ms = 60_000
        await asyncio.sleep(OUTAGE[1] - OUTAGE[0])
        primary.latency_ms = healthy_latency

    await asyncio.gather(kill_primary(), *[client_loop() for _ in range(CLIENTS)])
    return results, primary_calls


def summarize(title: str, results: list[Result], primary_calls: list[float]) -> Stats:
    def success_pct(rs):
        return 100 * sum(r.status == 200 for r in rs) / len(rs)

    in_outage = [r for r in results if OUTAGE[0] <= r.started < OUTAGE[1]]
    cuts = statistics.quantiles([r.latency for r in in_outage], n=100)  # 99 cut points
    stats = Stats(
        total=len(results),
        success_pct=success_pct(results),
        outage_requests=len(in_outage),
        outage_success_pct=success_pct(in_outage),
        outage_p50_ms=cuts[49] * 1000,
        outage_p95_ms=cuts[94] * 1000,
        primary_calls_in_outage=sum(OUTAGE[0] <= t < OUTAGE[1] for t in primary_calls),
    )
    print(
        f"\n=== Chaos test {title}: {CLIENTS} clients, {DURATION:.0f} s, "
        f"primary dead from {OUTAGE[0]:.0f} s to {OUTAGE[1]:.0f} s ===\n"
        f"  requests:              {stats.total}\n"
        f"  success:               {stats.success_pct:.2f}%\n"
        f"  during the outage:     {stats.outage_requests} requests, {stats.outage_success_pct:.2f}% success\n"
        f"  latency in outage:     p50 {stats.outage_p50_ms:.0f} ms, p95 {stats.outage_p95_ms:.0f} ms\n"
        f"  calls to dead primary: {stats.primary_calls_in_outage}"
    )
    return stats


async def test_chaos_with_circuit_breaker(client, admin_headers, monkeypatch):
    results, primary_calls = await run_chaos(client, admin_headers, monkeypatch)
    stats = summarize("WITH circuit breaker", results, primary_calls)

    assert stats.success_pct >= 99.0
    assert stats.outage_p50_ms < 100  # most requests skip the dead primary instead of waiting on it


async def test_chaos_without_circuit_breaker(client, admin_headers, monkeypatch):
    monkeypatch.setattr(app.state.breaker, "cfg", BreakerConfig(failure_threshold=1_000_000))  # never opens
    results, primary_calls = await run_chaos(client, admin_headers, monkeypatch)
    stats = summarize("WITHOUT circuit breaker", results, primary_calls)

    assert stats.success_pct >= 99.0  # fallbacks still rescue every request...
    assert stats.outage_p50_ms > 500  # ...but each one first waits 3 x 0.2 s for the dead primary