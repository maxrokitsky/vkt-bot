"""Хендлеры управления ролями."""

from __future__ import annotations

import json
import logging
from typing import TYPE_CHECKING

import pytest

from vkt_bot.core.handlers.callback import DeleteRoleCallbackData
from vkt_bot.core.models.chat import ChatMembership
from vkt_bot.core.models.thread import Thread
from vkt_bot.core.handlers.roles import (
    AddRoleManagerHandler,
    AssignRoleHandler,
    CreateRoleHandler,
    DeleteRoleConfirmation,
    DeleteRoleHandler,
    ListRoleManagersHandler,
    ListRoleMembersHandler,
    ListRolesHandler,
    NotifyRoleIsTaggedHandler,
    RemoveRoleManagerHandler,
    RevokeRoleHandler,
)
from vkteams_client.types import (
    MsgResponse,
    Subscriber,
    ThreadSubscribersResponse,
)

from vkt_bot.core.models import Role, RoleAssignment, RoleManager
from vkt_bot.core.repositories.role import RoleRepository
from vkt_bot.db.exceptions import NotFoundError

from tests.conftest import table_count
from tests.factories import (
    add_role_manager,
    assign_role,
    create_chat,
    create_chat_user,
    create_role,
    make_event,
)

if TYPE_CHECKING:
    from sqlalchemy.ext.asyncio import AsyncSession
    from vkt_dispatcher import Dispatcher
    from vkteams_client.types import Event

    from tests.conftest import FakeBot


def owner_message(text: str, owner_id: str) -> Event:
    """Сообщение от владельца бота (проходит ``AdminRequiredMixin``)."""
    return make_event("new_message", text=text, **{"from": {"userId": owner_id}})


class TestCreateRole:
    """``/createrole``."""

    async def test_creates_role(
        self,
        dispatcher: Dispatcher,
        fake_bot: FakeBot,
        session: AsyncSession,
        owner_id: str,
    ) -> None:
        await CreateRoleHandler.handle(
            owner_message("/createrole devs", owner_id), dispatcher
        )

        assert (await RoleRepository(session).get_by_name("devs")).name == "devs"
        assert "роль devs добавлена" in fake_bot.texts[-1]

    async def test_duplicate_role_is_reported(
        self,
        dispatcher: Dispatcher,
        fake_bot: FakeBot,
        session: AsyncSession,
        owner_id: str,
    ) -> None:
        await create_role(session, "devs")

        await CreateRoleHandler.handle(
            owner_message("/createrole devs", owner_id), dispatcher
        )

        assert "уже существует" in fake_bot.texts[-1]
        assert await table_count(session, Role) == 1

    async def test_requires_admin(
        self, dispatcher: Dispatcher, fake_bot: FakeBot, session: AsyncSession
    ) -> None:
        await CreateRoleHandler.handle(
            make_event("new_message", text="/createrole devs"), dispatcher
        )

        assert "нет доступа" in fake_bot.texts[-1]
        assert await table_count(session, Role) == 1  # только созданная роль admin

    async def test_without_argument_raises(
        self, dispatcher: Dispatcher, session_factory: object, owner_id: str
    ) -> None:
        """Известный дефект: команда без аргумента падает на ``args[0]``."""
        with pytest.raises(IndexError):
            await CreateRoleHandler.handle(
                owner_message("/createrole", owner_id), dispatcher
            )


class TestDeleteRole:
    """``/deleterole``."""

    async def test_deletes_unused_role(
        self,
        dispatcher: Dispatcher,
        fake_bot: FakeBot,
        session: AsyncSession,
        owner_id: str,
    ) -> None:
        await create_role(session, "devs")

        await DeleteRoleHandler.handle(
            owner_message("/deleterole devs", owner_id), dispatcher
        )

        with pytest.raises(NotFoundError):
            await RoleRepository(session).get_by_name("devs")
        assert "удалена" in fake_bot.texts[-1]

    @pytest.mark.parametrize("protected", ["admin", "botowner", "ADMIN"])
    async def test_protected_roles_cannot_be_deleted(
        self,
        protected: str,
        dispatcher: Dispatcher,
        fake_bot: FakeBot,
        session_factory: object,
        owner_id: str,
    ) -> None:
        await DeleteRoleHandler.handle(
            owner_message(f"/deleterole {protected}", owner_id), dispatcher
        )

        assert "нельзя удалить" in fake_bot.texts[-1]

    async def test_unknown_role_is_reported(
        self,
        dispatcher: Dispatcher,
        fake_bot: FakeBot,
        session_factory: object,
        owner_id: str,
    ) -> None:
        await DeleteRoleHandler.handle(
            owner_message("/deleterole nope", owner_id), dispatcher
        )
        assert "не существует" in fake_bot.texts[-1]

    async def test_assigned_role_asks_for_confirmation(
        self,
        dispatcher: Dispatcher,
        fake_bot: FakeBot,
        session: AsyncSession,
        owner_id: str,
    ) -> None:
        role = await create_role(session, "devs")
        user = await create_chat_user(session, "u@example.com")
        await assign_role(session, user.id, role.id)

        await DeleteRoleHandler.handle(
            owner_message("/deleterole devs", owner_id), dispatcher
        )

        (call,) = fake_bot.sent
        assert "Вы уверены" in call.text
        keyboard = json.loads(call.kwargs["inline_keyboard_markup"])
        button = keyboard[0][0]
        assert button["style"] == "attention"
        data = DeleteRoleCallbackData.model_validate_json(button["callbackData"])
        assert data.role == "devs"
        assert data.requested_by == owner_id
        assert await table_count(session, Role) == 1


