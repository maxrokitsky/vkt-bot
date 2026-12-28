"""Задачи ядра.

Раньше уборка была ``asyncio.sleep(24h)`` внутри процесса бота: отсчёт
начинался заново при каждом перезапуске, и на стенде, где бота
перезапускают чаще раза в сутки, она не случалась никогда. Cron от этого
избавляет.
"""

from __future__ import annotations

import structlog

from vkt_bot.core.events.retention import purge_once
from vkt_bot.core.reminders import (
    claim_due_reminders,
    deliver_reminder,
    recover_stale_processing,
)
from vkt_bot.db.session import async_session
from vkt_bot.worker.broker import broker

logger = structlog.get_logger("vkt_bot.worker.tasks")


@broker.task(
    task_name="vkt_bot.retention",
    # Время UTC. Ночью: удаление идёт большими пачками и держит блокировки.
    schedule=[{"cron": "10 3 * * *"}],
    retry_on_error=True,
    max_retries=2,
)
async def retention() -> None:
    """Суточная уборка журнала событий, истории сообщений и старых напоминаний."""
    await purge_once()


@broker.task(task_name="vkt_bot.deliver_reminder")
async def deliver_reminder_task(reminder_id: int) -> None:
    """Доставить одно напоминание в чат (через ИИ-рендерер или по шаблону)."""
    from vkt_bot.app import bot

    await deliver_reminder(bot, reminder_id)


@broker.task(
    task_name="vkt_bot.dispatch_reminders",
    schedule=[{"cron": "* * * * *"}],
)
async def dispatch_reminders() -> int:
    """Минутный поллер: забрать наступившие напоминания и поставить их на доставку."""
    async with async_session() as session:
        await recover_stale_processing(session)
        claimed_ids = await claim_due_reminders(session)
        await session.commit()

    for reminder_id in claimed_ids:
        try:
            await deliver_reminder_task.kiq(reminder_id)
        except Exception:
            logger.exception(
                "reminders.enqueue_failed",
                reminder_id=reminder_id,
            )
    return len(claimed_ids)
