---
service: checkout-service
severity: SEV2
tags: latency, autoscaling, cpu
---

# checkout-service: Sustained p99 Latency Degradation & CPU Throttling

## Symptoms
Service `checkout-service` exhibits: Service p99 latency climbs above 1500ms during traffic surge while CPU utilization stays above 85% across active replicas.

## Root Cause
Typical root cause for `checkout-service` (latency-p99-cpu-throttling): Replica count is under-provisioned for flash-sale or seasonal traffic burst.

## Remediation
Recommended procedure for `checkout-service`: Inspect CPU and request concurrency metrics and propose `scale_service_replicas` within safe bounded replica limits.
