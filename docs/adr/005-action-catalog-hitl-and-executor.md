# ADR 005: Closed Action Catalog, Human-in-the-Loop (HITL) & Deterministic Executor

- **Status:** Accepted
- **Date:** 2026-12-15

## Context

Autonomous incident-response agents consume untrusted external data (webhook alerts, support tickets, runbooks). Relying solely on prompt delimiters to stop prompt injection is fragile: a malicious payload embedded in an alert or ticket could instruct the LLM to run arbitrary commands, target sensitive services, or downgrade the severity/risk of a destructive remediation.

## Decision

Enforce **capability-based security** outside the LLM:

1. **Read-Only Agent Tools:** `TriageAgent`, `InvestigationAgent`, and `RemediationAgent` have zero write/mutating tools.
2. **Closed Action Catalog (`aegis_core.catalog`):**
   - Permitted remediations are enumerated in `ActionType` (`collect_diagnostics`, `clear_stale_cache`, `restart_connection_pool`, `scale_service_replicas`, `rollback_deployment`, `drain_traffic_region`).
   - Each action has a **fixed `RiskLevel` in code** (`LOW`, `MEDIUM`, `HIGH`, `CRITICAL`) and a strict Pydantic parameter schema (`extra="forbid"`).
   - Target services are validated against an immutable `ALLOWED_SERVICES` allowlist.
   - `RemediationAction` forbids extra fields, so an LLM attempting to pass `risk_level: "LOW"` fails Pydantic validation immediately.
3. **Human-in-the-Loop (HITL) Policy:**
   - Plans with `max_risk_level >= MEDIUM` transition to `AWAITING_APPROVAL` and require an authenticated approver (`POST /v1/incidents/{id}/approve`) before execution.
   - Plans with only `LOW`-risk actions auto-approve and publish `incident-approved` via the transactional outbox.
   - Plans with zero actions terminate at `PLAN_READY`.
4. **Deterministic Executor Outside the LLM:**
   - `DeterministicActionExecutor` consumes `incident-approved`, re-validates every action against `ACTION_CATALOG` and `ALLOWED_SERVICES`, applies the remediation to the simulated environment, and writes an immutable `audit_logs` entry.

## Consequences

- **Positive:** Prompt injection cannot invoke non-catalog actions, pivot to unlisted services, or bypass human approval for `>= MEDIUM` risk actions.
- **Negative:** Adding a new remediation type requires a code change and schema review (intentional safety trade-off).
