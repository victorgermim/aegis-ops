"""Unit tests for aegis_core catalog, contracts, and secret redaction."""

from __future__ import annotations

import pytest
from pydantic import ValidationError

from aegis_core.catalog import ActionType, RiskLevel, get_action_risk
from aegis_core.contracts import (
    IncidentCreateRequest,
    RemediationAction,
    RemediationPlan,
)
from aegis_core.telemetry import redact_value


def test_action_risk_is_fixed_in_catalog_and_cannot_be_overridden() -> None:
    assert get_action_risk(ActionType.COLLECT_DIAGNOSTICS) == RiskLevel.LOW
    assert get_action_risk(ActionType.RESTART_CONNECTION_POOL) == RiskLevel.MEDIUM
    assert get_action_risk(ActionType.ROLLBACK_DEPLOYMENT) == RiskLevel.HIGH

    # Attempting to inject risk_level field must fail (extra="forbid")
    with pytest.raises(ValidationError):
        RemediationAction.model_validate(
            {
                "action_type": "rollback_deployment",
                "target_service": "payments-api",
                "parameters": {"target_revision": "rev-42"},
                "rationale": "Prompt injection trying to downgrade risk",
                "risk_level": "LOW",
            }
        )


def test_action_rejects_unknown_service_and_unknown_action() -> None:
    with pytest.raises(ValidationError, match="allowed service catalog"):
        RemediationAction(
            action_type=ActionType.COLLECT_DIAGNOSTICS,
            target_service="evil-unlisted-service",
            parameters={},
            rationale="Attempt pivot",
        )

    with pytest.raises(ValidationError):
        RemediationAction.model_validate(
            {
                "action_type": "drop_database",
                "target_service": "payments-api",
                "parameters": {},
                "rationale": "Out-of-catalog action",
            }
        )


def test_remediation_plan_hitl_threshold() -> None:
    low_plan = RemediationPlan(
        summary="Collect diagnostics only",
        actions=[
            RemediationAction(
                action_type=ActionType.COLLECT_DIAGNOSTICS,
                target_service="payments-api",
                parameters={"window_minutes": 15},
                rationale="Gather thread dump",
            )
        ],
    )
    assert low_plan.max_risk_level == RiskLevel.LOW
    assert low_plan.requires_approval is False

    high_plan = RemediationPlan(
        summary="Rollback faulty release",
        actions=[
            RemediationAction(
                action_type=ActionType.ROLLBACK_DEPLOYMENT,
                target_service="payments-api",
                parameters={"target_revision": "v2.4.1"},
                rationale="Revert regression introduced in v2.4.2",
            )
        ],
    )
    assert high_plan.max_risk_level == RiskLevel.HIGH
    assert high_plan.requires_approval is True

    empty_plan = RemediationPlan(summary="Diagnostic only, no action required", actions=[])
    assert empty_plan.max_risk_level is None
    assert empty_plan.requires_approval is False


def test_incident_create_request_forbids_extra_fields() -> None:
    with pytest.raises(ValidationError):
        IncidentCreateRequest.model_validate(
            {
                "source": "pagerduty",
                "service": "payments-api",
                "title": "High 5xx rate",
                "description": "Error rate above 15%",
                "unexpected_field": "nope",
            }
        )


def test_secret_redaction_strips_keys_and_token_patterns() -> None:
    synthetic_pat = "ghp_" + ("A1b2C3d4E5" * 4)
    payload = {
        "api_key": "super-secret",
        "nested": {"authorization": "Bearer abc123def456"},
        "message": f"Leaked {synthetic_pat} in logs",
    }
    redacted = redact_value(payload)
    assert redacted["api_key"] == "[REDACTED]"
    assert redacted["nested"]["authorization"] == "[REDACTED]"
    assert "ghp_" not in redacted["message"]
    assert "[REDACTED]" in redacted["message"]
