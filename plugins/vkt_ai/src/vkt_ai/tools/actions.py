"""Активные (мутирующие) инструменты агента: роли, память и отправка сообщений.

Права проверяются внутри каждого инструмента по ``ctx.deps.actor`` (плюс
``admin_only=True`` на уровне политики ``vkt_agent``). Все изменения
фиксируются в журнале событий.
"""

from __future__ import annotations

import sqlalchemy as sa
from pydantic_ai import RunContext

from vkt_agent import AgentDeps
from vkt_bot.core.events import Actor, EventType, emit
from vkt_bot.core.models.event import ActorType, EntityType
from vkt_bot.core.models.role import RoleAssignment
from vkt_bot.core.repositories.role import (
    CreateRoleAssignmentSchema,
    CreateRoleSchema,
    RoleAssignmentRepository,
    RoleRepository,
)
from vkt_bot.core.repositories.user import ChatUserRepository
from vkt_bot.core.roles import can_manage_role, is_bot_user, is_unassignable_role
from vkt_bot.db.exceptions import NotFoundError

from .. import events as ai_events
from ..config import load_ai_config
from ..formatting import markdown_to_html
from ..repositories import AgentMemoryRepository
from . import registry


def _actor_of(deps: AgentDeps) -> Actor:
    return Actor(
        ActorType.USER,
        deps.actor.user_id,
        deps.actor.display_name or deps.actor.user_id,
    )


def _clean_role_name(raw: str) -> str:
    return raw.strip().lstrip("#").strip()


@registry.tool(mutates=True)
async def assign_role(ctx: RunContext[AgentDeps], role: str, user_id: str = "") -> str:
    """Назначить роль пользователю.

    Доступно администраторам бота и менеджерам указанной роли. Ботам роли не
    назначаются.

    Args:
        role: Название роли (без `#`).
        user_id: Идентификатор пользователя VK Teams; пусто — назначить самому
            спрашивающему («добавь меня в роль»).
    """
    deps = ctx.deps
    db = deps.session
    target_user = user_id.strip() or deps.actor.user_id
    role_name = _clean_role_name(role)
    if not target_user or not role_name:
        return "Нужно указать название роли."

    if is_unassignable_role(role_name):
        return f"Роль «{role_name}» системная, назначать её нельзя."

    if await is_bot_user(db, target_user):
        return f"Пользователю {target_user} нельзя назначить роль: это бот."

    role_repo = RoleRepository(db)
    try:
        role_obj = await role_repo.get_by_name(role_name)
    except NotFoundError:
        return f"Роль «{role_name}» не найдена."

    if not await can_manage_role(db, deps.actor.user_id, role_obj):
        return (
            f"Нет прав на управление ролью «{role_obj.name}»: назначать её "
            "могут только администратор бота или менеджер этой роли."
        )

    user = await ChatUserRepository(db).get_or_create(target_user)
    await db.flush()

    existing = await db.scalar(
        sa.select(RoleAssignment).where(
            RoleAssignment.role_id == role_obj.id,
            RoleAssignment.user_id == user.id,
        )
    )
    if existing is not None:
        return f"У пользователя {user.display_name} ({user.id}) уже есть роль «{role_obj.name}»."

    await RoleAssignmentRepository(db).create(
        CreateRoleAssignmentSchema(role_id=role_obj.id, user_id=user.id)
    )
    await emit(
        db,
        EventType.ROLE_ASSIGNED,
        actor=_actor_of(deps),
        chat_id=deps.chat_id,
        entity=(EntityType.ROLE, str(role_obj.id)),
        payload={"role": role_obj.name, "user": user.display_name, "user_id": user.id},
    )
    await db.flush()
    return f"Назначена роль «{role_obj.name}» пользователю {user.display_name} ({user.id})."


@registry.tool(mutates=True)
async def revoke_role(ctx: RunContext[AgentDeps], role: str, user_id: str = "") -> str:
    """Снять роль с пользователя.

    Доступно администраторам бота и менеджерам указанной роли.

    Args:
        role: Название роли (без `#`).
        user_id: Идентификатор пользователя VK Teams; пусто — снять с самого
            спрашивающего («убери у меня роль»).
    """
    deps = ctx.deps
    db = deps.session
    target_user = user_id.strip() or deps.actor.user_id
    role_name = _clean_role_name(role)
    if not target_user or not role_name:
        return "Нужно указать название роли."

    if is_unassignable_role(role_name):
        return f"Роль «{role_name}» системная, снимать её нельзя."

    role_repo = RoleRepository(db)
    try:
        role_obj = await role_repo.get_by_name(role_name)
    except NotFoundError:
        return f"Роль «{role_name}» не найдена."

    if not await can_manage_role(db, deps.actor.user_id, role_obj):
        return (
            f"Нет прав на управление ролью «{role_obj.name}»: снимать её "
            "могут только администратор бота или менеджер этой роли."
        )

    existing = await db.scalar(
        sa.select(RoleAssignment).where(
            RoleAssignment.role_id == role_obj.id,
            RoleAssignment.user_id == target_user,
        )
    )
    if existing is None:
        return f"У пользователя {target_user} нет роли «{role_obj.name}»."

    await db.delete(existing)
    user = await ChatUserRepository(db).get_or_none(target_user)
    display = user.display_name if user else target_user
    await emit(
        db,
        EventType.ROLE_UNASSIGNED,
        actor=_actor_of(deps),
        chat_id=deps.chat_id,
        entity=(EntityType.ROLE, str(role_obj.id)),
        payload={"role": role_obj.name, "user": display, "user_id": target_user},
    )
    await db.flush()
    return f"Роль «{role_obj.name}» снята с пользователя {display} ({target_user})."


