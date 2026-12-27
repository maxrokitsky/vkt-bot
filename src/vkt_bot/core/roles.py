"""Правила доступа и управления ролями.

Единая точка проверки прав для команд бота и веб-панели:
- системные роли (``admin``, ``botowner``) защищены от удаления и
  делегирования менеджерам;
- глобальный администратор (владелец бота, ``is_superuser`` или носитель
  роли ``admin``) может управлять всеми ролями, кроме ``botowner``;
- менеджер конкретной роли (запись в ``role_managers``) может назначать
  и снимать только эту роль (включая самого себя), если она не системная.
"""

from __future__ import annotations

from uuid import UUID

import sqlalchemy as sa
from sqlalchemy.ext.asyncio import AsyncSession

from vkt_bot.core.models.role import Role, RoleAssignment, RoleManager
from vkt_bot.core.models.user import ChatUser
from vkt_bot.core.security import is_owner

#: Системные роли: нельзя удалять, переименовывать и делегировать менеджерам.
SYSTEM_ROLES: frozenset[str] = frozenset({"admin", "botowner"})

#: Роли, которые нельзя назначать или снимать никому (включая админов).
UNASSIGNABLE_ROLES: frozenset[str] = frozenset({"botowner"})


def _role_name(role_or_name: Role | str) -> str:
    return role_or_name.name if isinstance(role_or_name, Role) else role_or_name


def is_system_role(role_or_name: Role | str) -> bool:
    """Системная ли это роль (защищена от удаления и делегирования)."""
    return _role_name(role_or_name).lower() in SYSTEM_ROLES


def is_unassignable_role(role_or_name: Role | str) -> bool:
    """Запрещено ли назначать и отзывать эту роль."""
    return _role_name(role_or_name).lower() in UNASSIGNABLE_ROLES


async def is_bot_user(
    session: AsyncSession,
    user_id: str,
    *,
    user: ChatUser | None = None,
) -> bool:
    """Является ли пользователь ботом (включая самого текущего бота)."""
    from vkt_bot.app import dispatcher

    if dispatcher.info is not None and dispatcher.info.userId == user_id:
        return True
    if user is not None:
        return bool(user.is_bot)
    flag = await session.scalar(
        sa.select(ChatUser.is_bot).where(ChatUser.id == user_id)
    )
    return bool(flag)


async def is_global_admin(
    session: AsyncSession,
    user_id: str,
    *,
    user: ChatUser | None = None,
) -> bool:
    """Является ли пользователь глобальным администратором.

    Единая проверка для бота и веб-панели: владелец бота, ``is_superuser``
    или носитель роли ``admin``.
    """
    if is_owner(user_id):
        return True

    if user is not None:
        if user.is_superuser:
            return True
    else:
        is_super = await session.scalar(
            sa.select(ChatUser.is_superuser).where(ChatUser.id == user_id)
        )
        if is_super:
            return True

    has_admin_role = await session.scalar(
        sa.select(RoleAssignment.id)
        .join(Role, Role.id == RoleAssignment.role_id)
        .where(
            RoleAssignment.user_id == user_id,
            sa.func.lower(Role.name) == "admin",
        )
        .limit(1)
    )
    return has_admin_role is not None


async def is_role_manager(
    session: AsyncSession,
    user_id: str,
    role_id: UUID,
) -> bool:
    """Назначен ли пользователь менеджером указанной роли."""
    row = await session.scalar(
        sa.select(RoleManager.id)
        .where(RoleManager.role_id == role_id, RoleManager.user_id == user_id)
        .limit(1)
    )
    return row is not None


async def can_manage_role(
    session: AsyncSession,
    user_id: str,
    role: Role,
    *,
    user: ChatUser | None = None,
) -> bool:
    """Может ли пользователь назначать и снимать эту роль."""
    if is_unassignable_role(role):
        return False
    if await is_global_admin(session, user_id, user=user):
        return True
    if is_system_role(role):
        return False
    return await is_role_manager(session, user_id, role.id)


async def managed_role_ids(session: AsyncSession, user_id: str) -> set[UUID]:
    """Идентификаторы ролей, для которых пользователь назначен менеджером."""
    rows = await session.scalars(
        sa.select(RoleManager.role_id).where(RoleManager.user_id == user_id)
    )
    return set(rows.all())


async def list_role_managers(session: AsyncSession, role_id: UUID) -> list[ChatUser]:
    """Пользователи, назначенные менеджерами роли."""
    rows = await session.scalars(
        sa.select(ChatUser)
        .join(RoleManager, RoleManager.user_id == ChatUser.id)
        .where(RoleManager.role_id == role_id)
    )
    users = list(rows.all())
    users.sort(key=lambda u: u.display_name.lower())
    return users
