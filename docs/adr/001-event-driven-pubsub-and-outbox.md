# ADR 001: Event-Driven Architecture with GCP Pub/Sub & Transactional Outbox

- **Status:** Accepted
- **Date:** 2026-12-15

## Context

AegisOps ingests operational alerts and webhooks and runs multi-step AI agent investigations that take seconds to minutes. Running agent workflows synchronously inside HTTP request handlers causes client timeouts, poor fault isolation, duplicate executions on webhook retries, and lost work during deploys or crashes.

Additionally, `api-service` runs on **Google Cloud Run** (`min_instances = 0`), where background threads or in-process loops are throttled or terminated as soon as an HTTP request finishes.

## Decision

1. **Asynchronous Decoupling via GCP Pub/Sub:**
   - `api-service` publishes `incidents-created` events to Pub/Sub and returns `202 Accepted` immediately.
   - `agent-worker` receives events via **authenticated Push subscriptions (OIDC)** on Cloud Run.
   - Exhausted retries route automatically to `incidents-dlq` (`maxDeliveryAttempts = 5`) for inspection and safe replay.
2. **End-to-End Idempotency:**
   - `POST /v1/incidents` requires an `Idempotency-Key` enforced by a unique database constraint inside the creation transaction.
   - `agent-worker` acquires an incident via a conditional status transition (`RECEIVED → PROCESSING`) with a time-bounded **lease** (`lease_expires_at`), safely reclaiming work if a worker instance crashes mid-flight.
3. **Transactional Outbox + Cloud Scheduler Sweeper:**
   - Incident creation and outbox insertion happen in the **same PostgreSQL transaction**.
   - Immediately after commit, `api-service` attempts best-effort direct publish and marks the outbox row published.
   - A **Cloud Scheduler** job periodically calls an authenticated internal sweeper endpoint on `api-service` to republish any pending outbox rows, eliminating reliance on background threads in Cloud Run.
4. **Unified Execution Path (`incident-approved`):**
   - Both auto-approved `LOW`-risk plans (from `agent-worker`) and human-approved `>= MEDIUM`-risk plans (from `POST /v1/incidents/{id}/approve`) publish `incident-approved` via outbox.
   - A dedicated deterministic executor endpoint on `agent-worker` consumes `incident-approved`, keeping LLM execution latency isolated from remediation execution and ack deadlines.
5. **Time Budget vs. Ack Deadline:**
   - Per-incident agent execution timeout (`INCIDENT_MAX_DURATION_SECONDS`, default 240s) is strictly lower than the Pub/Sub subscription `ackDeadlineSeconds` (300s) and Cloud Run request timeout (360s) to prevent duplicate redelivery during normal processing.

## Consequences

- **Positive:** At-least-once delivery with effectively-once state transitions; no dual-write data loss; fully compatible with scale-to-zero Cloud Run.
- **Negative:** Slight operational overhead of maintaining the `outbox` table and sweeper endpoint.
- **Emulator Note (Spike a):** Local Pub/Sub emulator behavior for push + dead-letter policies is verified against Docker Compose; real GCP DLQ delivery is explicitly validated in the Phase 2 GCP smoke test.
