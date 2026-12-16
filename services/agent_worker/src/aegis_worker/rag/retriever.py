"""Hybrid RAG retriever: pgvector cosine + PostgreSQL Full-Text Search (ts_rank_cd) + RRF + Reranking."""

from __future__ import annotations

import math
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Literal, Protocol

import structlog
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from .embeddings import EmbeddingClient, EmbeddingError, deterministic_embed
from .ingest import RunbookChunk, chunk_markdown

logger = structlog.get_logger(__name__)
_WORD_RE = re.compile(r"[a-z0-9_-]+")

RetrievalMode = Literal["vector_only", "lexical_only", "hybrid_rrf", "hybrid_rrf_rerank"]


@dataclass(frozen=True)
class RetrievedChunk:
    chunk_id: str
    source: str
    service: str
    severity: str
    heading: str
    content: str
    score: float


@dataclass
class RetrievalResult:
    chunks: list[RetrievedChunk] = field(default_factory=list)
    mode_used: str = "hybrid_rrf_rerank"
    degraded_mode: bool = False
    degradation_reason: str | None = None


class RetrieverLike(Protocol):
    """Protocol implemented by both PostgreSQL HybridRetriever and zero-cost LocalRunbookRetriever."""

    async def retrieve(
        self,
        query: str,
        *,
        service: str | None = None,
        severity: str | None = None,
        mode: RetrievalMode = "hybrid_rrf_rerank",
        top_k: int = 5,
    ) -> RetrievalResult: ...


def reciprocal_rank_fusion(
    ranked_lists: list[list[RetrievedChunk]],
    *,
    k: int = 60,
    top_k: int = 10,
) -> list[RetrievedChunk]:
    """Fuse multiple ranked candidate lists via Reciprocal Rank Fusion."""
    scores: dict[str, float] = {}
    items: dict[str, RetrievedChunk] = {}

    for rlist in ranked_lists:
        for rank, item in enumerate(rlist, start=1):
            scores[item.chunk_id] = scores.get(item.chunk_id, 0.0) + 1.0 / (k + rank)
            items[item.chunk_id] = item

    ordered = sorted(scores.items(), key=lambda kv: kv[1], reverse=True)[:top_k]
    return [
        RetrievedChunk(
            chunk_id=items[cid].chunk_id,
            source=items[cid].source,
            service=items[cid].service,
            severity=items[cid].severity,
            heading=items[cid].heading,
            content=items[cid].content,
            score=score,
        )
        for cid, score in ordered
    ]


def local_rerank(
    query: str,
    candidates: list[RetrievedChunk],
    *,
    service_hint: str | None = None,
    top_k: int = 5,
) -> list[RetrievedChunk]:
    """Lightweight cross-feature reranker (heading match, service match, bigram overlap, RRF prior)."""
    q_tokens = _WORD_RE.findall(query.lower())
    q_set = set(q_tokens)
    q_bigrams = {f"{q_tokens[i]} {q_tokens[i + 1]}" for i in range(len(q_tokens) - 1)}

    rescored: list[RetrievedChunk] = []
    for c in candidates:
        heading_l = c.heading.lower()
        body_l = c.content.lower()
        doc_tokens = set(_WORD_RE.findall(f"{heading_l} {body_l}"))
        overlap = len(q_set & doc_tokens) / max(len(q_set), 1)
        heading_overlap = len(q_set & set(_WORD_RE.findall(heading_l))) / max(len(q_set), 1)
        bigram_hits = sum(1 for bg in q_bigrams if bg in heading_l or bg in body_l) / max(
            len(q_bigrams), 1
        )
        service_bonus = 0.25 if (service_hint and c.service == service_hint) else 0.0
        combined = (
            (c.score * 10.0)
            + (overlap * 0.45)
            + (heading_overlap * 0.35)
            + (bigram_hits * 0.25)
            + service_bonus
        )
        rescored.append(
            RetrievedChunk(
                chunk_id=c.chunk_id,
                source=c.source,
                service=c.service,
                severity=c.severity,
                heading=c.heading,
                content=c.content,
                score=combined,
            )
        )
    rescored.sort(key=lambda item: item.score, reverse=True)
    return rescored[:top_k]


