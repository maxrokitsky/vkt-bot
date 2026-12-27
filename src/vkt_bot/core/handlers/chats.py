import structlog

from vkteams_client import VKTeams
from vkteams_client.types import (
    Bot,
    ChangedChatInfoEvent,
    LeftChatMembersEvent,
    NewChatMembersEvent,
    NewMessageEvent,
)
from vkt_bot.db.session import async_session
from vkt_dispatcher.handlers import (
    ChangedChatInfoHandler,
    LeftChatMembersHandler,
    MessageHandler,
    NewChatMembersHandler,
)
from vkt_bot.core.chatinfo import enrich_chat, enrich_members, refresh_from_message
from vkt_bot.core.repositories.chat import ChatMembershipRepository, ChatRepository
from vkt_bot.core.repositories.user import ChatUserRepository
from vkt_bot.core.threads import autosubscribe_enabled, set_thread_autosubscribe
from vkt_bot.app import dispatcher
from vkt_bot.core.events import Actor, EventType, emit
from vkt_bot.core.models.event import EntityType

logger = structlog.get_logger("vkt_bot.handlers.chats")


@dispatcher.register_handler
class ChatMembersJoinedHandler(NewChatMembersHandler):
    """Регистрирует чат и его участников при добавлении в чат."""

    async def callback(self, bot: VKTeams, event: NewChatMembersEvent) -> None:
        payload = event.payload
        chat_id = payload.chat.chatId

        # ``getMembers`` отдаёт только ``userId`` — бота там не отличить.
        # Единственный надёжный источник — событие, где боты приходят
        # отдельным типом.
        bots = {m.userId for m in payload.newMembers if isinstance(m, Bot)}

        # Бота добавили в чат: остальные участники были там до нас,
        # событий по ним не будет — забираем состав у API.
        roster = await self.fetch_roster(bot, chat_id) if bots else []

        joined = [m.userId for m in payload.newMembers]
        members = list(dict.fromkeys(joined + roster))

        async with async_session() as session:
            chats = ChatRepository(session)
            users = ChatUserRepository(session)
            memberships = ChatMembershipRepository(session)

            await chats.upsert(payload.chat)

            named = {m.userId: m for m in payload.newMembers}
            for user_id in members:
                member = named.get(user_id)
                if member is not None:
                    await users.sync_profile(member)
                else:
                    # Из ростера приходит голый id — имя подтянется из события.
                    await users.get_or_create(user_id)
                await memberships.add(chat_id, user_id)

            if bots:
                await emit(
                    session,
                    EventType.CHAT_BOT_ADDED,
                    actor=Actor.from_event(event),
                    chat_id=chat_id,
                    entity=(EntityType.CHAT, chat_id),
                    payload={"members": len(members)},
                )
            else:
                await emit(
                    session,
                    EventType.CHAT_MEMBER_JOINED,
                    actor=Actor.from_event(event),
                    chat_id=chat_id,
                    entity=(EntityType.CHAT, chat_id),
                    payload={"members": ", ".join(joined)},
                )
            await session.commit()

        if bots:
            # Подписываемся на обсуждения чата, иначе события из тредов
            # до бота не дойдут: у треда собственный chatId. Подписка
            # идёт до обогащения: она важнее, а обогащение ростера —
            # это десятки запросов и заметное время.
            if await autosubscribe_enabled():
                await set_thread_autosubscribe(bot, chat_id)
            # Бота добавили в живой чат: у участников, пришедших из
            # ростера, есть только id — имена и аватары добираем здесь.
            await enrich_chat(bot, chat_id)
            await enrich_members(bot, members)
        else:
            # Вступил обычный участник: ростер не трогаем, но его самого
            # обогащаем — это один запрос, а профиль появляется сразу.
            await enrich_members(bot, joined)

    async def fetch_roster(self, bot: VKTeams, chat_id: str) -> list[str]:
        """Состав чата по данным API. Ошибка не должна ронять обработчик."""
        try:
            response = await bot.get_members(chat_id=chat_id)
        except Exception:
            logger.exception("chat.members_fetch_failed", chat_id=chat_id)
            return []
        if response is None:
            return []
        return [member.userId for member in response.members]


@dispatcher.register_handler
class ChatMembersLeftHandler(LeftChatMembersHandler):
    """Снимает членство, когда участники покидают чат."""

    async def callback(self, bot: VKTeams, event: LeftChatMembersEvent) -> None:
        payload = event.payload
        chat_id = payload.chat.chatId

        async with async_session() as session:
            memberships = ChatMembershipRepository(session)
            left = [member.userId for member in payload.leftMembers]
            for member in payload.leftMembers:
                await memberships.remove(chat_id, member.userId)

            bot_left = any(isinstance(member, Bot) for member in payload.leftMembers)
            await emit(
                session,
                EventType.CHAT_BOT_REMOVED if bot_left else EventType.CHAT_MEMBER_LEFT,
                actor=Actor.from_event(event),
                chat_id=chat_id,
                entity=(EntityType.CHAT, chat_id),
                payload={"members": ", ".join(left)},
            )
            await session.commit()


@dispatcher.register_handler
class ChatInfoRefreshHandler(MessageHandler):
    """Держит чат и отправителя обогащёнными.

    Хендлер, а не outer-middleware: при просроченном TTL здесь идут
    сетевые запросы ``chats/getInfo``, и выполнять их параллельно с
    остальными хендлерами в ``TaskGroup`` лучше, чем задерживать ответ
    на команды.

    Поток сообщений — единственный регулярный повод: события о смене
    профиля API не присылает. К API при этом ходим не на каждое
    сообщение, а только когда метка ``info_updated_at`` старше
    ``INFO_TTL``; сама проверка — это ``select``, который в этом чате и
    так делается.
    """

    async def callback(self, bot: VKTeams, event: NewMessageEvent) -> None:
        await refresh_from_message(
            bot, event.payload.chat.chatId, event.payload.sender.userId
        )


@dispatcher.register_handler
class ChatInfoChangedHandler(ChangedChatInfoHandler):
    """Обновляет название чата."""

    async def callback(self, bot: VKTeams, event: ChangedChatInfoEvent) -> None:
        async with async_session() as session:
            await ChatRepository(session).upsert(
                event.payload.chat, title=event.payload.title
            )
            await emit(
                session,
                EventType.CHAT_INFO_CHANGED,
                actor=Actor.from_event(event),
                chat_id=event.payload.chat.chatId,
                entity=(EntityType.CHAT, event.payload.chat.chatId),
                payload={"title": event.payload.title},
            )
            await session.commit()

        # Событие несёт только название, а поменяться могли описание и
        # правила. Событие редкое — TTL обходим осознанно.
        await enrich_chat(bot, event.payload.chat.chatId, force=True)
