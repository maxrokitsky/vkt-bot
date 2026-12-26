from __future__ import annotations

from collections.abc import Sequence
from typing import TYPE_CHECKING

import sqlalchemy as sa

from vkteams_client.enums import ChatType
from vkt_bot.core.models import Chat, ChatUser

if TYPE_CHECKING:
    from sqlalchemy.ext.asyncio import AsyncSession


def format_chat_title(chat: Chat, user: ChatUser | None = None) -> str | None:
    """Отображаемое название чата.

    У личного чата в VK Teams нет собственного ``title`` — берём имя
    собеседника (или ``chat.id``, если профиль ещё не известен). Для групп
    и каналов возвращаем ``chat.title`` как есть.
    """
    if chat.title:
        return chat.title
    if chat.type is ChatType.PRIVATE:
        return user.display_name if user is not None else chat.id
    return None


async def resolve_chat_titles(
    session: AsyncSession, chats: Sequence[Chat]
) -> dict[str, str | None]:
    """Собрать отображаемые названия для списка чатов одним запросом к ``chat_users``."""
    private_ids = [
        chat.id for chat in chats if chat.type is ChatType.PRIVATE and not chat.title
    ]
    users_by_id: dict[str, ChatUser] = {}
    if private_ids:
        users = (
            await session.scalars(
                sa.select(ChatUser).where(ChatUser.id.in_(private_ids))
            )
        ).all()
        users_by_id = {user.id: user for user in users}
    return {
        chat.id: format_chat_title(chat, users_by_id.get(chat.id)) for chat in chats
    }
