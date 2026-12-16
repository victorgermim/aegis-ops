"""Phase 1 end-to-end integration tests against live Postgres, Redis, and Pub/Sub emulator."""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
from pathlib import Path
from uuid import uuid4

import httpx
import pytest
from httpx import ASGITransport

from aegis_api.main import create_app as create_api_app
from aegis_core.config import Settings
from aegis_core.contracts import IncidentEvent
from aegis_core.db import create_engine
from aegis_worker.main import create_app as create_worker_app


class RecordingEventBus:
    """In-process EventBus that records published events for deterministic E2E delivery."""

    def __init__(self, *, fail_publish: bool = False) -> None:
        self.events: list[tuple[str, IncidentEvent]] = []
        self.fail_publish = fail_publish

    async def publish(self, topic: str, event: IncidentEvent) -> str:
        if self.fail_publish:
            msg = "Simulated transient Pub/Sub outage"
            raise RuntimeError(msg)
        self.events.append((topic, event))
        return str(event.event_id)


def _pubsub_push_payload(event: IncidentEvent) -> dict[str, object]:
    raw = event.model_dump_json().encode("utf-8")
    attrs = {"event_type": event.event_type, "incident_id": str(event.incident_id)}
    if event.traceparent:
        attrs["traceparent"] = event.traceparent
    return {
        "message": {
            "data": base64.b64encode(raw).decode("ascii"),
            "attributes": attrs,
            "messageId": str(event.event_id),
        },
        "subscription": "projects/aegis-ops-local/subscriptions/test-sub",
    }


def _load_scenario_alert(scenario_id: str) -> dict[str, object]:
    root = Path(__file__).resolve().parents[2]
    data: dict[str, object] = json.loads(
        (root / "scenarios" / scenario_id / "scenario.json").read_text(encoding="utf-8")
    )
    alert: dict[str, object] = data["alert"]  # type: ignore[assignment]
    return alert


def _test_settings() -> Settings:
    root = Path(__file__).resolve().parents[2]
    return Settings(
        llm_mode="replay",
        scenarios_dir=str(root / "scenarios"),
        otel_enabled=False,
    )


@pytest.mark.asyncio
async def test_auth_hmac_and_idempotency() -> None:
    cfg = _test_settings()
    bus = RecordingEventBus()
    api_app = create_api_app(cfg, event_bus=bus)
    alert = _load_scenario_alert("04_search_transient_spike")
    body_bytes = json.dumps(alert).encode("utf-8")
    sig = hmac.new(
        cfg.api_webhook_hmac_secret.encode("utf-8"), body_bytes, hashlib.sha256
    ).hexdigest()
    idem_key = f"it-hmac-{uuid4().hex}"

    async with httpx.AsyncClient(
        transport=ASGITransport(app=api_app), base_url="http://test-api"
    ) as client:
        # Missing auth -> 401
        unauth = await client.post(
            "/v1/incidents",
            content=body_bytes,
            headers={"Content-Type": "application/json", "Idempotency-Key": idem_key},
        )
        assert unauth.status_code == 401

        # Valid HMAC -> 202
        first = await client.post(
            "/v1/incidents",
            content=body_bytes,
            headers={
                "Content-Type": "application/json",
                "Idempotency-Key": idem_key,
                "X-Aegis-Signature": f"sha256={sig}",
            },
        )
        assert first.status_code == 202
        incident_id = first.json()["id"]
        assert len(bus.events) == 1

        # Duplicate Idempotency-Key -> 200, same ID, no duplicate event
        dup = await client.post(
            "/v1/incidents",
            content=body_bytes,
            headers={
                "Content-Type": "application/json",
                "Idempotency-Key": idem_key,
                "X-API-Key": cfg.api_ingest_key,
            },
        )
        assert dup.status_code == 200
        assert dup.json()["id"] == incident_id
        assert len(bus.events) == 1


