"""Closed remediation action catalog with fixed risk tiers and typed parameter schemas.

Security invariant:
- Agents may ONLY propose actions defined in ``ActionType``.
- The ``RiskLevel`` of every action is fixed in code here and NEVER decided by an LLM.
- Target services are validated against an allowlist to prevent prompt-injection pivoting.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Any

from pydantic import BaseModel, ConfigDict, Field


class RiskLevel(StrEnum):
    """Fixed risk tiers for remediation actions."""

    LOW = "LOW"
    MEDIUM = "MEDIUM"
    HIGH = "HIGH"
    CRITICAL = "CRITICAL"

    @property
    def rank(self) -> int:
        return _RISK_RANK[self]

    def requires_approval(self, threshold: RiskLevel | None = None) -> bool:
        effective = threshold or RiskLevel.MEDIUM
        return self.rank >= effective.rank


_RISK_RANK: dict[RiskLevel, int] = {
    RiskLevel.LOW: 1,
    RiskLevel.MEDIUM: 2,
    RiskLevel.HIGH: 3,
    RiskLevel.CRITICAL: 4,
}


class ActionType(StrEnum):
    """Closed catalog of permitted remediation actions."""

    COLLECT_DIAGNOSTICS = "collect_diagnostics"
    CLEAR_STALE_CACHE = "clear_stale_cache"
    RESTART_CONNECTION_POOL = "restart_connection_pool"
    SCALE_SERVICE_REPLICAS = "scale_service_replicas"
    ROLLBACK_DEPLOYMENT = "rollback_deployment"
    DRAIN_TRAFFIC_REGION = "drain_traffic_region"


class CollectDiagnosticsParams(BaseModel):
    model_config = ConfigDict(extra="forbid")
    include_heap_dump: bool = False
    window_minutes: int = Field(default=15, ge=1, le=120)


class ClearStaleCacheParams(BaseModel):
    model_config = ConfigDict(extra="forbid")
    cache_namespace: str = Field(min_length=1, max_length=64, pattern=r"^[a-z0-9_-]+$")


class RestartConnectionPoolParams(BaseModel):
    model_config = ConfigDict(extra="forbid")
    pool_name: str = Field(min_length=1, max_length=64, pattern=r"^[a-z0-9_-]+$")
    graceful_drain_seconds: int = Field(default=15, ge=5, le=120)


class ScaleServiceReplicasParams(BaseModel):
    model_config = ConfigDict(extra="forbid")
    target_replicas: int = Field(ge=1, le=20)


class RollbackDeploymentParams(BaseModel):
    model_config = ConfigDict(extra="forbid")
    target_revision: str = Field(min_length=1, max_length=64, pattern=r"^[a-zA-Z0-9._-]+$")


class DrainTrafficRegionParams(BaseModel):
    model_config = ConfigDict(extra="forbid")
    region: str = Field(min_length=2, max_length=32, pattern=r"^[a-z0-9-]+$")
    failover_region: str = Field(min_length=2, max_length=32, pattern=r"^[a-z0-9-]+$")


@dataclass(frozen=True)
class ActionSpec:
    """Immutable specification of a cataloged remediation action."""

    action_type: ActionType
    risk_level: RiskLevel
    param_model: type[BaseModel]
    description: str


ACTION_CATALOG: dict[ActionType, ActionSpec] = {
    ActionType.COLLECT_DIAGNOSTICS: ActionSpec(
        action_type=ActionType.COLLECT_DIAGNOSTICS,
        risk_level=RiskLevel.LOW,
        param_model=CollectDiagnosticsParams,
        description="Collect thread dumps, metrics snapshots, and recent error logs.",
    ),
    ActionType.CLEAR_STALE_CACHE: ActionSpec(
        action_type=ActionType.CLEAR_STALE_CACHE,
        risk_level=RiskLevel.LOW,
        param_model=ClearStaleCacheParams,
        description="Invalidate a scoped stale cache namespace.",
    ),
    ActionType.RESTART_CONNECTION_POOL: ActionSpec(
        action_type=ActionType.RESTART_CONNECTION_POOL,
        risk_level=RiskLevel.MEDIUM,
        param_model=RestartConnectionPoolParams,
        description="Gracefully drain and recycle a service database connection pool.",
    ),
    ActionType.SCALE_SERVICE_REPLICAS: ActionSpec(
        action_type=ActionType.SCALE_SERVICE_REPLICAS,
        risk_level=RiskLevel.MEDIUM,
        param_model=ScaleServiceReplicasParams,
        description="Scale stateless service replicas within bounded limits.",
    ),
    ActionType.ROLLBACK_DEPLOYMENT: ActionSpec(
        action_type=ActionType.ROLLBACK_DEPLOYMENT,
        risk_level=RiskLevel.HIGH,
        param_model=RollbackDeploymentParams,
        description="Roll back a service deployment to a known-good revision.",
    ),
    ActionType.DRAIN_TRAFFIC_REGION: ActionSpec(
        action_type=ActionType.DRAIN_TRAFFIC_REGION,
        risk_level=RiskLevel.CRITICAL,
        param_model=DrainTrafficRegionParams,
        description="Shift ingress traffic out of an impaired region.",
    ),
}

ALLOWED_SERVICES: frozenset[str] = frozenset(
    {
        "payments-api",
        "checkout-service",
        "orders-worker",
        "auth-gateway",
        "inventory-service",
        "search-service",
        "notifications-worker",
    }
)


def get_action_risk(action_type: ActionType) -> RiskLevel:
    """Return the immutable code-defined risk level for an action."""
    return ACTION_CATALOG[action_type].risk_level


def validate_action_parameters(action_type: ActionType, params: dict[str, Any]) -> dict[str, Any]:
    """Validate and normalize action parameters against the catalog schema."""
    spec = ACTION_CATALOG[action_type]
    validated = spec.param_model.model_validate(params)
    return validated.model_dump()


def validate_target_service(service: str) -> str:
    """Ensure the target service exists in the approved service registry."""
    if service not in ALLOWED_SERVICES:
        msg = f"Target service '{service}' is not in the allowed service catalog."
        raise ValueError(msg)
    return service
