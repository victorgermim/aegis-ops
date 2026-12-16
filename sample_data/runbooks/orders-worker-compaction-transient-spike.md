---
service: orders-worker
severity: SEV4
tags: compaction, transient, noise
---

# orders-worker: Scheduled Index Compaction Transient Latency

## Symptoms
Service `orders-worker` exhibits: Brief 2-minute p99 latency spike during nightly maintenance window with error rate < 0.1% and automatic recovery.

## Root Cause
Typical root cause for `orders-worker` (compaction-transient-spike): Expected background I/O compaction workload; self-healing without intervention.

## Remediation
Recommended procedure for `orders-worker`: Confirm metrics returned to baseline and return an empty remediation plan (`PLAN_READY`, no action required).
