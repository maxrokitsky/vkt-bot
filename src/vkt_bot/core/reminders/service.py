"""Бизнес-логика напоминаний: валидация, таймзона, повторы и управление статусами."""

from __future__ import annotations

import datetime
from typing import TYPE_CHECKING
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from croniter import CroniterBadCronError, CroniterBadDateError, croniter

from vkt_bot.config import get_settings
from vkt_bot.core.events import Actor, EventType, emit
from vkt_bot.core.models.event import EntityType, EventSource
from vkt_bot.core.models.reminder import (
    Reminder,
    ReminderDeliveryMode,
    ReminderStatus,
)
from vkt_bot.core.repositories.bot_settings import BotSettingsRepository
from vkt_bot.core.repositories.reminder import (
    CreateReminderSchema,
    ReminderRepository,
)
from vkt_bot.core.repositories.thread import ThreadRepository

if TYPE_CHECKING:
    from sqlalchemy.ext.asyncio import AsyncSession

#: Ключ единой таймзоны бота в ``bot_settings``.
DEFAULT_TIMEZONE_SETTING_KEY = "default_timezone"

#: Ограничения и квоты.
MAX_ACTIVE_PER_USER = 30
MAX_ACTIVE_PER_CHAT = 50
MAX_MENTION_USERS = 15
MAX_MENTION_ROLES = 3
MAX_TEXT_LENGTH = 2000
MAX_CONTEXT_LENGTH = 2000
MIN_LEAD_SECONDS = 30
MAX_HORIZON_DAYS = 366
#: Минимальный интервал для повторяющегося cron (15 минут), чтобы исключить спам.
MIN_RECURRENCE_INTERVAL_SECONDS = 15 * 60


class ReminderError(ValueError):
    """Ошибка валидации или прав при работе с напоминанием."""


def ensure_utc(dt: datetime.datetime) -> datetime.datetime:
    """Привести datetime к timezone-aware UTC (защита от naive-дат в SQLite)."""
    if dt.tzinfo is None:
        return dt.replace(tzinfo=datetime.UTC)
    return dt.astimezone(datetime.UTC)


def parse_timezone(name: str) -> ZoneInfo:
    """Разобрать имя IANA-таймзоны или выбросить ``ReminderError``."""
    cleaned = name.strip()
    if not cleaned:
        msg = "Часовой пояс не может быть пустым."
        raise ReminderError(msg)
    try:
        return ZoneInfo(cleaned)
    except (ZoneInfoNotFoundError, KeyError, ValueError) as exc:
        msg = f"Неизвестный часовой пояс: {cleaned}"
        raise ReminderError(msg) from exc


async def get_bot_timezone(session: AsyncSession) -> ZoneInfo:
    """Единый часовой пояс бота: ``bot_settings`` → ``DEFAULT_TIMEZONE`` → ``Europe/Moscow``."""
    setting = await BotSettingsRepository(session).get_by_key(
        DEFAULT_TIMEZONE_SETTING_KEY
    )
    raw = (
        setting.value.strip()
        if setting and setting.value
        else get_settings().default_timezone
    )
    for candidate in (raw, get_settings().default_timezone, "Europe/Moscow", "UTC"):
        try:
            return ZoneInfo(candidate)
        except (ZoneInfoNotFoundError, KeyError, ValueError):
            continue
    return ZoneInfo("UTC")


def format_local_time(dt: datetime.datetime, tz: ZoneInfo) -> str:
    """Отформатировать дату/время для человека в указанной таймзоне."""
    local = ensure_utc(dt).astimezone(tz)
    return local.strftime("%d.%m.%Y %H:%M") + f" ({tz.key})"


def parse_remind_at(raw: str | datetime.datetime, tz: ZoneInfo) -> datetime.datetime:
    """Разобрать ISO-8601 строку или ``datetime`` в UTC.

    Если в строке нет смещения (например ``2026-12-28T17:00:00``),
    интерпретируем в единой таймзоне бота ``tz``.
    """
    if isinstance(raw, datetime.datetime):
        dt = raw
    else:
        text = raw.strip()
        if not text:
            msg = "Не указано время напоминания."
            raise ReminderError(msg)
        if text.endswith("Z"):
            text = text[:-1] + "+00:00"
        try:
            dt = datetime.datetime.fromisoformat(text)
        except ValueError as exc:
            msg = f"Некорректный формат даты/времени: {raw!r}. Нужен ISO-8601."
            raise ReminderError(msg) from exc
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=tz)
    return dt.astimezone(datetime.UTC)


