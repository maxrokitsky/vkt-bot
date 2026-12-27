"""Тесты активных (мутирующих) инструментов ИИ-агента и их прав доступа."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from pydantic_ai.messages import ModelResponse, ToolCallPart
from pydantic_ai.models.function import AgentInfo, FunctionModel

from vkt_agent import AgentActor, AgentDeps, AgentRunner, Policy
from vkt_ai.repositories import AgentMemoryRepository
from vkt_ai.tools import registry
from vkt_bot.core.models.role import Role, RoleAssignment, RoleManager
from vkt_bot.core.repositories.thread import ThreadRepository

from tests.factories import create_chat_user, create_role

if TYPE_CHECKING:
    from sqlalchemy.ext.asyncio import AsyncSession

    from tests.conftest import FakeBot

CHAT = "681869378@chat.agent"
THREAD = "999111222@chat.agent"


def _runner_calling(tool_name: str, args: dict[str, Any]) -> AgentRunner:
    """Раннер, вызывающий один инструмент и возвращающий его ответ текстом."""

    def step(messages: list[Any], info: AgentInfo) -> ModelResponse:  # noqa: ARG001
        if len(messages) == 1:
            return ModelResponse(parts=[ToolCallPart(tool_name=tool_name, args=args)])
        tool_result = messages[-1].parts[0].content
        from pydantic_ai.messages import TextPart

        return ModelResponse(parts=[TextPart(str(tool_result))])

    return AgentRunner(
        FunctionModel(step),
        registry=registry,
        instructions="Ты бот",
        policy=Policy(auto_approve_mutations=True),
    )


def _deps(
    session: AsyncSession,
    fake_bot: FakeBot,
    *,
    user_id: str = "u1",
    is_admin: bool = False,
    chat_id: str = CHAT,
) -> AgentDeps:
    return AgentDeps(
        session=session,
        actor=AgentActor(user_id=user_id, display_name="Тест", is_admin=is_admin),
        chat_id=chat_id,
        bot=fake_bot,
    )


class TestRoleActionTools:
    """Назначение, снятие и создание ролей через инструменты агента."""

    async def test_admin_can_create_assign_and_revoke_role(
        self, session: AsyncSession, fake_bot: FakeBot
    ) -> None:
        await create_chat_user(session, "admin1", is_superuser=True)
        await create_chat_user(session, "target1")
        await session.commit()

        deps = _deps(session, fake_bot, user_id="admin1", is_admin=True)

        res_create = await _runner_calling("create_role", {"name": "devops"}).run(
            deps, "создай роль"
        )
        assert "Создана новая роль «devops»" in res_create.output

        res_assign = await _runner_calling(
            "assign_role", {"user_id": "target1", "role": "devops"}
        ).run(deps, "назначь")
        assert "Назначена роль «devops»" in res_assign.output

        # Пустой user_id — назначение и снятие роли самому себе.
        res_self_assign = await _runner_calling("assign_role", {"role": "devops"}).run(
            deps, "добавь меня"
        )
        assert "Назначена роль «devops»" in res_self_assign.output
        assert "admin1" in res_self_assign.output

        res_self_revoke = await _runner_calling("revoke_role", {"role": "devops"}).run(
            deps, "убери у меня"
        )
        assert "снята" in res_self_revoke.output
        assert "admin1" in res_self_revoke.output

        # Боту роль назначить нельзя.
        await create_chat_user(session, "1011835311", is_bot=True)
        await session.commit()
        res_bot = await _runner_calling(
            "assign_role", {"user_id": "1011835311", "role": "devops"}
        ).run(deps, "назначь боту")
        assert "бот" in res_bot.output.lower()

        res_revoke = await _runner_calling(
            "revoke_role", {"user_id": "target1", "role": "devops"}
        ).run(deps, "сними")
        assert "снята" in res_revoke.output

    async def test_parallel_mutating_tool_calls_do_not_collide_on_session(
        self, session: AsyncSession, fake_bot: FakeBot
    ) -> None:
        """Два параллельных вызова инструментов в одном ходе модели не роняют AsyncSession."""
        from pydantic_ai.messages import TextPart

        await create_chat_user(session, "admin1", is_superuser=True)
        await create_chat_user(session, "u2")
        await create_role(session, "qa")
        await create_role(session, "dev")
        await session.commit()

        def parallel_step(messages: list[Any], info: AgentInfo) -> ModelResponse:  # noqa: ARG001
            if len(messages) == 1:
                return ModelResponse(
                    parts=[
                        ToolCallPart(
                            tool_name="assign_role",
                            args={"user_id": "u2", "role": "qa"},
                        ),
                        ToolCallPart(
                            tool_name="assign_role",
                            args={"user_id": "u2", "role": "dev"},
                        ),
                    ]
                )
            return ModelResponse(parts=[TextPart("Готово")])

        runner = AgentRunner(
            FunctionModel(parallel_step),
            registry=registry,
            instructions="Ты бот",
            policy=Policy(auto_approve_mutations=True),
        )
        deps = _deps(session, fake_bot, user_id="admin1", is_admin=True)
        res = await runner.run(deps, "назначь qa и dev")
        assert res.ok
        assert res.output == "Готово"

    async def test_role_manager_can_assign_managed_role(
        self, session: AsyncSession, fake_bot: FakeBot
    ) -> None:
        await create_chat_user(session, "mgr1")
        await create_chat_user(session, "target2")
        role = await create_role(session, "qa")
        session.add(RoleManager(role_id=role.id, user_id="mgr1"))
        await session.commit()

        deps = _deps(session, fake_bot, user_id="mgr1", is_admin=False)
        res = await _runner_calling(
            "assign_role", {"user_id": "target2", "role": "qa"}
        ).run(deps, "назначь qa")
        assert "Назначена роль «qa»" in res.output

        # А чужую роль менеджер назначать не может.
        await create_role(session, "backend")
        await session.commit()
        res_denied = await _runner_calling(
            "assign_role", {"user_id": "target2", "role": "backend"}
        ).run(deps, "назначь backend")
        assert "Нет прав" in res_denied.output

    async def test_non_admin_cannot_create_role(
        self, session: AsyncSession, fake_bot: FakeBot
    ) -> None:
        deps = _deps(session, fake_bot, user_id="regular", is_admin=False)
        res = await _runner_calling("create_role", {"name": "secret"}).run(
            deps, "создай роль"
        )
        assert "только администраторам" in res.output
        assert await session.get(Role, None) is None

    async def test_botowner_cannot_be_assigned(
        self, session: AsyncSession, fake_bot: FakeBot
    ) -> None:
        await create_chat_user(session, "admin1", is_superuser=True)
        await create_role(session, "botowner")
        await session.commit()

        deps = _deps(session, fake_bot, user_id="admin1", is_admin=True)
        res = await _runner_calling(
            "assign_role", {"user_id": "admin1", "role": "botowner"}
        ).run(deps, "назначь botowner")
        assert "системная" in res.output
        assert (
            await session.scalar(
                RoleAssignment.__table__.select().where(
                    RoleAssignment.user_id == "admin1"
                )
            )
            is None
        )


class TestMemoryAndMessageTools:
    """Запоминание фактов и отправка сообщений."""

    async def test_remember_fact_in_thread_updates_parent_and_keeps_static(
        self, session: AsyncSession, fake_bot: FakeBot
    ) -> None:
        await ThreadRepository(session).remember(
            thread_id=THREAD, parent_chat_id=CHAT, root_msg_id="r1"
        )
        await AgentMemoryRepository(session).upsert_chat(
            CHAT, "- Старый факт", static_context="Постоянное правило"
        )
        await session.commit()

        deps = _deps(session, fake_bot, user_id="u1", is_admin=False, chat_id=THREAD)
        res = await _runner_calling(
            "remember_fact", {"fact": "Релиз перенесли на пятницу"}
        ).run(deps, "запомни")

        assert "Запомнил в память чата" in res.output
        mem = await AgentMemoryRepository(session).get_chat(CHAT)
        assert mem is not None
        assert "Релиз перенесли на пятницу" in mem.content
        assert mem.static_context == "Постоянное правило"

    async def test_send_chat_message_admin_only(
        self, session: AsyncSession, fake_bot: FakeBot
    ) -> None:
        non_admin = _deps(session, fake_bot, user_id="u1", is_admin=False)
        res_denied = await _runner_calling(
            "send_chat_message", {"chat_id": CHAT, "text": "привет"}
        ).run(non_admin, "отправь")
        assert "только администраторам" in res_denied.output
        assert fake_bot.calls_of("send_text") == []

        admin = _deps(session, fake_bot, user_id="admin1", is_admin=True)
        res_ok = await _runner_calling(
            "send_chat_message", {"chat_id": CHAT, "text": "**Деплой** в 19:00"}
        ).run(admin, "отправь")
        assert "Сообщение отправлено" in res_ok.output
        sent = fake_bot.calls_of("send_text")[0]
        assert sent.kwargs["chat_id"] == CHAT
        assert sent.kwargs["text"] == "<b>Деплой</b> в 19:00"
        assert sent.kwargs["parse_mode"] == "HTML"
