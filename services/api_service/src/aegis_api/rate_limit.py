"""Redis-backed distributed rate limiter with in-memory fallback."""

from __future__ import annotations

import time
from collections import defaultdict

import redis.asyncio as aioredis
import structlog

logger = structlog.get_logger(__name__)


class RedisRateLimiter:
    """Fixed-window distributed rate limiter backed by Redis."""

    def __init__(self, redis_client: aioredis.Redis | None = None) -> None:
        self._redis = redis_client
        self._fallback_counts: dict[str, tuple[int, float]] = defaultdict(lambda: (0, 0.0))

    async def allow(self, key: str, limit: int, window_seconds: int = 60) -> bool:
        if self._redis is not None:
            try:
                redis_key = f"aegis:rl:{key}"
                count = await self._redis.incr(redis_key)
                if count == 1:
                    await self._redis.expire(redis_key, window_seconds)
                return int(count) <= limit
            except Exception as exc:
                logger.warning("redis_rate_limiter_fallback", error=str(exc))

        now = time.monotonic()
        count, reset_at = self._fallback_counts[key]
        if now >= reset_at:
            self._fallback_counts[key] = (1, now + window_seconds)
            return True
        new_count = count + 1
        self._fallback_counts[key] = (new_count, reset_at)
        return new_count <= limit
