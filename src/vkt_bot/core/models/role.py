from __future__ import annotations

import datetime
import uuid
from typing import TYPE_CHECKING

import sqlalchemy as sa
from sqlalchemy import orm

from vkt_bot.db.base import AutoincrementMixin, Model, UUIDMixin

if TYPE_CHECKING:
    from .user import ChatUser


class RoleAssignment(AutoincrementMixin, Model):
    """RoleAssignment."""

    __tablename__ = "role_assignments"

    role_id: orm.Mapped[uuid.UUID] = orm.mapped_column(sa.ForeignKey("roles.id"))
    role: orm.Mapped[Role] = orm.relationship(back_populates="assignments")
    user_id: orm.Mapped[str] = orm.mapped_column(sa.ForeignKey("chat_users.id"))
    user: orm.Mapped[ChatUser] = orm.relationship(back_populates="role_assignments")


class RoleManager(AutoincrementMixin, Model):
    """Право пользователя назначать и снимать конкретную роль."""

    __tablename__ = "role_managers"

    role_id: orm.Mapped[uuid.UUID] = orm.mapped_column(
        sa.ForeignKey("roles.id", ondelete="CASCADE")
    )
    role: orm.Mapped[Role] = orm.relationship(back_populates="managers")
    user_id: orm.Mapped[str] = orm.mapped_column(
        sa.ForeignKey("chat_users.id", ondelete="CASCADE")
    )
    user: orm.Mapped[ChatUser] = orm.relationship(back_populates="managed_roles")
    created_at: orm.Mapped[datetime.datetime] = orm.mapped_column(
        server_default=sa.func.now()
    )

    __table_args__ = (
        sa.UniqueConstraint("role_id", "user_id", name="uq_role_managers_role_user"),
        sa.Index("ix_role_managers_user_id", "user_id"),
    )


class Role(UUIDMixin, Model):
    """Роль."""

    __tablename__ = "roles"

    name: orm.Mapped[str] = orm.mapped_column(index=True)
    created_at: orm.Mapped[datetime.datetime] = orm.mapped_column(
        server_default=sa.func.now()
    )
    assignments: orm.Mapped[list[RoleAssignment]] = orm.relationship(
        back_populates="role"
    )
    managers: orm.Mapped[list[RoleManager]] = orm.relationship(
        back_populates="role", cascade="all, delete-orphan"
    )

    __table_args__ = (sa.Index("name_lower", sa.func.lower(name), unique=True),)
