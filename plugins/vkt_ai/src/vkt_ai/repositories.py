"""Репозитории агента."""

from __future__ import annotations

import datetime
import uuid
from typing import Any

import sqlalchemy as sa
from pydantic import BaseModel

from vkt_bot.db.repository import AsyncRepository

from .models import (
    AgentMemory,
    AgentMessage,
    AgentSession,
    AgentToolCall,
    MemoryScope,
    SessionStatus,
)


class CreateAgentSessionSchema(BaseModel):
    """CreateAgentSessionSchema."""

    chat_id: str
    user_id: str
    thread_id: str | None = None
    anchor_msg_id: str | None = None


class CreateAgentMessageSchema(BaseModel):
    """CreateAgentMessageSchema."""

    session_id: uuid.UUID
    role: str
    content: str | None = None
    tool_name: str | None = None
    usage: dict | None = None
    raw: list | None = None


class AgentSessionRepository(
    AsyncRepository[AgentSession, uuid.UUID, CreateAgentSessionSchema, Any]
):
    """AgentSession Repository."""

    async def active_by_thread(self, thread_id: str) -> AgentSession | None:
        """Живая сессия обсуждения.

        Проверка дешёвая — один запрос по индексу, — поэтому продолжение
        диалога ищется здесь, а не через ``threads/subscribers/get``:
        тот стоит запроса к API на каждое сообщение.
        """
        stmt = (
            sa.select(AgentSession)
            .where(
                AgentSession.thread_id == thread_id,
                AgentSession.status.in_(
                    (
                        SessionStatus.ACTIVE,
                        SessionStatus.WAITING_APPROVAL,
                        SessionStatus.DONE,
                    )
                ),
            )
            .order_by(AgentSession.created_at.desc())
            .limit(1)
        )
        return await self.session.scalar(stmt)

    async def active_by_anchor(self, chat_id: str, msg_id: str) -> AgentSession | None:
        """Живая сессия, чей ответ процитировали.

        Второй путь к тому же разговору: в обсуждении его находит
        ``active_by_thread``, а в личке обсуждений нет — там ответ на
        сообщение единственный способ продолжить начатое.

        Запрос идёт только для сообщений с ответом нашему боту, поэтому
        своего индекса не заслуживает: отбор по ``chat_id`` индекс уже
        имеет, а сессий на чат считанные единицы.
        """
        stmt = (
            sa.select(AgentSession)
            .where(
                AgentSession.chat_id == chat_id,
                AgentSession.anchor_msg_id == msg_id,
                AgentSession.status.in_(
                    (
                        SessionStatus.ACTIVE,
                        SessionStatus.WAITING_APPROVAL,
                        SessionStatus.DONE,
                    )
                ),
            )
            .order_by(AgentSession.created_at.desc())
            .limit(1)
        )
        return await self.session.scalar(stmt)

    async def finish(
        self,
        session_id: uuid.UUID,
        status: SessionStatus,
        *,
        tokens_in: int = 0,
        tokens_out: int = 0,
    ) -> AgentSession | None:
        """Закрыть сессию и досчитать расход токенов.

        Начисление идёт отдельным ``UPDATE`` со сложением на стороне базы:
        продолжения одного диалога уходят в разные фоновые задачи, а
        семафор ограничивает их общее число, но не сериализует одну
        сессию. Чтение-изменение-запись в Python потеряло бы начисление
        соседней задачи — а это деньги.
        """
        if tokens_in or tokens_out:
            await self.session.execute(
                sa.update(AgentSession)
                .where(AgentSession.id == session_id)
                .values(
                    tokens_in=AgentSession.tokens_in + tokens_in,
                    tokens_out=AgentSession.tokens_out + tokens_out,
                )
            )
        row = await self.get_or_none(session_id)
        if row is None:
            return None
        row.status = status
        self.session.add(row)
        # Счётчики поменяла база, а не сессия: перечитываем, иначе
        # вызывающий увидит старые значения.
        await self.session.refresh(row, ["tokens_in", "tokens_out"])
        return row

    async def tokens_since(self, user_id: str, since: datetime.datetime) -> int:
        """Сколько токенов пользователь потратил с указанного момента.

        Суточный бюджет считается по обоим направлениям сразу: платят и
        за вход, и за выход.
        """
        stmt = sa.select(
            sa.func.coalesce(
                sa.func.sum(AgentSession.tokens_in + AgentSession.tokens_out), 0
            )
        ).where(AgentSession.user_id == user_id, AgentSession.created_at >= since)
        return int(await self.session.scalar(stmt) or 0)


