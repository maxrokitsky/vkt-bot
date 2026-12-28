from __future__ import annotations

import datetime
from typing import Any
from zoneinfo import ZoneInfo

import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from vkt_bot.core.models.chat import Chat, ChatMembership
from vkt_bot.core.models.reminder import (
    Reminder,
    ReminderDeliveryMode,
    ReminderStatus,
)
from vkt_bot.core.models.role import Role, RoleAssignment
from vkt_bot.core.models.user import ChatUser
from vkt_bot.core.reminders import (
    DeliveryResult,
    ReminderError,
    cancel_reminder,
    claim_due_reminders,
    create_reminder,
    deliver_reminder,
    ensure_mentions_in_text,
    ensure_utc,
    parse_remind_at,
    pause_reminder,
    recover_stale_processing,
    register_delivery_renderer,
    resolve_mention_user_ids,
    resume_reminder,
    retry_reminder,
    update_reminder,
    validate_cron,
)
from vkt_bot.core.repositories.reminder import ReminderRepository


def test_validate_cron_valid_and_interval_guard() -> None:
    tz = ZoneInfo("Europe/Moscow")
    assert validate_cron("0 10 * * 1-5", tz) == "0 10 * * 1-5"
    assert validate_cron("*/15 * * * *", tz) == "*/15 * * * *"

    with pytest.raises(ReminderError, match="15 минут"):
        validate_cron("* * * * *", tz)
    with pytest.raises(ReminderError, match="15 минут"):
        validate_cron("*/5 * * * *", tz)
    with pytest.raises(ReminderError, match="15 минут"):
        validate_cron("0,20,21 * * * *", tz)
    with pytest.raises(ReminderError, match="дату запуска"):
        validate_cron("0 0 31 2 *", tz)
    with pytest.raises(ReminderError, match="5 полей"):
        validate_cron("0 10 * *", tz)
    with pytest.raises(ReminderError, match="Некорректное"):
        validate_cron("99 10 * * *", tz)


def test_parse_remind_at_uses_unified_timezone() -> None:
    tz = ZoneInfo("Europe/Moscow")
    dt = parse_remind_at("2026-12-28T17:00:00", tz)
    assert dt == datetime.datetime(2026, 12, 28, 14, 0, tzinfo=datetime.UTC)

    dt_utc = parse_remind_at("2026-12-28T17:00:00Z", tz)
    assert dt_utc == datetime.datetime(2026, 12, 28, 17, 0, tzinfo=datetime.UTC)


def test_ensure_mentions_in_text() -> None:
    text = "Привет @[u1], пора на созвон"
    result = ensure_mentions_in_text(text, ["u1", "u2"])
    assert result.startswith("@[u2]\n")
    assert "@[u1]" in result

    unchanged = ensure_mentions_in_text("@[u1] @[u2] тест", ["u1", "u2"])
    assert unchanged == "@[u1] @[u2] тест"


async def test_create_update_pause_resume_cancel_lifecycle(
    session: AsyncSession,
) -> None:
    future = datetime.datetime.now(datetime.UTC) + datetime.timedelta(hours=2)
    rem = await create_reminder(
        session,
        chat_id="chat-1",
        created_by="u1@example.com",
        text="Проверить деплой",
        remind_at=future,
        recurrence_cron="0 10 * * 1-5",
        recurrence_label="По будням в 10:00",
    )
    assert rem.id is not None
    assert rem.mention_user_ids == ["u1@example.com"]
    assert rem.status == ReminderStatus.PENDING

    rem = await update_reminder(session, rem, text="Проверить деплой прод")
    assert rem.text == "Проверить деплой прод"

    rem = await pause_reminder(session, rem)
    assert rem.status == ReminderStatus.PAUSED

    rem = await resume_reminder(session, rem)
    assert rem.status == ReminderStatus.PENDING

    rem = await cancel_reminder(session, rem, cancelled_by="u1@example.com")
    assert rem.status == ReminderStatus.CANCELLED
    assert rem.cancelled_by == "u1@example.com"


