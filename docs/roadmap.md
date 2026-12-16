# AegisOps Development Roadmap

This roadmap tracks the phased delivery of **AegisOps**. Every phase ends in a verifiable, shippable milestone.

## Guiding Principles

1. **Vertical slice first:** End-to-end event flow reaches GCP early (Phase 2) so cloud-specific concerns (OIDC push auth, ack deadlines, cold starts) are validated while changes are cheap.
2. **Evals and tracing from Phase 1:** Every agent execution emits OpenTelemetry traces and is guarded by deterministic evaluation checks.
3. **Secure by default:** Private Cloud Run (IAM), API key / HMAC auth, secret scanning (`pre-commit` + CI), per-incident LLM budgets, and monthly cloud billing alerts (US$ 25/month cap).
4. **LLM proposes, deterministic code executes:** Agents only hold read-only tools. Actions come from a closed catalog with fixed risk levels and are executed outside the LLM by a deterministic executor.

---

## Phase 0 — Foundation

**Goal:** Production-grade repository baseline with key technical uncertainties resolved via time-boxed spikes.

- `uv` Python 3.12 workspace (`packages/aegis_core`, `services/api_service`, `services/agent_worker`) with `ruff`, `mypy --strict`, `pytest`, `pytest-asyncio`, `httpx`.
- Security guardrails: `pre-commit` (Gitleaks + ruff), `.dockerignore`, Dependabot, GitHub Actions CI with SHA-pinned actions, `pip-audit`, and Gitleaks.
- Local Docker Compose stack: PostgreSQL 17 + `pgvector`, Redis 7, Pub/Sub emulator (with topic/subscription init), Firestore emulator, `fake-gcs-server`, Arize Phoenix.
- Time-boxed spikes:
  - **(a)** Pub/Sub emulator push delivery & dead-letter policy behavior.
  - **(b)** Google ADK `output_schema` + tools reliability (Gemini and LiteLLM/Azure) & `DatabaseSessionService` schema isolation.
  - **(c)** Postgres lexical search capabilities (BM25 extension availability vs native full-text `ts_rank_cd`).
- Architecture Decision Records: ADRs 001–004.

**Exit criteria:** `docker compose up` healthy; CI green; test secret blocked by pre-commit; spikes documented in ADRs.

---

## Phase 1 — Local Vertical Slice

**Goal:** Shallow but complete event-driven incident lifecycle running locally in containers, traced and evaluated.

- `packages/aegis_core`: strict Pydantic v2 contracts, closed action catalog with fixed risk tiers, hexagonal ports.
- `services/api_service`: `POST /v1/incidents` (`Idempotency-Key`, API key / HMAC auth, Redis rate limiting), SQLAlchemy 2.0 async + Alembic, transactional outbox + sweeper endpoint, `GET /v1/incidents/{id}`, `POST /approve` & `/reject`, `/livez`, `/readyz`.
- `services/agent_worker`: idempotent Pub/Sub push handler (conditional update + lease), ADK `SequentialAgent` (`Triage` → `Investigation` → `Remediation`), `DatabaseSessionService` (isolated Postgres schema), read-only tools backed by `scenarios/`, per-incident time/call/token budget, unified deterministic executor consuming `incident-approved` (for both `LOW` and `APPROVED` actions).
- OpenTelemetry tracing to Arize Phoenix with `traceparent` propagation across Pub/Sub and structured JSON logging with secret redaction.
- 5 deterministic scenario evals with record/replay for zero-cost CI.
- Multi-stage non-root Dockerfiles.

**Exit criteria:** End-to-end incident flow + HITL approval + deterministic execution + idempotency + traces in Phoenix + CI green.

---

## Phase 2 — Minimal GCP Deployment (`v0.2` Milestone)

**Goal:** Run the Phase 1 vertical slice on GCP under strict IAM and budget guardrails.

- Terraform (`infra/terraform/`): Artifact Registry, 2 private Cloud Run services (`min_instances = 0`, IAM auth), Pub/Sub topics + OIDC push subscriptions + DLQ, GCS bucket, Firestore Native database, Secret Manager (Azure OpenAI key + Upstash Redis credentials), Cloud Scheduler outbox sweeper, billing budget & alerts (50% / 90% / 100% of US$ 25/month).
- Managed stores on free tiers: Neon PostgreSQL (`pgvector`), Upstash Redis (TLS), Firestore Native.
- Vertex AI via Service Account ADC (no static GCP keys).
- GitHub Actions CD (`deploy-gcp.yml`) via Workload Identity Federation.
- Cloud Trace export + ADRs 005 & 006.

**Exit criteria:** Smoke test passes on GCP; slow-scenario test validates ack deadline/timeout; failing message lands in DLQ; billing alerts active.

---

## Phase 3 — Advanced Agentic RAG (LangGraph) & Episodic Memory

**Goal:** Grounded diagnoses backed by verifiable runbook citations and past incident memory.

- 60–100 synthetic runbooks with distractors (same symptom, different service/root cause).
- Ingestion pipeline (GCS → Markdown-aware chunking → metadata → `gemini-embedding-001` → Postgres `pgvector` + lexical column).
- Hybrid retrieval (vector + lexical via RRF), metadata filtering, Vertex AI Ranking API reranker, graceful degradation to lexical-only if query embedding fails.
- LangGraph subgraph (`retrieve` → `grade_relevance` → `rewrite_query` (max 2 loops) → `synthesize_with_citations`) exposed as a tool to `InvestigationAgent`.
- Episodic memory: ADK `BaseMemoryService` over Firestore (native Vector Search on GCP; local cosine fallback on emulator).
- Retrieval evaluation: golden query→chunk set, `recall@k`, `MRR`, and ablation table (vector vs lexical vs hybrid vs hybrid+rerank).

**Exit criteria:** 100% code-verified citations (`chunk_id` present in retrieved set), ablation table generated, past incident retrieved and applied in diagnosis.

---

## Phase 4 — Resilience, Multi-Cloud Failover & Full Eval Suite

**Goal:** Production-hardened LLM failover, security evaluation, and automated regression gating.

- Shared LLM Gateway (ADK + LangGraph): retries with backoff, timeouts, Redis-backed circuit breaker, automatic failover from Vertex AI Gemini to Azure OpenAI (v1 API) on `429`/`5xx`/timeout.
- Automated fault-injection failover tests.
- ~30-scenario golden dataset covering ambiguous cases, edge cases, and direct/indirect prompt injection.
- Evaluators: hard deterministic gates + cross-family LLM-as-a-Judge calibrated against ~10 manual labels, executed across both Gemini and Azure OpenAI.
- `eval-regression.yml` (PR label `run-evals`, nightly, manual) comparing against `evals/baseline.json` with tolerance and posting Markdown PR reports.
- DLQ safe replay CLI (`scripts/`) and OpenTelemetry GenAI token/cost metrics.

**Exit criteria:** Simulated Gemini outage fails over cleanly to Azure; evals pass on both providers; automated regression report posted on PR.

---

## Phase 5 — Showcase

**Goal:** Portfolio-ready documentation, resilience evidence, and demo.

- Final `README.md` with architecture diagrams, ADR links, retrieval ablation table, eval results, and trace screenshots.
- Light load test and chaos test (primary LLM outage) results documented.
- 2–3 minute English demo video covering the full incident lifecycle, traces, HITL approval, execution, and CI evals.
