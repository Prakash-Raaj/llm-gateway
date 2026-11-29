"""Rough token estimates, used to reserve TPM budget before calling a provider."""

import math

from app.schemas.openai import ChatCompletionRequest, ChatMessage

CHARS_PER_TOKEN = 4 #Common rule of thumb for english text
MESSAGE_OVERHEAD = 4 #role markers and seperators around each message
DEFAULT_MAX_OUTPUT = 1_000 #reserve this much reply if the client sets no max_tokens

# Prompt size: about 1 token per characters, plus a little per message

def estimate_prompt_tokens(messages: list[ChatMessage]) -> int:
    return sum(math.ceil(len(m.content) / CHARS_PER_TOKEN) + MESSAGE_OVERHEAD for m in messages)


# Worst case for the whole request: the prompt plus the longest reply allowed
def estimate_request_tokens(body: ChatCompletionRequest) -> int:
    return estimate_prompt_tokens(body.messages) + (body.max_tokens or DEFAULT_MAX_OUTPUT)

