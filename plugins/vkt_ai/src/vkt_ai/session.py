"""Сессия агента: то, что происходит в фоне.

Задача живёт вне хендлера, поэтому у неё своя сессия БД и свой контекст
логирования: копия контекста снимается в момент ``create_task``, и
``trace_id`` приходится прокидывать явно — иначе связь записи в панели с
логами рвётся.

Если в групповом чате включены обсуждения, ответ отправляется **строго
внутри обсуждения** под сообщением пользователя (``ensure_thread_for_message``),
не засоряя основной чат.
"""

from __future__ import annotations

import dataclasses
import datetime
import uuid
from typing import TYPE_CHECKING, Any

import sqlalchemy as sa
import structlog
from pydantic_ai.messages import ModelMessagesTypeAdapter, ModelRequest, TextPart

from vkt_agent import AgentActor, AgentDeps
from vkt_bot.core.events import Actor, emit
from vkt_bot.core.messages import history_enabled
from vkt_bot.core.models.role import Role, RoleAssignment
from vkt_bot.core.reminders import get_bot_timezone
from vkt_bot.core.repositories.user import ChatUserRepository
from vkt_bot.core.threads import ensure_thread_for_message
from vkt_bot.db.session import async_session

from . import events as ai_events
from .activity import ChatActivity
from .agent import get_runner
from .config import load_ai_config
from .context import build_context, load_memory_snapshot
from .formatting import markdown_to_html
from .models import AgentMessage, AgentSession, SessionStatus
from .prompts import build_prompt
from .repositories import (
    AgentMessageRepository,
    AgentSessionRepository,
    CreateAgentMessageSchema,
)
from .tasks import concurrency_limiter

if TYPE_CHECKING:
    from collections.abc import Mapping

    from pydantic_ai.messages import ModelMessage
    from sqlalchemy.ext.asyncio import AsyncSession

    from vkteams_client import VKTeams

logger = structlog.get_logger("vkt_ai.session")


@dataclasses.dataclass(slots=True)
class SessionRequest:
    """Всё, что нужно фоновой задаче, чтобы отработать вопрос."""

    #: Чат, где задан вопрос. У обсуждения это ``chatId`` треда.
    chat_id: str
    #: Кто спрашивает (или автор сообщения-триггера в проактивном режиме).
    user_id: str
    question: str
    #: Сообщение с вопросом: на нём открывается тред (если обсуждения
    #: включены), и из автоконтекста оно убирается, чтобы не дублировать.
    question_msg_id: str | None = None
    #: Вопрос задан внутри обсуждения.
    chat_is_thread: bool = False
    #: Сообщение, на которое отвечали, — «Пётр Петров: текст».
    quoted: str | None = None
    #: Продолжение уже начатого диалога.
    session_id: uuid.UUID | None = None
    #: Проактивное вмешательство бота (не шумим об ошибках в чат).
    proactive: bool = False
    trace_id: str | None = None

    def as_payload(self) -> dict[str, Any]:
        """Запрос как JSON-совместимый словарь: он поедет через Redis."""
        data = dataclasses.asdict(self)
        data["session_id"] = str(self.session_id) if self.session_id else None
        return data

    @classmethod
    def from_payload(cls, data: Mapping[str, Any]) -> SessionRequest:
        """Собрать запрос обратно; неизвестные ключи отбрасываются."""
        known = {field.name for field in dataclasses.fields(cls)}
        kwargs = {key: value for key, value in data.items() if key in known}
        if kwargs.get("session_id"):
            kwargs["session_id"] = uuid.UUID(str(kwargs["session_id"]))
        return cls(**kwargs)


async def run_session(bot: VKTeams, request: SessionRequest) -> None:
    """Отработать вопрос и ответить в чат или обсуждение."""
    context = {"chat_id": request.chat_id, "user_id": request.user_id}
    if request.trace_id:
        context["trace_id"] = request.trace_id

    with structlog.contextvars.bound_contextvars(**context):
        try:
            async with async_session() as db:
                config = await load_ai_config(db)
            limiter = concurrency_limiter(config.max_concurrent)
            async with limiter:
                await _run(bot, request)
        except Exception:
            logger.exception("agent.session_failed", chat_id=request.chat_id)
            if not request.proactive:
                await _say(
                    bot,
                    request.chat_id,
                    "Не получилось ответить: внутренняя ошибка. Она записана в журнал.",
                )