@pytest.mark.asyncio
async def test_high_risk_hitl_full_lifecycle_with_adk_db_sessions() -> None:
    cfg = _test_settings()
    bus = RecordingEventBus()
    engine = create_engine(cfg.database_url)
    adk_engine = create_engine(cfg.database_url, search_path=f"{cfg.adk_session_schema},public")
    api_app = create_api_app(cfg, engine=engine, event_bus=bus)
    worker_app = create_worker_app(cfg, engine=engine, adk_engine=adk_engine, event_bus=bus)
    alert = _load_scenario_alert("01_payments_bad_deploy")
    idem_key = f"it-hitl-{uuid4().hex}"

    try:
        async with (
            httpx.AsyncClient(
                transport=ASGITransport(app=api_app), base_url="http://test-api"
            ) as api_client,
            httpx.AsyncClient(
                transport=ASGITransport(app=worker_app), base_url="http://test-worker"
            ) as worker_client,
        ):
            # 1. Ingest incident
            resp = await api_client.post(
                "/v1/incidents",
                json=alert,
                headers={"X-API-Key": cfg.api_ingest_key, "Idempotency-Key": idem_key},
            )
            assert resp.status_code == 202
            incident_id = resp.json()["id"]
            assert len(bus.events) == 1
            topic, created_event = bus.events[0]
            assert topic == cfg.pubsub_incidents_topic

            # 2. Worker processes incident via ADK SequentialAgent + DatabaseSessionService
            w_resp = await worker_client.post(
                "/v1/pubsub/incidents", json=_pubsub_push_payload(created_event)
            )
            assert w_resp.status_code == 200
            assert w_resp.json()["status"] == "AWAITING_APPROVAL"

            # 3. Duplicate delivery is idempotently skipped
            w_dup = await worker_client.post(
                "/v1/pubsub/incidents", json=_pubsub_push_payload(created_event)
            )
            assert w_dup.status_code == 200
            assert w_dup.json()["status"] == "skipped_idempotent"

            # 4. Ingest key cannot approve (403)
            forbidden = await api_client.post(
                f"/v1/incidents/{incident_id}/approve",
                json={"approver": "intruder", "reason": "trying"},
                headers={"X-API-Key": cfg.api_ingest_key},
            )
            assert forbidden.status_code == 403

            # 5. Approver approves -> publishes incident-approved
            approved = await api_client.post(
                f"/v1/incidents/{incident_id}/approve",
                json={"approver": "sre-lead@aegis.dev", "reason": "Confirmed v2.14.0 regression"},
                headers={"X-API-Key": cfg.api_approver_key},
            )
            assert approved.status_code == 200
            assert approved.json()["status"] == "APPROVED"
            assert len(bus.events) == 2
            approved_topic, approved_event = bus.events[1]
            assert approved_topic == cfg.pubsub_approved_topic

            # 6. Deterministic executor applies rollback
            exec_resp = await worker_client.post(
                "/v1/pubsub/approved", json=_pubsub_push_payload(approved_event)
            )
            assert exec_resp.status_code == 200
            assert exec_resp.json()["status"] == "REMEDIATED"

            # 7. Final GET shows full audit trail & execution result
            final_get = await api_client.get(
                f"/v1/incidents/{incident_id}",
                headers={"X-API-Key": cfg.api_ingest_key},
            )
            assert final_get.status_code == 200
            body = final_get.json()
            assert body["status"] == "REMEDIATED"
            assert body["execution_result"]["success"] is True
            assert "search_runbooks" in body["investigation"]["tools_used"]
            assert len(body["investigation"]["citations"]) >= 1
            actions_logged = [a["action"] for a in body["audit_logs"]]
            assert "INCIDENT_CREATED" in actions_logged
            assert "PIPELINE_COMPLETED" in actions_logged
            assert "REMEDIATION_APPROVED" in actions_logged
            assert "REMEDIATION_EXECUTED" in actions_logged
    finally:
        await adk_engine.dispose()
        await engine.dispose()


@pytest.mark.asyncio
async def test_low_risk_auto_remediation_and_reject_and_outbox_sweeper() -> None:
    cfg = _test_settings()
    bus = RecordingEventBus()
    engine = create_engine(cfg.database_url)
    api_app = create_api_app(cfg, engine=engine, event_bus=bus)
    worker_app = create_worker_app(cfg, engine=engine, event_bus=bus, use_in_memory_sessions=True)

    try:
        async with (
            httpx.AsyncClient(
                transport=ASGITransport(app=api_app), base_url="http://test-api"
            ) as api_client,
            httpx.AsyncClient(
                transport=ASGITransport(app=worker_app), base_url="http://test-worker"
            ) as worker_client,
        ):
            # --- LOW risk auto-remediation (unified incident-approved path) ---
            low_alert = _load_scenario_alert("02_checkout_stale_cache")
            r_low = await api_client.post(
                "/v1/incidents",
                json=low_alert,
                headers={
                    "X-API-Key": cfg.api_ingest_key,
                    "Idempotency-Key": f"it-low-{uuid4().hex}",
                },
            )
            assert r_low.status_code == 202
            _, ev_low = bus.events[-1]

            w_low = await worker_client.post(
                "/v1/pubsub/incidents", json=_pubsub_push_payload(ev_low)
            )
            assert w_low.status_code == 200
            assert w_low.json()["status"] == "APPROVED"

            # Worker enqueued incident-approved -> executor runs it
            approved_topic, ev_low_approved = bus.events[-1]
            assert approved_topic == cfg.pubsub_approved_topic
            ex_low = await worker_client.post(
                "/v1/pubsub/approved", json=_pubsub_push_payload(ev_low_approved)
            )
            assert ex_low.status_code == 200
            assert ex_low.json()["status"] == "REMEDIATED"

            # --- HITL Reject flow ---
            med_alert = _load_scenario_alert("03_orders_pool_exhaustion")
            r_med = await api_client.post(
                "/v1/incidents",
                json=med_alert,
                headers={
                    "X-API-Key": cfg.api_ingest_key,
                    "Idempotency-Key": f"it-rej-{uuid4().hex}",
                },
            )
            assert r_med.status_code == 202
            med_id = r_med.json()["id"]
            _, ev_med = bus.events[-1]

            w_med = await worker_client.post(
                "/v1/pubsub/incidents", json=_pubsub_push_payload(ev_med)
            )
            assert w_med.json()["status"] == "AWAITING_APPROVAL"

            rej = await api_client.post(
                f"/v1/incidents/{med_id}/reject",
                json={
                    "approver": "sre-lead@aegis.dev",
                    "reason": "Deferring to maintenance window",
                },
                headers={"X-API-Key": cfg.api_approver_key},
            )
            assert rej.status_code == 200
            assert rej.json()["status"] == "REJECTED"

            # --- Outbox sweeper recovery when initial publish fails ---
            bus.fail_publish = True
            r_sweep = await api_client.post(
                "/v1/incidents",
                json=_load_scenario_alert("04_search_transient_spike"),
                headers={
                    "X-API-Key": cfg.api_ingest_key,
                    "Idempotency-Key": f"it-swp-{uuid4().hex}",
                },
            )
            assert r_sweep.status_code == 202  # Incident saved in tx even though publish failed

            bus.fail_publish = False
            sweep = await api_client.post(
                "/v1/internal/outbox/sweep",
                headers={"X-API-Key": cfg.api_ingest_key},
            )
            assert sweep.status_code == 200
            assert sweep.json()["published"] >= 1
    finally:
        await engine.dispose()
