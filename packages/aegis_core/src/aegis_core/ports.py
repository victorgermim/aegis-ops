"""Hexagonal architecture ports (Protocol interfaces) for AegisOps."""

from __future__ import annotations

from typing import Any, Protocol
from uuid import UUID

from aegis_core.contracts import ExecutionResult, IncidentEvent, RemediationPlan


class EventBus(Protocol):
    """Publishes domain events to an asynchronous message broker."""

    async def publish(self, topic: str, event: IncidentEvent) -> str:
        """Publish an event and return the broker message ID."""
        ...


class ToolBackend(Protocol):
    """Read-only operational tool backend (simulated or real enterprise adapters)."""

    async def get_service_metrics(
        self, service: str, window_minutes: int = 15
    ) -> dict[str, Any]: ...

    async def get_recent_deployments(
        self, service: str, limit: int = 5
    ) -> list[dict[str, Any]]: ...

    async def search_tickets(
        self, query: str, service: str | None = None
    ) -> list[dict[str, Any]]: ...


class ActionExecutor(Protocol):
    """Deterministic executor that applies approved catalog actions."""

    async def execute_plan(
        self,
        incident_id: UUID,
        plan: RemediationPlan,
        scenario_id: str | None = None,
    ) -> ExecutionResult: ...


class RateLimiter(Protocol):
    """Distributed rate limiter for inbound API requests."""

    async def allow(self, key: str, limit: int, window_seconds: int = 60) -> bool: ...
