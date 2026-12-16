---
service: payments-api
severity: SEV3
tags: pubsub, backlog, dlq
---

# payments-api: Pub/Sub Subscription Backlog & DLQ Growth

## Symptoms
Service `payments-api` exhibits: Unacknowledged message backlog grows continuously and dead-letter topic receives repeated poison-pill payloads.

## Root Cause
Typical root cause for `payments-api` (queue-consumer-lag): Schema mismatch from upstream producer or slow downstream webhook causing ack deadline expiration.

## Remediation
Recommended procedure for `payments-api`: Inspect DLQ payload error reasons, collect diagnostics, and avoid blind replay until schema fix is verified.
