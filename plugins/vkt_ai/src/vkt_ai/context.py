"""Автоконтекст: память и история чата/обсуждения для промпта.

- В обычном чате: последние ``limit`` сообщений (до ``max_chars``).
- В обсуждении (треде): читается **весь тред целиком** (с защитным потолком)
  плюс корневое сообщение из родительского чата (через таблицу ``threads``).
- Отдельно подгружаются глобальная память и память чата (для треда — память
  родительского чата).
"""

from __future__ import annotations

import dataclasses
from typing import TYPE_CHECKING

from vkt_bot.core.messages import history_enabled
from vkt_bot.core.repositories.message import MessageRepository
from vkt_bot.core.repositories.thread import ThreadRepository
from vkt_bot.core.repositories.user import ChatUserRepository

from .memory import resolve_memory_chat_id
from .repositories import AgentMemoryRepository

if TYPE_CHECKING:
    from sqlalchemy.ext.asyncio import AsyncSession

#: Длинное сообщение обрезается до этого, а не выбрасывается целиком:
#: начало реплики обычно и несёт смысл.
MAX_MESSAGE_CHARS = 500
TRUNCATED = "…"


@dataclasses.dataclass(slots=True)
class MemorySnapshot:
    """Снимок памяти и статического контекста для подстановки в промпт."""

    global_memory: str | None = None
    static_context: str | None = None
    chat_memory: str | None = None


async def load_memory_snapshot(session: AsyncSession, chat_id: str) -> MemorySnapshot:
    """Прочитать глобальную память, статический контекст и динамическую память чата."""
    repo = AgentMemoryRepository(session)
    global_row = await repo.get_global()
    memory_chat_id = await resolve_memory_chat_id(session, chat_id)
    chat_row = await repo.get_chat(memory_chat_id)
    global_text = (global_row.content or "").strip() if global_row else ""
    static_text = (chat_row.static_context or "").strip() if chat_row else ""
    chat_text = (chat_row.content or "").strip() if chat_row else ""
    return MemorySnapshot(
        global_memory=global_text or None,
        static_context=static_text or None,
        chat_memory=chat_text or None,
    )


async def build_context(
    session: AsyncSession,
    chat_id: str,
    *,
    limit: int,
    max_chars: int,
    skip_msg_id: str | None = None,
    is_thread: bool = False,
) -> str | None:
    """История чата или обсуждения для промпта, либо ``None``, если её нет.

    ``skip_msg_id`` убирает из контекста сам вопрос: он и так уедет в
    промпт отдельной строкой, и дублировать его незачем.
    """
    if not await history_enabled(session, chat_id):
        return None

    msg_repo = MessageRepository(session)
    rows = await msg_repo.recent(chat_id, limit=limit)
    rows = [row for row in rows if row.msg_id != skip_msg_id]

    root_line: str | None = None
    if is_thread:
        thread = await ThreadRepository(session).get_by_thread_id(chat_id)
        if thread is not None and await history_enabled(session, thread.parent_chat_id):
            root_msg = await msg_repo.get_by_msg_id(
                thread.parent_chat_id, thread.root_msg_id
            )
            if root_msg is not None and root_msg.deleted_at is None:
                root_who = (
                    "бот" if root_msg.is_outgoing else (root_msg.user_id or "участник")
                )
                if not root_msg.is_outgoing and root_msg.user_id:
                    root_user = await ChatUserRepository(session).get_or_none(
                        root_msg.user_id
                    )
                    if root_user:
                        root_who = root_user.display_name
                root_text = (root_msg.text or "").strip()
                if len(root_text) > MAX_MESSAGE_CHARS:
                    root_text = root_text[:MAX_MESSAGE_CHARS] + TRUNCATED
                candidate = f"[корневое сообщение обсуждения] {root_who}: {root_text}"
                if max_chars > 0 and len(candidate) > max_chars:
                    candidate = candidate[: max(0, max_chars - 1)] + TRUNCATED
                root_line = candidate

    if not rows and not root_line:
        return None

    users = ChatUserRepository(session)
    names: dict[str, str] = {}
    for row in rows:
        if row.user_id and row.user_id not in names:
            user = await users.get_or_none(row.user_id)
            names[row.user_id] = user.display_name if user else row.user_id

    # Собираем с конца: если объём кончится, обрезать надо старое, а не
    # последнюю реплику, ради которой всё и затевалось.
    lines: list[str] = []
    total = len(root_line) + 1 if root_line else 0
    for row in reversed(rows):
        who = "бот" if row.is_outgoing else names.get(row.user_id or "", "участник")
        text = row.text or ""
        if len(text) > MAX_MESSAGE_CHARS:
            text = text[:MAX_MESSAGE_CHARS] + TRUNCATED
        line = f"{who}: {text}"
        if total + len(line) > max_chars:
            break
        lines.append(line)
        total += len(line)

    lines.reverse()
    if root_line:
        lines.insert(0, root_line)

    if not lines:
        return None
    return "\n".join(lines)
