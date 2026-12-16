"""Redis-backed distributed circuit breaker with graceful in-memory fallback."""

from __future__ import annotations

import time

import redis.asyncio as aioredis
import structlog

logger = structlog.get_logger(__name__)


class RedisCircuitBreaker:
    """Shared circuit breaker surviving Cloud Run scale-to-zero and multi-instance scaling."""

    def __init__(
        self,
        name: str,
        *,
        redis_client: aioredis.Redis | None = None,
        failure_threshold: int = 3,
        recovery_timeout_seconds: float = 30.0,
    ) -> None:
        self._name = name
        self._redis = redis_client
        self._failure_threshold = failure_threshold
        self._recovery_timeout = recovery_timeout_seconds
        self._local_failures = 0
        self._local_open_until = 0.0

    @property
    def _fail_key(self) -> str:
        return f"aegis:cb:{self._name}:failures"

    @property
    def _open_key(self) -> str:
        return f"aegis:cb:{self._name}:open_until"

    async def is_open(self) -> bool:
        now = time.time()
        if self._redis is not None:
            try:
                raw = await self._redis.get(self._open_key)
                if raw is not None:
                    return float(raw) > now
                return False
            except Exception as exc:
                logger.warning("redis_cb_is_open_fallback", name=self._name, error=str(exc))
        return self._local_open_until > now

    async def record_success(self) -> None:
        self._local_failures = 0
        self._local_open_until = 0.0
        if self._redis is not None:
            try:
                await self._redis.delete(self._fail_key, self._open_key)
            except Exception as exc:
                logger.warning("redis_cb_success_fallback", name=self._name, error=str(exc))

    async def record_failure(self) -> bool:
        """Record a provider failure; returns True if the circuit is now OPEN."""
        now = time.time()
        if self._redis is not None:
            try:
                count = int(await self._redis.incr(self._fail_key))
                await self._redis.expire(self._fail_key, max(int(self._recovery_timeout * 2), 60))
                if count >= self._failure_threshold:
                    open_until = now + self._recovery_timeout
                    await self._redis.set(
                        self._open_key,
                        f"{open_until:.3f}",
                        ex=max(int(self._recovery_timeout) + 5, 10),
                    )
                    logger.warning(
                        "circuit_breaker_opened",
                        name=self._name,
                        failures=count,
                        recovery_seconds=self._recovery_timeout,
                    )
                    return True
                return False
            except Exception as exc:
                logger.warning("redis_cb_failure_fallback", name=self._name, error=str(exc))

        self._local_failures += 1
        if self._local_failures >= self._failure_threshold:
            self._local_open_until = now + self._recovery_timeout
            return True
        return False

    async def reset(self) -> None:
        await self.record_success()
