"""Middleware бота: учёт чатов/истории и проверка прав администратора."""

from __future__ import annotations

from typing import TYPE_CHECKING

from vkteams_client.types import NewMessageEvent

from vkt_bot.config import settings
from vkt_bot.core.events import EventType, emit
from vkt_bot.core.messages import record_incoming
from vkt_bot.core.models.event import EntityType
from vkt_bot.core.queries.roles import RoleAssignmentByUserAndRoleQuery
from vkt_bot.core.repositories.chat import ChatRepository
from vkt_bot.core.repositories.role import (
    CreateRoleSchema,
    RoleAssignmentRepository,
    RoleRepository,
)
from vkt_bot.core.repositories.user import ChatUserRepository
from vkt_bot.db.exceptions import NotFoundError
from vkt_bot.db.session import async_session
from vkt_bot.utils.message import mention

if TYPE_CHECKING:
    from vkt_dispatcher import CallNext, MiddlewareContext
    from vkteams_client.types import Event


class CreateChatMiddleware:
    """Регистрирует чат, обновляет профиль отправителя и пишет историю."""

    async def __call__(
        self,
        call_next: CallNext,
        event: Event,
        ctx: MiddlewareContext,  # noqa: ARG002
    ) -> None:
        if isinstance(event, NewMessageEvent):
            await self._record(event)
        await call_next()

    async def _record(self, event: NewMessageEvent) -> None:
        async with async_session() as session:
            chat_repository = ChatRepository(session)
            known = await chat_repository.exists(event.payload.chat.chatId)
            await chat_repository.upsert(event.payload.chat)
            # Сообщения — самый частый источник имён.
            await ChatUserRepository(session).update_profile(event.payload.sender)
            # История сообщений пишется здесь же: другого источника у неё
            # нет — прочитать переписку через Bot API нельзя.
            await record_incoming(
                session,
                event.payload.chat.chatId,
                event.payload.msgId,
                sender=event.payload.sender,
                text=event.payload.text,
                ts=event.payload.timestamp,
                parts=event.payload.parts,
            )
            if not known:
                await emit(
                    session,
                    EventType.CHAT_REGISTERED,
                    chat_id=event.payload.chat.chatId,
                    entity=(EntityType.CHAT, event.payload.chat.chatId),
                    payload={"title": event.payload.chat.title},
                )
            await session.commit()


class AdminRequiredMiddleware:
    """Пропускает только владельца бота или пользователя с ролью ``admin``."""

    async def __call__(
        self,
        call_next: CallNext,
        event: Event,
        ctx: MiddlewareContext,
    ) -> None:
        if not isinstance(event, NewMessageEvent):
            msg = (
                "AdminRequiredMiddleware можно добавлять только в "
                "MessageHandler и CommandHandler"
            )
            raise TypeError(msg)

        user_id = event.payload.sender.userId
        if self.check_user_is_owner(user_id) or await self.check_user_is_admin(user_id):
            await call_next()
            return

        await ctx.bot.send_text(
            chat_id=event.payload.chat.chatId,
            text=f"{mention(user_id)} У вас нет доступа к этой команде",
        )

    def check_user_is_owner(self, user_id: str) -> bool:
        return bool(settings.owner_id and user_id == settings.owner_id)

    async def check_user_is_admin(self, user_id: str) -> bool:
        async with async_session() as session:
            try:
                role = await RoleRepository(session).get_by_name("admin")
            except NotFoundError:
                role = await RoleRepository(session).create(
                    CreateRoleSchema(name="admin"),
                    commit=True,
                )
            return (
                await RoleAssignmentRepository(session)
                .query(
                    RoleAssignmentByUserAndRoleQuery(user_id=user_id, role_id=role.id)
                )
                .exists()
            )


admin_required = AdminRequiredMiddleware()
