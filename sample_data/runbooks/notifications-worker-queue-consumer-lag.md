---
service: notifications-worker
severity: SEV3
tags: pubsub, backlog, dlq
---

# notifications-worker: Pub/Sub Subscription Backlog & DLQ Growth

## Symptoms
Service `notifications-worker` exhibits: Unacknowledged message backlog grows continuously and dead-letter topic receives repeated poison-pill payloads.

## Root Cause
Typical root cause for `notifications-worker` (queue-consumer-lag): Schema mismatch from upstream producer or slow downstream webhook causing ack deadline expiration.

## Remediation
Recommended procedure for `notifications-worker`: Inspect DLQ payload error reasons, collect diagnostics, and avoid blind replay until schema fix is verified.
