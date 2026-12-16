---
service: notifications-worker
severity: SEV2
tags: latency, autoscaling, cpu
---

# notifications-worker: Sustained p99 Latency Degradation & CPU Throttling

## Symptoms
Service `notifications-worker` exhibits: Service p99 latency climbs above 1500ms during traffic surge while CPU utilization stays above 85% across active replicas.

## Root Cause
Typical root cause for `notifications-worker` (latency-p99-cpu-throttling): Replica count is under-provisioned for flash-sale or seasonal traffic burst.

## Remediation
Recommended procedure for `notifications-worker`: Inspect CPU and request concurrency metrics and propose `scale_service_replicas` within safe bounded replica limits.