class HybridRetriever:
    """Hybrid pgvector + PostgreSQL Full-Text Search retriever with graceful lexical fallback."""

    def __init__(self, engine: AsyncEngine, embedder: EmbeddingClient) -> None:
        self._engine = engine
        self._embedder = embedder

    async def vector_search(
        self,
        query_vec: list[float],
        *,
        service: str | None = None,
        severity: str | None = None,
        top_k: int = 15,
    ) -> list[RetrievedChunk]:
        vec_literal = "[" + ",".join(f"{v:.6f}" for v in query_vec) + "]"
        filters = []
        params: dict[str, Any] = {"vec": vec_literal, "top_k": top_k}
        if service:
            filters.append("service = :service")
            params["service"] = service
        if severity:
            filters.append("severity = :severity")
            params["severity"] = severity
        where_clause = f"WHERE {' AND '.join(filters)}" if filters else ""

        sql = text(
            f"""
            SELECT chunk_id, source, service, severity, heading, content,
                   1.0 - (embedding <=> CAST(:vec AS vector)) AS score
            FROM runbook_chunks
            {where_clause}
            ORDER BY embedding <=> CAST(:vec AS vector) ASC
            LIMIT :top_k
            """  # noqa: S608
        )
        async with self._engine.connect() as conn:
            rows = (await conn.execute(sql, params)).mappings().all()
        return [
            RetrievedChunk(
                chunk_id=str(r["chunk_id"]),
                source=str(r["source"]),
                service=str(r["service"]),
                severity=str(r["severity"]),
                heading=str(r["heading"]),
                content=str(r["content"]),
                score=float(r["score"]),
            )
            for r in rows
        ]

    async def lexical_search(
        self,
        query: str,
        *,
        service: str | None = None,
        severity: str | None = None,
        top_k: int = 15,
    ) -> list[RetrievedChunk]:
        filters = ["search_tsv @@ websearch_to_tsquery('english', :q)"]
        params: dict[str, Any] = {"q": query, "top_k": top_k}
        if service:
            filters.append("service = :service")
            params["service"] = service
        if severity:
            filters.append("severity = :severity")
            params["severity"] = severity
        where_clause = "WHERE " + " AND ".join(filters)

        sql = text(
            f"""
            SELECT chunk_id, source, service, severity, heading, content,
                   ts_rank_cd(search_tsv, websearch_to_tsquery('english', :q)) AS score
            FROM runbook_chunks
            {where_clause}
            ORDER BY score DESC
            LIMIT :top_k
            """  # noqa: S608
        )
        async with self._engine.connect() as conn:
            rows = (await conn.execute(sql, params)).mappings().all()
        return [
            RetrievedChunk(
                chunk_id=str(r["chunk_id"]),
                source=str(r["source"]),
                service=str(r["service"]),
                severity=str(r["severity"]),
                heading=str(r["heading"]),
                content=str(r["content"]),
                score=float(r["score"]),
            )
            for r in rows
        ]

    async def retrieve(
        self,
        query: str,
        *,
        service: str | None = None,
        severity: str | None = None,
        mode: RetrievalMode = "hybrid_rrf_rerank",
        top_k: int = 5,
    ) -> RetrievalResult:
        if mode == "lexical_only":
            lex_hits = await self.lexical_search(
                query, service=service, severity=severity, top_k=top_k
            )
            return RetrievalResult(chunks=lex_hits, mode_used="lexical_only")

        # Try embedding; degrade gracefully to lexical-only on failure (never switch embedding models)
        try:
            q_vec = await self._embedder.embed_text(query)
        except EmbeddingError as exc:
            logger.warning("rag_embedding_failed_lexical_fallback", error=str(exc))
            lex_hits = await self.lexical_search(
                query, service=service, severity=severity, top_k=top_k
            )
            return RetrievalResult(
                chunks=lex_hits,
                mode_used="lexical_only",
                degraded_mode=True,
                degradation_reason="embedding_failed_lexical_fallback",
            )

        if mode == "vector_only":
            vec_hits = await self.vector_search(
                q_vec, service=service, severity=severity, top_k=top_k
            )
            return RetrievalResult(chunks=vec_hits, mode_used="vector_only")

        vec_hits = await self.vector_search(q_vec, service=service, severity=severity, top_k=20)
        lex_hits = await self.lexical_search(query, service=service, severity=severity, top_k=20)
        fused = reciprocal_rank_fusion([vec_hits, lex_hits], k=60, top_k=15)

        if mode == "hybrid_rrf":
            return RetrievalResult(chunks=fused[:top_k], mode_used="hybrid_rrf")

        reranked = local_rerank(query, fused, service_hint=service, top_k=top_k)
        return RetrievalResult(chunks=reranked, mode_used="hybrid_rrf_rerank")


