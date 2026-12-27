from typing import ClassVar

import structlog

from vkteams_client import VKTeams
from vkteams_client.enums import ChatType
from vkteams_client.types import NewMessageEvent
from vkt_dispatcher.handlers import CommandHandler, MessageHandler

from vkt_bot.app import dispatcher
from vkt_bot.core.events import Actor, EventType, emit
from vkt_bot.core.middlewares import admin_required
from vkt_bot.core.models.event import EntityType
from vkt_bot.core.repositories.thread import ThreadRepository
from vkt_bot.core.threads import (
    autosubscribe_enabled,
    ensure_thread_for_message,
    set_thread_autosubscribe,
)
from vkt_bot.db.session import async_session
from vkt_bot.utils.message import mention

logger = structlog.get_logger("vkt_bot.handlers.threads")

OFF_ARGS = frozenset({"off", "выкл", "0", "false", "no"})


@dispatcher.register_handler
class SubscribeThreadsHandler(CommandHandler):
    """/subscribethreads.

    Автоподписка включается сама, когда бота добавляют в чат. Команда нужна
    для чатов, где бот сидел ещё до появления этой возможности, и чтобы
    подписку можно было снять.
    """

    commands: ClassVar[list[str]] = ["subscribethreads"]
    middlewares = (admin_required,)
    description = "/subscribethreads [off] - Подписать бота на обсуждения текущего чата"

    async def callback(self, bot: VKTeams, event: NewMessageEvent) -> None:
        args = (event.payload.text or "").split()[1:]
        enable = not (args and args[0].lower() in OFF_ARGS)
        chat_id = event.payload.chat.chatId

        ok = await set_thread_autosubscribe(bot, chat_id, enable=enable)

        if ok:
            async with async_session() as session:
                await emit(
                    session,
                    EventType.THREAD_AUTOSUBSCRIBE_CHANGED,
                    actor=Actor.from_event(event),
                    chat_id=chat_id,
                    entity=(EntityType.CHAT, chat_id),
                    payload={"enabled": "включена" if enable else "выключена"},
                )
                await session.commit()

        who = mention(event.payload.sender.userId)
        if not ok:
            await bot.send_text(
                chat_id,
                f"{who}, не удалось изменить подписку на обсуждения этого чата.",
            )
            return
        if enable:
            await bot.send_text(
                chat_id,
                f"{who}, подписался на обсуждения этого чата, включая существующие.",
            )
        else:
            await bot.send_text(
                chat_id, f"{who}, больше не подписываюсь на обсуждения этого чата."
            )


@dispatcher.register_handler
class EnsureThreadHandler(MessageHandler):
    """Заранее создаёт обсуждение к новым сообщениям группы и запоминает его.

    VK Teams API не отдаёт родительский чат и корневое сообщение в событиях
    из треда. Вызов ``threads/add`` при появлении сообщения в группе даёт
    ``threadId``, который мы сохраняем в ``threads``, чтобы при упоминаниях
    внутри обсуждения знать родительскую группу и корневое сообщение.
    """

    async def callback(self, bot: VKTeams, event: NewMessageEvent) -> None:
        chat = event.payload.chat
        if chat.type != ChatType.GROUP:
            return
        # У событий из обсуждений ``title`` пустой — отсекаем их без запроса к API.
        if not chat.title:
            return
        if not await autosubscribe_enabled():
            return

        async with async_session() as session:
            if await ThreadRepository(session).exists(chat.chatId):
                return

        await ensure_thread_for_message(bot, chat.chatId, event.payload.msgId)
