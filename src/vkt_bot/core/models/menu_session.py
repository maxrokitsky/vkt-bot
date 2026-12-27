from __future__ import annotations

import datetime
from typing import Any

import sqlalchemy as sa
from sqlalchemy import orm

from vkt_bot.db.base import Model, UUIDMixin


class MenuSession(UUIDMixin, Model):
    """Состояние одного сообщения-инстанса интерактивного меню."""

    __tablename__ = "menu_sessions"
    __table_args__ = (
        sa.UniqueConstraint("chat_id", "msg_id", name="uq_menu_sessions_chat_msg"),
        sa.Index("ix_menu_sessions_user_input", "user_id", "awaiting_input"),
    )

    chat_id: orm.Mapped[str] = orm.mapped_column(sa.String(), nullable=False)
    user_id: orm.Mapped[str] = orm.mapped_column(
        sa.String(), nullable=False, index=True
    )
    msg_id: orm.Mapped[str] = orm.mapped_column(sa.String(), nullable=False)
    screen: orm.Mapped[str] = orm.mapped_column(
        sa.String(), nullable=False, default="home"
    )
    state: orm.Mapped[dict[str, Any]] = orm.mapped_column(
        sa.JSON(), nullable=False, default=dict
    )
    awaiting_input: orm.Mapped[str | None] = orm.mapped_column(
        sa.String(), nullable=True, default=None
    )
    input_expires_at: orm.Mapped[datetime.datetime | None] = orm.mapped_column(
        sa.DateTime(timezone=True), nullable=True, default=None
    )
    expires_at: orm.Mapped[datetime.datetime] = orm.mapped_column(
        sa.DateTime(timezone=True), nullable=False, index=True
    )
    updated_at: orm.Mapped[datetime.datetime] = orm.mapped_column(
        sa.DateTime(timezone=True),
        nullable=False,
        default=lambda: datetime.datetime.now(datetime.UTC),
        onupdate=lambda: datetime.datetime.now(datetime.UTC),
    )
