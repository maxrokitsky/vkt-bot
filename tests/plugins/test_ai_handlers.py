"""Команда ``/ai``, фоновый запуск и продолжение диалога."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

import pytest
from pydantic_ai.messages import ModelResponse, TextPart
from pydantic_ai.models.function import AgentInfo, FunctionModel

from vkteams_client.enums import ChatAction

from vkt_agent import AgentRunner
from vkt_ai import config as config_module
from vkt_ai import handlers as handlers_module
from vkt_ai import session as session_module
from vkt_ai.config import save_ai_config
from vkt_ai.events import install_events
from vkt_ai.handlers import AgentConversationHandler
from vkt_ai.models import AgentMessage, AgentSession, SessionStatus
from vkt_ai.repositories import AgentSessionRepository
from vkt_ai.session import SessionRequest, run_session
from vkt_ai.tools import registry

from tests.conftest import table_count
from tests.factories import create_chat_user, make_event

# Типы событий плагина регистрирует ``install()``; здесь приложение
# целиком не поднимается, поэтому регистрируем их сами.
install_events()

if TYPE_CHECKING:
    from sqlalchemy.ext.asyncio import AsyncSession

    from tests.conftest import FakeBot

CHAT = "681869378@chat.agent"
USER = "1234567890"
BOT_ID = "1011835311"


def answering(text: str = "Дежурный — Иван.") -> AgentRunner:
    """Раннер, который сразу отвечает текстом: сети в тестах нет.

    Стрим здесь обязателен: прогресс в чате переводит запрос в
    потоковый режим, и обычной ``FunctionModel`` этого мало.
    """

    def reply(messages: list[Any], info: AgentInfo) -> ModelResponse:  # noqa: ARG001
        return ModelResponse(parts=[TextPart(text)])

    async def stream(messages: list[Any], info: AgentInfo):  # noqa: ANN202, ARG001
        yield text

    return AgentRunner(
        FunctionModel(reply, stream_function=stream),
        registry=registry,
        instructions="Ты бот",
    )


@pytest.fixture
def asked(monkeypatch: pytest.MonkeyPatch) -> list[SessionRequest]:
    """Что хендлер поставил в очередь.

    Задача не выполняется: хендлер отвечает за решение — кому, о чём и
    продолжаем ли начатое, — а не за сессию. Выполнить её здесь и нельзя:
    тестовая сессия сидит на одном соединении с внешней транзакцией, и
    второй параллельный запрос по нему вешает тест.

    Заодно проверяется главное: ждать агента внутри хендлера нельзя — пока
    он думает, опрос событий стоит и бот молчит во всех чатах.
    """
    captured: list[SessionRequest] = []

    async def record(bot: Any, request: SessionRequest) -> None:  # noqa: ARG001
        captured.append(request)

    monkeypatch.setattr(handlers_module, "enqueue_session", record)
    return captured


@pytest.fixture
def enabled(monkeypatch: pytest.MonkeyPatch) -> None:
    """Агент настроен и включён."""
    base = config_module.get_ai_settings().model_copy(
        update={"enabled": True, "api_key": "test-key", "model": "test-model"}
    )
    monkeypatch.setattr(config_module, "get_ai_settings", lambda: base)


@pytest.fixture
def runner(monkeypatch: pytest.MonkeyPatch) -> AgentRunner:
    """Подменить агента отвечающей заглушкой."""
    stub = answering()
    monkeypatch.setattr(session_module, "get_runner", lambda config=None: stub)
    return stub


@pytest.mark.usefixtures("enabled", "runner")
class TestSession:
    """Фоновая сессия."""

    async def test_answers_with_a_message(
        self, session: AsyncSession, fake_bot: FakeBot
    ) -> None:
        await run_session(
            fake_bot,
            SessionRequest(chat_id=CHAT, user_id=USER, question="кто дежурный?"),
        )

        assert fake_bot.texts == ["Дежурный — Иван."]

    async def test_holds_the_typing_indicator(
        self, session: AsyncSession, fake_bot: FakeBot
    ) -> None:
        """Индикатор поднимается на время работы и гасится после."""
        await run_session(
            fake_bot,
            SessionRequest(chat_id=CHAT, user_id=USER, question="кто дежурный?"),
        )

        actions = [call.args[1:] for call in fake_bot.calls_of("send_actions")]
        assert actions[0] == (ChatAction.TYPING,)
        assert actions[-1] == ()

    async def test_writes_session_and_messages(
        self, session: AsyncSession, fake_bot: FakeBot
    ) -> None:
        await run_session(
            fake_bot,
            SessionRequest(chat_id=CHAT, user_id=USER, question="кто дежурный?"),
        )

        assert await table_count(session, AgentSession) == 1
        assert await table_count(session, AgentMessage) > 0
        row = (await AgentSessionRepository(session).list())[0]
        assert row.status is SessionStatus.DONE
        assert row.tokens_in > 0

    async def test_creates_chat_user_for_unknown_author(
        self, session: AsyncSession, fake_bot: FakeBot
    ) -> None:
        """Внешний ключ на ``chat_users``: строку заводим сами."""
        from vkt_bot.core.repositories.user import ChatUserRepository

        await run_session(
            fake_bot,
            SessionRequest(chat_id=CHAT, user_id="newbie@example.com", question="?"),
        )

        assert await ChatUserRepository(session).get_or_none("newbie@example.com")

    async def test_opens_thread_for_follow_ups(
        self, session: AsyncSession, fake_bot: FakeBot
    ) -> None:
        """Если в чате включены обсуждения, ответ уходит строго в тред под вопросом."""
        from vkteams_client.types import ThreadAddResponse

        fake_bot.results["threads_add"] = ThreadAddResponse(
            ok=True, threadId="999@chat.agent"
        )

        await run_session(
            fake_bot,
            SessionRequest(
                chat_id=CHAT,
                user_id=USER,
                question="?",
                question_msg_id="user-msg-42",
            ),
        )

        assert fake_bot.calls_of("threads_add")[0].kwargs["msg_id"] == "user-msg-42"
        send_call = fake_bot.calls_of("send_text")[0]
        assert send_call.kwargs["chat_id"] == "999@chat.agent"
        row = (await AgentSessionRepository(session).list())[0]
        assert row.thread_id == "999@chat.agent"
        assert row.anchor_msg_id == "user-msg-42"

    async def test_no_thread_inside_a_thread(
        self, session: AsyncSession, fake_bot: FakeBot
    ) -> None:
        """Вложенных обсуждений не бывает — вызывать ``threads/add`` незачем."""
        await run_session(
            fake_bot,
            SessionRequest(
                chat_id=CHAT, user_id=USER, question="?", chat_is_thread=True
            ),
        )

        assert fake_bot.calls_of("threads_add") == []

    async def test_failure_becomes_a_message(
        self,
        session: AsyncSession,
        fake_bot: FakeBot,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """Тишина вместо ответа — худший исход."""

        def boom(config: Any = None) -> AgentRunner:  # noqa: ARG001
            msg = "шлюз лёг"
            raise RuntimeError(msg)

        monkeypatch.setattr(session_module, "get_runner", boom)

        await run_session(
            fake_bot, SessionRequest(chat_id=CHAT, user_id=USER, question="?")
        )

        assert any("ошибка" in text for text in fake_bot.texts)


@pytest.fixture
def bot_dispatcher(fake_bot: FakeBot) -> Any:
    """Диспетчер, знающий, как зовут самого бота.

    Без ``info`` упоминание не с чем сравнивать: там лежат ``userId`` и
    ``nick``, которые бот узнаёт у API при старте.
    """
    from vkteams_client.types import GetSelfResponse
    from vkt_dispatcher import Dispatcher

    dispatcher = Dispatcher(bot=fake_bot)  # type: ignore[arg-type]
    dispatcher.info = GetSelfResponse(
        ok=True, firstName="Бот", nick="max_test_bot", userId=BOT_ID
    )
    return dispatcher


@pytest.mark.usefixtures("enabled", "runner", "session_factory")
class TestConversation:
    """Разговор без команды: продолжение в треде и обращение по упоминанию."""

    async def test_message_in_active_thread_continues(
        self,
        session: AsyncSession,
        bot_dispatcher: Any,
        asked: list[SessionRequest],
    ) -> None:
        await create_chat_user(session, USER)
        row = await AgentSessionRepository(session).create(
            {"chat_id": CHAT, "user_id": USER, "thread_id": "999@chat.agent"}
        )
        await session.commit()

        await AgentConversationHandler.handle(
            make_event("new_message", chat={"chatId": "999@chat.agent"}, text="а ещё?"),
            bot_dispatcher,
        )

        assert len(asked) == 1
        assert row.id is not None

    async def test_plain_message_elsewhere_is_ignored(
        self, bot_dispatcher: Any, fake_bot: FakeBot, asked: list[SessionRequest]
    ) -> None:
        await AgentConversationHandler.handle(make_event("new_message"), bot_dispatcher)

        assert asked == []
        assert fake_bot.calls == []

    async def test_mention_by_id_starts_a_session(
        self, bot_dispatcher: Any, fake_bot: FakeBot, asked: list[SessionRequest]
    ) -> None:
        """Команда — барьер: боту пишут как человеку, через `@`."""
        await AgentConversationHandler.handle(
            make_event("new_message", text=f"@[{BOT_ID}] кто дежурный?"),
            bot_dispatcher,
        )

        assert fake_bot.texts == []
        assert len(asked) == 1

    async def test_mention_by_nick_starts_a_session(
        self, bot_dispatcher: Any, asked: list[SessionRequest]
    ) -> None:
        """Ник печатают руками, не выбирая из списка — скобок тогда нет."""
        await AgentConversationHandler.handle(
            make_event("new_message", text="@max_test_bot, кто дежурный?"),
            bot_dispatcher,
        )

        assert len(asked) == 1

    async def test_mention_by_markup_starts_a_session(
        self, bot_dispatcher: Any, asked: list[SessionRequest]
    ) -> None:
        """Разметка `format.mention` не зависит от вида упоминания в тексте."""
        await AgentConversationHandler.handle(
            make_event(
                "new_message",
                text="Бот Ассистент, кто дежурный?",
                format={"mention": [{"offset": 0, "length": 13}]},
            ),
            bot_dispatcher,
        )

        assert len(asked) == 1
        assert asked[0].question == "кто дежурный?"

    async def test_mention_of_a_similar_nick_is_not_ours(
        self, bot_dispatcher: Any, asked: list[SessionRequest]
    ) -> None:
        """`@max_test_bot2` — сосед, а не мы."""
        await AgentConversationHandler.handle(
            make_event("new_message", text="@max_test_bot2 привет"), bot_dispatcher
        )

        assert asked == []

    async def test_mention_is_stripped_from_the_question(
        self, bot_dispatcher: Any, asked: list[SessionRequest]
    ) -> None:
        """Модель не должна разбираться, что значит `@[1011835311]`."""
        await AgentConversationHandler.handle(
            make_event("new_message", text=f"@[{BOT_ID}], кто дежурный?"),
            bot_dispatcher,
        )

        assert asked[0].question == "кто дежурный?"

    async def test_mention_without_a_question_shows_help(
        self, bot_dispatcher: Any, fake_bot: FakeBot, asked: list[SessionRequest]
    ) -> None:
        """Позвали и ничего не спросили — рассказываем, о чём можно."""
        await AgentConversationHandler.handle(
            make_event("new_message", text=f"@[{BOT_ID}]"), bot_dispatcher
        )

        assert "Спроси меня" in fake_bot.texts[0]
        assert asked == []

    async def test_commands_are_left_to_their_handlers(
        self,
        session: AsyncSession,
        bot_dispatcher: Any,
        asked: list[SessionRequest],
    ) -> None:
        """Команда внутри треда сессии — команда, а не реплика агенту."""
        await create_chat_user(session, USER)
        await AgentSessionRepository(session).create(
            {"chat_id": CHAT, "user_id": USER, "thread_id": "999@chat.agent"}
        )
        await session.commit()

        await AgentConversationHandler.handle(
            make_event("new_message", chat={"chatId": "999@chat.agent"}, text="/help"),
            bot_dispatcher,
        )

        assert asked == []

    async def test_other_bots_are_ignored(
        self, bot_dispatcher: Any, asked: list[SessionRequest]
    ) -> None:
        """Два бота, упомянувшие друг друга, переписывались бы вечно."""
        await AgentConversationHandler.handle(
            make_event("new_message_from_bot", text=f"@[{BOT_ID}] кто дежурный?"),
            bot_dispatcher,
        )

        assert asked == []

    async def test_private_chat_is_off_by_default(
        self, bot_dispatcher: Any, asked: list[SessionRequest]
    ) -> None:
        """Иначе каждая реплика в личке — оплаченный вызов модели."""
        await AgentConversationHandler.handle(
            make_event("new_message_private", text="просто вопрос"), bot_dispatcher
        )

        assert asked == []

    async def test_private_chat_when_enabled(
        self,
        session: AsyncSession,
        bot_dispatcher: Any,
        asked: list[SessionRequest],
    ) -> None:
        await save_ai_config(session, {"reply_in_private": True})
        await session.commit()

        await AgentConversationHandler.handle(
            make_event("new_message_private", text="просто вопрос"), bot_dispatcher
        )

        assert len(asked) == 1

    async def test_mention_ignored_when_agent_disabled(
        self,
        session: AsyncSession,
        bot_dispatcher: Any,
        asked: list[SessionRequest],
    ) -> None:
        """Выключенный агент молчит, а не отвечает «выключен» на каждый `@`."""
        await save_ai_config(session, {"enabled": False})
        await session.commit()

        await AgentConversationHandler.handle(
            make_event("new_message", text=f"@[{BOT_ID}] кто дежурный?"),
            bot_dispatcher,
        )

        assert asked == []


def reply_part(
    *,
    user_id: str = BOT_ID,
    first_name: str = "Бот",
    msg_id: str = "6752739791872001115",
    text: str = "Дежурный — Иван.",
) -> dict[str, Any]:
    """Часть ``reply``: кому отвечают и что процитировали."""
    sender: dict[str, Any] = {"firstName": first_name, "userId": user_id}
    if user_id == BOT_ID:
        sender["nick"] = "max_test_bot"
    else:
        sender["lastName"] = "Петров"
    return {
        "type": "reply",
        "payload": {
            "message": {"from": sender, "msgId": msg_id, "text": text},
        },
    }


@pytest.mark.usefixtures("enabled", "runner", "session_factory")
class TestReply:
    """Обращение ответом на сообщение.

    В живом чате `@` нужен, чтобы позвать издалека; на сказанное только
    что отвечают, а не окликают.
    """

    async def test_reply_to_the_bot_starts_a_session(
        self, bot_dispatcher: Any, fake_bot: FakeBot, asked: list[SessionRequest]
    ) -> None:
        await AgentConversationHandler.handle(
            make_event("new_message_reply"), bot_dispatcher
        )

        assert fake_bot.texts == []
        assert len(asked) == 1
        assert asked[0].question == "а откуда это?"

    async def test_quote_reaches_the_prompt(
        self, bot_dispatcher: Any, asked: list[SessionRequest]
    ) -> None:
        """Без цитаты «а откуда это?» для модели вопрос без предмета."""
        await AgentConversationHandler.handle(
            make_event("new_message_reply"), bot_dispatcher
        )

        assert asked[0].quoted == "Бот: Дежурный — Иван."

    async def test_reply_to_someone_else_is_ignored(
        self, bot_dispatcher: Any, asked: list[SessionRequest]
    ) -> None:
        """Люди отвечают друг другу; вмешиваться в это не наше дело."""
        await AgentConversationHandler.handle(
            make_event(
                "new_message_reply",
                parts=[reply_part(user_id="9876543210", first_name="Пётр")],
            ),
            bot_dispatcher,
        )

        assert asked == []

    async def test_reply_to_another_bot_is_not_ours(
        self, bot_dispatcher: Any, asked: list[SessionRequest]
    ) -> None:
        """Сверка по идентификатору, а не по типу отправителя."""
        await AgentConversationHandler.handle(
            make_event(
                "new_message_reply",
                parts=[reply_part(user_id="1099999999", first_name="Сосед")],
            ),
            bot_dispatcher,
        )

        assert asked == []

    async def test_mention_with_a_quote_carries_it(
        self, bot_dispatcher: Any, asked: list[SessionRequest]
    ) -> None:
        """«@бот, о чём это?» ответом на чужую реплику."""
        await AgentConversationHandler.handle(
            make_event(
                "new_message_reply",
                text=f"@[{BOT_ID}] о чём это?",
                parts=[
                    reply_part(
                        user_id="9876543210",
                        first_name="Пётр",
                        text="катим в пятницу",
                    )
                ],
            ),
            bot_dispatcher,
        )

        assert len(asked) == 1
        assert asked[0].question == "о чём это?"
        assert asked[0].quoted == "Пётр Петров: катим в пятницу"

    async def test_reply_to_the_anchor_continues_the_session(
        self,
        session: AsyncSession,
        bot_dispatcher: Any,
        asked: list[SessionRequest],
    ) -> None:
        """Ответ на ответ агента — продолжение, а не второй диалог.

        В личке обсуждений нет, и другого пути к начатому разговору не
        ведёт.
        """
        await create_chat_user(session, USER)
        row = await AgentSessionRepository(session).create(
            {
                "chat_id": CHAT,
                "user_id": USER,
                "anchor_msg_id": "6752739791872001115",
            }
        )
        await session.commit()

        await AgentConversationHandler.handle(
            make_event("new_message_reply"), bot_dispatcher
        )

        assert len(asked) == 1
        assert asked[0].session_id == row.id
        # Обсуждения нет — отвечаем туда же, где спросили.
        assert asked[0].chat_is_thread is False
        # Процитированное уже лежит в истории диалога.
        assert asked[0].quoted is None

    async def test_anchor_of_another_chat_is_not_ours(
        self,
        session: AsyncSession,
        bot_dispatcher: Any,
        asked: list[SessionRequest],
    ) -> None:
        """Идентификаторы сообщений сквозные, но разговор — чата."""
        await create_chat_user(session, USER)
        await AgentSessionRepository(session).create(
            {
                "chat_id": "999@chat.agent",
                "user_id": USER,
                "anchor_msg_id": "6752739791872001115",
            }
        )
        await session.commit()

        await AgentConversationHandler.handle(
            make_event("new_message_reply"), bot_dispatcher
        )

        assert len(asked) == 1
        assert asked[0].session_id is None

    async def test_can_be_switched_off(
        self,
        session: AsyncSession,
        bot_dispatcher: Any,
        asked: list[SessionRequest],
    ) -> None:
        """В чате с потоком уведомлений на них отвечают друг другу."""
        await save_ai_config(session, {"reply_on_reply": False})
        await session.commit()

        await AgentConversationHandler.handle(
            make_event("new_message_reply"), bot_dispatcher
        )

        assert asked == []

    async def test_bots_answering_the_bot_are_ignored(
        self, bot_dispatcher: Any, asked: list[SessionRequest]
    ) -> None:
        """Иначе два бота отвечали бы друг другу бесконечно."""
        await AgentConversationHandler.handle(
            make_event("new_message_from_bot", text="и правда?", parts=[reply_part()]),
            bot_dispatcher,
        )

        assert asked == []
