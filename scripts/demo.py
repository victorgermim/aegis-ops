"""End-to-end local demo script for AegisOps Phase 1 vertical slice."""

from __future__ import annotations

import argparse
import json
import time
from pathlib import Path
from uuid import uuid4

import httpx

from aegis_core.config import get_settings


def main() -> int:
    parser = argparse.ArgumentParser(description="Run an AegisOps incident scenario end-to-end.")
    parser.add_argument(
        "--scenario",
        default="01_payments_bad_deploy",
        help="Scenario directory name under scenarios/",
    )
    parser.add_argument("--api-url", default="http://localhost:8000", help="api-service base URL")
    parser.add_argument(
        "--auto-approve",
        action="store_true",
        help="Automatically approve if incident enters AWAITING_APPROVAL",
    )
    args = parser.parse_args()

    settings = get_settings()
    scenario_file = Path("scenarios") / args.scenario / "scenario.json"
    fixture = json.loads(scenario_file.read_text(encoding="utf-8"))
    idem_key = f"demo-{args.scenario}-{uuid4().hex[:8]}"

    with httpx.Client(base_url=args.api_url, timeout=15.0) as client:
        resp = client.post(
            "/v1/incidents",
            json=fixture["alert"],
            headers={
                "X-API-Key": settings.api_ingest_key,
                "Idempotency-Key": idem_key,
            },
        )
        resp.raise_for_status()
        incident = resp.json()
        incident_id = incident["id"]
        print(f"[1] Created incident {incident_id} (status={incident['status']})")

        for _ in range(30):
            poll = client.get(
                f"/v1/incidents/{incident_id}",
                headers={"X-API-Key": settings.api_ingest_key},
            )
            poll.raise_for_status()
            incident = poll.json()
            status = incident["status"]
            if status in {"PLAN_READY", "AWAITING_APPROVAL", "REMEDIATED", "FAILED"}:
                break
            time.sleep(0.5)

        print(f"[2] Post-pipeline status: {incident['status']}")
        if incident["status"] == "AWAITING_APPROVAL" and args.auto_approve:
            approve = client.post(
                f"/v1/incidents/{incident_id}/approve",
                json={"approver": "oncall-sre@aegis.dev", "reason": "Verified root cause in demo"},
                headers={"X-API-Key": settings.api_approver_key},
            )
            approve.raise_for_status()
            print("[3] Approved remediation; waiting for deterministic executor...")
            for _ in range(30):
                poll = client.get(
                    f"/v1/incidents/{incident_id}",
                    headers={"X-API-Key": settings.api_ingest_key},
                )
                poll.raise_for_status()
                incident = poll.json()
                if incident["status"] in {"REMEDIATED", "FAILED"}:
                    break
                time.sleep(0.5)

        print(f"[4] Final status: {incident['status']}")
        print("Phoenix Traces UI: http://localhost:6006")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