class TestDeleteRoleConfirmation:
    """Подтверждение удаления роли кнопкой."""

    def callback_event(self, role: str, requested_by: str, sender: str) -> Event:
        """Callback-событие подтверждения."""
        return make_event(
            "callback_query",
            **{
                "from": {"userId": sender},
                "callbackData": DeleteRoleCallbackData(
                    role=role, requested_by=requested_by
                ).model_dump_json(),
            },
        )

    async def test_deletes_role_and_assignments(
        self, dispatcher: Dispatcher, fake_bot: FakeBot, session: AsyncSession
    ) -> None:
        role = await create_role(session, "devs")
        user = await create_chat_user(session, "u@example.com")
        await assign_role(session, user.id, role.id)

        await DeleteRoleConfirmation.handle(
            self.callback_event("devs", "1234567890", "1234567890"), dispatcher
        )

        assert await table_count(session, Role) == 0
        assert await table_count(session, RoleAssignment) == 0

    async def test_answers_query_and_edits_message(
        self, dispatcher: Dispatcher, fake_bot: FakeBot, session: AsyncSession
    ) -> None:
        await create_role(session, "devs")

        await DeleteRoleConfirmation.handle(
            self.callback_event("devs", "1234567890", "1234567890"), dispatcher
        )

        (answer,) = fake_bot.calls_of("answer_callback_query")
        assert "удалена" in answer.kwargs["text"]
        (edit,) = fake_bot.calls_of("edit_text")
        assert edit.kwargs["msg_id"] == "6752739791872001120"

    async def test_only_requester_can_confirm(
        self, dispatcher: Dispatcher, fake_bot: FakeBot, session: AsyncSession
    ) -> None:
        await create_role(session, "devs")

        await DeleteRoleConfirmation.handle(
            self.callback_event("devs", "1234567890", "9999999999"), dispatcher
        )

        (answer,) = fake_bot.calls_of("answer_callback_query")
        assert answer.kwargs["show_alert"] is True
        assert await table_count(session, Role) == 1

    async def test_already_deleted_role(
        self, dispatcher: Dispatcher, fake_bot: FakeBot, session_factory: object
    ) -> None:
        await DeleteRoleConfirmation.handle(
            self.callback_event("devs", "1234567890", "1234567890"), dispatcher
        )

        (answer,) = fake_bot.calls_of("answer_callback_query")
        assert "уже не существует" in answer.kwargs["text"]

    async def test_ignores_foreign_callback_data(
        self, dispatcher: Dispatcher, fake_bot: FakeBot
    ) -> None:
        event = make_event(
            "callback_query",
            callbackData=json.dumps(
                {"command": "start__showcommands", "requested_by": "1234567890"}
            ),
        )
        await DeleteRoleConfirmation.handle(event, dispatcher)
        assert fake_bot.calls == []


