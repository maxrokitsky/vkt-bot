"""Диспетчер: регистрация, ``trigger``, middlewares, поллинг."""

from __future__ import annotations

import asyncio
from typing import TYPE_CHECKING, Any

import aiohttp
import pytest
import structlog
from vkt_dispatcher import CallNext, Dispatcher, MiddlewareContext
from vkt_dispatcher.filters import Filter
from vkt_dispatcher.handlers import (
    CommandHandler,
    DefaultHandler,
    HandlerBase,
    MessageHandler,
)

from tests.factories import events_response, make_event

if TYPE_CHECKING:
    from vkteams_client.types import Event

    from tests.conftest import FakeBot


class Recorder(HandlerBase):
    """Хендлер, который пишет в общий журнал."""

    def __init__(self, log: list[str], name: str, **kwargs: Any) -> None:
        super().__init__(**kwargs)
        self.log = log
        self.name = name

    async def handle(self, event: Event, dispatcher: Dispatcher) -> None:  # noqa: ARG002
        self.log.append(self.name)


@pytest.fixture
def log() -> list[str]:
    """Журнал вызовов."""
    return []


class TestRegistration:
    """Регистрация хендлеров и middlewares."""

    def test_register_instance(self, dispatcher: Dispatcher) -> None:
        handler = HandlerBase()
        assert dispatcher.register_handler(handler) is handler
        assert dispatcher.handlers == [handler]

    def test_register_class_instantiates_it(self, dispatcher: Dispatcher) -> None:
        registered = dispatcher.register_handler(MessageHandler)
        assert isinstance(registered, MessageHandler)
        assert dispatcher.handlers == [registered]

    def test_register_preserves_order(self, dispatcher: Dispatcher) -> None:
        first, second = HandlerBase(), HandlerBase()
        dispatcher.register_handler(first)
        dispatcher.register_handler(second)
        assert dispatcher.handlers == [first, second]

    def test_add_event_middleware_returns_instance(
        self, dispatcher: Dispatcher
    ) -> None:
        async def noop(
            call_next: CallNext, event: Event, ctx: MiddlewareContext
        ) -> None:  # noqa: ARG001
            await call_next()

        assert dispatcher.add_event_middleware(noop) is noop
        assert dispatcher.event_middlewares == [noop]

    def test_add_handler_middleware_returns_instance(
        self, dispatcher: Dispatcher
    ) -> None:
        async def noop(
            call_next: CallNext, event: Event, ctx: MiddlewareContext
        ) -> None:  # noqa: ARG001
            await call_next()

        assert dispatcher.add_handler_middleware(noop) is noop
        assert dispatcher.handler_middlewares == [noop]

    def test_fresh_dispatcher_is_empty(self, fake_bot: FakeBot) -> None:
        dispatcher = Dispatcher(bot=fake_bot)  # type: ignore[arg-type]
        assert dispatcher.handlers == []
        assert dispatcher.event_middlewares == []
        assert dispatcher.handler_middlewares == []
        assert dispatcher.tasks == []
        assert dispatcher.last_event_id == 0
        assert dispatcher.inited is False
        assert dispatcher.info is None


