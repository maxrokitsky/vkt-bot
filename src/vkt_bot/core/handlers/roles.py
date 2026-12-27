import html
import json
import re
from typing import ClassVar

import structlog

from pydantic import TypeAdapter

import sqlalchemy as sa
from sqlalchemy.ext.asyncio import AsyncSession

from vkteams_client import VKTeams
from vkteams_client.types import CallbackQueryEvent, NewMessageEvent
from vkteams_client.types import Chat as ChatPayload
from vkt_bot.db.session import async_session
from vkt_dispatcher.filters import RegexpFilter
from vkt_dispatcher.handlers import (
    BotButtonCommandHandler,
    CommandHandler,
    MessageHandler,
)
from vkt_bot.db.repository import NotFoundError
from vkt_bot.core.queries.roles import RoleAssignmentByUserAndRoleQuery, RoleByUserQuery
from vkt_bot.core.queries.user import ChatUserHasRoleQuery
from vkt_bot.core.models.role import RoleManager
from vkt_bot.core.repositories.role import (
    CreateRoleAssignmentSchema,
    CreateRoleManagerSchema,
    CreateRoleSchema,
    RoleAssignmentRepository,
    RoleManagerRepository,
    RoleRepository,
)
from vkt_bot.core.roles import (
    can_manage_role,
    is_bot_user,
    is_global_admin,
    is_role_manager,
    is_system_role,
    is_unassignable_role,
    list_role_managers,
)
from vkt_bot.core.repositories.chat import ChatMembershipRepository, ChatRepository
from vkt_bot.core.repositories.user import ChatUserRepository
from vkt_bot.app import dispatcher
from vkt_bot.core.events import Actor, EventType, emit
from vkt_bot.core.models.event import EntityType, EventSource
from vkt_bot.core.models.thread import Thread
from vkt_bot.core.repositories.thread import ThreadRepository
from vkt_bot.core.handlers.callback import CallbackData, DeleteRoleCallbackData
from vkt_bot.core.middlewares import admin_required
from vkt_bot.core.threads import (
    build_message_url,
    build_thread_message_url,
    is_thread,
)
from vkt_bot.utils.message import mention, sender_name

logger = structlog.get_logger("vkt_bot.handlers.roles")

#: Максимум символов в цитате сообщения при упоминании роли.
MENTION_QUOTE_LIMIT = 150


@dispatcher.register_handler
class CreateRoleHandler(CommandHandler):
    """/createrole."""

    commands: ClassVar[list[str]] = ["createrole"]
    middlewares = (admin_required,)

    async def callback(self, bot: VKTeams, event: NewMessageEvent) -> None:
        args = event.payload.text.split(" ")[1:]
        role_name = args[0]

        async with async_session() as session:
            role_repository = RoleRepository(session)
            try:
                await role_repository.get_by_name(role_name)
            except NotFoundError:
                pass
            else:
                await bot.send_text(
                    event.payload.chat.chatId,
                    f"{mention(event.payload.sender.userId)}, роль {role_name} уже существует.",
                )
                return

            role = await role_repository.create(CreateRoleSchema(name=role_name))
            await session.flush()
            await emit(
                session,
                EventType.ROLE_CREATED,
                actor=Actor.from_event(event),
                source=EventSource.COMMAND,
                chat_id=event.payload.chat.chatId,
                entity=(EntityType.ROLE, str(role.id)),
                payload={"role": role_name},
            )
            await session.commit()
        await bot.send_text(
            event.payload.chat.chatId,
            f"{mention(event.payload.sender.userId)}, роль {role_name} добавлена",
        )


