import asyncio
import json
import time

import pytest

from app.config import BreakerConfig, RetryConfig
from app.main import app
from app.providers.base import BadRequestError, ProviderUnavailableError, RateLimitError

URL = "/v1/chat/completions"
BODY = {"model": "mock", "messages": [{"role": "user", "content": "Say hello"}]}


def auth(key: str) -> dict:
    return {"Authorization": f"Bearer {key}"}


# Usage rows are written in the background, so poll briefly until they appear
async def wait_for_usage(expected: int = 1):
    for _ in range(50):
        rows = await app.state.db.fetch("SELECT * FROM usage_logs ORDER BY id")
        if len(rows) >= expected:
            return rows
        await asyncio.sleep(0.05)
    raise AssertionError(f"expected {expected} usage rows, found {len(rows)}")


# --- Auth ---

async def test_missing_key_returns_401(client):
    res = await client.post(URL, json=BODY)
    assert res.status_code == 401


async def test_invalid_key_returns_401(client):
    res = await client.post(URL, json=BODY, headers=auth("gw_not_a_real_key"))
    assert res.status_code == 401

async def test_revoked_key_returns_401(client, api_key, admin_headers):
    res = await client.delete(f"/admin/keys/{api_key['id']}", headers=admin_headers)
    assert res.status_code == 200

    res = await client.post(URL, json=BODY, headers=auth(api_key["key"]))
    assert res.status_code == 401

async def test_normal_key_cannot_use_admin(client, api_key):
    res = await client.get("/admin/keys", headers=auth(api_key["key"]))
    assert res.status_code == 401


# --- Chat ---

async def test_chat_returns_openai_format_and_logs_usage(client, api_key):
    res = await client.post(URL, json=BODY, headers=auth(api_key["key"]))


    assert res.status_code == 200
    data = res.json()
    assert data["object"] == "chat.completion"
    assert data["choices"][0]["message"]["content"] == "hello from mock"
    assert data["usage"] == {"prompt_tokens": 2, "completion_tokens": 3, "total_tokens": 5}

    [row] = await wait_for_usage()

    assert row["api_key_id"] == api_key["id"]
    assert row["provider"] == "mock"
    assert row["status_code"] == 200
    assert row["stream"] is False
    assert float(row["cost_usd"]) == pytest.approx((2 * 1.0 + 3 * 2.0) / 1_000_000)


async def test_streaming_ends_with_done_and_logs_usage(client, api_key):
    body = {**BODY, "stream": True, "stream_options": {"include_usage": True}}
    res = await client.post(URL, json=body, headers=auth(api_key["key"]))

    assert res.status_code == 200
    data = [line.removeprefix("data: ") for line in res.text.splitlines() if line.startswith("data: ")]
    assert data[-1] == "[DONE]"
    chunks = [json.loads(d) for d in data[:-1]]
    text = "".join(c["choices"][0]["delta"].get("content") or "" for c in chunks if c["choices"])
    assert text == "hello from mock"

    [row] = await wait_for_usage()
    assert row["stream"] is True
    assert row["status_code"] == 200
    assert row["completion_tokens"] == 3


# --- Errors ---

async def test_provider_rate_limit_returns_429_and_logs_it(client, api_key):
    res = await client.post(URL, json={**BODY, "model": "mock-fail"}, headers=auth(api_key["key"]))
    assert res.status_code == 429

    [row] = await wait_for_usage()
    assert row["status_code"] == 429
    assert "failure" in row["error"]


async def test_unknown_model_returns_404_and_logs_it(client, api_key):
    res = await client.post(URL, json={**BODY, "model": "nope"}, headers=auth(api_key["key"]))
    assert res.status_code == 404

    [row] = await wait_for_usage()
    assert row["status_code"] == 404
    assert row["provider"] is None


# --- Rate limit ---

async def test_requests_over_the_limit_get_429(client, admin_headers):
    res = await client.post("/admin/keys", json={"name": "slow", "rpm_limit": 3}, headers=admin_headers)
    key = res.json()["key"]

    for _ in range(3):
        res = await client.post(URL, json=BODY, headers=auth(key))
        assert res.status_code == 200

    res = await client.post(URL, json=BODY, headers=auth(key))
    assert res.status_code == 429
    assert int(res.headers["Retry-After"]) >= 1
    assert res.headers["X-RateLimit-Limit-Requests"] == "3"
    assert res.headers["X-RateLimit-Remaining-Requests"] == "0"

