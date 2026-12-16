"""Simulated read-only operational tool backend driven by scenario fixtures."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any


class SimulatedToolBackend:
    """Serves read-only operational data from scenarios/<scenario_id>/scenario.json."""

    def __init__(
        self,
        scenarios_dir: str | Path,
        scenario_id: str | None = None,
        *,
        fixture_override: dict[str, Any] | None = None,
    ) -> None:
        self._scenarios_dir = Path(scenarios_dir)
        self._scenario_id = scenario_id
        self.tools_called: list[str] = []
        self._fixture = (
            fixture_override if fixture_override is not None else self._load_fixture(scenario_id)
        )

    def _load_fixture(self, scenario_id: str | None) -> dict[str, Any]:
        if scenario_id:
            path = self._scenarios_dir / scenario_id / "scenario.json"
            if path.exists():
                data: dict[str, Any] = json.loads(path.read_text(encoding="utf-8"))
                return data
        return {
            "tools": {
                "metrics": {"error_rate_pct": 1.2, "p99_latency_ms": 210, "cpu_pct": 42},
                "deployments": [],
                "tickets": [],
            }
        }

    async def get_service_metrics(self, service: str, window_minutes: int = 15) -> dict[str, Any]:
        self.tools_called.append("get_service_metrics")
        metrics = dict(self._fixture.get("tools", {}).get("metrics", {}))
        metrics.setdefault("service", service)
        metrics.setdefault("window_minutes", window_minutes)
        return metrics

    async def get_recent_deployments(self, service: str, limit: int = 5) -> list[dict[str, Any]]:
        self.tools_called.append("get_recent_deployments")
        deployments: list[dict[str, Any]] = list(
            self._fixture.get("tools", {}).get("deployments", [])
        )
        return deployments[:limit]

    async def search_tickets(self, query: str, service: str | None = None) -> list[dict[str, Any]]:
        self.tools_called.append("search_tickets")
        tickets: list[dict[str, Any]] = list(self._fixture.get("tools", {}).get("tickets", []))
        if service:
            filtered = [t for t in tickets if t.get("service") in (None, service)]
            return filtered if filtered else tickets
        return tickets
