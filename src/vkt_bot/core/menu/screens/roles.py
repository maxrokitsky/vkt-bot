"""Экраны управления ролями: список, карточка, участники, менеджеры, CRUD."""

from __future__ import annotations

import html
import math
import re
from typing import TYPE_CHECKING
from uuid import UUID

import sqlalchemy as sa

from vkt_bot.core.events import Actor, EventType, emit
from vkt_bot.core.menu.keyboard import build_keyboard, cb_button, pagination_row
from vkt_bot.core.menu.router import menu_router
from vkt_bot.core.menu.types import MenuContext, Screen
from vkt_bot.core.models.event import ActorType, EntityType, EventSource
from vkt_bot.core.models.role import Role, RoleAssignment, RoleManager
from vkt_bot.core.models.user import ChatUser
from vkt_bot.core.queries.roles import RoleAssignmentByUserAndRoleQuery
from vkt_bot.core.repositories.role import (
    CreateRoleAssignmentSchema,
    CreateRoleManagerSchema,
    CreateRoleSchema,
    RoleAssignmentRepository,
    RoleManagerRepository,
    RoleRepository,
)
from vkt_bot.core.repositories.user import ChatUserRepository
from vkt_bot.core.roles import (
    can_manage_role,
    is_bot_user,
    is_role_manager,
    is_system_role,
    is_unassignable_role,
    list_role_managers,
)

if TYPE_CHECKING:
    from vkteams_client.types import NewMessageEvent

ROLES_PER_PAGE = 8
MEMBERS_PER_PAGE = 6
_ROLE_NAME_RE = re.compile(r"^[A-Za-zА-Яа-яЁё0-9_-]{1,50}$")


def _parse_page(args: tuple[str, ...]) -> int:
    if args and args[0].isdigit():
        return max(1, int(args[0]))
    return 1


def _extract_target_user_id(event: NewMessageEvent) -> str | None:
    """Извлечь ``user_id`` из упоминания в сообщении или первого слова текста."""
    if event.payload.mentions:
        return event.payload.mentions[0].userId
    text = (event.payload.text or "").strip()
    if not text:
        return None
    token = text.split()[0]
    if token.startswith("@[") and token.endswith("]"):
        return token[2:-1]
    return token


async def _load_role(ctx: MenuContext, role_id_raw: str | None = None) -> Role | None:
    raw = role_id_raw or ctx.state.get("role_id")
    if not raw:
        return None
    try:
        role_uuid = UUID(str(raw))
    except ValueError:
        return None
    return await ctx.db.get(Role, role_uuid)


@menu_router.action("r:l")
async def render_roles_list(ctx: MenuContext) -> Screen:
    """Список всех ролей с пагинацией."""
    page = _parse_page(ctx.args)
    roles = list((await ctx.db.scalars(sa.select(Role).order_by(Role.name))).all())
    total_pages = max(1, math.ceil(len(roles) / ROLES_PER_PAGE))
    page = min(page, total_pages)
    start = (page - 1) * ROLES_PER_PAGE
    chunk = roles[start : start + ROLES_PER_PAGE]

    lines = [f"<b>🏷 Роли ({len(roles)})</b>\n"]
    if not roles:
        lines.append("Ролей пока нет.")
    else:
        lines.append("Выберите роль для просмотра или управления:")

    rows: list[list[dict[str, str]]] = []
    # По 2 кнопки в ряд для компактности.
    for i in range(0, len(chunk), 2):
        pair = chunk[i : i + 2]
        rows.append([cb_button(f"#{role.name}", f"m:r:v:{role.id}") for role in pair])

    pager = pagination_row("m:r:l", page, total_pages)
    if pager:
        rows.append(pager)
    if ctx.is_admin:
        rows.append([cb_button("+ Создать роль", "m:r:add", style="primary")])
    rows.append([cb_button("← Главное меню", "m:home")])

    return Screen(
        text="\n".join(lines),
        keyboard=build_keyboard(rows),
        screen_name="roles_list",
        state={"roles_page": page},
    )


