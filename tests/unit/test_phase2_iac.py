"""Phase 2 static IaC & CD security/cost guardrail tests."""

from __future__ import annotations

from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
TF_MAIN = (ROOT / "infra" / "terraform" / "main.tf").read_text(encoding="utf-8")
DEPLOY_WORKFLOW = (ROOT / ".github" / "workflows" / "deploy-gcp.yml").read_text(encoding="utf-8")
CI_WORKFLOW = (ROOT / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8")


def test_terraform_enforces_private_cloud_run_and_scale_to_zero() -> None:
    tf_code = "\n".join(line for line in TF_MAIN.splitlines() if not line.lstrip().startswith("#"))
    assert "allUsers" not in tf_code
    assert "allAuthenticatedUsers" not in tf_code
    assert tf_code.count("min_instance_count = 0") >= 2
    assert 'ingress  = "INGRESS_TRAFFIC_INTERNAL_ONLY"' in tf_code
    assert 'value = "TRUE"' in tf_code  # GOOGLE_GENAI_USE_VERTEXAI=TRUE in Cloud Run


def test_terraform_provisions_dlq_oidc_firestore_and_billing_budget() -> None:
    assert "dead_letter_policy" in TF_MAIN
    assert "max_delivery_attempts = 5" in TF_MAIN
    assert "oidc_token" in TF_MAIN
    assert 'resource "google_firestore_database" "memory"' in TF_MAIN
    assert 'type        = "FIRESTORE_NATIVE"' in TF_MAIN
    assert 'resource "google_billing_budget" "monthly_cap"' in TF_MAIN
    assert 'resource "google_cloud_scheduler_job" "outbox_sweeper"' in TF_MAIN
    assert 'name = "API_INGEST_KEY"' in TF_MAIN
    assert 'name = "API_APPROVER_KEY"' in TF_MAIN
    assert 'name = "API_WEBHOOK_HMAC_SECRET"' in TF_MAIN
    assert 'name  = "FIRESTORE_EMULATOR_HOST"' in TF_MAIN
    assert 'name  = "STORAGE_EMULATOR_HOST"' in TF_MAIN
    assert '"X-API-Key" = var.sweeper_api_key' in TF_MAIN


def test_cd_uses_wif_and_ci_validates_terraform() -> None:
    assert "workload_identity_provider:" in DEPLOY_WORKFLOW
    assert "id-token: write" in DEPLOY_WORKFLOW
    assert "credentials_json" not in DEPLOY_WORKFLOW
    assert "terraform validate" in CI_WORKFLOW
