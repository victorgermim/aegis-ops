"""AegisOps LLM Gateway implementing Google ADK BaseLlm with budget guardrails, record/replay,
Redis-backed circuit breaker, and Azure OpenAI v1 multi-cloud failover."""

from __future__ import annotations

import asyncio
import json
import time
from collections.abc import AsyncGenerator
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import httpx
import structlog
from google.adk.models.base_llm import BaseLlm
from google.adk.models.llm_request import LlmRequest
from google.adk.models.llm_response import LlmResponse
from google.genai import types
from opentelemetry import trace
from pydantic import PrivateAttr

from aegis_core.config import Settings

from .circuit_breaker import RedisCircuitBreaker
from .failover import RetryableProviderError

logger = structlog.get_logger(__name__)
tracer = trace.get_tracer(__name__)


class BudgetExceededError(RuntimeError):
    """Raised when an incident exceeds its configured time, call, or token budget."""


@dataclass
class RunTelemetry:
    """Mutable per-incident telemetry accumulated by the LLM gateway."""

    provider: str
    model: str
    llm_calls: int = 0
    input_tokens: int = 0
    output_tokens: int = 0
    estimated_cost_usd: float = 0.0
    failover_used: bool = False
    started_at: float = field(default_factory=time.monotonic)

    @property
    def total_tokens(self) -> int:
        return self.input_tokens + self.output_tokens

    @property
    def duration_ms(self) -> int:
        return int((time.monotonic() - self.started_at) * 1000)


