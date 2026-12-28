"""Диспетчер напоминаний: атомарный захват наступивших и восстановление зависших."""

from __future__ import annotations

import datetime
from typing import TYPE_CHECKING

import sqlalchemy as sa
import structlog

from vkt_bot.core.models.reminder import Reminder, ReminderStatus

if TYPE_CHECKING:
    from sqlalchemy.ext.asyncio import AsyncSession

logger = structlog.get_logger("vkt_bot.reminders.dispatcher")

#: Если воркер умер во время доставки, через 5 минут напоминание освобождается.
STALE_CLAIM_MINUTES = 5
#: Сколько напоминаний забирать за один минутный тик.
DISPATCH_BATCH_LIMIT = 50


async def recover_stale_processing(
    session: AsyncSession,
    *,
    now: datetime.datetime | None = None,
    stale_minutes: int = STALE_CLAIM_MINUTES,
) -> int:
    """Вернуть зависшие ``processing`` обратно в ``pending`` (или в ``failed``)."""
    current = now or datetime.datetime.now(datetime.UTC)
    edge = current - datetime.timedelta(minutes=stale_minutes)
    stmt = (
        sa.select(Reminder)
        .where(
            Reminder.status == ReminderStatus.PROCESSING,
            sa.or_(Reminder.claimed_at.is_(None), Reminder.claimed_at < edge),
        )
        .with_for_update(skip_locked=True)
    )
    rows = list((await session.scalars(stmt)).all())
    for row in rows:
        row.attempts += 1
        row.claimed_at = None
        row.updated_at = current
        if row.attempts < row.max_attempts:
            row.status = ReminderStatus.PENDING
            row.error = "Recovered after worker timeout"
        else:
            row.status = ReminderStatus.FAILED
            row.error = "Exceeded max attempts after worker timeout"
        session.add(row)
    if rows:
        await session.flush()
        logger.warning("reminders.stale_recovered", count=len(rows))
    return len(rows)


async def claim_due_reminders(
    session: AsyncSession,
    *,
    now: datetime.datetime | None = None,
    limit: int = DISPATCH_BATCH_LIMIT,
) -> list[int]:
    """Атомарно забрать наступившие напоминания и перевести их в ``processing``."""
    current = now or datetime.datetime.now(datetime.UTC)
    stmt = (
        sa.select(Reminder)
        .where(
            Reminder.status == ReminderStatus.PENDING,
            Reminder.remind_at <= current,
        )
        .order_by(Reminder.remind_at.asc(), Reminder.id.asc())
        .limit(limit)
        .with_for_update(skip_locked=True)
    )
    rows = list((await session.scalars(stmt)).all())
    claimed_ids: list[int] = []
    for row in rows:
        row.status = ReminderStatus.PROCESSING
        row.claimed_at = current
        row.updated_at = current
        session.add(row)
        claimed_ids.append(row.id)
    if claimed_ids:
        await session.flush()
    return claimed_ids