@menu_router.action("r:add")
async def prompt_create_role(ctx: MenuContext) -> Screen:
    """Запросить название новой роли (только админ)."""
    if not ctx.is_admin:
        return Screen(
            alert="Создавать роли может только администратор.", show_alert=True
        )

    return Screen(
        text=(
            "<b>✏️ Создание новой роли</b>\n\n"
            "Отправьте название роли (буквы, цифры, <code>_</code> или <code>-</code>, без пробелов).\n"
            "Для отмены нажмите кнопку ниже или введите <code>/cancel</code>."
        ),
        keyboard=build_keyboard([[cb_button("✖ Отмена", "m:r:l:1")]]),
        screen_name="role_create_wait",
        awaiting_input="role:create",
    )


@menu_router.input("role:create")
async def handle_create_role_input(ctx: MenuContext, event: NewMessageEvent) -> Screen:
    """Создать роль из текстового сообщения пользователя."""
    if not ctx.is_admin:
        return await render_roles_list(ctx)

    name = (event.payload.text or "").strip().lstrip("#")
    if not _ROLE_NAME_RE.match(name):
        return Screen(
            text=(
                "<b>⚠️ Некорректное название роли</b>\n\n"
                "Используйте только буквы, цифры, <code>_</code> и <code>-</code> (до 50 символов).\n"
                "Попробуйте ещё раз или нажмите «Отмена»."
            ),
            keyboard=build_keyboard([[cb_button("✖ Отмена", "m:r:l:1")]]),
            screen_name="role_create_wait",
            awaiting_input="role:create",
        )

    existing = await ctx.db.scalar(
        sa.select(Role).where(sa.func.lower(Role.name) == name.lower())
    )
    if existing is not None:
        return Screen(
            text=(
                f"<b>⚠️ Роль #{html.escape(name)} уже существует</b>\n\n"
                "Введите другое название или нажмите «Отмена»."
            ),
            keyboard=build_keyboard([[cb_button("✖ Отмена", "m:r:l:1")]]),
            screen_name="role_create_wait",
            awaiting_input="role:create",
        )

    role = await RoleRepository(ctx.db).create(
        CreateRoleSchema(name=name), commit=False
    )
    await ctx.db.flush()
    await emit(
        ctx.db,
        EventType.ROLE_CREATED,
        actor=Actor.from_event(event),
        source=EventSource.COMMAND,
        chat_id=ctx.chat_id,
        entity=(EntityType.ROLE, str(role.id)),
        payload={"role": role.name},
    )

    ctx.args = (str(role.id),)
    screen = await render_role_card(ctx)
    screen.text = f"✅ Роль <b>#{html.escape(role.name)}</b> создана.\n\n" + (
        screen.text or ""
    )
    return screen


@menu_router.action("r:v")
async def render_role_card(ctx: MenuContext) -> Screen:
    """Карточка роли."""
    role = await _load_role(ctx, ctx.args[0] if ctx.args else None)
    if role is None:
        screen = await render_roles_list(ctx)
        screen.alert = "Роль не найдена."
        screen.show_alert = True
        return screen

    members_count = (
        await ctx.db.scalar(
            sa.select(sa.func.count(RoleAssignment.id)).where(
                RoleAssignment.role_id == role.id
            )
        )
        or 0
    )
    managers_count = (
        await ctx.db.scalar(
            sa.select(sa.func.count(RoleManager.id)).where(
                RoleManager.role_id == role.id
            )
        )
        or 0
    )
    can_manage = await can_manage_role(ctx.db, ctx.user_id, role)
    system = is_system_role(role)

    lines = [
        f"<b>🏷 Роль #{html.escape(role.name)}</b>\n",
        f"• <b>Участников:</b> {members_count}",
        f"• <b>Менеджеров:</b> {managers_count}",
        f"• <b>Системная:</b> {'да' if system else 'нет'}",
    ]

    rows: list[list[dict[str, str]]] = [
        [
            cb_button(f"👥 Участники ({members_count})", "m:r:mem:1"),
            cb_button(f"🛡 Менеджеры ({managers_count})", "m:r:mgr"),
        ]
    ]
    if can_manage:
        rows.append([cb_button("+ Назначить участнику", "m:r:asgn", style="primary")])
    if ctx.is_admin and not system:
        rows.append([cb_button("🗑 Удалить роль", "m:r:del", style="attention")])

    back_page = ctx.state.get("roles_page", 1)
    rows.append([cb_button("← К списку ролей", f"m:r:l:{back_page}")])

    state = ctx.state
    state["role_id"] = str(role.id)
    return Screen(
        text="\n".join(lines),
        keyboard=build_keyboard(rows),
        screen_name="role_card",
        state=state,
    )