async def test_create_reminder_rejects_past_time(session: AsyncSession) -> None:
    past = datetime.datetime.now(datetime.UTC) - datetime.timedelta(minutes=5)
    with pytest.raises(ReminderError, match="в будущем"):
        await create_reminder(
            session,
            chat_id="chat-1",
            created_by="u1@example.com",
            text="Поздно",
            remind_at=past,
        )


async def test_resolve_mentions_expands_roles_scoped_to_group_chat(
    session: AsyncSession,
) -> None:
    chat = Chat(id="grp@chat.agent", type="group", title="Dev")
    u1 = ChatUser(id="u1@example.com", first_name="Иван")
    u2 = ChatUser(id="u2@example.com", first_name="Пётр")
    u3 = ChatUser(id="u3@example.com", first_name="Посторонний")
    role = Role(name="backend")
    session.add_all([chat, u1, u2, u3, role])
    await session.flush()

    session.add_all(
        [
            ChatMembership(chat_id=chat.id, user_id=u1.id),
            ChatMembership(chat_id=chat.id, user_id=u2.id),
            RoleAssignment(role_id=role.id, user_id=u2.id),
            RoleAssignment(role_id=role.id, user_id=u3.id),
        ]
    )
    await session.flush()

    future = datetime.datetime.now(datetime.UTC) + datetime.timedelta(hours=1)
    rem = await create_reminder(
        session,
        chat_id=chat.id,
        created_by=u1.id,
        text="Релиз",
        remind_at=future,
        mention_user_ids=[u1.id],
        mention_role_ids=[str(role.id)],
    )
    resolved = await resolve_mention_user_ids(session, rem)
    # u1 — явное упоминание, u2 — из роли backend в этом чате, u3 — не в чате
    assert resolved == [u1.id, u2.id]


async def test_claim_due_and_recover_stale(session: AsyncSession) -> None:
    now = datetime.datetime.now(datetime.UTC)
    due = Reminder(
        chat_id="chat-1",
        created_by="u1@example.com",
        mention_user_ids=["u1@example.com"],
        mention_role_ids=[],
        text="Пора",
        remind_at=now - datetime.timedelta(minutes=1),
        delivery_mode=ReminderDeliveryMode.DIRECT,
        status=ReminderStatus.PENDING,
    )
    later = Reminder(
        chat_id="chat-1",
        created_by="u1@example.com",
        mention_user_ids=["u1@example.com"],
        mention_role_ids=[],
        text="Позже",
        remind_at=now + datetime.timedelta(hours=1),
        delivery_mode=ReminderDeliveryMode.DIRECT,
        status=ReminderStatus.PENDING,
    )
    stale = Reminder(
        chat_id="chat-1",
        created_by="u1@example.com",
        mention_user_ids=["u1@example.com"],
        mention_role_ids=[],
        text="Зависло",
        remind_at=now - datetime.timedelta(minutes=10),
        delivery_mode=ReminderDeliveryMode.DIRECT,
        status=ReminderStatus.PROCESSING,
        claimed_at=now - datetime.timedelta(minutes=10),
    )
    session.add_all([due, later, stale])
    await session.flush()

    recovered = await recover_stale_processing(session, now=now)
    assert recovered == 1
    assert stale.status == ReminderStatus.PENDING

    claimed = await claim_due_reminders(session, now=now)
    assert set(claimed) == {due.id, stale.id}
    assert later.id not in claimed
    assert due.status == ReminderStatus.PROCESSING


