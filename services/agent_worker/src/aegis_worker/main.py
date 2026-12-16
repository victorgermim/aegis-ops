"""AegisOps Agent Worker FastAPI service handling Pub/Sub push events and deterministic execution."""

from __future__ import annotations

import base64
import json
import socket
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import uuid4

import redis.asyncio as aioredis
import structlog
from fastapi import FastAPI, HTTPException, Request, status
from opentelemetry import trace
from pydantic import BaseModel
from sqlalchemy import or_, select, text, update
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker

from aegis_core.config import Settings, get_settings
from aegis_core.contracts import (
    IncidentCreateRequest,
    IncidentEvent,
    IncidentSeverity,
    IncidentStatus,
    RemediationPlan,
    validate_state_transition,
)
from aegis_core.db import (
    AgentRunModel,
    AuditLogModel,
    IncidentModel,
    OutboxEventModel,
    create_engine,
    create_session_factory,
)
from aegis_core.ports import ActionExecutor, EventBus
from aegis_core.pubsub import PubSubEventBus
from aegis_core.telemetry import (
    configure_logging,
    configure_tracing,
    current_traceparent,
    extract_trace_context,
)

from .agents.pipeline import run_incident_pipeline
from .executor.deterministic import DeterministicActionExecutor
from .llm.circuit_breaker import RedisCircuitBreaker
from .memory.firestore_memory import FirestoreEpisodicMemoryService
from .rag.embeddings import EmbeddingClient
from .rag.retriever import HybridRetriever, RetrieverLike

logger = structlog.get_logger(__name__)
tracer = trace.get_tracer(__name__)


class PubSubMessage(BaseModel):
    data: str
    attributes: dict[str, str] = {}
    messageId: str | None = None


class PubSubPushEnvelope(BaseModel):
    message: PubSubMessage
    subscription: str | None = None


def _decode_event(envelope: PubSubPushEnvelope) -> tuple[IncidentEvent, str | None]:
    raw_bytes = base64.b64decode(envelope.message.data)
    event = IncidentEvent.model_validate(json.loads(raw_bytes.decode("utf-8")))
    traceparent = envelope.message.attributes.get("traceparent") or event.traceparent
    return event, traceparent


