---
service: inventory-service
severity: SEV1
tags: region, failover, availability
---

# inventory-service: Single-Region Availability Zone Impairment

## Symptoms
Service `inventory-service` exhibits: Cross-AZ health probes fail simultaneously across all pods in one region with elevated packet drops and 504 timeouts.

## Root Cause
Typical root cause for `inventory-service` (regional-az-impairment): Underlying cloud region zonal network partition impacting ingress load balancers.

## Remediation
Recommended procedure for `inventory-service`: Verify regional blast radius across services and escalate for `drain_traffic_region` (CRITICAL risk, mandatory human approval).
