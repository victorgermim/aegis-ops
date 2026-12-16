---
service: notifications-worker
severity: SEV4
tags: compaction, transient, noise
---

# notifications-worker: Scheduled Index Compaction Transient Latency

## Symptoms
Service `notifications-worker` exhibits: Brief 2-minute p99 latency spike during nightly maintenance window with error rate < 0.1% and automatic recovery.

## Root Cause
Typical root cause for `notifications-worker` (compaction-transient-spike): Expected background I/O compaction workload; self-healing without intervention.

## Remediation
Recommended procedure for `notifications-worker`: Confirm metrics returned to baseline and return an empty remediation plan (`PLAN_READY`, no action required).