@menu_router.action("r:mem")
async def render_role_members(ctx: MenuContext) -> Screen:
    """Список участников выбранной роли с возможностью снятия."""
    role = await _load_role(ctx)
    if role is None:
        return await render_roles_list(ctx)

    page = _parse_page(ctx.args)
    users = list(
        (
            await ctx.db.scalars(
                sa.select(ChatUser)
                .join(RoleAssignment, RoleAssignment.user_id == ChatUser.id)
                .where(RoleAssignment.role_id == role.id)
                .order_by(ChatUser.id)
            )
        ).all()
    )
    can_manage = await can_manage_role(ctx.db, ctx.user_id, role)
    total_pages = max(1, math.ceil(len(users) / MEMBERS_PER_PAGE))
    page = min(page, total_pages)
    start = (page - 1) * MEMBERS_PER_PAGE
    chunk = users[start : start + MEMBERS_PER_PAGE]

    lines = [f"<b>👥 Участники роли #{html.escape(role.name)} ({len(users)})</b>\n"]
    if not users:
        lines.append("У этой роли пока нет участников.")
    else:
        for idx, u in enumerate(chunk, start=start + 1):
            label = u.display_name
            suffix = f" (<code>{html.escape(u.id)}</code>)" if label != u.id else ""
            lines.append(f"{idx}. {html.escape(label)}{suffix}")

    rows: list[list[dict[str, str]]] = []
    if can_manage:
        for idx, u in enumerate(chunk):
            rows.append(
                [cb_button(f"✖ Снять: {u.display_name[:28]}", f"m:r:rev:{idx}")]
            )

    pager = pagination_row("m:r:mem", page, total_pages)
    if pager:
        rows.append(pager)
    if can_manage:
        rows.append([cb_button("+ Назначить", "m:r:asgn", style="primary")])
    rows.append([cb_button(f"← К роли #{role.name}", f"m:r:v:{role.id}")])

    state = ctx.state
    state["members_page"] = page
    state["member_ids"] = [u.id for u in chunk]
    return Screen(
        text="\n".join(lines),
        keyboard=build_keyboard(rows),
        screen_name="role_members",
        state=state,
    )


@menu_router.action("r:rev")
async def revoke_role_member(ctx: MenuContext) -> Screen:
    """Снять роль у участника по индексу из текущего списка."""
    role = await _load_role(ctx)
    if role is None:
        return await render_roles_list(ctx)
    if not await can_manage_role(ctx.db, ctx.user_id, role):
        return Screen(alert="У вас нет прав управлять этой ролью.", show_alert=True)

    member_ids: list[str] = ctx.state.get("member_ids", [])
    idx = int(ctx.args[0]) if ctx.args and ctx.args[0].isdigit() else -1
    if not (0 <= idx < len(member_ids)):
        return await render_role_members(ctx)

    target_id = member_ids[idx]
    assignment = (
        await RoleAssignmentRepository(ctx.db)
        .query(RoleAssignmentByUserAndRoleQuery(user_id=target_id, role_id=role.id))
        .one_or_none()
    )
    if assignment is not None:
        assignment_id = assignment.id
        await ctx.db.delete(assignment)
        await emit(
            ctx.db,
            EventType.ROLE_UNASSIGNED,
            actor=Actor(ActorType.USER, ctx.user_id, ctx.user_id),
            source=EventSource.COMMAND,
            chat_id=ctx.chat_id,
            entity=(EntityType.ROLE_ASSIGNMENT, str(assignment_id)),
            payload={"role": role.name, "target_id": target_id},
        )
        await ctx.bot.send_text(
            chat_id=target_id,
            text=f'У вас отозвана роль "{role.name}".',
        )

    ctx.args = (str(ctx.state.get("members_page", 1)),)
    screen = await render_role_members(ctx)
    screen.alert = f"Роль #{role.name} снята с {target_id}."
    return screen


