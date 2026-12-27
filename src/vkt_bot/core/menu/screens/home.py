"""Главный экран меню, краткая справка и закрытие."""

from __future__ import annotations

import html

from vkt_bot.core.menu.keyboard import build_keyboard, cb_button
from vkt_bot.core.menu.router import menu_router
from vkt_bot.core.menu.types import MenuContext, Screen
from vkt_bot.core.roles import managed_role_ids

SHORT_HELP_HTML = (
    "<b>📖 Основные команды</b>\n\n"
    "• <code>/menu</code> — открыть интерактивное меню (в ЛС)\n"
    "• <code>/start</code> — приветствие и кнопка меню (в ЛС)\n"
    "• <code>/help</code> — полный список текстовых команд\n"
    "• <code>/login</code> — ссылка для входа в веб-панель\n"
    "• <code>@бот вопрос</code> — спросить ИИ-агента (или ответить на его сообщение)\n"
    "• <code>#роль</code> — позвать участников роли в чате"
)


@menu_router.action("home")
async def render_home(ctx: MenuContext) -> Screen:
    """Главный экран меню (набор разделов зависит от прав)."""
    managed = await managed_role_ids(ctx.db, ctx.user_id)
    if ctx.is_admin:
        role_badge = "администратор"
    elif managed:
        role_badge = f"менеджер ролей ({len(managed)})"
    else:
        role_badge = "участник"

    text = (
        "<b>🏠 Главное меню</b>\n"
        f"Статус: <i>{html.escape(role_badge)}</i>\n\n"
        "Выберите раздел:"
    )

    rows = [
        [
            cb_button("👤 Мои настройки", "m:me"),
            cb_button("🏷 Роли", "m:r:l:1"),
        ],
        [
            cb_button("💬 Чаты", "m:c:l:1"),
            cb_button("🌐 Веб-панель", "m:me:login"),
        ],
    ]
    if ctx.is_admin:
        rows.append([cb_button("⚙️ Настройки бота", "m:adm")])
    rows.append(
        [
            cb_button("📖 Команды", "m:help"),
            cb_button("✖ Закрыть", "m:close"),
        ]
    )
    return Screen(
        text=text,
        keyboard=build_keyboard(rows),
        screen_name="home",
        state={},
    )


@menu_router.action("help")
async def render_help(ctx: MenuContext) -> Screen:  # noqa: ARG001
    """Краткая справка по командам внутри меню."""
    return Screen(
        text=SHORT_HELP_HTML,
        keyboard=build_keyboard([[cb_button("← Главное меню", "m:home")]]),
        screen_name="help",
    )


@menu_router.action("close")
async def close_menu(ctx: MenuContext) -> Screen:  # noqa: ARG001
    """Закрыть инстанс меню."""
    return Screen(
        text="Меню закрыто. Чтобы открыть снова, введите /menu.",
        # В VK Teams API пустой массив ``[]`` в ``inlineKeyboardMarkup``
        # отвергается с ошибкой ``array has too few items``; чтобы убрать
        # клавиатуру при ``editText``, параметр просто не передаётся.
        keyboard=None,
        parse_mode=None,
        close_session=True,
    )