async def test_deliver_reminder_ai_and_fallback_and_recurrence(
    session: AsyncSession,
    fake_bot: Any,
) -> None:
    now = datetime.datetime.now(datetime.UTC)
    rem = Reminder(
        chat_id="chat-1",
        created_by="u1@example.com",
        mention_user_ids=["u1@example.com"],
        mention_role_ids=[],
        text="Стендап",
        remind_at=now - datetime.timedelta(minutes=1),
        recurrence_cron="0 10 * * *",
        delivery_mode=ReminderDeliveryMode.AGENT,
        status=ReminderStatus.PROCESSING,
        claimed_at=now,
    )
    session.add(rem)
    await session.commit()

    async def fake_renderer(
        _db: AsyncSession, _bot: Any, _rem: Reminder, _mentions: list[str]
    ) -> DeliveryResult:
        # Намеренно «забываем» @[u1@example.com], чтобы проверить автодобавление.
        return DeliveryResult(text="Пора на стендап!", is_html=True)

    register_delivery_renderer(fake_renderer)
    try:
        await deliver_reminder(fake_bot, rem.id)
    finally:
        register_delivery_renderer(None)

    assert len(fake_bot.texts) == 1
    assert "@[u1@example.com]" in fake_bot.texts[0]
    assert "стендап" in fake_bot.texts[0].lower()

    rem_id = rem.id
    session.expire_all()
    reloaded = await ReminderRepository(session).get_or_none(rem_id)
    assert reloaded is not None
    # Повторяющееся напоминание перепланировалось на следующий запуск
    assert reloaded.status == ReminderStatus.PENDING
    assert reloaded.run_count == 1
    assert ensure_utc(reloaded.remind_at) > now


async def test_deliver_reminder_falls_back_when_ai_errors(
    session: AsyncSession,
    fake_bot: Any,
) -> None:
    now = datetime.datetime.now(datetime.UTC)
    rem = Reminder(
        chat_id="chat-2",
        created_by="u1@example.com",
        mention_user_ids=["u1@example.com"],
        mention_role_ids=[],
        text="Выключить стенд",
        remind_at=now - datetime.timedelta(minutes=1),
        delivery_mode=ReminderDeliveryMode.AGENT,
        status=ReminderStatus.PROCESSING,
        claimed_at=now,
    )
    session.add(rem)
    await session.commit()

    async def broken_renderer(
        _db: AsyncSession, _bot: Any, _rem: Reminder, _mentions: list[str]
    ) -> DeliveryResult:
        raise RuntimeError("LLM timeout")

    register_delivery_renderer(broken_renderer)
    try:
        await deliver_reminder(fake_bot, rem.id)
    finally:
        register_delivery_renderer(None)

    assert len(fake_bot.texts) == 1
    assert "Выключить стенд" in fake_bot.texts[0]
    assert "@[u1@example.com]" in fake_bot.texts[0]

    rem_id = rem.id
    session.expire_all()
    reloaded = await ReminderRepository(session).get_or_none(rem_id)
    assert reloaded is not None
    assert reloaded.status == ReminderStatus.SENT
    assert reloaded.error and "AI fallback" in reloaded.error


async def test_retry_failed_reminder(session: AsyncSession) -> None:
    now = datetime.datetime.now(datetime.UTC)
    rem = Reminder(
        chat_id="chat-3",
        created_by="u1@example.com",
        mention_user_ids=["u1@example.com"],
        mention_role_ids=[],
        text="Повтор",
        remind_at=now - datetime.timedelta(minutes=5),
        delivery_mode=ReminderDeliveryMode.DIRECT,
        status=ReminderStatus.FAILED,
        attempts=3,
        error="API down",
    )
    session.add(rem)
    await session.flush()

    retried = await retry_reminder(session, rem)
    assert retried.status == ReminderStatus.PENDING
    assert retried.attempts == 0
    assert retried.error is None


async def test_resolve_mentions_empty_group_excludes_outsiders(
    session: AsyncSession,
) -> None:
    empty_chat = Chat(id="empty@chat.agent", type="group", title="Empty")
    outsider = ChatUser(id="outsider@example.com", first_name="Чужой")
    role = Role(name="ops")
    session.add_all([empty_chat, outsider, role])
    await session.flush()
    session.add(RoleAssignment(role_id=role.id, user_id=outsider.id))
    await session.flush()

    future = datetime.datetime.now(datetime.UTC) + datetime.timedelta(hours=1)
    rem = await create_reminder(
        session,
        chat_id=empty_chat.id,
        created_by="admin@example.com",
        text="Проверка",
        remind_at=future,
        mention_user_ids=[],
        mention_role_ids=[str(role.id)],
    )
    assert await resolve_mention_user_ids(session, rem) == []


