"""Экраны личного кабинета пользователя: профиль, роли, ИИ-лимит, вход в панель."""

from __future__ import annotations

import datetime
import html

import sqlalchemy as sa

from vkteams_client.enums import ChatType
from vkt_bot.config import settings
from vkt_bot.core.chatinfo import enrich_members
from vkt_bot.core.chats import format_chat_title
from vkt_bot.core.events import Actor, EventType, emit
from vkt_bot.core.menu.keyboard import build_keyboard, cb_button, url_button
from vkt_bot.core.menu.router import menu_router
from vkt_bot.core.menu.types import MenuContext, Screen
from vkt_bot.core.models.chat import Chat, ChatMembership
from vkt_bot.core.models.event import ActorType, EntityType, EventSource
from vkt_bot.core.models.role import Role, RoleAssignment, RoleManager
from vkt_bot.core.repositories.login_token import LoginTokenRepository
from vkt_bot.core.repositories.user import ChatUserRepository
from vkt_bot.core.security import is_owner


async def _user_ai_usage(ctx: MenuContext) -> tuple[bool, int, int] | None:
    """Вернуть ``(enabled, used_tokens_today, daily_limit)`` или ``None``, если плагин недоступен."""
    try:
        from vkt_ai.agent import agent_enabled
        from vkt_ai.config import get_ai_settings
        from vkt_ai.repositories import AgentSessionRepository
    except ImportError:
        return None

    ai_cfg = get_ai_settings()
    enabled = await agent_enabled(ctx.db)
    day_start = datetime.datetime.now(datetime.UTC).replace(
        hour=0, minute=0, second=0, microsecond=0
    )
    used = await AgentSessionRepository(ctx.db).tokens_since(ctx.user_id, day_start)
    return enabled, int(used), int(ai_cfg.daily_token_budget)


@menu_router.action("me")
async def render_profile(ctx: MenuContext) -> Screen:
    """Главный экран «Мои настройки и профиль»."""
    user = await ChatUserRepository(ctx.db).get_or_none(ctx.user_id)
    display_name = user.display_name if user else ctx.user_id

    my_roles = list(
        (
            await ctx.db.scalars(
                sa.select(Role.name)
                .join(RoleAssignment, RoleAssignment.role_id == Role.id)
                .where(RoleAssignment.user_id == ctx.user_id)
                .order_by(Role.name)
            )
        ).all()
    )
    managed_roles = list(
        (
            await ctx.db.scalars(
                sa.select(Role.name)
                .join(RoleManager, RoleManager.role_id == Role.id)
                .where(RoleManager.user_id == ctx.user_id)
                .order_by(Role.name)
            )
        ).all()
    )

    if ctx.is_admin:
        status = "администратор"
    elif managed_roles:
        status = "менеджер ролей"
    else:
        status = "участник"

    roles_line = (
        ", ".join(f"#{html.escape(r)}" for r in my_roles) if my_roles else "нет"
    )
    lines = [
        "<b>👤 Мои настройки и профиль</b>\n",
        f"• <b>Имя:</b> {html.escape(display_name)}",
        f"• <b>ID:</b> <code>{html.escape(ctx.user_id)}</code>",
        f"• <b>Статус:</b> {status}",
        f"• <b>Мои роли:</b> {roles_line}",
    ]
    if managed_roles:
        managed_line = ", ".join(f"#{html.escape(r)}" for r in managed_roles)
        lines.append(f"• <b>Управляю ролями:</b> {managed_line}")

    ai_info = await _user_ai_usage(ctx)
    if ai_info is not None:
        enabled, used, limit = ai_info
        ai_state = "включён" if enabled else "выключен"
        limit_str = f"{used:,} / {limit:,}" if limit > 0 else f"{used:,} (без лимита)"
        lines.append(f"• <b>ИИ-агент:</b> {ai_state}, токенов за 24ч: {limit_str}")

    rows = [
        [
            cb_button("🏷 Мои роли и чаты", "m:me:roles"),
            cb_button("🤖 ИИ-агент", "m:me:ai"),
        ],
        [
            cb_button("🔑 Вход в веб-панель", "m:me:login", style="primary"),
            cb_button("🔄 Обновить профиль", "m:me:sync"),
        ],
        [cb_button("← Главное меню", "m:home")],
    ]
    return Screen(
        text="\n".join(lines),
        keyboard=build_keyboard(rows),
        screen_name="me",
    )