@dispatcher.register_handler
class DeleteRoleHandler(CommandHandler):
    """/deleterole."""

    commands: ClassVar[list[str]] = ["deleterole"]
    middlewares = (admin_required,)

    async def callback(self, bot: VKTeams, event: NewMessageEvent) -> None:
        args = event.payload.text.split(" ")[1:]
        role_name = args[0]
        if is_system_role(role_name):
            await bot.send_text(
                event.payload.chat.chatId,
                f"{mention(event.payload.sender.userId)}, роль {role_name} нельзя удалить.",
            )
            return

        async with async_session() as session:
            role_repository = RoleRepository(session)
            try:
                role = await role_repository.get_by_name(role_name)
            except NotFoundError:
                await bot.send_text(
                    event.payload.chat.chatId,
                    f"{mention(event.payload.sender.userId)}, роль {role_name} не существует.",
                )
                return

            role_assignment_repository = RoleAssignmentRepository(session)
            assignments = await role_assignment_repository.query(
                RoleAssignmentByUserAndRoleQuery(
                    role_id=role.id,
                )
            ).list()
            if assignments:
                await bot.send_text(
                    event.payload.chat.chatId,
                    f"Роль назначена {len(assignments)} пользователям.\n\n"
                    f"Вы уверены, что хотите удалить роль {role.name}?",
                    inline_keyboard_markup="[{}]".format(
                        json.dumps(
                            [
                                {
                                    "text": f"Удалить роль {role.name}",
                                    "callbackData": DeleteRoleCallbackData(
                                        command="deleterole",
                                        role=role.name,
                                        requested_by=event.payload.sender.userId,
                                    ).model_dump_json(),
                                    "style": "attention",
                                },
                            ]
                        )
                    ),
                )
                return
            for assignment in assignments:
                await session.delete(assignment)
            await session.delete(role)
            await emit(
                session,
                EventType.ROLE_DELETED,
                actor=Actor.from_event(event),
                source=EventSource.COMMAND,
                chat_id=event.payload.chat.chatId,
                entity=(EntityType.ROLE, str(role.id)),
                payload={"role": role_name},
            )
            await session.commit()
        await bot.send_text(
            event.payload.chat.chatId,
            f"{mention(event.payload.sender.userId)}, роль {role_name} удалена.",
        )


@dispatcher.register_handler
class AssignRoleHandler(CommandHandler):
    """/assignrole."""

    commands: ClassVar[list[str]] = ["assignrole"]

    async def callback(self, bot: VKTeams, event: NewMessageEvent) -> None:
        args = event.payload.text.split(" ")[1:]
        user_id = args[0]
        role_name = args[1]

        try:
            async with async_session() as session:
                role_repository = RoleRepository(session)
                user_repository = ChatUserRepository(session)
                try:
                    role = await role_repository.get_by_name(role_name)
                except NotFoundError:
                    await bot.send_text(
                        event.payload.chat.chatId,
                        f"{mention(event.payload.sender.userId)}, роль {role_name} не существует.",
                    )
                    return

                if is_unassignable_role(role):
                    await bot.send_text(
                        event.payload.chat.chatId,
                        f"{mention(event.payload.sender.userId)}, роль {role_name} нельзя назначить.",
                    )
                    return

                if not await can_manage_role(
                    session, event.payload.sender.userId, role
                ):
                    await bot.send_text(
                        event.payload.chat.chatId,
                        f"{mention(event.payload.sender.userId)}, у вас нет прав управлять ролью {role.name}.",
                    )
                    return

                if await is_bot_user(session, user_id):
                    await bot.send_text(
                        event.payload.chat.chatId,
                        f"{mention(event.payload.sender.userId)}, ботам нельзя назначать роли.",
                    )
                    return

                role_assignment_repository = RoleAssignmentRepository(session)

                if await role_assignment_repository.query(
                    RoleAssignmentByUserAndRoleQuery(user_id=user_id, role_id=role.id)
                ).exists():
                    await bot.send_text(
                        event.payload.chat.chatId,
                        f"{mention(event.payload.sender.userId)}, пользователю {user_id} уже назначена роль {role_name}.",
                    )
                    return
                await user_repository.get_or_create(user_id)
                assignment = await role_assignment_repository.create(
                    CreateRoleAssignmentSchema(role_id=role.id, user_id=user_id)
                )
                await session.flush()
                await emit(
                    session,
                    EventType.ROLE_ASSIGNED,
                    actor=Actor.from_event(event),
                    source=EventSource.COMMAND,
                    chat_id=event.payload.chat.chatId,
                    entity=(EntityType.ROLE_ASSIGNMENT, str(assignment.id)),
                    payload={"role": role.name, "target_id": user_id},
                )
                await session.commit()
        except Exception:
            logger.exception("role.assign_failed", role=role_name, user_id=user_id)
            await bot.send_text(
                event.payload.chat.chatId,
                f"{mention(event.payload.sender.userId)}, ошибка при добавлении роли.",
            )
            return
        await bot.send_text(
            event.payload.chat.chatId,
            f"{mention(event.payload.sender.userId)}, роль {role.name} назначена пользователю {user_id}.",
        )
        await bot.send_text(chat_id=user_id, text=f'Вам назначена роль "{role.name}"')