def validate_cron(expr: str, tz: ZoneInfo) -> str:
    """Проверить 5-польное cron-выражение и минимальный интервал (>= 15 мин)."""
    cleaned = " ".join(expr.strip().split())
    parts = cleaned.split(" ")
    if len(parts) != 5:
        msg = (
            "Cron-выражение должно состоять из 5 полей "
            "(минута час день_месяца месяц день_недели), например «0 10 * * 1-5»."
        )
        raise ReminderError(msg)
    if not croniter.is_valid(cleaned):
        msg = f"Некорректное cron-выражение: {cleaned!r}."
        raise ReminderError(msg)

    base = datetime.datetime.now(tz).replace(minute=0, second=0, microsecond=0)
    try:
        it = croniter(cleaned, base)
        prev = it.get_next(datetime.datetime)
        # Проверяем серию соседних запусков (включая переход через час),
        # чтобы расписания вроде ``0,20,21 * * * *`` не обходили лимит 15 минут.
        for _ in range(24):
            nxt = it.get_next(datetime.datetime)
            if (nxt - prev).total_seconds() < MIN_RECURRENCE_INTERVAL_SECONDS:
                msg = (
                    "Повторяющееся напоминание не может срабатывать "
                    "чаще одного раза в 15 минут."
                )
                raise ReminderError(msg)
            prev = nxt
    except ReminderError:
        raise
    except (CroniterBadDateError, CroniterBadCronError, ValueError) as exc:
        msg = f"Некорректное расписание cron ({cleaned!r}): не удаётся вычислить дату запуска."
        raise ReminderError(msg) from exc
    return cleaned


def next_occurrence(
    cron_expr: str,
    tz: ZoneInfo,
    *,
    after: datetime.datetime | None = None,
) -> datetime.datetime:
    """Следующее время срабатывания cron-выражения в UTC (строго после ``after``)."""
    ref = ensure_utc(after or datetime.datetime.now(datetime.UTC)).astimezone(tz)
    try:
        it = croniter(cron_expr, ref)
        next_local: datetime.datetime = it.get_next(datetime.datetime)
    except ReminderError:
        raise
    except (CroniterBadDateError, CroniterBadCronError, ValueError) as exc:
        msg = f"Не удалось вычислить следующее срабатывание для cron {cron_expr!r}."
        raise ReminderError(msg) from exc
    return ensure_utc(next_local)


def _dedupe_strs(values: list[str] | None) -> list[str]:
    if not values:
        return []
    result: list[str] = []
    seen: set[str] = set()
    for raw in values:
        cleaned = raw.strip()
        if cleaned and cleaned not in seen:
            seen.add(cleaned)
            result.append(cleaned)
    return result


def _dedupe_role_ids(values: list[str] | None) -> list[str]:
    if not values:
        return []
    result: list[str] = []
    seen: set[str] = set()
    for val in values:
        cleaned = str(val).strip()
        if cleaned and cleaned not in seen:
            seen.add(cleaned)
            result.append(cleaned)
    return result


def _validate_remind_at(
    remind_at_utc: datetime.datetime,
    *,
    tz: ZoneInfo | None = None,
    now: datetime.datetime | None = None,
) -> None:
    current = ensure_utc(now or datetime.datetime.now(datetime.UTC))
    if remind_at_utc < current + datetime.timedelta(seconds=MIN_LEAD_SECONDS):
        now_label = (
            format_local_time(current, tz)
            if tz is not None
            else current.strftime("%d.%m.%Y %H:%M UTC")
        )
        msg = (
            "Время напоминания должно быть в будущем (минимум через 1 минуту). "
            f"Сейчас {now_label}."
        )
        raise ReminderError(msg)
    if remind_at_utc > current + datetime.timedelta(days=MAX_HORIZON_DAYS):
        msg = f"Нельзя запланировать напоминание больше чем на {MAX_HORIZON_DAYS} дней вперёд."
        raise ReminderError(msg)


