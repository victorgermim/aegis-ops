"""Phase 4 integration tests for Redis-backed circuit breaker and Azure OpenAI v1 failover."""

from __future__ import annotations

from uuid import uuid4

import httpx
import pytest
import redis.asyncio as aioredis
from scripts.replay_dlq import replay_dlq

from aegis_core.config import Settings
from aegis_core.contracts import IncidentEvent
from aegis_core.pubsub import PubSubEventBus
from aegis_worker.llm.circuit_breaker import RedisCircuitBreaker
from aegis_worker.llm.failover import MultiCloudLlmClient, RetryableProviderError
from aegis_worker.llm.gateway import AegisLlmGateway


def _mock_azure_transport() -> httpx.MockTransport:
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path.endswith("/openai/v1/chat/completions")
        return httpx.Response(
            200,
            json={
                "choices": [{"message": {"content": "Azure OpenAI fallback diagnosis succeeded."}}],
                "usage": {"prompt_tokens": 110, "completion_tokens": 45},
            },
        )

    return httpx.MockTransport(handler)


@pytest.mark.asyncio
async def test_primary_outage_fails_over_to_azure_and_opens_shared_redis_circuit() -> None:
    cfg = Settings(
        llm_mode="live",
        azure_openai_base_url="https://aegis-test.openai.azure.com/openai/v1/",
        azure_openai_deployment="gpt-5.4-mini",
        otel_enabled=False,
    )
    redis_client = aioredis.from_url(cfg.redis_url)
    cb_name = f"test-gemini-{uuid4().hex[:8]}"
    cb_instance_1 = RedisCircuitBreaker(
        cb_name,
        redis_client=redis_client,
        failure_threshold=2,
        recovery_timeout_seconds=10.0,
    )
    cb_instance_2 = RedisCircuitBreaker(
        cb_name,
        redis_client=redis_client,
        failure_threshold=2,
        recovery_timeout_seconds=10.0,
    )

    primary_calls = 0

    async def failing_primary(_prompt: str, _sys: str) -> tuple[str, int, int]:
        nonlocal primary_calls
        primary_calls += 1
        raise RetryableProviderError("429 Resource Exhausted", status_code=429)

    client_1 = MultiCloudLlmClient(
        cfg,
        circuit_breaker=cb_instance_1,
        primary_fn=failing_primary,
        azure_transport=_mock_azure_transport(),
        max_retries=1,
        base_backoff_seconds=0.01,
    )
    client_2 = MultiCloudLlmClient(
        cfg,
        circuit_breaker=cb_instance_2,
        primary_fn=failing_primary,
        azure_transport=_mock_azure_transport(),
        max_retries=1,
        base_backoff_seconds=0.01,
    )

    try:
        # Failure 1 -> transparent failover to Azure
        r1 = await client_1.generate("Investigate payments-api 502")
        assert r1.provider == "azure_openai"
        assert r1.failover_used is True
        assert "fallback" in r1.text
        assert await cb_instance_1.is_open() is False

        # Failure 2 -> opens circuit in Redis
        r2 = await client_1.generate("Investigate payments-api 502 again")
        assert r2.provider == "azure_openai"
        assert r2.failover_used is True
        assert await cb_instance_1.is_open() is True
        calls_before_short_circuit = primary_calls

        # Instance 2 (simulating another Cloud Run replica) sees OPEN circuit in Redis
        # and routes directly to Azure with ZERO calls to the dead primary
        assert await cb_instance_2.is_open() is True
        r3 = await client_2.generate("Investigate checkout-service")
        assert r3.provider == "azure_openai"
        assert r3.failover_used is True
        assert primary_calls == calls_before_short_circuit
    finally:
        await cb_instance_1.reset()
        await redis_client.aclose()


@pytest.mark.asyncio
async def test_dlq_safe_replay_dry_run_and_execute() -> None:
    cfg = Settings(otel_enabled=False)
    assert cfg.pubsub_emulator_host is not None
    bus = PubSubEventBus(cfg.gcp_project_id, cfg.pubsub_emulator_host)
    ev = IncidentEvent(
        event_id=uuid4(),
        incident_id=uuid4(),
        event_type="incidents.created",
    )
    await bus.publish(cfg.pubsub_dlq_topic, ev)

    dry = await replay_dlq(
        emulator_host=cfg.pubsub_emulator_host,
        project_id=cfg.gcp_project_id,
        execute=False,
    )
    assert dry["inspected"] >= 1
    assert dry["replayed"] == 0

    executed = await replay_dlq(
        emulator_host=cfg.pubsub_emulator_host,
        project_id=cfg.gcp_project_id,
        execute=True,
    )
    assert executed["inspected"] >= 1
    assert executed["replayed"] >= 1


@pytest.mark.asyncio
async def test_adk_gateway_fails_over_to_azure_when_redis_circuit_is_open() -> None:
    from google.adk.models.llm_request import LlmRequest
    from google.genai import types

    cfg = Settings(
        llm_mode="live",
        azure_openai_base_url="https://aegis-test.openai.azure.com/openai/v1/",
        azure_openai_deployment="gpt-5.4-mini",
        otel_enabled=False,
    )
    redis_client = aioredis.from_url(cfg.redis_url)
    cb = RedisCircuitBreaker(
        f"test-adk-gw-{uuid4().hex[:8]}",
        redis_client=redis_client,
        failure_threshold=1,
        recovery_timeout_seconds=10.0,
    )
    try:
        await cb.record_failure()
        assert await cb.is_open() is True
        gateway = AegisLlmGateway(
            cfg,
            circuit_breaker=cb,
            azure_transport=_mock_azure_transport(),
        )
        req = LlmRequest(
            contents=[
                types.Content(
                    role="user",
                    parts=[types.Part(text="Diagnose payments-api 502")],
                )
            ]
        )
        responses = [r async for r in gateway.generate_content_async(req)]
        assert len(responses) == 1
        assert gateway.telemetry.provider == "azure_openai"
        assert gateway.telemetry.failover_used is True
    finally:
        await cb.reset()
        await redis_client.aclose()
