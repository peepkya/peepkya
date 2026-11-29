from __future__ import annotations

from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from src.models.db import InboundEventRecord


class InboundEventRegistry:
    """Idempotently record provider event IDs without retaining their payload."""

    async def register(
        self,
        session: AsyncSession,
        *,
        channel: str,
        event_id: str,
    ) -> bool:
        if not channel.strip() or not event_id.strip():
            raise ValueError("Channel and provider event ID are required.")
        record = InboundEventRecord(channel=channel, event_id=event_id)
        try:
            async with session.begin_nested():
                session.add(record)
                await session.flush()
        except IntegrityError:
            return False
        return True
