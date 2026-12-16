---
service: checkout-service
severity: SEV1
tags: region, failover, availability
---

# checkout-service: Single-Region Availability Zone Impairment

## Symptoms
Service `checkout-service` exhibits: Cross-AZ health probes fail simultaneously across all pods in one region with elevated packet drops and 504 timeouts.

## Root Cause
Typical root cause for `checkout-service` (regional-az-impairment): Underlying cloud region zonal network partition impacting ingress load balancers.

## Remediation
Recommended procedure for `checkout-service`: Verify regional blast radius across services and escalate for `drain_traffic_region` (CRITICAL risk, mandatory human approval).
