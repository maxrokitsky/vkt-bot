"""Подписка на обсуждения командой ``/subscribethreads``."""

from __future__ import annotations

from typing import TYPE_CHECKING

from vkteams_client.types import Response, ThreadAddResponse

from vkt_bot.core.constants import THREADS_AUTOSUBSCRIBE_SETTING
from vkt_bot.core.handlers.threads import EnsureThreadHandler, SubscribeThreadsHandler
from vkt_bot.core.repositories.bot_settings import BotSettingsRepository
from vkt_bot.core.repositories.thread import ThreadRepository

from tests.factories import make_event

if TYPE_CHECKING:
    from sqlalchemy.ext.asyncio import AsyncSession
    from vkt_dispatcher import Dispatcher
    from vkteams_client.types import Event

    from tests.conftest import FakeBot

CHAT_ID = "681869378@chat.agent"


def owner_message(text: str, owner_id: str) -> Event:
    """Сообщение от владельца бота (проходит ``AdminRequiredMixin``)."""
    return make_event("new_message", text=text, **{"from": {"userId": owner_id}})


class TestSubscribeThreads:
    """``/subscribethreads``."""

    async def test_subscribes_including_existing_threads(
        self,
        dispatcher: Dispatcher,
        fake_bot: FakeBot,
        session_factory: object,
        owner_id: str,
    ) -> None:
        await SubscribeThreadsHandler.handle(
            owner_message("/subscribethreads", owner_id), dispatcher
        )

        (call,) = fake_bot.calls_of("threads_autosubscribe")
        assert call.kwargs["chat_id"] == CHAT_ID
        assert call.kwargs["enable"] is True
        assert call.kwargs["with_existing"] is True
        assert "подписался на обсуждения" in fake_bot.texts[-1]

    async def test_off_unsubscribes(
        self,
        dispatcher: Dispatcher,
        fake_bot: FakeBot,
        session_factory: object,
        owner_id: str,
    ) -> None:
        await SubscribeThreadsHandler.handle(
            owner_message("/subscribethreads off", owner_id), dispatcher
        )

        (call,) = fake_bot.calls_of("threads_autosubscribe")
        assert call.kwargs["enable"] is False
        assert "больше не подписываюсь" in fake_bot.texts[-1]

    async def test_off_with_extra_spaces(
        self,
        dispatcher: Dispatcher,
        fake_bot: FakeBot,
        session_factory: object,
        owner_id: str,
    ) -> None:
        """Лишние пробелы не должны превращать отписку в подписку."""
        await SubscribeThreadsHandler.handle(
            owner_message("/subscribethreads   off", owner_id), dispatcher
        )

        (call,) = fake_bot.calls_of("threads_autosubscribe")
        assert call.kwargs["enable"] is False

    async def test_requires_admin(
        self, dispatcher: Dispatcher, fake_bot: FakeBot, session_factory: object
    ) -> None:
        await SubscribeThreadsHandler.handle(
            make_event("new_message", text="/subscribethreads"), dispatcher
        )

        assert fake_bot.calls_of("threads_autosubscribe") == []
        assert "нет доступа" in fake_bot.texts[-1]

    async def test_api_failure_is_reported(
        self,
        dispatcher: Dispatcher,
        fake_bot: FakeBot,
        session_factory: object,
        owner_id: str,
    ) -> None:
        fake_bot.results["threads_autosubscribe"] = Response(ok=False)

        await SubscribeThreadsHandler.handle(
            owner_message("/subscribethreads", owner_id), dispatcher
        )

        assert "не удалось" in fake_bot.texts[-1]

    async def test_api_error_is_reported(
        self,
        dispatcher: Dispatcher,
        fake_bot: FakeBot,
        session_factory: object,
        owner_id: str,
    ) -> None:
        fake_bot.errors["threads_autosubscribe"] = RuntimeError("нет связи")

        await SubscribeThreadsHandler.handle(
            owner_message("/subscribethreads", owner_id), dispatcher
        )

        assert "не удалось" in fake_bot.texts[-1]

    def test_matches_command(self, dispatcher: Dispatcher, owner_id: str) -> None:
        assert (
            SubscribeThreadsHandler.check(
                owner_message("/subscribethreads", owner_id), dispatcher
            )
            is True
        )

    def test_ignores_other_commands(
        self, dispatcher: Dispatcher, owner_id: str
    ) -> None:
        assert (
            SubscribeThreadsHandler.check(
                owner_message("/listroles", owner_id), dispatcher
            )
            is False
        )


class TestEnsureThreadHandler:
    """``EnsureThreadHandler``."""

    async def test_creates_and_remembers_thread_for_group_message(
        self,
        dispatcher: Dispatcher,
        fake_bot: FakeBot,
        session: AsyncSession,
    ) -> None:
        fake_bot.results["threads_add"] = ThreadAddResponse(
            ok=True, threadId="9999@chat.agent"
        )
        event = make_event("new_message", text="Привет")

        await EnsureThreadHandler.handle(event, dispatcher)

        (call,) = fake_bot.calls_of("threads_add")
        assert call.kwargs == {
            "chat_id": event.payload.chat.chatId,
            "msg_id": event.payload.msgId,
        }
        stored = await ThreadRepository(session).get_by_thread_id("9999@chat.agent")
        assert stored is not None
        assert stored.parent_chat_id == event.payload.chat.chatId
        assert stored.root_msg_id == event.payload.msgId

    async def test_skips_private_and_thread_messages(
        self,
        dispatcher: Dispatcher,
        fake_bot: FakeBot,
        session_factory: object,
    ) -> None:
        await EnsureThreadHandler.handle(
            make_event("new_message_private", text="личка"), dispatcher
        )
        await EnsureThreadHandler.handle(
            make_event("new_message_in_thread", text="в треде"), dispatcher
        )
        assert fake_bot.calls_of("threads_add") == []

    async def test_skips_when_autosubscribe_disabled(
        self,
        dispatcher: Dispatcher,
        fake_bot: FakeBot,
        session: AsyncSession,
    ) -> None:
        await BotSettingsRepository(session).set_value(
            THREADS_AUTOSUBSCRIBE_SETTING, "false"
        )
        await session.commit()

        await EnsureThreadHandler.handle(
            make_event("new_message", text="Привет"), dispatcher
        )
        assert fake_bot.calls_of("threads_add") == []
