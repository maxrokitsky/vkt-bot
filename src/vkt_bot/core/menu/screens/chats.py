"""Экраны управления чатами: список, поиск по ссылке, карточка, настройки чата."""

from __future__ import annotations

import html
import math
from typing import TYPE_CHECKING

import sqlalchemy as sa

from vkteams_client.enums import ChatType
from vkt_bot.core.chatinfo import enrich_chat
from vkt_bot.core.chats import (
    can_view_chat,
    find_chat_by_ref,
    format_chat_title,
    not_a_thread_condition,
)
from vkt_bot.core.events import Actor, EventType, emit
from vkt_bot.core.menu.keyboard import build_keyboard, cb_button, pagination_row
from vkt_bot.core.menu.router import menu_router
from vkt_bot.core.menu.types import MenuContext, Screen
from vkt_bot.core.messages import history_enabled, set_chat_history
from vkt_bot.core.models.chat import Chat, ChatMembership
from vkt_bot.core.models.event import ActorType, EntityType, EventSource
from vkt_bot.core.models.user import ChatUser
from vkt_bot.core.models.webhook import Webhook
from vkt_bot.core.threads import set_thread_autosubscribe

if TYPE_CHECKING:
    from vkteams_client.types import NewMessageEvent

CHATS_PER_PAGE = 6
MEMBERS_PER_PAGE = 10


def _parse_page(args: tuple[str, ...]) -> int:
    if args and args[0].isdigit():
        return max(1, int(args[0]))
    return 1


def _has_gitlab_plugin() -> bool:
    try:
        import vkt_gitlab  # noqa: F401
    except ImportError:
        return False
    return True


async def _load_authorized_chat(
    ctx: MenuContext, chat_id: str | None = None
) -> Chat | None:
    target_id = chat_id or ctx.state.get("chat_id")
    if not target_id:
        return None
    chat = await ctx.db.get(Chat, str(target_id))
    if chat is None:
        return None
    if not await can_view_chat(ctx.db, ctx.user_id, chat.id, is_admin=ctx.is_admin):
        return None
    return chat


@menu_router.action("c:l")
async def render_chats_list(ctx: MenuContext) -> Screen:
    """Список доступных пользователю групповых чатов (без обсуждений-тредов)."""
    page = _parse_page(ctx.args)
    not_a_thread = not_a_thread_condition()
    if ctx.is_admin:
        stmt = (
            sa.select(Chat)
            .where(Chat.type != ChatType.PRIVATE, not_a_thread)
            .order_by(Chat.title, Chat.id)
        )
    else:
        stmt = (
            sa.select(Chat)
            .join(ChatMembership, ChatMembership.chat_id == Chat.id)
            .where(
                ChatMembership.user_id == ctx.user_id,
                Chat.type != ChatType.PRIVATE,
                not_a_thread,
            )
            .order_by(Chat.title, Chat.id)
        )

    chats = list((await ctx.db.scalars(stmt)).all())
    total_pages = max(1, math.ceil(len(chats) / CHATS_PER_PAGE))
    page = min(page, total_pages)
    start = (page - 1) * CHATS_PER_PAGE
    chunk = chats[start : start + CHATS_PER_PAGE]

    scope_label = "все чаты бота" if ctx.is_admin else "ваши чаты"
    lines = [
        f"<b>💬 Управление чатами ({len(chats)})</b>\n<i>Показаны: {scope_label}</i>\n"
    ]
    if not chats:
        lines.append("Доступных групповых чатов пока нет.")
    else:
        lines.append("Выберите чат из списка или откройте по ссылке:")

    rows: list[list[dict[str, str]]] = []
    for idx, chat in enumerate(chunk):
        title = format_chat_title(chat) or chat.id
        rows.append([cb_button(title[:40], f"m:c:i:{idx}")])

    pager = pagination_row("m:c:l", page, total_pages)
    if pager:
        rows.append(pager)
    rows.append([cb_button("🔗 Открыть чат по ссылке", "m:c:link", style="primary")])
    rows.append([cb_button("← Главное меню", "m:home")])

    return Screen(
        text="\n".join(lines),
        keyboard=build_keyboard(rows),
        screen_name="chats_list",
        state={
            "chats_page": page,
            "chat_ids": [c.id for c in chunk],
        },
    )


@menu_router.action("c:i")
async def open_chat_from_list(ctx: MenuContext) -> Screen:
    """Открыть карточку чата по индексу из списка."""
    chat_ids: list[str] = ctx.state.get("chat_ids", [])
    idx = int(ctx.args[0]) if ctx.args and ctx.args[0].isdigit() else -1
    if not (0 <= idx < len(chat_ids)):
        return await render_chats_list(ctx)
    return await render_chat_card(ctx, chat_id=chat_ids[idx])