class AegisLlmGateway(BaseLlm):
    """ADK BaseLlm gateway supporting deterministic replay (zero-cost CI) and live multi-cloud failover."""

    model: str = "gemini-3.8-flash"

    _settings: Settings = PrivateAttr()
    _telemetry: RunTelemetry = PrivateAttr()
    _replay_script: list[dict[str, Any]] = PrivateAttr(default_factory=list)
    _replay_cursor: int = PrivateAttr(default=0)
    _circuit_breaker: RedisCircuitBreaker = PrivateAttr()
    _azure_transport: httpx.AsyncBaseTransport | None = PrivateAttr(default=None)

    def __init__(
        self,
        settings: Settings,
        *,
        scenario_id: str | None = None,
        scenarios_dir: str | Path | None = None,
        replay_script: list[dict[str, Any]] | None = None,
        circuit_breaker: RedisCircuitBreaker | None = None,
        azure_transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        super().__init__(model=settings.gemini_model)
        self._settings = settings
        provider = "replay" if settings.llm_mode == "replay" else settings.llm_primary_provider
        self._telemetry = RunTelemetry(provider=provider, model=settings.gemini_model)
        self._replay_cursor = 0
        self._circuit_breaker = circuit_breaker or RedisCircuitBreaker("gemini-primary")
        self._azure_transport = azure_transport
        self._replay_script = []
        if settings.llm_mode == "replay":
            if replay_script is not None:
                self._replay_script = list(replay_script)
            else:
                base_dir = Path(scenarios_dir or settings.scenarios_dir)
                self._replay_script = self._load_replay_script(base_dir, scenario_id)

    @property
    def telemetry(self) -> RunTelemetry:
        return self._telemetry

    @classmethod
    def supported_models(cls) -> list[str]:
        return [r".*"]

    def _load_replay_script(
        self, scenarios_dir: Path, scenario_id: str | None
    ) -> list[dict[str, Any]]:
        if scenario_id:
            path = scenarios_dir / scenario_id / "replay.json"
            if path.exists():
                data: list[dict[str, Any]] = json.loads(path.read_text(encoding="utf-8"))
                return data
        return [
            {
                "text": json.dumps(
                    {
                        "severity": "SEV3",
                        "service": "payments-api",
                        "category": "latency",
                        "summary": "Elevated latency detected on payments-api.",
                        "hypotheses": ["Downstream slowness"],
                    }
                ),
                "input_tokens": 120,
                "output_tokens": 60,
            },
            {
                "tool_calls": [
                    {
                        "name": "get_service_metrics",
                        "args": {"service": "payments-api", "window_minutes": 15},
                    }
                ],
                "input_tokens": 180,
                "output_tokens": 40,
            },
            {
                "text": json.dumps(
                    {
                        "root_cause": "Transient downstream saturation; metrics now stabilizing.",
                        "confidence": 0.82,
                        "evidence": ["p99 latency returned to 210ms"],
                        "citations": [],
                        "tools_used": ["get_service_metrics"],
                    }
                ),
                "input_tokens": 220,
                "output_tokens": 90,
            },
            {
                "text": json.dumps(
                    {
                        "summary": "No automated remediation required; continue monitoring.",
                        "actions": [],
                        "rollback_notes": "N/A",
                    }
                ),
                "input_tokens": 200,
                "output_tokens": 50,
            },
        ]

    def _check_budget(self) -> None:
        elapsed = time.monotonic() - self._telemetry.started_at
        if elapsed > self._settings.incident_max_duration_seconds:
            msg = f"Incident time budget exceeded ({elapsed:.1f}s > {self._settings.incident_max_duration_seconds}s)"
            raise BudgetExceededError(msg)
        if self._telemetry.llm_calls >= self._settings.incident_max_llm_calls:
            msg = f"Incident LLM call budget exceeded ({self._telemetry.llm_calls})"
            raise BudgetExceededError(msg)
        if self._telemetry.total_tokens >= self._settings.incident_max_tokens:
            msg = f"Incident token budget exceeded ({self._telemetry.total_tokens})"
            raise BudgetExceededError(msg)

    def _record_usage(
        self,
        input_tokens: int,
        output_tokens: int,
        *,
        provider: str | None = None,
        model: str | None = None,
        failover_used: bool = False,
    ) -> float:
        if provider:
            self._telemetry.provider = provider
        if model:
            self._telemetry.model = model
        if failover_used:
            self._telemetry.failover_used = True
        self._telemetry.llm_calls += 1
        self._telemetry.input_tokens += input_tokens
        self._telemetry.output_tokens += output_tokens
        in_rate, out_rate = (0.25, 1.00) if failover_used else (0.15, 0.60)
        step_cost = (input_tokens * in_rate + output_tokens * out_rate) / 1_000_000
        self._telemetry.estimated_cost_usd += step_cost
        return step_cost

    async def generate_content_async(
        self,
        llm_request: LlmRequest,
        stream: bool = False,
    ) -> AsyncGenerator[LlmResponse, None]:
        self._check_budget()
        with tracer.start_as_current_span("gen_ai.chat") as span:
            if self._settings.llm_mode == "replay":
                resp, in_tok, out_tok, cost = self._next_replay_response()
                span.set_attribute("gen_ai.system", "aegis_replay")
                span.set_attribute("gen_ai.request.model", self._settings.gemini_model)
                span.set_attribute("gen_ai.usage.input_tokens", in_tok)
                span.set_attribute("gen_ai.usage.output_tokens", out_tok)
                span.set_attribute("aegis.estimated_cost_usd", cost)
                yield resp
                return

            resp, in_tok, out_tok, cost, used_failover = await self._call_live_with_failover(
                llm_request
            )
            span.set_attribute(
                "gen_ai.system", "azure_openai" if used_failover else "google_vertex_ai"
            )
            span.set_attribute("gen_ai.request.model", self._telemetry.model)
            span.set_attribute("gen_ai.usage.input_tokens", in_tok)
            span.set_attribute("gen_ai.usage.output_tokens", out_tok)
            span.set_attribute("aegis.failover_used", used_failover)
            span.set_attribute("aegis.estimated_cost_usd", cost)
            yield resp

    def _next_replay_response(self) -> tuple[LlmResponse, int, int, float]:
        if self._replay_cursor >= len(self._replay_script):
            msg = f"Replay script exhausted at step {self._replay_cursor}"
            raise RuntimeError(msg)
        step = self._replay_script[self._replay_cursor]
        self._replay_cursor += 1
        in_tok = int(step.get("input_tokens", 100))
        out_tok = int(step.get("output_tokens", 50))
        cost = self._record_usage(in_tok, out_tok)

        parts: list[types.Part] = []
        if "tool_calls" in step:
            for call in step["tool_calls"]:
                parts.append(
                    types.Part(
                        function_call=types.FunctionCall(
                            name=call["name"],
                            args=call.get("args", {}),
                        )
                    )
                )
        if "text" in step:
            text_val = step["text"] if isinstance(step["text"], str) else json.dumps(step["text"])
            parts.append(types.Part(text=text_val))

        return (
            LlmResponse(
                content=types.Content(role="model", parts=parts),
                usage_metadata=types.GenerateContentResponseUsageMetadata(
                    prompt_token_count=in_tok,
                    candidates_token_count=out_tok,
                    total_token_count=in_tok + out_tok,
                ),
                turn_complete=True,
            ),
            in_tok,
            out_tok,
            cost,
        )

    async def _call_live_with_failover(
        self,
        llm_request: LlmRequest,
    ) -> tuple[LlmResponse, int, int, float, bool]:
        if not await self._circuit_breaker.is_open():
            for attempt in range(2):
                try:
                    resp, in_tok, out_tok = await self._call_live_gemini(llm_request)
                    await self._circuit_breaker.record_success()
                    cost = self._record_usage(
                        in_tok,
                        out_tok,
                        provider="google",
                        model=self._settings.gemini_model,
                        failover_used=False,
                    )
                    return resp, in_tok, out_tok, cost, False
                except RetryableProviderError as exc:
                    if attempt == 0:
                        await asyncio.sleep(0.05)
                        continue
                    await self._circuit_breaker.record_failure()
                    logger.warning(
                        "adk_gateway_primary_failed_failing_over_to_azure",
                        error=str(exc),
                        status_code=exc.status_code,
                    )
        else:
            logger.info("adk_gateway_circuit_open_routing_to_azure")

        resp, in_tok, out_tok = await self._call_live_azure_v1(llm_request)
        cost = self._record_usage(
            in_tok,
            out_tok,
            provider="azure_openai",
            model=self._settings.azure_openai_deployment,
            failover_used=True,
        )
        return resp, in_tok, out_tok, cost, True

    async def _call_live_gemini(self, llm_request: LlmRequest) -> tuple[LlmResponse, int, int]:
        from google import genai

        try:
            if self._settings.google_genai_use_vertexai:
                client = genai.Client(
                    vertexai=True,
                    project=self._settings.gcp_project_id,
                    location=self._settings.google_cloud_location,
                )
            else:
                client = genai.Client(api_key=self._settings.google_api_key)

            response = await client.aio.models.generate_content(
                model=self._settings.gemini_model,
                contents=llm_request.contents,
                config=llm_request.config,
            )
            usage = response.usage_metadata
            in_tok = int(usage.prompt_token_count or 0) if usage else 0
            out_tok = int(usage.candidates_token_count or 0) if usage else 0
            candidate = response.candidates[0] if response.candidates else None
            content = candidate.content if candidate else types.Content(role="model", parts=[])
            return LlmResponse(content=content, turn_complete=True), in_tok, out_tok
        except Exception as exc:
            raise RetryableProviderError(
                f"Gemini live call failed: {exc}", status_code=503
            ) from exc

    async def _call_live_azure_v1(self, llm_request: LlmRequest) -> tuple[LlmResponse, int, int]:
        base_url = (
            self._settings.azure_openai_base_url or "https://mock-azure.openai.azure.com/openai/v1/"
        ).rstrip("/")
        url = f"{base_url}/chat/completions"
        messages: list[dict[str, Any]] = []

        sys_inst = getattr(llm_request.config, "system_instruction", None)
        if sys_inst:
            messages.append({"role": "system", "content": str(sys_inst)})

        for content in llm_request.contents or []:
            role = "assistant" if content.role == "model" else "user"
            text_chunks: list[str] = []
            for part in content.parts or []:
                if part.text:
                    text_chunks.append(part.text)
                elif part.function_response:
                    text_chunks.append(
                        f"Tool {part.function_response.name} result: "
                        f"{json.dumps(part.function_response.response)}"
                    )
            if text_chunks:
                messages.append({"role": role, "content": "\n".join(text_chunks)})

        payload: dict[str, Any] = {
            "model": self._settings.azure_openai_deployment,
            "messages": messages,
            "temperature": 0.0,
        }

        openai_tools: list[dict[str, Any]] = []
        cfg_tools = getattr(llm_request.config, "tools", None) or []
        for tool_obj in cfg_tools:
            decls = getattr(tool_obj, "function_declarations", None) or []
            for decl in decls:
                params_schema = (
                    decl.parameters.model_dump(exclude_none=True)
                    if getattr(decl, "parameters", None) is not None
                    else {"type": "object", "properties": {}}
                )
                openai_tools.append(
                    {
                        "type": "function",
                        "function": {
                            "name": decl.name,
                            "description": getattr(decl, "description", "") or "",
                            "parameters": params_schema,
                        },
                    }
                )
        if openai_tools:
            payload["tools"] = openai_tools
        elif getattr(llm_request.config, "response_mime_type", None) == "application/json":
            payload["response_format"] = {"type": "json_object"}

        headers = {
            "Content-Type": "application/json",
            "api-key": self._settings.azure_openai_api_key or "mock-key",
        }
        async with httpx.AsyncClient(transport=self._azure_transport, timeout=30.0) as client:
            resp = await client.post(url, json=payload, headers=headers)
            resp.raise_for_status()
            data = resp.json()

        msg = data["choices"][0]["message"]
        parts: list[types.Part] = []
        for tc in msg.get("tool_calls") or []:
            fn = tc.get("function", {})
            raw_args = fn.get("arguments", "{}")
            parsed_args = json.loads(raw_args) if isinstance(raw_args, str) else raw_args
            parts.append(
                types.Part(
                    function_call=types.FunctionCall(
                        name=str(fn.get("name", "")),
                        args=parsed_args,
                    )
                )
            )
        if msg.get("content"):
            parts.append(types.Part(text=str(msg["content"])))

        usage = data.get("usage", {})
        return (
            LlmResponse(
                content=types.Content(role="model", parts=parts),
                turn_complete=True,
            ),
            int(usage.get("prompt_tokens", 0)),
            int(usage.get("completion_tokens", 0)),
        )