class TestTrigger:
    """``Dispatcher.trigger``."""

    async def test_runs_matching_handlers(
        self, dispatcher: Dispatcher, log: list[str]
    ) -> None:
        dispatcher.register_handler(Recorder(log, "commands", filters=Filter.command))
        dispatcher.register_handler(Recorder(log, "all"))

        await dispatcher.trigger(make_event("new_message", text="/help"))

        assert sorted(log) == ["all", "commands"]

    async def test_skips_non_matching_handlers(
        self, dispatcher: Dispatcher, log: list[str]
    ) -> None:
        dispatcher.register_handler(Recorder(log, "commands", filters=Filter.command))
        await dispatcher.trigger(make_event("new_message", text="привет"))
        assert log == []

    async def test_handlers_run_concurrently(self, dispatcher: Dispatcher) -> None:
        order: list[str] = []

        class Slow(HandlerBase):
            async def handle(self, event: Event, dispatcher: Dispatcher) -> None:  # noqa: ARG002
                order.append("slow-start")
                await asyncio.sleep(0.02)
                order.append("slow-end")

        class Fast(HandlerBase):
            async def handle(self, event: Event, dispatcher: Dispatcher) -> None:  # noqa: ARG002
                order.append("fast")

        dispatcher.register_handler(Slow())
        dispatcher.register_handler(Fast())

        await dispatcher.trigger(make_event("new_message"))

        assert order == ["slow-start", "fast", "slow-end"]

    async def test_exception_in_one_handler_does_not_stop_others(
        self,
        dispatcher: Dispatcher,
        log: list[str],
        caplog: pytest.LogCaptureFixture,
    ) -> None:
        class Boom(HandlerBase):
            async def handle(self, event: Event, dispatcher: Dispatcher) -> None:  # noqa: ARG002
                msg = "боом"
                raise RuntimeError(msg)

        dispatcher.register_handler(Boom())
        dispatcher.register_handler(Recorder(log, "survivor"))

        with caplog.at_level("ERROR", logger="vkt_dispatcher"):
            await dispatcher.trigger(make_event("new_message"))

        assert log == ["survivor"]
        assert "handler.failed" in caplog.text

    async def test_stop_dispatching_is_swallowed(
        self, dispatcher: Dispatcher, caplog: pytest.LogCaptureFixture
    ) -> None:
        """``DefaultHandler`` кидает ``StopDispatchingError``, но она логируется."""
        dispatcher.register_handler(DefaultHandler())
        with caplog.at_level("ERROR", logger="vkt_dispatcher"):
            await dispatcher.trigger(make_event("new_message"))
        assert "handler.failed" in caplog.text

    async def test_sync_handler_runs_in_thread(self, dispatcher: Dispatcher) -> None:
        seen: list[str] = []

        class Sync(HandlerBase):
            def handle(self, event: Event, dispatcher: Dispatcher) -> None:  # type: ignore[override]  # noqa: ARG002
                seen.append("sync")

        dispatcher.register_handler(Sync())
        await dispatcher.trigger(make_event("new_message"))
        assert seen == ["sync"]

    async def test_sync_handler_exception_is_logged(
        self, dispatcher: Dispatcher, caplog: pytest.LogCaptureFixture
    ) -> None:
        class SyncBoom(HandlerBase):
            def handle(self, event: Event, dispatcher: Dispatcher) -> None:  # type: ignore[override]  # noqa: ARG002
                msg = "боом"
                raise RuntimeError(msg)

        dispatcher.register_handler(SyncBoom())
        with caplog.at_level("ERROR", logger="vkt_dispatcher"):
            await dispatcher.trigger(make_event("new_message"))
        assert "handler.failed" in caplog.text

    async def test_no_handlers_is_a_noop(self, dispatcher: Dispatcher) -> None:
        await dispatcher.trigger(make_event("new_message"))

    async def test_callbacks_receive_bot(
        self, dispatcher: Dispatcher, fake_bot: FakeBot
    ) -> None:
        dispatcher.register_handler(
            CommandHandler(
                command="ping",
                callback=lambda bot, event: bot.send_text(
                    event.payload.chat.chatId, "pong"
                ),
            )
        )
        await dispatcher.trigger(make_event("new_message", text="/ping"))
        assert fake_bot.texts == ["pong"]


class TestWrapHandler:
    """``wrap_handler``."""

    def test_returns_result(self, dispatcher: Dispatcher) -> None:
        wrapped = dispatcher.wrap_handler(lambda a, b: a + b, 1, 2)
        assert wrapped() == 3

    def test_swallows_exception(
        self, dispatcher: Dispatcher, caplog: pytest.LogCaptureFixture
    ) -> None:
        def boom() -> None:
            msg = "боом"
            raise RuntimeError(msg)

        with caplog.at_level("ERROR", logger="vkt_dispatcher"):
            assert dispatcher.wrap_handler(boom)() is None
        assert "handler.failed" in caplog.text

    def test_passes_kwargs(self, dispatcher: Dispatcher) -> None:
        wrapped = dispatcher.wrap_handler(lambda *, x: x * 2, x=21)
        assert wrapped() == 42