@registry.tool(mutates=True, admin_only=True)
async def create_role(ctx: RunContext[AgentDeps], name: str) -> str:
    """Создать новую роль (только для администраторов).

    Args:
        name: Название новой роли (одно слово без пробелов и `#`).
    """
    deps = ctx.deps
    db = deps.session
    role_name = _clean_role_name(name)
    if not role_name or any(ch.isspace() for ch in role_name) or len(role_name) > 64:
        return "Название роли должно быть одним словом без пробелов (до 64 символов)."

    role_repo = RoleRepository(db)
    try:
        existing = await role_repo.get_by_name(role_name)
        return f"Роль «{existing.name}» уже существует."
    except NotFoundError:
        pass

    role_obj = await role_repo.create(CreateRoleSchema(name=role_name))
    await db.flush()
    await emit(
        db,
        EventType.ROLE_CREATED,
        actor=_actor_of(deps),
        chat_id=deps.chat_id,
        entity=(EntityType.ROLE, str(role_obj.id)),
        payload={"role": role_obj.name},
    )
    await db.flush()
    return f"Создана новая роль «{role_obj.name}»."


@registry.tool(mutates=True)
async def remember_fact(ctx: RunContext[AgentDeps], fact: str) -> str:
    """Явно запомнить факт в динамическую память текущего чата.

    В обсуждении (треде) факт сохраняется в память родительского чата.
    Статический контекст чата не затрагивается.

    Args:
        fact: Короткая чёткая формулировка факта, который нужно запомнить.
    """
    deps = ctx.deps
    db = deps.session
    cleaned = fact.strip().lstrip("-•* ").strip()
    if not cleaned:
        return "Не указан факт для запоминания."

    from ..memory import resolve_memory_chat_id

    cfg = await load_ai_config(db)
    target_chat_id = await resolve_memory_chat_id(db, deps.chat_id)
    mem_repo = AgentMemoryRepository(db)
    existing_row = await mem_repo.get_chat(target_chat_id)
    existing_text = (existing_row.content or "").strip() if existing_row else ""

    bullet = f"- {cleaned}"
    if len(bullet) > cfg.memory_max_chars:
        return (
            f"Факт слишком длинный ({len(bullet)} символов при лимите "
            f"{cfg.memory_max_chars}). Сформулируй его короче."
        )
    if bullet.lower() in existing_text.lower():
        return "Этот факт уже есть в памяти чата."

    existing_lines = [line for line in existing_text.splitlines() if line.strip()]
    while existing_lines:
        candidate = "\n".join([*existing_lines, bullet])
        if len(candidate) <= cfg.memory_max_chars:
            break
        existing_lines.pop(0)
    updated = "\n".join([*existing_lines, bullet]) if existing_lines else bullet

    await mem_repo.upsert_chat(
        target_chat_id,
        updated,
        updated_by=deps.actor.user_id,
    )
    await emit(
        db,
        ai_events.MEMORY_UPDATED,
        actor=_actor_of(deps),
        chat_id=target_chat_id,
        payload={"scope": f"chat:{target_chat_id}"},
    )
    await db.flush()
    return f"Запомнил в память чата: «{cleaned}»."


@registry.tool(mutates=True, admin_only=True)
async def send_chat_message(ctx: RunContext[AgentDeps], chat_id: str, text: str) -> str:
    """Отправить сообщение в указанный чат или личку от имени бота (только админ).

    Args:
        chat_id: Идентификатор чата (``...@chat.agent``) или пользователя (email/id).
        text: Текст сообщения (поддерживается лёгкий Markdown).
    """
    deps = ctx.deps
    target_chat = chat_id.strip()
    body = text.strip()
    if not target_chat or not body:
        return "Нужны оба параметра: chat_id и текст сообщения."
    if await is_bot_user(deps.session, target_chat):
        return f"Нельзя отправить сообщение боту ({target_chat})."
    if deps.bot is None:
        return "Клиент бота недоступен в текущей сессии."

    formatted = markdown_to_html(body)
    resp = await deps.bot.send_text(
        chat_id=target_chat, text=formatted, parse_mode="HTML"
    )
    if resp is None or not resp.ok:
        resp = await deps.bot.send_text(chat_id=target_chat, text=body)
    if resp is None or not resp.ok:
        reason = getattr(resp, "description", None) or "неизвестная ошибка"
        return f"Не удалось отправить сообщение в {target_chat}: {reason}."

    return f"Сообщение отправлено в {target_chat} (msg_id={resp.msgId})."
