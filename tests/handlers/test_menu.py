"""Тесты интерактивного меню: каркас, профиль, настройки, роли, чаты и вебхуки."""

from __future__ import annotations

import datetime
import json
from typing import TYPE_CHECKING, Any

import sqlalchemy as sa

from vkteams_client.enums import ChatType
from vkt_dispatcher.filters import Filter
from vkt_dispatcher.middleware import MiddlewareContext

from vkt_bot.core.handlers.menu import MenuCallbackHandler, MenuHandler
from vkt_bot.core.menu import MenuInputMiddleware
from vkt_bot.core.messages import history_enabled
from vkt_bot.core.models.chat import Chat, ChatMembership
from vkt_bot.core.models.menu_session import MenuSession
from vkt_bot.core.models.role import Role, RoleAssignment, RoleManager
from vkt_bot.core.models.thread import Thread
from vkt_bot.core.models.webhook import Webhook
from vkt_bot.core.repositories.bot_settings import BotSettingsRepository
from vkt_bot.core.repositories.menu_session import MenuSessionRepository

from tests.factories import create_chat_user, make_event

if TYPE_CHECKING:
    from sqlalchemy.ext.asyncio import AsyncSession
    from vkt_dispatcher import Dispatcher

    from tests.conftest import FakeBot


def _private_msg(
    text: str,
    *,
    user_id: str = "user@example.com",
    msg_id: str = "100",
    parts: list[dict[str, Any]] | None = None,
) -> Any:
    overrides: dict[str, Any] = {
        "text": text,
        "msgId": msg_id,
        "chat": {"chatId": user_id, "type": "private"},
        "from": {"userId": user_id, "firstName": "Test", "lastName": "User"},
    }
    if parts is not None:
        overrides["parts"] = parts
    return make_event("new_message_private", **overrides)


def _private_cb(
    callback_data: str,
    *,
    user_id: str = "user@example.com",
    msg_id: str = "bot-msg-1",
    query_id: str = "q-1",
) -> Any:
    return make_event(
        "callback_query",
        queryId=query_id,
        callbackData=callback_data,
        **{
            "from": {"userId": user_id, "firstName": "Test", "lastName": "User"},
            "message": {
                "msgId": msg_id,
                "chat": {"chatId": user_id, "type": "private"},
            },
        },
    )


def _last_buttons(fake_bot: FakeBot) -> list[dict[str, str]]:
    edits = fake_bot.calls_of("edit_text")
    call = edits[-1] if edits else fake_bot.sent[-1]
    raw = call.kwargs.get("inline_keyboard_markup")
    if not raw:
        return []
    rows = json.loads(raw)
    return [btn for row in rows for btn in row]


def _last_text(fake_bot: FakeBot) -> str:
    edits = fake_bot.calls_of("edit_text")
    return edits[-1].kwargs["text"] if edits else fake_bot.sent[-1].text


async def _open_menu(
    dispatcher: Dispatcher,
    fake_bot: FakeBot,
    *,
    user_id: str = "user@example.com",
) -> str:
    await MenuHandler.handle(_private_msg("/menu", user_id=user_id), dispatcher)
    return "bot-msg-1"


async def _click(
    dispatcher: Dispatcher,
    callback_data: str,
    *,
    user_id: str = "user@example.com",
    msg_id: str = "bot-msg-1",
) -> None:
    await MenuCallbackHandler.handle(
        _private_cb(callback_data, user_id=user_id, msg_id=msg_id),
        dispatcher,
    )


async def _send_input(
    dispatcher: Dispatcher,
    fake_bot: FakeBot,
    text: str,
    *,
    user_id: str = "user@example.com",
    parts: list[dict[str, Any]] | None = None,
) -> bool:
    """Прогнать сообщение через ``MenuInputMiddleware``. Возвращает True, если перехвачено."""
    mw = MenuInputMiddleware()
    passed_to_next = False

    async def _next() -> None:
        nonlocal passed_to_next
        passed_to_next = True

    ctx = MiddlewareContext(dispatcher=dispatcher, bot=fake_bot)
    await mw(_next, _private_msg(text, user_id=user_id, parts=parts), ctx)
    return not passed_to_next


