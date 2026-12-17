import asyncio
from datetime import UTC, datetime, timedelta

from app.main import app
from tests.integration.test_api import BODY, URL, auth, wait_for_usage


# provider_errors rows are written in the background too, so poll until they appear
async def wait_for_errors(expected: int):
    for _ in range(50):
        rows = await app.state.db.fetch("SELECT * FROM provider_errors ORDER BY id")
        if len(rows) >= expected:
            return rows
        await asyncio.sleep(0.05)
    raise AssertionError(f"expected {expected} provider_errors rows, found {len(rows)}")


async def get_errors(client, headers, **params):
    res = await client.get("/admin/stats/errors", params=params, headers=headers)
    assert res.status_code == 200, res.text
    return res.json()


# --- What the gateway logs ---

async def test_rescued_failures_are_logged(client, api_key):
    res = await client.post(URL, json={**BODY, "model": "fail-then-mock"}, headers=auth(api_key["key"]))
    assert res.status_code == 200  # the client never notices

    rows = await wait_for_errors(3)
    assert [(r["provider"], r["error_type"]) for r in rows] == [("mock-fail", "RateLimitError")] * 3  # 3 attempts
    assert all(r["model"] == "fail-then-mock" and r["api_key_id"] == api_key["id"] for r in rows)
    [usage] = await wait_for_usage(1)
    assert (usage["status_code"], usage["fallback"]) == (200, True)


async def test_each_provider_in_a_failed_chain_is_logged(client, api_key):
    res = await client.post(URL, json={**BODY, "model": "all-fail"}, headers=auth(api_key["key"]))
    assert res.status_code == 502
    rows = await wait_for_errors(4)
    # mock-fail: 3 retried rate limits; mock-auth: 1 attempt (auth errors aren't retried)
    assert [r["error_type"] for r in rows] == ["RateLimitError"] * 3 + ["ProviderAuthError"]


async def test_circuit_open_skip_is_logged(client, api_key):
    for _ in range(4):  # the test breaker opens after 3 failed requests
        res = await client.post(URL, json={**BODY, "model": "fail-then-mock"}, headers=auth(api_key["key"]))
        assert res.status_code == 200
    rows = await wait_for_errors(10)
    assert [r["error_type"] for r in rows].count("CircuitOpenError") == 1


async def test_successful_requests_log_no_errors(client, api_key):
    res = await client.post(URL, json=BODY, headers=auth(api_key["key"]))
    assert res.status_code == 200
    await wait_for_usage(1)
    await asyncio.sleep(0.1)
    assert await app.state.db.fetchval("SELECT count(*) FROM provider_errors") == 0


# --- The stats endpoint ---

async def test_no_traffic(client, admin_headers):
    report = await get_errors(client, admin_headers)
    assert report["summary"] == {"requests": 0, "errors": 0, "error_rate": None, "fallback_served": 0}
    assert report["client_errors"] == [] and report["providers"] == []


async def test_summary_and_client_errors(client, admin_headers, insert_usage):
    now = datetime.now(UTC)
    await insert_usage()
    await insert_usage(fallback=True)
    await insert_usage(provider="groq", status_code=503, error="old", created_at=now - timedelta(minutes=5))
    await insert_usage(provider="groq", status_code=503, error="newest", created_at=now)
    await insert_usage(provider=None, status_code=404, error="unknown model")

    report = await get_errors(client, admin_headers)
    assert report["summary"] == {"requests": 5, "errors": 3, "error_rate": 0.6, "fallback_served": 1}
    assert report["client_errors"] == [
        {"provider": "groq", "status_code": 503, "count": 2, "last_error": "newest"},
        {"provider": None, "status_code": 404, "count": 1, "last_error": "unknown model"},
    ]


async def test_provider_health_counts_rescued_failures(client, admin_headers, insert_usage, insert_provider_error):
    # Clients saw 100% success, but groq failed 3 of its 4 calls (gemini rescued them)
    await insert_usage(provider="groq")
    for _ in range(3):
        await insert_usage(provider="gemini", fallback=True)
    for err in ["RateLimitError", "RateLimitError", "ProviderTimeoutError"]:
        await insert_provider_error(provider="groq", error_type=err)
    await insert_provider_error(provider="groq", error_type="CircuitOpenError")

    report = await get_errors(client, admin_headers)
    assert report["summary"]["errors"] == 0
    groq, gemini = report["providers"]
    assert groq == {
        "provider": "groq", "successful_calls": 1, "failed_calls": 3, "failure_rate": 0.75, "circuit_open_skips": 1,
        "failures_by_type": {"RateLimitError": 2, "ProviderTimeoutError": 1, "CircuitOpenError": 1},
    }
    assert (gemini["successful_calls"], gemini["failed_calls"], gemini["failure_rate"]) == (3, 0, 0.0)


async def test_cache_hits_are_not_provider_calls(client, admin_headers, insert_usage):
    await insert_usage(provider="groq", cache_hit=True, cache_status="HIT")
    report = await get_errors(client, admin_headers)
    assert report["summary"]["requests"] == 1
    assert report["providers"] == []


async def test_only_skipped_means_no_failure_rate(client, admin_headers, insert_provider_error):
    await insert_provider_error(provider="groq", error_type="CircuitOpenError")
    [groq] = (await get_errors(client, admin_headers))["providers"]
    assert (groq["failed_calls"], groq["circuit_open_skips"], groq["failure_rate"]) == (0, 1, None)


async def test_hours_window_applies(client, admin_headers, insert_usage, insert_provider_error):
    old = datetime.now(UTC) - timedelta(hours=30)
    await insert_usage(status_code=503, created_at=old)
    await insert_provider_error(created_at=old)
    report = await get_errors(client, admin_headers, hours=24)
    assert report["summary"]["requests"] == 0 and report["providers"] == []
    assert (await get_errors(client, admin_headers, hours=48))["summary"]["errors"] == 1


async def test_errors_require_admin(client, api_key):
    res = await client.get("/admin/stats/errors", headers=auth(api_key["key"]))
    assert res.status_code == 401
