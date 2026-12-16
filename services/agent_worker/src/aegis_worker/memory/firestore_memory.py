"""Google ADK BaseMemoryService backed by GCP Firestore (Native Vector Search / Emulator Cosine)."""

from __future__ import annotations

import math
import os
from datetime import UTC, datetime
from typing import Any

from google.adk.memory import BaseMemoryService
from google.adk.memory.base_memory_service import SearchMemoryResponse
from google.adk.memory.memory_entry import MemoryEntry
from google.adk.sessions import Session
from google.cloud import firestore
from google.genai import types

from aegis_worker.rag.embeddings import EmbeddingClient


def _cosine_similarity(a: list[float], b: list[float]) -> float:
    if not a or not b or len(a) != len(b):
        return 0.0
    dot = sum(x * y for x, y in zip(a, b, strict=False))
    na = math.sqrt(sum(x * x for x in a))
    nb = math.sqrt(sum(y * y for y in b))
    if na == 0.0 or nb == 0.0:
        return 0.0
    return dot / (na * nb)


class FirestoreEpisodicMemoryService(BaseMemoryService):
    """Stores structured past incident episodes in Firestore for semantic recall."""

    def __init__(
        self,
        *,
        project_id: str,
        embedder: EmbeddingClient,
        emulator_host: str | None = None,
        collection_name: str = "episodic_memories",
    ) -> None:
        self._project_id = project_id
        self._embedder = embedder
        self._emulator_host = emulator_host or None
        self._collection_name = collection_name
        if self._emulator_host:
            os.environ["FIRESTORE_EMULATOR_HOST"] = self._emulator_host
        elif os.environ.get("FIRESTORE_EMULATOR_HOST") == "":
            os.environ.pop("FIRESTORE_EMULATOR_HOST", None)
        self._client = firestore.AsyncClient(project=project_id)

    async def add_incident_episode(
        self,
        *,
        app_name: str,
        user_id: str,
        incident_id: str,
        service: str,
        root_cause: str,
        remediation_summary: str,
        outcome: str,
    ) -> str:
        """Persist a structured episodic memory document with its embedding."""
        summary_text = (
            f"Service: {service} | Root cause: {root_cause} | "
            f"Remediation: {remediation_summary} | Outcome: {outcome}"
        )
        embedding = await self._embedder.embed_text(summary_text)
        doc_ref = self._client.collection(self._collection_name).document(incident_id)
        payload: dict[str, Any] = {
            "app_name": app_name,
            "user_id": user_id,
            "incident_id": incident_id,
            "service": service,
            "root_cause": root_cause,
            "remediation_summary": remediation_summary,
            "outcome": outcome,
            "summary_text": summary_text,
            "embedding": embedding,
            "created_at": datetime.now(UTC).isoformat(),
        }
        await doc_ref.set(payload)
        return incident_id

    async def add_session_to_memory(self, session: Session) -> None:
        state = session.state or {}
        triage = state.get("triage") or {}
        inv = state.get("investigation") or {}
        rem = state.get("remediation") or {}
        service = triage.get("service", "unknown") if isinstance(triage, dict) else "unknown"
        root_cause = inv.get("root_cause", "N/A") if isinstance(inv, dict) else str(inv)
        rem_summary = rem.get("summary", "N/A") if isinstance(rem, dict) else str(rem)
        await self.add_incident_episode(
            app_name=session.app_name,
            user_id=session.user_id,
            incident_id=session.id,
            service=str(service),
            root_cause=str(root_cause),
            remediation_summary=str(rem_summary),
            outcome="RECORDED",
        )

    async def search_memory(
        self,
        *,
        app_name: str,
        user_id: str,
        query: str,
    ) -> SearchMemoryResponse:
        q_vec = await self._embedder.embed_text(query)
        col = self._client.collection(self._collection_name)

        scored: list[tuple[float, dict[str, Any]]] = []
        query_ref = col.where(filter=firestore.FieldFilter("app_name", "==", app_name))
        async for doc in query_ref.stream():
            data = doc.to_dict() or {}
            if data.get("user_id") != user_id:
                continue
            emb = data.get("embedding", [])
            if isinstance(emb, list):
                sim = _cosine_similarity(q_vec, [float(x) for x in emb])
                scored.append((sim, data))

        scored.sort(key=lambda pair: pair[0], reverse=True)
        entries = [
            MemoryEntry(
                content=types.Content(
                    role="model",
                    parts=[types.Part(text=str(item.get("summary_text", "")))],
                ),
                author="aegis_memory",
                timestamp=str(item.get("created_at", "")),
            )
            for _sim, item in scored[:5]
        ]
        return SearchMemoryResponse(memories=entries)

    async def delete_memory(
        self,
        *,
        app_name: str,
        user_id: str,
        memory_id: str | None = None,
    ) -> None:
        if memory_id is not None:
            await self._client.collection(self._collection_name).document(memory_id).delete()
            return
        col = self._client.collection(self._collection_name)
        q = col.where(filter=firestore.FieldFilter("app_name", "==", app_name))
        async for doc in q.stream():
            data = doc.to_dict() or {}
            if data.get("user_id") == user_id:
                await doc.reference.delete()