@dispatcher.register_handler
class RevokeRoleHandler(CommandHandler):
    """/revokerole."""

    commands: ClassVar[list[str]] = ["revokerole"]
    description = "/revokerole id_пользователя роль - Отзывает роль у пользователя"

    async def callback(self, bot: VKTeams, event: NewMessageEvent) -> None:
        args = event.payload.text.split(" ")[1:]
        user_id = args[0]
        role_name = args[1]

        try:
            async with async_session() as session:
                try:
                    role = await RoleRepository(session).get_by_name(role_name)
                except NotFoundError:
                    await bot.send_text(
                        event.payload.chat.chatId,
                        f"{mention(event.payload.sender.userId)}, роль {role_name} не существует.",
                    )
                    return

                if is_unassignable_role(role):
                    await bot.send_text(
                        event.payload.chat.chatId,
                        f"{mention(event.payload.sender.userId)}, роль {role_name} нельзя отозвать.",
                    )
                    return

                if not await can_manage_role(
                    session, event.payload.sender.userId, role
                ):
                    await bot.send_text(
                        event.payload.chat.chatId,
                        f"{mention(event.payload.sender.userId)}, у вас нет прав управлять ролью {role.name}.",
                    )
                    return

                role_assignment_repository = RoleAssignmentRepository(session)
                role_assignment = await role_assignment_repository.query(
                    RoleAssignmentByUserAndRoleQuery(user_id=user_id, role_id=role.id)
                ).one_or_none()
                if not role_assignment:
                    await bot.send_text(
                        event.payload.chat.chatId,
                        f"{mention(event.payload.sender.userId)}, у пользователя {user_id} нет роли {role_name}.",
                    )
                    return
                assignment_id = role_assignment.id
                await session.delete(role_assignment)
                await emit(
                    session,
                    EventType.ROLE_UNASSIGNED,
                    actor=Actor.from_event(event),
                    source=EventSource.COMMAND,
                    chat_id=event.payload.chat.chatId,
                    entity=(EntityType.ROLE_ASSIGNMENT, str(assignment_id)),
                    payload={"role": role.name, "target_id": user_id},
                )
                await session.commit()
        except Exception:
            logger.exception("role.unassign_failed", role=role_name, user_id=user_id)
            await bot.send_text(
                event.payload.chat.chatId,
                f"{mention(event.payload.sender.userId)}, ошибка при удалении роли.",
            )
            return
        await bot.send_text(
            event.payload.chat.chatId,
            f"{mention(event.payload.sender.userId)}, роль {role_name} отозвана у пользователю {user_id}.",
        )
        await bot.send_text(
            chat_id=user_id,
            text=f'{mention(event.payload.sender.userId)}, роль "{role.name}" отозвана у пользователя {user_id}.',
        )


