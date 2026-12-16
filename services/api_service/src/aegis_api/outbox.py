"""Transactional outbox publisher and sweeper."""

from __future__ import annotations

from datetime import UTC, datetime

import structlog
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from aegis_core.contracts import IncidentEvent
from aegis_core.db import OutboxEventModel
from aegis_core.ports import EventBus

logger = structlog.get_logger(__name__)


async def publish_outbox_row(
    session: AsyncSession,
    event_bus: EventBus,
    row: OutboxEventModel,
) -> bool:
    """Attempt to publish a single outbox row and update its delivery state."""
    event = IncidentEvent.model_validate(row.payload_json)
    try:
        await event_bus.publish(row.topic, event)
        row.published_at = datetime.now(UTC)
        row.attempts += 1
        row.last_error = None
        await session.commit()
        return True
    except Exception as exc:
        row.attempts += 1
        row.last_error = str(exc)[:500]
        await session.commit()
        logger.warning(
            "outbox_publish_failed",
            outbox_id=str(row.id),
            topic=row.topic,
            attempts=row.attempts,
            error=str(exc),
        )
        return False


async def sweep_pending_outbox(
    session: AsyncSession,
    event_bus: EventBus,
    batch_size: int = 50,
) -> dict[str, int]:
    """Republish unpublished outbox rows (invoked by Cloud Scheduler sweeper)."""
    stmt = (
        select(OutboxEventModel)
        .where(OutboxEventModel.published_at.is_(None))
        .order_by(OutboxEventModel.created_at.asc())
        .limit(batch_size)
    )
    rows = (await session.execute(stmt)).scalars().all()
    published = 0
    failed = 0
    for row in rows:
        if await publish_outbox_row(session, event_bus, row):
            published += 1
        else:
            failed += 1
    return {"swept": len(rows), "published": published, "failed": failed}
