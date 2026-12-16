"""AegisOps FastAPI Gateway Service."""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any
from uuid import UUID, uuid4

import redis.asyncio as aioredis
import structlog
from fastapi import Depends, FastAPI, Header, HTTPException, Request, Response, status
from opentelemetry import trace
from sqlalchemy import select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker

from aegis_core.config import Settings, get_settings
from aegis_core.contracts import (
    ApprovalDecision,
    ApprovalRequest,
    IncidentCreateRequest,
    IncidentEvent,
    IncidentStatus,
    validate_state_transition,
)
from aegis_core.db import (
    AuditLogModel,
    IncidentModel,
    OutboxEventModel,
    create_engine,
    create_session_factory,
)
from aegis_core.ports import EventBus, RateLimiter
from aegis_core.pubsub import PubSubEventBus
from aegis_core.telemetry import configure_logging, configure_tracing, current_traceparent

from .auth import verify_approver_auth, verify_ingest_auth, verify_reader_auth
from .outbox import publish_outbox_row, sweep_pending_outbox
from .rate_limit import RedisRateLimiter

logger = structlog.get_logger(__name__)
tracer = trace.get_tracer(__name__)


def _serialize_incident(
    incident: IncidentModel,
    audit_logs: list[AuditLogModel] | None = None,
) -> dict[str, Any]:
    data: dict[str, Any] = {
        "id": str(incident.id),
        "idempotency_key": incident.idempotency_key,
        "source": incident.source,
        "service": incident.service,
        "title": incident.title,
        "description": incident.description,
        "severity": incident.severity,
        "status": incident.status,
        "scenario_id": incident.scenario_id,
        "metadata": incident.metadata_json,
        "triage": incident.triage_json,
        "investigation": incident.investigation_json,
        "remediation_plan": incident.remediation_plan_json,
        "approval": incident.approval_json,
        "execution_result": incident.execution_result_json,
        "failure_reason": incident.failure_reason,
        "created_at": incident.created_at.isoformat(),
        "updated_at": incident.updated_at.isoformat(),
    }
    if audit_logs is not None:
        data["audit_logs"] = [
            {
                "id": str(a.id),
                "actor": a.actor,
                "action": a.action,
                "details": a.details_json,
                "created_at": a.created_at.isoformat(),
            }
            for a in audit_logs
        ]
    return data


