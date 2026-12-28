"""Доставка напоминаний: раскрытие ролей, ИИ-рендерер, гарантия упоминаний и фолбэк."""

from __future__ import annotations

import asyncio
import dataclasses
import datetime
import html
import uuid
from collections.abc import Awaitable, Callable
from typing import TYPE_CHECKING

import sqlalchemy as sa
import structlog

from vkt_bot.core.events import Actor, EventType, emit
from vkt_bot.core.models.chat import Chat, ChatMembership
from vkt_bot.core.models.event import EntityType, EventSource
from vkt_bot.core.models.reminder import (
    Reminder,
    ReminderDeliveryMode,
    ReminderStatus,
)
from vkt_bot.core.models.role import RoleAssignment
from vkt_bot.core.repositories.chat import ChatRepository
from vkt_bot.core.repositories.reminder import ReminderRepository
from vkt_bot.db.session import async_session
from vkt_bot.utils.links import build_message_url, build_thread_message_url

from .service import ensure_utc, get_bot_timezone, next_occurrence

if TYPE_CHECKING:
    from sqlalchemy.ext.asyncio import AsyncSession

    from vkteams_client import VKTeams

logger = structlog.get_logger("vkt_bot.reminders.delivery")

#: Потолок упоминаний в одном сообщении (явные + раскрытые из ролей).
MAX_RESOLVED_MENTIONS = 30
#: Пауза перед повторной попыткой при ошибке отправки в VK Teams API.
RETRY_DELAY_MINUTES = 2


@dataclasses.dataclass(slots=True)
class DeliveryResult:
    """Результат генерации текста напоминания ИИ-рендерером."""

    text: str
    agent_session_id: uuid.UUID | None = None
    is_html: bool = False


#: Хук, который регистрирует плагин ``vkt_ai`` в ``install()``.
#: Ядро не импортирует плагины напрямую.
ReminderDeliveryRenderer = Callable[
    ["AsyncSession", "VKTeams", Reminder, list[str]],
    Awaitable[DeliveryResult | None],
]

_delivery_renderer: ReminderDeliveryRenderer | None = None


def register_delivery_renderer(renderer: ReminderDeliveryRenderer | None) -> None:
    """Зарегистрировать (или сбросить в тестах) ИИ-рендерер доставки напоминаний."""
    global _delivery_renderer
    _delivery_renderer = renderer


async def resolve_mention_user_ids(
    session: AsyncSession,
    reminder: Reminder,
) -> list[str]:
    """Собрать итоговый список ``user_id`` для упоминания в момент доставки.

    Состав ролей раскрывается именно в момент срабатывания, чтобы повторяющиеся
    напоминания всегда пинговали актуальных участников. Для групповых чатов
    (и тредов с известным родителем) участники ролей пересекаются с составом
    чата, чтобы не пинговать посторонних.
    """
    result: list[str] = []
    seen: set[str] = set()

    for uid in reminder.mention_user_ids or ():
        cleaned = str(uid).strip()
        if cleaned and cleaned not in seen:
            seen.add(cleaned)
            result.append(cleaned)

    role_uuids: list[uuid.UUID] = []
    for raw_rid in reminder.mention_role_ids or ():
        try:
            role_uuids.append(uuid.UUID(str(raw_rid)))
        except ValueError:
            continue
    if role_uuids:
        stmt = sa.select(RoleAssignment.user_id).where(
            RoleAssignment.role_id.in_(role_uuids)
        )
        role_user_ids = list((await session.scalars(stmt)).all())

        # Если целевой чат — группа (или тред с известным родителем),
        # ограничиваем раскрытие роли участниками этого чата.
        scope_chat_id = reminder.parent_chat_id or reminder.chat_id
        chat = await ChatRepository(session).get_or_none(scope_chat_id)
        member_ids: set[str] | None = None
        if chat is not None and chat.type != "private":
            m_stmt = sa.select(ChatMembership.user_id).where(
                ChatMembership.chat_id == scope_chat_id
            )
            member_ids = set((await session.scalars(m_stmt)).all())

        for uid in role_user_ids:
            if member_ids is not None and uid not in member_ids:
                continue
            if uid not in seen:
                seen.add(uid)
                result.append(uid)

    return result[:MAX_RESOLVED_MENTIONS]