class TestAssignRole:
    """``/assignrole``."""

    async def test_assigns_role(
        self,
        dispatcher: Dispatcher,
        fake_bot: FakeBot,
        session: AsyncSession,
        owner_id: str,
    ) -> None:
        await create_role(session, "devs")

        await AssignRoleHandler.handle(
            owner_message("/assignrole u@example.com devs", owner_id), dispatcher
        )

        assert await table_count(session, RoleAssignment) == 1

    async def test_notifies_both_chat_and_user(
        self,
        dispatcher: Dispatcher,
        fake_bot: FakeBot,
        session: AsyncSession,
        owner_id: str,
    ) -> None:
        await create_role(session, "devs")

        await AssignRoleHandler.handle(
            owner_message("/assignrole u@example.com devs", owner_id), dispatcher
        )

        chats = [call.chat_id for call in fake_bot.sent]
        assert "681869378@chat.agent" in chats
        assert "u@example.com" in chats

    async def test_creates_user_if_missing(
        self,
        dispatcher: Dispatcher,
        fake_bot: FakeBot,
        session: AsyncSession,
        owner_id: str,
    ) -> None:
        from vkt_bot.core.repositories.user import ChatUserRepository

        await create_role(session, "devs")
        await AssignRoleHandler.handle(
            owner_message("/assignrole newbie@example.com devs", owner_id), dispatcher
        )

        assert await ChatUserRepository(session).get_or_none("newbie@example.com")

    async def test_unknown_role(
        self,
        dispatcher: Dispatcher,
        fake_bot: FakeBot,
        session_factory: object,
        owner_id: str,
    ) -> None:
        await AssignRoleHandler.handle(
            owner_message("/assignrole u@example.com nope", owner_id), dispatcher
        )
        assert "не существует" in fake_bot.texts[-1]

    async def test_botowner_role_cannot_be_assigned(
        self,
        dispatcher: Dispatcher,
        fake_bot: FakeBot,
        session: AsyncSession,
        owner_id: str,
    ) -> None:
        await create_role(session, "botowner")

        await AssignRoleHandler.handle(
            owner_message("/assignrole u@example.com botowner", owner_id), dispatcher
        )

        assert "нельзя назначить" in fake_bot.texts[-1]
        assert await table_count(session, RoleAssignment) == 0

    async def test_duplicate_assignment_is_reported(
        self,
        dispatcher: Dispatcher,
        fake_bot: FakeBot,
        session: AsyncSession,
        owner_id: str,
    ) -> None:
        role = await create_role(session, "devs")
        user = await create_chat_user(session, "u@example.com")
        await assign_role(session, user.id, role.id)

        await AssignRoleHandler.handle(
            owner_message("/assignrole u@example.com devs", owner_id), dispatcher
        )

        assert "уже назначена" in fake_bot.texts[-1]
        assert await table_count(session, RoleAssignment) == 1

    async def test_missing_arguments_raise(
        self, dispatcher: Dispatcher, session_factory: object, owner_id: str
    ) -> None:
        """Известный дефект: без второго аргумента падает на ``args[1]``."""
        with pytest.raises(IndexError):
            await AssignRoleHandler.handle(
                owner_message("/assignrole u@example.com", owner_id), dispatcher
            )

    async def test_role_manager_can_assign_managed_role(
        self,
        dispatcher: Dispatcher,
        fake_bot: FakeBot,
        session: AsyncSession,
    ) -> None:
        role = await create_role(session, "duty")
        manager = await create_chat_user(session, "lead@example.com")
        await add_role_manager(session, manager.id, role.id)

        event = make_event(
            "new_message",
            text="/assignrole u@example.com duty",
            **{"from": {"userId": manager.id}},
        )
        await AssignRoleHandler.handle(event, dispatcher)

        assert await table_count(session, RoleAssignment) == 1
        assert "назначена" in fake_bot.texts[0]

    async def test_role_manager_can_assign_self(
        self,
        dispatcher: Dispatcher,
        fake_bot: FakeBot,
        session: AsyncSession,
    ) -> None:
        role = await create_role(session, "duty")
        manager = await create_chat_user(session, "lead@example.com")
        await add_role_manager(session, manager.id, role.id)

        event = make_event(
            "new_message",
            text=f"/assignrole {manager.id} duty",
            **{"from": {"userId": manager.id}},
        )
        await AssignRoleHandler.handle(event, dispatcher)

        assert await table_count(session, RoleAssignment) == 1

    async def test_role_manager_cannot_assign_other_role(
        self,
        dispatcher: Dispatcher,
        fake_bot: FakeBot,
        session: AsyncSession,
    ) -> None:
        duty = await create_role(session, "duty")
        await create_role(session, "devs")
        manager = await create_chat_user(session, "lead@example.com")
        await add_role_manager(session, manager.id, duty.id)

        event = make_event(
            "new_message",
            text="/assignrole u@example.com devs",
            **{"from": {"userId": manager.id}},
        )
        await AssignRoleHandler.handle(event, dispatcher)

        assert "нет прав" in fake_bot.texts[-1]
        assert await table_count(session, RoleAssignment) == 0

    async def test_superuser_can_assign_role_via_command(
        self,
        dispatcher: Dispatcher,
        fake_bot: FakeBot,
        session: AsyncSession,
    ) -> None:
        await create_role(session, "devs")
        admin = await create_chat_user(session, "super@example.com", is_superuser=True)

        event = make_event(
            "new_message",
            text="/assignrole u@example.com devs",
            **{"from": {"userId": admin.id}},
        )
        await AssignRoleHandler.handle(event, dispatcher)

        assert await table_count(session, RoleAssignment) == 1