@dispatcher.register_handler
class AddRoleManagerHandler(CommandHandler):
    """/addrolemanager."""

    commands: ClassVar[list[str]] = ["addrolemanager"]

    async def callback(self, bot: VKTeams, event: NewMessageEvent) -> None:
        sender_id = event.payload.sender.userId
        async with async_session() as session:
            if not await is_global_admin(session, sender_id):
                await bot.send_text(
                    chat_id=event.payload.chat.chatId,
                    text=f"{mention(sender_id)} У вас нет доступа к этой команде",
                )
                return

            args = event.payload.text.split(" ")[1:]
            if len(args) < 2:
                await bot.send_text(
                    event.payload.chat.chatId,
                    f"{mention(sender_id)}, укажите id пользователя и название роли.",
                )
                return
            user_id, role_name = args[0], args[1]

            try:
                role = await RoleRepository(session).get_by_name(role_name)
            except NotFoundError:
                await bot.send_text(
                    event.payload.chat.chatId,
                    f"{mention(sender_id)}, роль {role_name} не существует.",
                )
                return

            if is_system_role(role):
                await bot.send_text(
                    event.payload.chat.chatId,
                    f"{mention(sender_id)}, для системной роли {role.name} нельзя назначить менеджера.",
                )
                return

            if await is_bot_user(session, user_id):
                await bot.send_text(
                    event.payload.chat.chatId,
                    f"{mention(sender_id)}, бота нельзя назначить менеджером роли.",
                )
                return

            if await is_role_manager(session, user_id, role.id):
                await bot.send_text(
                    event.payload.chat.chatId,
                    f"{mention(sender_id)}, пользователь {user_id} уже управляет ролью {role.name}.",
                )
                return

            target_user = await ChatUserRepository(session).get_or_create(user_id)
            manager = await RoleManagerRepository(session).create(
                CreateRoleManagerSchema(role_id=role.id, user_id=user_id),
                commit=False,
            )
            await session.flush()
            await emit(
                session,
                EventType.ROLE_MANAGER_ADDED,
                actor=Actor.from_event(event),
                source=EventSource.COMMAND,
                chat_id=event.payload.chat.chatId,
                entity=(EntityType.ROLE_MANAGER, str(manager.id)),
                payload={
                    "role": role.name,
                    "role_id": str(role.id),
                    "target": target_user.display_name,
                    "target_id": user_id,
                },
            )
            await session.commit()

        await bot.send_text(
            event.payload.chat.chatId,
            f"{mention(sender_id)}, пользователь {user_id} назначен менеджером роли {role.name}.",
        )
        await bot.send_text(
            chat_id=user_id,
            text=f'Вам выданы права управления ролью "{role.name}".',
        )


@dispatcher.register_handler
class RemoveRoleManagerHandler(CommandHandler):
    """/removerolemanager."""

    commands: ClassVar[list[str]] = ["removerolemanager"]

    async def callback(self, bot: VKTeams, event: NewMessageEvent) -> None:
        sender_id = event.payload.sender.userId
        async with async_session() as session:
            if not await is_global_admin(session, sender_id):
                await bot.send_text(
                    chat_id=event.payload.chat.chatId,
                    text=f"{mention(sender_id)} У вас нет доступа к этой команде",
                )
                return

            args = event.payload.text.split(" ")[1:]
            if len(args) < 2:
                await bot.send_text(
                    event.payload.chat.chatId,
                    f"{mention(sender_id)}, укажите id пользователя и название роли.",
                )
                return
            user_id, role_name = args[0], args[1]

            try:
                role = await RoleRepository(session).get_by_name(role_name)
            except NotFoundError:
                await bot.send_text(
                    event.payload.chat.chatId,
                    f"{mention(sender_id)}, роль {role_name} не существует.",
                )
                return

            manager = await session.scalar(
                sa.select(RoleManager).where(
                    RoleManager.role_id == role.id,
                    RoleManager.user_id == user_id,
                )
            )
            if not manager:
                await bot.send_text(
                    event.payload.chat.chatId,
                    f"{mention(sender_id)}, пользователь {user_id} не управляет ролью {role.name}.",
                )
                return

            target_user = await ChatUserRepository(session).get_or_none(user_id)
            manager_id = manager.id
            await session.delete(manager)
            await emit(
                session,
                EventType.ROLE_MANAGER_REMOVED,
                actor=Actor.from_event(event),
                source=EventSource.COMMAND,
                chat_id=event.payload.chat.chatId,
                entity=(EntityType.ROLE_MANAGER, str(manager_id)),
                payload={
                    "role": role.name,
                    "role_id": str(role.id),
                    "target": target_user.display_name if target_user else user_id,
                    "target_id": user_id,
                },
            )
            await session.commit()

        await bot.send_text(
            event.payload.chat.chatId,
            f"{mention(sender_id)}, пользователь {user_id} снят с управления ролью {role.name}.",
        )