class TestMiddlewares:
    """Луковичная цепочка middleware: event, handler и per-handler."""

    async def test_event_middleware_function_wraps_handlers(
        self, dispatcher: Dispatcher, log: list[str]
    ) -> None:
        async def mw(call_next: CallNext, event: Event, ctx: MiddlewareContext) -> None:  # noqa: ARG001
            log.append("before")
            await call_next()
            log.append("after")

        dispatcher.add_event_middleware(mw)
        dispatcher.register_handler(Recorder(log, "handler"))

        await dispatcher.trigger(make_event("new_message"))

        assert log == ["before", "handler", "after"]

    async def test_event_middleware_class_with_config(
        self, dispatcher: Dispatcher, log: list[str]
    ) -> None:
        class Tagged:
            def __init__(self, tag: str) -> None:
                self.tag = tag

            async def __call__(
                self, call_next: CallNext, event: Event, ctx: MiddlewareContext
            ) -> None:  # noqa: ARG002
                log.append(f"before-{self.tag}")
                await call_next()
                log.append(f"after-{self.tag}")

        dispatcher.add_event_middleware(Tagged("1"))
        dispatcher.add_event_middleware(Tagged("2"))
        dispatcher.register_handler(Recorder(log, "handler"))

        await dispatcher.trigger(make_event("new_message"))

        assert log == ["before-1", "before-2", "handler", "after-2", "after-1"]

    async def test_event_middleware_can_short_circuit(
        self, dispatcher: Dispatcher, log: list[str]
    ) -> None:
        async def blocker(
            call_next: CallNext, event: Event, ctx: MiddlewareContext
        ) -> None:  # noqa: ARG001
            log.append("blocked")

        dispatcher.add_event_middleware(blocker)
        dispatcher.register_handler(Recorder(log, "handler"))

        await dispatcher.trigger(make_event("new_message"))

        assert log == ["blocked"]

    async def test_event_middleware_error_is_logged_and_skips_handlers(
        self,
        dispatcher: Dispatcher,
        log: list[str],
        caplog: pytest.LogCaptureFixture,
    ) -> None:
        """Сбой в event-middleware не роняет polling; хендлеры не запускаются."""

        async def boom(
            call_next: CallNext, event: Event, ctx: MiddlewareContext
        ) -> None:  # noqa: ARG001
            msg = "боом"
            raise RuntimeError(msg)

        dispatcher.add_event_middleware(boom)
        dispatcher.register_handler(Recorder(log, "handler"))

        with caplog.at_level("ERROR", logger="vkt_dispatcher"):
            await dispatcher.trigger(make_event("new_message"))

        assert log == []
        assert "middleware.failed" in caplog.text

    async def test_finally_runs_when_inner_middleware_fails(
        self,
        dispatcher: Dispatcher,
        log: list[str],
        caplog: pytest.LogCaptureFixture,
    ) -> None:
        async def outer(
            call_next: CallNext, event: Event, ctx: MiddlewareContext
        ) -> None:  # noqa: ARG001
            log.append("acquire")
            try:
                await call_next()
            finally:
                log.append("release")

        async def broken(
            call_next: CallNext, event: Event, ctx: MiddlewareContext
        ) -> None:  # noqa: ARG001
            msg = "боом"
            raise RuntimeError(msg)

        dispatcher.add_event_middleware(outer)
        dispatcher.add_event_middleware(broken)

        with caplog.at_level("ERROR", logger="vkt_dispatcher"):
            await dispatcher.trigger(make_event("new_message"))

        assert log == ["acquire", "release"]

    async def test_handler_middleware_wraps_each_handler_and_sees_it(
        self, dispatcher: Dispatcher, log: list[str]
    ) -> None:
        seen_handlers: list[HandlerBase | None] = []

        async def per_handler(
            call_next: CallNext, event: Event, ctx: MiddlewareContext
        ) -> None:  # noqa: ARG001
            seen_handlers.append(ctx.handler)
            log.append("enter")
            await call_next()
            log.append("exit")

        first = Recorder(log, "a")
        second = Recorder(log, "b")
        dispatcher.add_handler_middleware(per_handler)
        dispatcher.register_handler(first)
        dispatcher.register_handler(second)

        await dispatcher.trigger(make_event("new_message"))

        assert log.count("enter") == 2
        assert log.count("exit") == 2
        assert set(seen_handlers) == {first, second}

    async def test_handler_middleware_can_catch_handler_exception(
        self, dispatcher: Dispatcher, log: list[str]
    ) -> None:
        async def catcher(
            call_next: CallNext, event: Event, ctx: MiddlewareContext
        ) -> None:  # noqa: ARG001
            try:
                await call_next()
            except ValueError as err:
                log.append(f"caught:{err}")

        class Failing(HandlerBase):
            async def handle(self, event: Event, dispatcher: Dispatcher) -> None:  # noqa: ARG002
                msg = "bad"
                raise ValueError(msg)

        dispatcher.add_handler_middleware(catcher)
        dispatcher.register_handler(Failing())

        await dispatcher.trigger(make_event("new_message"))

        assert log == ["caught:bad"]

    async def test_per_handler_middleware_runs_after_global_handler_middleware(
        self, dispatcher: Dispatcher, log: list[str]
    ) -> None:
        async def global_mw(
            call_next: CallNext, event: Event, ctx: MiddlewareContext
        ) -> None:  # noqa: ARG001
            log.append("global-before")
            await call_next()
            log.append("global-after")

        async def local_mw(
            call_next: CallNext, event: Event, ctx: MiddlewareContext
        ) -> None:  # noqa: ARG001
            log.append("local-before")
            await call_next()
            log.append("local-after")

        dispatcher.add_handler_middleware(global_mw)
        dispatcher.register_handler(Recorder(log, "handler", middlewares=(local_mw,)))

        await dispatcher.trigger(make_event("new_message"))

        assert log == [
            "global-before",
            "local-before",
            "handler",
            "local-after",
            "global-after",
        ]

    async def test_per_handler_middleware_runs_on_direct_handle_call(
        self, dispatcher: Dispatcher, log: list[str]
    ) -> None:
        async def local_mw(
            call_next: CallNext, event: Event, ctx: MiddlewareContext
        ) -> None:  # noqa: ARG001
            log.append("local-before")
            await call_next()
            log.append("local-after")

        async def cb(bot: Any, event: Event) -> None:  # noqa: ANN401, ARG001
            log.append("cb")

        handler = HandlerBase(callback=cb, middlewares=(local_mw,))
        await handler.handle(make_event("new_message"), dispatcher)

        assert log == ["local-before", "cb", "local-after"]

    async def test_context_exposes_event_bot_and_isolated_data(
        self, dispatcher: Dispatcher, fake_bot: FakeBot
    ) -> None:
        observed: dict[str, dict[str, Any]] = {}

        async def set_shared(
            call_next: CallNext, event: Event, ctx: MiddlewareContext
        ) -> None:  # noqa: ARG001
            assert ctx.bot is fake_bot
            assert ctx.dispatcher is dispatcher
            assert ctx.handler is None
            ctx.data["shared"] = "from-event"
            await call_next()

        async def mutate_per_handler(
            call_next: CallNext, event: Event, ctx: MiddlewareContext
        ) -> None:  # noqa: ARG001
            assert isinstance(ctx.handler, Recorder)
            ctx.data["mine"] = ctx.handler.name
            await asyncio.sleep(0.01)
            observed[ctx.handler.name] = dict(ctx.data)
            await call_next()

        dispatcher.add_event_middleware(set_shared)
        dispatcher.add_handler_middleware(mutate_per_handler)
        dispatcher.register_handler(Recorder([], "first"))
        dispatcher.register_handler(Recorder([], "second"))

        await dispatcher.trigger(make_event("new_message"))

        assert observed == {
            "first": {"shared": "from-event", "mine": "first"},
            "second": {"shared": "from-event", "mine": "second"},
        }


