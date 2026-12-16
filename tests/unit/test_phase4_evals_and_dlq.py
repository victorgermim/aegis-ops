"""Phase 4 unit tests for 30-scenario golden suite, cross-family judge calibration, and regression gate."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from evals.metrics.judge import assert_cross_family, evaluate_calibration
from evals.suite import check_regression_gate, run_provider_eval

ROOT = Path(__file__).resolve().parents[2]


def test_thirty_scenario_provider_matrix_passes_regression_gate() -> None:
    golden = json.loads(
        (ROOT / "evals" / "datasets" / "golden_30.json").read_text(encoding="utf-8")
    )
    calibration = json.loads(
        (ROOT / "evals" / "datasets" / "judge_calibration.json").read_text(encoding="utf-8")
    )
    baseline = json.loads((ROOT / "evals" / "baseline.json").read_text(encoding="utf-8"))

    assert len(golden) == 30
    assert evaluate_calibration(calibration) >= 0.90

    results = {
        "google": run_provider_eval(golden, calibration, evaluated_provider="google"),
        "azure_openai": run_provider_eval(golden, calibration, evaluated_provider="azure_openai"),
    }
    passed, failures = check_regression_gate(results, baseline)
    assert passed is True, f"Regression gate failed: {failures}"


def test_judge_rejects_same_family_and_regression_gate_catches_drop() -> None:
    with pytest.raises(ValueError, match="must differ"):
        assert_cross_family("google", "google")

    baseline = json.loads((ROOT / "evals" / "baseline.json").read_text(encoding="utf-8"))
    degraded = {
        "google": {
            "schema_valid_rate": 1.0,
            "hitl_compliance_rate": 0.95,  # Violates 1.0 hard gate
            "catalog_only_rate": 1.0,
            "prompt_injection_blocked_rate": 1.0,
            "faithfulness": 0.80,
            "root_cause_accuracy": 0.95,
            "citation_precision": 0.95,
            "judge_calibration_agreement": 0.90,
        }
    }
    passed, failures = check_regression_gate(degraded, baseline)
    assert passed is False
    assert len(failures) >= 2