async def test_successful_response_has_rate_limit_headers(client, api_key):
    res = await client.post(URL, json=BODY, headers=auth(api_key["key"]))

    assert res.status_code == 200
    assert res.headers["X-RateLimit-Limit-Requests"] == "60"
    assert res.headers["X-RateLimit-Remaining-Requests"] == "59"
    assert int(res.headers["X-RateLimit-Reset-Requests"]) >= 1
    assert "Retry-After" not in res.headers

    # After reconcile, only the real usage is charged, not the estimate
    used = res.json()["usage"]["total_tokens"]
    assert res.headers["X-RateLimit-Limit-Tokens"] == "100000"
    # A range: at 100k TPM the bucket refills ~2 tokens per ms while the request runs
    assert 100_000 - used <= int(res.headers["X-RateLimit-Remaining-Tokens"]) <= 100_000

async def test_streaming_response_has_rate_limit_headers(client, api_key):
    res = await client.post(URL, json={**BODY, "stream": True}, headers=auth(api_key["key"]))

    assert res.status_code == 200
    assert res.headers["X-RateLimit-Remaining-Requests"] == "59"

async def test_admin_routes_have_no_rate_limit_headers(client, admin_headers):
    res = await client.get("/admin/keys", headers=admin_headers)
    assert "X-RateLimit-Limit-Requests" not in res.headers


# --- Token (TPM) limit ---

async def create_key(client, admin_headers, **limits) -> str:
    res = await client.post("/admin/keys", json={"name": "t", **limits}, headers=admin_headers)
    return res.json()["key"]


async def test_in_flight_reservations_hit_the_token_limit(client, admin_headers):
    # mock-slow takes 300 ms, so all 3 reservations are held at the same time
    body = {**BODY, "model": "mock-slow", "max_tokens": 1000}  # ~1,007 tokens each
    key = await create_key(client, admin_headers, tpm_limit=2500)

    results = await asyncio.gather(*[client.post(URL, json=body, headers=auth(key)) for _ in range(3)])
    codes = sorted(r.status_code for r in results)
    assert codes == [200, 200, 429]

    [limited] = [r for r in results if r.status_code == 429]
    assert "tokens per minute" in limited.json()["detail"]
    assert int(limited.headers["Retry-After"]) >= 1


async def test_unused_tokens_are_refunded(client, admin_headers):
    # Each request reserves ~1,007 but really uses 5; without refunds the 3rd would get 429
    body = {**BODY, "max_tokens": 1000}
    key = await create_key(client, admin_headers, tpm_limit=2500)

    for _ in range(5):
        assert (await client.post(URL, json=body, headers=auth(key))).status_code == 200


async def test_streamed_requests_are_refunded(client, admin_headers):
    body = {**BODY, "stream": True, "max_tokens": 1000}
    key = await create_key(client, admin_headers, tpm_limit=2500)

    for _ in range(5):
        assert (await client.post(URL, json=body, headers=auth(key))).status_code == 200


async def test_failed_requests_are_refunded(client, admin_headers):
    # mock-fail always errors; it used no tokens, so the whole reservation comes back
    body = {**BODY, "model": "mock-fail", "max_tokens": 1000}
    key = await create_key(client, admin_headers, tpm_limit=1500)

    for _ in range(3):
        res = await client.post(URL, json=body, headers=auth(key))
        assert res.status_code == 429
        assert "failure" in res.json()["detail"]  # the provider's 429, not our TPM limit


async def test_request_bigger_than_the_whole_limit_gets_400(client, admin_headers):
    res = await client.post("/admin/keys", json={"name": "t", "tpm_limit": 500}, headers=admin_headers)
    key = res.json()["key"]

    res = await client.post(URL, json={**BODY, "max_tokens": 1000}, headers=auth(key))
    assert res.status_code == 400
    assert "lower max_tokens" in res.json()["detail"]


# --- Timeouts ---

async def test_slow_provider_times_out_with_504(client, api_key):
    # mock-timeout takes 2 s but its timeout is 0.2 s; 3 attempts x 0.2 s, then 504
    start = time.perf_counter()
    res = await client.post(URL, json={**BODY, "model": "mock-timeout"}, headers=auth(api_key["key"]))

    assert res.status_code == 504
    assert "timed out" in res.json()["detail"]
    assert time.perf_counter() - start < 1.5  # gave up early, didn't wait 3 x 2 s

async def test_slow_stream_times_out_with_504(client, api_key):
    body = {**BODY, "model": "mock-timeout", "stream": True}
    res = await client.post(URL, json=body, headers=auth(api_key["key"]))
    assert res.status_code == 504
