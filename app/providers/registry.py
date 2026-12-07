import os

from app.config import GatewayConfig, ProviderConfig
from app.providers.base import Provider
from app.providers.mock import MockProvider
from app.providers.ollama import OllamaProvider
from app.providers.openai_compat import OpenAICompatibleProvider


def _base_url(cfg: ProviderConfig) -> str:
    return cfg.base_url or os.environ[cfg.base_url_env]



def build_providers(config: GatewayConfig) -> dict[str, Provider]:
    providers: dict[str, Provider] = {}
    embed_dim = config.embeddings.dimensions if config.embeddings else 768
    for name, cfg in config.providers.items():
        if cfg.type == "ollama":
            providers[name] = OllamaProvider(_base_url(cfg), cfg.timeout_s)
        elif cfg.type == "openai_compatible":
            providers[name] = OpenAICompatibleProvider(
                name, _base_url(cfg), os.environ[cfg.api_key_env], cfg.timeout_s
            )
        elif cfg.type == "mock":
            providers[name] = MockProvider(
                name=name,
                latency_ms=cfg.latency_ms,
                error_rate=cfg.error_rate,
                error=cfg.error,
                reply=cfg.reply,
                seed=cfg.seed,
                embed_dim=embed_dim
            )
        providers[name].timeout_s = cfg.timeout_s
    # Fail at startup, not on the first request, if the embedding provider can't embed
    if config.embeddings and not providers[config.embeddings.provider].supports_embeddings:
        raise ValueError(f"provider '{config.embeddings.provider}' does not support embeddings")
    return providers