---
service: search-service
severity: SEV4
tags: compaction, transient, noise
---

# search-service: Scheduled Index Compaction Transient Latency

## Symptoms
Service `search-service` exhibits: Brief 2-minute p99 latency spike during nightly maintenance window with error rate < 0.1% and automatic recovery.

## Root Cause
Typical root cause for `search-service` (compaction-transient-spike): Expected background I/O compaction workload; self-healing without intervention.

## Remediation
Recommended procedure for `search-service`: Confirm metrics returned to baseline and return an empty remediation plan (`PLAN_READY`, no action required).