@dispatcher.register_handler
class ListRoleManagersHandler(CommandHandler):
    """/listrolemanagers."""

    commands: ClassVar[list[str]] = ["listrolemanagers"]

    async def callback(self, bot: VKTeams, event: NewMessageEvent) -> None:
        words = event.payload.text.split(" ")[1:]
        if not words:
            await bot.send_text(
                event.payload.chat.chatId,
                f"{mention(event.payload.sender.userId)}, укажите название роли.",
            )
            return

        role_name = words[0]
        async with async_session() as session:
            try:
                role = await RoleRepository(session).get_by_name(role_name)
            except NotFoundError:
                await bot.send_text(
                    event.payload.chat.chatId,
                    f"{mention(event.payload.sender.userId)}, роль {role_name} не найдена.",
                )
                return

            managers = await list_role_managers(session, role.id)

        if managers:
            ids = "\n".join(user.id for user in managers)
            await bot.send_text(
                event.payload.chat.chatId,
                f"{mention(event.payload.sender.userId)}, менеджеры роли {role.name}:\n{ids}",
            )
        else:
            await bot.send_text(
                event.payload.chat.chatId,
                f"{mention(event.payload.sender.userId)}, у роли {role.name} нет назначенных менеджеров.",
            )


@dispatcher.register_handler
class ListRolesHandler(CommandHandler):
    """/listroles."""

    commands: ClassVar[list[str]] = ["listroles"]

    async def callback(self, bot: VKTeams, event: NewMessageEvent) -> None:
        words = event.payload.text.split(" ")[1:]
        async with async_session() as session:
            role_repository = RoleRepository(session)
            if not words:
                roles = await role_repository.list()
                await bot.send_text(
                    event.payload.chat.chatId,
                    f"{mention(event.payload.sender.userId)}, роли: {', '.join([role.name for role in roles])}",
                )
                return

            user_id = words[0]
            if not await ChatUserRepository(session).exists(pk=user_id):
                await bot.send_text(
                    event.payload.chat.chatId,
                    f"{mention(event.payload.sender.userId)}, пользователь {user_id} не найден.",
                )
                return

            roles = await role_repository.query(RoleByUserQuery(user_id=user_id)).list()
            if not roles:
                await bot.send_text(
                    event.payload.chat.chatId,
                    f"{mention(event.payload.sender.userId)}, у пользователя {user_id} нет ролей.",
                )
                return
            role_names = [role.name for role in roles]
            await bot.send_text(
                event.payload.chat.chatId,
                f"{mention(event.payload.sender.userId)}, роли пользователя {user_id}: {', '.join(role_names)}.",
            )


@dispatcher.register_handler
class ListRoleMembersHandler(CommandHandler):
    """/listrolemembers."""

    commands: ClassVar[list[str]] = ["listrolemembers"]

    async def callback(self, bot: VKTeams, event: NewMessageEvent) -> None:
        words = event.payload.text.split(" ")[1:]
        async with async_session() as session:
            user_repository = ChatUserRepository(session)
            role_repository = RoleRepository(session)

            if not words:
                await bot.send_text(
                    event.payload.chat.chatId,
                    f"{mention(event.payload.sender.userId)}, укажите навзвание роли",
                )
                return

            role_name = words[0]
            try:
                role = await role_repository.get_by_name(role_name)
            except NotFoundError:
                await bot.send_text(
                    event.payload.chat.chatId,
                    f"{mention(event.payload.sender.userId)}, роль {role_name} не найдена.",
                )
                return

            users = [
                user.id for user in await user_repository.list_by_roles([role.name])
            ]
            if users:
                await bot.send_text(
                    event.payload.chat.chatId,
                    f"{mention(event.payload.sender.userId)}, пользователи с ролью {role.name}:\n{'\n'.join(users)}",
                )
            else:
                await bot.send_text(
                    event.payload.chat.chatId,
                    f"{mention(event.payload.sender.userId)}, нет пользователей с ролью {role.name}",
                )


