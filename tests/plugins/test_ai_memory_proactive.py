"""Тесты памяти агента, проактивного режима, контекста тредов и API настроек."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

import pytest
from pydantic_ai.messages import ModelResponse, TextPart
from pydantic_ai.models.function import AgentInfo, FunctionModel
from pydantic_ai.models.test import TestModel
from vkteams_client.types import GetSelfResponse, ThreadAddResponse

from vkt_agent import AgentRunner
from vkt_ai import config as config_module
from vkt_ai import handlers as handlers_module
from vkt_ai import proactive as proactive_module
from vkt_ai import session as session_module
from vkt_ai.config import load_ai_config, set_chat_proactive
from vkt_ai.context import build_context, load_memory_snapshot
from vkt_ai.handlers import AgentConversationHandler
from vkt_ai.memory import consolidate_chat_memory
from vkt_ai.proactive import ProactiveRequest, evaluate_proactive, reset_local_state
from vkt_ai.repositories import AgentMemoryRepository
from vkt_ai.tools import registry
from vkt_bot.core.repositories.message import MessageRepository
from vkt_bot.core.repositories.thread import ThreadRepository
from vkt_dispatcher import Dispatcher

from tests.factories import create_chat, make_event

if TYPE_CHECKING:
    from httpx import AsyncClient
    from sqlalchemy.ext.asyncio import AsyncSession

    from tests.conftest import FakeBot

CHAT = "681869378@chat.agent"
THREAD = "999111222@chat.agent"
USER = "1234567890"
BOT_ID = "1011835311"


@pytest.fixture(autouse=True)
def _reset_proactive_state() -> None:
    reset_local_state()


@pytest.fixture
def ai_enabled(monkeypatch: pytest.MonkeyPatch) -> None:
    base = config_module.get_ai_settings().model_copy(
        update={
            "enabled": True,
            "api_key": "test-key",
            "model": "test-model",
            "triage_model": "test-triage",
            "proactive_debounce_seconds": 0.0,
        }
    )
    monkeypatch.setattr(config_module, "get_ai_settings", lambda: base)


@pytest.fixture
def bot_dispatcher(fake_bot: FakeBot) -> Dispatcher:
    dispatcher = Dispatcher(bot=fake_bot)  # type: ignore[arg-type]
    dispatcher.info = GetSelfResponse(
        ok=True, firstName="Бот", nick="max_test_bot", userId=BOT_ID
    )
    return dispatcher


@pytest.mark.usefixtures("ai_enabled", "session_factory")
class TestMemoryUpdates:
    """Обновление памяти чата каждые 5 сообщений и исключение тредов."""

    async def test_triggers_memory_update_every_5_messages(
        self,
        session: AsyncSession,
        bot_dispatcher: Dispatcher,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        triggered: list[str] = []

        async def record(chat_id: str) -> None:
            triggered.append(chat_id)

        monkeypatch.setattr(handlers_module, "enqueue_memory_update", record)

        for idx in range(5):
            await AgentConversationHandler.handle(
                make_event("new_message", msgId=f"m{idx}", text=f"сообщение {idx}"),
                bot_dispatcher,
            )

        assert triggered == [CHAT]
        mem = await AgentMemoryRepository(session).get_chat(CHAT)
        assert mem is not None
        assert mem.pending_messages == 5

    async def test_threads_do_not_trigger_memory_updates(
        self,
        session: AsyncSession,
        bot_dispatcher: Dispatcher,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        await ThreadRepository(session).remember(
            thread_id=THREAD, parent_chat_id=CHAT, root_msg_id="root-1"
        )
        await session.commit()

        triggered: list[str] = []

        async def record(chat_id: str) -> None:
            triggered.append(chat_id)

        monkeypatch.setattr(handlers_module, "enqueue_memory_update", record)

        for idx in range(6):
            await AgentConversationHandler.handle(
                make_event(
                    "new_message",
                    chat={"chatId": THREAD},
                    msgId=f"tm{idx}",
                    text=f"в треде {idx}",
                ),
                bot_dispatcher,
            )

        assert triggered == []
        assert await AgentMemoryRepository(session).get_chat(THREAD) is None

    async def test_consolidate_chat_memory_updates_chat_and_global(
        self,
        session: AsyncSession,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        msg_repo = MessageRepository(session)
        for idx in range(5):
            await msg_repo.record(
                CHAT,
                f"m{idx}",
                user_id=USER,
                text=f"Проект Альфа релизим в среду {idx}",
            )
        await session.commit()

        from vkt_ai import agent as agent_module

        monkeypatch.setattr(
            agent_module,
            "get_memory_model",
            lambda config=None: TestModel(
                custom_output_args={
                    "chat_memory": "- Релиз проекта Альфа в среду",
                    "global_additions": ["Проект Альфа — основной продукт команды"],
                }
            ),
        )

        updated = await consolidate_chat_memory(CHAT)

        assert updated is True
        repo = AgentMemoryRepository(session)
        chat_mem = await repo.get_chat(CHAT)
        global_mem = await repo.get_global()
        assert chat_mem is not None
        assert "Альфа" in chat_mem.content
        assert chat_mem.pending_messages == 0
        assert global_mem is not None
        assert "Альфа" in global_mem.content


@pytest.mark.usefixtures("ai_enabled", "session_factory")
class TestThreadContextAndMemory:
    """Чтение обсуждения целиком + корневое сообщение + память родительского чата."""

    async def test_thread_reads_root_message_and_parent_memory(
        self, session: AsyncSession
    ) -> None:
        await ThreadRepository(session).remember(
            thread_id=THREAD, parent_chat_id=CHAT, root_msg_id="root-1"
        )
        msg_repo = MessageRepository(session)
        await msg_repo.record(CHAT, "root-1", user_id=USER, text="Кто проверит MR?")
        await msg_repo.record(THREAD, "t1", user_id=USER, text="Я посмотрю через час")
        await AgentMemoryRepository(session).upsert_chat(
            CHAT, "- Команда бэкенда отвечает за MR"
        )
        await AgentMemoryRepository(session).upsert_global("- Релизы по четвергам")
        await session.commit()

        ctx = await build_context(
            session, THREAD, limit=80, max_chars=16_000, is_thread=True
        )
        mem = await load_memory_snapshot(session, THREAD)

        assert ctx is not None
        assert "[корневое сообщение обсуждения]" in ctx
        assert "Кто проверит MR?" in ctx
        assert "Я посмотрю через час" in ctx
        assert mem.chat_memory == "- Команда бэкенда отвечает за MR"
        assert mem.global_memory == "- Релизы по четвергам"


@pytest.mark.usefixtures("ai_enabled", "session_factory")
class TestProactiveMode:
    """Проактивный режим: opt-in, короткие реплики, триаж и ответ в обсуждении."""

    async def test_short_reply_is_not_ignored_in_proactive_chat(
        self,
        session: AsyncSession,
        bot_dispatcher: Dispatcher,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        await set_chat_proactive(session, CHAT, enabled=True)
        await session.commit()

        queued: list[ProactiveRequest] = []

        async def record(req: ProactiveRequest) -> None:
            queued.append(req)

        monkeypatch.setattr(handlers_module, "enqueue_proactive_check", record)

        await AgentConversationHandler.handle(
            make_event("new_message", msgId="short-1", text="да"), bot_dispatcher
        )

        assert len(queued) == 1
        assert queued[0].trigger_msg_id == "short-1"

    async def test_proactive_replies_in_thread_when_triage_confident(
        self,
        session: AsyncSession,
        fake_bot: FakeBot,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        await set_chat_proactive(session, CHAT, enabled=True)
        await MessageRepository(session).record(
            CHAT, "msg-99", user_id=USER, text="А кто у нас дежурный?"
        )
        await session.commit()

        fake_bot.results["threads_add"] = ThreadAddResponse(ok=True, threadId=THREAD)
        monkeypatch.setattr(
            proactive_module,
            "get_triage_model",
            lambda config=None: TestModel(
                custom_output_args={
                    "should_reply": True,
                    "confidence": 0.92,
                    "target_msg_id": "msg-99",
                    "reason": "явный вопрос о дежурном",
                    "guidance": "подскажи дежурного",
                }
            ),
        )

        def reply(messages: list[Any], info: AgentInfo) -> ModelResponse:  # noqa: ARG001
            return ModelResponse(parts=[TextPart("Дежурный сегодня — Иван.")])

        stub = AgentRunner(
            FunctionModel(reply), registry=registry, instructions="Ты бот"
        )
        monkeypatch.setattr(
            session_module,
            "get_runner",
            lambda config=None, allow_mutations=True: stub,
        )

        await proactive_module.set_debounce_nonce(CHAT, "n1", 0.0)
        acted = await evaluate_proactive(
            fake_bot,
            ProactiveRequest(
                chat_id=CHAT,
                trigger_user_id=USER,
                trigger_msg_id="msg-99",
                nonce="n1",
            ),
        )

        assert acted is True
        send_call = fake_bot.calls_of("send_text")[0]
        assert send_call.kwargs["chat_id"] == THREAD
        assert send_call.kwargs["text"] == "Дежурный сегодня — Иван."


@pytest.mark.usefixtures("ai_enabled", "session_factory")
class TestAiWebPanelApi:
    """Эндпоинты настроек, памяти и проактивности в веб-панели."""

    async def test_settings_roundtrip_and_api_key_masking(
        self,
        client: AsyncClient,
        superuser: Any,
        user: Any,
        make_auth_headers: Any,
        session: AsyncSession,
    ) -> None:
        admin_headers = make_auth_headers(superuser.id)
        user_headers = make_auth_headers(user.id)

        # Обычному пользователю настройки недоступны.
        forbidden = await client.get("/api/ai/settings", headers=user_headers)
        assert forbidden.status_code == 403

        resp = await client.put(
            "/api/ai/settings",
            headers=admin_headers,
            json={
                "enabled": True,
                "model": "openai/gpt-4.1",
                "triage_model": "google/gemini-2.5-flash",
                "api_key": "sk-secret-123",
                "http_proxy": "http://proxy.local:8080",
                "memory_update_interval": 5,
            },
        )
        assert resp.status_code == 200
        body = resp.json()
        assert body["model"] == "openai/gpt-4.1"
        assert body["triage_model"] == "google/gemini-2.5-flash"
        assert body["http_proxy"] == "http://proxy.local:8080"
        assert body["api_key_set"] is True
        assert "api_key" not in body

        cfg = await load_ai_config(session)
        assert cfg.api_key == "sk-secret-123"
        assert cfg.http_proxy == "http://proxy.local:8080"
        assert cfg.model == "openai/gpt-4.1"

        # Невалидная схема прокси отклоняется на уровне валидации.
        bad_proxy = await client.put(
            "/api/ai/settings",
            headers=admin_headers,
            json={"http_proxy": "ftp://proxy.local:21"},
        )
        assert bad_proxy.status_code == 422

        # Очистка прокси пустой строкой отключает его.
        cleared = await client.put(
            "/api/ai/settings",
            headers=admin_headers,
            json={"http_proxy": ""},
        )
        assert cleared.status_code == 200
        assert cleared.json()["http_proxy"] == ""
        assert (await load_ai_config(session)).http_proxy == ""

        # Проверка новых полей: промпты, генерация, модели, память.
        resp2 = await client.put(
            "/api/ai/settings",
            headers=admin_headers,
            json={
                "memory_model": "openai/gpt-4.1-nano",
                "custom_system_prompt": "Отвечай кратко на ты",
                "proactive_instructions": "Помогай с релизами",
                "max_output_tokens": 512,
                "temperature": 0.4,
                "memory_enabled": False,
                "global_memory_auto_update": False,
            },
        )
        assert resp2.status_code == 200
        body2 = resp2.json()
        assert body2["memory_model"] == "openai/gpt-4.1-nano"
        assert body2["custom_system_prompt"] == "Отвечай кратко на ты"
        assert body2["proactive_instructions"] == "Помогай с релизами"
        assert body2["max_output_tokens"] == 512
        assert body2["temperature"] == 0.4
        assert body2["memory_enabled"] is False
        assert body2["global_memory_auto_update"] is False

        # Поштучное отключение и включение инструментов.
        tools_before = await client.get("/api/ai/tools", headers=admin_headers)
        assert tools_before.status_code == 200
        assert len(tools_before.json()) == 16

        toggle_off = await client.put(
            "/api/ai/tools/recent_events",
            headers=admin_headers,
            json={"enabled": False},
        )
        assert toggle_off.status_code == 200
        assert toggle_off.json()["enabled"] is False

        cfg2 = await load_ai_config(session)
        assert "recent_events" in cfg2.disabled_tools
        all_names = tuple(spec.name for spec in registry.specs())
        assert "recent_events" not in cfg2.enabled_tool_names(all_names)
        assert "chat_messages" in cfg2.enabled_tool_names(all_names)

        # Сброс temperature обратно в None.
        resp3 = await client.put(
            "/api/ai/settings",
            headers=admin_headers,
            json={"temperature": None},
        )
        assert resp3.status_code == 200
        assert resp3.json()["temperature"] is None

    async def test_connection_test_endpoint(
        self,
        client: AsyncClient,
        superuser: Any,
        make_auth_headers: Any,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        from vkt_ai import api as api_module

        received: list[dict[str, Any]] = []

        async def fake_test(**kwargs: Any) -> tuple[bool, int, str | None, str | None]:
            received.append(kwargs)
            assert kwargs["model"] == "test-model"
            return True, 42, "ok", None

        monkeypatch.setattr(api_module, "test_model_connection", fake_test)
        admin_headers = make_auth_headers(superuser.id)

        resp = await client.post(
            "/api/ai/settings/test",
            headers=admin_headers,
            json={},
        )
        assert resp.status_code == 200
        assert resp.json() == {
            "ok": True,
            "model": "test-model",
            "latency_ms": 42,
            "reply": "ok",
            "error": None,
        }
        assert received[-1]["http_proxy"] == ""

        # Смена прокси без передачи API-ключа не должна утекать сохранённым ключом.
        blocked = await client.post(
            "/api/ai/settings/test",
            headers=admin_headers,
            json={"http_proxy": "http://untrusted-proxy:8080"},
        )
        assert blocked.status_code == 200
        assert blocked.json()["ok"] is False
        assert "прокси" in (blocked.json()["error"] or "")

        # С явно переданным API-ключом проверка с новым прокси выполняется.
        allowed = await client.post(
            "/api/ai/settings/test",
            headers=admin_headers,
            json={
                "api_key": "sk-override",
                "http_proxy": "http://proxy.local:8080",
            },
        )
        assert allowed.status_code == 200
        assert allowed.json()["ok"] is True
        assert received[-1]["http_proxy"] == "http://proxy.local:8080"

    async def test_list_models_endpoint(
        self,
        client: AsyncClient,
        superuser: Any,
        make_auth_headers: Any,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        from vkt_ai import api as api_module

        received: list[dict[str, Any]] = []

        async def fake_fetch(**kwargs: Any) -> tuple[list[dict[str, Any]], str | None]:
            received.append(kwargs)
            return [
                {
                    "id": "google/gemini-2.5-flash",
                    "name": "Google: Gemini 2.5 Flash",
                    "context_length": 1_000_000,
                    "prompt_price_per_m": 0.15,
                    "completion_price_per_m": 0.6,
                }
            ], None

        monkeypatch.setattr(api_module, "fetch_available_models", fake_fetch)
        admin_headers = make_auth_headers(superuser.id)

        await client.put(
            "/api/ai/settings",
            headers=admin_headers,
            json={"http_proxy": "http://models-proxy:3128"},
        )

        resp = await client.get("/api/ai/models", headers=admin_headers)
        assert resp.status_code == 200
        body = resp.json()
        assert body["error"] is None
        assert body["items"][0]["id"] == "google/gemini-2.5-flash"
        assert received[-1]["http_proxy"] == "http://models-proxy:3128"

    async def test_memories_and_proactive_endpoints(
        self,
        client: AsyncClient,
        superuser: Any,
        make_auth_headers: Any,
        session: AsyncSession,
    ) -> None:
        admin_headers = make_auth_headers(superuser.id)
        await create_chat(session, CHAT, title="Команда разработки")
        await session.commit()

        r_glob = await client.put(
            "/api/ai/memories/global",
            headers=admin_headers,
            json={"content": "- Общий факт"},
        )
        assert r_glob.status_code == 200
        assert r_glob.json()["content"] == "- Общий факт"

        r_chat = await client.put(
            f"/api/ai/memories/chats/{CHAT}",
            headers=admin_headers,
            json={"content": "- Факт чата", "static_context": "Чат команды бэкенда"},
        )
        assert r_chat.status_code == 200
        assert r_chat.json()["chat_title"] == "Команда разработки"
        assert r_chat.json()["static_context"] == "Чат команды бэкенда"

        r_pro = await client.put(
            f"/api/ai/proactive/chats/{CHAT}",
            headers=admin_headers,
            json={"enabled": True},
        )
        assert r_pro.status_code == 200
        assert r_pro.json()["proactive_enabled"] is True
        assert r_pro.json()["static_context"] == "Чат команды бэкенда"

        r_list = await client.get("/api/ai/proactive", headers=admin_headers)
        assert r_list.status_code == 200
        assert any(
            row["chat_id"] == CHAT
            and row["proactive_enabled"] is True
            and row["static_context"] == "Чат команды бэкенда"
            for row in r_list.json()
        )

        # Очистка динамической памяти НЕ трогает статический контекст.
        r_del = await client.delete(
            f"/api/ai/memories/chats/{CHAT}", headers=admin_headers
        )
        assert r_del.status_code == 204
        mem = await AgentMemoryRepository(session).get_chat(CHAT)
        assert mem is not None
        assert mem.content == ""
        assert mem.static_context == "Чат команды бэкенда"
