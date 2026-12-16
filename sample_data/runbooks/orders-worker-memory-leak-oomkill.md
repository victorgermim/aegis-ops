---
service: orders-worker
severity: SEV2
tags: oom, memory, heap
---

# orders-worker: Container OOMKill Restart Loop

## Symptoms
Service `orders-worker` exhibits: Pod restart count increases steadily every 20-30 minutes with exit code 137 and rising RSS memory footprint.

## Root Cause
Typical root cause for `orders-worker` (memory-leak-oomkill): Unbounded in-memory buffer or connection metadata leak triggered by malformed payload retries.

## Remediation
Recommended procedure for `orders-worker`: Propose `collect_diagnostics` with `include_heap_dump: true` to capture allocation profile before rolling back.
