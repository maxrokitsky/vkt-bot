"""Экраны управления вебхуками и GitLab-вебхуками выбранного чата."""

from __future__ import annotations

import html
import math
import uuid
from typing import TYPE_CHECKING
from urllib.parse import urljoin

import sqlalchemy as sa

from vkt_bot.config import settings
from vkt_bot.core.chats import can_view_chat, format_chat_title
from vkt_bot.core.events import Actor, EventType, emit
from vkt_bot.core.menu.keyboard import build_keyboard, cb_button, pagination_row
from vkt_bot.core.menu.router import menu_router
from vkt_bot.core.menu.screens.chats import render_chats_list
from vkt_bot.core.menu.types import MenuContext, Screen
from vkt_bot.core.models.chat import Chat
from vkt_bot.core.models.event import ActorType, EntityType, EventSource
from vkt_bot.core.models.webhook import Webhook
from vkt_bot.core.repositories.user import ChatUserRepository
from vkt_bot.core.repositories.webhook import WebhookRepository
from vkt_bot.core.security import get_password_hash, get_random_string
from vkt_bot.webapp.schemas.webhook import WebhookCreateSchema, WebhookUpdateSchema

if TYPE_CHECKING:
    from vkteams_client.types import NewMessageEvent

WEBHOOKS_PER_PAGE = 6


def _parse_page(args: tuple[str, ...]) -> int:
    if args and args[0].isdigit():
        return max(1, int(args[0]))
    return 1


async def _load_chat(ctx: MenuContext) -> Chat | None:
    chat_id = ctx.state.get("chat_id")
    if not chat_id:
        return None
    chat = await ctx.db.get(Chat, str(chat_id))
    if chat is None:
        return None
    if not await can_view_chat(ctx.db, ctx.user_id, chat.id, is_admin=ctx.is_admin):
        return None
    return chat


async def _load_webhook(
    ctx: MenuContext, webhook_id: str | None = None
) -> Webhook | None:
    target_id = webhook_id or ctx.state.get("webhook_id")
    chat_id = ctx.state.get("chat_id")
    if not target_id or not chat_id:
        return None
    wh = await ctx.db.get(Webhook, str(target_id))
    if wh is None or wh.chat_id != chat_id:
        return None
    return wh


# --------------------------------------------------------------------------- #
# Универсальные вебхуки чата
# --------------------------------------------------------------------------- #


@menu_router.action("w:l")
async def render_webhooks_list(ctx: MenuContext) -> Screen:
    """Список вебхуков выбранного чата."""
    chat = await _load_chat(ctx)
    if chat is None:
        return await render_chats_list(ctx)

    page = _parse_page(ctx.args)
    webhooks = await WebhookRepository(ctx.db).list_by_chat(chat.id)
    total_pages = max(1, math.ceil(len(webhooks) / WEBHOOKS_PER_PAGE))
    page = min(page, total_pages)
    start = (page - 1) * WEBHOOKS_PER_PAGE
    chunk = webhooks[start : start + WEBHOOKS_PER_PAGE]

    title = format_chat_title(chat) or chat.id
    lines = [f"<b>🔗 Вебхуки чата «{html.escape(title)}» ({len(webhooks)})</b>\n"]
    if not webhooks:
        lines.append("В этом чате пока нет вебхуков.")
    else:
        lines.append("Выберите вебхук для просмотра или управления:")

    rows: list[list[dict[str, str]]] = []
    for idx, wh in enumerate(chunk):
        badge = "✅" if wh.is_active else "❌"
        rows.append([cb_button(f"{badge} {wh.name[:34]}", f"m:w:i:{idx}")])

    pager = pagination_row("m:w:l", page, total_pages)
    if pager:
        rows.append(pager)
    if ctx.is_admin:
        rows.append([cb_button("+ Создать вебхук", "m:w:add", style="primary")])
    rows.append([cb_button("← К чату", "m:c:v")])

    state = ctx.state
    state["wh_page"] = page
    state["wh_ids"] = [w.id for w in chunk]
    return Screen(
        text="\n".join(lines),
        keyboard=build_keyboard(rows),
        screen_name="webhooks_list",
        state=state,
    )