@menu_router.action("c:link")
async def prompt_chat_link(ctx: MenuContext) -> Screen:
    """Запросить ссылку на чат или ``chatId``."""
    return Screen(
        text=(
            "<b>🔗 Открыть чат по ссылке</b>\n\n"
            "Пришлите ссылку-приглашение на чат (например, "
            "<code>https://myteam.mail.ru/profile/...</code>) или его <code>chatId</code>.\n"
            "Для отмены нажмите кнопку ниже или введите <code>/cancel</code>."
        ),
        keyboard=build_keyboard([[cb_button("✖ Отмена", "m:c:l:1")]]),
        screen_name="chat_link_wait",
        awaiting_input="chat:by_link",
    )


@menu_router.input("chat:by_link")
async def handle_chat_link_input(ctx: MenuContext, event: NewMessageEvent) -> Screen:
    """Найти чат по ссылке/ID, проверить права и открыть его карточку."""
    raw = (event.payload.text or "").strip()
    chat = await find_chat_by_ref(ctx.db, raw)
    if chat is None:
        return Screen(
            text=(
                "<b>⚠️ Чат не найден</b>\n\n"
                "Убедитесь, что бот добавлен в этот чат и ссылка корректна.\n"
                "Отправьте другую ссылку/ID или нажмите «Отмена»."
            ),
            keyboard=build_keyboard([[cb_button("✖ Отмена", "m:c:l:1")]]),
            screen_name="chat_link_wait",
            awaiting_input="chat:by_link",
        )

    if not await can_view_chat(ctx.db, ctx.user_id, chat.id, is_admin=ctx.is_admin):
        return Screen(
            text=(
                "<b>⛔ Нет доступа к чату</b>\n\n"
                "Управлять или просматривать можно только чаты, в которых вы состоите "
                "(или с правами администратора)."
            ),
            keyboard=build_keyboard([[cb_button("← К списку чатов", "m:c:l:1")]]),
            screen_name="chat_denied",
        )

    return await render_chat_card(ctx, chat_id=chat.id)


@menu_router.action("c:v")
async def render_chat_card(ctx: MenuContext, *, chat_id: str | None = None) -> Screen:
    """Карточка выбранного чата."""
    chat = await _load_authorized_chat(ctx, chat_id=chat_id)
    if chat is None:
        screen = await render_chats_list(ctx)
        screen.alert = "Чат не найден или нет доступа."
        screen.show_alert = True
        return screen

    title = format_chat_title(chat) or chat.id
    members_count = (
        await ctx.db.scalar(
            sa.select(sa.func.count(ChatMembership.id)).where(
                ChatMembership.chat_id == chat.id
            )
        )
        or 0
    )
    webhooks_count = (
        await ctx.db.scalar(
            sa.select(sa.func.count(Webhook.id)).where(Webhook.chat_id == chat.id)
        )
        or 0
    )
    hist_on = await history_enabled(ctx.db, chat.id)

    lines = [
        f"<b>💬 {html.escape(title)}</b>\n",
        f"• <b>ID:</b> <code>{html.escape(chat.id)}</code>",
        f"• <b>Участников:</b> {members_count}",
        f"• <b>Запись истории:</b> {'✅ Вкл' if hist_on else '❌ Выкл'}",
        f"• <b>Вебхуков:</b> {webhooks_count}",
    ]
    if chat.about:
        about_preview = chat.about.strip()
        if len(about_preview) > 120:
            about_preview = about_preview[:120].rstrip() + "…"
        lines.append(f"• <b>Описание:</b> {html.escape(about_preview)}")

    rows: list[list[dict[str, str]]] = [
        [
            cb_button(f"👥 Участники ({members_count})", "m:c:mem:1"),
            cb_button(f"🔗 Вебхуки ({webhooks_count})", "m:w:l:1"),
        ]
    ]
    if _has_gitlab_plugin():
        rows.append([cb_button("🦊 GitLab-вебхуки", "m:gl:l:1")])

    if ctx.is_admin:
        hist_label = "📜 История: выключить" if hist_on else "📜 История: включить"
        rows.append([cb_button(hist_label, "m:c:hist")])
        rows.append(
            [
                cb_button("🧵 Обсуждения: Вкл", "m:c:thr:on"),
                cb_button("🧵 Обсуждения: Выкл", "m:c:thr:off"),
            ]
        )
        rows.append([cb_button("🔄 Обновить инфо чата", "m:c:sync")])

    back_page = ctx.state.get("chats_page", 1)
    rows.append([cb_button("← К списку чатов", f"m:c:l:{back_page}")])

    state = ctx.state
    state["chat_id"] = chat.id
    return Screen(
        text="\n".join(lines),
        keyboard=build_keyboard(rows),
        screen_name="chat_card",
        state=state,
    )


