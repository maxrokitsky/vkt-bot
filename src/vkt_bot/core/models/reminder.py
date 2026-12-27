from __future__ import annotations

import datetime
import enum
import uuid

import sqlalchemy as sa
from sqlalchemy import orm

from vkt_bot.core.models.event import enum_column
from vkt_bot.db.base import AutoincrementMixin, Model


class ReminderStatus(enum.StrEnum):
    """Статус жизненного цикла напоминания."""

    PENDING = "pending"
    PROCESSING = "processing"
    PAUSED = "paused"
    SENT = "sent"
    FAILED = "failed"
    CANCELLED = "cancelled"


class ReminderDeliveryMode(enum.StrEnum):
    """Способ формирования текста напоминания при доставке."""

    AGENT = "agent"
    DIRECT = "direct"


class Reminder(AutoincrementMixin, Model):
    """Запланированное разовое или повторяющееся напоминание."""

    __tablename__ = "reminders"
    __table_args__ = (
        sa.Index("ix_reminders_status_remind_at", "status", "remind_at"),
        sa.Index("ix_reminders_chat_status", "chat_id", "status"),
        sa.Index("ix_reminders_creator_status", "created_by", "status"),
    )

    #: Целевой чат, личка или ``thread_id``. Без внешнего ключа: обсуждений
    #: в таблице ``chats`` может не быть.
    chat_id: orm.Mapped[str] = orm.mapped_column(sa.String(128), nullable=False)
    #: Родительский чат, если напоминание создано внутри обсуждения.
    parent_chat_id: orm.Mapped[str | None] = orm.mapped_column(
        sa.String(128), nullable=True, default=None
    )
    #: Исходное сообщение с просьбой (для диплинка через ``utils/links.py``).
    source_msg_id: orm.Mapped[str | None] = orm.mapped_column(
        sa.String(128), nullable=True, default=None
    )

    #: Кто создал напоминание.
    created_by: orm.Mapped[str] = orm.mapped_column(sa.String(128), nullable=False)
    #: Явные упоминания пользователей (``user_id``).
    mention_user_ids: orm.Mapped[list[str]] = orm.mapped_column(
        sa.JSON(), nullable=False, default=list
    )
    #: ID ролей (UUID в виде строк), состав которых раскрывается в момент доставки.
    mention_role_ids: orm.Mapped[list[str]] = orm.mapped_column(
        sa.JSON(), nullable=False, default=list
    )

    #: Суть напоминания (опционально — можно создать напоминание без текста).
    text: orm.Mapped[str | None] = orm.mapped_column(
        sa.Text(), nullable=True, default=None
    )
    #: Краткий контекст на момент создания (заполняется агентом).
    context_summary: orm.Mapped[str | None] = orm.mapped_column(
        sa.Text(), nullable=True, default=None
    )

    #: Ближайшее время срабатывания (UTC).
    remind_at: orm.Mapped[datetime.datetime] = orm.mapped_column(
        sa.DateTime(timezone=True), nullable=False
    )
    #: 5-польный cron в единой таймзоне бота (например ``0 10 * * 1-5``).
    recurrence_cron: orm.Mapped[str | None] = orm.mapped_column(
        sa.String(64), nullable=True, default=None
    )
    #: Человекочитаемое описание повтора («По будням в 10:00»).
    recurrence_label: orm.Mapped[str | None] = orm.mapped_column(
        sa.String(128), nullable=True, default=None
    )
    #: Опциональная дата окончания повторов (UTC).
    recurrence_end_at: orm.Mapped[datetime.datetime | None] = orm.mapped_column(
        sa.DateTime(timezone=True), nullable=True, default=None
    )

    delivery_mode: orm.Mapped[ReminderDeliveryMode] = orm.mapped_column(
        enum_column(ReminderDeliveryMode),
        nullable=False,
        default=ReminderDeliveryMode.AGENT,
    )
    status: orm.Mapped[ReminderStatus] = orm.mapped_column(
        enum_column(ReminderStatus),
        nullable=False,
        default=ReminderStatus.PENDING,
    )

    #: Сколько раз напоминание уже успешно сработало.
    run_count: orm.Mapped[int] = orm.mapped_column(
        sa.Integer(), nullable=False, default=0
    )
    #: Счётчик попыток текущей доставки.
    attempts: orm.Mapped[int] = orm.mapped_column(
        sa.SmallInteger(), nullable=False, default=0
    )
    max_attempts: orm.Mapped[int] = orm.mapped_column(
        sa.SmallInteger(), nullable=False, default=3
    )
    #: Метка захвата воркером (для восстановления зависших ``processing``).
    claimed_at: orm.Mapped[datetime.datetime | None] = orm.mapped_column(
        sa.DateTime(timezone=True), nullable=True, default=None
    )

    last_sent_at: orm.Mapped[datetime.datetime | None] = orm.mapped_column(
        sa.DateTime(timezone=True), nullable=True, default=None
    )
    last_sent_msg_id: orm.Mapped[str | None] = orm.mapped_column(
        sa.String(128), nullable=True, default=None
    )
    last_sent_text: orm.Mapped[str | None] = orm.mapped_column(
        sa.Text(), nullable=True, default=None
    )
    last_agent_session_id: orm.Mapped[uuid.UUID | None] = orm.mapped_column(
        sa.Uuid(), nullable=True, default=None
    )
    error: orm.Mapped[str | None] = orm.mapped_column(
        sa.Text(), nullable=True, default=None
    )

    created_at: orm.Mapped[datetime.datetime] = orm.mapped_column(
        sa.DateTime(timezone=True),
        nullable=False,
        default=lambda: datetime.datetime.now(datetime.UTC),
    )
    updated_at: orm.Mapped[datetime.datetime] = orm.mapped_column(
        sa.DateTime(timezone=True),
        nullable=False,
        default=lambda: datetime.datetime.now(datetime.UTC),
        onupdate=lambda: datetime.datetime.now(datetime.UTC),
    )
    cancelled_at: orm.Mapped[datetime.datetime | None] = orm.mapped_column(
        sa.DateTime(timezone=True), nullable=True, default=None
    )
    cancelled_by: orm.Mapped[str | None] = orm.mapped_column(
        sa.String(128), nullable=True, default=None
    )

    def __repr__(self) -> str:
        return f"<Reminder {self.id} chat={self.chat_id} status={self.status}>"
