"""Phase 3 integration tests against live Postgres+pgvector, fake-gcs, and Firestore emulator."""

from __future__ import annotations

from pathlib import Path
from uuid import uuid4

import pytest
from evals.retrieval_eval import run_retrieval_ablation

from aegis_core.config import Settings
from aegis_core.db import create_engine
from aegis_worker.memory.firestore_memory import FirestoreEpisodicMemoryService
from aegis_worker.rag.embeddings import EmbeddingClient
from aegis_worker.rag.graph import run_agentic_rag
from aegis_worker.rag.ingest import ingest_from_local_dir, upload_runbooks_to_fake_gcs
from aegis_worker.rag.retriever import HybridRetriever

ROOT = Path(__file__).resolve().parents[2]
RUNBOOKS_DIR = ROOT / "sample_data" / "runbooks"


@pytest.mark.asyncio
async def test_gcs_upload_pgvector_hybrid_rag_and_lexical_fallback() -> None:
    cfg = Settings(llm_mode="replay", otel_enabled=False)
    engine = create_engine(cfg.database_url)
    embedder = EmbeddingClient(cfg)
    retriever = HybridRetriever(engine, embedder)

    try:
        # 1. Verify upload to fake-gcs-server works
        uploaded = await upload_runbooks_to_fake_gcs(
            RUNBOOKS_DIR,
            storage_emulator_host=cfg.storage_emulator_host or "http://localhost:4443",
            bucket=cfg.gcs_bucket_name,
        )
        assert uploaded == 72

        # 2. Ingest all 72 runbooks into Postgres pgvector + tsvector
        chunk_count = await ingest_from_local_dir(RUNBOOKS_DIR, engine=engine, embedder=embedder)
        assert chunk_count >= 140

        # 3. Run LangGraph Agentic RAG subgraph -> 100% code-verified citations
        rag_out = await run_agentic_rag(
            retriever,
            query="payments-api 502 bad gateway StripeTimeoutError after v2.14.0",
            service="payments-api",
        )
        assert rag_out["degraded_mode"] is False
        assert len(rag_out["citations"]) >= 1
        retrieved_ids = set(rag_out["retrieved_chunk_ids"])
        for cit in rag_out["citations"]:
            assert cit["chunk_id"] in retrieved_ids

        # 4. Simulate embedding outage -> graceful degradation to lexical-only
        embedder.fail_all = True
        degraded_res = await retriever.retrieve(
            "PostgreSQL connection pool saturated",
            service="orders-worker",
            mode="hybrid_rrf_rerank",
            top_k=5,
        )
        assert degraded_res.degraded_mode is True
        assert degraded_res.mode_used == "lexical_only"
        assert len(degraded_res.chunks) >= 1
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_retrieval_ablation_benchmark_meets_quality_floor() -> None:
    metrics = await run_retrieval_ablation(root_dir=ROOT)
    assert metrics["hybrid_rrf_rerank"]["recall_at_5"] >= 0.85
    assert metrics["hybrid_rrf_rerank"]["mrr_at_5"] >= 0.70


@pytest.mark.asyncio
async def test_firestore_episodic_memory_stores_and_recalls_past_incident() -> None:
    cfg = Settings(llm_mode="replay", otel_enabled=False)
    embedder = EmbeddingClient(cfg)
    memory = FirestoreEpisodicMemoryService(
        project_id=cfg.gcp_project_id,
        embedder=embedder,
        emulator_host=cfg.firestore_emulator_host,
    )
    ep_id = f"inc-{uuid4().hex[:8]}"
    try:
        await memory.add_incident_episode(
            app_name="aegis_ops",
            user_id="system",
            incident_id=ep_id,
            service="payments-api",
            root_cause="Stripe SDK socket timeout regression in v2.14.0 causing 502 spike",
            remediation_summary="Rolled back payments-api to v2.13.9",
            outcome="REMEDIATED",
        )
        resp = await memory.search_memory(
            app_name="aegis_ops",
            user_id="system",
            query="payments-api 502 spike Stripe timeout regression",
        )
        assert resp.memories is not None
        assert len(resp.memories) >= 1
        top_text = resp.memories[0].content.parts[0].text or ""  # type: ignore[index]
        assert "payments-api" in top_text
        assert "v2.13.9" in top_text
    finally:
        await memory.delete_memory(app_name="aegis_ops", user_id="system", memory_id=ep_id)
