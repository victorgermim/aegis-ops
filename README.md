# AegisOps — Production-Grade Autonomous Incident & Ops Multi-Agent Platform

[![Status](https://img.shields.io/badge/status-in%20development-blue)]()
[![Python](https://img.shields.io/badge/python-3.12+-3776AB?logo=python&logoColor=white)]()
[![FastAPI](https://img.shields.io/badge/FastAPI-async-009688?logo=fastapi&logoColor=white)]()
[![GCP](https://img.shields.io/badge/GCP-Cloud%20Run%20%7C%20Pub%2FSub%20%7C%20GCS-4285F4?logo=googlecloud&logoColor=white)]()
[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](./LICENSE)

**AegisOps** is an event-driven, production-oriented AI Agent platform designed to autonomously triage, investigate, and propose safe remediations for operational incidents and alerts.

Rather than a synchronous chat prototype, AegisOps demonstrates **real-world AI Agent Software Engineering**: decoupled microservices, structured Pydantic contracts, Google ADK + LangGraph agent orchestration, hybrid RAG with citations, short-term & episodic memory, multi-cloud LLM failover (GCP Vertex AI / Gemini + Azure OpenAI), automated evaluation & regression gates in CI/CD, and full OpenTelemetry observability.

---

## High-Level Architecture

```mermaid
flowchart LR
    Client["Alert / Webhook / User"] --> API["Gateway API (FastAPI + Asyncio)\nCloud Run"]
    API --> PG["PostgreSQL + pgvector\n(Incidents, Audit, Hybrid RAG)"]
    API --> PubSub["GCP Pub/Sub\n(incidents-created)"]

    PubSub --> Worker["Agent Worker (Google ADK + LangGraph)\nCloud Run"]
    PubSub -.->|"Retries Exhausted"| DLQ["Dead-Letter Queue (DLQ)"]

    Worker --> Redis["Redis\n(Session State & Cache)"]
    Worker --> Firestore["Firestore\n(Episodic Memory & Traces)"]
    Worker --> GCS["Google Cloud Storage\n(Runbooks & Eval Datasets)"]
    Worker --> Tools["Enterprise Tool Adapters\n(Ticketing, VCS, Metrics APIs)"]

    Worker --> PrimaryLLM["Primary: Google Gemini / Vertex AI"]
    Worker -.->|"Circuit Breaker Failover"| FallbackLLM["Fallback: Azure OpenAI"]

    API --> OTel["OpenTelemetry\n(Traces, Metrics, Cost)"]
    Worker --> OTel
```

---

## Key Engineering Capabilities

| Area | Implementation |
|---|---|
| **Backend & Async** | Python 3.12, FastAPI, `asyncio`, Pydantic v2, Hexagonal Architecture (Ports & Adapters), idempotent APIs |
| **Agent Orchestration** | **Google Agent Development Kit (ADK)** multi-agent workflow (`Triage` -> `Investigation` -> `Remediation`) + **LangGraph** Agentic RAG subgraph |
| **Context & Memory** | Short-term session memory (Redis) + long-term episodic incident memory (Firestore) |
| **Advanced RAG** | Document ingestion from GCS, hybrid search (BM25 + `pgvector`), metadata filtering, reranking, grounded citations |
| **Cloud & Containers** | Docker multi-stage builds (non-root), GCP Cloud Run, Pub/Sub (+ DLQ), GCS, Terraform IaC |
| **Multi-Cloud Resilience** | Automatic LLM failover & circuit breaker from Google Gemini to **Azure OpenAI** |
| **Quality & Evals** | Golden datasets, trajectory & schema assertions (`pytest`), LLM-as-a-Judge & regression CI gate (GitHub Actions) |
| **Observability** | OpenTelemetry distributed tracing, structured JSON logs, latency/token/cost tracking |

---

## Roadmap

- [ ] **Phase 0**: Repository baseline, Architecture Decision Records (ADRs), CI lint/security guardrails
- [ ] **Phase 1**: Local Event-Driven Core (`api-service`, `agent-worker`, Google ADK multi-agent pipeline, Postgres, Redis, Pub/Sub emulator, Docker multi-stage)
- [ ] **Phase 2**: Advanced Agentic RAG (LangGraph subgraph, GCS ingestion, hybrid search + reranking) & Episodic Memory (Firestore)
- [ ] **Phase 3**: Resilience, Multi-Cloud Failover (Azure OpenAI), Human-in-the-Loop approvals, OpenTelemetry, Eval & Regression CI Pipeline
- [ ] **Phase 4**: GCP Deployment via Terraform (Cloud Run, Pub/Sub, GCS), Load/Chaos testing & Demo Showcase

---

## License

MIT — see [LICENSE](./LICENSE).
