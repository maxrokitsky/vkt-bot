import asyncio
import inspect
import time
from collections.abc import AsyncGenerator, Callable
from typing import Any, ClassVar

import aiohttp
import structlog

from .handlers import HandlerBase
from .log_context import event_context
from .middleware import (
    Middleware,
    MiddlewareContext,
    _handler_middlewares_active,
    run_middleware_chain,
)

from vkteams_client.client import VKTeams
from vkteams_client.types import (
    Event,
    GetSelfResponse,
)
from .loggers import main_logger


class Dispatcher:
    """VK Teams Bot."""

    inited: bool = False
    info: GetSelfResponse | None = None
    base_url: str = "https://myteam.mail.ru/bot/v1"
    handlers: list[HandlerBase]
    event_middlewares: list[Middleware]
    handler_middlewares: list[Middleware]

    bot: VKTeams
    last_event_id: int = 0
    #: Паузы между повторами опроса событий после сетевой ошибки, секунды.
    RETRY_DELAYS: ClassVar[tuple[int, ...]] = (1, 2, 5, 10, 30)
    lyfecycle_hooks: list[AsyncGenerator[None]]
    tasks: list[asyncio.Task[Any]]

    def __init__(self, bot: VKTeams) -> None:
        self.bot = bot
        self.handlers = []
        self.message_handlers = []
        self.tasks = []
        self.lyfecycle_hooks = []
        self.event_middlewares = []
        self.handler_middlewares = []

    async def run(self) -> None:
        """Запускает бота."""
        try:
            self.info = await self.bot.get_self()
            self.inited = True
            main_logger.info("bot.started", nick=self.info.nick)
            # Приложение превратит это в запись журнала: перезапуски бота
            # видно в панели, а не только в логах.
            await self.bot.notify("bot.started", nick=self.info.nick)
            await self.start_polling()
        finally:
            await self.bot.close()

    async def start_polling(self) -> None:
        """Опрашивать события, переживая обрывы сети.

        Long-poll регулярно заканчивается таймаутом или разрывом соединения.
        Раньше любая такая ошибка завершала процесс бота, поэтому сетевые
        сбои гасятся здесь с нарастающей паузой. Ошибки в самом коде
        (не сетевые) по-прежнему поднимаются наружу.
        """
        failures = 0
        while True:
            try:
                response = await self.bot.get_events(
                    last_event_id=self.last_event_id, poll_time=20
                )
            except (TimeoutError, OSError, aiohttp.ClientError):
                delay = self.RETRY_DELAYS[min(failures, len(self.RETRY_DELAYS) - 1)]
                failures += 1
                main_logger.warning(
                    "bot.polling_failed",
                    attempt=failures,
                    retry_in=delay,
                    exc_info=True,
                )
                # Единичный обрыв long-poll — обычное дело, поэтому в
                # журнал уходит только затяжной сбой.
                if failures == len(self.RETRY_DELAYS):
                    await self.bot.notify(
                        "bot.polling_failed", attempt=failures, retry_in=delay
                    )
                await asyncio.sleep(delay)
                continue

            if failures:
                main_logger.info("bot.polling_recovered", after_attempts=failures)
            failures = 0
            for event in response.events:
                await self.trigger(event)
                self.last_event_id = max(self.last_event_id, event.eventId)

    async def trigger(self, event: Event) -> None:
        """Вызывает хэндлеры для события.

        Контекст логирования привязывается здесь, а не отдельным middleware:
        первая же строка лога обязана иметь ``trace_id`` и поля события, а
        привязка обязана быть до ``create_task`` — задача получает **копию**
        контекста в момент создания.
        """
        with structlog.contextvars.bound_contextvars(**event_context(event)):
            main_logger.debug("event.received")
            ctx = MiddlewareContext(dispatcher=self, bot=self.bot)

            async def _dispatch() -> None:
                async with asyncio.TaskGroup() as tg:
                    for handler in (
                        h
                        for h in self.handlers
                        if h.check(event=event, dispatcher=self)
                    ):
                        tg.create_task(self.run_handler(handler, event, ctx))

            try:
                await run_middleware_chain(
                    self.event_middlewares, _dispatch, event, ctx
                )
            except Exception:
                main_logger.exception("middleware.failed")

    async def run_handler(
        self,
        handler: HandlerBase,
        event: Event,
        ctx: MiddlewareContext | None = None,
    ) -> None:
        # Своя задача — своя копия контекста, поэтому имя хэндлера здесь
        # не перетирается соседними хэндлерами того же события.
        with structlog.contextvars.bound_contextvars(handler=type(handler).__name__):
            started = time.perf_counter()
            handler_ctx = (
                ctx.for_handler(handler)
                if ctx is not None
                else MiddlewareContext(dispatcher=self, bot=self.bot, handler=handler)
            )
            chain = (*self.handler_middlewares, *handler.middlewares)

            async def _invoke() -> None:
                token = _handler_middlewares_active.set(True)
                try:
                    if inspect.iscoroutinefunction(handler.handle):
                        await handler.handle(event, self)
                    else:
                        await asyncio.to_thread(
                            self.wrap_handler(handler.handle, event, self)
                        )
                finally:
                    _handler_middlewares_active.reset(token)

            try:
                await run_middleware_chain(chain, _invoke, event, handler_ctx)
            except Exception:
                main_logger.exception("handler.failed")
            else:
                main_logger.debug(
                    "handler.finished",
                    duration_ms=round((time.perf_counter() - started) * 1000, 1),
                )

    def wrap_handler(
        self, func: Callable[..., Any], *args: Any, **kwargs: Any
    ) -> Callable[[], Any]:  # noqa: ANN401
        """wrap_function."""

        def wrapper() -> Any:  # noqa: ANN401
            try:
                return func(*args, **kwargs)
            except Exception:
                main_logger.exception("handler.failed")

        return wrapper

    def register_handler(self, handler: HandlerBase | type[HandlerBase]) -> HandlerBase:
        """Register handler."""
        if inspect.isclass(handler):
            handler = handler()
        self.handlers.append(handler)
        return handler

    def add_event_middleware(self, middleware: Middleware) -> Middleware:
        """Добавить outer-middleware уровня события (до проверки фильтров)."""
        self.event_middlewares.append(middleware)
        return middleware

    def add_handler_middleware(self, middleware: Middleware) -> Middleware:
        """Добавить inner-middleware уровня хендлера (после проверки фильтров)."""
        self.handler_middlewares.append(middleware)
        return middleware

    # def lyfecycle(self, func: AsyncGenerator[Any]) -> AsyncGenerator[Any]:
    #     self.lyfecycle_hooks.append(func)
    #     return func
