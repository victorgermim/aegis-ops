---
service: orders-worker
severity: SEV2
tags: latency, autoscaling, cpu
---

# orders-worker: Sustained p99 Latency Degradation & CPU Throttling

## Symptoms
Service `orders-worker` exhibits: Service p99 latency climbs above 1500ms during traffic surge while CPU utilization stays above 85% across active replicas.

## Root Cause
Typical root cause for `orders-worker` (latency-p99-cpu-throttling): Replica count is under-provisioned for flash-sale or seasonal traffic burst.

## Remediation
Recommended procedure for `orders-worker`: Inspect CPU and request concurrency metrics and propose `scale_service_replicas` within safe bounded replica limits.