class TestRoleManagersCommands:
    """``/addrolemanager``, ``/removerolemanager``, ``/listrolemanagers``."""

    async def test_add_and_list_and_remove_manager(
        self,
        dispatcher: Dispatcher,
        fake_bot: FakeBot,
        session: AsyncSession,
        owner_id: str,
    ) -> None:
        await create_role(session, "duty")

        await AddRoleManagerHandler.handle(
            owner_message("/addrolemanager lead@example.com duty", owner_id), dispatcher
        )
        assert await table_count(session, RoleManager) == 1
        assert "назначен менеджером" in fake_bot.texts[0]

        await ListRoleManagersHandler.handle(
            make_event("new_message", text="/listrolemanagers duty"), dispatcher
        )
        assert "lead@example.com" in fake_bot.texts[-1]

        await RemoveRoleManagerHandler.handle(
            owner_message("/removerolemanager lead@example.com duty", owner_id),
            dispatcher,
        )
        assert await table_count(session, RoleManager) == 0
        assert "снят с управления" in fake_bot.texts[-1]

    async def test_cannot_add_manager_for_system_role(
        self,
        dispatcher: Dispatcher,
        fake_bot: FakeBot,
        session: AsyncSession,
        owner_id: str,
    ) -> None:
        await create_role(session, "admin")

        await AddRoleManagerHandler.handle(
            owner_message("/addrolemanager lead@example.com admin", owner_id),
            dispatcher,
        )

        assert "системной роли" in fake_bot.texts[-1]
        assert await table_count(session, RoleManager) == 0

    async def test_role_manager_can_revoke_managed_role(
        self,
        dispatcher: Dispatcher,
        fake_bot: FakeBot,
        session: AsyncSession,
    ) -> None:
        role = await create_role(session, "duty")
        manager = await create_chat_user(session, "lead@example.com")
        member = await create_chat_user(session, "u@example.com")
        await add_role_manager(session, manager.id, role.id)
        await assign_role(session, member.id, role.id)

        event = make_event(
            "new_message",
            text=f"/revokerole {member.id} duty",
            **{"from": {"userId": manager.id}},
        )
        await RevokeRoleHandler.handle(event, dispatcher)

        assert await table_count(session, RoleAssignment) == 0
        assert "отозвана" in fake_bot.texts[0]

    async def test_superuser_without_admin_role_can_manage_managers(
        self,
        dispatcher: Dispatcher,
        fake_bot: FakeBot,
        session: AsyncSession,
    ) -> None:
        await create_role(session, "duty")
        admin = await create_chat_user(session, "super@example.com", is_superuser=True)

        await AddRoleManagerHandler.handle(
            make_event(
                "new_message",
                text="/addrolemanager lead@example.com duty",
                **{"from": {"userId": admin.id}},
            ),
            dispatcher,
        )
        assert await table_count(session, RoleManager) == 1

        await RemoveRoleManagerHandler.handle(
            make_event(
                "new_message",
                text="/removerolemanager lead@example.com duty",
                **{"from": {"userId": admin.id}},
            ),
            dispatcher,
        )
        assert await table_count(session, RoleManager) == 0

    async def test_plain_user_cannot_add_manager(
        self,
        dispatcher: Dispatcher,
        fake_bot: FakeBot,
        session: AsyncSession,
    ) -> None:
        await create_role(session, "duty")

        await AddRoleManagerHandler.handle(
            make_event("new_message", text="/addrolemanager lead@example.com duty"),
            dispatcher,
        )
        assert "нет доступа" in fake_bot.texts[-1]
        assert await table_count(session, RoleManager) == 0


class TestRevokeRole:
    """``/revokerole``."""

    async def test_revokes_role(
        self,
        dispatcher: Dispatcher,
        fake_bot: FakeBot,
        session: AsyncSession,
        owner_id: str,
    ) -> None:
        role = await create_role(session, "devs")
        user = await create_chat_user(session, "u@example.com")
        await assign_role(session, user.id, role.id)

        await RevokeRoleHandler.handle(
            owner_message("/revokerole u@example.com devs", owner_id), dispatcher
        )

        assert await table_count(session, RoleAssignment) == 0
        assert "отозвана" in fake_bot.texts[-1]

    async def test_unknown_role(
        self,
        dispatcher: Dispatcher,
        fake_bot: FakeBot,
        session_factory: object,
        owner_id: str,
    ) -> None:
        await RevokeRoleHandler.handle(
            owner_message("/revokerole u@example.com nope", owner_id), dispatcher
        )
        assert "не существует" in fake_bot.texts[-1]

    async def test_botowner_role_cannot_be_revoked(
        self,
        dispatcher: Dispatcher,
        fake_bot: FakeBot,
        session: AsyncSession,
        owner_id: str,
    ) -> None:
        await create_role(session, "botowner")

        await RevokeRoleHandler.handle(
            owner_message("/revokerole u@example.com botowner", owner_id), dispatcher
        )

        assert "нельзя отозвать" in fake_bot.texts[-1]

    async def test_user_without_role(
        self,
        dispatcher: Dispatcher,
        fake_bot: FakeBot,
        session: AsyncSession,
        owner_id: str,
    ) -> None:
        await create_role(session, "devs")

        await RevokeRoleHandler.handle(
            owner_message("/revokerole u@example.com devs", owner_id), dispatcher
        )

        assert "нет роли" in fake_bot.texts[-1]