async def _run(bot: VKTeams, request: SessionRequest) -> None:
    async with async_session() as db:
        config = await load_ai_config(db)
        if not config.active:
            return

        sessions = AgentSessionRepository(db)
        messages = AgentMessageRepository(db)

        row = await _session_row(db, request)
        actor = await _actor(db, request.user_id)
        history = await messages.history(row.id)

        deps = AgentDeps(
            session=db,
            actor=actor,
            chat_id=request.chat_id,
            bot=bot,
            thread_id=row.thread_id,
            chat_is_thread=request.chat_is_thread,
            history_enabled=await history_enabled(db, request.chat_id),
        )

        tz = await get_bot_timezone(db)
        now_local = datetime.datetime.now(tz)
        weekdays = (
            "понедельник",
            "вторник",
            "среда",
            "четверг",
            "пятница",
            "суббота",
            "воскресенье",
        )
        current_time_str = (
            f"{now_local.strftime('%Y-%m-%d %H:%M:%S')} "
            f"({weekdays[now_local.weekday()]}), часовой пояс: {tz.key}"
        )

        if not history:
            memory = await load_memory_snapshot(db, request.chat_id)
            if request.chat_is_thread:
                ctx_limit = config.thread_context_messages
                ctx_chars = config.thread_context_chars
            else:
                ctx_limit = config.context_messages
                ctx_chars = config.context_chars

            chat_history = (
                await build_context(
                    db,
                    request.chat_id,
                    limit=ctx_limit,
                    max_chars=ctx_chars,
                    skip_msg_id=None if request.proactive else request.question_msg_id,
                    is_thread=request.chat_is_thread,
                )
                if deps.history_enabled
                else None
            )
            prompt = build_prompt(
                request.question,
                chat_history,
                request.quoted,
                global_memory=memory.global_memory,
                static_context=memory.static_context,
                chat_memory=memory.chat_memory,
                actor=f"{actor.display_name} (id: {actor.user_id})",
                current_time=current_time_str,
            )
        else:
            prompt = build_prompt(
                request.question,
                None,
                request.quoted,
                current_time=current_time_str,
            )

        # В проактивной сессии мутирующие инструменты отключены: бот может
        # проверять данные и предлагать действия, но не выполнять их сам.
        runner = (
            get_runner(config, allow_mutations=False)
            if request.proactive
            else get_runner(config)
        )
        if request.proactive:
            result = await runner.run(
                deps,
                prompt,
                message_history=_restore(history),
            )
        else:
            async with ChatActivity(bot, request.chat_id) as activity:
                result = await runner.run(
                    deps,
                    prompt,
                    message_history=_restore(history),
                    on_step=activity.on_step,
                )

        if not db.is_active:
            await db.rollback()

        for message in result.messages:
            db.add(_stored(row.id, message))
        await sessions.finish(
            row.id,
            SessionStatus.FAILED if result.error else SessionStatus.DONE,
            tokens_in=result.input_tokens,
            tokens_out=result.output_tokens,
        )

        if result.tools:
            await emit(
                db,
                ai_events.TOOL_CALLED,
                actor=Actor.external("agent"),
                chat_id=request.chat_id,
                entity=(ai_events.ENTITY_AGENT_SESSION, str(row.id)),
                payload={"tools": ", ".join(dict.fromkeys(result.tools))},
            )
        if result.error:
            await emit(
                db,
                ai_events.FAILED,
                chat_id=request.chat_id,
                entity=(ai_events.ENTITY_AGENT_SESSION, str(row.id)),
                payload={"reason": result.error},
            )
        else:
            event_type = (
                ai_events.PROACTIVE_REPLIED if request.proactive else ai_events.ANSWERED
            )
            await emit(
                db,
                event_type,
                chat_id=request.chat_id,
                entity=(ai_events.ENTITY_AGENT_SESSION, str(row.id)),
                payload={"tokens": result.input_tokens + result.output_tokens},
            )
        await db.commit()

        thread_id = row.thread_id
        session_id = row.id

    if result.error and request.proactive:
        return

    # Если в чате включены обсуждения, отвечаем строго внутри обсуждения
    # под сообщением пользователя, не засоряя основной чат.
    if thread_id is not None:
        answer_msg_id = await _say(bot, thread_id, result.output)
        if answer_msg_id:
            await _remember_anchor(
                session_id, thread_id=thread_id, anchor_msg_id=answer_msg_id
            )
        return

    if not request.chat_is_thread and request.question_msg_id:
        resolved_thread = await ensure_thread_for_message(
            bot, request.chat_id, request.question_msg_id
        )
        if resolved_thread is not None:
            await _say(bot, resolved_thread, result.output)
            await _remember_anchor(
                session_id,
                thread_id=resolved_thread,
                anchor_msg_id=request.question_msg_id,
            )
            return

    answer_msg_id = await _say(bot, request.chat_id, result.output)
    if answer_msg_id:
        await _remember_anchor(session_id, anchor_msg_id=answer_msg_id)


