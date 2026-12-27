"""Экраны глобальных настроек бота (``bot_settings``, только для администраторов)."""

from __future__ import annotations

import html
from typing import TYPE_CHECKING

from vkt_bot.core.constants import DEFAULT_START_MESSAGE
from vkt_bot.core.events import Actor, EventType, emit
from vkt_bot.core.menu.keyboard import build_keyboard, cb_button
from vkt_bot.core.menu.router import menu_router
from vkt_bot.core.menu.types import MenuContext, Screen
from vkt_bot.core.models.event import ActorType, EntityType, EventSource
from vkt_bot.core.repositories.bot_settings import BotSettingsRepository

if TYPE_CHECKING:
    from vkteams_client.types import NewMessageEvent

#: (ключ в bot_settings, подпись, значение по умолчанию)
_BOOL_SETTINGS: dict[str, tuple[str, str, bool]] = {
    "threads": ("threads_autosubscribe", "Автоподписка на обсуждения", True),
    "history": ("messages_history", "Запись истории сообщений", True),
    "ai": ("ai_enabled", "ИИ-агент", True),
}


def _deny_admin() -> Screen:
    return Screen(
        alert="Доступно только администраторам.",
        show_alert=True,
    )


@menu_router.action("adm")
async def render_admin_settings(ctx: MenuContext) -> Screen:
    """Экран глобальных настроек бота."""
    if not ctx.is_admin:
        return _deny_admin()

    repo = BotSettingsRepository(ctx.db)
    lines = ["<b>⚙️ Глобальные настройки бота</b>\n"]
    rows: list[list[dict[str, str]]] = []

    for slug, (key, title, default) in _BOOL_SETTINGS.items():
        val = await repo.get_bool(key, default=default)
        badge = "✅ Вкл" if val else "❌ Выкл"
        lines.append(f"• {title}: <b>{badge}</b>")
        rows.append([cb_button(f"{title}: {badge}", f"m:adm:t:{slug}")])

    start_row = await repo.get_by_key("start_message")
    start_preview = (start_row.value if start_row else DEFAULT_START_MESSAGE).strip()
    if len(start_preview) > 120:
        start_preview = start_preview[:120].rstrip() + "…"
    lines.append(
        f"\n<b>Приветствие /start:</b>\n<blockquote>{html.escape(start_preview)}</blockquote>"
    )

    rows.append([cb_button("✏️ Изменить приветствие /start", "m:adm:start")])
    rows.append([cb_button("← Главное меню", "m:home")])

    return Screen(
        text="\n".join(lines),
        keyboard=build_keyboard(rows),
        screen_name="adm",
    )


@menu_router.action("adm:t")
async def toggle_bot_setting(ctx: MenuContext) -> Screen:
    """Переключить булеву настройку в ``bot_settings``."""
    if not ctx.is_admin:
        return _deny_admin()

    slug = ctx.args[0] if ctx.args else ""
    spec = _BOOL_SETTINGS.get(slug)
    if spec is None:
        return Screen(alert="Неизвестная настройка.", show_alert=True)

    key, title, default = spec
    repo = BotSettingsRepository(ctx.db)
    current = await repo.get_bool(key, default=default)
    new_val = not current
    await repo.set_value(key, "true" if new_val else "false")
    await emit(
        ctx.db,
        EventType.SETTINGS_CHANGED,
        actor=Actor(ActorType.USER, ctx.user_id, ctx.user_id),
        source=EventSource.COMMAND,
        chat_id=ctx.chat_id,
        entity=(EntityType.BOT_SETTINGS, key),
        payload={"key": key, "value": "true" if new_val else "false"},
    )
    screen = await render_admin_settings(ctx)
    state_label = "включено" if new_val else "выключено"
    screen.alert = f"{title}: {state_label}."
    return screen


@menu_router.action("adm:start")
async def prompt_start_message(ctx: MenuContext) -> Screen:
    """Запросить новый текст приветствия ``/start``."""
    if not ctx.is_admin:
        return _deny_admin()

    return Screen(
        text=(
            "<b>✏️ Изменение приветствия /start</b>\n\n"
            "Отправьте новым сообщением текст приветствия.\n"
            "Для отмены нажмите кнопку ниже или введите <code>/cancel</code>."
        ),
        keyboard=build_keyboard([[cb_button("✖ Отмена", "m:adm")]]),
        screen_name="adm_start_wait",
        awaiting_input="adm:start_msg",
    )


@menu_router.input("adm:start_msg")
async def handle_start_message_input(
    ctx: MenuContext,
    event: NewMessageEvent,
) -> Screen:
    """Сохранить новый текст ``start_message`` из сообщения пользователя."""
    if not ctx.is_admin:
        return await render_admin_settings(ctx)

    value = (event.payload.text or "").strip()
    if not value:
        return Screen(
            text=(
                "<b>⚠️ Пустой текст</b>\n\n"
                "Отправьте непустой текст приветствия или нажмите «Отмена»."
            ),
            keyboard=build_keyboard([[cb_button("✖ Отмена", "m:adm")]]),
            screen_name="adm_start_wait",
            awaiting_input="adm:start_msg",
        )

    await BotSettingsRepository(ctx.db).set_value("start_message", value)
    await emit(
        ctx.db,
        EventType.SETTINGS_CHANGED,
        actor=Actor(ActorType.USER, ctx.user_id, ctx.user_id),
        source=EventSource.COMMAND,
        chat_id=ctx.chat_id,
        entity=(EntityType.BOT_SETTINGS, "start_message"),
        payload={"key": "start_message"},
    )
    screen = await render_admin_settings(ctx)
    screen.text = "✅ Приветствие /start обновлено.\n\n" + (screen.text or "")
    return screen