async def create_reminder(
    session: AsyncSession,
    *,
    chat_id: str,
    created_by: str,
    text: str | None = None,
    remind_at: datetime.datetime | None = None,
    mention_user_ids: list[str] | None = None,
    mention_role_ids: list[str] | None = None,
    context_summary: str | None = None,
    source_msg_id: str | None = None,
    recurrence_cron: str | None = None,
    recurrence_label: str | None = None,
    recurrence_end_at: datetime.datetime | None = None,
    delivery_mode: ReminderDeliveryMode = ReminderDeliveryMode.AGENT,
    actor: Actor | None = None,
    source: EventSource = EventSource.BOT,
    check_quotas: bool = True,
) -> Reminder:
    """Создать напоминание, провалидировать поля/квоты и записать событие."""
    cleaned_text = (text or "").strip() or None
    if cleaned_text and len(cleaned_text) > MAX_TEXT_LENGTH:
        msg = (
            f"Текст напоминания слишком длинный (максимум {MAX_TEXT_LENGTH} символов)."
        )
        raise ReminderError(msg)

    cleaned_context = (context_summary or "").strip() or None
    if cleaned_context and len(cleaned_context) > MAX_CONTEXT_LENGTH:
        cleaned_context = cleaned_context[:MAX_CONTEXT_LENGTH]

    tz = await get_bot_timezone(session)
    cleaned_cron: str | None = None
    if recurrence_cron and recurrence_cron.strip():
        cleaned_cron = validate_cron(recurrence_cron, tz)

    if remind_at is None:
        if cleaned_cron is None:
            msg = "Нужно указать время напоминания или cron-расписание."
            raise ReminderError(msg)
        remind_at_utc = next_occurrence(cleaned_cron, tz)
    else:
        remind_at_utc = ensure_utc(remind_at)
        _validate_remind_at(remind_at_utc, tz=tz)

    end_at_utc = ensure_utc(recurrence_end_at) if recurrence_end_at else None
    if end_at_utc is not None and end_at_utc <= remind_at_utc:
        msg = "Дата окончания повторов должна быть позже первого срабатывания."
        raise ReminderError(msg)

    users = _dedupe_strs(mention_user_ids)
    roles = _dedupe_role_ids(mention_role_ids)
    if not users and not roles:
        users = [created_by]
    if len(users) > MAX_MENTION_USERS:
        msg = f"Слишком много упоминаний пользователей (максимум {MAX_MENTION_USERS})."
        raise ReminderError(msg)
    if len(roles) > MAX_MENTION_ROLES:
        msg = f"Слишком много упоминаний ролей (максимум {MAX_MENTION_ROLES})."
        raise ReminderError(msg)

    repo = ReminderRepository(session)
    if check_quotas:
        if await repo.count_active_by_user(created_by) >= MAX_ACTIVE_PER_USER:
            msg = f"Достигнут лимит активных напоминаний на пользователя ({MAX_ACTIVE_PER_USER})."
            raise ReminderError(msg)
        if await repo.count_active_by_chat(chat_id) >= MAX_ACTIVE_PER_CHAT:
            msg = (
                f"Достигнут лимит активных напоминаний на чат ({MAX_ACTIVE_PER_CHAT})."
            )
            raise ReminderError(msg)

    thread_row = await ThreadRepository(session).get_by_thread_id(chat_id)
    parent_chat_id = thread_row.parent_chat_id if thread_row is not None else None

    reminder = await repo.create(
        CreateReminderSchema(
            chat_id=chat_id,
            parent_chat_id=parent_chat_id,
            source_msg_id=source_msg_id,
            created_by=created_by,
            mention_user_ids=users,
            mention_role_ids=roles,
            text=cleaned_text,
            context_summary=cleaned_context,
            remind_at=remind_at_utc,
            recurrence_cron=cleaned_cron,
            recurrence_label=(recurrence_label or "").strip()[:128] or None,
            recurrence_end_at=end_at_utc,
            delivery_mode=delivery_mode,
            status=ReminderStatus.PENDING,
        )
    )
    await session.flush()

    await emit(
        session,
        EventType.REMINDER_CREATED,
        actor=actor,
        source=source,
        chat_id=parent_chat_id or chat_id,
        entity=(EntityType.REMINDER, str(reminder.id)),
        payload={
            "remind_at": format_local_time(remind_at_utc, tz),
            "recurring": bool(cleaned_cron),
            "text": (cleaned_text or "")[:120],
        },
    )
    return reminder


