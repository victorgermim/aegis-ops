"""Light load & chaos failover benchmark for AegisOps (zero-cost local execution)."""

from __future__ import annotations

import asyncio
import statistics
import time
from uuid import uuid4

import httpx
import redis.asyncio as aioredis
from httpx import ASGITransport

from aegis_api.main import create_app as create_api_app
from aegis_core.config import Settings
from aegis_core.contracts import IncidentEvent
from aegis_core.db import create_engine
from aegis_worker.llm.circuit_breaker import RedisCircuitBreaker
from aegis_worker.llm.failover import MultiCloudLlmClient, RetryableProviderError


class _NoopEventBus:
    async def publish(self, _topic: str, event: IncidentEvent) -> str:
        return str(event.event_id)


async def run_ingest_load_test(total_requests: int = 30) -> dict[str, float]:
    cfg = Settings(llm_mode="replay", otel_enabled=False, api_rate_limit_per_minute=1000)
    engine = create_engine(cfg.database_url)
    api_app = create_api_app(cfg, engine=engine, event_bus=_NoopEventBus())
    latencies_ms: list[float] = []
    errors = 0

    try:
        async with httpx.AsyncClient(
            transport=ASGITransport(app=api_app), base_url="http://load-api"
        ) as client:
            t0 = time.perf_counter()

            async def _one(i: int) -> None:
                nonlocal errors
                start = time.perf_counter()
                resp = await client.post(
                    "/v1/incidents",
                    json={
                        "source": "load-test",
                        "service": "payments-api",
                        "title": f"Load test alert #{i}",
                        "description": "Synthetic load test payload for latency measurement.",
                        "severity": "SEV3",
                        "scenario_id": "04_search_transient_spike",
                    },
                    headers={
                        "X-API-Key": cfg.api_ingest_key,
                        "Idempotency-Key": f"load-{uuid4().hex}",
                    },
                )
                latencies_ms.append((time.perf_counter() - start) * 1000)
                if resp.status_code != 202:
                    errors += 1

            await asyncio.gather(*(_one(i) for i in range(total_requests)))
            elapsed = time.perf_counter() - t0
    finally:
        await engine.dispose()

    latencies_ms.sort()
    p50 = statistics.median(latencies_ms)
    p95 = latencies_ms[int(len(latencies_ms) * 0.95) - 1]
    p99 = latencies_ms[-1]
    return {
        "requests": float(total_requests),
        "errors": float(errors),
        "rps": round(total_requests / max(elapsed, 0.001), 2),
        "p50_ms": round(p50, 1),
        "p95_ms": round(p95, 1),
        "p99_ms": round(p99, 1),
    }


async def run_chaos_failover_test(total_calls: int = 20) -> dict[str, float]:
    cfg = Settings(
        llm_mode="live",
        azure_openai_base_url="https://chaos-mock.openai.azure.com/openai/v1/",
        azure_openai_deployment="gpt-5.4-mini",
        otel_enabled=False,
    )
    redis_client = aioredis.from_url(cfg.redis_url)
    cb = RedisCircuitBreaker(
        f"chaos-{uuid4().hex[:8]}",
        redis_client=redis_client,
        failure_threshold=3,
        recovery_timeout_seconds=15.0,
    )
    primary_attempts = 0

    async def _outage_primary(_prompt: str, _sys: str) -> tuple[str, int, int]:
        nonlocal primary_attempts
        primary_attempts += 1
        raise RetryableProviderError("Simulated 503 Vertex AI outage", status_code=503)

    def _azure_handler(_req: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "choices": [{"message": {"content": "Azure fallback healthy"}}],
                "usage": {"prompt_tokens": 90, "completion_tokens": 30},
            },
        )

    client = MultiCloudLlmClient(
        cfg,
        circuit_breaker=cb,
        primary_fn=_outage_primary,
        azure_transport=httpx.MockTransport(_azure_handler),
        max_retries=1,
        base_backoff_seconds=0.005,
    )

    failovers = 0
    latencies_ms: list[float] = []
    try:
        for i in range(total_calls):
            start = time.perf_counter()
            res = await client.generate(f"Chaos incident #{i}")
            latencies_ms.append((time.perf_counter() - start) * 1000)
            if res.failover_used and res.provider == "azure_openai":
                failovers += 1
    finally:
        await cb.reset()
        await redis_client.aclose()

    return {
        "total_calls": float(total_calls),
        "successful_failovers": float(failovers),
        "primary_attempts_before_open": float(primary_attempts),
        "p50_ms": round(statistics.median(latencies_ms), 2),
    }


async def _run_all() -> None:
    load = await run_ingest_load_test(30)
    chaos = await run_chaos_failover_test(20)
    print("LOAD_BENCHMARK:", load)
    print("CHAOS_FAILOVER_BENCHMARK:", chaos)


if __name__ == "__main__":
    asyncio.run(_run_all())
