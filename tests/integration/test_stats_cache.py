from datetime import UTC, datetime, timedelta

from tests.integration.test_api import URL, auth, wait_for_usage


async def get_cache(client, headers, **params):
    res = await client.get("/admin/stats/cache", params=params, headers=headers)
    assert res.status_code == 200, res.text
    return res.json()


def chat(question: str, **extra) -> dict:
    return {"model": "mock", "messages": [{"role": "user", "content": question}], **extra}


# --- What the gateway logs ---

async def test_each_request_logs_its_cache_status(client, api_key):
    headers = auth(api_key["key"])
    sent = [
        chat("what is redis", temperature=0),          # MISS: cacheable, nothing stored yet
        chat("what is redis", temperature=0),          # HIT: same request word for word
        chat("what is redis exactly", temperature=0),  # SEMANTIC_HIT: same meaning
        chat("what is redis"),                         # BYPASS: default temperature isn't cacheable
        chat("what is redis", temperature=0, stream=True),  # BYPASS: streams aren't cached
    ]
    for body in sent:
        res = await client.post(URL, json=body, headers=headers)
        assert res.status_code == 200

    rows = await wait_for_usage(len(sent))
    assert [r["cache_status"] for r in rows] == ["MISS", "HIT", "SEMANTIC_HIT", "BYPASS", "BYPASS"]
    assert [r["cache_hit"] for r in rows] == [False, True, True, False, False]


async def test_unknown_model_has_no_cache_status(client, api_key):
    res = await client.post(URL, json={**chat("hi"), "model": "nope"}, headers=auth(api_key["key"]))
    assert res.status_code == 404
    [row] = await wait_for_usage(1)
    assert row["cache_status"] is None  # ended before the cache was checked


# --- The stats endpoint ---

async def test_no_lookups_means_no_hit_rate(client, admin_headers, insert_usage):
    await insert_usage(cache_status="BYPASS")
    total = (await get_cache(client, admin_headers))["total"]
    assert (total["lookups"], total["bypassed"], total["hit_rate"]) == (0, 1, None)


async def test_hit_rate_counts_both_caches(client, admin_headers, insert_usage):
    for status in ["HIT", "SEMANTIC_HIT", "SEMANTIC_HIT", "MISS", "BYPASS", "BYPASS", "BYPASS"]:
        await insert_usage(cache_status=status, cache_hit=status.endswith("HIT"))
    total = (await get_cache(client, admin_headers))["total"]
    assert (total["exact_hits"], total["semantic_hits"], total["misses"], total["bypassed"]) == (1, 2, 1, 3)
    assert total["lookups"] == 4
    assert total["hit_rate"] == 0.75  # 3 of 4 lookups; bypassed requests don't dilute it


async def test_grouped_by_requested_model(client, admin_headers, insert_usage):
    await insert_usage(model="fast", cache_status="HIT")
    await insert_usage(model="fast", cache_status="MISS")
    await insert_usage(model="smart", cache_status="MISS")

    by_model = {m["model"]: m for m in (await get_cache(client, admin_headers))["by_model"]}
    assert by_model["fast"]["hit_rate"] == 0.5
    assert by_model["smart"]["hit_rate"] == 0.0  # looked up, never hit: 0, not None


async def test_rows_without_cache_status_are_ignored(client, admin_headers, insert_usage):
    await insert_usage(cache_status=None)  # e.g. logged before this column existed
    await insert_usage(cache_status="MISS")
    total = (await get_cache(client, admin_headers))["total"]
    assert total["lookups"] == 1 and total["bypassed"] == 0


async def test_hours_window_applies(client, admin_headers, insert_usage):
    now = datetime.now(UTC)
    await insert_usage(created_at=now - timedelta(hours=1), cache_status="HIT")
    await insert_usage(created_at=now - timedelta(hours=30), cache_status="MISS")
    assert (await get_cache(client, admin_headers, hours=24))["total"]["hit_rate"] == 1.0
    assert (await get_cache(client, admin_headers, hours=48))["total"]["hit_rate"] == 0.5


async def test_cache_stats_require_admin(client, api_key):
    res = await client.get("/admin/stats/cache", headers=auth(api_key["key"]))
    assert res.status_code == 401