async def test_new_key_gets_default_limit(client, admin_headers):
    res = await client.post("/admin/keys", json={"name": "a"}, headers=admin_headers)
    assert res.status_code == 201
    assert res.json()["rpm_limit"] == 60


async def test_new_key_with_custom_limit(client, admin_headers):
    res = await client.post("/admin/keys", json={"name": "a", "rpm_limit": 5}, headers=admin_headers)
    assert res.json()["rpm_limit"] == 5

async def test_limit_must_be_positive(client, admin_headers):
    res = await client.post("/admin/keys", json={"name": "a", "rpm_limit": 0}, headers=admin_headers)
    assert res.status_code == 422


async def test_update_limit(client, api_key, admin_headers):
    res = await client.patch(f"/admin/keys/{api_key['id']}", json={"rpm_limit": 10}, headers=admin_headers)
    assert res.status_code == 200
    assert res.json()["rpm_limit"] == 10

    [key] = (await client.get("/admin/keys", headers=admin_headers)).json()
    assert key["rpm_limit"] == 10

async def test_update_unknown_key_returns_404(client, admin_headers):
    res = await client.patch("/admin/keys/999", json={"rpm_limit": 10}, headers=admin_headers)
    assert res.status_code == 404

async def test_new_key_gets_default_token_limit(client, admin_headers):
    res = await client.post("/admin/keys", json={"name": "a"}, headers=admin_headers)
    assert res.json()["tpm_limit"] == 100_000


async def test_update_only_token_limit_keeps_request_limit(client, api_key, admin_headers):
    res = await client.patch(f"/admin/keys/{api_key['id']}", json={"tpm_limit": 5000}, headers=admin_headers)
    assert res.json()["tpm_limit"] == 5000
    assert res.json()["rpm_limit"] == 60  # unchanged


async def test_new_key_uses_default_semantic_threshold(client, admin_headers):
    res = await client.post("/admin/keys", json={"name": "a"}, headers=admin_headers)
    assert res.json()["semantic_threshold"] is None


async def test_semantic_threshold_can_be_set_and_updated(client, admin_headers):
    res = await client.post("/admin/keys", json={"name": "a", "semantic_threshold": 0.95}, headers=admin_headers)
    key = res.json()
    assert key["semantic_threshold"] == 0.95

    res = await client.patch(f"/admin/keys/{key['id']}", json={"semantic_threshold": 0.8}, headers=admin_headers)
    assert res.json()["semantic_threshold"] == 0.8
    assert res.json()["rpm_limit"] == key["rpm_limit"]  # untouched


async def test_semantic_threshold_out_of_range_is_rejected(client, admin_headers):
    for bad in (0, 1.5):
        res = await client.post("/admin/keys", json={"name": "a", "semantic_threshold": bad}, headers=admin_headers)
        assert res.status_code == 422

async def test_semantic_threshold_null_resets_to_default(client, admin_headers):
    body = {"name": "t", "semantic_threshold": 0.95}
    key = (await client.post("/admin/keys", json=body, headers=admin_headers)).json()
    res = await client.patch(f"/admin/keys/{key['id']}", json={"semantic_threshold": None}, headers=admin_headers)
    assert res.status_code == 200
    assert res.json()["semantic_threshold"] is None


async def test_semantic_threshold_kept_when_not_sent(client, admin_headers):
    body = {"name": "t", "semantic_threshold": 0.95}
    key = (await client.post("/admin/keys", json=body, headers=admin_headers)).json()
    res = await client.patch(f"/admin/keys/{key['id']}", json={"rpm_limit": 5}, headers=admin_headers)
    assert (res.json()["rpm_limit"], res.json()["semantic_threshold"]) == (5, 0.95)
