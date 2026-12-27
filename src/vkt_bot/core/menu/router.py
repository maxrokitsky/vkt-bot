"""Маршрутизация callback-кнопок и текстового ввода меню."""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from typing import TYPE_CHECKING

import structlog

from vkt_bot.core.menu.keyboard import build_keyboard, cb_button
from vkt_bot.core.menu.types import MenuContext, Screen
from vkt_bot.core.repositories.menu_session import MenuSessionRepository
from vkt_bot.core.roles import is_global_admin
from vkt_bot.db.session import async_session

if TYPE_CHECKING:
    from vkteams_client import VKTeams
    from vkteams_client.types import CallbackQueryEvent, NewMessageEvent

logger = structlog.get_logger("vkt_bot.menu")

ActionHandler = Callable[[MenuContext], Awaitable[Screen]]
InputHandler = Callable[[MenuContext, "NewMessageEvent"], Awaitable[Screen]]


class MenuRouter:
    """Реестр экранов, действий и обработчиков текстового ввода меню."""

    def __init__(self) -> None:
        self._actions: dict[str, ActionHandler] = {}
        self._inputs: dict[str, InputHandler] = {}

    def action(self, name: str) -> Callable[[ActionHandler], ActionHandler]:
        """Зарегистрировать обработчик ``m:<name>`` (или ``m:<name>:<args...>``)."""

        def _decorator(fn: ActionHandler) -> ActionHandler:
            self._actions[name] = fn
            return fn

        return _decorator

    def input(self, name: str) -> Callable[[InputHandler], InputHandler]:
        """Зарегистрировать обработчик текстового ввода для ``awaiting_input == name``."""

        def _decorator(fn: InputHandler) -> InputHandler:
            self._inputs[name] = fn
            return fn

        return _decorator

    def resolve_action(
        self, callback_data: str
    ) -> tuple[ActionHandler | None, tuple[str, ...]]:
        """Разобрать ``m:<action>[:<arg>...]`` с поддержкой составных ключей ``a:b``."""
        if not callback_data.startswith("m:"):
            return None, ()
        parts = callback_data[2:].split(":")
        # Ищем самое длинное совпадение префикса (например ``r:m:del`` раньше ``r:m``).
        for length in range(len(parts), 0, -1):
            key = ":".join(parts[:length])
            handler = self._actions.get(key)
            if handler is not None:
                return handler, tuple(parts[length:])
        return None, ()

    async def open_new(self, bot: VKTeams, chat_id: str, user_id: str) -> None:
        """Открыть новый инстанс меню (отправить сообщение и создать ``MenuSession``)."""
        home_handler = self._actions.get("home")
        if home_handler is None:
            return

        async with async_session() as db:
            repo = MenuSessionRepository(db)
            await repo.clear_active_input(user_id)
            admin = await is_global_admin(db, user_id)
            # Временный объект для рендера первого экрана до получения msgId.
            placeholder = await repo.create(
                chat_id=chat_id,
                user_id=user_id,
                msg_id="__pending__",
                screen="home",
            )
            ctx = MenuContext(
                bot=bot,
                db=db,
                user_id=user_id,
                chat_id=chat_id,
                msg_id="",
                menu_session=placeholder,
                is_admin=admin,
            )
            screen = await home_handler(ctx)
            await db.rollback()

        response = await bot.send_text(
            chat_id=chat_id,
            text=screen.text or "Меню",
            parse_mode=screen.parse_mode,
            inline_keyboard_markup=screen.keyboard,
        )
        if not response.ok or not response.msgId:
            return

        async with async_session() as db:
            repo = MenuSessionRepository(db)
            await repo.clear_active_input(user_id)
            await repo.create(
                chat_id=chat_id,
                user_id=user_id,
                msg_id=response.msgId,
                screen=screen.screen_name or "home",
                state=screen.state,
            )
            await db.commit()

    async def handle_callback(self, bot: VKTeams, event: CallbackQueryEvent) -> None:
        """Обработать нажатие кнопки с префиксом ``m:``."""
        payload = event.payload
        data = payload.callbackData
        chat_id = payload.message.chat.chatId
        msg_id = payload.message.msgId
        user_id = payload.sender.userId
        query_id = payload.queryId

        if data == "m:noop":
            await bot.answer_callback_query(query_id=query_id)
            return

        if data == "m:open":
            await self.open_new(bot, chat_id=chat_id, user_id=user_id)
            await bot.answer_callback_query(query_id=query_id)
            return

        handler, args = self.resolve_action(data)
        if handler is None:
            await bot.answer_callback_query(
                query_id=query_id,
                text="Неизвестное действие меню.",
                show_alert=True,
            )
            return

        async with async_session() as db:
            repo = MenuSessionRepository(db)
            menu_session = await repo.get_by_message(chat_id, msg_id)
            if menu_session is None or repo.is_expired(menu_session):
                if menu_session is not None:
                    await repo.delete(menu_session)
                    await db.commit()
                await bot.edit_text(
                    chat_id=chat_id,
                    msg_id=msg_id,
                    text="⏱ Сессия меню истекла. Нажмите кнопку ниже, чтобы открыть заново.",
                    inline_keyboard_markup=build_keyboard(
                        [[cb_button("Открыть заново", "m:open", style="primary")]]
                    ),
                )
                await bot.answer_callback_query(query_id=query_id)
                return

            admin = await is_global_admin(db, user_id)
            ctx = MenuContext(
                bot=bot,
                db=db,
                user_id=user_id,
                chat_id=chat_id,
                msg_id=msg_id,
                menu_session=menu_session,
                is_admin=admin,
                args=args,
            )
            screen = await handler(ctx)

            if screen.close_session:
                await repo.delete(menu_session)
            else:
                await repo.touch(
                    menu_session,
                    screen=screen.screen_name,
                    state=screen.state,
                    awaiting_input=screen.awaiting_input,
                    clear_input=screen.clear_input and screen.awaiting_input is None,
                )
            await db.commit()

        if screen.text is not None:
            await bot.edit_text(
                chat_id=chat_id,
                msg_id=msg_id,
                text=screen.text,
                parse_mode=screen.parse_mode,
                inline_keyboard_markup=screen.keyboard,
            )
        await bot.answer_callback_query(
            query_id=query_id,
            text=screen.alert,
            show_alert=screen.show_alert,
        )

    async def handle_input(self, bot: VKTeams, event: NewMessageEvent) -> bool:
        """Обработать текстовый ввод для активного ``awaiting_input``.

        Возвращает ``True``, если сообщение перехвачено меню и не должно
        передаваться остальным обработчикам.
        """
        user_id = event.payload.sender.userId
        chat_id = event.payload.chat.chatId

        async with async_session() as db:
            repo = MenuSessionRepository(db)
            menu_session = await repo.get_active_input(user_id)
            if menu_session is None or menu_session.awaiting_input is None:
                await db.commit()
                return False

            input_key = menu_session.awaiting_input
            handler = self._inputs.get(input_key)
            if handler is None:
                await repo.touch(menu_session, clear_input=True)
                await db.commit()
                return False

            admin = await is_global_admin(db, user_id)
            ctx = MenuContext(
                bot=bot,
                db=db,
                user_id=user_id,
                chat_id=menu_session.chat_id,
                msg_id=menu_session.msg_id,
                menu_session=menu_session,
                is_admin=admin,
            )
            screen = await handler(ctx, event)

            if screen.close_session:
                await repo.delete(menu_session)
            else:
                await repo.touch(
                    menu_session,
                    screen=screen.screen_name,
                    state=screen.state,
                    awaiting_input=screen.awaiting_input,
                    clear_input=screen.clear_input and screen.awaiting_input is None,
                )
            target_chat = menu_session.chat_id
            target_msg = menu_session.msg_id
            await db.commit()

        if screen.text is not None:
            await bot.edit_text(
                chat_id=target_chat,
                msg_id=target_msg,
                text=screen.text,
                parse_mode=screen.parse_mode,
                inline_keyboard_markup=screen.keyboard,
            )
        logger.debug(
            "menu.input_handled", user_id=user_id, chat_id=chat_id, input=input_key
        )
        return True


menu_router = MenuRouter()
