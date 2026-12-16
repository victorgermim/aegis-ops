# ADR 006: Authentication, Cost Guardrails & Zero-Cost Local Parity

- **Status:** Accepted
- **Date:** 2026-12-15

## Context

Public AI agent repositories face two operational risks:
1. Accidental secret leakage or unauthenticated LLM endpoints leading to runaway cloud bills.
2. High ongoing hosting costs when demonstrating a portfolio platform.

## Decision

1. **Layered Authentication:**
   - `POST /v1/incidents` requires either `X-API-Key` (ingest role) or valid `X-Aegis-Signature` (HMAC-SHA256 over raw body).
   - `POST /approve` and `/reject` require a distinct approver credential (`X-API-Key` matching `API_APPROVER_KEY`); ingest keys receive `403 Forbidden`.
   - Cloud Run services in Terraform (`infra/terraform/main.tf`) are private (`roles/run.invoker` granted only to least-privilege Pub/Sub OIDC and Cloud Scheduler service accounts; zero `allUsers` bindings).
2. **Per-Incident & Monthly Cost Guardrails:**
   - Distributed API rate limiting via Redis (`API_RATE_LIMIT_PER_MINUTE`).
   - Hard per-incident budgets enforced in `AegisLlmGateway`: `INCIDENT_MAX_DURATION_SECONDS` (240s), `INCIDENT_MAX_LLM_CALLS` (15), `INCIDENT_MAX_TOKENS` (32,000).
   - Terraform provisions GCP Billing Budget alerts at 50%, 90%, and 100% of a US$ 25/month cap, with `min_instance_count = 0` on Cloud Run and free-tier managed stores (Neon, Upstash Redis, Firestore Native).
3. **Zero-Cost Local Parity (Docker Compose + CI Terraform Validation):**
   - Full containerized execution (`api-service` + `agent-worker` + Postgres+pgvector + Redis + Pub/Sub & Firestore emulators + fake-gcs + Arize Phoenix) runs locally via `docker compose up` at US$ 0.
   - CI validates Terraform (`terraform fmt -check`, `terraform validate`), runs all unit tests and deterministic evals in record/replay mode (zero LLM spend), and scans for secrets with Gitleaks + `pip-audit`.

## Consequences

- **Positive:** Full production architecture and IaC are verifiable at US$ 0; deploying to GCP later requires only setting `terraform.tfvars` and triggering `deploy-gcp.yml` via Workload Identity Federation.
- **Negative:** Live GCP smoke tests are opt-in when an operator chooses to provision a GCP project.
