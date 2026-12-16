---
service: checkout-service
severity: SEV2
tags: postgres, connection-pool, saturation
---

# checkout-service: PostgreSQL Connection Pool Saturation

## Symptoms
Service `checkout-service` exhibits: Database connection pool utilization hits 100% with checkout queue wait times above 3 seconds and p99 latency > 4000ms.

## Root Cause
Typical root cause for `checkout-service` (db-pool-exhaustion): Idle-in-transaction sessions leaked after transient network blips or slow unindexed queries holding pool slots.

## Remediation
Recommended procedure for `checkout-service`: Verify `db_pool_utilization_pct` via `get_service_metrics`, check recent tickets for lock contention, and propose `restart_connection_pool` with graceful drain.