async def update_reminder(
    session: AsyncSession,
    reminder: Reminder,
    *,
    text: str | None = None,
    clear_text: bool = False,
    remind_at: datetime.datetime | None = None,
    mention_user_ids: list[str] | None = None,
    mention_role_ids: list[str] | None = None,
    recurrence_cron: str | None = None,
    clear_recurrence: bool = False,
    recurrence_label: str | None = None,
    clear_recurrence_label: bool = False,
    recurrence_end_at: datetime.datetime | None = None,
    clear_recurrence_end_at: bool = False,
    delivery_mode: ReminderDeliveryMode | None = None,
    actor: Actor | None = None,
    source: EventSource = EventSource.PANEL,
) -> Reminder:
    """Обновить параметры активного или приостановленного напоминания."""
    if reminder.status not in (
        ReminderStatus.PENDING,
        ReminderStatus.PAUSED,
        ReminderStatus.FAILED,
    ):
        msg = f"Нельзя изменить напоминание в статусе «{reminder.status.value}»."
        raise ReminderError(msg)

    tz = await get_bot_timezone(session)

    if clear_text:
        reminder.text = None
    elif text is not None:
        cleaned_text = text.strip() or None
        if cleaned_text and len(cleaned_text) > MAX_TEXT_LENGTH:
            msg = f"Текст напоминания слишком длинный (максимум {MAX_TEXT_LENGTH} символов)."
            raise ReminderError(msg)
        reminder.text = cleaned_text

    if clear_recurrence:
        reminder.recurrence_cron = None
        reminder.recurrence_label = None
        reminder.recurrence_end_at = None
    elif recurrence_cron is not None:
        cleaned_cron = recurrence_cron.strip()
        if cleaned_cron:
            reminder.recurrence_cron = validate_cron(cleaned_cron, tz)
        else:
            reminder.recurrence_cron = None
            reminder.recurrence_label = None

    if clear_recurrence_label and not clear_recurrence:
        reminder.recurrence_label = None
    elif recurrence_label is not None and not clear_recurrence:
        reminder.recurrence_label = recurrence_label.strip()[:128] or None

    if remind_at is not None:
        remind_at_utc = ensure_utc(remind_at)
        _validate_remind_at(remind_at_utc, tz=tz)
        reminder.remind_at = remind_at_utc

    if clear_recurrence_end_at:
        reminder.recurrence_end_at = None
    elif recurrence_end_at is not None:
        reminder.recurrence_end_at = ensure_utc(recurrence_end_at)

    if reminder.recurrence_end_at is not None and ensure_utc(
        reminder.recurrence_end_at
    ) <= ensure_utc(reminder.remind_at):
        msg = "Дата окончания повторов должна быть позже ближайшего срабатывания."
        raise ReminderError(msg)

    if mention_user_ids is not None:
        users = _dedupe_strs(mention_user_ids)
        if len(users) > MAX_MENTION_USERS:
            msg = f"Слишком много упоминаний пользователей (максимум {MAX_MENTION_USERS})."
            raise ReminderError(msg)
        reminder.mention_user_ids = users

    if mention_role_ids is not None:
        roles = _dedupe_role_ids(mention_role_ids)
        if len(roles) > MAX_MENTION_ROLES:
            msg = f"Слишком много упоминаний ролей (максимум {MAX_MENTION_ROLES})."
            raise ReminderError(msg)
        reminder.mention_role_ids = roles

    if not reminder.mention_user_ids and not reminder.mention_role_ids:
        reminder.mention_user_ids = [reminder.created_by]

    if delivery_mode is not None:
        reminder.delivery_mode = delivery_mode

    reminder.updated_at = datetime.datetime.now(datetime.UTC)
    session.add(reminder)
    await session.flush()

    await emit(
        session,
        EventType.REMINDER_UPDATED,
        actor=actor,
        source=source,
        chat_id=reminder.parent_chat_id or reminder.chat_id,
        entity=(EntityType.REMINDER, str(reminder.id)),
        payload={"text": (reminder.text or "")[:120]},
    )
    return reminder


