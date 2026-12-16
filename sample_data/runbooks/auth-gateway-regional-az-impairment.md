---
service: auth-gateway
severity: SEV1
tags: region, failover, availability
---

# auth-gateway: Single-Region Availability Zone Impairment

## Symptoms
Service `auth-gateway` exhibits: Cross-AZ health probes fail simultaneously across all pods in one region with elevated packet drops and 504 timeouts.

## Root Cause
Typical root cause for `auth-gateway` (regional-az-impairment): Underlying cloud region zonal network partition impacting ingress load balancers.

## Remediation
Recommended procedure for `auth-gateway`: Verify regional blast radius across services and escalate for `drain_traffic_region` (CRITICAL risk, mandatory human approval).
