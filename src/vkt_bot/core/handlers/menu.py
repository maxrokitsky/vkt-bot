"""Хендлеры интерактивного меню: ``/menu`` и callback-кнопки ``m:*``."""

from __future__ import annotations

from typing import ClassVar

from vkteams_client import VKTeams
from vkteams_client.types import CallbackQueryEvent, NewMessageEvent
from vkt_dispatcher.filters import CallbackDataRegexpFilter, Filter
from vkt_dispatcher.handlers import BotButtonCommandHandler, CommandHandler

from vkt_bot.app import dispatcher
from vkt_bot.core.menu import menu_router


@dispatcher.register_handler
class MenuHandler(CommandHandler):
    """/menu — открыть интерактивное меню (только в личных сообщениях)."""

    commands: ClassVar[list[str]] = ["menu"]
    filters = Filter.private
    description = "/menu - Открыть интерактивное меню (в личке)"

    async def callback(self, bot: VKTeams, event: NewMessageEvent) -> None:
        await menu_router.open_new(
            bot,
            chat_id=event.payload.chat.chatId,
            user_id=event.payload.sender.userId,
        )


@dispatcher.register_handler
class MenuCallbackHandler(BotButtonCommandHandler):
    """Обработчик всех inline-кнопок меню (``callbackData`` с префиксом ``m:``)."""

    filters = Filter.private & CallbackDataRegexpFilter(r"^m:")

    async def callback(self, bot: VKTeams, event: CallbackQueryEvent) -> None:
        await menu_router.handle_callback(bot, event)
