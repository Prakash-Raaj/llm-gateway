import logging

from redis.exceptions import RedisError

from app.config import BreakerConfig

log = logging.getLogger(__name__)


# One atomic step in Redis, so concurrent requests agree on the state.
# KEYS[1] = breaker key
# ARGV[1] = action: "allow", "success" or "failure"
# ARGV[2] = failure threshold, ARGV[3] = cooldown in ms
# Returns {allowed (1/0), state after the action}
BREAKER_LUA = """
local action = ARGV[1]
local threshold = tonumber(ARGV[2])
local cooldown = tonumber(ARGV[3])

local t = redis.call("TIME")
local now = t[1] * 1000 + math.floor(t[2] / 1000)

-- A missing key means "closed, no failures"
local b = redis.call("HMGET", KEYS[1], "state", "failures", "opened_at", "probe_at")
local state = b[1] or "closed"
local failures = tonumber(b[2]) or 0
local opened_at = tonumber(b[3]) or 0
local probe_at = tonumber(b[4]) or 0

if action == "allow" then
  if state == "closed" then
    return {1, state}
  end
  if state == "open" then
    if now - opened_at < cooldown then
      return {0, state}                      -- still cooling down: skip this provider
    end
    redis.call("HSET", KEYS[1], "state", "half_open", "probe_at", now)
    return {1, "half_open"}                  -- cooldown over: let ONE trial request through
  end
  -- half_open: a trial is already running, so block the rest...
  if now - probe_at < cooldown then
    return {0, state}
  end
  redis.call("HSET", KEYS[1], "probe_at", now)
  return {1, state}                          -- ...unless that trial never reported back
end

if action == "success" then
  redis.call("DEL", KEYS[1])                 -- healthy again: closed, failure count reset
  return {1, "closed"}
end

-- action == "failure"
if state == "open" then
  return {1, state}                          -- already open: keep the original cooldown
end
failures = failures + 1
if state == "half_open" or failures >= threshold then
  redis.call("HSET", KEYS[1], "state", "open", "opened_at", now, "failures", failures)
  return {1, "open"}                         -- trial failed, or too many failures: open
end
redis.call("HSET", KEYS[1], "failures", failures)
return {1, state}
"""

class CircuitBreaker:
    def __init__(self, redis, cfg: BreakerConfig):
        self.script = redis.register_script(BREAKER_LUA)
        self.cfg = cfg

    async def _run(self, provider: str, action : str) -> tuple[bool, str]:
        allowed, state = await self.script(
            keys=[f"breaker:{provider}"],
            args=[action, self.cfg.failure_threshold, int(self.cfg.cooldown_s * 1000)]
        )
        return bool(allowed), state

    # check whether we can call this provider now (False = circuit open: skip it)
    async def allow(self, provider:str)->bool:
        try:
            allowed, _ = await self._run(provider, "allow")
            return allowed
        except RedisError:
            log.exception("Circuit breaker unavailable; allowing %s", provider) #fail open
            return True

    # The provider answered: close the circuit and reset its failure count
    async def record_success(self, provider: str) -> None:
        try:
            await self._run(provider, "success")
        except RedisError:
            log.exception("Circuit breaker unavailable")


    # The provider failed: count it, and open the circuit if it keeps failing
    async def record_failure(self, provider: str)-> None:
        try:
            _, state = await self._run(provider, "failure")
        except RedisError:
            log.exception("Circuit breaker unavailable")
            return
        if state == "open":
            log.warning("Circuit OPEN for %s: skipping it for %ss", provider, self.cfg.cooldown_s)