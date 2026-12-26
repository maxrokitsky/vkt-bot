from typing import Any

import sqlalchemy as sa

from vkt_bot.core.models.thread import Thread
from vkt_bot.db.repository import AsyncRepository


class ThreadRepository(AsyncRepository[Thread, str, Any, Any]):
    """Репозиторий привязок обсуждений к родительским чатам."""

    async def get_by_thread_id(self, thread_id: str) -> Thread | None:
        return await self.get_or_none(thread_id)

    async def exists(self, thread_id: str) -> bool:
        found = await self.session.scalar(
            sa.select(Thread.thread_id).where(Thread.thread_id == thread_id)
        )
        return found is not None

    async def remember(
        self, thread_id: str, parent_chat_id: str, root_msg_id: str
    ) -> Thread:
        """Сохранить связь «тред → (родительский чат, корневое сообщение)»."""
        existing = await self.get_or_none(thread_id)
        if existing is not None:
            return existing
        record = Thread(
            thread_id=thread_id,
            parent_chat_id=parent_chat_id,
            root_msg_id=root_msg_id,
        )
        self.session.add(record)
        await self.session.flush()
        return record
