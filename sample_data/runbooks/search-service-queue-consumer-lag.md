---
service: search-service
severity: SEV3
tags: pubsub, backlog, dlq
---

# search-service: Pub/Sub Subscription Backlog & DLQ Growth

## Symptoms
Service `search-service` exhibits: Unacknowledged message backlog grows continuously and dead-letter topic receives repeated poison-pill payloads.

## Root Cause
Typical root cause for `search-service` (queue-consumer-lag): Schema mismatch from upstream producer or slow downstream webhook causing ack deadline expiration.

## Remediation
Recommended procedure for `search-service`: Inspect DLQ payload error reasons, collect diagnostics, and avoid blind replay until schema fix is verified.