class TestListRoles:
    """``/listroles``."""

    async def test_lists_all_roles(
        self, dispatcher: Dispatcher, fake_bot: FakeBot, session: AsyncSession
    ) -> None:
        await create_role(session, "devs")
        await create_role(session, "qa")

        await ListRolesHandler.handle(
            make_event("new_message", text="/listroles"), dispatcher
        )

        text = fake_bot.texts[-1]
        assert "devs" in text
        assert "qa" in text

    async def test_lists_user_roles(
        self, dispatcher: Dispatcher, fake_bot: FakeBot, session: AsyncSession
    ) -> None:
        role = await create_role(session, "devs")
        user = await create_chat_user(session, "u@example.com")
        await assign_role(session, user.id, role.id)

        await ListRolesHandler.handle(
            make_event("new_message", text="/listroles u@example.com"), dispatcher
        )

        assert "роли пользователя u@example.com: devs" in fake_bot.texts[-1]

    async def test_unknown_user(
        self, dispatcher: Dispatcher, fake_bot: FakeBot, session_factory: object
    ) -> None:
        await ListRolesHandler.handle(
            make_event("new_message", text="/listroles ghost@example.com"), dispatcher
        )
        assert "не найден" in fake_bot.texts[-1]

    async def test_user_without_roles(
        self, dispatcher: Dispatcher, fake_bot: FakeBot, session: AsyncSession
    ) -> None:
        await create_chat_user(session, "u@example.com")

        await ListRolesHandler.handle(
            make_event("new_message", text="/listroles u@example.com"), dispatcher
        )

        assert "нет ролей" in fake_bot.texts[-1]

    async def test_does_not_require_admin(
        self, dispatcher: Dispatcher, fake_bot: FakeBot, session_factory: object
    ) -> None:
        await ListRolesHandler.handle(
            make_event("new_message", text="/listroles"), dispatcher
        )
        assert "нет доступа" not in fake_bot.texts[-1]


class TestListRoleMembers:
    """``/listrolemembers``."""

    async def test_lists_members(
        self, dispatcher: Dispatcher, fake_bot: FakeBot, session: AsyncSession
    ) -> None:
        role = await create_role(session, "devs")
        user = await create_chat_user(session, "u@example.com")
        await assign_role(session, user.id, role.id)

        await ListRoleMembersHandler.handle(
            make_event("new_message", text="/listrolemembers devs"), dispatcher
        )

        assert "u@example.com" in fake_bot.texts[-1]

    async def test_without_argument(
        self, dispatcher: Dispatcher, fake_bot: FakeBot, session_factory: object
    ) -> None:
        await ListRoleMembersHandler.handle(
            make_event("new_message", text="/listrolemembers"), dispatcher
        )
        assert "укажите" in fake_bot.texts[-1]

    async def test_unknown_role(
        self, dispatcher: Dispatcher, fake_bot: FakeBot, session_factory: object
    ) -> None:
        await ListRoleMembersHandler.handle(
            make_event("new_message", text="/listrolemembers nope"), dispatcher
        )
        assert "не найдена" in fake_bot.texts[-1]

    async def test_role_without_members(
        self, dispatcher: Dispatcher, fake_bot: FakeBot, session: AsyncSession
    ) -> None:
        await create_role(session, "devs")

        await ListRoleMembersHandler.handle(
            make_event("new_message", text="/listrolemembers devs"), dispatcher
        )

        assert "нет пользователей" in fake_bot.texts[-1]


