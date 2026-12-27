"""Репозиторий сессий интерактивного меню."""

from __future__ import annotations

import datetime
from typing import Any

import sqlalchemy as sa
from sqlalchemy.ext.asyncio import AsyncSession

from vkt_bot.core.models.menu_session import MenuSession

#: Время жизни инстанса меню с последнего действия.
MENU_TTL = datetime.timedelta(minutes=30)
#: Время ожидания текстового ввода пользователя.
INPUT_TTL = datetime.timedelta(minutes=5)


def _now() -> datetime.datetime:
    return datetime.datetime.now(datetime.UTC)


def _as_utc(value: datetime.datetime) -> datetime.datetime:
    """SQLite возвращает naive datetime даже для ``timezone=True``."""
    if value.tzinfo is None:
        return value.replace(tzinfo=datetime.UTC)
    return value


class MenuSessionRepository:
    """CRUD и выборки по ``menu_sessions``."""

    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def create(
        self,
        *,
        chat_id: str,
        user_id: str,
        msg_id: str,
        screen: str = "home",
        state: dict[str, Any] | None = None,
    ) -> MenuSession:
        now = _now()
        row = MenuSession(
            chat_id=chat_id,
            user_id=user_id,
            msg_id=msg_id,
            screen=screen,
            state=dict(state) if state else {},
            awaiting_input=None,
            input_expires_at=None,
            expires_at=now + MENU_TTL,
            updated_at=now,
        )
        self.session.add(row)
        await self.session.flush()
        return row

    async def get_by_message(self, chat_id: str, msg_id: str) -> MenuSession | None:
        return await self.session.scalar(
            sa.select(MenuSession).where(
                MenuSession.chat_id == chat_id,
                MenuSession.msg_id == msg_id,
            )
        )

    def is_expired(
        self, row: MenuSession, *, now: datetime.datetime | None = None
    ) -> bool:
        current = now or _now()
        return _as_utc(row.expires_at) <= current

    async def get_active_input(self, user_id: str) -> MenuSession | None:
        """Вернуть последнюю сессию пользователя с непросроченным ``awaiting_input``."""
        rows = (
            await self.session.scalars(
                sa.select(MenuSession)
                .where(
                    MenuSession.user_id == user_id,
                    MenuSession.awaiting_input.is_not(None),
                )
                .order_by(MenuSession.updated_at.desc())
            )
        ).all()
        now = _now()
        for row in rows:
            if self.is_expired(row, now=now):
                continue
            if (
                row.input_expires_at is not None
                and _as_utc(row.input_expires_at) <= now
            ):
                row.awaiting_input = None
                row.input_expires_at = None
                continue
            return row
        return None

    async def clear_active_input(self, user_id: str) -> None:
        """Сбросить все активные ожидания ввода пользователя."""
        await self.session.execute(
            sa.update(MenuSession)
            .where(
                MenuSession.user_id == user_id,
                MenuSession.awaiting_input.is_not(None),
            )
            .values(awaiting_input=None, input_expires_at=None)
        )

    async def touch(
        self,
        row: MenuSession,
        *,
        screen: str | None = None,
        state: dict[str, Any] | None = None,
        awaiting_input: str | None = None,
        clear_input: bool = False,
    ) -> MenuSession:
        now = _now()
        if screen is not None:
            row.screen = screen
        if state is not None:
            # Новый словарь нужен, чтобы SQLAlchemy гарантированно увидел изменение JSON.
            row.state = dict(state)
        if awaiting_input is not None:
            row.awaiting_input = awaiting_input
            row.input_expires_at = now + INPUT_TTL
        elif clear_input:
            row.awaiting_input = None
            row.input_expires_at = None
        row.expires_at = now + MENU_TTL
        row.updated_at = now
        await self.session.flush()
        return row

    async def delete(self, row: MenuSession) -> None:
        await self.session.delete(row)
        await self.session.flush()

    async def delete_expired(self) -> int:
        now = _now()
        result = await self.session.execute(
            sa.delete(MenuSession).where(MenuSession.expires_at < now)
        )
        return result.rowcount or 0
