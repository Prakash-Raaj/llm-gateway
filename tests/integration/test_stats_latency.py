from datetime import UTC, datetime, timedelta


async def get_latency(client, headers, **params):
    res = await client.get("/admin/stats/latency", params=params, headers=headers)
    assert res.status_code == 200, res.text
    return res.json()


def percentiles(stats):
    return stats["p50_ms"], stats["p95_ms"], stats["p99_ms"], stats["max_ms"]


async def test_no_traffic_means_no_numbers(client, admin_headers):
    report = await get_latency(client, admin_headers)
    assert report == {"provider": None, "cache": None, "by_model": []}


async def test_percentiles_of_1_to_100(client, admin_headers, insert_usage):
    for ms in range(1, 101):
        await insert_usage(latency_ms=ms)
    stats = (await get_latency(client, admin_headers))["provider"]
    assert stats["requests"] == 100
    assert percentiles(stats) == (50, 95, 99, 100)  # percentile_disc returns real observed values
    assert stats["avg_ms"] == 50.5


async def test_average_hides_the_tail(client, admin_headers, insert_usage):
    for _ in range(98):
        await insert_usage(latency_ms=100)
    for _ in range(2):
        await insert_usage(latency_ms=5000)
    stats = (await get_latency(client, admin_headers))["provider"]
    assert stats["avg_ms"] == 198.0                          # "about 200 ms" describes no real request
    assert percentiles(stats) == (100, 100, 5000, 5000)      # typical is 100 ms; 1 in 50 waits 5 s


async def test_errors_are_excluded(client, admin_headers, insert_usage):
    await insert_usage(latency_ms=200)
    await insert_usage(latency_ms=30_000, status_code=504, error="timeout")
    await insert_usage(latency_ms=1, status_code=401, error="bad key")
    stats = (await get_latency(client, admin_headers))["provider"]
    assert stats["requests"] == 1 and stats["max_ms"] == 200


async def test_cache_hits_reported_separately(client, admin_headers, insert_usage):
    for ms in (800, 900, 1000):
        await insert_usage(latency_ms=ms)
    for ms in (5, 10, 15):
        await insert_usage(latency_ms=ms, cache_hit=True)

    report = await get_latency(client, admin_headers)
    assert report["provider"]["p50_ms"] == 900   # cache hits don't drag provider latency down
    assert report["cache"]["p50_ms"] == 10
    assert [m["requests"] for m in report["by_model"]] == [3]  # no per-model rows for cache hits


async def test_grouped_by_served_model_slowest_first(client, admin_headers, insert_usage):
    for ms in (100, 120, 140):
        await insert_usage(provider="groq", provider_model="llama-3.1-8b", latency_ms=ms)
    for ms in (900, 1100, 1300):
        await insert_usage(provider="ollama", provider_model="llama3.2", latency_ms=ms)

    by_model = (await get_latency(client, admin_headers))["by_model"]
    assert [m["provider"] for m in by_model] == ["ollama", "groq"]
    assert percentiles(by_model[0]) == (1100, 1300, 1300, 1300)
    assert percentiles(by_model[1]) == (120, 140, 140, 140)


async def test_hours_window_applies(client, admin_headers, insert_usage):
    now = datetime.now(UTC)
    await insert_usage(created_at=now - timedelta(hours=1), latency_ms=100)
    await insert_usage(created_at=now - timedelta(hours=30), latency_ms=9000)
    assert (await get_latency(client, admin_headers, hours=24))["provider"]["max_ms"] == 100
    assert (await get_latency(client, admin_headers, hours=48))["provider"]["max_ms"] == 9000


async def test_latency_requires_admin(client, api_key):
    res = await client.get("/admin/stats/latency", headers={"Authorization": f"Bearer {api_key['key']}"})
    assert res.status_code == 401