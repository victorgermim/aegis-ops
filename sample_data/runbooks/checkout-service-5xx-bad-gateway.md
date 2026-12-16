---
service: checkout-service
severity: SEV1
tags: http-502, deployment, gateway
---

# checkout-service: HTTP 502/503 Bad Gateway Error Spike

## Symptoms
Service `checkout-service` exhibits: Elevated 502/503 responses exceeding 10% error budget immediately after a canary or production rollout.

## Root Cause
Typical root cause for `checkout-service` (5xx-bad-gateway): Regression in upstream HTTP client timeout or TLS handshake pool introduced by the latest deployment revision.

## Remediation
Recommended procedure for `checkout-service`: Inspect recent deployments via `get_recent_deployments`, correlate error burst timestamp with rollout, and propose `rollback_deployment` to the previous known-good revision.
