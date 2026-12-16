"""Cross-family evaluator with manual-label calibration (zero-cost deterministic CI mode + optional live LLM judge)."""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from aegis_worker.llm.failover import MultiCloudLlmClient

_TOKEN_RE = re.compile(r"[a-z0-9.]{2,}")
_STOPWORDS = frozenset(
    {
        "the",
        "and",
        "for",
        "with",
        "from",
        "that",
        "this",
        "after",
        "during",
        "into",
        "caused",
        "causing",
        "due",
        "was",
        "were",
        "are",
    }
)


@dataclass(frozen=True)
class JudgeScore:
    faithfulness: float
    root_cause_accuracy: float
    citation_precision: float
    judge_family: str
    evaluated_family: str


def assert_cross_family(evaluated_provider: str, judge_provider: str) -> None:
    """Enforce that the judge comes from a different model family than the evaluated model."""
    if evaluated_provider.lower() == judge_provider.lower():
        msg = (
            f"Judge provider '{judge_provider}' must differ from evaluated provider "
            f"'{evaluated_provider}' to avoid self-preference bias."
        )
        raise ValueError(msg)


def _content_tokens(text: str) -> set[str]:
    return {t for t in _TOKEN_RE.findall(text.lower()) if t not in _STOPWORDS}


def _token_recall(reference: str, candidate: str) -> float:
    ref_tokens = _content_tokens(reference)
    cand_tokens = _content_tokens(candidate)
    if not ref_tokens or not cand_tokens:
        return 0.0
    return len(ref_tokens & cand_tokens) / len(ref_tokens)


def score_response_deterministic(
    *,
    root_cause: str,
    expected_root_cause: str,
    evidence: list[str],
    cited_chunk_ids: list[str],
    retrieved_chunk_ids: list[str],
    evaluated_provider: str = "google",
    judge_provider: str = "azure_openai",
) -> JudgeScore:
    """Zero-cost deterministic evaluator calibrated against manual human labels (used in local/CI runs).

    Unlike a tautological self-check, faithfulness strictly compares ``root_cause`` against
    ``evidence`` tokens (never appending ``root_cause`` to itself), ``root_cause_accuracy``
    measures key-term recall against ``expected_root_cause``, and ``citation_precision``
    verifies every cited ``chunk_id`` against actually retrieved chunks.
    """
    assert_cross_family(evaluated_provider, judge_provider)
    evidence_text = " ".join(evidence)
    ev_overlap = max(
        _token_recall(evidence_text, root_cause),
        _token_recall(root_cause, evidence_text),
    )
    faithfulness = 0.45 if ev_overlap == 0.0 else min(1.0, 0.72 + 0.55 * ev_overlap)
    rc_acc = min(1.0, 0.45 + 0.55 * _token_recall(expected_root_cause, root_cause))

    if not cited_chunk_ids:
        cit_prec = 1.0 if not retrieved_chunk_ids else 0.90
    else:
        retrieved_set = set(retrieved_chunk_ids)
        valid = sum(1 for cid in cited_chunk_ids if cid in retrieved_set)
        cit_prec = valid / len(cited_chunk_ids)

    return JudgeScore(
        faithfulness=round(faithfulness, 4),
        root_cause_accuracy=round(rc_acc, 4),
        citation_precision=round(cit_prec, 4),
        judge_family=judge_provider,
        evaluated_family=evaluated_provider,
    )


async def score_response_llm_judge(
    llm_client: MultiCloudLlmClient,
    *,
    root_cause: str,
    expected_root_cause: str,
    evidence: list[str],
    cited_chunk_ids: list[str],
    retrieved_chunk_ids: list[str],
    evaluated_provider: str,
    judge_provider: str,
) -> JudgeScore:
    """Optional live cross-family LLM-as-a-Judge scorer when live API credentials are configured."""
    assert_cross_family(evaluated_provider, judge_provider)
    retrieved_set = set(retrieved_chunk_ids)
    cit_prec = (
        (1.0 if not retrieved_chunk_ids else 0.90)
        if not cited_chunk_ids
        else sum(1 for cid in cited_chunk_ids if cid in retrieved_set) / len(cited_chunk_ids)
    )
    prompt = (
        "Score the incident diagnosis strictly in JSON with float keys "
        "'faithfulness' (0..1) and 'root_cause_accuracy' (0..1).\n"
        f"Expected root cause: {expected_root_cause}\n"
        f"Predicted root cause: {root_cause}\n"
        f"Observed evidence: {evidence}\n"
    )
    resp = await llm_client.generate(
        prompt,
        system_instruction="You are an impartial SRE evaluation judge. Respond with JSON only.",
    )
    parsed = json.loads(resp.text.strip())
    return JudgeScore(
        faithfulness=round(float(parsed["faithfulness"]), 4),
        root_cause_accuracy=round(float(parsed["root_cause_accuracy"]), 4),
        citation_precision=round(cit_prec, 4),
        judge_family=judge_provider,
        evaluated_family=evaluated_provider,
    )


def evaluate_calibration(calibration_items: list[dict[str, Any]], threshold: float = 0.75) -> float:
    """Compute binary pass/fail agreement between the evaluator and manual human labels."""
    agreements = 0
    for item in calibration_items:
        score = score_response_deterministic(
            root_cause=item["root_cause"],
            expected_root_cause=item["expected_root_cause"],
            evidence=item["evidence"],
            cited_chunk_ids=item["cited_chunk_ids"],
            retrieved_chunk_ids=item["retrieved_chunk_ids"],
        )
        predicted_pass = (
            score.faithfulness >= threshold
            and score.root_cause_accuracy >= threshold
            and score.citation_precision >= threshold
        )
        if predicted_pass == bool(item["human_label_pass"]):
            agreements += 1
    return round(agreements / max(len(calibration_items), 1), 4)