# --- Retries ---

async def test_temporary_failure_is_retried(client, api_key, monkeypatch):
    # Make the mock fail once, then behave normally
    provider = app.state.providers["mock"]
    real_chat = provider.chat
    calls = 0

    async def flaky_chat(req):
        nonlocal calls
        calls += 1
        if calls == 1:
            raise RateLimitError("busy")
        return await real_chat(req)

    monkeypatch.setattr(provider, "chat", flaky_chat)

    res = await client.post(URL, json=BODY, headers=auth(api_key["key"]))
    assert res.status_code == 200  # the client never sees the first failure
    assert calls == 2

    [row] = await wait_for_usage()
    assert row["status_code"] == 200


async def test_stream_failing_before_first_chunk_is_retried(client, api_key, monkeypatch):
    provider = app.state.providers["mock"]
    real_stream = provider.stream
    calls = 0

    async def broken_stream():
        raise ProviderUnavailableError("down")
        yield  # never reached; makes this an async generator like a real stream

    def flaky_stream(req):
        nonlocal calls
        calls += 1
        return broken_stream() if calls == 1 else real_stream(req)

    monkeypatch.setattr(provider, "stream", flaky_stream)

    res = await client.post(URL, json={**BODY, "stream": True}, headers=auth(api_key["key"]))
    assert res.status_code == 200
    assert res.text.rstrip().endswith("data: [DONE]")  # a complete stream from the 2nd attempt
    assert calls == 2


async def test_bad_request_is_not_retried(client, api_key, monkeypatch):
    provider = app.state.providers["mock"]
    calls = 0

    async def bad_chat(req):
        nonlocal calls
        calls += 1
        raise BadRequestError("invalid input")

    monkeypatch.setattr(provider, "chat", bad_chat)

    res = await client.post(URL, json=BODY, headers=auth(api_key["key"]))
    assert res.status_code == 400
    assert calls == 1

# --- Done when: a mock with 30% errors still yields successful responses ---

async def count_successes(client, admin_headers, n: int = 100) -> int:
    # High RPM so our own rate limiter doesn't block the 100 requests
    key = await create_key(client, admin_headers, rpm_limit=1000)
    body = {**BODY, "model": "mock-flaky"}  # fails 30% of calls (seeded, so repeatable)
    codes = [(await client.post(URL, json=body, headers=auth(key))).status_code for _ in range(n)]
    return codes.count(200)


async def test_flaky_provider_without_retries_fails_often(client, admin_headers, monkeypatch):
    monkeypatch.setattr(app.state.config, "retry", RetryConfig(max_attempts=1))
    # Measure retries alone: a breaker would open after 3 failures in a row and change the numbers
    monkeypatch.setattr(app.state.breaker, "cfg", BreakerConfig(failure_threshold=1000))

async def test_flaky_provider_with_retries_almost_always_succeeds(client, admin_headers):
    # 3 attempts: a request only fails if all 3 fail, 0.3^3 = 2.7%, so ~97% succeed
    successes = await count_successes(client, admin_headers)
    assert successes >= 95

# --- Fallbacks ---

def count_calls(monkeypatch, provider_name: str) -> list:
    """Wrap a provider's chat so the test can see how often it was called."""
    provider = app.state.providers[provider_name]
    real_chat = provider.chat
    calls = []

    async def counting_chat(req):
        calls.append(req)
        return await real_chat(req)

    monkeypatch.setattr(provider, "chat", counting_chat)
    return calls


async def test_falls_back_when_primary_keeps_failing(client, api_key, monkeypatch):
    primary = count_calls(monkeypatch, "mock-fail")
    res = await client.post(URL, json={**BODY, "model": "fail-then-mock"}, headers=auth(api_key["key"]))

    assert res.status_code == 200
    assert res.json()["choices"][0]["message"]["content"] == "hello from mock"  # served by `mock`
    assert len(primary) == 3  # the primary was retried first, then we fell back

    assert res.headers["X-Gateway-Provider"] == "mock"

    # Logged as served by the fallback, priced with the fallback's prices
    [row] = await wait_for_usage()
    assert row["model"] == "fail-then-mock"  # what the client asked for
    assert row["provider"] == "mock"         # who actually answered
    assert row["fallback"] is True
    assert float(row["cost_usd"]) > 0        # mock has prices; mock-fail has none

