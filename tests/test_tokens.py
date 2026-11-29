from app.schemas.openai import ChatCompletionRequest, ChatMessage
from app.tokens import (
    DEFAULT_MAX_OUTPUT,
    MESSAGE_OVERHEAD,
    estimate_prompt_tokens,
    estimate_request_tokens,
)


def msg(content: str) -> ChatMessage:
    return ChatMessage(role="user", content=content)

def test_prompt_is_about_four_chars_per_token():
    assert estimate_prompt_tokens([msg("a" * 400)]) == 100 + MESSAGE_OVERHEAD


def test_partial_token_rounds_up():
    assert estimate_prompt_tokens([msg("hello")]) == 2 + MESSAGE_OVERHEAD  # 5 chars -> 2 tokens

def test_each_message_adds_overhead():
    one = estimate_prompt_tokens([msg("hi")])
    three = estimate_prompt_tokens([msg("hi"), msg("hi"), msg("hi")])
    assert three == 3 * one


def test_request_includes_max_tokens():
    body = ChatCompletionRequest(model="m", messages=[msg("a" * 40)], max_tokens=50)
    assert estimate_request_tokens(body) == 10 + MESSAGE_OVERHEAD + 50

def test_request_without_max_tokens_reserves_default():
    body = ChatCompletionRequest(model="m", messages=[msg("a" * 40)])
    assert estimate_request_tokens(body) == 10 + MESSAGE_OVERHEAD + DEFAULT_MAX_OUTPUT