class AgentMessageRepository(
    AsyncRepository[AgentMessage, int, CreateAgentMessageSchema, Any]
):
    """AgentMessage Repository."""

    async def history(self, session_id: uuid.UUID) -> list[AgentMessage]:
        """Сообщения диалога в хронологическом порядке."""
        stmt = (
            sa.select(AgentMessage)
            .where(AgentMessage.session_id == session_id)
            .order_by(AgentMessage.created_at.asc(), AgentMessage.id.asc())
        )
        return list((await self.session.scalars(stmt)).all())


class AgentToolCallRepository(
    AsyncRepository[AgentToolCall, uuid.UUID, BaseModel, Any]
):
    """AgentToolCall Repository."""


class CreateAgentMemorySchema(BaseModel):
    """CreateAgentMemorySchema."""

    scope: MemoryScope
    scope_key: str
    chat_id: str | None = None
    content: str = ""
    static_context: str = ""
    last_message_id: int | None = None
    pending_messages: int = 0
    updated_by: str | None = None


class AgentMemoryRepository(
    AsyncRepository[AgentMemory, int, CreateAgentMemorySchema, Any]
):
    """Репозиторий долгосрочной памяти агента."""

    @staticmethod
    def global_key() -> str:
        return "global"

    @staticmethod
    def chat_key(chat_id: str) -> str:
        return f"chat:{chat_id}"

    async def get_by_scope_key(self, scope_key: str) -> AgentMemory | None:
        return await self.session.scalar(
            sa.select(AgentMemory).where(AgentMemory.scope_key == scope_key)
        )

    async def get_global(self) -> AgentMemory | None:
        return await self.get_by_scope_key(self.global_key())

    async def get_chat(self, chat_id: str) -> AgentMemory | None:
        return await self.get_by_scope_key(self.chat_key(chat_id))

    async def list_chat_memories(self) -> list[AgentMemory]:
        stmt = (
            sa.select(AgentMemory)
            .where(AgentMemory.scope == MemoryScope.CHAT)
            .order_by(AgentMemory.updated_at.desc(), AgentMemory.id.desc())
        )
        return list((await self.session.scalars(stmt)).all())

    async def upsert_global(
        self, content: str, *, updated_by: str | None = None
    ) -> AgentMemory:
        row = await self.get_global()
        if row is None:
            return await self.create(
                CreateAgentMemorySchema(
                    scope=MemoryScope.GLOBAL,
                    scope_key=self.global_key(),
                    chat_id=None,
                    content=content,
                    updated_by=updated_by,
                )
            )
        row.content = content
        row.updated_by = updated_by
        row.updated_at = datetime.datetime.now(datetime.UTC).replace(tzinfo=None)
        self.session.add(row)
        return row

    async def upsert_chat(
        self,
        chat_id: str,
        content: str | None = None,
        *,
        static_context: str | None = None,
        last_message_id: int | None = None,
        pending_messages: int | None = None,
        updated_by: str | None = None,
    ) -> AgentMemory:
        key = self.chat_key(chat_id)
        row = await self.get_by_scope_key(key)
        if row is None:
            return await self.create(
                CreateAgentMemorySchema(
                    scope=MemoryScope.CHAT,
                    scope_key=key,
                    chat_id=chat_id,
                    content=content or "",
                    static_context=static_context or "",
                    last_message_id=last_message_id,
                    pending_messages=pending_messages or 0,
                    updated_by=updated_by,
                )
            )
        if content is not None:
            row.content = content
        if static_context is not None:
            row.static_context = static_context
        if last_message_id is not None:
            row.last_message_id = last_message_id
        if pending_messages is not None:
            row.pending_messages = pending_messages
        row.updated_by = updated_by
        row.updated_at = datetime.datetime.now(datetime.UTC).replace(tzinfo=None)
        self.session.add(row)
        return row

    async def bump_pending(self, chat_id: str) -> AgentMemory:
        """Увеличить счётчик новых сообщений чата с момента последнего обновления памяти."""
        key = self.chat_key(chat_id)
        row = await self.get_by_scope_key(key)
        if row is None:
            return await self.create(
                CreateAgentMemorySchema(
                    scope=MemoryScope.CHAT,
                    scope_key=key,
                    chat_id=chat_id,
                    content="",
                    pending_messages=1,
                )
            )
        row.pending_messages = (row.pending_messages or 0) + 1
        self.session.add(row)
        return row

    async def clear_chat(self, chat_id: str) -> bool:
        """Очистить динамическую память чата, сохранив статический контекст."""
        row = await self.get_chat(chat_id)
        if row is None:
            return False
        if (row.static_context or "").strip():
            row.content = ""
            row.pending_messages = 0
            row.last_message_id = None
            self.session.add(row)
            return True
        await self.session.delete(row)
        return True
