"""Связь обсуждения (треда) с родительским чатом и корневым сообщением.

VK Teams Bot API не отдаёт родительский чат и корневое сообщение ни в
событии ``newMessage`` из треда, ни через отдельные методы. Единственный
способ их знать — сохранить отображение в момент создания треда через
``threads/add``.
"""

from __future__ import annotations

import datetime

import sqlalchemy as sa
from sqlalchemy import orm

from vkt_bot.db.base import Model


class Thread(Model):
    """Обсуждение, привязанное к сообщению родительского чата."""

    __tablename__ = "threads"
    __table_args__ = (
        sa.UniqueConstraint(
            "parent_chat_id", "root_msg_id", name="uq_threads_parent_msg"
        ),
    )

    #: ``threadId`` из ответа ``threads/add`` (он же ``chatId`` событий из треда).
    thread_id: orm.Mapped[str] = orm.mapped_column(primary_key=True)
    #: ``chatId`` родительской группы. Без внешнего ключа, как в ``messages`` и ``events``.
    parent_chat_id: orm.Mapped[str] = orm.mapped_column(index=True)
    #: ``msgId`` сообщения в родительской группе, к которому привязан тред.
    root_msg_id: orm.Mapped[str] = orm.mapped_column(sa.String(64))
    created_at: orm.Mapped[datetime.datetime] = orm.mapped_column(
        server_default=sa.func.now()
    )

    def __repr__(self) -> str:
        return f"<Thread {self.thread_id} parent={self.parent_chat_id} root={self.root_msg_id}>"
