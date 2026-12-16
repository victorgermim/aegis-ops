---
service: orders-worker
severity: SEV3
tags: redis, cache, staleness
---

# orders-worker: Stale Cache Namespace Serving Outdated Data

## Symptoms
Service `orders-worker` exhibits: Customers observe outdated pricing, inventory counts, or feature flags with `cache_stale_ratio_pct` above 25%.

## Root Cause
Typical root cause for `orders-worker` (stale-cache-mismatch): Asynchronous cache invalidation event was dropped after bulk catalog or configuration publish.

## Remediation
Recommended procedure for `orders-worker`: Confirm stale ratio in service metrics and propose `clear_stale_cache` targeting only the affected cache namespace.
