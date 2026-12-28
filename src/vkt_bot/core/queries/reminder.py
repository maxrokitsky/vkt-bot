from __future__ import annotations

import datetime
from typing import Any

import sqlalchemy as sa

from vkt_bot.core.models.reminder import Reminder, ReminderStatus
from vkt_bot.core.repositories.reminder import visibility_clause
from vkt_bot.db.query import Query


class ReminderStatusQuery(Query):
    status: ReminderStatus | None = None

    def apply(self, stmt: Any) -> Any:
        if self.status is None:
            return stmt
        return stmt.where(Reminder.status == self.status)


class ReminderChatQuery(Query):
    chat_id: str | None = None

    def apply(self, stmt: Any) -> Any:
        if not self.chat_id:
            return stmt
        return stmt.where(
            sa.or_(
                Reminder.chat_id == self.chat_id,
                Reminder.parent_chat_id == self.chat_id,
            )
        )


class ReminderCreatorQuery(Query):
    created_by: str | None = None

    def apply(self, stmt: Any) -> Any:
        if not self.created_by:
            return stmt
        return stmt.where(Reminder.created_by == self.created_by)


class ReminderVisibilityQuery(Query):
    user_id: str | None = None

    def apply(self, stmt: Any) -> Any:
        if not self.user_id:
            return stmt
        return stmt.where(visibility_clause(self.user_id))


class ReminderSearchQuery(Query):
    search: str | None = None

    def apply(self, stmt: Any) -> Any:
        cleaned = (self.search or "").strip()
        if not cleaned:
            return stmt
        pattern = f"%{cleaned}%"
        return stmt.where(
            sa.or_(
                Reminder.text.ilike(pattern),
                Reminder.context_summary.ilike(pattern),
                Reminder.recurrence_label.ilike(pattern),
            )
        )


class ReminderDateRangeQuery(Query):
    from_dt: datetime.datetime | None = None
    to_dt: datetime.datetime | None = None

    def apply(self, stmt: Any) -> Any:
        if self.from_dt is not None:
            stmt = stmt.where(Reminder.remind_at >= self.from_dt)
        if self.to_dt is not None:
            stmt = stmt.where(Reminder.remind_at <= self.to_dt)
        return stmt


class ReminderOrderQuery(Query):
    """Сортировка: активные сначала (по ближайшему времени), затем завершённые."""

    active_first: bool = True

    def apply(self, stmt: Any) -> Any:
        if not self.active_first:
            return stmt.order_by(Reminder.remind_at.desc(), Reminder.id.desc())
        is_active = sa.case(
            (
                Reminder.status.in_(
                    (
                        ReminderStatus.PENDING,
                        ReminderStatus.PROCESSING,
                        ReminderStatus.PAUSED,
                    )
                ),
                0,
            ),
            else_=1,
        )
        return stmt.order_by(
            is_active.asc(), Reminder.remind_at.asc(), Reminder.id.desc()
        )
