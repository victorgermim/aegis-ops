"""Baseline smoke tests for the Phase 0 workspace."""

import aegis_core


def test_aegis_core_version() -> None:
    assert aegis_core.__version__ == "0.1.0"
