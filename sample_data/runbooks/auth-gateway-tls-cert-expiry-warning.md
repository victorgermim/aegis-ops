---
service: auth-gateway
severity: SEV3
tags: tls, certificates, security
---

# auth-gateway: Internal mTLS Certificate Near Expiration

## Symptoms
Service `auth-gateway` exhibits: Certificate monitor reports internal service mesh leaf certificate expiring within 72 hours.

## Root Cause
Typical root cause for `auth-gateway` (tls-cert-expiry-warning): Automated cert-manager renewal blocked by transient ACME DNS propagation delay.

## Remediation
Recommended procedure for `auth-gateway`: Run `collect_diagnostics` to capture cert-manager controller logs and notify platform security team.