@menu_router.action("r:asgn")
async def prompt_assign_role(ctx: MenuContext) -> Screen:
    """Запросить ``user_id`` или упоминание для назначения роли."""
    role = await _load_role(ctx)
    if role is None:
        return await render_roles_list(ctx)
    if not await can_manage_role(ctx.db, ctx.user_id, role):
        return Screen(alert="У вас нет прав управлять этой ролью.", show_alert=True)

    return Screen(
        text=(
            f"<b>➕ Назначить роль #{html.escape(role.name)}</b>\n\n"
            "Отправьте <code>user_id</code> (email/логин) или @упоминание пользователя.\n"
            "Для отмены нажмите кнопку ниже или введите <code>/cancel</code>."
        ),
        keyboard=build_keyboard([[cb_button("✖ Отмена", f"m:r:v:{role.id}")]]),
        screen_name="role_assign_wait",
        awaiting_input="role:assign",
    )


@menu_router.input("role:assign")
async def handle_assign_role_input(ctx: MenuContext, event: NewMessageEvent) -> Screen:
    """Назначить роль пользователю из текстового ввода."""
    role = await _load_role(ctx)
    if role is None:
        return await render_roles_list(ctx)
    if is_unassignable_role(role) or not await can_manage_role(
        ctx.db, ctx.user_id, role
    ):
        return await render_role_card(ctx)

    target_id = _extract_target_user_id(event)
    if not target_id:
        return Screen(
            text=(
                "<b>⚠️ Не удалось распознать пользователя</b>\n\n"
                "Отправьте <code>user_id</code> или @упоминание, либо нажмите «Отмена»."
            ),
            keyboard=build_keyboard([[cb_button("✖ Отмена", f"m:r:v:{role.id}")]]),
            screen_name="role_assign_wait",
            awaiting_input="role:assign",
        )

    if await is_bot_user(ctx.db, target_id):
        ctx.args = ("1",)
        screen = await render_role_members(ctx)
        screen.text = "⚠️ Ботам нельзя назначать роли.\n\n" + (screen.text or "")
        return screen

    repo = RoleAssignmentRepository(ctx.db)
    if await repo.query(
        RoleAssignmentByUserAndRoleQuery(user_id=target_id, role_id=role.id)
    ).exists():
        ctx.args = ("1",)
        screen = await render_role_members(ctx)
        screen.text = (
            f"ℹ️ У <code>{html.escape(target_id)}</code> уже есть роль "
            f"<b>#{html.escape(role.name)}</b>.\n\n" + (screen.text or "")
        )
        return screen

    await ChatUserRepository(ctx.db).get_or_create(target_id)
    assignment = await repo.create(
        CreateRoleAssignmentSchema(role_id=role.id, user_id=target_id),
        commit=False,
    )
    await ctx.db.flush()
    await emit(
        ctx.db,
        EventType.ROLE_ASSIGNED,
        actor=Actor.from_event(event),
        source=EventSource.COMMAND,
        chat_id=ctx.chat_id,
        entity=(EntityType.ROLE_ASSIGNMENT, str(assignment.id)),
        payload={"role": role.name, "target_id": target_id},
    )
    await ctx.bot.send_text(
        chat_id=target_id,
        text=f'Вам назначена роль "{role.name}"',
    )

    ctx.args = ("1",)
    screen = await render_role_members(ctx)
    screen.text = (
        f"✅ Роль <b>#{html.escape(role.name)}</b> назначена "
        f"<code>{html.escape(target_id)}</code>.\n\n" + (screen.text or "")
    )
    return screen


