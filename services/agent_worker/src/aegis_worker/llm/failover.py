"""Multi-cloud LLM failover client: Primary (Gemini/Vertex) -> Fallback (Azure OpenAI v1 API)."""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Any

import httpx
import structlog
from opentelemetry import trace

from aegis_core.config import Settings

from .circuit_breaker import RedisCircuitBreaker

logger = structlog.get_logger(__name__)
tracer = trace.get_tracer(__name__)


class RetryableProviderError(RuntimeError):
    """Raised on transient 429, 5xx, or timeout errors from an LLM provider."""

    def __init__(self, message: str, status_code: int | None = None) -> None:
        super().__init__(message)
        self.status_code = status_code


@dataclass(frozen=True)
class MultiCloudResponse:
    text: str
    provider: str
    model: str
    input_tokens: int
    output_tokens: int
    estimated_cost_usd: float
    failover_used: bool


PrimaryCallable = Callable[[str, str], Awaitable[tuple[str, int, int]]]


class MultiCloudLlmClient:
    """Shared resilient LLM client for ADK & LangGraph with Redis circuit breaker and Azure v1 failover."""

    def __init__(
        self,
        settings: Settings,
        *,
        circuit_breaker: RedisCircuitBreaker,
        primary_fn: PrimaryCallable | None = None,
        azure_transport: httpx.AsyncBaseTransport | None = None,
        max_retries: int = 2,
        base_backoff_seconds: float = 0.05,
        timeout_seconds: float = 30.0,
    ) -> None:
        self._settings = settings
        self._cb = circuit_breaker
        self._primary_fn = primary_fn
        self._azure_transport = azure_transport
        self._max_retries = max_retries
        self._base_backoff = base_backoff_seconds
        self._timeout = timeout_seconds

    async def generate(self, prompt: str, *, system_instruction: str = "") -> MultiCloudResponse:
        with tracer.start_as_current_span("llm.multicloud_generate") as span:
            if not await self._cb.is_open():
                try:
                    text_out, in_tok, out_tok = await self._call_primary_with_retry(
                        prompt, system_instruction
                    )
                    await self._cb.record_success()
                    cost = (in_tok * 0.15 + out_tok * 0.60) / 1_000_000
                    span.set_attribute("gen_ai.system", "google_vertex_ai")
                    span.set_attribute("gen_ai.request.model", self._settings.gemini_model)
                    span.set_attribute("gen_ai.usage.input_tokens", in_tok)
                    span.set_attribute("gen_ai.usage.output_tokens", out_tok)
                    span.set_attribute("aegis.failover_used", False)
                    span.set_attribute("aegis.estimated_cost_usd", cost)
                    return MultiCloudResponse(
                        text=text_out,
                        provider="google",
                        model=self._settings.gemini_model,
                        input_tokens=in_tok,
                        output_tokens=out_tok,
                        estimated_cost_usd=cost,
                        failover_used=False,
                    )
                except RetryableProviderError as exc:
                    await self._cb.record_failure()
                    logger.warning(
                        "primary_llm_failed_initiating_failover",
                        error=str(exc),
                        status_code=exc.status_code,
                    )
            else:
                logger.info("primary_circuit_open_routing_directly_to_azure")

            # Fallback to Azure OpenAI v1 data-plane API
            text_out, in_tok, out_tok = await self._call_azure_v1(prompt, system_instruction)
            cost = (in_tok * 0.25 + out_tok * 1.00) / 1_000_000
            span.set_attribute("gen_ai.system", "azure_openai")
            span.set_attribute("gen_ai.request.model", self._settings.azure_openai_deployment)
            span.set_attribute("gen_ai.usage.input_tokens", in_tok)
            span.set_attribute("gen_ai.usage.output_tokens", out_tok)
            span.set_attribute("aegis.failover_used", True)
            span.set_attribute("aegis.estimated_cost_usd", cost)
            return MultiCloudResponse(
                text=text_out,
                provider="azure_openai",
                model=self._settings.azure_openai_deployment,
                input_tokens=in_tok,
                output_tokens=out_tok,
                estimated_cost_usd=cost,
                failover_used=True,
            )

    async def _call_primary_with_retry(
        self, prompt: str, system_instruction: str
    ) -> tuple[str, int, int]:
        last_exc: RetryableProviderError | None = None
        for attempt in range(self._max_retries + 1):
            try:
                if self._primary_fn is not None:
                    return await asyncio.wait_for(
                        self._primary_fn(prompt, system_instruction),
                        timeout=self._timeout,
                    )
                return await self._call_live_gemini(prompt, system_instruction)
            except TimeoutError as exc:
                last_exc = RetryableProviderError("Primary provider timeout", status_code=504)
                if attempt < self._max_retries:
                    await asyncio.sleep(self._base_backoff * (2**attempt))
                else:
                    raise last_exc from exc
            except RetryableProviderError as exc:
                last_exc = exc
                if attempt < self._max_retries:
                    await asyncio.sleep(self._base_backoff * (2**attempt))
                else:
                    raise
        assert last_exc is not None  # noqa: S101
        raise last_exc

    async def _call_live_gemini(self, prompt: str, system_instruction: str) -> tuple[str, int, int]:
        from google import genai
        from google.genai import types

        try:
            if self._settings.google_genai_use_vertexai:
                client = genai.Client(
                    vertexai=True,
                    project=self._settings.gcp_project_id,
                    location=self._settings.google_cloud_location,
                )
            else:
                client = genai.Client(api_key=self._settings.google_api_key)

            config = (
                types.GenerateContentConfig(system_instruction=system_instruction, temperature=0.0)
                if system_instruction
                else types.GenerateContentConfig(temperature=0.0)
            )
            resp = await client.aio.models.generate_content(
                model=self._settings.gemini_model,
                contents=prompt,
                config=config,
            )
            usage = resp.usage_metadata
            in_tok = int(usage.prompt_token_count or 0) if usage else 0
            out_tok = int(usage.candidates_token_count or 0) if usage else 0
            return (resp.text or ""), in_tok, out_tok
        except Exception as exc:
            raise RetryableProviderError(f"Gemini error: {exc}", status_code=503) from exc

    async def _call_azure_v1(self, prompt: str, system_instruction: str) -> tuple[str, int, int]:
        base_url = (
            self._settings.azure_openai_base_url or "https://mock-azure.openai.azure.com/openai/v1/"
        ).rstrip("/")
        url = f"{base_url}/chat/completions"
        messages: list[dict[str, str]] = []
        if system_instruction:
            messages.append({"role": "system", "content": system_instruction})
        messages.append({"role": "user", "content": prompt})

        payload: dict[str, Any] = {
            "model": self._settings.azure_openai_deployment,
            "messages": messages,
            "temperature": 0.0,
        }
        headers = {
            "Content-Type": "application/json",
            "api-key": self._settings.azure_openai_api_key or "mock-key",
        }
        async with httpx.AsyncClient(
            transport=self._azure_transport, timeout=self._timeout
        ) as client:
            resp = await client.post(url, json=payload, headers=headers)
            resp.raise_for_status()
            data = resp.json()
            content = str(data["choices"][0]["message"]["content"])
            usage = data.get("usage", {})
            return (
                content,
                int(usage.get("prompt_tokens", 0)),
                int(usage.get("completion_tokens", 0)),
            )