@menu_router.action("w:i")
async def open_webhook_from_list(ctx: MenuContext) -> Screen:
    """Открыть карточку вебхука по индексу из списка."""
    wh_ids: list[str] = ctx.state.get("wh_ids", [])
    idx = int(ctx.args[0]) if ctx.args and ctx.args[0].isdigit() else -1
    if not (0 <= idx < len(wh_ids)):
        return await render_webhooks_list(ctx)
    return await render_webhook_card(ctx, webhook_id=wh_ids[idx])


@menu_router.action("w:v")
async def render_webhook_card(
    ctx: MenuContext,
    *,
    webhook_id: str | None = None,
    banner: str | None = None,
) -> Screen:
    """Карточка универсального вебхука."""
    chat = await _load_chat(ctx)
    if chat is None:
        return await render_chats_list(ctx)

    wh = await _load_webhook(ctx, webhook_id=webhook_id)
    if wh is None:
        screen = await render_webhooks_list(ctx)
        screen.alert = "Вебхук не найден."
        screen.show_alert = True
        return screen

    base_url = settings.public_url or "http://localhost:8765"
    webhook_url = f"{base_url}/webhooks/{wh.id}"
    status = "✅ Активен" if wh.is_active else "❌ Выключен"

    lines: list[str] = []
    if banner:
        lines.append(banner)
        lines.append("")
    lines.extend(
        [
            f"<b>🔗 Вебхук «{html.escape(wh.name)}»</b>\n",
            f"• <b>ID:</b> <code>{html.escape(wh.id)}</code>",
            f"• <b>Статус:</b> {status}",
            f"• <b>Создатель:</b> <code>{html.escape(wh.created_by)}</code>",
            f"• <b>URL:</b> <code>{html.escape(webhook_url)}</code>",
        ]
    )

    rows: list[list[dict[str, str]]] = []
    if ctx.is_admin:
        toggle_label = "⏸ Выключить" if wh.is_active else "▶ Включить"
        rows.append(
            [
                cb_button(toggle_label, "m:w:t"),
                cb_button("🔑 Сбросить ключ", "m:w:rg"),
            ]
        )
        rows.append([cb_button("🗑 Удалить вебхук", "m:w:del", style="attention")])
    rows.append(
        [cb_button("← К списку вебхуков", f"m:w:l:{ctx.state.get('wh_page', 1)}")]
    )

    state = ctx.state
    state["webhook_id"] = wh.id
    return Screen(
        text="\n".join(lines),
        keyboard=build_keyboard(rows),
        screen_name="webhook_card",
        state=state,
    )


@menu_router.action("w:add")
async def prompt_create_webhook(ctx: MenuContext) -> Screen:
    """Запросить название нового вебхука."""
    if not ctx.is_admin:
        return Screen(
            alert="Создавать вебхуки может только администратор.", show_alert=True
        )
    chat = await _load_chat(ctx)
    if chat is None:
        return await render_chats_list(ctx)

    return Screen(
        text=(
            "<b>✏️ Создание вебхука</b>\n\n"
            "Отправьте название нового вебхука.\n"
            "Для отмены нажмите кнопку ниже или введите <code>/cancel</code>."
        ),
        keyboard=build_keyboard([[cb_button("✖ Отмена", "m:w:l:1")]]),
        screen_name="wh_create_wait",
        awaiting_input="wh:create",
    )


