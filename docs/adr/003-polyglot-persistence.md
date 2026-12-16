# ADR 003: Polyglot Persistence (PostgreSQL + pgvector, Redis, Firestore)

- **Status:** Accepted
- **Date:** 2026-12-15

## Context

AegisOps has distinct data access patterns:
1. **Transactional state & audit trail:** Incidents, idempotency keys, transactional outbox, approval audit logs, and ADK session state require ACID transactions and relational integrity.
2. **Hybrid RAG index:** Runbook chunks require dense vector similarity search combined with lexical search and structured metadata filtering.
3. **Low-latency distributed coordination:** API rate limiting and LLM Gateway circuit-breaker state must be shared across stateless, scale-to-zero Cloud Run instances.
4. **Episodic incident memory:** Long-term structured summaries of past incidents queried semantically before new investigations.

All cloud choices must fit within a **US$ 25/month** budget cap.

## Decision

Adopt a purposeful three-store polyglot architecture with clear ownership boundaries:

| Store | Local (Docker Compose) | Cloud (GCP Deployment) | Owned Data |
|---|---|---|---|
| **PostgreSQL 17 + `pgvector`** | `pgvector/pgvector:pg17` | **Neon** (free tier) | Incidents, idempotency keys, outbox, audit logs, RAG chunks + hybrid index, ADK `DatabaseSessionService` (isolated `adk` schema) |
| **Redis** | `redis:7-alpine` | **Upstash Redis** (free tier, TLS) | Distributed API rate limiting, shared LLM Gateway circuit-breaker state |
| **Firestore (Native)** | GCP Firestore Emulator | **GCP Firestore Native** (free tier) | Long-term episodic incident memory (`BaseMemoryService` implementation) |

### Key Technical Details

1. **Alembic × ADK Schema Isolation:** `DatabaseSessionService` manages its own SQLAlchemy tables. We isolate them in a dedicated `adk` PostgreSQL schema (created via `init_postgres.sql` and excluded from Alembic `autogenerate`) so migrations never collide.
2. **Hybrid Search Lexical Engine (Spike c):** Neither `pgvector/pgvector:pg17` nor Neon free tier ships ParadeDB `pg_search` (BM25) by default. We use native **PostgreSQL Full-Text Search (`tsvector` + `ts_rank_cd`)** combined with **`pgvector`** via Reciprocal Rank Fusion (RRF), and refer to it accurately as Hybrid Search (Vector + PostgreSQL Full-Text Search) rather than BM25.
3. **Firestore Emulator Vector Search Fallback:** In production on GCP, episodic memory uses Firestore Native Vector Search (`find_nearest`). Because local Firestore emulator versions may lack native vector index execution, the Firestore memory adapter falls back to in-memory cosine similarity strictly when `FIRESTORE_EMULATOR_HOST` is set.
4. **Cost Control:** Using Neon (instead of 24/7 Cloud SQL) and Upstash Redis (instead of GCP Memorystore, ~US$ 35+/month) keeps steady-state storage costs at ~US$ 0/month on free tiers.

## Consequences

- **Positive:** Each store serves a workload matched to its strengths; circuit-breaker and rate-limit state survive Cloud Run scale-to-zero and multi-instance scaling; Cloud budget stays well below US$ 25/month.
- **Negative:** Three connection lifecycles and credentials to manage (mitigated via Secret Manager, healthchecks, and Hexagonal ports).
