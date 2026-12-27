"""Сборка ``inlineKeyboardMarkup`` для VK Teams."""

from __future__ import annotations

import json
from typing import Any, Literal

ButtonStyle = Literal["base", "primary", "attention"]

#: Пустая клавиатура (удаляет кнопки при ``messages/editText``).
EMPTY_KEYBOARD = "[]"


def cb_button(
    text: str,
    callback_data: str,
    *,
    style: ButtonStyle = "base",
) -> dict[str, str]:
    """Кнопка с ``callbackData``."""
    btn: dict[str, str] = {"text": text, "callbackData": callback_data}
    if style != "base":
        btn["style"] = style
    return btn


def url_button(
    text: str,
    url: str,
    *,
    style: ButtonStyle = "base",
) -> dict[str, str]:
    """Кнопка-ссылка."""
    btn: dict[str, str] = {"text": text, "url": url}
    if style != "base":
        btn["style"] = style
    return btn


def build_keyboard(rows: list[list[dict[str, str]]]) -> str:
    """Сериализовать список рядов кнопок в JSON для VK Teams."""
    non_empty = [row for row in rows if row]
    return json.dumps(non_empty, ensure_ascii=False)


def pagination_row(
    prefix: str,
    page: int,
    total_pages: int,
) -> list[dict[str, str]]:
    """Ряд пагинации «◀ / стр. X из Y / ▶» (пустой, если страница одна)."""
    if total_pages <= 1:
        return []
    row: list[dict[str, str]] = []
    if page > 1:
        row.append(cb_button("◀ Назад", f"{prefix}:{page - 1}"))
    row.append(cb_button(f"{page} / {total_pages}", "m:noop"))
    if page < total_pages:
        row.append(cb_button("Вперёд ▶", f"{prefix}:{page + 1}"))
    return row


def open_menu_keyboard() -> str:
    """Клавиатура с одной кнопкой «Открыть меню» (для ``/start`` и ``/help`` в ЛС)."""
    return build_keyboard([[cb_button("Открыть меню", "m:open", style="primary")]])


def parse_keyboard(markup: Any) -> list[list[dict[str, str]]]:  # noqa: ANN401
    """Вспомогательный разбор сериализованной клавиатуры."""
    if not markup:
        return []
    if isinstance(markup, str):
        return json.loads(markup)
    return markup