class TestPrivateFilterAndEntryPoints:
    """``Filter.private``, ``/menu`` и жизненный цикл инстанса."""

    def test_chat_type_filters(self) -> None:
        assert Filter.private(make_event("new_message_private"))
        assert not Filter.private(make_event("new_message"))
        assert not Filter.private(make_event("new_message_in_thread"))
        assert Filter.group(make_event("new_message"))
        assert Filter.private(_private_cb("m:home"))
        assert not Filter.private(make_event("callback_query"))

    def test_menu_command_ignored_in_groups_and_threads(
        self, dispatcher: Dispatcher
    ) -> None:
        assert MenuHandler.check(_private_msg("/menu"), dispatcher)
        assert not MenuHandler.check(
            make_event("new_message", text="/menu"), dispatcher
        )
        assert not MenuHandler.check(
            make_event("new_message_in_thread", text="/menu"), dispatcher
        )

    async def test_open_navigate_help_and_close(
        self,
        dispatcher: Dispatcher,
        fake_bot: FakeBot,
        session: AsyncSession,
    ) -> None:
        msg_id = await _open_menu(dispatcher, fake_bot)
        assert "Главное меню" in _last_text(fake_bot)
        labels = [b["text"] for b in _last_buttons(fake_bot)]
        assert "👤 Мои настройки" in labels
        assert "⚙️ Настройки бота" not in labels

        await _click(dispatcher, "m:help", msg_id=msg_id)
        assert "Основные команды" in _last_text(fake_bot)

        await _click(dispatcher, "m:close", msg_id=msg_id)
        assert "Меню закрыто" in _last_text(fake_bot)
        assert _last_buttons(fake_bot) == []
        assert (
            await MenuSessionRepository(session).get_by_message(
                "user@example.com", msg_id
            )
            is None
        )

    async def test_expired_session_shows_reopen_button(
        self,
        dispatcher: Dispatcher,
        fake_bot: FakeBot,
        session: AsyncSession,
    ) -> None:
        msg_id = await _open_menu(dispatcher, fake_bot)
        row = await MenuSessionRepository(session).get_by_message(
            "user@example.com", msg_id
        )
        assert row is not None
        row.expires_at = datetime.datetime.now(datetime.UTC) - datetime.timedelta(
            minutes=1
        )
        await session.commit()

        await _click(dispatcher, "m:me", msg_id=msg_id)
        assert "Сессия меню истекла" in _last_text(fake_bot)
        assert _last_buttons(fake_bot)[0]["callbackData"] == "m:open"

    async def test_m_open_creates_new_instance(
        self,
        dispatcher: Dispatcher,
        fake_bot: FakeBot,
        session_factory: object,
    ) -> None:
        await _click(dispatcher, "m:open", msg_id="start-msg-1")
        assert len(fake_bot.sent) == 1
        assert "Главное меню" in fake_bot.sent[0].text


