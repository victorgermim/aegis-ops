"""Pub/Sub EventBus adapter supporting both local emulator (HTTP) and GCP Pub/Sub."""

from __future__ import annotations

import asyncio
import base64
from typing import Any

import httpx

from aegis_core.contracts import IncidentEvent


class PubSubEventBus:
    """Publishes IncidentEvent messages with W3C traceparent attribute propagation."""

    def __init__(self, project_id: str, emulator_host: str | None = None) -> None:
        self._project_id = project_id
        self._emulator_host = emulator_host or None
        self._gcp_publisher: Any | None = None

    async def publish(self, topic: str, event: IncidentEvent) -> str:
        payload_bytes = event.model_dump_json().encode("utf-8")
        attributes: dict[str, str] = {
            "event_type": event.event_type,
            "incident_id": str(event.incident_id),
        }
        if event.traceparent:
            attributes["traceparent"] = event.traceparent

        if self._emulator_host:
            return await self._publish_emulator(topic, payload_bytes, attributes)
        return await self._publish_gcp(topic, payload_bytes, attributes)

    async def _publish_emulator(
        self,
        topic: str,
        payload_bytes: bytes,
        attributes: dict[str, str],
    ) -> str:
        url = f"http://{self._emulator_host}/v1/projects/{self._project_id}/topics/{topic}:publish"
        body = {
            "messages": [
                {
                    "data": base64.b64encode(payload_bytes).decode("ascii"),
                    "attributes": attributes,
                }
            ]
        }
        async with httpx.AsyncClient(timeout=10.0) as client:
            resp = await client.post(url, json=body)
            resp.raise_for_status()
            data = resp.json()
            message_ids: list[str] = data.get("messageIds", [])
            return message_ids[0] if message_ids else str(topic)

    def _get_gcp_publisher(self) -> Any:
        if self._gcp_publisher is None:
            from google.cloud import pubsub_v1  # type: ignore[attr-defined]

            self._gcp_publisher = pubsub_v1.PublisherClient()
        return self._gcp_publisher

    async def _publish_gcp(
        self,
        topic: str,
        payload_bytes: bytes,
        attributes: dict[str, str],
    ) -> str:
        client = self._get_gcp_publisher()

        def _sync_publish() -> str:
            topic_path = client.topic_path(self._project_id, topic)
            future = client.publish(topic_path, payload_bytes, **attributes)
            return str(future.result(timeout=10.0))

        return await asyncio.to_thread(_sync_publish)