@dispatcher.register_handler
class NotifyRoleIsTaggedHandler(MessageHandler):
    """/role_is_tagged."""

    pattern = re.compile(r"(?:\W|^)\#([\w]+)")
    filters = RegexpFilter(pattern)

    async def callback(self, bot: VKTeams, event: NewMessageEvent) -> None:
        hashtags = self.pattern.findall(event.payload.text)
        if not hashtags:
            return

        async with async_session() as session:
            try:
                users = [
                    u
                    for u in await ChatUserRepository(session)
                    .query(ChatUserHasRoleQuery(roles=hashtags))
                    .list()
                    if not u.is_bot
                ]
                if not users:
                    # Обычный хештег, а не призыв по роли: дальше идут
                    # запросы к API, и делать их незачем.
                    return

                thread = await ThreadRepository(session).get_by_thread_id(
                    event.payload.chat.chatId
                )
                if thread is not None:
                    text, keyboard = await self.thread_notification(
                        session, thread, event.payload.msgId
                    )
                    audience: set[str] | None = await ChatMembershipRepository(
                        session
                    ).user_ids(thread.parent_chat_id)
                else:
                    text, keyboard = await self.chat_notification(
                        session, event.payload.chat, event.payload.msgId
                    )
                    audience = await self.audience(
                        bot, session, event.payload.chat.chatId
                    )

                for user in users:
                    await self.notify(
                        bot,
                        user.id,
                        text,
                        event,
                        may_see_content=audience is None or user.id in audience,
                        keyboard=keyboard,
                    )

                await emit(
                    session,
                    EventType.ROLE_MENTIONED,
                    actor=Actor.from_event(event),
                    chat_id=event.payload.chat.chatId,
                    payload={
                        "role": ", ".join(hashtags),
                        "notified": len(users),
                    },
                )
                await session.commit()
            except Exception:
                logger.exception("role.notify_failed", user_id=user.id)

    async def audience(
        self, bot: VKTeams, session: AsyncSession, chat_id: str
    ) -> set[str] | None:
        """Кому исходное сообщение и так доступно; ``None`` — проверить нечем.

        Роль глобальна, а чат — нет: носитель роли может не состоять в
        источнике, поэтому в обычном чате тело сообщения уходит только
        участникам — их даёт таблица членства.

        С обсуждением так не выходит. Читать тред может любой участник
        родительского чата, а ``threads/subscribers/get`` отдаёт лишь
        подписчиков: бота и тех, кто в обсуждение уже влез. Проверка по
        этому списку отказывала почти всем, а пересылка из треда не
        проходит вовсе — носитель роли получал голое «Вас упомянули».
        Родительский чат по треду не узнать: ссылки на него нет ни в
        событии, ни в API. Поэтому в обсуждении проверять нечем — текст
        уходит всем носителям роли.
        """
        if await self.is_thread(bot, chat_id):
            return None
        return await ChatMembershipRepository(session).user_ids(chat_id)

    async def is_thread(self, bot: VKTeams, chat_id: str) -> bool:
        """Обсуждение ли этот чат — см. ``core.threads.is_thread``."""
        return await is_thread(bot, chat_id)

    async def notify(
        self,
        bot: VKTeams,
        user_id: str,
        text: str,
        event: NewMessageEvent,
        *,
        may_see_content: bool,
        keyboard: str | None = None,
    ) -> None:
        """Уведомить пользователя об упоминании.

        Участнику чата шлём заголовок, автора, текст сообщения цитатой и
        кнопку перехода (если известна ссылка). Тем, кто не состоит в
        чате-источнике, уходит только заголовок без текста и кнопки.
        """
        if not may_see_content:
            await bot.send_text(chat_id=user_id, text=text)
            return

        await bot.send_text(
            chat_id=user_id,
            text=self.quoted_text(text, event),
            parse_mode="HTML",
            inline_keyboard_markup=keyboard,
        )

    async def chat_notification(
        self, session: AsyncSession, chat: ChatPayload, msg_id: str
    ) -> tuple[str, str | None]:
        """Заголовок уведомления и inline-кнопка для обычного чата."""
        stored = await ChatRepository(session).get_or_none(chat.chatId)
        title = chat.title or (stored.title if stored else None)
        text = f'Вас упомянули в группе "{title}"' if title else "Вас упомянули"
        url = build_message_url(stored.invite_link if stored else None, msg_id)
        keyboard = (
            json.dumps(
                [[{"text": "Перейти к сообщению", "url": url}]], ensure_ascii=False
            )
            if url
            else None
        )
        return text, keyboard

    async def thread_notification(
        self, session: AsyncSession, thread: Thread, msg_id: str
    ) -> tuple[str, str | None]:
        """Заголовок уведомления и inline-кнопка для известного треда."""
        parent = await ChatRepository(session).get_or_none(thread.parent_chat_id)
        title = parent.title if parent else None
        text = (
            f'Вас упомянули в обсуждении в группе "{title}"'
            if title
            else "Вас упомянули в обсуждении"
        )
        url = build_thread_message_url(
            parent.invite_link if parent else None,
            thread.root_msg_id,
            msg_id,
        )
        keyboard = (
            json.dumps(
                [[{"text": "Перейти к сообщению", "url": url}]], ensure_ascii=False
            )
            if url
            else None
        )
        return text, keyboard

    @staticmethod
    def quoted_text(text: str, event: NewMessageEvent) -> str:
        """Уведомление в HTML: заголовок, автор и текст сообщения цитатой."""
        header = html.escape(text, quote=False)
        body = (event.payload.text or "").strip()
        if not body:
            return header
        if len(body) > MENTION_QUOTE_LIMIT:
            body = body[:MENTION_QUOTE_LIMIT].rstrip() + "…"
        author = html.escape(sender_name(event.payload.sender), quote=False)
        quoted = html.escape(body, quote=False)
        return f"{header}\n\n{author}:\n<blockquote>{quoted}</blockquote>"


