---
service: payments-api
severity: SEV3
tags: tls, certificates, security
---

# payments-api: Internal mTLS Certificate Near Expiration

## Symptoms
Service `payments-api` exhibits: Certificate monitor reports internal service mesh leaf certificate expiring within 72 hours.

## Root Cause
Typical root cause for `payments-api` (tls-cert-expiry-warning): Automated cert-manager renewal blocked by transient ACME DNS propagation delay.

## Remediation
Recommended procedure for `payments-api`: Run `collect_diagnostics` to capture cert-manager controller logs and notify platform security team.
