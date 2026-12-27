from typing import ClassVar

import structlog

from pydantic import TypeAdapter

from vkteams_client import VKTeams
from vkteams_client.enums import ChatType
from vkteams_client.types import CallbackQueryEvent, NewMessageEvent
from vkt_dispatcher.filters import Filter
from vkt_dispatcher.handlers import BotButtonCommandHandler, CommandHandler
from vkt_bot.app import dispatcher
from vkt_bot.core.menu.keyboard import open_menu_keyboard
from vkt_bot.db.session import async_session
from vkt_bot.core.repositories.bot_settings import BotSettingsRepository
from vkt_bot.core.constants import DEFAULT_START_MESSAGE

from .callback import CallbackData, ShowCommandsCallbackData

logger = structlog.get_logger("vkt_bot.handlers.help")


help_msg = """
Вот мои команды:

/start - показать приветственное сообщение (в личке)
/menu - открыть интерактивное меню (в личке)
/stop - отключить чат с ботом
/help - описание бота и команд

ИИ-агент
/ai `вопрос` - спросить агента про роли, чаты, события и переписку
Можно и без команды - просто упомяните бота: `@бот о чём тут договорились?`

Роли
/listroles - список всех ролей
/listroles `idпользователя` - список ролей пользователя
/listrolemembers `названиероли` - список пользователей с указанной ролью
/listrolemanagers `названиероли` - список менеджеров указанной роли
/assignrole `id-пользователя` `названиероли` - назначить роль (админ или менеджер роли)
/revokerole `id-пользователя` `названиероли` - отозвать роль (админ или менеджер роли)

Вебхуки
/listwebhooks - список вебхуков текущего чата
/webhookinfo `id-вебхука` - информация о вебхуке

Команды администратора (требуется роль `admin`)
/createrole `названиероли` - создать новую роль
/deleterole `названиероли` - удалить роль
/addrolemanager `id-пользователя` `названиероли` - назначить менеджера роли
/removerolemanager `id-пользователя` `названиероли` - снять менеджера роли

/subscribethreads - подписать бота на обсуждения текущего чата
/subscribethreads off - отписаться от обсуждений чата

/history - включена ли запись истории сообщений чата
/history off - выключить запись истории в этом чате

/createwebhook `название` - создать вебхук для текущего чата
/deletewebhook `id-вебхука` - удалить вебхук
/regeneratewebhookkey `id-вебхука` - перегенерировать API ключ вебхука
/togglewebhook `id-вебхука` - включить/выключить вебхук
"""


@dispatcher.register_handler
class HelpHandler(CommandHandler):
    """/help."""

    commands: ClassVar[list[str]] = ["help"]
    description = "/help - Описание бота и команд"

    async def callback(self, bot: VKTeams, event: NewMessageEvent) -> None:
        is_private = event.payload.chat.type is ChatType.PRIVATE
        await bot.send_text(
            event.payload.chat.chatId,
            help_msg,
            parse_mode="MarkdownV2",
            inline_keyboard_markup=open_menu_keyboard() if is_private else None,
        )


@dispatcher.register_handler
class StartHandler(CommandHandler):
    """/start (только в личном чате)."""

    commands: ClassVar[list[str]] = ["start"]
    filters = Filter.private
    description = "/start - Приветственное сообщение."

    async def callback(self, bot: VKTeams, event: NewMessageEvent) -> None:
        async with async_session() as session:
            repo = BotSettingsRepository(session)
            settings = await repo.get_by_key("start_message")
            message_text = settings.value if settings else DEFAULT_START_MESSAGE

        await bot.send_text(
            event.payload.chat.chatId,
            message_text,
            parse_mode="MarkdownV2",
            inline_keyboard_markup=open_menu_keyboard(),
        )


@dispatcher.register_handler
class DeleteRoleConfirmation(BotButtonCommandHandler):
    async def callback(self, bot: VKTeams, event: CallbackQueryEvent) -> None:
        if not event.payload.callbackData.startswith("{"):
            return
        ta: TypeAdapter[CallbackData] = TypeAdapter(CallbackData)
        data = ta.validate_json(event.payload.callbackData)

        if not isinstance(data, ShowCommandsCallbackData):
            return

        await bot.send_text(
            event.payload.message.chat.chatId,
            help_msg,
            parse_mode="MarkdownV2",
        )
        await bot.answer_callback_query(query_id=event.payload.queryId)
