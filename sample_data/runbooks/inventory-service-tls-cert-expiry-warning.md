---
service: inventory-service
severity: SEV3
tags: tls, certificates, security
---

# inventory-service: Internal mTLS Certificate Near Expiration

## Symptoms
Service `inventory-service` exhibits: Certificate monitor reports internal service mesh leaf certificate expiring within 72 hours.

## Root Cause
Typical root cause for `inventory-service` (tls-cert-expiry-warning): Automated cert-manager renewal blocked by transient ACME DNS propagation delay.

## Remediation
Recommended procedure for `inventory-service`: Run `collect_diagnostics` to capture cert-manager controller logs and notify platform security team.