@menu_router.action("c:mem")
async def render_chat_members(ctx: MenuContext) -> Screen:
    """Список участников выбранного чата."""
    chat = await _load_authorized_chat(ctx)
    if chat is None:
        return await render_chats_list(ctx)

    page = _parse_page(ctx.args)
    users = list(
        (
            await ctx.db.scalars(
                sa.select(ChatUser)
                .join(ChatMembership, ChatMembership.user_id == ChatUser.id)
                .where(ChatMembership.chat_id == chat.id)
                .order_by(ChatUser.id)
            )
        ).all()
    )
    total_pages = max(1, math.ceil(len(users) / MEMBERS_PER_PAGE))
    page = min(page, total_pages)
    start = (page - 1) * MEMBERS_PER_PAGE
    chunk = users[start : start + MEMBERS_PER_PAGE]

    title = format_chat_title(chat) or chat.id
    lines = [f"<b>👥 Участники «{html.escape(title)}» ({len(users)})</b>\n"]
    if not users:
        lines.append("Список участников пуст.")
    else:
        for idx, u in enumerate(chunk, start=start + 1):
            bot_tag = " 🤖" if u.is_bot else ""
            name = u.display_name
            suffix = f" (<code>{html.escape(u.id)}</code>)" if name != u.id else ""
            lines.append(f"{idx}. {html.escape(name)}{bot_tag}{suffix}")

    rows: list[list[dict[str, str]]] = []
    pager = pagination_row("m:c:mem", page, total_pages)
    if pager:
        rows.append(pager)
    rows.append([cb_button("← К чату", "m:c:v")])

    return Screen(
        text="\n".join(lines),
        keyboard=build_keyboard(rows),
        screen_name="chat_members",
    )


@menu_router.action("c:hist")
async def toggle_chat_history(ctx: MenuContext) -> Screen:
    """Переключить запись истории сообщений в выбранном чате (только админ)."""
    if not ctx.is_admin:
        return Screen(
            alert="Изменять настройки чата может только администратор.", show_alert=True
        )
    chat = await _load_authorized_chat(ctx)
    if chat is None:
        return await render_chats_list(ctx)

    current = await history_enabled(ctx.db, chat.id)
    new_val = not current
    await set_chat_history(ctx.db, chat.id, enabled=new_val)
    screen = await render_chat_card(ctx, chat_id=chat.id)
    screen.alert = (
        "Запись истории включена." if new_val else "Запись истории выключена."
    )
    return screen


@menu_router.action("c:thr")
async def toggle_chat_threads(ctx: MenuContext) -> Screen:
    """Включить или выключить автоподписку на обсуждения чата (только админ)."""
    if not ctx.is_admin:
        return Screen(
            alert="Изменять настройки чата может только администратор.", show_alert=True
        )
    chat = await _load_authorized_chat(ctx)
    if chat is None:
        return await render_chats_list(ctx)

    enable = (ctx.args[0] if ctx.args else "on") == "on"
    ok = await set_thread_autosubscribe(ctx.bot, chat.id, enable=enable)
    if ok:
        await emit(
            ctx.db,
            EventType.THREAD_AUTOSUBSCRIBE_CHANGED,
            actor=Actor(ActorType.USER, ctx.user_id, ctx.user_id),
            source=EventSource.COMMAND,
            chat_id=chat.id,
            entity=(EntityType.CHAT, chat.id),
            payload={"enabled": "включена" if enable else "выключена"},
        )
    screen = await render_chat_card(ctx, chat_id=chat.id)
    if not ok:
        screen.alert = "Не удалось изменить подписку на обсуждения."
        screen.show_alert = True
    else:
        screen.alert = (
            "Автоподписка на обсуждения включена."
            if enable
            else "Автоподписка на обсуждения выключена."
        )
    return screen


@menu_router.action("c:sync")
async def sync_chat_info(ctx: MenuContext) -> Screen:
    """Принудительно обновить метаданные чата через ``chats/getInfo`` (только админ)."""
    if not ctx.is_admin:
        return Screen(alert="Доступно только администраторам.", show_alert=True)
    chat = await _load_authorized_chat(ctx)
    if chat is None:
        return await render_chats_list(ctx)

    await enrich_chat(ctx.bot, chat.id, force=True)
    screen = await render_chat_card(ctx, chat_id=chat.id)
    screen.alert = "Информация о чате обновлена."
    return screen
