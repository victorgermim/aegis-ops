---
service: notifications-worker
severity: SEV3
tags: tls, certificates, security
---

# notifications-worker: Internal mTLS Certificate Near Expiration

## Symptoms
Service `notifications-worker` exhibits: Certificate monitor reports internal service mesh leaf certificate expiring within 72 hours.

## Root Cause
Typical root cause for `notifications-worker` (tls-cert-expiry-warning): Automated cert-manager renewal blocked by transient ACME DNS propagation delay.

## Remediation
Recommended procedure for `notifications-worker`: Run `collect_diagnostics` to capture cert-manager controller logs and notify platform security team.
