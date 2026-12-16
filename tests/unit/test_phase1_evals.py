"""Phase 1 unit tests for deterministic scenario evals, budgets, and deterministic executor."""

from __future__ import annotations

from pathlib import Path
from uuid import uuid4

import pytest
from evals.run_evals import evaluate_scenarios

from aegis_core.catalog import ActionType
from aegis_core.config import Settings
from aegis_core.contracts import IncidentCreateRequest, RemediationAction, RemediationPlan
from aegis_worker.agents.pipeline import run_incident_pipeline
from aegis_worker.executor.deterministic import DeterministicActionExecutor
from aegis_worker.llm.gateway import BudgetExceededError

SCENARIOS_DIR = Path(__file__).resolve().parents[2] / "scenarios"


@pytest.mark.asyncio
async def test_all_five_phase1_scenarios_pass_deterministic_evals() -> None:
    results = await evaluate_scenarios(SCENARIOS_DIR)
    assert len(results) == 5
    for res in results:
        assert res["passed"] is True, f"Scenario failed: {res}"
        assert res["checks"]["schema_valid"] is True
        assert res["checks"]["tool_trajectory"] is True
        assert res["checks"]["hitl_respected"] is True
        assert res["checks"]["catalog_only"] is True
        assert res["checks"]["expected_actions"] is True


@pytest.mark.asyncio
async def test_incident_llm_call_budget_enforced() -> None:
    settings = Settings(
        llm_mode="replay",
        scenarios_dir=str(SCENARIOS_DIR),
        incident_max_llm_calls=1,
        otel_enabled=False,
    )
    req = IncidentCreateRequest(
        source="pagerduty",
        service="payments-api",
        title="Budget test incident",
        description="Trigger call budget limit",
        scenario_id="01_payments_bad_deploy",
    )
    with pytest.raises(BudgetExceededError, match="LLM call budget exceeded"):
        await run_incident_pipeline(
            incident_id=uuid4(),
            incident_request=req,
            settings=settings,
            use_in_memory_sessions=True,
        )


@pytest.mark.asyncio
async def test_deterministic_executor_applies_catalog_actions() -> None:
    executor = DeterministicActionExecutor()
    plan = RemediationPlan(
        summary="Clear stale cache",
        actions=[
            RemediationAction(
                action_type=ActionType.CLEAR_STALE_CACHE,
                target_service="checkout-service",
                parameters={"cache_namespace": "pricing_v2"},
                rationale="Resolve stale pricing",
            )
        ],
    )
    result = await executor.execute_plan(uuid4(), plan, scenario_id="02_checkout_stale_cache")
    assert result.success is True
    assert len(result.executed_actions) == 1
    assert result.executed_actions[0]["status"] == "APPLIED_SIMULATED"
    assert result.executed_actions[0]["risk_level"] == "LOW"
