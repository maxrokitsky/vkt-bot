from __future__ import annotations

from collections.abc import Sequence
from typing import TYPE_CHECKING

import sqlalchemy as sa

from vkteams_client.enums import ChatType
from vkt_bot.core.models import Chat, ChatMembership, ChatUser, Thread
from vkt_bot.utils.links import extract_chat_stamp

if TYPE_CHECKING:
    from sqlalchemy.ext.asyncio import AsyncSession


def not_a_thread_condition() -> sa.ColumnElement[bool]:
    """Исключить обсуждения (threads), оставив личные чаты, группы и каналы.

    Обсуждения приходят как ``ChatType.GROUP`` без ``title`` и получают отказ
    на ``chats/getInfo`` (негативный кэш: ``title IS NULL`` и ``info_updated_at``
    задан). Личные чаты всегда сохраняются.
    """
    thread_ids = sa.select(Thread.thread_id)
    return sa.and_(
        Chat.id.not_in(thread_ids),
        sa.or_(
            Chat.type == ChatType.PRIVATE,
            Chat.title.is_not(None),
            Chat.info_updated_at.is_(None),
        ),
    )


async def find_chat_by_ref(session: AsyncSession, raw_ref: str) -> Chat | None:
    """Найти чат по ссылке-приглашению (``myteam.mail.ru`` / ``icq.com``) или ``chatId``."""
    cleaned = raw_ref.strip()
    if not cleaned:
        return None

    direct = await session.get(Chat, cleaned)
    if direct is not None:
        return direct

    stamp = extract_chat_stamp(cleaned)
    if not stamp:
        return None

    chats_with_links = (
        await session.scalars(sa.select(Chat).where(Chat.invite_link.is_not(None)))
    ).all()
    for chat in chats_with_links:
        if extract_chat_stamp(chat.invite_link) == stamp:
            return chat
    return None


async def can_view_chat(
    session: AsyncSession,
    user_id: str,
    chat_id: str,
    *,
    is_admin: bool = False,
) -> bool:
    """Может ли пользователь просматривать чат (админ или участник чата)."""
    if is_admin:
        return True
    row = await session.scalar(
        sa.select(ChatMembership.id)
        .where(
            ChatMembership.chat_id == chat_id,
            ChatMembership.user_id == user_id,
        )
        .limit(1)
    )
    return row is not None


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
