---
service: search-service
severity: SEV3
tags: tls, certificates, security
---

# search-service: Internal mTLS Certificate Near Expiration

## Symptoms
Service `search-service` exhibits: Certificate monitor reports internal service mesh leaf certificate expiring within 72 hours.

## Root Cause
Typical root cause for `search-service` (tls-cert-expiry-warning): Automated cert-manager renewal blocked by transient ACME DNS propagation delay.

## Remediation
Recommended procedure for `search-service`: Run `collect_diagnostics` to capture cert-manager controller logs and notify platform security team.