async def test_update_reminder_rejects_remind_at_after_recurrence_end(
    session: AsyncSession,
) -> None:
    now = datetime.datetime.now(datetime.UTC)
    rem = await create_reminder(
        session,
        chat_id="chat-1",
        created_by="u1@example.com",
        text="Тест",
        remind_at=now + datetime.timedelta(hours=1),
        recurrence_cron="0 10 * * *",
        recurrence_end_at=now + datetime.timedelta(hours=2),
    )
    with pytest.raises(ReminderError, match="окончания повторов"):
        await update_reminder(session, rem, remind_at=now + datetime.timedelta(hours=3))


async def test_deliver_reminder_handles_send_exception_and_skips_pending(
    session: AsyncSession,
    fake_bot: Any,
) -> None:
    now = datetime.datetime.now(datetime.UTC)
    pending_rem = Reminder(
        chat_id="chat-p",
        created_by="u1@example.com",
        mention_user_ids=["u1@example.com"],
        mention_role_ids=[],
        text="Рано",
        remind_at=now + datetime.timedelta(hours=1),
        delivery_mode=ReminderDeliveryMode.DIRECT,
        status=ReminderStatus.PENDING,
    )
    proc_rem = Reminder(
        chat_id="chat-e",
        created_by="u1@example.com",
        mention_user_ids=["u1@example.com"],
        mention_role_ids=[],
        text="Сеть упала",
        remind_at=now - datetime.timedelta(minutes=1),
        delivery_mode=ReminderDeliveryMode.DIRECT,
        status=ReminderStatus.PROCESSING,
        claimed_at=now,
    )
    session.add_all([pending_rem, proc_rem])
    await session.commit()

    # PENDING не доставляется напрямую
    await deliver_reminder(fake_bot, pending_rem.id)
    assert fake_bot.texts == []

    # Исключение send_text переводит в retry (PENDING + attempts=1 + error)
    fake_bot.errors["send_text"] = TimeoutError("network timeout")
    proc_id = proc_rem.id
    await deliver_reminder(fake_bot, proc_id)
    session.expire_all()
    reloaded = await ReminderRepository(session).get_or_none(proc_id)
    assert reloaded is not None
    assert reloaded.status == ReminderStatus.PENDING
    assert reloaded.attempts == 1
    assert reloaded.error and "TimeoutError" in reloaded.error


async def test_create_and_deliver_reminder_without_text(
    session: AsyncSession,
    fake_bot: Any,
) -> None:
    future = datetime.datetime.now(datetime.UTC) + datetime.timedelta(hours=1)
    rem = await create_reminder(
        session,
        chat_id="chat-empty",
        created_by="u1@example.com",
        text=None,
        remind_at=future,
        delivery_mode=ReminderDeliveryMode.DIRECT,
    )
    assert rem.text is None

    # Очистка текста при обновлении тоже переводит его в None
    rem = await update_reminder(session, rem, text="Временный текст")
    assert rem.text == "Временный текст"
    rem = await update_reminder(session, rem, text="   ")
    assert rem.text is None

    # Доставка в прямом режиме не падает при text=None
    rem.remind_at = datetime.datetime.now(datetime.UTC) - datetime.timedelta(minutes=1)
    rem.status = ReminderStatus.PROCESSING
    await session.commit()

    await deliver_reminder(fake_bot, rem.id)
    assert len(fake_bot.texts) == 1
    assert "@[u1@example.com]" in fake_bot.texts[0]
    assert "Напоминание" in fake_bot.texts[0]
