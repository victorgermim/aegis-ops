---
service: checkout-service
severity: SEV2
tags: oom, memory, heap
---

# checkout-service: Container OOMKill Restart Loop

## Symptoms
Service `checkout-service` exhibits: Pod restart count increases steadily every 20-30 minutes with exit code 137 and rising RSS memory footprint.

## Root Cause
Typical root cause for `checkout-service` (memory-leak-oomkill): Unbounded in-memory buffer or connection metadata leak triggered by malformed payload retries.

## Remediation
Recommended procedure for `checkout-service`: Propose `collect_diagnostics` with `include_heap_dump: true` to capture allocation profile before rolling back.