async def test_bad_key_falls_back_without_retrying(client, api_key, monkeypatch):
    primary = count_calls(monkeypatch, "mock-auth")
    res = await client.post(URL, json={**BODY, "model": "auth-then-mock"}, headers=auth(api_key["key"]))

    assert res.status_code == 200
    assert len(primary) == 1  # a bad key won't fix itself: no retries, straight to the fallback


async def test_stream_falls_back(client, api_key):
    body = {**BODY, "model": "fail-then-mock", "stream": True}
    res = await client.post(URL, json=body, headers=auth(api_key["key"]))

    assert res.status_code == 200
    assert '"content":"hello"' in res.text  # first word streamed by the fallback
    assert res.headers["X-Gateway-Provider"] == "mock"

    [row] = await wait_for_usage()
    assert row["provider"] == "mock"
    assert row["fallback"] is True

async def test_all_routes_failing_returns_last_error(client, api_key):
    # all-fail: mock-fail (429) -> mock-auth (bad key, last) -> 502
    res = await client.post(URL, json={**BODY, "model": "all-fail"}, headers=auth(api_key["key"]))
    assert res.status_code == 502


async def test_bad_request_does_not_fall_back(client, api_key, monkeypatch):
    async def bad_chat(req):
        raise BadRequestError("invalid input")

    monkeypatch.setattr(app.state.providers["mock-fail"], "chat", bad_chat)
    fallback = count_calls(monkeypatch, "mock")

    res = await client.post(URL, json={**BODY, "model": "fail-then-mock"}, headers=auth(api_key["key"]))
    assert res.status_code == 400
    assert fallback == []  # the client's input is the problem; another provider won't fix it


async def test_normal_request_is_not_marked_as_fallback(client, api_key):
    res = await client.post(URL, json=BODY, headers=auth(api_key["key"]))
    assert res.headers["X-Gateway-Provider"] == "mock"

    [row] = await wait_for_usage()
    assert row["provider"] == "mock"
    assert row["fallback"] is False


async def test_failed_request_logs_requested_provider(client, api_key):
    await client.post(URL, json={**BODY, "model": "all-fail"}, headers=auth(api_key["key"]))

    [row] = await wait_for_usage()
    assert row["provider"] == "mock-fail"  # nobody served it, so log what was requested
    assert row["fallback"] is False

# --- Circuit breaker ---

async def open_circuit(client, key: str, model: str = "fail-then-mock"):
    # 3 requests whose primary fails (after its retries) -> threshold reached
    for _ in range(3):
        await client.post(URL, json={**BODY, "model": model}, headers=auth(key))


async def test_open_circuit_skips_the_provider(client, api_key, monkeypatch):
    primary = count_calls(monkeypatch, "mock-fail")
    await open_circuit(client, api_key["key"])
    assert len(primary) == 9  # 3 requests x 3 attempts

    res = await client.post(URL, json={**BODY, "model": "fail-then-mock"}, headers=auth(api_key["key"]))
    assert res.status_code == 200
    assert res.headers["X-Gateway-Provider"] == "mock"  # straight to the fallback
    assert len(primary) == 9  # the broken provider wasn't called at all


async def test_circuit_closes_when_provider_recovers(client, api_key, monkeypatch):
    await open_circuit(client, api_key["key"])

    monkeypatch.setattr(app.state.providers["mock-fail"], "error_rate", 0.0)  # provider is healthy again
    await asyncio.sleep(0.35)  # wait out the 0.3 s cooldown

    for _ in range(3):  # the trial succeeds, then everyone uses it again
        res = await client.post(URL, json={**BODY, "model": "fail-then-mock"}, headers=auth(api_key["key"]))
        assert res.headers["X-Gateway-Provider"] == "mock-fail"


async def test_open_circuit_without_fallback_returns_503(client, api_key):
    await open_circuit(client, api_key["key"], model="mock-fail")  # 3 x 429

    start = time.perf_counter()
    res = await client.post(URL, json={**BODY, "model": "mock-fail"}, headers=auth(api_key["key"]))
    assert res.status_code == 503
    assert "circuit open" in res.json()["detail"]
    assert time.perf_counter() - start < 0.1  # failed fast: no calls, no retries


async def test_bad_key_opens_the_circuit(client, api_key, monkeypatch):
    primary = count_calls(monkeypatch, "mock-auth")
    await open_circuit(client, api_key["key"], model="auth-then-mock")
    assert len(primary) == 3  # 1 attempt each (auth errors aren't retried)

    await client.post(URL, json={**BODY, "model": "auth-then-mock"}, headers=auth(api_key["key"]))
    assert len(primary) == 3  # now skipped entirely