def _cosine(a: list[float], b: list[float]) -> float:
    dot = sum(x * y for x, y in zip(a, b, strict=False))
    na = math.sqrt(sum(x * x for x in a))
    nb = math.sqrt(sum(y * y for y in b))
    if na == 0.0 or nb == 0.0:
        return 0.0
    return dot / (na * nb)


class LocalRunbookRetriever:
    """In-memory hybrid (vector + lexical + RRF + rerank) retriever over local Markdown runbooks.

    Provides zero-cost, Docker-free parity in CI and unit/eval runs when PostgreSQL is not active,
    or acts as an automatic fallback if ``runbook_chunks`` has not been seeded yet.
    """

    def __init__(
        self,
        runbooks_dir: Path | None = None,
        *,
        bucket: str = "aegis-ops-artifacts-local",
    ) -> None:
        default_dir = Path(__file__).resolve().parents[5] / "sample_data" / "runbooks"
        target_dir = runbooks_dir or default_dir
        self._entries: list[tuple[RunbookChunk, list[float], set[str]]] = []
        if target_dir.exists():
            for md_path in sorted(target_dir.glob("*.md")):
                raw = md_path.read_text(encoding="utf-8")
                source = f"gs://{bucket}/runbooks/{md_path.name}"
                for ch in chunk_markdown(raw, stem=md_path.stem, source=source):
                    vec = deterministic_embed(f"{ch.service} {ch.heading}\n{ch.content}")
                    terms = set(_WORD_RE.findall(f"{ch.heading} {ch.content}".lower()))
                    self._entries.append((ch, vec, terms))

    async def retrieve(
        self,
        query: str,
        *,
        service: str | None = None,
        severity: str | None = None,
        mode: RetrievalMode = "hybrid_rrf_rerank",
        top_k: int = 5,
    ) -> RetrievalResult:
        filtered = [
            entry
            for entry in self._entries
            if (not service or entry[0].service == service)
            and (not severity or entry[0].severity == severity)
        ]
        if not filtered:
            return RetrievalResult(chunks=[], mode_used=mode)

        q_terms = set(_WORD_RE.findall(query.lower()))
        lex_scored: list[RetrievedChunk] = []
        for ch, _vec, terms in filtered:
            overlap = len(q_terms & terms) / max(len(q_terms), 1)
            if overlap > 0:
                lex_scored.append(
                    RetrievedChunk(
                        chunk_id=ch.chunk_id,
                        source=ch.source,
                        service=ch.service,
                        severity=ch.severity,
                        heading=ch.heading,
                        content=ch.content,
                        score=overlap,
                    )
                )
        lex_scored.sort(key=lambda item: item.score, reverse=True)
        if mode == "lexical_only":
            return RetrievalResult(chunks=lex_scored[:top_k], mode_used="lexical_only")

        q_vec = deterministic_embed(query)
        vec_scored = [
            RetrievedChunk(
                chunk_id=ch.chunk_id,
                source=ch.source,
                service=ch.service,
                severity=ch.severity,
                heading=ch.heading,
                content=ch.content,
                score=_cosine(q_vec, vec),
            )
            for ch, vec, _terms in filtered
        ]
        vec_scored.sort(key=lambda item: item.score, reverse=True)
        if mode == "vector_only":
            return RetrievalResult(chunks=vec_scored[:top_k], mode_used="vector_only")

        fused = reciprocal_rank_fusion([vec_scored[:20], lex_scored[:20]], k=60, top_k=15)
        if mode == "hybrid_rrf":
            return RetrievalResult(chunks=fused[:top_k], mode_used="hybrid_rrf")

        reranked = local_rerank(query, fused, service_hint=service, top_k=top_k)
        return RetrievalResult(chunks=reranked, mode_used="hybrid_rrf_rerank")
