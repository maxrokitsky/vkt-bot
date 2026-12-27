from __future__ import annotations

from collections.abc import Awaitable, Callable, Sequence
from contextvars import ContextVar
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any, Protocol

if TYPE_CHECKING:
    from vkteams_client.client import VKTeams
    from vkteams_client.types import Event

    from .dispatcher import Dispatcher
    from .handlers import HandlerBase


type CallNext = Callable[[], Awaitable[None]]

#: Помечает, что ``run_handler`` уже обернул вызов в ``handler.middlewares``,
#: чтобы ``HandlerBase.handle`` не прогонял их повторно.
_handler_middlewares_active: ContextVar[bool] = ContextVar(
    "_handler_middlewares_active", default=False
)


@dataclass(slots=True)
class MiddlewareContext:
    """Контекст выполнения цепочки middleware."""

    dispatcher: Dispatcher
    bot: VKTeams
    handler: HandlerBase | None = None
    data: dict[str, Any] = field(default_factory=dict)

    def for_handler(self, handler: HandlerBase) -> MiddlewareContext:
        """Создать контекст для конкретного хендлера с копией ``data``."""
        return MiddlewareContext(
            dispatcher=self.dispatcher,
            bot=self.bot,
            handler=handler,
            data=dict(self.data),
        )


class Middleware(Protocol):
    """Контракт middleware: класс с ``__call__`` или ``async def``-функция."""

    async def __call__(
        self,
        call_next: CallNext,
        event: Event,
        ctx: MiddlewareContext,
    ) -> None: ...


async def run_middleware_chain(
    middlewares: Sequence[Middleware],
    final: CallNext,
    event: Event,
    ctx: MiddlewareContext,
) -> None:
    """Выполнить цепочку middleware в луковичном порядке вокруг ``final``."""
    call_next = final
    for middleware in reversed(middlewares):
        next_step = call_next

        async def _step(
            _mw: Middleware = middleware,
            _next: CallNext = next_step,
        ) -> None:
            await _mw(_next, event, ctx)

        call_next = _step

    await call_next()
