"""Safe Dead-Letter Queue (DLQ) inspection and replay CLI for AegisOps."""

from __future__ import annotations

import argparse
import asyncio
import base64
import json
from typing import Any

import httpx

from aegis_core.config import get_settings


async def pull_dlq_messages(
    *,
    emulator_host: str,
    project_id: str,
    subscription: str = "incidents-dlq-sub",
    max_messages: int = 10,
) -> list[dict[str, Any]]:
    url = f"http://{emulator_host}/v1/projects/{project_id}/subscriptions/{subscription}:pull"
    async with httpx.AsyncClient(timeout=10.0) as client:
        resp = await client.post(url, json={"maxMessages": max_messages, "returnImmediately": True})
        resp.raise_for_status()
        msgs: list[dict[str, Any]] = resp.json().get("receivedMessages", [])
        return msgs


async def replay_dlq(
    *,
    emulator_host: str,
    project_id: str,
    source_sub: str = "incidents-dlq-sub",
    target_topic: str = "incidents-created",
    execute: bool = False,
    max_messages: int = 10,
) -> dict[str, int]:
    messages = await pull_dlq_messages(
        emulator_host=emulator_host,
        project_id=project_id,
        subscription=source_sub,
        max_messages=max_messages,
    )
    if not messages:
        return {"inspected": 0, "replayed": 0}

    replayed = 0
    ack_ids: list[str] = []
    async with httpx.AsyncClient(timeout=10.0) as client:
        for item in messages:
            msg = item["message"]
            raw = base64.b64decode(msg["data"]).decode("utf-8")
            payload = json.loads(raw)
            print(
                f"[DLQ] messageId={msg.get('messageId')} incident_id={payload.get('incident_id')} "
                f"event_type={payload.get('event_type')}"
            )
            if execute:
                pub_url = (
                    f"http://{emulator_host}/v1/projects/{project_id}/topics/{target_topic}:publish"
                )
                pub_resp = await client.post(
                    pub_url,
                    json={
                        "messages": [
                            {
                                "data": msg["data"],
                                "attributes": {
                                    **msg.get("attributes", {}),
                                    "replayed_from_dlq": "true",
                                },
                            }
                        ]
                    },
                )
                pub_resp.raise_for_status()
                ack_ids.append(item["ackId"])
                replayed += 1

        if execute and ack_ids:
            ack_url = (
                f"http://{emulator_host}/v1/projects/{project_id}"
                f"/subscriptions/{source_sub}:acknowledge"
            )
            ack_resp = await client.post(ack_url, json={"ackIds": ack_ids})
            ack_resp.raise_for_status()
        elif not execute:
            # Release inspected messages immediately in dry-run mode
            release_ids = [item["ackId"] for item in messages]
            nack_url = (
                f"http://{emulator_host}/v1/projects/{project_id}"
                f"/subscriptions/{source_sub}:modifyAckDeadline"
            )
            nack_resp = await client.post(
                nack_url, json={"ackIds": release_ids, "ackDeadlineSeconds": 0}
            )
            nack_resp.raise_for_status()

    return {"inspected": len(messages), "replayed": replayed}


def main() -> int:
    parser = argparse.ArgumentParser(description="Inspect and safely replay AegisOps DLQ messages.")
    parser.add_argument(
        "--execute",
        action="store_true",
        help="Republish pulled DLQ messages to incidents-created and acknowledge them (default is dry-run).",
    )
    parser.add_argument("--max-messages", type=int, default=10)
    args = parser.parse_args()

    settings = get_settings()
    if not settings.pubsub_emulator_host:
        print("PUBSUB_EMULATOR_HOST is not set; configure emulator or GCP Pub/Sub client.")
        return 1

    summary = asyncio.run(
        replay_dlq(
            emulator_host=settings.pubsub_emulator_host,
            project_id=settings.gcp_project_id,
            execute=args.execute,
            max_messages=args.max_messages,
        )
    )
    mode = "EXECUTE" if args.execute else "DRY-RUN"
    print(f"[{mode}] Inspected={summary['inspected']} Replayed={summary['replayed']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
