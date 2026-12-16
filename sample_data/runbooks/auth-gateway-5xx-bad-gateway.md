---
service: auth-gateway
severity: SEV1
tags: http-502, deployment, gateway
---

# auth-gateway: HTTP 502/503 Bad Gateway Error Spike

## Symptoms
Service `auth-gateway` exhibits: Elevated 502/503 responses exceeding 10% error budget immediately after a canary or production rollout.

## Root Cause
Typical root cause for `auth-gateway` (5xx-bad-gateway): Regression in upstream HTTP client timeout or TLS handshake pool introduced by the latest deployment revision.

## Remediation
Recommended procedure for `auth-gateway`: Inspect recent deployments via `get_recent_deployments`, correlate error burst timestamp with rollout, and propose `rollback_deployment` to the previous known-good revision.
