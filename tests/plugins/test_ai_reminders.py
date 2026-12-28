from __future__ import annotations

import datetime
from types import SimpleNamespace
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from vkt_agent import AgentActor, AgentDeps
from vkt_bot.core.models.role import Role
from vkt_bot.core.repositories.reminder import ReminderRepository
from vkt_ai.prompts import build_prompt
from vkt_ai.reminder_delivery import _is_truncated
from vkt_ai.tools.reminders import cancel_reminder, create_reminder, list_reminders


def _ctx(
    session: AsyncSession,
    *,
    user_id: str = "u1@example.com",
    chat_id: str = "grp@chat.agent",
    is_admin: bool = False,
) -> Any:
    deps = AgentDeps(
        session=session,
        actor=AgentActor(user_id=user_id, display_name="Иван", is_admin=is_admin),
        chat_id=chat_id,
    )
    return SimpleNamespace(deps=deps)


def test_build_prompt_includes_current_time() -> None:
    prompt = build_prompt(
        "напомни завтра в 17:00",
        history=None,
        actor="Иван (id: u1@example.com)",
        current_time="2026-12-27 18:40 (воскресенье), часовой пояс: Europe/Moscow",
    )
    assert "Текущее время: 2026-12-27 18:40" in prompt
    assert "Спрашивающий: Иван" in prompt


async def test_ai_reminder_tools_create_list_cancel_and_roles(
    session: AsyncSession,
) -> None:
    role = Role(name="devops")
    session.add(role)
    await session.flush()

    tomorrow = (
        datetime.datetime.now(datetime.UTC) + datetime.timedelta(days=1)
    ).strftime("%Y-%m-%dT17:00:00")

    ctx = _ctx(session)
    created_msg = await create_reminder(
        ctx,
        text="Проверить бэкапы",
        remind_at_iso=tomorrow,
        mention_roles=["#devops"],
        recurrence_cron="0 17 * * 1",
        recurrence_label="По понедельникам в 17:00",
    )
    assert "создано" in created_msg
    assert "#devops" in created_msg

    # Несуществующая роль возвращает понятный отказ без исключения
    bad_role_msg = await create_reminder(
        ctx,
        text="Тест",
        remind_at_iso=tomorrow,
        mention_roles=["ghost_role"],
    )
    assert "не найдена" in bad_role_msg

    listed = await list_reminders(ctx, scope="chat")
    assert "Проверить бэкапы" in listed

    rows = await ReminderRepository(session).list_active_for_scope(
        chat_id="grp@chat.agent"
    )
    assert len(rows) == 1
    rem_id = rows[0].id

    # Чужой пользователь без прав админа не может отменить
    other_ctx = _ctx(session, user_id="other@example.com", is_admin=False)
    denied = await cancel_reminder(other_ctx, rem_id)
    assert "только его автор" in denied

    # Автор может отменить
    cancelled = await cancel_reminder(ctx, rem_id)
    assert "отменено" in cancelled

    # Напоминание без сути создаётся и отображается в списке (включая через delay_minutes)
    empty_msg = await create_reminder(ctx, delay_minutes=5)
    assert "создано" in empty_msg
    listed_empty = await list_reminders(ctx, scope="chat")
    assert "(без текста)" in listed_empty

    bad_delay = await create_reminder(ctx, delay_minutes=0)
    assert "не меньше 1 минуты" in bad_delay


def test_is_truncated_detects_length_and_unclosed_mention() -> None:
    ok_res = SimpleNamespace(
        new_messages=lambda: [SimpleNamespace(finish_reason="stop")]
    )
    assert _is_truncated(ok_res, "⏰ @[user@example.com] Пора проверить") is False
    assert _is_truncated(ok_res, "⏰ @[user@example") is True

    len_res = SimpleNamespace(
        new_messages=lambda: [SimpleNamespace(finish_reason="length")]
    )
    assert _is_truncated(len_res, "⏰ @[user@example.com] Пора") is True
