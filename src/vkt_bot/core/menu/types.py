"""Типы экранов и контекста интерактивного меню."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any, Literal

if TYPE_CHECKING:
    from sqlalchemy.ext.asyncio import AsyncSession

    from vkteams_client import VKTeams
    from vkt_bot.core.models.menu_session import MenuSession


@dataclass(slots=True)
class Screen:
    """Результат рендера экрана меню.

    ``alert`` — короткий текст для ``answerCallbackQuery`` (всплывающее
    уведомление); если ``text`` равен ``None``, сообщение не редактируется
    (используется для отказа в правах или no-op).
    """

    text: str | None = None
    keyboard: str | None = None
    parse_mode: Literal["HTML", "MarkdownV2"] | None = "HTML"
    alert: str | None = None
    show_alert: bool = False
    #: Если задано — обновить ``screen`` в ``MenuSession``.
    screen_name: str | None = None
    #: Если задано — заменить ``state`` в ``MenuSession``.
    state: dict[str, Any] | None = None
    #: Перевести сессию в режим ожидания текстового ввода.
    awaiting_input: str | None = None
    #: Явно сбросить режим ожидания текстового ввода.
    clear_input: bool = True
    #: Удалить ``MenuSession`` после обновления (например, при закрытии меню).
    close_session: bool = False


@dataclass(slots=True)
class MenuContext:
    """Контекст обработки нажатия кнопки или текстового ввода меню."""

    bot: VKTeams
    db: AsyncSession
    user_id: str
    chat_id: str
    msg_id: str
    menu_session: MenuSession
    is_admin: bool
    args: tuple[str, ...] = field(default_factory=tuple)

    @property
    def state(self) -> dict[str, Any]:
        return dict(self.menu_session.state or {})
