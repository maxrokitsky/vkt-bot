from __future__ import annotations

import datetime
import json
from typing import Any

import sqlalchemy as sa
from pydantic import BaseModel, Field

from vkt_bot.core.models.reminder import (
    Reminder,
    ReminderDeliveryMode,
    ReminderStatus,
)
from vkt_bot.db.repository import AsyncRepository

ACTIVE_STATUSES: tuple[ReminderStatus, ...] = (
    ReminderStatus.PENDING,
    ReminderStatus.PROCESSING,
    ReminderStatus.PAUSED,
)

TERMINAL_STATUSES: tuple[ReminderStatus, ...] = (
    ReminderStatus.SENT,
    ReminderStatus.CANCELLED,
)


class CreateReminderSchema(BaseModel):
    chat_id: str
    parent_chat_id: str | None = None
    source_msg_id: str | None = None
    created_by: str
    mention_user_ids: list[str] = Field(default_factory=list)
    mention_role_ids: list[str] = Field(default_factory=list)
    text: str | None = None
    context_summary: str | None = None
    remind_at: datetime.datetime
    recurrence_cron: str | None = None
    recurrence_label: str | None = None
    recurrence_end_at: datetime.datetime | None = None
    delivery_mode: ReminderDeliveryMode = ReminderDeliveryMode.AGENT
    status: ReminderStatus = ReminderStatus.PENDING


class UpdateReminderSchema(BaseModel):
    text: str | None = None
    context_summary: str | None = None
    remind_at: datetime.datetime | None = None
    mention_user_ids: list[str] | None = None
    mention_role_ids: list[str] | None = None
    recurrence_cron: str | None = None
    recurrence_label: str | None = None
    recurrence_end_at: datetime.datetime | None = None
    delivery_mode: ReminderDeliveryMode | None = None
    status: ReminderStatus | None = None


def visibility_clause(user_id: str) -> sa.ColumnElement[bool]:
    """Условие видимости напоминания для обычного пользователя.

    Пользователь видит напоминания, которые создал сам или в которых
    упомянут напрямую. ``autoescape=True`` экранирует ``_`` и ``%`` в
    ``user_id``, чтобы ``LIKE`` не работал как шаблон.
    """
    return sa.or_(
        Reminder.created_by == user_id,
        sa.cast(Reminder.mention_user_ids, sa.String).contains(
            json.dumps(user_id), autoescape=True
        ),
    )


class ReminderRepository(
    AsyncRepository[Reminder, int, CreateReminderSchema, UpdateReminderSchema]
):
    """Репозиторий напоминаний."""

    async def count_active_by_user(self, user_id: str) -> int:
        stmt = (
            sa.select(sa.func.count())
            .select_from(Reminder)
            .where(
                Reminder.created_by == user_id,
                Reminder.status.in_(ACTIVE_STATUSES),
            )
        )
        return int(await self.session.scalar(stmt) or 0)

    async def count_active_by_chat(self, chat_id: str) -> int:
        stmt = (
            sa.select(sa.func.count())
            .select_from(Reminder)
            .where(
                Reminder.chat_id == chat_id,
                Reminder.status.in_(ACTIVE_STATUSES),
            )
        )
        return int(await self.session.scalar(stmt) or 0)

    async def status_counts(self, *, user_id: str | None = None) -> dict[str, int]:
        """Количество напоминаний по статусам (с опциональным скоупом пользователя)."""
        stmt = sa.select(Reminder.status, sa.func.count()).group_by(Reminder.status)
        if user_id is not None:
            stmt = stmt.where(visibility_clause(user_id))
        rows = (await self.session.execute(stmt)).all()
        counts: dict[str, int] = {status.value: 0 for status in ReminderStatus}
        for status, total in rows:
            key = status.value if isinstance(status, ReminderStatus) else str(status)
            counts[key] = int(total)
        counts["total"] = sum(counts.values())
        return counts

    async def list_active_for_scope(
        self,
        *,
        user_id: str | None = None,
        chat_id: str | None = None,
        limit: int = 20,
    ) -> list[Reminder]:
        """Активные (pending/paused) напоминания для агента."""
        stmt = sa.select(Reminder).where(
            Reminder.status.in_((ReminderStatus.PENDING, ReminderStatus.PAUSED))
        )
        if user_id is not None:
            stmt = stmt.where(visibility_clause(user_id))
        if chat_id is not None:
            stmt = stmt.where(Reminder.chat_id == chat_id)
        stmt = stmt.order_by(Reminder.remind_at.asc()).limit(limit)
        return list((await self.session.scalars(stmt)).all())

    async def count_matching(self, *queries: Any) -> int:
        stmt: Any = sa.select(sa.func.count()).select_from(Reminder)
        for q in queries:
            stmt = q.apply(stmt)
        return int(await self.session.scalar(stmt) or 0)

    async def list_matching(
        self,
        *queries: Any,
        limit: int = 50,
        offset: int = 0,
    ) -> list[Reminder]:
        stmt: Any = sa.select(Reminder)
        for q in queries:
            stmt = q.apply(stmt)
        stmt = stmt.offset(offset).limit(limit)
        return list((await self.session.scalars(stmt)).all())

    async def purge_old(self, days: int) -> int:
        """Удалить завершённые/отменённые напоминания старше ``days`` дней."""
        if days <= 0:
            return 0
        edge = datetime.datetime.now(datetime.UTC) - datetime.timedelta(days=days)
        stmt: Any = sa.delete(Reminder).where(
            Reminder.status.in_(TERMINAL_STATUSES),
            Reminder.updated_at < edge,
        )
        result = await self.session.execute(stmt)
        return result.rowcount or 0