async def _session_row(db: AsyncSession, request: SessionRequest) -> AgentSession:
    """Строка сессии: продолжение существующей или новая."""
    sessions = AgentSessionRepository(db)
    if request.session_id is not None:
        row = await sessions.get_or_none(request.session_id)
        if row is not None:
            row.status = SessionStatus.ACTIVE
            db.add(row)
            return row

    user = await ChatUserRepository(db).get_or_create(request.user_id)
    await db.flush()

    row = await sessions.create(
        {
            "chat_id": request.chat_id,
            "user_id": request.user_id,
            "thread_id": request.chat_id if request.chat_is_thread else None,
        }
    )
    await db.flush()
    if not request.proactive:
        await emit(
            db,
            ai_events.SESSION_STARTED,
            actor=Actor.from_user(user),
            chat_id=request.chat_id,
            entity=(ai_events.ENTITY_AGENT_SESSION, str(row.id)),
            payload={"question": request.question[:200]},
        )
    return row


async def _actor(db: AsyncSession, user_id: str) -> AgentActor:
    """Актор с уже вычисленными правами."""
    from vkt_bot.config import get_settings

    user = await ChatUserRepository(db).get_or_create(user_id)
    owner_id = get_settings().owner_id
    is_admin = bool(owner_id and user_id == owner_id) or user.is_superuser
    if not is_admin:
        is_admin = await _has_admin_role(db, user_id)
    return AgentActor(
        user_id=user_id, display_name=user.display_name, is_admin=is_admin
    )


async def _has_admin_role(db: AsyncSession, user_id: str) -> bool:
    """Есть ли у участника роль ``admin``."""
    stmt = (
        sa.select(RoleAssignment.id)
        .join(Role, Role.id == RoleAssignment.role_id)
        .where(
            RoleAssignment.user_id == user_id,
            sa.func.lower(Role.name) == "admin",
        )
        .limit(1)
    )
    return bool(await db.scalar(stmt))


def _restore(rows: list[AgentMessage]) -> list[ModelMessage]:
    """Собрать историю диалога для модели."""
    restored: list[ModelMessage] = []
    for row in rows:
        if not row.raw:
            continue
        try:
            restored.extend(ModelMessagesTypeAdapter.validate_python(row.raw))
        except Exception:
            logger.warning("agent.history_unreadable", message_id=row.id)
    return restored


def _stored(session_id: uuid.UUID, message: ModelMessage) -> AgentMessage:
    """Сообщение диалога для базы."""
    role = "user" if isinstance(message, ModelRequest) else "assistant"
    texts = [
        part.content
        for part in message.parts
        if isinstance(part, TextPart) and part.content
    ]
    return AgentMessage(
        **CreateAgentMessageSchema(
            session_id=session_id,
            role=role,
            content="\n".join(texts) or None,
            raw=ModelMessagesTypeAdapter.dump_python([message], mode="json"),
        ).model_dump()
    )


async def _say(bot: VKTeams, chat_id: str, text: str) -> str | None:
    """Ответить в чат или обсуждение с HTML-форматированием (и фолбэком на plain text)."""
    formatted = markdown_to_html(text)
    response = await bot.send_text(chat_id=chat_id, text=formatted, parse_mode="HTML")
    if response is not None and response.ok:
        return response.msgId
    fallback = await bot.send_text(chat_id=chat_id, text=text)
    return fallback.msgId if fallback else None


async def _remember_anchor(
    session_id: uuid.UUID,
    *,
    thread_id: str | None = None,
    anchor_msg_id: str | None = None,
) -> None:
    """Сохранить якорь и тред диалога в ``agent_sessions``."""
    async with async_session() as db:
        row = await AgentSessionRepository(db).get_or_none(session_id)
        if row is None:
            return
        if anchor_msg_id is not None and row.anchor_msg_id is None:
            row.anchor_msg_id = anchor_msg_id
        if thread_id is not None:
            row.thread_id = thread_id
        db.add(row)
        await db.commit()


def day_start() -> datetime.datetime:
    """Начало текущих суток UTC."""
    now = datetime.datetime.now(datetime.UTC)
    return now.replace(hour=0, minute=0, second=0, microsecond=0)