async def cancel_reminder(
    session: AsyncSession,
    reminder: Reminder,
    *,
    cancelled_by: str,
    actor: Actor | None = None,
    source: EventSource = EventSource.PANEL,
) -> Reminder:
    """Отменить напоминание."""
    if reminder.status in (ReminderStatus.SENT, ReminderStatus.CANCELLED):
        msg = f"Напоминание #{reminder.id} уже в статусе «{reminder.status.value}»."
        raise ReminderError(msg)

    now = datetime.datetime.now(datetime.UTC)
    reminder.status = ReminderStatus.CANCELLED
    reminder.cancelled_at = now
    reminder.cancelled_by = cancelled_by
    reminder.claimed_at = None
    reminder.updated_at = now
    session.add(reminder)
    await session.flush()

    await emit(
        session,
        EventType.REMINDER_CANCELLED,
        actor=actor,
        source=source,
        chat_id=reminder.parent_chat_id or reminder.chat_id,
        entity=(EntityType.REMINDER, str(reminder.id)),
        payload={"text": (reminder.text or "")[:120]},
    )
    return reminder


async def pause_reminder(
    session: AsyncSession,
    reminder: Reminder,
    *,
    actor: Actor | None = None,
    source: EventSource = EventSource.PANEL,
) -> Reminder:
    """Поставить повторяющееся или ожидающее напоминание на паузу."""
    if reminder.status != ReminderStatus.PENDING:
        msg = "На паузу можно поставить только ожидающее напоминание."
        raise ReminderError(msg)
    reminder.status = ReminderStatus.PAUSED
    reminder.claimed_at = None
    reminder.updated_at = datetime.datetime.now(datetime.UTC)
    session.add(reminder)
    await session.flush()

    await emit(
        session,
        EventType.REMINDER_PAUSED,
        actor=actor,
        source=source,
        chat_id=reminder.parent_chat_id or reminder.chat_id,
        entity=(EntityType.REMINDER, str(reminder.id)),
        payload={"text": (reminder.text or "")[:120]},
    )
    return reminder


async def resume_reminder(
    session: AsyncSession,
    reminder: Reminder,
    *,
    actor: Actor | None = None,
    source: EventSource = EventSource.PANEL,
) -> Reminder:
    """Возобновить напоминание с паузы.

    Если ``remind_at`` уже в прошлом и задан ``recurrence_cron``, пересчитывает
    следующее ближайшее время срабатывания.
    """
    if reminder.status != ReminderStatus.PAUSED:
        msg = "Возобновить можно только напоминание на паузе."
        raise ReminderError(msg)

    now = datetime.datetime.now(datetime.UTC)
    if ensure_utc(reminder.remind_at) <= now:
        if reminder.recurrence_cron:
            tz = await get_bot_timezone(session)
            next_dt = next_occurrence(reminder.recurrence_cron, tz, after=now)
            if reminder.recurrence_end_at and next_dt > ensure_utc(
                reminder.recurrence_end_at
            ):
                msg = "Срок действия повторов уже истёк."
                raise ReminderError(msg)
            reminder.remind_at = next_dt
        else:
            reminder.remind_at = now + datetime.timedelta(minutes=1)

    reminder.status = ReminderStatus.PENDING
    reminder.attempts = 0
    reminder.error = None
    reminder.updated_at = now
    session.add(reminder)
    await session.flush()

    await emit(
        session,
        EventType.REMINDER_RESUMED,
        actor=actor,
        source=source,
        chat_id=reminder.parent_chat_id or reminder.chat_id,
        entity=(EntityType.REMINDER, str(reminder.id)),
        payload={"text": (reminder.text or "")[:120]},
    )
    return reminder


async def retry_reminder(
    session: AsyncSession,
    reminder: Reminder,
) -> Reminder:
    """Вернуть упавшее напоминание в очередь на ближайшую минуту."""
    if reminder.status != ReminderStatus.FAILED:
        msg = "Повторить можно только напоминание со статусом «failed»."
        raise ReminderError(msg)
    now = datetime.datetime.now(datetime.UTC)
    reminder.status = ReminderStatus.PENDING
    reminder.attempts = 0
    reminder.claimed_at = None
    reminder.error = None
    reminder.remind_at = now
    reminder.updated_at = now
    session.add(reminder)
    await session.flush()
    return reminder
