"""Deterministic remediation action executor operating outside the LLM."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any
from uuid import UUID

import structlog

from aegis_core.catalog import ACTION_CATALOG, validate_action_parameters, validate_target_service
from aegis_core.contracts import ExecutionResult, RemediationPlan

logger = structlog.get_logger(__name__)


class DeterministicActionExecutor:
    """Applies validated catalog actions to the simulated environment with full auditability."""

    async def execute_plan(
        self,
        incident_id: UUID,
        plan: RemediationPlan,
        scenario_id: str | None = None,
    ) -> ExecutionResult:
        executed: list[dict[str, Any]] = []
        for action in plan.actions:
            # Defense-in-depth: re-verify action against immutable catalog before executing
            spec = ACTION_CATALOG[action.action_type]
            validate_target_service(action.target_service)
            normalized_params = validate_action_parameters(action.action_type, action.parameters)

            step_record = {
                "action_type": action.action_type.value,
                "risk_level": spec.risk_level.value,
                "target_service": action.target_service,
                "parameters": normalized_params,
                "scenario_id": scenario_id,
                "status": "APPLIED_SIMULATED",
                "applied_at": datetime.now(UTC).isoformat(),
            }
            executed.append(step_record)
            logger.info(
                "remediation_action_executed",
                incident_id=str(incident_id),
                action_type=action.action_type.value,
                target_service=action.target_service,
                risk_level=spec.risk_level.value,
            )

        return ExecutionResult(
            incident_id=incident_id,
            executed_actions=executed,
            success=True,
            details=f"Executed {len(executed)} catalog action(s) in simulated environment.",
        )
