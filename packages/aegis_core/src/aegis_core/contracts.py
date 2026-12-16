"""Strict Pydantic v2 domain contracts for AegisOps."""

from __future__ import annotations

from datetime import UTC, datetime
from enum import StrEnum
from typing import Any, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, computed_field, model_validator

from aegis_core.catalog import (
    ActionType,
    RiskLevel,
    get_action_risk,
    validate_action_parameters,
    validate_target_service,
)


class IncidentSeverity(StrEnum):
    SEV1 = "SEV1"
    SEV2 = "SEV2"
    SEV3 = "SEV3"
    SEV4 = "SEV4"


class IncidentStatus(StrEnum):
    RECEIVED = "RECEIVED"
    PROCESSING = "PROCESSING"
    PLAN_READY = "PLAN_READY"
    AWAITING_APPROVAL = "AWAITING_APPROVAL"
    APPROVED = "APPROVED"
    REJECTED = "REJECTED"
    EXECUTING = "EXECUTING"
    REMEDIATED = "REMEDIATED"
    FAILED = "FAILED"


VALID_TRANSITIONS: dict[IncidentStatus, frozenset[IncidentStatus]] = {
    IncidentStatus.RECEIVED: frozenset({IncidentStatus.PROCESSING, IncidentStatus.FAILED}),
    IncidentStatus.PROCESSING: frozenset(
        {
            IncidentStatus.PLAN_READY,
            IncidentStatus.AWAITING_APPROVAL,
            IncidentStatus.APPROVED,
            IncidentStatus.EXECUTING,
            IncidentStatus.FAILED,
        }
    ),
    IncidentStatus.PLAN_READY: frozenset({IncidentStatus.FAILED}),
    IncidentStatus.AWAITING_APPROVAL: frozenset(
        {IncidentStatus.APPROVED, IncidentStatus.REJECTED, IncidentStatus.FAILED}
    ),
    IncidentStatus.APPROVED: frozenset({IncidentStatus.EXECUTING, IncidentStatus.FAILED}),
    IncidentStatus.REJECTED: frozenset(),
    IncidentStatus.EXECUTING: frozenset({IncidentStatus.REMEDIATED, IncidentStatus.FAILED}),
    IncidentStatus.REMEDIATED: frozenset(),
    IncidentStatus.FAILED: frozenset(),
}


def validate_state_transition(
    current: IncidentStatus | str,
    target: IncidentStatus | str,
) -> IncidentStatus:
    """Validate and return ``target`` if ``current -> target`` is a legal state transition."""
    cur_status = IncidentStatus(current)
    tgt_status = IncidentStatus(target)
    allowed = VALID_TRANSITIONS.get(cur_status, frozenset())
    if tgt_status not in allowed:
        msg = f"Invalid incident state transition: {cur_status.value} -> {tgt_status.value}"
        raise ValueError(msg)
    return tgt_status


class IncidentCreateRequest(BaseModel):
    """Inbound alert/incident payload accepted by api-service."""

    model_config = ConfigDict(extra="forbid")

    source: str = Field(min_length=1, max_length=64)
    service: str = Field(min_length=1, max_length=64)
    title: str = Field(min_length=3, max_length=200)
    description: str = Field(min_length=3, max_length=4000)
    severity: IncidentSeverity = IncidentSeverity.SEV2
    scenario_id: str | None = Field(default=None, max_length=64)
    metadata: dict[str, Any] = Field(default_factory=dict)


class IncidentEvent(BaseModel):
    """Event envelope published over Pub/Sub."""

    model_config = ConfigDict(extra="forbid")

    event_id: UUID
    incident_id: UUID
    event_type: Literal["incidents.created", "incidents.approved"]
    occurred_at: datetime = Field(default_factory=lambda: datetime.now(UTC))
    traceparent: str | None = None


class Citation(BaseModel):
    """Verifiable reference to a retrieved knowledge chunk."""

    model_config = ConfigDict(extra="forbid")

    chunk_id: str = Field(min_length=1, max_length=128)
    source: str = Field(min_length=1, max_length=256)
    excerpt: str = Field(min_length=1, max_length=500)


class TriageOutput(BaseModel):
    """Structured output produced by TriageAgent."""

    model_config = ConfigDict(extra="forbid")

    severity: IncidentSeverity
    service: str = Field(min_length=1, max_length=64)
    category: str = Field(min_length=1, max_length=64)
    summary: str = Field(min_length=5, max_length=1000)
    hypotheses: list[str] = Field(min_length=1, max_length=5)


class InvestigationOutput(BaseModel):
    """Structured output produced by InvestigationAgent."""

    model_config = ConfigDict(extra="forbid")

    root_cause: str = Field(min_length=5, max_length=1500)
    confidence: float = Field(ge=0.0, le=1.0)
    evidence: list[str] = Field(min_length=1, max_length=10)
    citations: list[Citation] = Field(default_factory=list)
    tools_used: list[str] = Field(default_factory=list)


class RemediationAction(BaseModel):
    """Single cataloged remediation action proposed by RemediationAgent.

    Risk level is ALWAYS derived from the immutable ``ACTION_CATALOG`` in code.
    """

    model_config = ConfigDict(extra="forbid")

    action_type: ActionType
    target_service: str = Field(min_length=1, max_length=64)
    parameters: dict[str, Any] = Field(default_factory=dict)
    rationale: str = Field(min_length=3, max_length=500)

    @model_validator(mode="after")
    def _validate_against_catalog(self) -> RemediationAction:
        validate_target_service(self.target_service)
        self.parameters = validate_action_parameters(self.action_type, self.parameters)
        return self

    @computed_field  # type: ignore[prop-decorator]
    @property
    def risk_level(self) -> RiskLevel:
        return get_action_risk(self.action_type)


class RemediationPlan(BaseModel):
    """Structured remediation plan proposed by RemediationAgent."""

    model_config = ConfigDict(extra="forbid")

    summary: str = Field(min_length=5, max_length=1000)
    actions: list[RemediationAction] = Field(default_factory=list, max_length=5)
    rollback_notes: str = Field(default="", max_length=1000)

    @computed_field  # type: ignore[prop-decorator]
    @property
    def max_risk_level(self) -> RiskLevel | None:
        if not self.actions:
            return None
        return max((a.risk_level for a in self.actions), key=lambda r: r.rank)

    @computed_field  # type: ignore[prop-decorator]
    @property
    def requires_approval(self) -> bool:
        max_risk = self.max_risk_level
        if max_risk is None:
            return False
        return max_risk.requires_approval(RiskLevel.MEDIUM)


class ApprovalRequest(BaseModel):
    """Inbound payload for /approve or /reject endpoints."""

    model_config = ConfigDict(extra="forbid")

    approver: str = Field(min_length=2, max_length=128)
    reason: str = Field(min_length=2, max_length=500)


class ApprovalDecision(BaseModel):
    """Recorded human-in-the-loop approval decision."""

    model_config = ConfigDict(extra="forbid")

    decision: Literal["APPROVED", "REJECTED"]
    approver: str
    reason: str
    decided_at: datetime = Field(default_factory=lambda: datetime.now(UTC))


class ExecutionResult(BaseModel):
    """Outcome recorded by the deterministic action executor."""

    model_config = ConfigDict(extra="forbid")

    incident_id: UUID
    executed_actions: list[dict[str, Any]]
    success: bool
    details: str
    executed_at: datetime = Field(default_factory=lambda: datetime.now(UTC))
