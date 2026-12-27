"""Инструменты агента для создания, просмотра и отмены напоминаний."""

from __future__ import annotations

import datetime
from typing import Literal

from pydantic_ai import RunContext

from vkt_agent import AgentDeps
from vkt_bot.core.events import Actor
from vkt_bot.core.models.event import ActorType, EventSource
from vkt_bot.core.models.reminder import ReminderDeliveryMode, ReminderStatus
from vkt_bot.core.reminders import (
    ReminderError,
    cancel_reminder as cancel_reminder_service,
    create_reminder as create_reminder_service,
    format_local_time,
    get_bot_timezone,
    parse_remind_at,
)
from vkt_bot.core.repositories.reminder import ReminderRepository
from vkt_bot.core.repositories.role import RoleRepository
from vkt_bot.db.exceptions import NotFoundError

from . import registry


def _actor_of(deps: AgentDeps) -> Actor:
    return Actor(
        ActorType.USER,
        deps.actor.user_id,
        deps.actor.display_name or deps.actor.user_id,
    )


@registry.tool(mutates=True)
async def create_reminder(
    ctx: RunContext[AgentDeps],
    text: str | None = None,
    remind_at_iso: str | None = None,
    delay_minutes: int | None = None,
    mention_user_ids: list[str] | None = None,
    mention_roles: list[str] | None = None,
    target: Literal["here", "dm"] = "here",
    context_summary: str | None = None,
    recurrence_cron: str | None = None,
    recurrence_label: str | None = None,
    recurrence_end_iso: str | None = None,
) -> str:
    """Создать разовое или повторяющееся напоминание.

    Args:
        text: Суть напоминания (о чём нужно напомнить). Опционально — можно не
            передавать, если пользователь попросил просто напомнить без указания
            конкретной темы.
        remind_at_iso: Дата и время первого срабатывания в ISO-8601 (например
            ``2026-12-28T17:00:00`` в часовом поясе бота). Можно не передавать,
            если задан ``delay_minutes`` или ``recurrence_cron``.
        delay_minutes: Через сколько минут напомнить (целое число >= 1).
            Предпочтительно для относительных запросов («через 1 минуту»,
            «через 15 минут», «через 2 часа») — тогда ``remind_at_iso`` не нужен.
        mention_user_ids: Список ``user_id`` пользователей, которых нужно упомянуть.
            Если не указаны ни пользователи, ни роли — упоминается автор просьбы.
        mention_roles: Названия ролей (без ``#``), участников которых нужно
            упомянуть в момент срабатывания (например ``["backend", "oncall"]``).
        target: ``"here"`` — отправить в текущий чат/обсуждение; ``"dm"`` — в
            личные сообщения автору просьбы.
        context_summary: Краткий контекст из обсуждения (1–2 предложения), чтобы
            в момент срабатывания бот помнил детали.
        recurrence_cron: 5-польный cron в часовом поясе бота для повторяющегося
            напоминания (например ``"0 10 * * 1-5"`` — по будням в 10:00).
            Не чаще раза в 15 минут.
        recurrence_label: Короткое описание расписания для человека
            (например «По будням в 10:00»).
        recurrence_end_iso: Опциональная дата окончания повторов в ISO-8601.
    """
    deps = ctx.deps
    db = deps.session
    tz = await get_bot_timezone(db)

    target_chat_id = deps.actor.user_id if target == "dm" else deps.chat_id

    role_ids: list[str] = []
    role_names: list[str] = []
    if mention_roles:
        role_repo = RoleRepository(db)
        for raw_name in mention_roles:
            cleaned = raw_name.strip().lstrip("#").strip()
            if not cleaned:
                continue
            try:
                role_obj = await role_repo.get_by_name(cleaned)
            except NotFoundError:
                return (
                    f"Роль «{cleaned}» не найдена. Проверь название через список ролей."
                )
            rid_str = str(role_obj.id)
            if rid_str not in role_ids:
                role_ids.append(rid_str)
                role_names.append(role_obj.name)

    try:
        if delay_minutes is not None:
            if delay_minutes < 1:
                return "Задержка должна быть не меньше 1 минуты."
            remind_at = datetime.datetime.now(datetime.UTC) + datetime.timedelta(
                minutes=delay_minutes
            )
        else:
            remind_at = parse_remind_at(remind_at_iso, tz) if remind_at_iso else None
        recurrence_end_at = (
            parse_remind_at(recurrence_end_iso, tz) if recurrence_end_iso else None
        )
        reminder = await create_reminder_service(
            db,
            chat_id=target_chat_id,
            created_by=deps.actor.user_id,
            text=text,
            remind_at=remind_at,
            mention_user_ids=mention_user_ids,
            mention_role_ids=role_ids,
            context_summary=context_summary,
            recurrence_cron=recurrence_cron,
            recurrence_label=recurrence_label,
            recurrence_end_at=recurrence_end_at,
            delivery_mode=ReminderDeliveryMode.AGENT,
            actor=_actor_of(deps),
            source=EventSource.BOT,
        )
    except ReminderError as exc:
        return str(exc)

    when = format_local_time(reminder.remind_at, tz)
    parts = [f"Напоминание #{reminder.id} создано на {when}."]
    if reminder.recurrence_cron:
        label = reminder.recurrence_label or reminder.recurrence_cron
        parts.append(f"Повтор: {label}.")
    if role_names:
        parts.append("Роли: " + ", ".join(f"#{name}" for name in role_names) + ".")
    if target == "dm":
        parts.append("Придёт в личные сообщения.")
    return " ".join(parts)


