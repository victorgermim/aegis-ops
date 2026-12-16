"""Phase 3 unit tests for Markdown chunking, RRF fusion, and code-verified citations."""

from __future__ import annotations

from aegis_core.contracts import Citation
from aegis_worker.rag.graph import verify_citations
from aegis_worker.rag.ingest import chunk_markdown
from aegis_worker.rag.retriever import RetrievedChunk, reciprocal_rank_fusion


def test_markdown_chunker_extracts_frontmatter_and_headings() -> None:
    md = (
        "---\n"
        "service: payments-api\n"
        "severity: SEV1\n"
        "tags: stripe, timeout\n"
        "---\n\n"
        "# Payments Timeout\n\n"
        "## Symptoms\n502 spike on /v1/charges.\n\n"
        "## Remediation\nRollback to v2.13.9.\n"
    )
    chunks = chunk_markdown(md, stem="payments-timeout", source="gs://bucket/payments-timeout.md")
    assert len(chunks) == 2
    assert chunks[0].chunk_id == "payments-timeout#chunk-0"
    assert chunks[0].service == "payments-api"
    assert chunks[0].severity == "SEV1"
    assert chunks[0].tags == ["stripe", "timeout"]
    assert "Symptoms" in chunks[0].heading
    assert "Remediation" in chunks[1].heading


def test_rrf_boosts_chunks_appearing_in_both_vector_and_lexical_lists() -> None:
    c1 = RetrievedChunk("c1", "s1", "payments-api", "SEV1", "H1", "body1", 0.9)
    c2 = RetrievedChunk("c2", "s2", "payments-api", "SEV1", "H2", "body2", 0.8)
    c3 = RetrievedChunk("c3", "s3", "payments-api", "SEV1", "H3", "body3", 0.7)

    fused = reciprocal_rank_fusion([[c1, c2], [c2, c3]], k=60, top_k=3)
    assert fused[0].chunk_id == "c2"


def test_code_verified_citations_drops_hallucinated_chunk_ids() -> None:
    retrieved = [
        RetrievedChunk("real#chunk-0", "gs://b/real.md", "payments-api", "SEV1", "H", "body", 0.9)
    ]
    proposed = [
        Citation(chunk_id="real#chunk-0", source="gs://b/real.md", excerpt="real excerpt"),
        Citation(chunk_id="hallucinated#chunk-99", source="gs://b/fake.md", excerpt="made up"),
    ]
    verified = verify_citations(proposed, retrieved)
    assert len(verified) == 1
    assert verified[0].chunk_id == "real#chunk-0"
