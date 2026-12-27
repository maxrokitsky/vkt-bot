"""Локальный цикл диспетчеризации напоминаний без Redis/планировщика.

С Redis задачу ``vkt_bot.dispatch_reminders`` каждую минуту вызывает
``taskiq scheduler``. В локальной разработке без ``REDIS_URL`` планировщика
нет, поэтому цикл работает внутри процесса бота — как ``worker/retention.py``.
"""

from __future__ import annotations

import asyncio
import contextlib
from typing import TYPE_CHECKING

import structlog

from vkt_bot.worker.broker import distributed
from vkt_bot.worker.tasks import dispatch_reminders

if TYPE_CHECKING:
    from collections.abc import AsyncIterator

logger = structlog.get_logger("vkt_bot.worker.reminders")

LOCAL_POLL_INTERVAL_SECONDS = 30


async def _run_reminders_loop(interval: int = LOCAL_POLL_INTERVAL_SECONDS) -> None:
    while True:
        try:
            await dispatch_reminders()
        except Exception:
            logger.exception("reminders.local_dispatch_failed")
        await asyncio.sleep(interval)


@contextlib.asynccontextmanager
async def local_reminders(
    interval: int = LOCAL_POLL_INTERVAL_SECONDS,
) -> AsyncIterator[None]:
    """Фоновый опрос напоминаний в процессе бота — пока нет планировщика."""
    if distributed():
        yield
        return
    task = asyncio.create_task(_run_reminders_loop(interval))
    try:
        yield
    finally:
        task.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await task
