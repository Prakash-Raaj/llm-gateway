"""Response cache: identical deterministic requests are answered from Redis."""
import hashlib
import json
import logging

from redis.exceptions import RedisError

from app.config import CacheConfig
from app.schemas.openai import ChatCompletionRequest, ChatCompletionResponse

log = logging.getLogger(__name__)

KEY_VERSION = "v1"  # bump to invalidate every entry when the key format changes


# Same question -> same key: model + normalized messages + params that change the answer

def cache_key(body:ChatCompletionRequest)-> str:
    payload = {
        "model": body.model,
        "messages": [{"role":m.role, "content":m.content.strip()} for m in body.messages],
        "temperature": body.temperature,
        "max_tokens":body.max_tokens
    }
    canonical = json.dumps(payload, sort_keys=True, separators=(",",":"))
    return f"cache:chat:{KEY_VERSION}:{hashlib.sha256(canonical.encode()).hexdigest()}"

# Only cache answers that should repeat: temperature 0, unless the client opts in
def is_cacheable(body: ChatCompletionRequest, opt_in: bool = False) -> bool:
    if body.stream:
        return False
    return opt_in or body.temperature == 0

class ResponseCache:
    def __init__(self, redis, cfg: CacheConfig):
        self.redis = redis
        self.cfg = cfg

    async def get(self, key:str) -> ChatCompletionResponse | None:
        if not self.cfg.enabled:
            return None

        try:
            raw = await self.redis.get(key)
        except RedisError:
            log.exception("Cache unavailable; treating as a miss")
            return None
        # id and created were not stored, so each hit gets fresh ones
        return ChatCompletionResponse.model_validate_json(raw) if raw else None

    async def set(self, key: str, response: ChatCompletionResponse)-> None:
        if not self.cfg.enabled:
            return
        try:
            await self.redis.set(key, response.model_dump_json(exclude={"id", "created"}), ex=self.cfg.ttl_s)
        except RedisError:
            log.exception("Could not write to cache")