"""Задачи агента: то, что исполняется в отдельном процессе (taskiq worker)."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

import structlog

from vkt_bot.db.session import async_session
from vkt_bot.worker.broker import broker

from .config import load_ai_config
from .memory import consolidate_chat_memory
from .proactive import ProactiveRequest, evaluate_proactive
from .retention import purge_old_sessions
from .session import SessionRequest, run_session

if TYPE_CHECKING:
    from vkteams_client import VKTeams

logger = structlog.get_logger("vkt_ai.jobs")


@broker.task(task_name="vkt_ai.run_session")
async def run_session_task(payload: dict[str, Any]) -> None:
    """Отработать вопрос агенту."""
    from vkt_bot.app import bot

    await run_session(bot, SessionRequest.from_payload(payload))


@broker.task(task_name="vkt_ai.update_memory")
async def update_memory_task(chat_id: str) -> None:
    """Обновить долгосрочную память чата (и при необходимости глобальную)."""
    await consolidate_chat_memory(chat_id)


@broker.task(task_name="vkt_ai.evaluate_proactive")
async def evaluate_proactive_task(payload: dict[str, Any]) -> None:
    """Оценить пачку сообщений чата и при необходимости вмешаться."""
    from vkt_bot.app import bot

    await evaluate_proactive(bot, ProactiveRequest.from_payload(payload))


@broker.task(
    task_name="vkt_ai.purge_sessions",
    schedule=[{"cron": "40 3 * * *"}],
    retry_on_error=True,
    max_retries=2,
)
async def purge_sessions() -> None:
    """Суточная чистка диалогов с агентом."""
    async with async_session() as session:
        config = await load_ai_config(session)
        await purge_old_sessions(session, config.retention_days)


async def enqueue_session(bot: VKTeams, request: SessionRequest) -> None:
    """Поставить вопрос в очередь."""
    try:
        await run_session_task.kiq(request.as_payload())
    except Exception:
        logger.exception("agent.enqueue_failed", chat_id=request.chat_id)
        if not request.proactive:
            await bot.send_text(
                request.chat_id,
                "Не получилось принять вопрос: очередь задач недоступна. "
                "Попробуй через пару минут.",
            )


async def enqueue_memory_update(chat_id: str) -> None:
    """Поставить фоновое обновление памяти чата."""
    try:
        await update_memory_task.kiq(chat_id)
    except Exception:
        logger.warning("agent.memory_enqueue_failed", chat_id=chat_id, exc_info=True)


async def enqueue_proactive_check(request: ProactiveRequest) -> None:
    """Поставить отложенную проактивную проверку чата."""
    try:
        await evaluate_proactive_task.kiq(request.as_payload())
    except Exception:
        logger.warning(
            "agent.proactive_enqueue_failed",
            chat_id=request.chat_id,
            exc_info=True,
        )
