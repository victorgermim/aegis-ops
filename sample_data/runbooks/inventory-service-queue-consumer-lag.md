---
service: inventory-service
severity: SEV3
tags: pubsub, backlog, dlq
---

# inventory-service: Pub/Sub Subscription Backlog & DLQ Growth

## Symptoms
Service `inventory-service` exhibits: Unacknowledged message backlog grows continuously and dead-letter topic receives repeated poison-pill payloads.

## Root Cause
Typical root cause for `inventory-service` (queue-consumer-lag): Schema mismatch from upstream producer or slow downstream webhook causing ack deadline expiration.

## Remediation
Recommended procedure for `inventory-service`: Inspect DLQ payload error reasons, collect diagnostics, and avoid blind replay until schema fix is verified.