@menu_router.input("wh:create")
async def handle_create_webhook_input(
    ctx: MenuContext, event: NewMessageEvent
) -> Screen:
    """Создать вебхук из сообщения пользователя и показать его API-ключ."""
    if not ctx.is_admin:
        return await render_webhooks_list(ctx)
    chat = await _load_chat(ctx)
    if chat is None:
        return await render_chats_list(ctx)

    name = (event.payload.text or "").strip()
    if not name:
        return Screen(
            text="<b>⚠️ Название не может быть пустым</b>\n\nВведите название вебхука или нажмите «Отмена».",
            keyboard=build_keyboard([[cb_button("✖ Отмена", "m:w:l:1")]]),
            screen_name="wh_create_wait",
            awaiting_input="wh:create",
        )

    repo = WebhookRepository(ctx.db)
    existing = await repo.list_by_chat(chat.id)
    if any(w.name.lower() == name.lower() for w in existing):
        return Screen(
            text=(
                f"<b>⚠️ Вебхук «{html.escape(name)}» уже существует в этом чате</b>\n\n"
                "Введите другое название или нажмите «Отмена»."
            ),
            keyboard=build_keyboard([[cb_button("✖ Отмена", "m:w:l:1")]]),
            screen_name="wh_create_wait",
            awaiting_input="wh:create",
        )

    await ChatUserRepository(ctx.db).sync_profile(event.payload.sender)
    wh, api_key = await repo.create_with_api_key(
        WebhookCreateSchema(name=name, chat_id=chat.id, webhook_metadata={}),
        creator_id=ctx.user_id,
    )
    await emit(
        ctx.db,
        EventType.WEBHOOK_CREATED,
        actor=Actor.from_event(event),
        source=EventSource.COMMAND,
        chat_id=chat.id,
        entity=(EntityType.WEBHOOK, wh.id),
        payload={"name": name},
    )

    banner = (
        "✅ <b>Вебхук создан!</b> Сохраните API-ключ — повторно он не показывается:\n"
        f"<code>{html.escape(api_key)}</code>"
    )
    return await render_webhook_card(ctx, webhook_id=wh.id, banner=banner)


@menu_router.action("w:t")
async def toggle_webhook(ctx: MenuContext) -> Screen:
    """Включить или выключить вебхук."""
    if not ctx.is_admin:
        return Screen(alert="Доступно только администраторам.", show_alert=True)
    wh = await _load_webhook(ctx)
    if wh is None:
        return await render_webhooks_list(ctx)

    repo = WebhookRepository(ctx.db)
    update_data = WebhookUpdateSchema(is_active=not wh.is_active)
    updated = await repo.update(wh.id, update_data.model_dump(exclude_unset=True))
    await emit(
        ctx.db,
        EventType.WEBHOOK_UPDATED,
        actor=Actor(ActorType.USER, ctx.user_id, ctx.user_id),
        source=EventSource.COMMAND,
        chat_id=wh.chat_id,
        entity=(EntityType.WEBHOOK, wh.id),
        payload={"name": wh.name, "is_active": updated.is_active},
    )
    screen = await render_webhook_card(ctx, webhook_id=wh.id)
    screen.alert = "Вебхук включён." if updated.is_active else "Вебхук выключен."
    return screen


@menu_router.action("w:rg")
async def confirm_regen_webhook(ctx: MenuContext) -> Screen:
    """Подтвердить перегенерацию API-ключа вебхука."""
    if not ctx.is_admin:
        return Screen(alert="Доступно только администраторам.", show_alert=True)
    wh = await _load_webhook(ctx)
    if wh is None:
        return await render_webhooks_list(ctx)

    return Screen(
        text=(
            f"<b>⚠️ Перегенерировать API-ключ для «{html.escape(wh.name)}»?</b>\n\n"
            "Старый ключ сразу перестанет работать."
        ),
        keyboard=build_keyboard(
            [
                [
                    cb_button("🔑 Сбросить ключ", "m:w:rg:ok", style="attention"),
                    cb_button("✖ Отмена", "m:w:v"),
                ]
            ]
        ),
        screen_name="wh_regen_confirm",
    )


@menu_router.action("w:rg:ok")
async def execute_regen_webhook(ctx: MenuContext) -> Screen:
    """Перегенерировать API-ключ вебхука."""
    if not ctx.is_admin:
        return Screen(alert="Доступно только администраторам.", show_alert=True)
    wh = await _load_webhook(ctx)
    if wh is None:
        return await render_webhooks_list(ctx)

    updated, new_key = await WebhookRepository(ctx.db).regenerate_api_key(wh.id)
    await emit(
        ctx.db,
        EventType.WEBHOOK_KEY_REGENERATED,
        actor=Actor(ActorType.USER, ctx.user_id, ctx.user_id),
        source=EventSource.COMMAND,
        chat_id=updated.chat_id,
        entity=(EntityType.WEBHOOK, wh.id),
        payload={"name": wh.name},
    )
    banner = (
        "🔑 <b>Новый API-ключ (сохраните его):</b>\n"
        f"<code>{html.escape(new_key)}</code>"
    )
    return await render_webhook_card(ctx, webhook_id=wh.id, banner=banner)


