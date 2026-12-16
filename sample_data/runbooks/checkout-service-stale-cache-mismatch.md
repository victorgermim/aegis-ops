---
service: checkout-service
severity: SEV3
tags: redis, cache, staleness
---

# checkout-service: Stale Cache Namespace Serving Outdated Data

## Symptoms
Service `checkout-service` exhibits: Customers observe outdated pricing, inventory counts, or feature flags with `cache_stale_ratio_pct` above 25%.

## Root Cause
Typical root cause for `checkout-service` (stale-cache-mismatch): Asynchronous cache invalidation event was dropped after bulk catalog or configuration publish.

## Remediation
Recommended procedure for `checkout-service`: Confirm stale ratio in service metrics and propose `clear_stale_cache` targeting only the affected cache namespace.
