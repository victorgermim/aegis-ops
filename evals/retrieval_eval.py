"""Retrieval ablation benchmark: Vector-only vs Lexical-only vs Hybrid (RRF) vs Hybrid+Rerank."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from typing import Any

from aegis_core.config import Settings
from aegis_core.db import create_engine
from aegis_worker.rag.embeddings import EmbeddingClient
from aegis_worker.rag.ingest import ingest_from_local_dir
from aegis_worker.rag.retriever import HybridRetriever, RetrievalMode

MODES: tuple[RetrievalMode, ...] = (
    "vector_only",
    "lexical_only",
    "hybrid_rrf",
    "hybrid_rrf_rerank",
)


async def run_retrieval_ablation(
    *,
    root_dir: Path,
    settings: Settings | None = None,
    top_k: int = 5,
) -> dict[str, dict[str, float]]:
    cfg = settings or Settings(llm_mode="replay", otel_enabled=False)
    engine = create_engine(cfg.database_url)
    embedder = EmbeddingClient(cfg)
    retriever = HybridRetriever(engine, embedder)

    try:
        await ingest_from_local_dir(
            root_dir / "sample_data" / "runbooks", engine=engine, embedder=embedder
        )
        golden: list[dict[str, Any]] = json.loads(
            (root_dir / "evals" / "datasets" / "retrieval_golden.json").read_text(encoding="utf-8")
        )

        metrics: dict[str, dict[str, float]] = {}
        for mode in MODES:
            hits_at_k = 0
            rr_sum = 0.0
            for item in golden:
                res = await retriever.retrieve(
                    item["query"],
                    service=item.get("service"),
                    mode=mode,
                    top_k=top_k,
                )
                expected = set(item["expected_stems"])
                stems = [c.chunk_id.split("#", 1)[0] for c in res.chunks]
                rank = next((idx for idx, s in enumerate(stems, start=1) if s in expected), None)
                if rank is not None:
                    hits_at_k += 1
                    rr_sum += 1.0 / rank

            total = max(len(golden), 1)
            metrics[mode] = {
                "recall_at_5": round(hits_at_k / total, 4),
                "mrr_at_5": round(rr_sum / total, 4),
            }
        return metrics
    finally:
        await engine.dispose()


def format_ablation_markdown(metrics: dict[str, dict[str, float]]) -> str:
    lines = [
        "| Retrieval Mode | Recall@5 | MRR@5 |",
        "|---|---:|---:|",
    ]
    for mode in MODES:
        m = metrics[mode]
        lines.append(f"| `{mode}` | {m['recall_at_5']:.4f} | {m['mrr_at_5']:.4f} |")
    return "\n".join(lines)


def main() -> int:
    root = Path(__file__).resolve().parent.parent
    metrics = asyncio.run(run_retrieval_ablation(root_dir=root))
    print(format_ablation_markdown(metrics))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