@menu_router.action("w:del")
async def confirm_delete_webhook(ctx: MenuContext) -> Screen:
    """Подтвердить удаление вебхука."""
    if not ctx.is_admin:
        return Screen(alert="Доступно только администраторам.", show_alert=True)
    wh = await _load_webhook(ctx)
    if wh is None:
        return await render_webhooks_list(ctx)

    return Screen(
        text=(
            f"<b>⚠️ Удалить вебхук «{html.escape(wh.name)}»?</b>\n\n"
            "Восстановить его после удаления будет невозможно."
        ),
        keyboard=build_keyboard(
            [
                [
                    cb_button("🗑 Удалить", "m:w:del:ok", style="attention"),
                    cb_button("✖ Отмена", "m:w:v"),
                ]
            ]
        ),
        screen_name="wh_del_confirm",
    )


@menu_router.action("w:del:ok")
async def execute_delete_webhook(ctx: MenuContext) -> Screen:
    """Удалить вебхук после подтверждения."""
    if not ctx.is_admin:
        return Screen(alert="Доступно только администраторам.", show_alert=True)
    wh = await _load_webhook(ctx)
    if wh is None:
        return await render_webhooks_list(ctx)

    wh_id = wh.id
    wh_name = wh.name
    chat_id = wh.chat_id
    await ctx.db.delete(wh)
    await emit(
        ctx.db,
        EventType.WEBHOOK_DELETED,
        actor=Actor(ActorType.USER, ctx.user_id, ctx.user_id),
        source=EventSource.COMMAND,
        chat_id=chat_id,
        entity=(EntityType.WEBHOOK, wh_id),
        payload={"name": wh_name},
    )
    ctx.args = ("1",)
    screen = await render_webhooks_list(ctx)
    screen.alert = f"Вебхук «{wh_name}» удалён."
    return screen


# --------------------------------------------------------------------------- #
# GitLab-вебхуки чата (опциональный плагин vkt_gitlab)
# --------------------------------------------------------------------------- #


@menu_router.action("gl:l")
async def render_gitlab_webhooks_list(
    ctx: MenuContext,
    *,
    banner: str | None = None,
) -> Screen:
    """Список GitLab-вебхуков выбранного чата."""
    chat = await _load_chat(ctx)
    if chat is None:
        return await render_chats_list(ctx)

    try:
        from vkt_gitlab.models import GlWebhook
    except ImportError:
        return Screen(alert="Плагин GitLab не подключён.", show_alert=True)

    webhooks = list(
        (
            await ctx.db.scalars(
                sa.select(GlWebhook)
                .where(GlWebhook.chat_id == chat.id)
                .order_by(GlWebhook.name)
            )
        ).all()
    )

    title = format_chat_title(chat) or chat.id
    lines: list[str] = []
    if banner:
        lines.append(banner)
        lines.append("")
    lines.append(
        f"<b>🦊 GitLab-вебхуки чата «{html.escape(title)}» ({len(webhooks)})</b>\n"
    )
    if not webhooks:
        lines.append("GitLab-вебхуков в этом чате нет.")
    else:
        for idx, wh in enumerate(webhooks, start=1):
            lines.append(f"{idx}. <b>{html.escape(wh.name)}</b> (<code>{wh.id}</code>)")

    rows: list[list[dict[str, str]]] = []
    if ctx.is_admin:
        for idx, wh in enumerate(webhooks):
            rows.append([cb_button(f"🗑 Удалить: {wh.name[:28]}", f"m:gl:del:{idx}")])
        rows.append(
            [cb_button("+ Добавить GitLab-вебхук", "m:gl:add", style="primary")]
        )
    rows.append([cb_button("← К чату", "m:c:v")])

    state = ctx.state
    state["gl_ids"] = [str(w.id) for w in webhooks]
    return Screen(
        text="\n".join(lines),
        keyboard=build_keyboard(rows),
        screen_name="gl_webhooks_list",
        state=state,
    )


