from datetime import UTC, datetime, timedelta

import pytest


# Start of the hour a timestamp falls in (what date_trunc('hour', ...) returns in UTC)
def hour_of(ts: datetime) -> datetime:
    return ts.replace(minute=0, second=0, microsecond=0)


async def get_usage(client, headers, **params):
    res = await client.get("/admin/stats/usage", params=params, headers=headers)
    assert res.status_code == 200, res.text
    return [{**b, "bucket": datetime.fromisoformat(b["bucket"])} for b in res.json()]


async def test_me_accepts_admin_key(client, admin_headers):
    res = await client.get("/admin/me", headers=admin_headers)
    assert res.status_code == 200


async def test_me_rejects_missing_or_wrong_key(client):
    assert (await client.get("/admin/me")).status_code == 401
    res = await client.get("/admin/me", headers={"Authorization": "Bearer nope"})
    assert res.status_code == 401


async def test_stats_reject_gateway_api_key(client, api_key):
    res = await client.get("/admin/stats/usage", headers={"Authorization": f"Bearer {api_key['key']}"})
    assert res.status_code == 401


async def test_empty_table_returns_zero_filled_buckets(client, admin_headers):
    buckets = await get_usage(client, admin_headers, hours=24, bucket="hour")
    assert len(buckets) == 25  # partial first hour + 23 full + current hour
    assert all(b["requests"] == 0 and b["cost_usd"] == 0 for b in buckets)
    steps = {b2["bucket"] - b1["bucket"] for b1, b2 in zip(buckets, buckets[1:], strict=False)}
    assert steps == {timedelta(hours=1)}
    assert buckets[-1]["bucket"] == hour_of(datetime.now(UTC))


async def test_rows_land_in_their_hour_bucket(client, admin_headers, insert_usage):
    now = datetime.now(UTC)
    recent, older = now - timedelta(minutes=10), now - timedelta(hours=3)
    await insert_usage(created_at=recent, prompt_tokens=10, completion_tokens=5, cost_usd=0.002)
    await insert_usage(created_at=recent, prompt_tokens=20, completion_tokens=1, cost_usd=0.001)
    await insert_usage(created_at=older, prompt_tokens=7, completion_tokens=3, cost_usd=0.5)

    by_hour = {b["bucket"]: b for b in await get_usage(client, admin_headers, hours=24, bucket="hour")}
    b = by_hour[hour_of(recent)]
    assert (b["requests"], b["prompt_tokens"], b["completion_tokens"], b["cost_usd"]) == (2, 30, 6, 0.003)
    assert by_hour[hour_of(older)]["requests"] == 1
    assert by_hour[hour_of(older)]["cost_usd"] == 0.5
    assert sum(b["requests"] for b in by_hour.values()) == 3


async def test_rows_outside_window_are_excluded(client, admin_headers, insert_usage):
    now = datetime.now(UTC)
    await insert_usage(created_at=now - timedelta(minutes=5))
    await insert_usage(created_at=now - timedelta(hours=30))  # older than the 24h window
    await insert_usage(created_at=now - timedelta(hours=24, minutes=1))  # just outside, same first bucket
    buckets = await get_usage(client, admin_headers, hours=24, bucket="hour")
    assert sum(b["requests"] for b in buckets) == 1


async def test_errors_and_cache_hits_still_count_as_requests(client, admin_headers, insert_usage):
    now = datetime.now(UTC)
    await insert_usage(created_at=now, status_code=502, error="upstream down")
    await insert_usage(created_at=now, cache_hit=True)
    buckets = await get_usage(client, admin_headers, hours=1, bucket="minute")
    assert sum(b["requests"] for b in buckets) == 2


async def test_day_buckets(client, admin_headers, insert_usage):
    now = datetime.now(UTC)
    await insert_usage(created_at=now - timedelta(days=2), cost_usd=1.25)
    buckets = await get_usage(client, admin_headers, hours=24 * 7, bucket="day")
    assert len(buckets) == 8
    assert sum(b["cost_usd"] for b in buckets) == 1.25


@pytest.mark.parametrize("params", [
    {"bucket": "week"},                     # unknown bucket size
    {"hours": 0},                           # empty window
    {"hours": 24 * 31},                     # over the 30-day cap
    {"hours": 24, "bucket": "minute"},      # 1440 buckets > 1000
])
async def test_invalid_params_rejected(client, admin_headers, params):
    res = await client.get("/admin/stats/usage", params=params, headers=admin_headers)
    assert res.status_code == 422