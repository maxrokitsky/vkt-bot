"""Интерактивное меню бота на основе inline-клавиатуры."""

from . import screens as _screens  # noqa: F401
from .input import MenuInputMiddleware
from .keyboard import (
    EMPTY_KEYBOARD,
    build_keyboard,
    cb_button,
    open_menu_keyboard,
    url_button,
)
from .router import menu_router

__all__ = (
    "EMPTY_KEYBOARD",
    "MenuInputMiddleware",
    "build_keyboard",
    "cb_button",
    "menu_router",
    "open_menu_keyboard",
    "url_button",
)