class TestPolling:
    """``run`` и ``start_polling``."""

    async def test_run_fetches_bot_info(self, dispatcher: Dispatcher) -> None:
        from vkteams_client.types import GetSelfResponse

        info = GetSelfResponse(ok=True, firstName="Бот", nick="bot", userId="1:bot")
        dispatcher.bot.results["get_self"] = info  # type: ignore[attr-defined]
        stop = RuntimeError("хватит")
        dispatcher.bot.errors["get_events"] = stop  # type: ignore[attr-defined]

        with pytest.raises(RuntimeError, match="хватит"):
            await dispatcher.run()

        assert dispatcher.inited is True
        assert dispatcher.info is info
        assert dispatcher.bot.calls_of("close")  # type: ignore[attr-defined]

    async def test_run_closes_bot_on_error(self, dispatcher: Dispatcher) -> None:
        dispatcher.bot.errors["get_self"] = RuntimeError("нет сети")  # type: ignore[attr-defined]

        with pytest.raises(RuntimeError, match="нет сети"):
            await dispatcher.run()

        assert dispatcher.bot.calls_of("close")  # type: ignore[attr-defined]

    async def test_last_event_id_is_max_event_id(
        self, dispatcher: Dispatcher, log: list[str]
    ) -> None:
        from vkteams_client.types import EventsResponse

        batches = [
            EventsResponse.model_validate(
                events_response("new_message", "callback_query")
            ),
            EventsResponse.model_validate(events_response("deleted_message")),
        ]

        async def get_events(**_: Any) -> EventsResponse:
            if not batches:
                msg = "хватит"
                raise RuntimeError(msg)
            return batches.pop(0)

        dispatcher.bot.get_events = get_events  # type: ignore[attr-defined]
        dispatcher.register_handler(Recorder(log, "handler", filters=Filter.message))

        with pytest.raises(RuntimeError, match="хватит"):
            await dispatcher.start_polling()

        assert dispatcher.last_event_id == 13
        assert log == ["handler"]

    async def test_last_event_id_never_decreases(self, dispatcher: Dispatcher) -> None:
        from vkteams_client.types import EventsResponse

        dispatcher.last_event_id = 100
        batches = [EventsResponse.model_validate(events_response("new_message"))]

        async def get_events(**_: Any) -> EventsResponse:
            if not batches:
                msg = "хватит"
                raise RuntimeError(msg)
            return batches.pop(0)

        dispatcher.bot.get_events = get_events  # type: ignore[attr-defined]

        with pytest.raises(RuntimeError, match="хватит"):
            await dispatcher.start_polling()

        assert dispatcher.last_event_id == 100

    async def test_network_error_does_not_stop_polling(
        self, dispatcher: Dispatcher, log: list[str]
    ) -> None:
        """Таймаут long-poll раньше завершал процесс бота."""
        from vkteams_client.types import EventsResponse

        dispatcher.RETRY_DELAYS = (0,)
        outcomes: list[Any] = [
            TimeoutError(),
            aiohttp.ClientConnectionError("оборвалось"),
            EventsResponse.model_validate(events_response("new_message")),
            RuntimeError("хватит"),
        ]

        async def get_events(**_: Any) -> EventsResponse:
            outcome = outcomes.pop(0)
            if isinstance(outcome, BaseException):
                raise outcome
            return outcome

        dispatcher.bot.get_events = get_events  # type: ignore[attr-defined]
        dispatcher.register_handler(Recorder(log, "handler", filters=Filter.message))

        with pytest.raises(RuntimeError, match="хватит"):
            await dispatcher.start_polling()

        assert log == ["handler"]
        assert dispatcher.last_event_id == 1

    async def test_retry_delay_grows(
        self, dispatcher: Dispatcher, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        delays: list[float] = []

        async def fake_sleep(delay: float) -> None:
            delays.append(delay)

        monkeypatch.setattr(asyncio, "sleep", fake_sleep)

        async def get_events(**_: Any) -> Any:  # noqa: ANN401
            if len(delays) < 3:
                raise TimeoutError
            msg = "хватит"
            raise RuntimeError(msg)

        dispatcher.bot.get_events = get_events  # type: ignore[attr-defined]

        with pytest.raises(RuntimeError, match="хватит"):
            await dispatcher.start_polling()

        assert delays == list(dispatcher.RETRY_DELAYS[:3])

    async def test_code_errors_still_propagate(self, dispatcher: Dispatcher) -> None:
        """Ошибка не сетевая — поднимаем, а не крутим бесконечный повтор."""

        async def get_events(**_: Any) -> Any:  # noqa: ANN401
            msg = "сломалось"
            raise ValueError(msg)

        dispatcher.bot.get_events = get_events  # type: ignore[attr-defined]

        with pytest.raises(ValueError, match="сломалось"):
            await dispatcher.start_polling()

    async def test_poll_time_is_20_seconds(self, dispatcher: Dispatcher) -> None:
        calls: list[dict[str, Any]] = []

        async def get_events(**kwargs: Any) -> Any:  # noqa: ANN401
            calls.append(kwargs)
            msg = "хватит"
            raise RuntimeError(msg)

        dispatcher.bot.get_events = get_events  # type: ignore[attr-defined]
        with pytest.raises(RuntimeError, match="хватит"):
            await dispatcher.start_polling()

        assert calls == [{"last_event_id": 0, "poll_time": 20}]


class TestLogContext:
    """Контекст логирования вокруг обработки события."""

    async def test_context_is_bound_for_handlers(self, dispatcher: Dispatcher) -> None:
        """Поля события видны любому коду, который вызвал хэндлер."""
        seen: dict[str, Any] = {}

        class Peeker(HandlerBase):
            async def handle(self, event: Event, dispatcher: Dispatcher) -> None:  # noqa: ARG002
                seen.update(structlog.contextvars.get_contextvars())

        dispatcher.register_handler(Peeker())
        event = make_event("new_message")

        await dispatcher.trigger(event)

        assert seen["event_id"] == event.eventId
        assert seen["event_type"] == "newMessage"
        assert seen["chat_id"] == event.payload.chat.chatId
        assert seen["user_id"] == event.payload.sender.userId
        assert seen["trace_id"]
        assert seen["handler"] == "Peeker"

    async def test_parallel_handlers_do_not_share_handler_field(
        self, dispatcher: Dispatcher
    ) -> None:
        """Своя задача — своя копия контекста, имена не перетираются."""
        seen: dict[str, str] = {}

        class Slow(HandlerBase):
            def __init__(self, name: str, delay: float) -> None:
                super().__init__()
                self.name = name
                self.delay = delay
                type(self).__name__ = name

            async def handle(self, event: Event, dispatcher: Dispatcher) -> None:  # noqa: ARG002
                await asyncio.sleep(self.delay)
                seen[self.name] = structlog.contextvars.get_contextvars()["handler"]

        # Разные классы: имя хэндлера берётся из типа.
        first = type("First", (Slow,), {})("First", 0.02)
        second = type("Second", (Slow,), {})("Second", 0.0)
        dispatcher.register_handler(first)
        dispatcher.register_handler(second)

        await dispatcher.trigger(make_event("new_message"))

        assert seen == {"First": "First", "Second": "Second"}

    async def test_context_does_not_leak_after_event(
        self, dispatcher: Dispatcher
    ) -> None:
        await dispatcher.trigger(make_event("new_message"))

        assert "trace_id" not in structlog.contextvars.get_contextvars()

    async def test_trace_id_is_new_for_every_event(
        self, dispatcher: Dispatcher
    ) -> None:
        traces: list[str] = []

        class Peeker(HandlerBase):
            async def handle(self, event: Event, dispatcher: Dispatcher) -> None:  # noqa: ARG002
                traces.append(structlog.contextvars.get_contextvars()["trace_id"])

        dispatcher.register_handler(Peeker())

        await dispatcher.trigger(make_event("new_message"))
        await dispatcher.trigger(make_event("new_message"))

        assert len(set(traces)) == 2

    async def test_failed_handler_logs_with_context(
        self, dispatcher: Dispatcher, caplog: pytest.LogCaptureFixture
    ) -> None:
        """Строка об ошибке несёт чат и хэндлер — иначе её не привязать."""

        class Boom(HandlerBase):
            async def handle(self, event: Event, dispatcher: Dispatcher) -> None:  # noqa: ARG002
                msg = "боом"
                raise RuntimeError(msg)

        dispatcher.register_handler(Boom())
        event = make_event("new_message")

        with caplog.at_level("ERROR", logger="vkt_dispatcher"):
            await dispatcher.trigger(event)

        (record,) = [r for r in caplog.records if r.name == "vkt_dispatcher"]
        assert "handler.failed" in record.getMessage()
        assert event.payload.chat.chatId in record.getMessage()
        assert "Boom" in record.getMessage()


class TestCallbackQueryContext:
    """У callbackQuery чат лежит внутри сообщения, а не в payload."""

    async def test_chat_and_user_are_found(self, dispatcher: Dispatcher) -> None:
        seen: dict[str, Any] = {}

        class Peeker(HandlerBase):
            async def handle(self, event: Event, dispatcher: Dispatcher) -> None:  # noqa: ARG002
                seen.update(structlog.contextvars.get_contextvars())

        dispatcher.register_handler(Peeker())
        event = make_event("callback_query")

        await dispatcher.trigger(event)

        assert seen["chat_id"] == event.payload.message.chat.chatId
        assert seen["user_id"] == event.payload.sender.userId