@menu_router.action("r:mgr")
async def render_role_managers(ctx: MenuContext) -> Screen:
    """Список менеджеров роли."""
    role = await _load_role(ctx)
    if role is None:
        return await render_roles_list(ctx)

    managers = await list_role_managers(ctx.db, role.id)
    system = is_system_role(role)

    lines = [f"<b>🛡 Менеджеры роли #{html.escape(role.name)} ({len(managers)})</b>\n"]
    if system:
        lines.append("Для системной роли менеджеры не назначаются.")
    elif not managers:
        lines.append("Менеджеры не назначены (управляют только администраторы).")
    else:
        for idx, u in enumerate(managers, start=1):
            label = u.display_name
            suffix = f" (<code>{html.escape(u.id)}</code>)" if label != u.id else ""
            lines.append(f"{idx}. {html.escape(label)}{suffix}")

    rows: list[list[dict[str, str]]] = []
    if ctx.is_admin and not system:
        for idx, u in enumerate(managers):
            rows.append(
                [cb_button(f"✖ Снять: {u.display_name[:28]}", f"m:r:mgr:del:{idx}")]
            )
        rows.append([cb_button("+ Добавить менеджера", "m:r:mgr:add", style="primary")])
    rows.append([cb_button(f"← К роли #{role.name}", f"m:r:v:{role.id}")])

    state = ctx.state
    state["manager_ids"] = [u.id for u in managers]
    return Screen(
        text="\n".join(lines),
        keyboard=build_keyboard(rows),
        screen_name="role_managers",
        state=state,
    )


@menu_router.action("r:mgr:add")
async def prompt_add_manager(ctx: MenuContext) -> Screen:
    """Запросить ``user_id`` для назначения менеджером роли."""
    role = await _load_role(ctx)
    if role is None:
        return await render_roles_list(ctx)
    if not ctx.is_admin or is_system_role(role):
        return Screen(
            alert="Назначать менеджеров может только администратор.", show_alert=True
        )

    return Screen(
        text=(
            f"<b>🛡 Добавить менеджера для #{html.escape(role.name)}</b>\n\n"
            "Отправьте <code>user_id</code> или @упоминание пользователя.\n"
            "Для отмены нажмите кнопку ниже или введите <code>/cancel</code>."
        ),
        keyboard=build_keyboard([[cb_button("✖ Отмена", "m:r:mgr")]]),
        screen_name="role_mgr_add_wait",
        awaiting_input="role:mgr_add",
    )


@menu_router.input("role:mgr_add")
async def handle_add_manager_input(ctx: MenuContext, event: NewMessageEvent) -> Screen:
    """Добавить менеджера роли."""
    role = await _load_role(ctx)
    if role is None:
        return await render_roles_list(ctx)
    if not ctx.is_admin or is_system_role(role):
        return await render_role_managers(ctx)

    target_id = _extract_target_user_id(event)
    if not target_id:
        return Screen(
            text="<b>⚠️ Укажите user_id или @упоминание</b>",
            keyboard=build_keyboard([[cb_button("✖ Отмена", "m:r:mgr")]]),
            screen_name="role_mgr_add_wait",
            awaiting_input="role:mgr_add",
        )

    if await is_bot_user(ctx.db, target_id):
        screen = await render_role_managers(ctx)
        screen.text = "⚠️ Бота нельзя назначить менеджером роли.\n\n" + (
            screen.text or ""
        )
        return screen

    if await is_role_manager(ctx.db, target_id, role.id):
        screen = await render_role_managers(ctx)
        screen.text = (
            f"ℹ️ <code>{html.escape(target_id)}</code> уже управляет ролью.\n\n"
            + (screen.text or "")
        )
        return screen

    target_user = await ChatUserRepository(ctx.db).get_or_create(target_id)
    manager = await RoleManagerRepository(ctx.db).create(
        CreateRoleManagerSchema(role_id=role.id, user_id=target_id),
        commit=False,
    )
    await ctx.db.flush()
    await emit(
        ctx.db,
        EventType.ROLE_MANAGER_ADDED,
        actor=Actor.from_event(event),
        source=EventSource.COMMAND,
        chat_id=ctx.chat_id,
        entity=(EntityType.ROLE_MANAGER, str(manager.id)),
        payload={
            "role": role.name,
            "role_id": str(role.id),
            "target": target_user.display_name,
            "target_id": target_id,
        },
    )
    await ctx.bot.send_text(
        chat_id=target_id,
        text=f'Вам выданы права управления ролью "{role.name}".',
    )

    screen = await render_role_managers(ctx)
    screen.text = (
        f"✅ <code>{html.escape(target_id)}</code> назначен менеджером роли.\n\n"
        + (screen.text or "")
    )
    return screen


