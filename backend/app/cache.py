"""A cache with expiry in Redis, and a copy in memory for when Redis is down."""

import asyncio
import logging
import time
from collections.abc import Callable
from dataclasses import dataclass

from redis.asyncio import Redis
from redis.exceptions import RedisError

logger = logging.getLogger(__name__)

REDIS_TIMEOUT_SECONDS = 0.5  # for each call, the retries redis-py makes included


@dataclass
class _Copy:
    value: bytes
    expires_at: float  # on the monotonic clock
    in_redis: bool  # False when Redis missed this write, so what it holds is older


class TtlCache:
    """Redis errors never leave this class."""

    def __init__(self, redis: Redis, *, monotonic: Callable[[], float] = time.monotonic) -> None:
        self._redis = redis
        self._monotonic = monotonic
        self._memory: dict[str, _Copy] = {}
        self._redis_down = False

    async def get(self, key: str) -> bytes | None:
        copy = self._memory.get(key)
        if copy and copy.expires_at <= self._monotonic():
            del self._memory[key]
            copy = None
        if copy and not copy.in_redis:
            return copy.value

        try:
            async with asyncio.timeout(REDIS_TIMEOUT_SECONDS):
                value = await self._redis.get(key)
        except (RedisError, OSError) as error:  # TimeoutError is an OSError
            self._redis_failed(error)
            return copy.value if copy else None
        self._redis_down = False
        return value.encode() if isinstance(value, str) else value

    async def set(self, key: str, value: bytes, *, ttl_seconds: int) -> None:
        copy = _Copy(value, self._monotonic() + ttl_seconds, in_redis=False)
        self._memory[key] = copy
        try:
            async with asyncio.timeout(REDIS_TIMEOUT_SECONDS):
                await self._redis.set(key, value, ex=ttl_seconds)
        except (RedisError, OSError) as error:
            self._redis_failed(error)
            return
        self._redis_down = False
        copy.in_redis = True

    def _redis_failed(self, error: Exception) -> None:
        """Log an outage once, when it starts."""
        if not self._redis_down:
            logger.warning("cache: redis down, using the copy in memory: %r", error)
        self._redis_down = True
