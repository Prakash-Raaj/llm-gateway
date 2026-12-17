from datetime import UTC, datetime, timedelta


async def get_cost(client, headers, **params):
    res = await client.get("/admin/stats/cost", params=params, headers=headers)
    assert res.status_code == 200, res.text
    return res.json()


# Two keys created through the admin API, so key names come from a real join
async def make_keys(client, headers):
    a = (await client.post("/admin/keys", json={"name": "alice"}, headers=headers)).json()
    b = (await client.post("/admin/keys", json={"name": "bob"}, headers=headers)).json()
    return a, b


async def test_empty_table_returns_zero_total(client, admin_headers):
    report = await get_cost(client, admin_headers)
    assert report["total"] == {"requests": 0, "cache_hits": 0, "billed_prompt_tokens": 0,
                               "billed_completion_tokens": 0, "cost_usd": 0}
    assert report["by_key"] == [] and report["by_model"] == []


async def test_cost_grouped_by_key(client, admin_headers, insert_usage):
    alice, bob = await make_keys(client, admin_headers)
    await insert_usage(api_key_id=alice["id"], cost_usd=0.25)
    await insert_usage(api_key_id=alice["id"], cost_usd=0.5)
    await insert_usage(api_key_id=bob["id"], cost_usd=1.0)

    report = await get_cost(client, admin_headers)
    by_key = {k["key_name"]: k for k in report["by_key"]}
    assert by_key["alice"]["requests"] == 2 and by_key["alice"]["cost_usd"] == 0.75
    assert by_key["bob"]["requests"] == 1 and by_key["bob"]["cost_usd"] == 1.0
    assert by_key["alice"]["key_prefix"] == alice["key"][:10]
    assert [k["key_name"] for k in report["by_key"]] == ["bob", "alice"]  # most expensive first
    assert report["total"]["cost_usd"] == 1.75 and report["total"]["requests"] == 3


async def test_cost_grouped_by_served_model(client, admin_headers, insert_usage):
    await insert_usage(provider="groq", provider_model="llama-3.1-8b", cost_usd=0.1)
    await insert_usage(provider="groq", provider_model="llama-3.1-8b", cost_usd=0.2)
    # Asked for groq, served by a gemini fallback: the cost belongs to gemini
    await insert_usage(model="fast", provider="gemini", provider_model="gemini-2.0-flash", fallback=True,
                       cost_usd=0.05)

    by_model = {m["provider_model"]: m for m in (await get_cost(client, admin_headers))["by_model"]}
    assert by_model["llama-3.1-8b"]["requests"] == 2
    assert by_model["llama-3.1-8b"]["cost_usd"] == 0.3  # NUMERIC sum is exact; 0.1 + 0.2 in floats is not
    assert by_model["gemini-2.0-flash"]["provider"] == "gemini"
    assert by_model["gemini-2.0-flash"]["cost_usd"] == 0.05


async def test_cache_hits_counted_but_not_billed(client, admin_headers, insert_usage):
    await insert_usage(prompt_tokens=100, completion_tokens=50, cost_usd=0.01)
    await insert_usage(prompt_tokens=100, completion_tokens=50, cost_usd=0, cache_hit=True)

    total = (await get_cost(client, admin_headers))["total"]
    assert total["requests"] == 2
    assert total["cache_hits"] == 1
    assert (total["billed_prompt_tokens"], total["billed_completion_tokens"]) == (100, 50)
    assert total["cost_usd"] == 0.01


async def test_unknown_model_row_is_a_group_not_the_total(client, admin_headers, insert_usage):
    # provider is NULL here, just like in the total row: GROUPING() must tell them apart
    await insert_usage(model="no-such-model", provider=None, status_code=404, error="unknown model")
    await insert_usage(cost_usd=0.3)

    report = await get_cost(client, admin_headers)
    assert report["total"]["requests"] == 2
    unknown = [m for m in report["by_model"] if m["provider"] is None]
    assert len(unknown) == 1 and unknown[0]["requests"] == 1
    assert sum(m["requests"] for m in report["by_model"]) == report["total"]["requests"]


async def test_revoked_key_keeps_its_history(client, admin_headers, insert_usage):
    alice, _ = await make_keys(client, admin_headers)
    await insert_usage(api_key_id=alice["id"], cost_usd=0.4)
    await client.delete(f"/admin/keys/{alice['id']}", headers=admin_headers)

    [row] = (await get_cost(client, admin_headers))["by_key"]
    assert (row["key_name"], row["revoked"], row["cost_usd"]) == ("alice", True, 0.4)


async def test_hours_window_applies(client, admin_headers, insert_usage):
    now = datetime.now(UTC)
    await insert_usage(created_at=now - timedelta(hours=2), cost_usd=1.0)
    await insert_usage(created_at=now - timedelta(hours=30), cost_usd=9.0)

    assert (await get_cost(client, admin_headers, hours=24))["total"]["cost_usd"] == 1.0
    assert (await get_cost(client, admin_headers, hours=48))["total"]["cost_usd"] == 10.0
    res = await client.get("/admin/stats/cost", params={"hours": 0}, headers=admin_headers)
    assert res.status_code == 422


async def test_cost_requires_admin(client, api_key):
    res = await client.get("/admin/stats/cost", headers={"Authorization": f"Bearer {api_key['key']}"})
    assert res.status_code == 401