def ensure_mentions_in_text(text: str, user_ids: list[str]) -> str:
    """Гарантировать, что все ``@[user_id]`` присутствуют в тексте сообщения."""
    missing = [f"@[{uid}]" for uid in user_ids if f"@[{uid}]" not in text]
    if not missing:
        return text
    prefix = " ".join(missing)
    return f"{prefix}\n{text}" if text else prefix


async def _source_message_link(session: AsyncSession, reminder: Reminder) -> str | None:
    """Собрать прямую ссылку на исходное сообщение, если известен ``invite_link``."""
    if not reminder.source_msg_id:
        return None
    chat_id = reminder.parent_chat_id or reminder.chat_id
    chat: Chat | None = await ChatRepository(session).get_or_none(chat_id)
    if chat is None or not chat.invite_link:
        return None
    if reminder.parent_chat_id:
        # Для треда нужна root_msg_id — если её нет, ссылка на корень не строится.
        from vkt_bot.core.repositories.thread import ThreadRepository

        thread = await ThreadRepository(session).get_by_thread_id(reminder.chat_id)
        if thread is not None:
            return build_thread_message_url(
                chat.invite_link, thread.root_msg_id, reminder.source_msg_id
            )
        return None
    return build_message_url(chat.invite_link, reminder.source_msg_id)


def format_direct_reminder(
    reminder: Reminder,
    mention_user_ids: list[str],
    *,
    source_link: str | None = None,
) -> str:
    """Шаблонное сообщение для прямого режима или фолбэка при сбое ИИ."""
    mentions = " ".join(f"@[{uid}]" for uid in mention_user_ids)
    header = f"⏰ Напоминание для {mentions}" if mentions else "⏰ Напоминание"
    lines = [header]
    if reminder.text:
        lines.append(reminder.text)
    elif reminder.context_summary:
        lines.append(reminder.context_summary)
    if source_link:
        lines.append(f"Контекст: {source_link}")
    return "\n".join(lines)


async def _send_message(
    bot: VKTeams,
    chat_id: str,
    text: str,
    *,
    is_html: bool = False,
) -> tuple[str | None, str | None]:
    """Отправить сообщение в чат. Возвращает ``(msg_id, error_reason)``."""
    try:
        if is_html:
            resp = await bot.send_text(chat_id=chat_id, text=text, parse_mode="HTML")
            if resp is not None and resp.ok:
                return resp.msgId, None
            # Фолбэк на plain text, если разметка не принята API.
            plain = html.unescape(text)
            fallback = await bot.send_text(chat_id=chat_id, text=plain)
            if fallback is not None and fallback.ok:
                return fallback.msgId, None
            reason = getattr(fallback, "description", None) or getattr(
                resp, "description", None
            )
            return None, reason or "send_text failed"

        resp = await bot.send_text(chat_id=chat_id, text=text)
        if resp is not None and resp.ok:
            return resp.msgId, None
        reason = getattr(resp, "description", None) or "send_text failed"
        return None, reason
    except asyncio.CancelledError:
        raise
    except Exception as exc:
        logger.warning("reminder.send_exception", chat_id=chat_id, exc_info=True)
        return None, f"{type(exc).__name__}: {exc}"