def create_app(
    settings: Settings | None = None,
    *,
    engine: AsyncEngine | None = None,
    adk_engine: AsyncEngine | None = None,
    event_bus: EventBus | None = None,
    executor: ActionExecutor | None = None,
    retriever: RetrieverLike | None = None,
    memory_service: FirestoreEpisodicMemoryService | None = None,
    redis_client: aioredis.Redis | None = None,
    use_in_memory_sessions: bool = False,
) -> FastAPI:
    """Create and configure the AegisOps Agent Worker FastAPI application."""
    cfg = settings or get_settings()
    configure_logging(cfg.log_level)
    configure_tracing(
        f"{cfg.otel_service_name}-worker",
        cfg.otel_exporter_otlp_endpoint if cfg.otel_enabled else None,
        enabled=cfg.otel_enabled,
    )

    owns_engine = engine is None
    db_engine = engine or create_engine(cfg.database_url)
    session_factory: async_sessionmaker[AsyncSession] = create_session_factory(db_engine)

    owns_adk_engine = adk_engine is None and not use_in_memory_sessions
    adk_db_engine = (
        None
        if use_in_memory_sessions
        else (
            adk_engine
            or create_engine(cfg.database_url, search_path=f"{cfg.adk_session_schema},public")
        )
    )

    owns_redis = redis_client is None
    r_client = redis_client or aioredis.from_url(cfg.redis_url)
    circuit_breaker = RedisCircuitBreaker("gemini-primary", redis_client=r_client)

    embedder = EmbeddingClient(cfg)
    active_retriever: RetrieverLike = retriever or HybridRetriever(db_engine, embedder)
    active_memory: FirestoreEpisodicMemoryService | None = memory_service
    if active_memory is None:
        try:
            active_memory = FirestoreEpisodicMemoryService(
                project_id=cfg.gcp_project_id,
                embedder=embedder,
                emulator_host=cfg.firestore_emulator_host,
            )
        except Exception as exc:
            logger.warning("firestore_memory_init_skipped", error=str(exc))

    bus: EventBus = event_bus or PubSubEventBus(cfg.gcp_project_id, cfg.pubsub_emulator_host)
    action_executor: ActionExecutor = executor or DeterministicActionExecutor()
    worker_id = f"worker-{socket.gethostname()}"

    async def _record_episode_best_effort(
        *,
        incident_id: str,
        service: str,
        root_cause: str,
        remediation_summary: str,
        outcome: str,
    ) -> None:
        if active_memory is None:
            return
        try:
            await active_memory.add_incident_episode(
                app_name="aegis_ops",
                user_id="system",
                incident_id=incident_id,
                service=service,
                root_cause=root_cause,
                remediation_summary=remediation_summary,
                outcome=outcome,
            )
        except Exception as exc:
            logger.warning(
                "episodic_memory_persist_skipped",
                incident_id=incident_id,
                error=str(exc),
            )

    @asynccontextmanager
    async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
        yield
        if owns_redis:
            await r_client.aclose()
        if owns_adk_engine and adk_db_engine is not None:
            await adk_db_engine.dispose()
        if owns_engine:
            await db_engine.dispose()

    app = FastAPI(title="AegisOps Agent Worker", version="0.1.0", lifespan=lifespan)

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

    @app.post("/v1/pubsub/incidents")
    async def handle_incident_created(
        envelope: PubSubPushEnvelope, _request: Request
    ) -> dict[str, Any]:
        event, traceparent = _decode_event(envelope)
        ctx = extract_trace_context(traceparent)

        with tracer.start_as_current_span("worker.handle_incident", context=ctx) as span:
            span.set_attribute("incident.id", str(event.incident_id))
            now = datetime.now(UTC)
            lease_expires = now + timedelta(seconds=cfg.incident_lease_seconds)

            # Idempotent conditional lease acquisition
            async with session_factory() as session:
                claim_stmt = (
                    update(IncidentModel)
                    .where(
                        IncidentModel.id == event.incident_id,
                        or_(
                            IncidentModel.status == IncidentStatus.RECEIVED.value,
                            (
                                (IncidentModel.status == IncidentStatus.PROCESSING.value)
                                & (IncidentModel.lease_expires_at < now)
                            ),
                        ),
                    )
                    .values(
                        status=IncidentStatus.PROCESSING.value,
                        lease_owner=worker_id,
                        lease_expires_at=lease_expires,
                        updated_at=now,
                    )
                    .returning(IncidentModel.id)
                )
                claimed_id = (await session.execute(claim_stmt)).scalar_one_or_none()
                if claimed_id is None:
                    await session.rollback()
                    logger.info(
                        "incident_skipped_idempotent",
                        incident_id=str(event.incident_id),
                    )
                    return {"status": "skipped_idempotent", "incident_id": str(event.incident_id)}
                await session.commit()

                incident = (
                    await session.execute(
                        select(IncidentModel).where(IncidentModel.id == event.incident_id)
                    )
                ).scalar_one()
                req = IncidentCreateRequest(
                    source=incident.source,
                    service=incident.service,
                    title=incident.title,
                    description=incident.description,
                    severity=IncidentSeverity(incident.severity),
                    scenario_id=incident.scenario_id,
                    metadata=incident.metadata_json,
                )

            try:
                result = await run_incident_pipeline(
                    incident_id=event.incident_id,
                    incident_request=req,
                    settings=cfg,
                    adk_engine=adk_db_engine,
                    use_in_memory_sessions=use_in_memory_sessions,
                    retriever=active_retriever,
                    memory_service=active_memory,
                    circuit_breaker=circuit_breaker,
                )
            except Exception as exc:
                async with session_factory() as session:
                    inc = (
                        await session.execute(
                            select(IncidentModel).where(IncidentModel.id == event.incident_id)
                        )
                    ).scalar_one()
                    inc.status = validate_state_transition(inc.status, IncidentStatus.FAILED).value
                    inc.failure_reason = str(exc)[:1000]
                    inc.lease_owner = None
                    inc.lease_expires_at = None
                    session.add(
                        AuditLogModel(
                            incident_id=event.incident_id,
                            actor=worker_id,
                            action="PIPELINE_FAILED",
                            details_json={"error": str(exc)[:500]},
                        )
                    )
                    await session.commit()
                logger.exception("pipeline_failed", incident_id=str(event.incident_id))
                raise HTTPException(
                    status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                    detail=f"Incident pipeline failed: {exc}",
                ) from exc

            plan = result.remediation_plan
            outbox_to_publish: OutboxEventModel | None = None

            async with session_factory() as session:
                inc = (
                    await session.execute(
                        select(IncidentModel).where(IncidentModel.id == event.incident_id)
                    )
                ).scalar_one()
                inc.triage_json = result.triage.model_dump(mode="json")
                inc.investigation_json = result.investigation.model_dump(mode="json")
                inc.remediation_plan_json = plan.model_dump(mode="json")
                inc.lease_owner = None
                inc.lease_expires_at = None

                if not plan.actions:
                    inc.status = validate_state_transition(
                        inc.status, IncidentStatus.PLAN_READY
                    ).value
                elif plan.requires_approval:
                    inc.status = validate_state_transition(
                        inc.status, IncidentStatus.AWAITING_APPROVAL
                    ).value
                else:
                    # Unified path: LOW-risk plans auto-approve and enqueue incident-approved via outbox
                    inc.status = validate_state_transition(
                        inc.status, IncidentStatus.APPROVED
                    ).value
                    approved_tp = current_traceparent() or traceparent
                    approved_event = IncidentEvent(
                        event_id=uuid4(),
                        incident_id=event.incident_id,
                        event_type="incidents.approved",
                        traceparent=approved_tp,
                    )
                    outbox_to_publish = OutboxEventModel(
                        id=approved_event.event_id,
                        incident_id=event.incident_id,
                        topic=cfg.pubsub_approved_topic,
                        event_type=approved_event.event_type,
                        payload_json=approved_event.model_dump(mode="json"),
                        traceparent=approved_tp,
                    )
                    session.add(outbox_to_publish)

                session.add(
                    AgentRunModel(
                        incident_id=event.incident_id,
                        provider=result.telemetry.provider,
                        model=result.telemetry.model,
                        prompt_version=cfg.prompt_version,
                        llm_calls=result.telemetry.llm_calls,
                        input_tokens=result.telemetry.input_tokens,
                        output_tokens=result.telemetry.output_tokens,
                        estimated_cost_usd=result.telemetry.estimated_cost_usd,
                        duration_ms=result.telemetry.duration_ms,
                        status=inc.status,
                    )
                )
                session.add(
                    AuditLogModel(
                        incident_id=event.incident_id,
                        actor=worker_id,
                        action="PIPELINE_COMPLETED",
                        details_json={
                            "new_status": inc.status,
                            "max_risk": plan.max_risk_level.value if plan.max_risk_level else None,
                            "tools_called": result.tools_called,
                            "citations_count": len(result.investigation.citations),
                        },
                    )
                )
                await session.commit()

                if outbox_to_publish is not None:
                    approved_ev = IncidentEvent.model_validate(outbox_to_publish.payload_json)
                    try:
                        await bus.publish(outbox_to_publish.topic, approved_ev)
                        outbox_to_publish.published_at = datetime.now(UTC)
                        outbox_to_publish.attempts += 1
                        await session.commit()
                    except Exception as pub_exc:
                        outbox_to_publish.attempts += 1
                        outbox_to_publish.last_error = str(pub_exc)[:500]
                        await session.commit()

                final_status = inc.status

            if final_status == IncidentStatus.PLAN_READY.value:
                await _record_episode_best_effort(
                    incident_id=str(event.incident_id),
                    service=result.triage.service,
                    root_cause=result.investigation.root_cause,
                    remediation_summary=plan.summary,
                    outcome=final_status,
                )

            return {"status": final_status, "incident_id": str(event.incident_id)}

    @app.post("/v1/pubsub/approved")
    async def handle_incident_approved(
        envelope: PubSubPushEnvelope, _request: Request
    ) -> dict[str, Any]:
        event, traceparent = _decode_event(envelope)
        ctx = extract_trace_context(traceparent)

        with tracer.start_as_current_span("worker.execute_remediation", context=ctx) as span:
            span.set_attribute("incident.id", str(event.incident_id))
            now = datetime.now(UTC)

            async with session_factory() as session:
                claim_stmt = (
                    update(IncidentModel)
                    .where(
                        IncidentModel.id == event.incident_id,
                        IncidentModel.status == IncidentStatus.APPROVED.value,
                    )
                    .values(status=IncidentStatus.EXECUTING.value, updated_at=now)
                    .returning(IncidentModel.id)
                )
                claimed_id = (await session.execute(claim_stmt)).scalar_one_or_none()
                if claimed_id is None:
                    await session.rollback()
                    return {"status": "skipped_idempotent", "incident_id": str(event.incident_id)}
                await session.commit()

                inc = (
                    await session.execute(
                        select(IncidentModel).where(IncidentModel.id == event.incident_id)
                    )
                ).scalar_one()
                if not inc.remediation_plan_json:
                    raise HTTPException(
                        status_code=status.HTTP_400_BAD_REQUEST,
                        detail="No remediation plan stored on incident.",
                    )
                plan_payload = {
                    "summary": inc.remediation_plan_json["summary"],
                    "rollback_notes": inc.remediation_plan_json.get("rollback_notes", ""),
                    "actions": [
                        {
                            "action_type": a["action_type"],
                            "target_service": a["target_service"],
                            "parameters": a["parameters"],
                            "rationale": a["rationale"],
                        }
                        for a in inc.remediation_plan_json.get("actions", [])
                    ],
                }
                plan = RemediationPlan.model_validate(plan_payload)
                scenario_id = inc.scenario_id
                inc_service = inc.service
                root_cause = (
                    str(inc.investigation_json.get("root_cause", ""))
                    if isinstance(inc.investigation_json, dict)
                    else ""
                )

            exec_result = await action_executor.execute_plan(
                incident_id=event.incident_id,
                plan=plan,
                scenario_id=scenario_id,
            )

            async with session_factory() as session:
                inc = (
                    await session.execute(
                        select(IncidentModel).where(IncidentModel.id == event.incident_id)
                    )
                ).scalar_one()
                inc.execution_result_json = exec_result.model_dump(mode="json")
                target_state = (
                    IncidentStatus.REMEDIATED if exec_result.success else IncidentStatus.FAILED
                )
                inc.status = validate_state_transition(inc.status, target_state).value
                session.add(
                    AuditLogModel(
                        incident_id=event.incident_id,
                        actor=f"executor:{worker_id}",
                        action="REMEDIATION_EXECUTED",
                        details_json={
                            "success": exec_result.success,
                            "actions_count": len(exec_result.executed_actions),
                        },
                    )
                )
                await session.commit()
                final_exec_status = inc.status

            await _record_episode_best_effort(
                incident_id=str(event.incident_id),
                service=inc_service,
                root_cause=root_cause or plan.summary,
                remediation_summary=plan.summary,
                outcome=final_exec_status,
            )
            return {"status": final_exec_status, "incident_id": str(event.incident_id)}

    return app


def build_default_app() -> FastAPI:
    return create_app()


app = build_default_app()
