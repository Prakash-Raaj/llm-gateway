import pytest

from app.config import GatewayConfig
from app.providers.registry import build_providers


async def test_mock_vectors_use_configured_dimensions():
    config = GatewayConfig(
        providers={"p": {"type": "mock"}}, models={},
        embeddings={"provider": "p", "model": "m", "dimensions": 16},
    )
    res = await build_providers(config)["p"].embed(["hello"], "m")
    assert len(res.embeddings[0]) == 16


def test_provider_without_embeddings_is_rejected_at_startup(monkeypatch):
    monkeypatch.setenv("FAKE_KEY", "x")
    config = GatewayConfig(
        providers={"groq": {"type": "openai_compatible", "base_url": "http://x", "api_key_env": "FAKE_KEY"}},
        models={},
        embeddings={"provider": "groq", "model": "m"},
    )
    with pytest.raises(ValueError, match="does not support embeddings"):
        build_providers(config)