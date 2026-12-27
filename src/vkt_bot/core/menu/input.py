"""Event-middleware для перехвата текстового ввода интерактивного меню."""

from __future__ import annotations

from typing import TYPE_CHECKING

from vkteams_client.enums import ChatType
from vkteams_client.types import Bot, NewMessageEvent
from vkt_dispatcher.filters import CommandFilter

from vkt_bot.core.menu.router import menu_router
from vkt_bot.core.repositories.menu_session import MenuSessionRepository
from vkt_bot.db.session import async_session

if TYPE_CHECKING:
    from vkteams_client.types import Event
    from vkt_dispatcher import CallNext, MiddlewareContext

_CANCEL_COMMANDS = frozenset({"/cancel", "/menu", "/start"})


class MenuInputMiddleware:
    """Перехватывает ответы пользователя в ЛС, пока меню ждёт текстовый ввод.

    Ставится в ``dispatcher.event_middlewares`` сразу после ``CreateChatMiddleware``:
    входящее сообщение попадает в историю, но при активном ``awaiting_input``
    не доходит до ИИ-агента и прочих ``MessageHandler``-ов.
    """

    async def __call__(
        self,
        call_next: CallNext,
        event: Event,
        ctx: MiddlewareContext,
    ) -> None:
        if (
            not isinstance(event, NewMessageEvent)
            or event.payload.chat.type is not ChatType.PRIVATE
            or isinstance(event.payload.sender, Bot)
        ):
            await call_next()
            return

        text = (event.payload.text or "").strip()
        if any(text.startswith(prefix) for prefix in CommandFilter.COMMAND_PREFIXES):
            first = text.split()[0].lower()
            if first in _CANCEL_COMMANDS:
                async with async_session() as db:
                    await MenuSessionRepository(db).clear_active_input(
                        event.payload.sender.userId
                    )
                    await db.commit()
            await call_next()
            return

        if await menu_router.handle_input(ctx.bot, event):
            return

        await call_next()
