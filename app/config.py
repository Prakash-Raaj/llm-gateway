from pathlib import Path
from typing import Literal

import yaml
from pydantic import BaseModel, Field, model_validator


class ProviderConfig(BaseModel):
    type: Literal["ollama", "openai_compatible", "mock"]
    base_url: str | None = None
    base_url_env: str | None = None   # read base URL from this env var instead
    api_key_env: str | None = None    
    timeout_s : float = Field(30.0, gt=0) # give up on a call after this many seconds
    latency_ms: int = 0
    error_rate: float = 0.0
    error: str = "rate_limit"
    reply: str = "Hello from the mock provider."
    seed: int| None = None # fix the mock's randomness so tests are repeatable

class ModelRoute(BaseModel):
    provider: str   # key in `providers`
    model: str      # provider's real model ID
    input_price: float = 0.0
    output_price: float = 0.0
    fallbacks: list[str] = [] # other model names to try, in order if this one fails

    def cost(self, input_tokens: int, output_tokens: int)-> float:
        return (input_tokens * self.input_price + output_tokens * self.output_price) / 1_000_000

# How the gateway retries failed provider calls
class RetryConfig(BaseModel):
    max_attempts: int = Field(3, ge=1)     # total tries, including the first (1 = no retries)
    base_delay_ms: int = Field(200, ge=0)  # wait before the 1st retry (up to); doubles each time
    max_delay_ms: int = Field(2000, ge=0)  # never wait longer than this between tries

class BreakerConfig(BaseModel):
    failure_threshold: int = Field(5, ge=1)    # consecutive failures that open circuit
    cooldown_s: float = Field(30.0, gt=0) 

# Response cache for repeated deterministic requests
class CacheConfig(BaseModel):
    enabled: bool = True
    ttl_s: int = Field(3600, gt=0)  # how long a cached answer stays valid
    semantic_threshold: float = Field(0.92, gt=0, le=1) #min cosine similarity to resuse an answer
    semantic_timeout_s: float = Field(1.0, gt=0) #slower lookups count as a miss

class EmbeddingConfig(BaseModel):
    provider: str
    model: str
    dimensions: int = Field(768, gt=0, le=2000)

class GatewayConfig(BaseModel):
    providers: dict[str, ProviderConfig]
    models: dict[str, ModelRoute]
    retry: RetryConfig = RetryConfig()  # optional section in models.yaml
    circuit_breaker: BreakerConfig = BreakerConfig()
    cache: CacheConfig = CacheConfig()
    embeddings: EmbeddingConfig | None = None

    # Catch typos at startup: every model must point to a defined provider
    @model_validator(mode="after")
    def check_providers_exist(self):
        for name, route in self.models.items():
            if route.provider not in self.providers:
                raise ValueError(f"model '{name}' uses unknown provider '{route.provider}'")
        return self

    @model_validator(mode="after")
    def check_embedding_provider(self):
        if self.embeddings and self.embeddings.provider not in self.providers:
            raise ValueError(f"embeddings use unknown provider '{self.embeddings.provider}'")
        return self

    @model_validator(mode="after")
    def check_fallbacks(self):
        for name, route in self.models.items():
            for fb in route.fallbacks:
                if fb == name:
                    raise ValueError(f"model '{name}' lists itself as a fallback")
                if fb not in self.models:
                    raise ValueError(f"model '{name}' has an unknown fallback")
                if len(set(route.fallbacks)) != len(route.fallbacks):
                    raise ValueError(f"model '{name} lists a fallback twice")
        return self

    # the routes to try for a model, in order: the model itself, then its fallbacks
    def chain(self, name: str)-> list[ModelRoute]:
        route = self.models[name]
        return [route] + [self.models[fb] for fb in route.fallbacks]
# Read the YAML file and validate it with the models above
def load_config(path: str = "config/models.yaml") -> GatewayConfig:
    data = yaml.safe_load(Path(path).read_text())
    return GatewayConfig(**data)
