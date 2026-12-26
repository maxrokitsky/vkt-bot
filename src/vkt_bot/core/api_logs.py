"""Запись и очистка журнала сырых запросов VK Teams Bot API.

``vkteams_client`` в базу не ходит — вместо этого ``bootstrap`` вешает
``record_api_log`` на ``bot.api_log_sink``.
"""

from __future__ import annotations

import datetime
from typing import TYPE_CHECKING, Any

import sqlalchemy as sa
import structlog

from vkt_bot.core.models.api_log import ApiLog
from vkt_bot.db.session import async_session

if TYPE_CHECKING:
    from sqlalchemy.ext.asyncio import AsyncSession


async def record_api_log(entry: dict[str, Any]) -> None:
    """Сохранить один вызов VK Teams API в ``api_logs``."""
    context = structlog.contextvars.get_contextvars()
    trace_id = context.get("trace_id")
    record = ApiLog(
        method=entry["method"],
        path=entry["path"],
        status_code=entry.get("status_code"),
        ok=entry.get("ok"),
        duration_ms=int(entry.get("duration_ms") or 0),
        request_params=entry.get("request_params"),
        response_body=entry.get("response_body"),
        response_text=entry.get("response_text"),
        error=entry.get("error"),
        trace_id=str(trace_id) if trace_id else None,
    )
    async with async_session() as session:
        session.add(record)
        await session.commit()


async def purge_old_api_logs(session: AsyncSession, days: int) -> int:
    """Удалить записи старше ``days`` дней. ``days <= 0`` выключает чистку."""
    if days <= 0:
        return 0

    edge = datetime.datetime.now(datetime.UTC) - datetime.timedelta(days=days)
    result = await session.execute(sa.delete(ApiLog).where(ApiLog.ts < edge))
    await session.commit()
    return result.rowcount or 0


async def clear_api_logs(session: AsyncSession) -> int:
    """Удалить все записи из ``api_logs``."""
    result = await session.execute(sa.delete(ApiLog))
    await session.commit()
    return result.rowcount or 0