class TestProfileAndAdminSettings:
    """Личный кабинет, ``/login`` и глобальные ``bot_settings``."""

    async def test_profile_and_login_flow(
        self,
        dispatcher: Dispatcher,
        fake_bot: FakeBot,
        session: AsyncSession,
    ) -> None:
        await create_chat_user(session, "user@example.com")
        await session.commit()

        msg_id = await _open_menu(dispatcher, fake_bot)
        await _click(dispatcher, "m:me", msg_id=msg_id)
        assert "Мои настройки и профиль" in _last_text(fake_bot)

        await _click(dispatcher, "m:me:roles", msg_id=msg_id)
        assert "Мои роли и чаты" in _last_text(fake_bot)

        await _click(dispatcher, "m:me:ai", msg_id=msg_id)
        assert "ИИ-агент" in _last_text(fake_bot)

        await _click(dispatcher, "m:me:login", msg_id=msg_id)
        assert "Вход в веб-панель" in _last_text(fake_bot)
        urls = [b.get("url") for b in _last_buttons(fake_bot) if b.get("url")]
        assert len(urls) == 1
        assert "https://panel.example.com/login?token=" in urls[0]

    async def test_admin_settings_denied_for_regular_user(
        self,
        dispatcher: Dispatcher,
        fake_bot: FakeBot,
        session_factory: object,
    ) -> None:
        msg_id = await _open_menu(dispatcher, fake_bot, user_id="user@example.com")
        await _click(dispatcher, "m:adm", user_id="user@example.com", msg_id=msg_id)
        answers = fake_bot.calls_of("answer_callback_query")
        assert answers[-1].kwargs["show_alert"] is True

    async def test_admin_toggles_and_updates_start_message(
        self,
        dispatcher: Dispatcher,
        fake_bot: FakeBot,
        session: AsyncSession,
    ) -> None:
        owner = "owner@example.com"
        msg_id = await _open_menu(dispatcher, fake_bot, user_id=owner)
        assert any(b["callbackData"] == "m:adm" for b in _last_buttons(fake_bot))

        await _click(dispatcher, "m:adm", user_id=owner, msg_id=msg_id)
        await _click(dispatcher, "m:adm:t:history", user_id=owner, msg_id=msg_id)
        assert (
            await BotSettingsRepository(session).get_bool(
                "messages_history", default=True
            )
            is False
        )

        # Текстовый ввод start_message перехватывается middleware
        await _click(dispatcher, "m:adm:start", user_id=owner, msg_id=msg_id)
        intercepted = await _send_input(
            dispatcher, fake_bot, "Новое приветствие!", user_id=owner
        )
        assert intercepted is True
        row = await BotSettingsRepository(session).get_by_key("start_message")
        assert row is not None
        assert row.value == "Новое приветствие!"

        # После завершения ввода обычные сообщения проходят дальше (например, к ИИ-агенту)
        intercepted_after = await _send_input(
            dispatcher, fake_bot, "обычный вопрос", user_id=owner
        )
        assert intercepted_after is False


class TestRolesMenu:
    """Управление ролями, участниками и менеджерами через меню."""

    async def test_admin_creates_assigns_manages_and_deletes_role(
        self,
        dispatcher: Dispatcher,
        fake_bot: FakeBot,
        session: AsyncSession,
    ) -> None:
        owner = "owner@example.com"
        msg_id = await _open_menu(dispatcher, fake_bot, user_id=owner)

        await _click(dispatcher, "m:r:l:1", user_id=owner, msg_id=msg_id)
        await _click(dispatcher, "m:r:add", user_id=owner, msg_id=msg_id)
        assert await _send_input(dispatcher, fake_bot, "backend", user_id=owner) is True
        assert "backend" in _last_text(fake_bot)

        role = await session.scalar(sa.select(Role).where(Role.name == "backend"))
        assert role is not None

        # Назначить роль пользователю
        await _click(dispatcher, "m:r:asgn", user_id=owner, msg_id=msg_id)
        assert (
            await _send_input(dispatcher, fake_bot, "dev@example.com", user_id=owner)
            is True
        )
        assert (
            await session.scalar(
                sa.select(RoleAssignment).where(
                    RoleAssignment.role_id == role.id,
                    RoleAssignment.user_id == "dev@example.com",
                )
            )
            is not None
        )

        # Добавить и снять менеджера роли
        await _click(dispatcher, f"m:r:v:{role.id}", user_id=owner, msg_id=msg_id)
        await _click(dispatcher, "m:r:mgr", user_id=owner, msg_id=msg_id)
        await _click(dispatcher, "m:r:mgr:add", user_id=owner, msg_id=msg_id)
        assert (
            await _send_input(dispatcher, fake_bot, "lead@example.com", user_id=owner)
            is True
        )
        assert (
            await session.scalar(
                sa.select(RoleManager).where(
                    RoleManager.role_id == role.id,
                    RoleManager.user_id == "lead@example.com",
                )
            )
            is not None
        )
        await _click(dispatcher, "m:r:mgr:del:0", user_id=owner, msg_id=msg_id)
        assert (
            await session.scalar(
                sa.select(RoleManager).where(
                    RoleManager.role_id == role.id,
                    RoleManager.user_id == "lead@example.com",
                )
            )
            is None
        )

        # Удалить роль с подтверждением
        await _click(dispatcher, f"m:r:v:{role.id}", user_id=owner, msg_id=msg_id)
        await _click(dispatcher, "m:r:del", user_id=owner, msg_id=msg_id)
        assert "Удалить роль" in _last_text(fake_bot)
        await _click(dispatcher, "m:r:del:ok", user_id=owner, msg_id=msg_id)
        assert (
            await session.scalar(sa.select(Role).where(Role.name == "backend")) is None
        )

    async def test_role_manager_can_assign_and_revoke_own_role(
        self,
        dispatcher: Dispatcher,
        fake_bot: FakeBot,
        session: AsyncSession,
    ) -> None:
        role = Role(name="qa")
        session.add(role)
        await session.flush()
        await create_chat_user(session, "mgr@example.com")
        session.add(RoleManager(role_id=role.id, user_id="mgr@example.com"))
        await session.commit()

        msg_id = await _open_menu(dispatcher, fake_bot, user_id="mgr@example.com")
        await _click(
            dispatcher, f"m:r:v:{role.id}", user_id="mgr@example.com", msg_id=msg_id
        )
        cb_ids = [b["callbackData"] for b in _last_buttons(fake_bot)]
        assert "m:r:asgn" in cb_ids
        assert "m:r:del" not in cb_ids

        await _click(dispatcher, "m:r:asgn", user_id="mgr@example.com", msg_id=msg_id)
        assert (
            await _send_input(
                dispatcher, fake_bot, "tester@example.com", user_id="mgr@example.com"
            )
            is True
        )
        await _click(dispatcher, "m:r:rev:0", user_id="mgr@example.com", msg_id=msg_id)
        assert (
            await session.scalar(
                sa.select(RoleAssignment).where(
                    RoleAssignment.role_id == role.id,
                    RoleAssignment.user_id == "tester@example.com",
                )
            )
            is None
        )

    async def test_cancel_command_clears_awaiting_input(
        self,
        dispatcher: Dispatcher,
        fake_bot: FakeBot,
        session: AsyncSession,
    ) -> None:
        owner = "owner@example.com"
        msg_id = await _open_menu(dispatcher, fake_bot, user_id=owner)
        await _click(dispatcher, "m:r:add", user_id=owner, msg_id=msg_id)

        assert await MenuSessionRepository(session).get_active_input(owner) is not None
        intercepted = await _send_input(dispatcher, fake_bot, "/cancel", user_id=owner)
        assert intercepted is False
        assert await MenuSessionRepository(session).get_active_input(owner) is None