@registry.tool
async def list_reminders(
    ctx: RunContext[AgentDeps],
    scope: Literal["mine", "chat"] = "mine",
) -> str:
    """Показать активные напоминания пользователя или текущего чата.

    Args:
        scope: ``"mine"`` — напоминания, созданные пользователем или с его
            упоминанием; ``"chat"`` — активные напоминания в текущем чате.
    """
    deps = ctx.deps
    db = deps.session
    tz = await get_bot_timezone(db)
    repo = ReminderRepository(db)

    if scope == "chat":
        rows = await repo.list_active_for_scope(chat_id=deps.chat_id, limit=20)
    else:
        rows = await repo.list_active_for_scope(user_id=deps.actor.user_id, limit=20)

    if not rows:
        return (
            "В этом чате нет активных напоминаний."
            if scope == "chat"
            else "У тебя нет активных напоминаний."
        )

    lines: list[str] = []
    for row in rows:
        when = format_local_time(row.remind_at, tz)
        status_note = " [пауза]" if row.status == ReminderStatus.PAUSED else ""
        rec_note = (
            f" (повтор: {row.recurrence_label or row.recurrence_cron})"
            if row.recurrence_cron
            else ""
        )
        body = (row.text or row.context_summary or "(без текста)")[:140]
        lines.append(f"#{row.id} — {when}{rec_note}{status_note}: {body}")
    return "\n".join(lines)


@registry.tool(mutates=True)
async def cancel_reminder(ctx: RunContext[AgentDeps], reminder_id: int) -> str:
    """Отменить активное напоминание по его номеру ``#id``.

    Обычный пользователь может отменить только созданное им напоминание,
    администратор — любое.

    Args:
        reminder_id: Числовой ID напоминания.
    """
    deps = ctx.deps
    db = deps.session
    repo = ReminderRepository(db)
    reminder = await repo.get_or_none(reminder_id)
    if reminder is None:
        return f"Напоминание #{reminder_id} не найдено."

    if not deps.actor.is_admin and reminder.created_by != deps.actor.user_id:
        return "Отменить чужое напоминание может только его автор или администратор."

    try:
        await cancel_reminder_service(
            db,
            reminder,
            cancelled_by=deps.actor.user_id,
            actor=_actor_of(deps),
            source=EventSource.BOT,
        )
    except ReminderError as exc:
        return str(exc)
    return f"Напоминание #{reminder.id} отменено."