@menu_router.action("me:roles")
async def render_my_roles_and_chats(ctx: MenuContext) -> Screen:
    """Подэкран «Мои роли и чаты»."""
    my_roles = list(
        (
            await ctx.db.scalars(
                sa.select(Role.name)
                .join(RoleAssignment, RoleAssignment.role_id == Role.id)
                .where(RoleAssignment.user_id == ctx.user_id)
                .order_by(Role.name)
            )
        ).all()
    )
    my_chats = list(
        (
            await ctx.db.scalars(
                sa.select(Chat)
                .join(ChatMembership, ChatMembership.chat_id == Chat.id)
                .where(
                    ChatMembership.user_id == ctx.user_id,
                    Chat.type != ChatType.PRIVATE,
                )
                .order_by(Chat.title, Chat.id)
                .limit(20)
            )
        ).all()
    )

    lines = ["<b>🏷 Мои роли и чаты</b>\n"]
    if my_roles:
        lines.append(
            "<b>Роли:</b> " + ", ".join(f"#{html.escape(r)}" for r in my_roles)
        )
    else:
        lines.append("<b>Роли:</b> нет назначенных ролей")

    lines.append("")
    if my_chats:
        lines.append(f"<b>Групповые чаты ({len(my_chats)}):</b>")
        for chat in my_chats:
            title = format_chat_title(chat) or chat.id
            lines.append(f"• {html.escape(title)}")
    else:
        lines.append("<b>Групповые чаты:</b> нет общих чатов с ботом")

    return Screen(
        text="\n".join(lines),
        keyboard=build_keyboard([[cb_button("← Мои настройки", "m:me")]]),
        screen_name="me_roles",
    )


@menu_router.action("me:ai")
async def render_my_ai(ctx: MenuContext) -> Screen:
    """Подэкран статуса и суточного лимита ИИ-агента."""
    ai_info = await _user_ai_usage(ctx)
    if ai_info is None:
        text = "<b>🤖 ИИ-агент</b>\n\nПлагин ИИ-агента не установлен."
    else:
        enabled, used, limit = ai_info
        status = "✅ Включён" if enabled else "❌ Выключен"
        if limit > 0:
            left = max(0, limit - used)
            budget_line = (
                f"Использовано за 24ч: <b>{used:,}</b> / {limit:,} (осталось {left:,})"
            )
        else:
            budget_line = (
                f"Использовано за 24ч: <b>{used:,}</b> (суточный лимит не ограничен)"
            )
        text = (
            "<b>🤖 Статус ИИ-агента</b>\n\n"
            f"• Состояние: {status}\n"
            f"• {budget_line}\n\n"
            "Спросить агента можно командой <code>/ai вопрос</code> или просто "
            "написав сообщение в этот личный чат (когда меню не ждёт ввода)."
        )

    return Screen(
        text=text,
        keyboard=build_keyboard([[cb_button("← Мои настройки", "m:me")]]),
        screen_name="me_ai",
    )


@menu_router.action("me:login")
async def render_login(ctx: MenuContext) -> Screen:
    """Сгенерировать одноразовую ссылку и токен для входа в веб-панель."""
    user_repo = ChatUserRepository(ctx.db)
    token_repo = LoginTokenRepository(ctx.db)

    user = await user_repo.get_or_create(ctx.user_id)
    if is_owner(ctx.user_id) and not user.is_superuser:
        await user_repo.grant_superuser(user)
        await emit(
            ctx.db,
            EventType.AUTH_SUPERUSER_GRANTED,
            actor=Actor(ActorType.USER, ctx.user_id, user.display_name),
            entity=(EntityType.CHAT_USER, ctx.user_id),
            summary="Владелец получил права администратора при входе",
        )

    login_token = await token_repo.create_token(ctx.user_id, expires_minutes=5)
    await emit(
        ctx.db,
        EventType.AUTH_LOGIN_REQUESTED,
        actor=Actor(ActorType.USER, ctx.user_id, user.display_name),
        source=EventSource.COMMAND,
        chat_id=ctx.chat_id,
        entity=(EntityType.CHAT_USER, ctx.user_id),
    )

    rows: list[list[dict[str, str]]] = []
    if settings.public_url:
        login_url = f"{settings.public_url}/login?token={login_token.token}"
        text = (
            "<b>🔑 Вход в веб-панель</b>\n\n"
            "Одноразовая ссылка действительна <b>5 минут</b>.\n"
            f"Токен: <code>{html.escape(login_token.token)}</code>"
        )
        rows.append([url_button("🌐 Открыть веб-панель", login_url, style="primary")])
    else:
        text = (
            "<b>🔑 Вход в веб-панель</b>\n\n"
            "Токен для входа (действителен <b>5 минут</b>):\n"
            f"<code>{html.escape(login_token.token)}</code>"
        )

    rows.append(
        [
            cb_button("← Мои настройки", "m:me"),
            cb_button("🏠 Главное меню", "m:home"),
        ]
    )
    return Screen(
        text=text,
        keyboard=build_keyboard(rows),
        screen_name="me_login",
    )


@menu_router.action("me:sync")
async def sync_profile(ctx: MenuContext) -> Screen:
    """Принудительно обновить профиль пользователя через ``chats/getInfo``."""
    user = await ChatUserRepository(ctx.db).get_or_none(ctx.user_id)
    if user is not None:
        user.info_updated_at = None
        await ctx.db.commit()
    await enrich_members(ctx.bot, [ctx.user_id])
    screen = await render_profile(ctx)
    screen.alert = "Профиль обновлён."
    return screen
