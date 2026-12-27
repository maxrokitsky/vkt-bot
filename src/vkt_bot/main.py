import argparse
import asyncio
from collections.abc import Sequence
import contextlib
import json
from pathlib import Path
import signal
import sys
from typing import Any

import IPython
import uvicorn
from watchfiles import PythonFilter, run_process

from vkt_bot.bootstrap import bootstrap, check_settings
from vkt_bot.core.lifespans import background_tasks
from vkt_bot.db.session import async_session
from vkt_bot.app import dispatcher
from vkt_bot.logging_setup import init_logging
from vkt_bot.webapp.app import create_app
from vkt_bot.worker import broker_client, local_reminders, local_retention
from .loggers import main_logger

__all__ = (
    "RELOAD_DIRS",
    "check_settings",
    "export_schema",
    "main",
    "shell",
    "start_bot",
    "start_server",
)

#: Директории с исходниками, за которыми следят reloader'ы в разработке.
RELOAD_DIRS: tuple[str, ...] = ("src", "packages", "plugins")


async def main() -> None:
    loop = asyncio.get_running_loop()
    task = asyncio.current_task()
    if task is not None:
        with contextlib.suppress(NotImplementedError):
            loop.add_signal_handler(signal.SIGTERM, task.cancel)
    try:
        # Брокер снаружи: он нужен хендлерам всё время их работы и
        # закрывается последним. Явно, а не через ``lifespans.register``:
        # тот намеренно глотает сбой любой фабрики, а молча подняться без
        # очереди — значит отвечать «не смог» на каждый вопрос агенту.
        async with (
            broker_client(),
            local_retention(),
            local_reminders(),
            background_tasks(),
        ):
            await dispatcher.run()
    except asyncio.CancelledError:
        sys.stdout.write("\r")
        # Только лог: писать в базу на отмене корутины — ловить
        # оборванное соединение в момент, когда цикл уже гасится.
        main_logger.info("bot.stopped")
    finally:
        with contextlib.suppress(NotImplementedError):
            loop.remove_signal_handler(signal.SIGTERM)


def _run_bot() -> None:
    check_settings()
    create_app()
    asyncio.run(main())


def _log_reload(changes: set[tuple[Any, str]]) -> None:
    files = sorted({path for _, path in changes})
    main_logger.info("bot.reloading", files=files)


def start_bot(argv: Sequence[str] | None = None) -> None:
    parser = argparse.ArgumentParser(prog="bot")
    parser.add_argument(
        "--reload",
        action="store_true",
        help="Перезапускать бота при изменении Python-файлов.",
    )
    parser.add_argument(
        "--reload-dir",
        action="append",
        dest="reload_dirs",
        metavar="DIR",
        help="Директория для отслеживания (можно указать несколько раз).",
    )
    args = parser.parse_args(argv)
    if args.reload:
        check_settings()
        init_logging()
        watch_dirs = tuple(args.reload_dirs or RELOAD_DIRS)
        main_logger.info("bot.reload_enabled", dirs=list(watch_dirs))
        run_process(
            *watch_dirs,
            target=_run_bot,
            watch_filter=PythonFilter(),
            callback=_log_reload,
        )
        return
    _run_bot()


def start_server() -> None:
    check_settings()
    uvicorn.run(
        "vkt_bot.webapp.app:create_app",
        host="0.0.0.0",
        port=8765,
        reload=True,
        reload_dirs=list(RELOAD_DIRS),
        # Свою строку про запрос пишет RequestContextMiddleware — с
        # request_id и в общем формате.
        access_log=False,
    )


def export_schema() -> None:
    check_settings()
    Path("openapi.json").write_text(json.dumps(create_app().openapi()))
    print("openapi.json exported")


def shell() -> None:
    check_settings()
    # Веб в IPython не нужен, а логи, модели и плагины — нужны.
    bootstrap()
    session = async_session()
    try:
        IPython.start_ipython(
            argv=[],
            user_ns={
                "session": session,
            },
        )
    finally:
        asyncio.run(session.close())


if __name__ == "__main__":
    start_bot()