@menu_router.action("gl:add")
async def prompt_create_gl_webhook(ctx: MenuContext) -> Screen:
    """Запросить название нового GitLab-вебхука."""
    if not ctx.is_admin:
        return Screen(alert="Доступно только администраторам.", show_alert=True)
    chat = await _load_chat(ctx)
    if chat is None:
        return await render_chats_list(ctx)

    return Screen(
        text=(
            "<b>✏️ Создание GitLab-вебхука</b>\n\n"
            "Отправьте название вебхука.\n"
            "Для отмены нажмите кнопку ниже или введите <code>/cancel</code>."
        ),
        keyboard=build_keyboard([[cb_button("✖ Отмена", "m:gl:l:1")]]),
        screen_name="gl_create_wait",
        awaiting_input="glwh:create",
    )


@menu_router.input("glwh:create")
async def handle_create_gl_webhook_input(
    ctx: MenuContext, event: NewMessageEvent
) -> Screen:
    """Создать GitLab-вебхук из сообщения пользователя."""
    if not ctx.is_admin:
        return await render_gitlab_webhooks_list(ctx)
    chat = await _load_chat(ctx)
    if chat is None:
        return await render_chats_list(ctx)

    try:
        from vkt_gitlab.repositories import CreateGlWebhookSchema, GlWebhookRepository
    except ImportError:
        return await render_chats_list(ctx)

    name = (event.payload.text or "").strip()
    if not name:
        return Screen(
            text="<b>⚠️ Название не может быть пустым</b>",
            keyboard=build_keyboard([[cb_button("✖ Отмена", "m:gl:l:1")]]),
            screen_name="gl_create_wait",
            awaiting_input="glwh:create",
        )

    webhook_id = uuid.uuid4()
    base_url = settings.public_url or "http://localhost:8765"
    webhook_url = urljoin(base_url, f"/gl/webhooks/{webhook_id}")
    secret = get_random_string()
    await GlWebhookRepository(ctx.db).create(
        CreateGlWebhookSchema(
            id=webhook_id,
            name=name,
            chat_id=chat.id,
            created_by_id=ctx.user_id,
            hashed_secret=get_password_hash(secret),
        ),
        commit=False,
    )
    banner = (
        f"✅ <b>GitLab-вебхук «{html.escape(name)}» создан!</b>\n"
        f"• URL: <code>{html.escape(webhook_url)}</code>\n"
        f"• Secret token: <code>{html.escape(secret)}</code>"
    )
    return await render_gitlab_webhooks_list(ctx, banner=banner)


@menu_router.action("gl:del")
async def delete_gl_webhook(ctx: MenuContext) -> Screen:
    """Удалить GitLab-вебхук по индексу."""
    if not ctx.is_admin:
        return Screen(alert="Доступно только администраторам.", show_alert=True)
    chat = await _load_chat(ctx)
    if chat is None:
        return await render_chats_list(ctx)

    try:
        from vkt_gitlab.models import GlWebhook
    except ImportError:
        return Screen(alert="Плагин GitLab не подключён.", show_alert=True)

    gl_ids: list[str] = ctx.state.get("gl_ids", [])
    idx = int(ctx.args[0]) if ctx.args and ctx.args[0].isdigit() else -1
    if not (0 <= idx < len(gl_ids)):
        return await render_gitlab_webhooks_list(ctx)

    wh = await ctx.db.get(GlWebhook, uuid.UUID(gl_ids[idx]))
    if wh is not None and wh.chat_id == chat.id:
        name = wh.name
        await ctx.db.delete(wh)
        screen = await render_gitlab_webhooks_list(ctx)
        screen.alert = f"GitLab-вебхук «{name}» удалён."
        return screen

    return await render_gitlab_webhooks_list(ctx)
