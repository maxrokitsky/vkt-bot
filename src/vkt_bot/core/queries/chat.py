from typing import Any

import sqlalchemy as sa

from vkteams_client.enums import ChatType
from vkt_bot.core.models.chat import Chat
from vkt_bot.core.models.user import ChatUser
from vkt_bot.db.query import Query

type Statement = sa.Select[Any]


class ChatQuery(Query): ...


class ChatByIdQuery(ChatQuery):
    chat_id: str | None = None

    def apply(self, statement: Statement) -> Statement:
        if self.chat_id:
            statement = statement.where(Chat.id == self.chat_id)
        return statement


class ChatSearchQuery(ChatQuery):
    """Поиск чата по названию, id или имени собеседника в личном чате."""

    search: str | None = None

    def apply(self, statement: Statement) -> Statement:
        if not self.search:
            return statement
        pattern = f"%{self.search.strip()}%"
        private_peer_match = sa.and_(
            Chat.type == ChatType.PRIVATE,
            sa.exists(
                sa.select(sa.literal(1)).where(
                    ChatUser.id == Chat.id,
                    sa.or_(
                        ChatUser.first_name.ilike(pattern),
                        ChatUser.last_name.ilike(pattern),
                        ChatUser.nick.ilike(pattern),
                    ),
                )
            ),
        )
        return statement.where(
            sa.or_(
                Chat.title.ilike(pattern),
                Chat.id.ilike(pattern),
                private_peer_match,
            )
        )