def create_app(
    settings: Settings | None = None,
    *,
    engine: AsyncEngine | None = None,
    event_bus: EventBus | None = None,
    rate_limiter: RateLimiter | None = None,
    redis_client: aioredis.Redis | None = None,
) -> FastAPI:
    """Create and configure the AegisOps API FastAPI application."""
    cfg = settings or get_settings()
    configure_logging(cfg.log_level)
    configure_tracing(
        f"{cfg.otel_service_name}-api",
        cfg.otel_exporter_otlp_endpoint if cfg.otel_enabled else None,
        enabled=cfg.otel_enabled,
    )

    owns_engine = engine is None
    db_engine = engine or create_engine(cfg.database_url)
    session_factory: async_sessionmaker[AsyncSession] = create_session_factory(db_engine)

    owns_redis = redis_client is None
    r_client = redis_client or aioredis.from_url(cfg.redis_url)
    limiter: RateLimiter = rate_limiter or RedisRateLimiter(r_client)
    bus: EventBus = event_bus or PubSubEventBus(cfg.gcp_project_id, cfg.pubsub_emulator_host)

    @asynccontextmanager
    async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
        yield
        if owns_redis:
            await r_client.aclose()
        if owns_engine:
            await db_engine.dispose()

    app = FastAPI(title="AegisOps API Service", version="0.1.0", lifespan=lifespan)
    app.dependency_overrides[get_settings] = lambda: cfg

    @app.get("/livez")
    async def livez() -> dict[str, str]:
        return {"status": "ok"}

    @app.get("/readyz")
    async def readyz() -> dict[str, str]:
        try:
            async with session_factory() as session:
                await session.execute(text("SELECT 1"))
            await r_client.ping()
        except Exception as exc:
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail=f"Dependency not ready: {exc}",
            ) from exc
        return {"status": "ready"}

    @app.post("/v1/incidents", status_code=status.HTTP_202_ACCEPTED)
    async def create_incident(
        payload: IncidentCreateRequest,
        request: Request,
        response: Response,
        idempotency_key: str = Header(..., alias="Idempotency-Key", min_length=1, max_length=128),
        actor: str = Depends(verify_ingest_auth),
    ) -> dict[str, Any]:
        with tracer.start_as_current_span("api.create_incident") as span:
            span.set_attribute("incident.service", payload.service)
            span.set_attribute("incident.severity", payload.severity.value)
            client_key = f"ingest:{request.client.host if request.client else 'unknown'}"
            if not await limiter.allow(client_key, cfg.api_rate_limit_per_minute):
                raise HTTPException(
                    status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                    detail="Rate limit exceeded.",
                )

            async with session_factory() as session:
                existing = (
                    await session.execute(
                        select(IncidentModel).where(
                            IncidentModel.idempotency_key == idempotency_key
                        )
                    )
                ).scalar_one_or_none()
                if existing is not None:
                    response.status_code = status.HTTP_200_OK
                    span.set_attribute("incident.id", str(existing.id))
                    span.set_attribute("incident.idempotent_hit", True)
                    return _serialize_incident(existing)

                incident_id = uuid4()
                span.set_attribute("incident.id", str(incident_id))
                traceparent = request.headers.get("traceparent") or current_traceparent()
                event = IncidentEvent(
                    event_id=uuid4(),
                    incident_id=incident_id,
                    event_type="incidents.created",
                    traceparent=traceparent,
                )

                incident = IncidentModel(
                    id=incident_id,
                    idempotency_key=idempotency_key,
                    source=payload.source,
                    service=payload.service,
                    title=payload.title,
                    description=payload.description,
                    severity=payload.severity.value,
                    status=IncidentStatus.RECEIVED.value,
                    scenario_id=payload.scenario_id,
                    metadata_json=payload.metadata,
                )
                outbox = OutboxEventModel(
                    id=event.event_id,
                    incident_id=incident_id,
                    topic=cfg.pubsub_incidents_topic,
                    event_type=event.event_type,
                    payload_json=event.model_dump(mode="json"),
                    traceparent=traceparent,
                )
                audit = AuditLogModel(
                    incident_id=incident_id,
                    actor=actor,
                    action="INCIDENT_CREATED",
                    details_json={"idempotency_key": idempotency_key, "service": payload.service},
                )
                session.add(incident)
                try:
                    await session.flush()
                    session.add_all([outbox, audit])
                    await session.commit()
                except IntegrityError:
                    await session.rollback()
                    existing_after_race = (
                        await session.execute(
                            select(IncidentModel).where(
                                IncidentModel.idempotency_key == idempotency_key
                            )
                        )
                    ).scalar_one()
                    response.status_code = status.HTTP_200_OK
                    return _serialize_incident(existing_after_race)

                # Best-effort immediate publish after commit; sweeper handles any failure
                await publish_outbox_row(session, bus, outbox)
                logger.info(
                    "incident_ingested", incident_id=str(incident_id), service=payload.service
                )
                return _serialize_incident(incident)

    @app.get("/v1/incidents/{incident_id}")
    async def get_incident(
        incident_id: UUID,
        _actor: str = Depends(verify_reader_auth),
    ) -> dict[str, Any]:
        async with session_factory() as session:
            incident = (
                await session.execute(select(IncidentModel).where(IncidentModel.id == incident_id))
            ).scalar_one_or_none()
            if incident is None:
                raise HTTPException(
                    status_code=status.HTTP_404_NOT_FOUND, detail="Incident not found."
                )
            audits = (
                (
                    await session.execute(
                        select(AuditLogModel)
                        .where(AuditLogModel.incident_id == incident_id)
                        .order_by(AuditLogModel.created_at.asc())
                    )
                )
                .scalars()
                .all()
            )
            return _serialize_incident(incident, list(audits))

    @app.post("/v1/incidents/{incident_id}/approve")
    async def approve_incident(
        incident_id: UUID,
        body: ApprovalRequest,
        request: Request,
        _actor: str = Depends(verify_approver_auth),
    ) -> dict[str, Any]:
        with tracer.start_as_current_span("api.approve_incident") as span:
            span.set_attribute("incident.id", str(incident_id))
            async with session_factory() as session:
                incident = (
                    await session.execute(
                        select(IncidentModel).where(IncidentModel.id == incident_id)
                    )
                ).scalar_one_or_none()
                if incident is None:
                    raise HTTPException(
                        status_code=status.HTTP_404_NOT_FOUND, detail="Incident not found."
                    )
                try:
                    next_state = validate_state_transition(incident.status, IncidentStatus.APPROVED)
                except ValueError as exc:
                    raise HTTPException(
                        status_code=status.HTTP_409_CONFLICT,
                        detail=f"Incident is in state '{incident.status}', expected 'AWAITING_APPROVAL'.",
                    ) from exc

                decision = ApprovalDecision(
                    decision="APPROVED",
                    approver=body.approver,
                    reason=body.reason,
                )
                traceparent = request.headers.get("traceparent") or current_traceparent()
                event = IncidentEvent(
                    event_id=uuid4(),
                    incident_id=incident_id,
                    event_type="incidents.approved",
                    traceparent=traceparent,
                )
                incident.status = next_state.value
                incident.approval_json = decision.model_dump(mode="json")
                outbox = OutboxEventModel(
                    id=event.event_id,
                    incident_id=incident_id,
                    topic=cfg.pubsub_approved_topic,
                    event_type=event.event_type,
                    payload_json=event.model_dump(mode="json"),
                    traceparent=traceparent,
                )
                audit = AuditLogModel(
                    incident_id=incident_id,
                    actor=body.approver,
                    action="REMEDIATION_APPROVED",
                    details_json={"reason": body.reason},
                )
                session.add_all([outbox, audit])
                await session.commit()

                await publish_outbox_row(session, bus, outbox)
                logger.info(
                    "incident_approved", incident_id=str(incident_id), approver=body.approver
                )
                return _serialize_incident(incident)

    @app.post("/v1/incidents/{incident_id}/reject")
    async def reject_incident(
        incident_id: UUID,
        body: ApprovalRequest,
        _actor: str = Depends(verify_approver_auth),
    ) -> dict[str, Any]:
        with tracer.start_as_current_span("api.reject_incident") as span:
            span.set_attribute("incident.id", str(incident_id))
            async with session_factory() as session:
                incident = (
                    await session.execute(
                        select(IncidentModel).where(IncidentModel.id == incident_id)
                    )
                ).scalar_one_or_none()
                if incident is None:
                    raise HTTPException(
                        status_code=status.HTTP_404_NOT_FOUND, detail="Incident not found."
                    )
                try:
                    next_state = validate_state_transition(incident.status, IncidentStatus.REJECTED)
                except ValueError as exc:
                    raise HTTPException(
                        status_code=status.HTTP_409_CONFLICT,
                        detail=f"Incident is in state '{incident.status}', expected 'AWAITING_APPROVAL'.",
                    ) from exc

                decision = ApprovalDecision(
                    decision="REJECTED",
                    approver=body.approver,
                    reason=body.reason,
                )
                incident.status = next_state.value
                incident.approval_json = decision.model_dump(mode="json")
                audit = AuditLogModel(
                    incident_id=incident_id,
                    actor=body.approver,
                    action="REMEDIATION_REJECTED",
                    details_json={"reason": body.reason},
                )
                session.add(audit)
                await session.commit()
                logger.info(
                    "incident_rejected", incident_id=str(incident_id), approver=body.approver
                )
                return _serialize_incident(incident)

    @app.post("/v1/internal/outbox/sweep")
    async def sweep_outbox(_actor: str = Depends(verify_ingest_auth)) -> dict[str, int]:
        async with session_factory() as session:
            return await sweep_pending_outbox(session, bus)

    return app


app = create_app()
