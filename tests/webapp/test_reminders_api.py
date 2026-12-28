from __future__ import annotations

import datetime
from typing import Any

from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession

from vkt_bot.core.models.chat import Chat, ChatMembership
from vkt_bot.core.models.role import Role
from vkt_bot.core.models.user import ChatUser


async def test_reminders_api_visibility_and_permissions(
    client: AsyncClient,
    session: AsyncSession,
    make_auth_headers: Any,
    owner_id: str,
) -> None:
    admin = ChatUser(id=owner_id, first_name="Админ", is_superuser=True)
    alice = ChatUser(id="alice@example.com", first_name="Алиса")
    bob = ChatUser(id="bob@example.com", first_name="Боб")
    chat_a = Chat(id="chat-a@chat.agent", type="group", title="Чат А")
    chat_b = Chat(id="chat-b@chat.agent", type="group", title="Чат Б")
    role = Role(name="qa")
    session.add_all([admin, alice, bob, chat_a, chat_b, role])
    await session.flush()

    session.add_all(
        [
            ChatMembership(chat_id=chat_a.id, user_id=alice.id),
            ChatMembership(chat_id=chat_b.id, user_id=bob.id),
        ]
    )
    await session.commit()

    admin_headers = make_auth_headers(admin.id)
    alice_headers = make_auth_headers(alice.id)
    bob_headers = make_auth_headers(bob.id)

    remind_at = (
        datetime.datetime.now(datetime.UTC) + datetime.timedelta(hours=3)
    ).isoformat()

    # Алиса не может создать напоминание в чужом чате Б
    resp = await client.post(
        "/api/reminders",
        headers=alice_headers,
        json={"chat_id": chat_b.id, "text": "Спам", "remind_at": remind_at},
    )
    assert resp.status_code == 403

    # Алиса создаёт напоминание в своём чате А с упоминанием Боба и роли #qa
    resp = await client.post(
        "/api/reminders",
        headers=alice_headers,
        json={
            "chat_id": chat_a.id,
            "text": "Проверить релиз",
            "remind_at": remind_at,
            "mention_user_ids": [bob.id],
            "mention_role_ids": [str(role.id)],
            "recurrence_cron": "0 10 * * 1-5",
            "recurrence_label": "По будням в 10:00",
        },
    )
    assert resp.status_code == 201, resp.text
    created = resp.json()
    rem_id = created["id"]
    assert created["mention_roles"] == [{"id": str(role.id), "name": "qa"}]
    assert created["can_manage"] is True

    # Боб видит это напоминание (он упомянут), но не может его отменить
    resp = await client.get("/api/reminders", headers=bob_headers)
    assert resp.status_code == 200
    body = resp.json()
    assert body["total"] == 1
    assert body["items"][0]["id"] == rem_id
    assert body["items"][0]["can_manage"] is False

    resp = await client.post(f"/api/reminders/{rem_id}/cancel", headers=bob_headers)
    assert resp.status_code == 403

    # Алиса ставит на паузу и возобновляет
    resp = await client.post(f"/api/reminders/{rem_id}/pause", headers=alice_headers)
    assert resp.status_code == 200
    assert resp.json()["status"] == "paused"

    resp = await client.post(f"/api/reminders/{rem_id}/resume", headers=alice_headers)
    assert resp.status_code == 200
    assert resp.json()["status"] == "pending"

    # Обычный пользователь не может удалить запись (только админ)
    resp = await client.delete(f"/api/reminders/{rem_id}", headers=alice_headers)
    assert resp.status_code == 403

    # Явный null очищает recurrence_label
    resp = await client.patch(
        f"/api/reminders/{rem_id}",
        headers=alice_headers,
        json={"recurrence_label": None},
    )
    assert resp.status_code == 200
    assert resp.json()["recurrence_label"] is None

    # Символ '_' в user_id не должен работать как wildcard в LIKE
    underscore_user = ChatUser(id="a_b@example.com", first_name="Подчёркивание")
    other_user = ChatUser(id="axb@example.com", first_name="Другой")
    session.add_all([underscore_user, other_user])
    await session.commit()
    resp = await client.post(
        "/api/reminders",
        headers=admin_headers,
        json={
            "chat_id": other_user.id,
            "text": "Секрет для axb",
            "remind_at": remind_at,
            "mention_user_ids": [other_user.id],
        },
    )
    assert resp.status_code == 201
    resp = await client.get(
        "/api/reminders", headers=make_auth_headers(underscore_user.id)
    )
    assert resp.status_code == 200
    assert resp.json()["total"] == 0

    # Некорректный IANA-пояс отклоняется в bot-settings
    resp = await client.put(
        "/api/bot-settings/default_timezone",
        headers=admin_headers,
        json={"value": "Europe/Mosco"},
    )
    assert resp.status_code == 400

    # Админ видит всё и может удалить
    resp = await client.get("/api/reminders", headers=admin_headers)
    assert resp.status_code == 200
    assert resp.json()["total"] == 2

    resp = await client.delete(f"/api/reminders/{rem_id}", headers=admin_headers)
    assert resp.status_code == 204

    # Создание напоминания без текста через API
    resp = await client.post(
        "/api/reminders",
        headers=alice_headers,
        json={"chat_id": chat_a.id, "remind_at": remind_at},
    )
    assert resp.status_code == 201, resp.text
    assert resp.json()["text"] is None