async def deliver_reminder(bot: VKTeams, reminder_id: int) -> None:
    """Доставить напоминание в чат и обновить его состояние в БД."""
    async with async_session() as session:
        repo = ReminderRepository(session)
        reminder = await repo.get_or_none(reminder_id)
        if reminder is None:
            logger.warning("reminder.not_found", reminder_id=reminder_id)
            return
        if reminder.status != ReminderStatus.PROCESSING:
            logger.info(
                "reminder.skip_status",
                reminder_id=reminder_id,
                status=reminder.status.value,
            )
            return

        expected_claimed_at = (
            ensure_utc(reminder.claimed_at) if reminder.claimed_at else None
        )
        mentions = await resolve_mention_user_ids(session, reminder)
        source_link = await _source_message_link(session, reminder)

        fallback_error: str | None = None
        rendered: DeliveryResult | None = None
        if (
            reminder.delivery_mode == ReminderDeliveryMode.AGENT
            and _delivery_renderer is not None
        ):
            try:
                rendered = await _delivery_renderer(session, bot, reminder, mentions)
            except Exception as exc:
                logger.warning(
                    "reminder.ai_render_failed",
                    reminder_id=reminder_id,
                    exc_info=True,
                )
                fallback_error = f"AI fallback: {type(exc).__name__}: {exc}"

        if rendered is not None and rendered.text.strip():
            outgoing_text = ensure_mentions_in_text(rendered.text.strip(), mentions)
            is_html = rendered.is_html
            agent_session_id = rendered.agent_session_id
        else:
            outgoing_text = format_direct_reminder(
                reminder, mentions, source_link=source_link
            )
            is_html = False
            agent_session_id = None

        chat_id = reminder.chat_id
        parent_chat_id = reminder.parent_chat_id

    # Сетевой вызов строго вне транзакции БД.
    msg_id, send_error = await _send_message(
        bot, chat_id, outgoing_text, is_html=is_html
    )

    async with async_session() as session:
        repo = ReminderRepository(session)
        reminder = await repo.get_or_none(reminder_id)
        if reminder is None:
            return
        current_claimed_at = (
            ensure_utc(reminder.claimed_at) if reminder.claimed_at else None
        )
        if (
            reminder.status != ReminderStatus.PROCESSING
            or current_claimed_at != expected_claimed_at
        ):
            # Запись успели отменить, поставить на паузу или перезахватить —
            # не перезаписываем её статус.
            logger.info(
                "reminder.claim_lost",
                reminder_id=reminder_id,
                status=reminder.status.value,
            )
            return

        now = datetime.datetime.now(datetime.UTC)
        reminder.claimed_at = None
        reminder.updated_at = now

        if send_error is not None:
            reminder.attempts += 1
            reminder.error = send_error[:500]
            if reminder.attempts < reminder.max_attempts:
                reminder.status = ReminderStatus.PENDING
                reminder.remind_at = now + datetime.timedelta(
                    minutes=RETRY_DELAY_MINUTES
                )
                logger.warning(
                    "reminder.retry_scheduled",
                    reminder_id=reminder_id,
                    attempt=reminder.attempts,
                    reason=send_error,
                )
            else:
                reminder.status = ReminderStatus.FAILED
                await emit(
                    session,
                    EventType.REMINDER_FAILED,
                    actor=Actor.system(),
                    source=EventSource.SYSTEM,
                    chat_id=parent_chat_id or chat_id,
                    entity=(EntityType.REMINDER, str(reminder.id)),
                    payload={"reason": send_error[:300]},
                )
                logger.error(
                    "reminder.failed",
                    reminder_id=reminder_id,
                    reason=send_error,
                )
            session.add(reminder)
            await session.commit()
            return

        reminder.run_count += 1
        reminder.attempts = 0
        reminder.last_sent_at = now
        reminder.last_sent_msg_id = msg_id
        reminder.last_sent_text = outgoing_text
        reminder.last_agent_session_id = agent_session_id
        reminder.error = fallback_error[:500] if fallback_error else None

        if reminder.recurrence_cron:
            tz = await get_bot_timezone(session)
            next_at = next_occurrence(reminder.recurrence_cron, tz, after=now)
            end_at = (
                ensure_utc(reminder.recurrence_end_at)
                if reminder.recurrence_end_at
                else None
            )
            if end_at is None or next_at <= end_at:
                reminder.remind_at = next_at
                reminder.status = ReminderStatus.PENDING
            else:
                reminder.status = ReminderStatus.SENT
        else:
            reminder.status = ReminderStatus.SENT

        session.add(reminder)
        await emit(
            session,
            EventType.REMINDER_SENT,
            actor=Actor.system(),
            source=EventSource.SYSTEM,
            chat_id=parent_chat_id or chat_id,
            entity=(EntityType.REMINDER, str(reminder.id)),
            payload={
                "run_count": reminder.run_count,
                "recurring": bool(reminder.recurrence_cron),
                "mentions": len(mentions),
            },
        )
        await session.commit()
        logger.info(
            "reminder.sent",
            reminder_id=reminder_id,
            chat_id=chat_id,
            next_status=reminder.status.value,
        )