class TestChatsAndWebhooksMenu:
    """Управление чатами (включая поиск по ссылке) и вебхуками."""

    async def test_find_chat_by_link_and_permission_check(
        self,
        dispatcher: Dispatcher,
        fake_bot: FakeBot,
        session: AsyncSession,
    ) -> None:
        chat = Chat(
            id="694348323@chat.agent",
            type=ChatType.GROUP,
            title="Разработка",
            invite_link="https://icq.com/chat/AoLFabc123",
        )
        session.add(chat)
        await create_chat_user(session, "member@example.com")
        await create_chat_user(session, "stranger@example.com")
        session.add(ChatMembership(chat_id=chat.id, user_id="member@example.com"))
        await session.commit()

        # Постороннему пользователю доступ запрещён
        msg_s = await _open_menu(dispatcher, fake_bot, user_id="stranger@example.com")
        await _click(
            dispatcher, "m:c:link", user_id="stranger@example.com", msg_id=msg_s
        )
        assert (
            await _send_input(
                dispatcher,
                fake_bot,
                "https://myteam.mail.ru/profile/AoLFabc123",
                user_id="stranger@example.com",
            )
            is True
        )
        assert "Нет доступа" in _last_text(fake_bot)

        # Участник чата находит его по ссылке и видит карточку (без админ-кнопок)
        msg_m = await _open_menu(dispatcher, fake_bot, user_id="member@example.com")
        await _click(dispatcher, "m:c:link", user_id="member@example.com", msg_id=msg_m)
        assert (
            await _send_input(
                dispatcher,
                fake_bot,
                "https://myteam.mail.ru/profile/AoLFabc123",
                user_id="member@example.com",
            )
            is True
        )
        assert "Разработка" in _last_text(fake_bot)
        cb_ids = [b["callbackData"] for b in _last_buttons(fake_bot)]
        assert "m:c:hist" not in cb_ids

    async def test_admin_manages_chat_and_webhooks(
        self,
        dispatcher: Dispatcher,
        fake_bot: FakeBot,
        session: AsyncSession,
    ) -> None:
        owner = "owner@example.com"
        chat = Chat(
            id="777@chat.agent",
            type=ChatType.GROUP,
            title="Ops",
            invite_link="https://myteam.mail.ru/profile/OpsStamp",
        )
        session.add(chat)
        await session.commit()

        msg_id = await _open_menu(dispatcher, fake_bot, user_id=owner)
        await _click(dispatcher, "m:c:l:1", user_id=owner, msg_id=msg_id)
        await _click(dispatcher, "m:c:i:0", user_id=owner, msg_id=msg_id)
        assert "Ops" in _last_text(fake_bot)

        # Переключить историю и подписку на треды
        await _click(dispatcher, "m:c:hist", user_id=owner, msg_id=msg_id)
        assert await history_enabled(session, chat.id) is False
        await _click(dispatcher, "m:c:thr:on", user_id=owner, msg_id=msg_id)

        # Вебхуки: создать, переключить, перегенерировать ключ, удалить
        await _click(dispatcher, "m:w:l:1", user_id=owner, msg_id=msg_id)
        await _click(dispatcher, "m:w:add", user_id=owner, msg_id=msg_id)
        assert await _send_input(dispatcher, fake_bot, "Alerts", user_id=owner) is True
        assert "Вебхук создан" in _last_text(fake_bot)

        wh = await session.scalar(sa.select(Webhook).where(Webhook.chat_id == chat.id))
        assert wh is not None

        await _click(dispatcher, "m:w:t", user_id=owner, msg_id=msg_id)
        await session.refresh(wh)
        assert wh.is_active is False

        await _click(dispatcher, "m:w:rg", user_id=owner, msg_id=msg_id)
        await _click(dispatcher, "m:w:rg:ok", user_id=owner, msg_id=msg_id)
        assert "Новый API-ключ" in _last_text(fake_bot)

        await _click(dispatcher, "m:w:del", user_id=owner, msg_id=msg_id)
        await _click(dispatcher, "m:w:del:ok", user_id=owner, msg_id=msg_id)
        assert (
            await session.scalar(sa.select(Webhook).where(Webhook.chat_id == chat.id))
            is None
        )

    async def test_chats_list_excludes_threads(
        self,
        dispatcher: Dispatcher,
        fake_bot: FakeBot,
        session: AsyncSession,
    ) -> None:
        owner = "owner@example.com"
        group = Chat(
            id="692352338@chat.agent", type=ChatType.GROUP, title="Тестовая группа"
        )
        known_thread = Chat(id="703109437@chat.agent", type=ChatType.GROUP, title=None)
        cached_thread = Chat(
            id="706253209@chat.agent",
            type=ChatType.GROUP,
            title=None,
            info_updated_at=datetime.datetime.now(datetime.UTC),
        )
        session.add_all([group, known_thread, cached_thread])
        session.add(
            Thread(
                thread_id="703109437@chat.agent",
                parent_chat_id="692352338@chat.agent",
                root_msg_id="1",
            )
        )
        await session.commit()

        msg_id = await _open_menu(dispatcher, fake_bot, user_id=owner)
        await _click(dispatcher, "m:c:l:1", user_id=owner, msg_id=msg_id)
        labels = [b["text"] for b in _last_buttons(fake_bot)]
        assert "Тестовая группа" in labels
        assert "703109437@chat.agent" not in labels
        assert "706253209@chat.agent" not in labels

    async def test_delete_expired_menu_sessions(self, session: AsyncSession) -> None:
        repo = MenuSessionRepository(session)
        row = await repo.create(chat_id="u1", user_id="u1", msg_id="m1")
        row.expires_at = datetime.datetime.now(datetime.UTC) - datetime.timedelta(
            minutes=5
        )
        await session.commit()

        removed = await repo.delete_expired()
        assert removed == 1
        assert await session.scalar(sa.select(MenuSession)) is None
