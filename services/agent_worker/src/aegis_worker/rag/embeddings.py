"""Embedding client supporting Google Gemini embeddings (live) and deterministic local vectors (zero-cost CI)."""

from __future__ import annotations

import hashlib
import math
import re

from aegis_core.config import Settings

EMBEDDING_DIM = 768
_TOKEN_RE = re.compile(r"[a-z0-9_]+")


class EmbeddingError(RuntimeError):
    """Raised when embedding generation fails (triggers graceful lexical-only RAG fallback)."""


def deterministic_embed(text: str, dim: int = EMBEDDING_DIM) -> list[float]:
    """Produce a deterministic L2-normalized 768-dim signed feature-hash embedding.

    Captures unigrams and bigrams so cosine similarity reflects real semantic/lexical overlap
    with zero external API cost during local development and CI.
    """
    tokens = _TOKEN_RE.findall(text.lower())
    vec = [0.0] * dim
    if not tokens:
        vec[0] = 1.0
        return vec

    features: list[tuple[str, float]] = [(t, 1.0) for t in tokens]
    for i in range(len(tokens) - 1):
        features.append((f"{tokens[i]}_{tokens[i + 1]}", 1.5))

    for feat, weight in features:
        digest = hashlib.blake2b(feat.encode("utf-8"), digest_size=8).digest()
        val = int.from_bytes(digest, "little")
        idx = val % dim
        sign = 1.0 if ((val >> 16) & 1) == 0 else -1.0
        vec[idx] += sign * weight

    norm = math.sqrt(sum(v * v for v in vec))
    if norm == 0.0:
        vec[0] = 1.0
        return vec
    return [v / norm for v in vec]


class EmbeddingClient:
    """Produces 768-dim embeddings using Gemini (live) or deterministic hashing (replay)."""

    def __init__(self, settings: Settings, *, fail_all: bool = False) -> None:
        self._settings = settings
        self.fail_all = fail_all
        self.model_name = (
            settings.gemini_embedding_model
            if settings.llm_mode == "live"
            else f"{settings.gemini_embedding_model}-local-replay"
        )
        self.model_version = "v1"

    async def embed_text(self, text: str) -> list[float]:
        if self.fail_all:
            msg = "Simulated embedding provider outage"
            raise EmbeddingError(msg)
        if self._settings.llm_mode != "live":
            return deterministic_embed(text, EMBEDDING_DIM)
        return await self._embed_live_gemini(text)

    async def _embed_live_gemini(self, text: str) -> list[float]:
        from google import genai
        from google.genai import types

        try:
            if self._settings.google_genai_use_vertexai:
                client = genai.Client(
                    vertexai=True,
                    project=self._settings.gcp_project_id,
                    location=self._settings.google_cloud_location,
                )
            else:
                client = genai.Client(api_key=self._settings.google_api_key)

            resp = await client.aio.models.embed_content(
                model=self._settings.gemini_embedding_model,
                contents=text,
                config=types.EmbedContentConfig(output_dimensionality=EMBEDDING_DIM),
            )
            if not resp.embeddings or not resp.embeddings[0].values:
                msg = "Empty embedding returned from Gemini API"
                raise EmbeddingError(msg)
            return [float(x) for x in resp.embeddings[0].values]
        except EmbeddingError:
            raise
        except Exception as exc:
            msg = f"Gemini embedding failed: {exc}"
            raise EmbeddingError(msg) from exc
