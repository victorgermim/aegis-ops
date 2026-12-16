---
service: payments-api
severity: SEV1
tags: stripe, webhook, timeout
---

# Payments API Stripe Webhook Timeout Regression

## Symptoms
502/503 errors on `/v1/charges` with upstream `StripeTimeoutError` after SDK upgrade in v2.14.0.

## Root Cause
v2.14.0 lowered socket read timeout from 15s to 2s.

## Remediation
Roll back `payments-api` to `v2.13.9` using `rollback_deployment` (requires HITL approval).
