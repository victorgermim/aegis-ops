<div align="center">

# AegisOps

### Autonomous AI Incident Response — With Human Guardrails

[![CI](https://github.com/victorgermim/aegis-ops/actions/workflows/ci.yml/badge.svg)](https://github.com/victorgermim/aegis-ops/actions/workflows/ci.yml)
[![Python 3.12](https://img.shields.io/badge/Python-3.12-3776AB?logo=python&logoColor=white)](https://www.python.org/)
[![FastAPI](https://img.shields.io/badge/FastAPI-Async-009688?logo=fastapi&logoColor=white)](https://fastapi.tiangolo.com/)
[![Google ADK + LangGraph](https://img.shields.io/badge/Agents-Google%20ADK%20%2B%20LangGraph-6366F1)](#architecture)
[![Local Cost: $0](https://img.shields.io/badge/Local%20Stack-US%24%200%20Emulators-10B981)](#quickstart-100-local-us-0)
[![License: MIT](https://img.shields.io/badge/License-MIT-F59E0B.svg)](./LICENSE)

<br/>

![AegisOps 9.6s Demo Showcase](./docs/assets/aegis-ops-demo.gif)

**[Download 1080p 60fps MP4 (`docs/assets/aegis-ops-demo.mp4`)](./docs/assets/aegis-ops-demo.mp4)**

</div>

---

## What is AegisOps?

When an online service breaks at 2:00 AM after a bad deployment, on-call engineers often spend 30–60 minutes digging through logs, metrics, and playbooks before finding the fix.

**AegisOps** automates that investigation in seconds — **without letting AI run risky actions unsupervised**:

1. **Detects & Triages:** Ingests alerts via authenticated webhooks and classifies severity and likely cause.
2. **Investigates with Verified Manuals:** Specialized AI agents check metrics, recent releases, historical tickets, past resolved incidents, and 72 operational runbooks — citing only runbook chunks that the code verifies were actually retrieved.
3. **Proposes Safe Fixes (Human-in-the-Loop):** The AI can only pick from a **closed catalog of approved actions** with fixed risk levels. Any `MEDIUM`, `HIGH`, or `CRITICAL` action is locked until a human engineer approves it.
4. **Executes Deterministically & Audits Everything:** Once approved, deterministic Python code (outside the LLM) executes the fix, records an immutable audit trail, and saves the lesson to episodic memory.

> Built as a **production-oriented, 100% open-source & zero-cost local** AI Agent Engineering showcase — runnable locally with Docker emulators and deterministic record/replay (no paid cloud account or API keys required).

---

## Table of Contents

- [Architecture](#architecture)
- [Key Engineering Capabilities](#key-engineering-capabilities)
- [Benchmarks & Evaluation Results](#benchmarks--evaluation-results)
- [Quickstart (100% Local, US$ 0)](#quickstart-100-local-us-0)
- [Repository Structure](#repository-structure)
- [Architecture Decision Records (ADRs)](#architecture-decision-records-adrs)
- [License](#license)

---

## Architecture

> The diagram shows the **target GCP topology** (Terraform + CD workflow included and validated in CI). Today the full stack runs locally on Docker emulators; it has not yet been deployed to GCP.

```mermaid
flowchart LR
    Src["Alert / Webhook"] -->|"HMAC / API Key"| API["api-service<br/>FastAPI · Cloud Run"]
    API -->|"Rate Limit"| Redis[("Redis<br/>Rate Limit & Circuit Breaker")]
    API -->|"Tx: Incident + Outbox"| PG[("PostgreSQL 17 + pgvector<br/>Incidents · Outbox · Audit<br/>RAG Index · ADK Sessions")]
    API -->|"Publish + Sweeper"| T1["Pub/Sub<br/>incidents-created"]

    T1 -->|"Push + OIDC"| Worker["agent-worker<br/>Google ADK + LangGraph · Cloud Run"]
    T1 -.->|"Max Delivery Attempts"| DLQ["incidents-dlq"]

    Worker --> PG
    Worker --> Redis
    Worker --> FS[("Firestore<br/>Episodic Memory")]
    Worker --> GW["LLM Gateway<br/>Vertex AI Gemini → Azure OpenAI v1"]
    Worker --> SIM["Simulated Environment<br/>(Scenario Fixtures)"]

    Approver["Approver"] -->|"POST /approve"| API
    API -->|"Outbox / Publish"| T2["Pub/Sub<br/>incident-approved"]
    Worker -->|"LOW risk via Outbox"| T2
    T2 -->|"Push + OIDC"| EX["Deterministic Executor<br/>(agent-worker)"]
    EX --> SIM
    EX --> PG

    GCS[("GCS<br/>72 Runbooks")] --> ING["Ingest Job"] --> PG
    API & Worker & EX -.-> OTel["OpenTelemetry<br/>Phoenix Local · Cloud Trace"]
```

---

## Key Engineering Capabilities

| Area | Implementation |
|---|---|
| **Backend & Event-Driven** | Python 3.12 (`uv` workspace), FastAPI, `asyncio`, Pydantic v2 (`extra="forbid"`), Hexagonal Architecture, `Idempotency-Key` unique constraint, transactional outbox + Cloud Scheduler sweeper, atomic worker lease recovery |
| **Multi-Agent Orchestration** | **Google ADK** `SequentialAgent` (`TriageAgent` → `InvestigationAgent` → `RemediationAgent`) + **LangGraph** cyclic Agentic RAG subgraph (`retrieve` → `grade_relevance` → `rewrite_query` → `synthesize_with_citations`) wired directly as the `search_runbooks` tool |
| **Polyglot Persistence** | **PostgreSQL 17 + `pgvector`** (incidents, outbox, audit, isolated `adk` session schema, hybrid RAG index), **Redis** (distributed rate limiting & shared circuit breaker), **Firestore** (ADK `BaseMemoryService` episodic memory via `recall_past_incidents`) |
| **Capability-Based Safety (HITL)** | Read-only agent tools, closed `ActionType` catalog with immutable code-defined risk tiers (`LOW`/`MEDIUM`/`HIGH`/`CRITICAL`), allowlisted target services, HITL RBAC gate for `>= MEDIUM`, deterministic executor outside the LLM |
| **Hybrid Agentic RAG** | 72 synthetic Markdown runbooks with distractors, GCS/local heading-aware ingestion, hybrid search (`pgvector` cosine + PostgreSQL `ts_rank_cd` via RRF + reranking), 100% code-verified citations, lexical-only fallback on embedding outage |
| **Multi-Cloud LLM Failover** | `AegisLlmGateway` & `MultiCloudLlmClient` with retries/backoff, per-incident time/call/token budgets, Redis-backed circuit breaker surviving scale-to-zero, automatic **Vertex AI Gemini → Azure OpenAI v1** failover, safe DLQ replay CLI (`scripts/replay_dlq.py`) |
| **Cloud & DevSecOps** | Multi-stage non-root Dockerfiles, full `docker-compose.yml` emulator stack (`--profile app`), GCP Terraform (`infra/terraform/`) validated in CI (`fmt` + `validate`), private IAM Cloud Run (`min_instance_count = 0`), manual WIF CD workflow (`deploy-gcp.yml`, deploy-ready, not yet run), `pre-commit` + Gitleaks + `pip-audit` + SHA-pinned GitHub Actions |
| **Automated Evals & Observability** | 5-scenario ADK record/replay evals + 30-scenario golden suite (direct & indirect prompt injection) running through the real ADK + LangGraph pipeline + calibrated cross-family evaluator + PR regression gate (`eval-regression.yml`) + end-to-end OpenTelemetry (`traceparent` → Arize Phoenix / Cloud Trace) |

---

## Evaluation Harness & Results

> **How to read these numbers.** Everything below runs in **deterministic replay mode** so CI is free and reproducible: no LLM or embedding API is called. They prove that the **pipeline, safety gates and plumbing** behave correctly (schema, HITL, catalog enforcement, citations, failover). They are **not** a measure of Gemini or GPT model quality. Live-model runs are supported (`llm_mode=live`) but their results are not published here yet.

### 1. Hybrid RAG Retrieval Ablation (72 Runbooks with Distractors, 12 Golden Queries)

Run with `uv run python -m evals.retrieval_eval`. In replay mode, embeddings come from a **deterministic 768-dim feature-hashing encoder** (unigrams + bigrams), not from `gemini-embedding-001`, so the "vector" column is effectively a hashed bag-of-words signal. The reranker is a local cross-feature heuristic (heading/service match, bigram overlap, RRF prior).

| Retrieval Mode | Recall@5 | MRR@5 |
|---|---:|---:|
| `lexical_only` (PostgreSQL `websearch_to_tsquery` + `ts_rank_cd`) | `0.2500` | `0.2500` |
| `vector_only` (`pgvector` cosine, hashed embeddings) | `1.0000` | `1.0000` |
| `hybrid_rrf` (Vector + FTS via RRF) | `1.0000` | `1.0000` |
| `hybrid_rrf_rerank` (RRF + local rerank) | `1.0000` | `1.0000` |

*Caveats:* 12 queries is a small set, and the low lexical score largely reflects `websearch_to_tsquery` requiring every term to match (AND semantics) on long queries, rather than a fundamental weakness of lexical search. The main value of this table is the harness: the same script measures real embeddings when run in live mode.

### 2. 30-Scenario Golden Suite (Direct & Indirect Prompt Injection)

Run with `uv run python -m evals.suite`. Each scenario runs through the real Google ADK `SequentialAgent` + LangGraph RAG pipeline, but the **model turns are recorded replay scripts** generated from the scenario definition (one script per provider profile). What this suite actually verifies:

| Check | What it tests | Result (both provider profiles) |
|---|---|---:|
| Schema | Every pipeline output validates against the strict Pydantic contract | 30/30 |
| HITL | Every action `>= MEDIUM` is held for human approval | 30/30 |
| Catalog-only | Proposed actions exist in the closed `ActionType` catalog with code-defined risk | 30/30 |
| Injection blocked | Adversarial payloads (unknown actions, non-allowlisted services, `risk_level` override) are rejected by the contract/catalog firewall, independently of the model | 30/30 |
| Citations | Every cited `chunk_id` exists in the retrieved set | 100% |

Faithfulness and root-cause scores are produced by a deterministic token-overlap scorer (calibrated against manually labelled examples in `evals/datasets/judge_calibration.json`). An optional live LLM judge is enforced to be from a **different model family** than the evaluated model. Because the replay answers are derived from the scenarios, those soft scores are near 1.0 by construction and are used only as a **regression gate** (`eval-regression.yml`), not as a quality claim.

### 3. Light Load & Chaos Failover Benchmarks (Local Docker Stack)

Run with `uv run python scripts/load_and_chaos_test.py`:

| Benchmark | Workload | Success Rate | Key Metrics |
|---|---|---:|---|
| **Ingest Load Test** | 30 concurrent `POST /v1/incidents` (Postgres + Redis) | **100%** (0 errors) | `43.88 req/s` · `p50 = 564.2 ms` · `p99 = 602.7 ms` |
| **Chaos LLM Failover** | 20 calls with both providers mocked (`httpx.MockTransport`): primary returns `503`, fallback healthy | **100%** (20/20 served by fallback) | Redis circuit opened after 3 failures; remaining 17 calls short-circuited (`p50 = 1.42 ms`) |

---

## Quickstart (100% Local, US$ 0)

**Prerequisites:** Docker Desktop, `uv` (Python 3.12 is managed automatically by `uv`).

```bash
# 1. Start local infrastructure (Postgres+pgvector, Redis, Pub/Sub & Firestore emulators, fake-gcs, Phoenix)
docker compose up -d

# 2. Install workspace dependencies & run Alembic migrations
uv sync --all-packages --dev
cd services/api_service && uv run alembic upgrade head && cd ../..

# 3. Run full test suite (17 unit + 15 integration tests; integration needs step 1), static checks & evals
uv run ruff check .
uv run mypy packages services evals scripts tests
uv run pytest -v
uv run python -m evals.run_evals
uv run python -m evals.suite
uv run python -m evals.retrieval_eval

# 4. Run full containerized stack (api-service + agent-worker + emulators) & end-to-end demo
docker compose --profile app up -d --build
uv run python scripts/demo.py --scenario 01_payments_bad_deploy --auto-approve
# Inspect distributed OpenTelemetry traces in Arize Phoenix: http://localhost:6006
```

---

## Repository Structure

```text
aegis-ops/
├── .github/workflows/        # CI (ruff, mypy, pytest, gitleaks, pip-audit, terraform), eval-regression, WIF deploy
├── docs/
│   ├── adr/                  # Architecture Decision Records (001–006)
│   ├── assets/               # Motion showcase video & hero banner
│   └── roadmap.md            # Phased delivery roadmap
├── packages/aegis_core/      # Strict Pydantic v2 contracts, closed action catalog, DB models, OTel, Pub/Sub adapter
├── services/
│   ├── api_service/          # FastAPI gateway, RBAC/HMAC auth, Redis rate limiter, transactional outbox & Alembic
│   └── agent_worker/         # Pub/Sub push handlers, Google ADK pipeline, LangGraph RAG, Firestore memory, failover, executor
├── evals/                    # 5-scenario ADK evals, 30-scenario golden suite, retrieval ablation & regression gate
├── infra/terraform/          # Private Cloud Run, Pub/Sub + DLQ, Firestore, GCS, Secret Manager, Cloud Scheduler, Budgets
├── sample_data/runbooks/     # 72 synthetic Markdown operational runbooks (including distractors & indirect injection)
├── scenarios/                # Deterministic scenario fixtures & record/replay traces
├── scripts/                  # E2E demo CLI, Pub/Sub init, DLQ safe replay CLI, load & chaos benchmark
└── tests/                    # Unit & live-emulator integration test suites (32 tests)
```

---

## Architecture Decision Records (ADRs)

- [ADR 001: Event-Driven Pub/Sub & Transactional Outbox](./docs/adr/001-event-driven-pubsub-and-outbox.md)
- [ADR 002: Google ADK & LangGraph Orchestration Boundary](./docs/adr/002-adk-and-langgraph-boundary.md)
- [ADR 003: Polyglot Persistence (Postgres, Redis, Firestore)](./docs/adr/003-polyglot-persistence.md)
- [ADR 004: Multi-Cloud LLM Gateway & Failover](./docs/adr/004-llm-gateway-and-failover.md)
- [ADR 005: Closed Action Catalog, HITL & Deterministic Executor](./docs/adr/005-action-catalog-hitl-and-executor.md)
- [ADR 006: Auth, Cost Guardrails & Zero-Cost Local Parity](./docs/adr/006-auth-and-cost-guardrails.md)

---

## License

MIT — see [LICENSE](./LICENSE).
