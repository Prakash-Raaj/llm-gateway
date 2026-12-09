import pytest
from pydantic import ValidationError

from app.config import GatewayConfig, ModelRoute, load_config


def test_cost_per_million_tokens():
    route = ModelRoute(provider="p", model="m", input_price=1.0, 
                       output_price=2.0)

    assert route.cost(1_000_000, 0) == 1.0
    assert route.cost(0, 1_000_000) == 2.0
    assert route.cost(5, 5) == pytest.approx(0.000015)

def test_free_model_costs_nothing():
    assert ModelRoute(provider="p", model="m").cost(1000, 1000) == 0

def test_unknown_provider_is_rejected():
    with pytest.raises(ValidationError, match="unknown provider"):
        GatewayConfig(
            providers={},
            models={"x":{"provider":"missing", "model":"m"}}
        )

def test_load_config_from_yaml(tmp_path):
    path = tmp_path / "models.yaml"
    path.write_text(
        """
providers:
  mock:
    type: mock
models:
  mock:
    provider: mock
    model: mock-model
"""
    )
    config = load_config(str(path))
    assert config.providers["mock"].type == "mock"
    assert config.models["mock"].model == "mock-model"


def test_retry_section_is_optional(tmp_path):
    path = tmp_path / "models.yaml"
    path.write_text("providers: {}\nmodels: {}\n")
    assert load_config(str(path)).retry.max_attempts == 3  # default


def test_real_config_loads():
    config = load_config("config/models.yaml")
    assert config.retry.max_attempts >= 1


# --- Fallbacks ---

def make_config(models: dict) -> GatewayConfig:
    return GatewayConfig(providers={"p": {"type": "mock"}}, models=models)


def test_chain_is_model_then_fallbacks_in_order():
    config = make_config({
        "a": {"provider": "p", "model": "model-a", "fallbacks": ["b", "c"]},
        "b": {"provider": "p", "model": "model-b"},
        "c": {"provider": "p", "model": "model-c"},
    })
    assert [r.model for r in config.chain("a")] == ["model-a", "model-b", "model-c"]


def test_model_without_fallbacks_is_a_chain_of_one():
    config = make_config({"a": {"provider": "p", "model": "model-a"}})
    assert [r.model for r in config.chain("a")] == ["model-a"]


def test_unknown_fallback_is_rejected():
    with pytest.raises(ValidationError, match="unknown fallback"):
        make_config({"a": {"provider": "p", "model": "m", "fallbacks": ["typo"]}})


def test_self_fallback_is_rejected():
    with pytest.raises(ValidationError, match="lists itself"):
        make_config({"a": {"provider": "p", "model": "m", "fallbacks": ["a"]}})


def test_duplicate_fallback_is_rejected():
    with pytest.raises(ValidationError, match="twice"):
        make_config({
            "a": {"provider": "p", "model": "m", "fallbacks": ["b", "b"]},
            "b": {"provider": "p", "model": "m"},
        })

def test_breaker_section_is_optional(tmp_path):
    path = tmp_path / "models.yaml"
    path.write_text("providers: {}\nmodels: {}\n")
    assert load_config(str(path)).circuit_breaker.failure_threshold == 5  # default

# --- Embeddings ---

def test_embeddings_section_is_optional(tmp_path):
    path = tmp_path / "models.yaml"
    path.write_text("providers: {}\nmodels: {}\n")
    assert load_config(str(path)).embeddings is None


def test_embeddings_unknown_provider_is_rejected():
    with pytest.raises(ValidationError, match="embeddings use unknown provider"):
        GatewayConfig(providers={}, models={}, embeddings={"provider": "missing", "model": "m"})


@pytest.mark.parametrize("dims", [0, 2001])
def test_embeddings_dimensions_out_of_range_are_rejected(dims):
    with pytest.raises(ValidationError):
        GatewayConfig(
            providers={"p": {"type": "mock"}}, models={},
            embeddings={"provider": "p", "model": "m", "dimensions": dims},
        )


def test_real_config_embeds_with_nomic():
    emb = load_config("config/models.yaml").embeddings
    assert (emb.provider, emb.model, emb.dimensions) == ("ollama", "nomic-embed-text", 768)

def test_real_config_uses_the_measured_threshold():
    assert load_config("config/models.yaml").cache.semantic_threshold == 0.92

def test_semantic_threshold_defaults_and_range():
    assert GatewayConfig(providers={}, models={}).cache.semantic_threshold == 0.92
    for bad in (0, 1.01):
        with pytest.raises(ValidationError):
            GatewayConfig(providers={}, models={}, cache={"semantic_threshold": bad})