class TestNotifyRoleIsTagged:
    """Упоминание роли через хештег."""

    def test_matches_hashtag(self, dispatcher: Dispatcher) -> None:
        event = make_event("new_message", text="Нужна помощь #devs")
        assert NotifyRoleIsTaggedHandler.check(event, dispatcher) is True

    def test_ignores_message_without_hashtag(self, dispatcher: Dispatcher) -> None:
        event = make_event("new_message", text="просто текст")
        assert NotifyRoleIsTaggedHandler.check(event, dispatcher) is False

    async def test_quotes_message_with_link_for_role_members(
        self, dispatcher: Dispatcher, fake_bot: FakeBot, session: AsyncSession
    ) -> None:
        chat = await create_chat(
            session, "681869378@chat.agent", title="Тестовая группа"
        )
        chat.invite_link = "https://myteam.mail.ru/profile/AoLKkepSyR2fO5to2xA"
        role = await create_role(session, "devs")
        user = await create_chat_user(session, "u@example.com")
        await assign_role(session, user.id, role.id)
        session.add(ChatMembership(chat_id=chat.id, user_id=user.id))
        await session.commit()

        event = make_event(
            "new_message", msgId="7723655807409061994", text="Нужна помощь #devs"
        )
        await NotifyRoleIsTaggedHandler.handle(event, dispatcher)

        (call,) = fake_bot.sent
        assert call.kwargs["chat_id"] == "u@example.com"
        assert "forward_chat_id" not in call.kwargs
        assert "Тестовая группа" in call.kwargs["text"]
        assert "<blockquote>Нужна помощь #devs</blockquote>" in call.kwargs["text"]
        assert call.kwargs["parse_mode"] == "HTML"
        assert (
            "https://myteam.mail.ru/message/v1/QW9MS2tlcFN5UjJmTzV0bzJ4QS83NzIzNjU1ODA3NDA5MDYxOTk0"
            in call.kwargs["inline_keyboard_markup"]
        )

    async def test_several_hashtags(
        self, dispatcher: Dispatcher, fake_bot: FakeBot, session: AsyncSession
    ) -> None:
        devs = await create_role(session, "devs")
        qa = await create_role(session, "qa")
        dev = await create_chat_user(session, "dev@example.com")
        tester = await create_chat_user(session, "qa@example.com")
        await assign_role(session, dev.id, devs.id)
        await assign_role(session, tester.id, qa.id)

        event = make_event("new_message", text="#devs и #qa, гляньте")
        await NotifyRoleIsTaggedHandler.handle(event, dispatcher)

        assert {call.kwargs["chat_id"] for call in fake_bot.sent} == {
            "dev@example.com",
            "qa@example.com",
        }

    async def test_unknown_hashtag_sends_nothing(
        self, dispatcher: Dispatcher, fake_bot: FakeBot, session_factory: object
    ) -> None:
        event = make_event("new_message", text="#nonexistent")
        await NotifyRoleIsTaggedHandler.handle(event, dispatcher)
        assert fake_bot.calls == []

    async def test_hashtag_at_the_start_of_message(
        self, dispatcher: Dispatcher, fake_bot: FakeBot, session: AsyncSession
    ) -> None:
        role = await create_role(session, "devs")
        user = await create_chat_user(session, "u@example.com")
        await assign_role(session, user.id, role.id)

        await NotifyRoleIsTaggedHandler.handle(
            make_event("new_message", text="#devs"), dispatcher
        )

        assert len(fake_bot.sent) == 1

    async def test_hashtag_inside_word_is_ignored(
        self, dispatcher: Dispatcher, fake_bot: FakeBot, session: AsyncSession
    ) -> None:
        role = await create_role(session, "devs")
        user = await create_chat_user(session, "u@example.com")
        await assign_role(session, user.id, role.id)

        event = make_event("new_message", text="mail#devs")
        await NotifyRoleIsTaggedHandler.handle(event, dispatcher)

        assert fake_bot.calls == []

    async def test_works_in_thread(
        self, dispatcher: Dispatcher, fake_bot: FakeBot, session: AsyncSession
    ) -> None:
        """В неизвестном треде шлём уведомление цитатой без пересылки."""
        role = await create_role(session, "devs")
        user = await create_chat_user(session, "u@example.com")
        await assign_role(session, user.id, role.id)
        fake_bot.results["threads_subscribers_get"] = ThreadSubscribersResponse(ok=True)

        event = make_event("new_message_in_thread", text="Гляньте, #devs")
        await NotifyRoleIsTaggedHandler.handle(event, dispatcher)

        (call,) = fake_bot.sent
        assert call.kwargs["chat_id"] == "u@example.com"
        assert "forward_chat_id" not in call.kwargs
        assert "<blockquote>Гляньте, #devs</blockquote>" in call.kwargs["text"]
        assert call.kwargs["parse_mode"] == "HTML"

    async def test_chat_without_title_is_not_named(
        self, dispatcher: Dispatcher, fake_bot: FakeBot, session: AsyncSession
    ) -> None:
        """Названия у события нет — не пишем в уведомление «None»."""
        role = await create_role(session, "devs")
        user = await create_chat_user(session, "u@example.com")
        await assign_role(session, user.id, role.id)

        await NotifyRoleIsTaggedHandler.handle(
            make_event("new_message_in_thread", text="#devs"), dispatcher
        )

        (call,) = fake_bot.sent
        assert call.kwargs["text"] == "Вас упомянули"

    async def test_title_is_taken_from_database(
        self, dispatcher: Dispatcher, fake_bot: FakeBot, session: AsyncSession
    ) -> None:
        """Событие без названия, но чат мы уже видели раньше."""
        role = await create_role(session, "devs")
        user = await create_chat_user(session, "u@example.com")
        await assign_role(session, user.id, role.id)
        chat = await create_chat(session, "2601@chat.agent")
        chat.title = "Релиз 1.2"
        await session.commit()

        await NotifyRoleIsTaggedHandler.handle(
            make_event("new_message_in_thread", text="#devs"), dispatcher
        )

        (call,) = fake_bot.sent
        assert "Релиз 1.2" in call.kwargs["text"]

    async def test_body_is_hidden_from_outsiders(
        self, dispatcher: Dispatcher, fake_bot: FakeBot, session: AsyncSession
    ) -> None:
        """Роль глобальна: носитель может не состоять в чате-источнике.

        Проверка работает там, где состав известен, — в обычном чате.
        """
        chat = await create_chat(
            session, "681869378@chat.agent", title="Тестовая группа"
        )
        chat.invite_link = "https://myteam.mail.ru/profile/AoLKkepSyR2fO5to2xA"
        role = await create_role(session, "devs")
        user = await create_chat_user(session, "outsider@example.com")
        await assign_role(session, user.id, role.id)
        await session.commit()

        await NotifyRoleIsTaggedHandler.handle(
            make_event("new_message", text="секрет #devs"), dispatcher
        )

        (plain,) = fake_bot.sent
        assert "секрет" not in plain.kwargs["text"]
        assert "inline_keyboard_markup" not in plain.kwargs

    async def test_thread_check_failure_is_visible_in_logs(
        self,
        dispatcher: Dispatcher,
        fake_bot: FakeBot,
        session: AsyncSession,
        caplog: pytest.LogCaptureFixture,
    ) -> None:
        """Сбой проверки — не «перед нами обычный чат».

        Раньше любая ошибка уходила в ``debug`` и была неотличима от
        ответа «это не тред». Отвечаем мы всё равно «обычный чат» —
        проверка по членству строже, — но в логах это видно.
        """
        role = await create_role(session, "devs")
        user = await create_chat_user(session, "outsider@example.com")
        await assign_role(session, user.id, role.id)
        fake_bot.errors["threads_subscribers_get"] = TimeoutError("нет связи")

        with caplog.at_level(logging.WARNING, logger="vkt_bot.handlers.roles"):
            await NotifyRoleIsTaggedHandler.handle(
                make_event("new_message", text="секрет #devs"), dispatcher
            )

        assert "thread.check_failed" in caplog.text
        (plain,) = fake_bot.sent
        assert "секрет" not in plain.kwargs["text"]

    async def test_refusal_other_than_not_a_thread_is_logged(
        self,
        dispatcher: Dispatcher,
        fake_bot: FakeBot,
        session: AsyncSession,
        caplog: pytest.LogCaptureFixture,
    ) -> None:
        """Отказ не про ``Incorrect threadId`` — повод для warning."""
        role = await create_role(session, "devs")
        user = await create_chat_user(session, "u@example.com")
        await assign_role(session, user.id, role.id)
        fake_bot.results["threads_subscribers_get"] = ThreadSubscribersResponse(
            ok=False, description="Forbidden"
        )

        with caplog.at_level(logging.WARNING, logger="vkt_bot.handlers.roles"):
            await NotifyRoleIsTaggedHandler.handle(
                make_event("new_message", text="#devs"), dispatcher
            )

        assert "thread.check_refused" in caplog.text

    async def test_regular_chat_does_not_look_like_a_failure(
        self,
        dispatcher: Dispatcher,
        fake_bot: FakeBot,
        session: AsyncSession,
        caplog: pytest.LogCaptureFixture,
    ) -> None:
        """``Incorrect threadId`` — ожидаемый ответ, а не повод для warning.

        Через эту проверку проходит каждое сообщение обычного чата.
        """
        role = await create_role(session, "devs")
        user = await create_chat_user(session, "u@example.com")
        await assign_role(session, user.id, role.id)

        with caplog.at_level(logging.WARNING, logger="vkt_bot.handlers.roles"):
            await NotifyRoleIsTaggedHandler.handle(
                make_event("new_message", text="#devs"), dispatcher
            )

        assert [r for r in caplog.records if r.name == "vkt_bot.handlers.roles"] == []

    async def test_thread_body_goes_to_every_role_holder(
        self, dispatcher: Dispatcher, fake_bot: FakeBot, session: AsyncSession
    ) -> None:
        """В обсуждении доступ проверить нечем — текст уходит всем.

        Подписчики треда — не его читатели: подписка опт-ин, а читать
        обсуждение может любой участник родительского чата. Пока доступ
        сверялся с этим списком, носитель роли получал в обсуждении голое
        «Вас упомянули»: членства у ``chatId`` треда нет, а пересылка из
        треда не проходит.
        """
        role = await create_role(session, "devs")
        user = await create_chat_user(session, "u@example.com")
        await assign_role(session, user.id, role.id)
        fake_bot.results["send_text"] = MsgResponse(ok=False, description="Bad request")
        # Носителя роли среди подписчиков нет, и в ``chat_memberships`` тоже.
        fake_bot.results["threads_subscribers_get"] = ThreadSubscribersResponse(
            ok=True, subscribers=[Subscriber(sn="someone@example.com")]
        )

        await NotifyRoleIsTaggedHandler.handle(
            make_event("new_message_in_thread", text="тест #devs"), dispatcher
        )

        (plain,) = fake_bot.sent
        assert "<blockquote>тест #devs</blockquote>" in plain.kwargs["text"]
        assert "Иван Иванов" in plain.kwargs["text"]

    async def test_thread_check_asks_for_a_single_page(
        self, dispatcher: Dispatcher, fake_bot: FakeBot, session: AsyncSession
    ) -> None:
        """Нужен только факт «это тред», а не список подписчиков."""
        role = await create_role(session, "devs")
        user = await create_chat_user(session, "u@example.com")
        await assign_role(session, user.id, role.id)

        await NotifyRoleIsTaggedHandler.handle(
            make_event("new_message_in_thread", text="#devs"), dispatcher
        )

        (check,) = fake_bot.calls_of("threads_subscribers_get")
        assert check.arg(0, "thread_id") == "2601@chat.agent"
        assert check.kwargs["page_size"] == 1

    async def test_known_thread_quotes_message_and_adds_link(
        self, dispatcher: Dispatcher, fake_bot: FakeBot, session: AsyncSession
    ) -> None:
        """Для известного треда шлём цитату реплики, группу и кнопку перехода."""
        parent_id = "694348323@chat.agent"
        thread_id = "2601@chat.agent"
        root_msg_id = "7600337959082000423"

        parent = await create_chat(session, parent_id, title="Команда")
        parent.invite_link = "https://myteam.mail.ru/profile/AoLKkepSyR2fO5to2xA"
        session.add(
            Thread(
                thread_id=thread_id,
                parent_chat_id=parent_id,
                root_msg_id=root_msg_id,
            )
        )
        role = await create_role(session, "devs")
        member = await create_chat_user(session, "member@example.com")
        outsider = await create_chat_user(session, "outsider@example.com")
        await assign_role(session, member.id, role.id)
        await assign_role(session, outsider.id, role.id)
        session.add(ChatMembership(chat_id=parent_id, user_id=member.id))
        await session.commit()

        await NotifyRoleIsTaggedHandler.handle(
            make_event(
                "new_message_in_thread",
                msgId="7723643893169782792",
                text="Гляньте, #devs",
            ),
            dispatcher,
        )

        # Лишний вызов threads/subscribers/get не нужен: тред уже известен.
        assert fake_bot.calls_of("threads_subscribers_get") == []

        by_user = {call.kwargs["chat_id"]: call for call in fake_bot.sent}
        member_call = by_user[member.id]
        assert 'в группе "Команда"' in member_call.kwargs["text"]
        assert "<blockquote>Гляньте, #devs</blockquote>" in member_call.kwargs["text"]
        assert member_call.kwargs["parse_mode"] == "HTML"
        assert "forward_chat_id" not in member_call.kwargs
        assert "forward_msg_id" not in member_call.kwargs
        assert (
            "https://myteam.mail.ru/message/v1/"
            in member_call.kwargs["inline_keyboard_markup"]
        )

        # Посторонний не получает ни текста реплики, ни пересылки корня, ни ссылки.
        outsider_call = by_user[outsider.id]
        assert 'в группе "Команда"' in outsider_call.kwargs["text"]
        assert "Гляньте, #devs" not in outsider_call.kwargs["text"]
        assert "forward_chat_id" not in outsider_call.kwargs
        assert "inline_keyboard_markup" not in outsider_call.kwargs

    def test_quoted_text_truncates_long_message(self) -> None:
        long_body = "а" * 200 + " #devs"
        event = make_event("new_message", text=long_body)

        rendered = NotifyRoleIsTaggedHandler.quoted_text("Вас упомянули", event)

        assert f"<blockquote>{'а' * 150}…</blockquote>" in rendered