@dispatcher.register_handler
class DeleteRoleConfirmation(BotButtonCommandHandler):
    async def callback(self, bot: VKTeams, event: CallbackQueryEvent) -> None:
        if not event.payload.callbackData.startswith("{"):
            return
        ta: TypeAdapter[CallbackData] = TypeAdapter(CallbackData)
        data = ta.validate_json(event.payload.callbackData)

        if not isinstance(data, DeleteRoleCallbackData):
            return

        if event.payload.sender.userId != data.requested_by:
            await bot.answer_callback_query(
                query_id=event.payload.queryId,
                text="Подтвердить может только тот, кто запросил удаление роли.",
                show_alert=True,
            )
            return
        async with async_session() as session:
            role_repository = RoleRepository(session)
            try:
                role = await role_repository.get_by_name(data.role)
            except NotFoundError:
                await bot.answer_callback_query(
                    query_id=event.payload.queryId,
                    text=f"❌ Роль {data.role} уже не существует.",
                    show_alert=True,
                )
                return

            role_assignment_repository = RoleAssignmentRepository(session)
            assignments = await role_assignment_repository.query(
                RoleAssignmentByUserAndRoleQuery(
                    role_id=role.id,
                )
            ).list()
            for assignment in assignments:
                await session.delete(assignment)
            await session.delete(role)
            await emit(
                session,
                EventType.ROLE_DELETED,
                actor=Actor.from_event(event),
                source=EventSource.COMMAND,
                # У callbackQuery чат лежит в сообщении с кнопкой.
                chat_id=event.payload.message.chat.chatId,
                entity=(EntityType.ROLE, str(role.id)),
                payload={"role": data.role},
            )
            await session.commit()
        await bot.answer_callback_query(
            query_id=event.payload.queryId, text=f"Роль {data.role} удалена."
        )
        await bot.edit_text(
            chat_id=event.payload.message.chat.chatId,
            msg_id=event.payload.message.msgId,
            text=f"{mention(event.payload.sender.userId)}, роль {data.role} удалена.",
        )
