from app.cache import cache_key, is_cacheable
from app.schemas.openai import ChatCompletionRequest


def req(content: str = "Say hello", **params) -> ChatCompletionRequest:
    return ChatCompletionRequest(model="mock", messages=[{"role": "user", "content": content}], **params)


# --- cache_key ---

def test_same_request_same_key():
    assert cache_key(req(temperature=0)) == cache_key(req(temperature=0))


def test_surrounding_whitespace_is_ignored():
    assert cache_key(req("  Say hello\n")) == cache_key(req("Say hello"))


def test_stream_flag_does_not_change_key():
    assert cache_key(req(stream=True)) == cache_key(req())


def test_different_content_model_or_params_change_key():
    base = cache_key(req(temperature=0))
    assert cache_key(req("Say goodbye", temperature=0)) != base
    assert cache_key(req(temperature=0, max_tokens=50)) != base
    assert cache_key(req(temperature=0.7)) != base
    other = req(temperature=0).model_copy(update={"model": "gemini-flash"})
    assert cache_key(other) != base


def test_role_is_part_of_key():
    system = ChatCompletionRequest(model="mock", messages=[{"role": "system", "content": "Say hello"}])
    assert cache_key(system) != cache_key(req())


def test_key_is_namespaced_and_fixed_length():
    key = cache_key(req("x" * 10_000))
    assert key.startswith("cache:chat:v1:")
    assert len(key) == len("cache:chat:v1:") + 64


# --- is_cacheable ---

def test_temperature_zero_is_cacheable():
    assert is_cacheable(req(temperature=0))


def test_random_or_default_temperature_is_not_cached():
    assert not is_cacheable(req(temperature=0.7))
    assert not is_cacheable(req())  # None = provider default, usually 1.0


def test_opt_in_allows_random_temperature():
    assert is_cacheable(req(temperature=0.7), opt_in=True)


def test_streams_are_never_cached():
    assert not is_cacheable(req(temperature=0, stream=True))
    assert not is_cacheable(req(stream=True), opt_in=True)