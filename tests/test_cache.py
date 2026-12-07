from app.cache import cache_key, is_cacheable, semantic_parts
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


# --- semantic_parts ---

def chat(*messages: tuple[str, str], **params) -> ChatCompletionRequest:
    return ChatCompletionRequest(model="mock", messages=[{"role": r, "content": c} for r, c in messages], **params)


def test_question_is_last_user_message_stripped():
    _, question = semantic_parts(chat(("system", "Be brief."), ("user", "  What is Redis?\n")))
    assert question == "What is Redis?"


def test_same_context_for_different_questions():
    a, _ = semantic_parts(chat(("system", "Be brief."), ("user", "What is Redis?"), temperature=0))
    b, _ = semantic_parts(chat(("system", "Be brief."), ("user", "Explain Redis"), temperature=0))
    assert a == b


def test_system_prompt_history_and_params_change_context():
    base, _ = semantic_parts(chat(("system", "Be brief."), ("user", "What is Redis?"), temperature=0))
    assert semantic_parts(chat(("system", "Answer in French."), ("user", "What is Redis?"), temperature=0))[0] != base
    assert semantic_parts(chat(("user", "What is Redis?"), temperature=0))[0] != base
    assert semantic_parts(chat(("system", "Be brief."), ("user", "What is Redis?"), temperature=0,
                               max_tokens=5))[0] != base


def test_last_message_not_from_user_is_not_semantically_cacheable():
    assert semantic_parts(chat(("user", "Hi"), ("assistant", "Hello!"))) is None