from collections.abc import Iterable
from typing import Any

import sqlalchemy as sa

from vkt_bot.core.models.chat import ChatMembership
from vkt_bot.core.models.role import Role, RoleAssignment
from vkt_bot.core.models.user import ChatUser
from vkt_bot.db.query import Query

type Statement = sa.Select[Any]


class ChatUserQuery(Query): ...


class ChatUserHasRoleQuery(ChatUserQuery):
    roles: Iterable[str]

    def apply(self, statement: Statement) -> Statement:
        return (
            statement.join(ChatUser.role_assignments)
            .join(RoleAssignment.role)
            .where(sa.func.lower(Role.name).in_([role.lower() for role in self.roles]))
        )


class ChatUserInChatQuery(ChatUserQuery):
    """Текущий состав чата.

    Идёт через ``chat_memberships``: строка ``ChatUser`` после ухода остаётся,
    а членство — нет, поэтому только оно и отвечает на «кто в чате сейчас».
    """

    chat_id: str | None = None

    def apply(self, statement: Statement) -> Statement:
        if not self.chat_id:
            return statement
        return statement.join(ChatUser.chat_memberships).where(
            ChatMembership.chat_id == self.chat_id
        )


class ChatUserSearchQuery(ChatUserQuery):
    """Поиск участника по имени, нику или id.

    Поля сравниваются по отдельности: склеивать имя и фамилию в SQL
    непортируемо, а пользы почти нет — по «Иван» и по «Иванов» находится и так.
    """

    search: str | None = None

    def apply(self, statement: Statement) -> Statement:
        if not self.search:
            return statement
        pattern = f"%{self.search.strip()}%"
        return statement.where(
            sa.or_(
                ChatUser.first_name.ilike(pattern),
                ChatUser.last_name.ilike(pattern),
                ChatUser.nick.ilike(pattern),
                ChatUser.id.ilike(pattern),
            )
        )


class ChatUserAdminQuery(ChatUserQuery):
    """Фильтр по правам администратора (суперпользователь или владелец)."""

    is_admin: bool | None = None
    owner_id: str | None = None

    def apply(self, statement: Statement) -> Statement:
        if self.is_admin is None:
            return statement
        condition = (
            sa.or_(ChatUser.is_superuser.is_(True), ChatUser.id == self.owner_id)
            if self.owner_id
            else ChatUser.is_superuser.is_(True)
        )
        return statement.where(condition if self.is_admin else ~condition)


class ChatUserBotQuery(ChatUserQuery):
    """Фильтр по флагу бота."""

    is_bot: bool | None = None

    def apply(self, statement: Statement) -> Statement:
        if self.is_bot is None:
            return statement
        return statement.where(ChatUser.is_bot.is_(self.is_bot))