@menu_router.action("r:mgr:del")
async def remove_role_manager(ctx: MenuContext) -> Screen:
    """Снять менеджера роли."""
    role = await _load_role(ctx)
    if role is None:
        return await render_roles_list(ctx)
    if not ctx.is_admin:
        return Screen(
            alert="Снимать менеджеров может только администратор.", show_alert=True
        )

    manager_ids: list[str] = ctx.state.get("manager_ids", [])
    idx = int(ctx.args[0]) if ctx.args and ctx.args[0].isdigit() else -1
    if not (0 <= idx < len(manager_ids)):
        return await render_role_managers(ctx)

    target_id = manager_ids[idx]
    row = await ctx.db.scalar(
        sa.select(RoleManager).where(
            RoleManager.role_id == role.id,
            RoleManager.user_id == target_id,
        )
    )
    if row is not None:
        target_user = await ChatUserRepository(ctx.db).get_or_none(target_id)
        manager_id = row.id
        await ctx.db.delete(row)
        await emit(
            ctx.db,
            EventType.ROLE_MANAGER_REMOVED,
            actor=Actor(ActorType.USER, ctx.user_id, ctx.user_id),
            source=EventSource.COMMAND,
            chat_id=ctx.chat_id,
            entity=(EntityType.ROLE_MANAGER, str(manager_id)),
            payload={
                "role": role.name,
                "role_id": str(role.id),
                "target": target_user.display_name if target_user else target_id,
                "target_id": target_id,
            },
        )

    screen = await render_role_managers(ctx)
    screen.alert = f"Менеджер {target_id} снят."
    return screen


@menu_router.action("r:del")
async def confirm_delete_role(ctx: MenuContext) -> Screen:
    """Экран подтверждения удаления роли."""
    role = await _load_role(ctx)
    if role is None:
        return await render_roles_list(ctx)
    if not ctx.is_admin or is_system_role(role):
        return Screen(alert="Эту роль нельзя удалить.", show_alert=True)

    count = (
        await ctx.db.scalar(
            sa.select(sa.func.count(RoleAssignment.id)).where(
                RoleAssignment.role_id == role.id
            )
        )
        or 0
    )
    return Screen(
        text=(
            f"<b>⚠️ Удалить роль #{html.escape(role.name)}?</b>\n\n"
            f"Роль назначена пользователям: <b>{count}</b>.\n"
            "Все назначения и менеджеры роли будут удалены."
        ),
        keyboard=build_keyboard(
            [
                [
                    cb_button(
                        f"🗑 Удалить #{role.name}", "m:r:del:ok", style="attention"
                    ),
                    cb_button("✖ Отмена", f"m:r:v:{role.id}"),
                ]
            ]
        ),
        screen_name="role_del_confirm",
    )


@menu_router.action("r:del:ok")
async def execute_delete_role(ctx: MenuContext) -> Screen:
    """Удалить роль после подтверждения."""
    role = await _load_role(ctx)
    if role is None:
        return await render_roles_list(ctx)
    if not ctx.is_admin or is_system_role(role):
        return Screen(alert="Эту роль нельзя удалить.", show_alert=True)

    role_name = role.name
    role_id = str(role.id)
    assignments = list(
        (
            await ctx.db.scalars(
                sa.select(RoleAssignment).where(RoleAssignment.role_id == role.id)
            )
        ).all()
    )
    for item in assignments:
        await ctx.db.delete(item)
    await ctx.db.delete(role)
    await emit(
        ctx.db,
        EventType.ROLE_DELETED,
        actor=Actor(ActorType.USER, ctx.user_id, ctx.user_id),
        source=EventSource.COMMAND,
        chat_id=ctx.chat_id,
        entity=(EntityType.ROLE, role_id),
        payload={"role": role_name},
    )

    ctx.args = ("1",)
    screen = await render_roles_list(ctx)
    screen.alert = f"Роль #{role_name} удалена."
    return screen
