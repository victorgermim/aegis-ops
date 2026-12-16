"""Phase 0 integration tests verifying local Docker Compose infrastructure and emulators."""

from __future__ import annotations

import asyncpg
import httpx
import pytest
import redis.asyncio as aioredis


@pytest.mark.asyncio
async def test_postgres_pgvector_and_adk_schema() -> None:
    conn = await asyncpg.connect("postgresql://aegis:aegis_dev_password@localhost:5433/aegis_ops")
    try:
        exts = await conn.fetch(
            "SELECT extname FROM pg_extension WHERE extname IN ('vector', 'pg_trgm')"
        )
        ext_names = {row["extname"] for row in exts}
        assert "vector" in ext_names
        assert "pg_trgm" in ext_names

        schema = await conn.fetchval(
            "SELECT schema_name FROM information_schema.schemata WHERE schema_name = 'adk'"
        )
        assert schema == "adk"
    finally:
        await conn.close()


@pytest.mark.asyncio
async def test_redis_ping() -> None:
    client = aioredis.from_url("redis://localhost:6379/0")
    try:
        assert await client.ping() is True
    finally:
        await client.aclose()


@pytest.mark.asyncio
async def test_pubsub_emulator_topics_and_dlq_policy() -> None:
    base = "http://localhost:8085/v1/projects/aegis-ops-local"
    async with httpx.AsyncClient(timeout=5.0) as client:
        topics_resp = await client.get(f"{base}/topics")
        assert topics_resp.status_code == 200
        topics = {t["name"].split("/")[-1] for t in topics_resp.json().get("topics", [])}
        assert {"incidents-created", "incident-approved", "incidents-dlq"}.issubset(topics)

        subs_resp = await client.get(f"{base}/subscriptions")
        assert subs_resp.status_code == 200
        subs = {s["name"].split("/")[-1]: s for s in subs_resp.json().get("subscriptions", [])}
        assert {"incidents-worker-sub", "incident-executor-sub", "incidents-dlq-sub"}.issubset(
            subs.keys()
        )

        worker_sub = subs["incidents-worker-sub"]
        dlq_policy = worker_sub.get("deadLetterPolicy", {})
        assert dlq_policy.get("deadLetterTopic", "").endswith("/topics/incidents-dlq")
        assert dlq_policy.get("maxDeliveryAttempts") == 5


@pytest.mark.asyncio
async def test_firestore_emulator_reachable() -> None:
    async with httpx.AsyncClient(timeout=5.0) as client:
        resp = await client.get("http://localhost:8086")
        assert resp.status_code == 200


@pytest.mark.asyncio
async def test_fake_gcs_reachable() -> None:
    async with httpx.AsyncClient(timeout=5.0) as client:
        resp = await client.get("http://localhost:4443/storage/v1/b")
        assert resp.status_code == 200


@pytest.mark.asyncio
async def test_phoenix_healthy() -> None:
    async with httpx.AsyncClient(timeout=5.0) as client:
        resp = await client.get("http://localhost:6006/healthz")
        assert resp.status_code == 200
