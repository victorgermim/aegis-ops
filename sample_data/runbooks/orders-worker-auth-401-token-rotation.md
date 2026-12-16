---
service: orders-worker
severity: SEV2
tags: oauth, jwt, 401
---

# orders-worker: Elevated HTTP 401 Unauthorized Spike

## Symptoms
Service `orders-worker` exhibits: Sudden rise in HTTP 401 errors on token verification endpoints while 5xx error rates remain below 0.5%.

## Root Cause
Typical root cause for `orders-worker` (auth-401-token-rotation): Client credential rotation or JWKS signing key rollover caused a subset of callers to present expired tokens.

## Remediation
Recommended procedure for `orders-worker`: Do NOT trigger destructive rollbacks or traffic drains; propose `collect_diagnostics` to inspect failing client IDs.
