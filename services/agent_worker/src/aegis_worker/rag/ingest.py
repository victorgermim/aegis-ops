"""Markdown-aware runbook chunking and ingestion pipeline (GCS emulator / local -> Postgres pgvector)."""

from __future__ import annotations

import asyncio
import json
import re
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import httpx
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from .embeddings import EmbeddingClient

_FRONTMATTER_RE = re.compile(r"^---\s*\n(.*?)\n---\s*\n", re.DOTALL)
_HEADING_RE = re.compile(r"^(#{1,3})\s+(.+)$", re.MULTILINE)


@dataclass(frozen=True)
class RunbookChunk:
    chunk_id: str
    source: str
    service: str
    severity: str
    tags: list[str]
    heading: str
    content: str


def parse_frontmatter(raw: str) -> tuple[dict[str, Any], str]:
    match = _FRONTMATTER_RE.match(raw)
    if not match:
        return {}, raw
    meta: dict[str, Any] = {}
    for line in match.group(1).splitlines():
        if ":" in line:
            k, v = line.split(":", 1)
            key = k.strip().lower()
            val = v.strip()
            if key == "tags":
                meta[key] = [t.strip() for t in val.split(",") if t.strip()]
            else:
                meta[key] = val
    return meta, raw[match.end() :]


def chunk_markdown(raw_markdown: str, *, stem: str, source: str) -> list[RunbookChunk]:
    """Split a Markdown runbook along section headings while preserving document metadata."""
    meta, body = parse_frontmatter(raw_markdown)
    service = str(meta.get("service", "unknown"))
    severity = str(meta.get("severity", "SEV3"))
    tags: list[str] = list(meta.get("tags", []))

    matches = list(_HEADING_RE.finditer(body))
    if not matches:
        cleaned = body.strip()
        if not cleaned:
            return []
        return [
            RunbookChunk(
                chunk_id=f"{stem}#chunk-0",
                source=source,
                service=service,
                severity=severity,
                tags=tags,
                heading=stem,
                content=cleaned,
            )
        ]

    doc_title = matches[0].group(2).strip()
    chunks: list[RunbookChunk] = []
    for idx, m in enumerate(matches):
        heading = m.group(2).strip()
        start = m.end()
        end = matches[idx + 1].start() if idx + 1 < len(matches) else len(body)
        section_body = body[start:end].strip()
        if not section_body:
            continue
        full_heading = f"{doc_title} — {heading}" if heading != doc_title else doc_title
        chunks.append(
            RunbookChunk(
                chunk_id=f"{stem}#chunk-{len(chunks)}",
                source=source,
                service=service,
                severity=severity,
                tags=tags,
                heading=full_heading,
                content=section_body,
            )
        )
    return chunks


def _read_markdown_files(local_dir: Path) -> list[tuple[str, str, bytes]]:
    return [(p.name, p.stem, p.read_bytes()) for p in sorted(local_dir.glob("*.md"))]


async def upload_runbooks_to_fake_gcs(
    local_dir: Path,
    *,
    storage_emulator_host: str,
    bucket: str,
) -> int:
    """Upload local runbooks to fake-gcs-server so ingestion can run via GCS."""
    files = await asyncio.to_thread(_read_markdown_files, local_dir)
    base = storage_emulator_host.rstrip("/")
    async with httpx.AsyncClient(timeout=15.0) as client:
        await client.post(f"{base}/storage/v1/b", json={"name": bucket})
        uploaded = 0
        for name, _stem, data in files:
            obj_name = f"runbooks/{name}"
            resp = await client.post(
                f"{base}/upload/storage/v1/b/{bucket}/o",
                params={"uploadType": "media", "name": obj_name},
                content=data,
                headers={"Content-Type": "text/markdown"},
            )
            resp.raise_for_status()
            uploaded += 1
    return uploaded


async def ingest_chunks_to_postgres(
    chunks: list[RunbookChunk],
    *,
    engine: AsyncEngine,
    embedder: EmbeddingClient,
) -> int:
    """Embed and upsert RunbookChunks into PostgreSQL runbook_chunks."""
    now = datetime.now(UTC)
    upsert_sql = text(
        """
        INSERT INTO runbook_chunks (
            chunk_id, source, service, severity, tags, heading, content,
            embedding_model, embedding_version, created_at, embedding
        )
        VALUES (
            :chunk_id, :source, :service, :severity, CAST(:tags AS jsonb), :heading, :content,
            :embedding_model, :embedding_version, :created_at, CAST(:embedding AS vector)
        )
        ON CONFLICT (chunk_id) DO UPDATE SET
            source = EXCLUDED.source,
            service = EXCLUDED.service,
            severity = EXCLUDED.severity,
            tags = EXCLUDED.tags,
            heading = EXCLUDED.heading,
            content = EXCLUDED.content,
            embedding_model = EXCLUDED.embedding_model,
            embedding_version = EXCLUDED.embedding_version,
            created_at = EXCLUDED.created_at,
            embedding = EXCLUDED.embedding
        """
    )

    async with engine.begin() as conn:
        for chunk in chunks:
            vec = await embedder.embed_text(f"{chunk.service} {chunk.heading}\n{chunk.content}")
            vec_literal = "[" + ",".join(f"{v:.6f}" for v in vec) + "]"
            await conn.execute(
                upsert_sql,
                {
                    "chunk_id": chunk.chunk_id,
                    "source": chunk.source,
                    "service": chunk.service,
                    "severity": chunk.severity,
                    "tags": json.dumps(chunk.tags),
                    "heading": chunk.heading,
                    "content": chunk.content,
                    "embedding_model": embedder.model_name,
                    "embedding_version": embedder.model_version,
                    "created_at": now,
                    "embedding": vec_literal,
                },
            )
    return len(chunks)


async def ingest_from_local_dir(
    local_dir: Path,
    *,
    engine: AsyncEngine,
    embedder: EmbeddingClient,
    bucket: str = "aegis-ops-artifacts-local",
) -> int:
    """Chunk and ingest all Markdown runbooks from a local directory into Postgres."""
    files = await asyncio.to_thread(_read_markdown_files, local_dir)
    all_chunks: list[RunbookChunk] = []
    for name, stem, data in files:
        raw = data.decode("utf-8")
        source = f"gs://{bucket}/runbooks/{name}"
        all_chunks.extend(chunk_markdown(raw, stem=stem, source=source))
    return await ingest_chunks_to_postgres(all_chunks, engine=engine, embedder=embedder)
