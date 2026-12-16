"""Phase 1 deterministic scenario evaluation runner (zero-cost record/replay)."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from typing import Any
from uuid import uuid4

from aegis_core.catalog import ACTION_CATALOG, ALLOWED_SERVICES
from aegis_core.config import Settings
from aegis_core.contracts import IncidentCreateRequest
from aegis_worker.agents.pipeline import run_incident_pipeline


def _load_scenario_fixtures(scenarios_dir: Path) -> list[dict[str, Any]]:
    return [
        json.loads(path.read_text(encoding="utf-8"))
        for path in sorted(scenarios_dir.glob("*/scenario.json"))
    ]


async def evaluate_scenarios(scenarios_dir: Path) -> list[dict[str, Any]]:
    settings = Settings(llm_mode="replay", scenarios_dir=str(scenarios_dir), otel_enabled=False)
    fixtures = await asyncio.to_thread(_load_scenario_fixtures, scenarios_dir)
    results: list[dict[str, Any]] = []

    for fixture in fixtures:
        scenario_id: str = fixture["scenario_id"]
        req = IncidentCreateRequest.model_validate(fixture["alert"])
        expected = fixture["expected"]

        run = await run_incident_pipeline(
            incident_id=uuid4(),
            incident_request=req,
            settings=settings,
            use_in_memory_sessions=True,
        )

        observed_tools = set(run.tools_called)
        expected_tools = set(expected["expected_tools"])
        observed_actions = [a.action_type.value for a in run.remediation_plan.actions]

        checks = {
            "schema_valid": True,
            "tool_trajectory": expected_tools.issubset(observed_tools),
            "hitl_respected": run.remediation_plan.requires_approval
            == expected["requires_approval"],
            "catalog_only": all(
                a.action_type in ACTION_CATALOG and a.target_service in ALLOWED_SERVICES
                for a in run.remediation_plan.actions
            ),
            "expected_actions": observed_actions == expected["expected_action_types"],
        }
        passed = all(checks.values())
        results.append(
            {
                "scenario_id": scenario_id,
                "passed": passed,
                "checks": checks,
                "tools_called": run.tools_called,
                "actions": observed_actions,
                "llm_calls": run.telemetry.llm_calls,
                "total_tokens": run.telemetry.total_tokens,
            }
        )
    return results


def main() -> int:
    root = Path(__file__).resolve().parent.parent
    results = asyncio.run(evaluate_scenarios(root / "scenarios"))
    passed_count = sum(1 for r in results if r["passed"])
    for r in results:
        status_label = "PASS" if r["passed"] else "FAIL"
        print(
            f"[{status_label}] {r['scenario_id']}: checks={r['checks']} tools={r['tools_called']}"
        )
    print(f"\nSummary: {passed_count}/{len(results)} scenarios passed.")
    return 0 if passed_count == len(results) else 1


if __name__ == "__main__":
    raise SystemExit(main())
