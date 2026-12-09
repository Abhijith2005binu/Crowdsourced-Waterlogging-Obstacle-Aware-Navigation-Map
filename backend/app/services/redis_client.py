"""Redis client singleton + simple token-bucket rate limiter."""

import os
import time
from typing import Optional

import redis.asyncio as aioredis

_REDIS_URL = os.getenv("REDIS_URL", "redis://localhost:6379/0")
_client: Optional[aioredis.Redis] = None


async def get_redis() -> aioredis.Redis:
    global _client
    if _client is None:
        _client = aioredis.from_url(_REDIS_URL, encoding="utf-8", decode_responses=True)
    return _client


async def close_redis():
    global _client
    if _client is not None:
        await _client.close()
        _client = None


class TokenBucket:
    """Redis-backed token bucket for per-device / per-area rate limiting."""

    def __init__(self, redis: aioredis.Redis, key: str, rate: float, capacity: int):
        self.redis = redis
        self.key = key
        self.rate = rate  # tokens per second
        self.capacity = capacity

    async def consume(self, tokens: int = 1) -> bool:
        now = time.time()
        lua = """
        local key = KEYS[1]
        local rate = tonumber(ARGV[1])
        local capacity = tonumber(ARGV[2])
        local now = tonumber(ARGV[3])
        local tokens = tonumber(ARGV[4])

        local bucket = redis.call('HMGET', key, 'tokens', 'ts')
        local t = tonumber(bucket[1])
        local ts = tonumber(bucket[2])

        if t == nil then
            t = capacity
            ts = now
        end

        t = math.min(capacity, t + (now - ts) * rate)
        ts = now

        if t >= tokens then
            t = t - tokens
            redis.call('HMSET', key, 'tokens', t, 'ts', ts)
            redis.call('EXPIRE', key, 3600)
            return 1
        else
            redis.call('HMSET', key, 'tokens', t, 'ts', ts)
            redis.call('EXPIRE', key, 3600)
            return 0
        end
        """
        allowed = await self.redis.eval(
            lua, 1, self.key, self.rate, self.capacity, now, tokens
        )
        return bool(allowed)
