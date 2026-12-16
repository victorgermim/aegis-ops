# ADR 004: Multi-Cloud LLM Gateway & Failover Strategy

- **Status:** Accepted
- **Date:** 2026-12-15

## Context

Production AI agent platforms cannot rely on a single LLM provider without risking full incident-response outages during regional rate limits (`429`), transient `5xx` errors, or provider incidents. Additionally, both Google ADK agents and LangGraph RAG nodes must share the same failover, budget enforcement, record/replay testing, and OpenTelemetry instrumentation.

## Decision

1. **Custom `AegisLlmGateway` (ADK `BaseLlm` + direct async interface for LangGraph):**
   - Rather than coupling directly to provider-specific wrappers per framework, we implement a thin `AegisLlmGateway` in `services/agent_worker/app/llm/` that:
     - Implements ADK's `BaseLlm` for `TriageAgent`, `InvestigationAgent`, and `RemediationAgent`.
     - Exposes a clean async `generate(...)` method for LangGraph RAG nodes (`grade_relevance`, `rewrite_query`, `synthesize_with_citations`).
   - **Primary provider:** Google Gemini via `google-genai` (`GOOGLE_GENAI_USE_VERTEXAI=TRUE` on Cloud Run with Service Account ADC; `FALSE` + AI Studio API key locally). Default model configured via `GEMINI_MODEL` (never hardcoded).
   - **Fallback provider:** Azure OpenAI via the **v1 data-plane API** (`/openai/v1/`, no monthly `api-version` parameter), configured via `AZURE_OPENAI_BASE_URL`, `AZURE_OPENAI_API_KEY` (from Secret Manager), and `AZURE_OPENAI_DEPLOYMENT`.
2. **Resilience & Shared Circuit Breaker (Redis):**
   - Retries with exponential backoff + jitter on transient `429`/`5xx`/timeout errors within the per-incident time budget.
   - Circuit breaker state is stored in **Redis** (local Docker / Upstash free tier on GCP), so open-circuit state is shared across Cloud Run instances and persists across scale-to-zero events. If Redis is unreachable, the breaker degrades gracefully to in-memory per-instance state.
   - Automatic failover from Gemini to Azure OpenAI when primary retries exhaust or the primary circuit is open.
3. **Embeddings Do NOT Fail Over Across Providers:**
   - Vector spaces are model-specific (`gemini-embedding-001`). Switching embedding providers on failure would produce invalid cosine distances against indexed chunks.
   - Instead, if query embedding fails, the RAG retriever **degrades gracefully to lexical-only PostgreSQL Full-Text Search** and flags the degraded retrieval mode in metadata and telemetry.
4. **Per-Incident Budgets & Record/Replay:**
   - The gateway enforces `INCIDENT_MAX_LLM_CALLS`, `INCIDENT_MAX_TOKENS`, and `INCIDENT_MAX_DURATION_SECONDS`.
   - A deterministic **record/replay** transport plugs into the gateway so CI unit tests and baseline evals run with zero LLM spend.

## Consequences

- **Positive:** Single enforcement point for failover, budgets, telemetry, and deterministic CI testing across ADK and LangGraph; survives Cloud Run scale-to-zero via Redis.
- **Negative:** Small maintenance surface for translating ADK `LlmRequest`/`LlmResponse` to Azure OpenAI v1 payloads (kept minimal and covered by cross-provider evals in Phase 4).
