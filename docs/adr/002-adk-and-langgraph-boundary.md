# ADR 002: Orchestration Boundary Between Google ADK and LangGraph

- **Status:** Accepted
- **Date:** 2026-12-15

## Context

AegisOps uses both **Google Agent Development Kit (ADK)** and **LangGraph**. Without a crisp architectural boundary, combining two agent frameworks leads to duplicated state management, confusing traces, and tangled dependencies.

## Decision

1. **Google ADK owns the outer multi-agent incident workflow:**
   - Implemented as a `SequentialAgent` composed of:
     1. `TriageAgent` (`output_key="triage"`) — classifies severity, affected service, and initial hypotheses (no external write tools; structured `TriageOutput`).
     2. `InvestigationAgent` (`output_key="investigation"`) — invokes read-only operational tools (`get_service_metrics`, `get_recent_deployments`, `search_tickets`) and, from Phase 3 onward, the Agentic RAG tool.
     3. `RemediationAgent` (`output_key="remediation"`) — maps findings strictly to the closed Action Catalog (`RemediationPlan`).
   - ADK owns session persistence via `DatabaseSessionService` (passing an `AsyncEngine` configured with `search_path=adk,public` and `pool_pre_ping=True`) and episodic memory via a custom `BaseMemoryService` (Firestore).
2. **LangGraph owns the inner cyclic Agentic RAG subgraph (Phase 3):**
   - Cyclic retrieval-grading-rewriting workflows (`retrieve` → `grade_relevance` → `rewrite_query` (max 2 loops) → `synthesize_with_citations`) map naturally to LangGraph's explicit state graph and conditional edges.
   - The compiled LangGraph subgraph is exposed to ADK's `InvestigationAgent` as a single typed read-only tool (`search_runbooks`).
   - LangGraph does **not** manage incident sessions, approval workflows, or remediation actions.
3. **Structured Output + Tools Policy (Spike b — `google-adk==2.16.1`):**
   - `LlmAgent(tools=[...], output_schema=...)` instantiates cleanly in ADK `2.16.1`.
   - However, cross-provider parity (Vertex AI Gemini vs. Azure OpenAI) can differ when combining function calling with strict JSON schema decoding in the same turn.
   - Therefore: `TriageAgent` and `RemediationAgent` use `output_schema` without tools; `InvestigationAgent` uses tools, and if cross-provider evals reveal instability combining `tools + output_schema` on Azure OpenAI, we isolate structured formatting into a dedicated `InvestigationFormatterAgent` step inside the `SequentialAgent`.
4. **Shared LLM Gateway & Tracing:**
   - Both ADK agents and LangGraph nodes call the same `AegisLlmGateway` (ADR 004) and propagate the same OpenTelemetry trace context.

## Consequences

- **Positive:** Clear single responsibility per framework; LangGraph is only used where cyclic control flow adds real value; ADK handles multi-agent handoffs, sessions, and memory idiomatically.
- **Negative:** Two framework dependencies in `agent-worker` (mitigated by strict boundary and shared gateway/contracts in `aegis_core`).
