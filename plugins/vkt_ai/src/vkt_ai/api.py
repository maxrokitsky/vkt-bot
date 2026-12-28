"""API агента для панели: сессии, расход, настройки, память и проактивность.

Доступ к сессиям устроен как в ленте событий: админ видит всё, обычный
участник — только свои сессии. Настройки, память и переключатели
проактивности доступны только администраторам.
"""

from __future__ import annotations

import datetime
import math
import uuid
from typing import Any

import sqlalchemy as sa
from fastapi import APIRouter, HTTPException, Query, Response, status

from vkteams_client.enums import ChatType
from vkt_bot.core.chats import not_a_thread_condition, resolve_chat_titles
from vkt_bot.core.events import Actor, emit
from vkt_bot.core.models import Chat, ChatUser
from vkt_bot.db.query import Query as DbQuery
from vkt_bot.webapp.dependencies import (
    CurrentAdminUser,
    CurrentUser,
    SessionDep,
    is_admin,
)

from . import events as ai_events
from .agent import fetch_available_models, test_model_connection
from .config import (
    RuntimeAiConfig,
    list_proactive_chat_ids,
    load_ai_config,
    save_ai_config,
    set_chat_proactive,
)
from .models import AgentMessage, AgentSession, SessionStatus
from .prompts import strip_context
from .queries import (
    FilterByChat,
    FilterByDateRange,
    FilterByStatus,
    FilterByUser,
    OrderByCreated,
)
from .repositories import (
    AgentMemoryRepository,
    AgentMessageRepository,
    AgentSessionRepository,
)
from .schemas import (
    AgentMemoriesResponse,
    AgentMessageResponse,
    AgentSessionDetailResponse,
    AgentSessionResponse,
    AgentSettingsResponse,
    AgentStatusResponse,
    AgentUsageActor,
    AgentUsagePoint,
    AgentUsageResponse,
    AgentUsageTotals,
    AiModelOption,
    AiModelsResponse,
    AiToolResponse,
    ChatMemoryResponse,
    GlobalMemoryResponse,
    PaginatedAgentSessionsResponse,
    ProactiveChatResponse,
    TestAiConnectionRequest,
    TestAiConnectionResponse,
    UpdateAgentSettingsRequest,
    UpdateAiToolRequest,
    UpdateChatMemoryRequest,
    UpdateMemoryRequest,
    UpdateProactiveChatRequest,
)
from .session import day_start
from .tools import registry

router = APIRouter(prefix="/api/ai", tags=["ai"])

#: Подписи инструментов для веб-панели (по одной строке на каждый инструмент).
_TOOL_META: dict[str, tuple[str, str]] = {
    "chat_messages": (
        "Переписка чата",
        "Поиск и чтение истории сообщений в чатах участника",
    ),
    "recent_events": (
        "Журнал событий",
        "Просмотр последних событий и аудита чата",
    ),
    "user_roles": (
        "Роли пользователя",
        "Просмотр ролей, назначенных конкретному участнику",
    ),
    "role_members": (
        "Участники роли",
        "Список всех участников, носящих указанную роль",
    ),
    "find_chats": (
        "Поиск чатов",
        "Поиск чатов бота по названию или идентификатору",
    ),
    "chat_members": (
        "Состав чата",
        "Просмотр списка участников конкретного чата",
    ),
    "chat_info": (
        "Профиль чата",
        "Название, описание, правила и настройки чата",
    ),
    "user_info": (
        "Профиль пользователя",
        "Имя, ник, описание «о себе» и роли участника",
    ),
    "assign_role": (
        "Назначить роль",
        "Выдать роль пользователю (админ или менеджер роли)",
    ),
    "revoke_role": (
        "Снять роль",
        "Отозвать роль у пользователя (админ или менеджер роли)",
    ),
    "create_role": (
        "Создать роль",
        "Создать новую глобальную роль (только админ)",
    ),
    "remember_fact": (
        "Запомнить факт",
        "Явно добавить факт в динамическую память текущего чата",
    ),
    "create_reminder": (
        "Создать напоминание",
        "Запланировать разовое или повторяющееся напоминание в чат или личку (с упоминанием пользователей и ролей)",
    ),
    "list_reminders": (
        "Список напоминаний",
        "Показать активные напоминания пользователя или текущего чата",
    ),
    "cancel_reminder": (
        "Отменить напоминание",
        "Отменить запланированное напоминание по его ID",
    ),
    "send_chat_message": (
        "Отправить сообщение",
        "Отправить сообщение в указанный чат или личку от имени бота (только админ)",
    ),
}

#: Сколько строк в топах расхода. Больше — это уже не сводка.
TOP_SIZE = 10

#: Длина превью вопроса в списке.
QUESTION_PREVIEW = 200


def _as_utc(dt: datetime.datetime | None) -> datetime.datetime | None:
    """Пометить naive UTC-время таймзоной UTC, чтобы фронт не трактовал его как локальное."""
    if dt is None:
        return None
    return dt.replace(tzinfo=datetime.UTC) if dt.tzinfo is None else dt


def _memory_updated_at(row: Any | None) -> datetime.datetime | None:
    """Время последнего реального обновления памяти (игнорируя пустые строки-счётчики)."""
    if row is None or (row.updated_by is None and not (row.content or "").strip()):
        return None
    return _as_utc(row.updated_at)


def _settings_response(cfg: RuntimeAiConfig) -> AgentSettingsResponse:
    return AgentSettingsResponse(
        enabled=cfg.enabled,
        base_url=cfg.base_url,
        api_key_set=bool(cfg.api_key),
        http_proxy=cfg.http_proxy,
        model=cfg.model,
        triage_model=cfg.triage_model,
        memory_model=cfg.memory_model,
        custom_system_prompt=cfg.custom_system_prompt,
        proactive_instructions=cfg.proactive_instructions,
        max_output_tokens=cfg.max_output_tokens,
        temperature=cfg.temperature,
        max_steps=cfg.max_steps,
        timeout_seconds=cfg.timeout_seconds,
        max_concurrent=cfg.max_concurrent,
        reply_on_mention=cfg.reply_on_mention,
        reply_on_reply=cfg.reply_on_reply,
        reply_in_private=cfg.reply_in_private,
        context_messages=cfg.context_messages,
        context_chars=cfg.context_chars,
        thread_context_messages=cfg.thread_context_messages,
        thread_context_chars=cfg.thread_context_chars,
        proactive_debounce_seconds=cfg.proactive_debounce_seconds,
        proactive_cooldown_seconds=cfg.proactive_cooldown_seconds,
        proactive_confidence_threshold=cfg.proactive_confidence_threshold,
        memory_enabled=cfg.memory_enabled,
        global_memory_auto_update=cfg.global_memory_auto_update,
        memory_update_interval=cfg.memory_update_interval,
        memory_max_chars=cfg.memory_max_chars,
        retention_days=cfg.retention_days,
    )


@router.get("/status", response_model=AgentStatusResponse)
async def get_status(session: SessionDep, _: CurrentUser) -> AgentStatusResponse:
    """Включён ли агент и с какими основными параметрами."""
    cfg = await load_ai_config(session)
    return AgentStatusResponse(
        configured=cfg.configured,
        enabled=cfg.active,
        model=cfg.model,
        triage_model=cfg.effective_triage_model,
        max_steps=cfg.max_steps,
        context_messages=cfg.context_messages,
        retention_days=cfg.retention_days,
    )


@router.get("/settings", response_model=AgentSettingsResponse)
async def get_settings_endpoint(
    session: SessionDep, _: CurrentAdminUser
) -> AgentSettingsResponse:
    """Полные настройки ИИ-агента (только админ)."""
    cfg = await load_ai_config(session)
    return _settings_response(cfg)


@router.put("/settings", response_model=AgentSettingsResponse)
async def update_settings_endpoint(
    body: UpdateAgentSettingsRequest,
    session: SessionDep,
    current_user: CurrentAdminUser,
) -> AgentSettingsResponse:
    """Обновить настройки ИИ-агента без перезапуска бота (только админ)."""
    updates = body.model_dump(exclude_unset=True)
    cfg = await save_ai_config(session, updates)
    # API-ключ в журнал аудита не попадает.
    logged_keys = [key for key in updates if key != "api_key"]
    if "api_key" in updates:
        logged_keys.append("api_key(обновлён)")
    await emit(
        session,
        ai_events.SETTINGS_UPDATED,
        actor=Actor.from_user(current_user),
        payload={"fields": ", ".join(logged_keys)},
    )
    await session.commit()
    return _settings_response(cfg)


@router.post("/settings/test", response_model=TestAiConnectionResponse)
async def test_connection_endpoint(
    body: TestAiConnectionRequest,
    session: SessionDep,
    _: CurrentAdminUser,
) -> TestAiConnectionResponse:
    """Проверить подключение к LLM-шлюзу и модели (только админ)."""
    cfg = await load_ai_config(session)
    base_url = (body.base_url or cfg.base_url).strip()
    model = (body.model or cfg.model).strip()
    http_proxy = (
        body.http_proxy.strip() if body.http_proxy is not None else cfg.http_proxy
    )
    proxy_changed = body.http_proxy is not None and http_proxy != cfg.http_proxy
    # Не отправляем сохранённый API-ключ на другой несохранённый адрес шлюза или прокси.
    if not body.api_key and (
        base_url.rstrip("/") != cfg.base_url.rstrip("/") or proxy_changed
    ):
        return TestAiConnectionResponse(
            ok=False,
            model=model,
            latency_ms=0,
            reply=None,
            error="При смене URL шлюза или прокси укажите API-ключ или сначала сохраните настройки.",
        )
    api_key = body.api_key.strip() if body.api_key else cfg.api_key
    ok, latency_ms, reply, error = await test_model_connection(
        base_url=base_url,
        api_key=api_key,
        model=model,
        http_proxy=http_proxy,
    )
    return TestAiConnectionResponse(
        ok=ok,
        model=model,
        latency_ms=latency_ms,
        reply=reply,
        error=error,
    )


@router.get("/models", response_model=AiModelsResponse)
async def list_models_endpoint(
    session: SessionDep,
    _: CurrentAdminUser,
    refresh: bool = False,
) -> AiModelsResponse:
    """Список доступных моделей с настроенного шлюза (только админ)."""
    cfg = await load_ai_config(session)
    items, error = await fetch_available_models(
        base_url=cfg.base_url,
        api_key=cfg.api_key,
        http_proxy=cfg.http_proxy,
        force_refresh=refresh,
    )
    return AiModelsResponse(
        items=[AiModelOption(**item) for item in items],
        error=error,
    )


@router.get("/tools", response_model=list[AiToolResponse])
async def list_tools_endpoint(
    session: SessionDep, _: CurrentAdminUser
) -> list[AiToolResponse]:
    """Список всех зарегистрированных инструментов агента (только админ)."""
    cfg = await load_ai_config(session)
    disabled = set(cfg.disabled_tools)
    result: list[AiToolResponse] = []
    for spec in registry.specs():
        title, description = _TOOL_META.get(spec.name, (spec.name, ""))
        result.append(
            AiToolResponse(
                name=spec.name,
                title=title,
                description=description,
                enabled=spec.name not in disabled,
                admin_only=spec.admin_only,
                mutates=spec.mutates,
            )
        )
    return result


@router.put("/tools/{tool_name}", response_model=AiToolResponse)
async def update_tool_endpoint(
    tool_name: str,
    body: UpdateAiToolRequest,
    session: SessionDep,
    _: CurrentAdminUser,
) -> AiToolResponse:
    """Включить или выключить конкретный инструмент агента (только админ)."""
    spec = registry.get(tool_name)
    if spec is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Tool not found"
        )

    cfg = await load_ai_config(session)
    disabled = set(cfg.disabled_tools)
    if body.enabled:
        disabled.discard(tool_name)
    else:
        disabled.add(tool_name)

    await save_ai_config(session, {"disabled_tools": sorted(disabled)})
    await session.commit()

    title, description = _TOOL_META.get(spec.name, (spec.name, ""))
    return AiToolResponse(
        name=spec.name,
        title=title,
        description=description,
        enabled=body.enabled,
        admin_only=spec.admin_only,
        mutates=spec.mutates,
    )


@router.get("/memories", response_model=AgentMemoriesResponse)
async def list_memories(
    session: SessionDep, _: CurrentAdminUser
) -> AgentMemoriesResponse:
    """Глобальная память и список памяти по чатам (только админ)."""
    repo = AgentMemoryRepository(session)
    global_row = await repo.get_global()
    chat_rows = await repo.list_chat_memories()

    chat_ids = [row.chat_id for row in chat_rows if row.chat_id]
    chats = (
        (
            await session.scalars(
                sa.select(Chat).where(Chat.id.in_(chat_ids), not_a_thread_condition())
            )
        ).all()
        if chat_ids
        else []
    )
    visible_chat_ids = {chat.id for chat in chats}
    chat_titles = await resolve_chat_titles(session, list(chats))

    return AgentMemoriesResponse(
        global_memory=GlobalMemoryResponse(
            content=global_row.content if global_row else "",
            updated_at=_memory_updated_at(global_row),
            updated_by=global_row.updated_by if global_row else None,
        ),
        chats=[
            ChatMemoryResponse(
                chat_id=row.chat_id or "",
                chat_title=chat_titles.get(row.chat_id or ""),
                content=row.content,
                static_context=row.static_context,
                pending_messages=row.pending_messages,
                updated_at=_memory_updated_at(row),
                updated_by=row.updated_by,
            )
            for row in chat_rows
            if row.chat_id and row.chat_id in visible_chat_ids
        ],
    )


@router.put("/memories/global", response_model=GlobalMemoryResponse)
async def update_global_memory(
    body: UpdateMemoryRequest,
    session: SessionDep,
    current_user: CurrentAdminUser,
) -> GlobalMemoryResponse:
    """Обновить глобальную память агента (только админ)."""
    repo = AgentMemoryRepository(session)
    row = await repo.upsert_global(body.content.strip(), updated_by=current_user.id)
    await session.commit()
    await session.refresh(row)
    return GlobalMemoryResponse(
        content=row.content,
        updated_at=_memory_updated_at(row),
        updated_by=row.updated_by,
    )


@router.put("/memories/chats/{chat_id}", response_model=ChatMemoryResponse)
async def update_chat_memory(
    chat_id: str,
    body: UpdateChatMemoryRequest,
    session: SessionDep,
    current_user: CurrentAdminUser,
) -> ChatMemoryResponse:
    """Обновить динамическую память и/или статический контекст чата (только админ)."""
    repo = AgentMemoryRepository(session)
    row = await repo.upsert_chat(
        chat_id,
        body.content.strip() if body.content is not None else None,
        static_context=(
            body.static_context.strip() if body.static_context is not None else None
        ),
        updated_by=current_user.id,
    )
    await session.commit()
    await session.refresh(row)

    chat = await session.scalar(sa.select(Chat).where(Chat.id == chat_id))
    titles = await resolve_chat_titles(session, [chat] if chat else [])
    return ChatMemoryResponse(
        chat_id=chat_id,
        chat_title=titles.get(chat_id),
        content=row.content,
        static_context=row.static_context,
        pending_messages=row.pending_messages,
        updated_at=_memory_updated_at(row),
        updated_by=row.updated_by,
    )


@router.delete(
    "/memories/chats/{chat_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    response_class=Response,
)
async def delete_chat_memory(
    chat_id: str,
    session: SessionDep,
    _: CurrentAdminUser,
) -> Response:
    """Очистить память конкретного чата (только админ)."""
    await AgentMemoryRepository(session).clear_chat(chat_id)
    await session.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.get("/proactive", response_model=list[ProactiveChatResponse])
async def list_proactive_chats(
    session: SessionDep, _: CurrentAdminUser
) -> list[ProactiveChatResponse]:
    """Список чатов (личные и группы, без обсуждений) с флагом проактивности и памятью."""
    chats = list(
        (
            await session.scalars(
                sa.select(Chat)
                .where(not_a_thread_condition())
                .order_by(Chat.title, Chat.id)
            )
        ).all()
    )
    titles = await resolve_chat_titles(session, chats)
    enabled_ids = await list_proactive_chat_ids(session)
    memories = {
        row.chat_id: row
        for row in await AgentMemoryRepository(session).list_chat_memories()
        if row.chat_id
    }

    return [
        ProactiveChatResponse(
            chat_id=chat.id,
            chat_title=titles.get(chat.id),
            chat_type=chat.type,
            proactive_enabled=chat.id in enabled_ids,
            memory_content=memories[chat.id].content if chat.id in memories else "",
            static_context=(
                memories[chat.id].static_context if chat.id in memories else ""
            ),
            memory_updated_at=_memory_updated_at(memories.get(chat.id)),
            pending_messages=(
                memories[chat.id].pending_messages if chat.id in memories else 0
            ),
        )
        for chat in chats
    ]


@router.put("/proactive/chats/{chat_id}", response_model=ProactiveChatResponse)
async def update_proactive_chat(
    chat_id: str,
    body: UpdateProactiveChatRequest,
    session: SessionDep,
    _: CurrentAdminUser,
) -> ProactiveChatResponse:
    """Включить или выключить проактивный режим для чата (только админ)."""
    await set_chat_proactive(session, chat_id, enabled=body.enabled)
    await session.commit()

    chat = await session.scalar(sa.select(Chat).where(Chat.id == chat_id))
    titles = await resolve_chat_titles(session, [chat] if chat else [])
    mem = await AgentMemoryRepository(session).get_chat(chat_id)
    return ProactiveChatResponse(
        chat_id=chat_id,
        chat_title=titles.get(chat_id),
        chat_type=chat.type if chat else ChatType.GROUP,
        proactive_enabled=body.enabled,
        memory_content=mem.content if mem else "",
        static_context=mem.static_context if mem else "",
        memory_updated_at=_memory_updated_at(mem),
        pending_messages=mem.pending_messages if mem else 0,
    )


async def first_questions(
    session: SessionDep, ids: list[uuid.UUID]
) -> dict[uuid.UUID, str]:
    """Первый вопрос каждой сессии — одним запросом, без N+1."""
    if not ids:
        return {}
    firsts = (
        sa.select(sa.func.min(AgentMessage.id))
        .where(AgentMessage.session_id.in_(ids), AgentMessage.role == "user")
        .group_by(AgentMessage.session_id)
    )
    rows = await session.execute(
        sa.select(AgentMessage.session_id, AgentMessage.content).where(
            AgentMessage.id.in_(firsts)
        )
    )
    return {
        session_id: strip_context(content or "")[:QUESTION_PREVIEW]
        for session_id, content in rows.all()
    }


async def names(session: SessionDep, rows: list[AgentSession]) -> tuple[dict, dict]:
    """Имена участников и названия чатов для страницы списка."""
    user_ids = {row.user_id for row in rows}
    chat_ids = {row.chat_id for row in rows}

    users = (
        await session.scalars(sa.select(ChatUser).where(ChatUser.id.in_(user_ids)))
    ).all()
    chats = (await session.scalars(sa.select(Chat).where(Chat.id.in_(chat_ids)))).all()
    chat_titles = await resolve_chat_titles(session, chats)
    return (
        {user.id: user.display_name for user in users},
        chat_titles,
    )


def public_session(
    row: AgentSession,
    *,
    user_names: dict[str, str],
    chat_titles: dict[str, str | None],
    question: str | None,
) -> AgentSessionResponse:
    """Сессия для выдачи наружу."""
    return AgentSessionResponse(
        id=row.id,
        chat_id=row.chat_id,
        chat_title=chat_titles.get(row.chat_id),
        user_id=row.user_id,
        user_name=user_names.get(row.user_id, row.user_id),
        thread_id=row.thread_id,
        status=row.status,
        created_at=row.created_at,
        updated_at=row.updated_at,
        tokens_in=row.tokens_in,
        tokens_out=row.tokens_out,
        question=question,
    )


@router.get("/sessions", response_model=PaginatedAgentSessionsResponse)
async def list_sessions(
    session: SessionDep,
    current_user: CurrentUser,
    page: int = Query(1, ge=1),
    size: int = Query(20, ge=1, le=100),
    user_id: str | None = None,
    chat_id: str | None = None,
    session_status: SessionStatus | None = None,
    start_date: datetime.datetime | None = None,
    end_date: datetime.datetime | None = None,
) -> PaginatedAgentSessionsResponse:
    """Диалоги с агентом."""
    queries: list[DbQuery] = [OrderByCreated(descending=True)]
    if chat_id:
        queries.append(FilterByChat(chat_id=chat_id))
    if session_status:
        queries.append(FilterByStatus(status=session_status))
    if start_date or end_date:
        queries.append(FilterByDateRange(start_date=start_date, end_date=end_date))

    if is_admin(current_user):
        if user_id:
            queries.append(FilterByUser(user_id=user_id))
    else:
        queries.append(FilterByUser(user_id=current_user.id))

    result = (
        await AgentSessionRepository(session)
        .query(*queries)
        .paginate(page=page, size=size)
    )
    user_names, chat_titles = await names(session, result.results)
    questions = await first_questions(session, [row.id for row in result.results])

    return PaginatedAgentSessionsResponse(
        items=[
            public_session(
                row,
                user_names=user_names,
                chat_titles=chat_titles,
                question=questions.get(row.id),
            )
            for row in result.results
        ],
        total=result.total,
        page=result.page,
        size=size,
        pages=math.ceil(result.total / size) if result.total > 0 else 0,
    )


@router.get("/sessions/{session_id}", response_model=AgentSessionDetailResponse)
async def get_session(
    session_id: uuid.UUID,
    session: SessionDep,
    current_user: CurrentUser,
) -> AgentSessionDetailResponse:
    """Ход одного диалога."""
    row = await AgentSessionRepository(session).get_or_none(session_id)
    if row is None or not (is_admin(current_user) or row.user_id == current_user.id):
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Session not found"
        )

    user_names, chat_titles = await names(session, [row])
    messages = await AgentMessageRepository(session).history(session_id)

    return AgentSessionDetailResponse(
        session=public_session(
            row,
            user_names=user_names,
            chat_titles=chat_titles,
            question=(
                strip_context(messages[0].content or "")[:QUESTION_PREVIEW]
                if messages
                else None
            ),
        ),
        messages=[
            AgentMessageResponse(
                id=message.id,
                role=message.role,
                content=strip_context(message.content) if message.content else None,
                tool_name=message.tool_name,
                created_at=message.created_at,
            )
            for message in messages
        ],
    )


def as_date(value: object) -> datetime.date:
    """Привести ``date(timestamp)`` к дате."""
    if isinstance(value, datetime.datetime):
        return value.date()
    if isinstance(value, datetime.date):
        return value
    return datetime.date.fromisoformat(str(value))


@router.get("/usage", response_model=AgentUsageResponse)
async def get_usage(
    session: SessionDep,
    current_user: CurrentUser,
    days: int = Query(14, ge=1, le=90),
) -> AgentUsageResponse:
    """Расход токенов за период."""
    admin = is_admin(current_user)
    first_day = datetime.date.today() - datetime.timedelta(days=days - 1)
    since = datetime.datetime.combine(first_day, datetime.time.min)

    scope = [AgentSession.created_at >= since]
    if not admin:
        scope.append(AgentSession.user_id == current_user.id)

    tokens = AgentSession.tokens_in + AgentSession.tokens_out

    totals_row = (
        await session.execute(
            sa.select(
                sa.func.count(AgentSession.id),
                sa.func.coalesce(sa.func.sum(AgentSession.tokens_in), 0),
                sa.func.coalesce(sa.func.sum(AgentSession.tokens_out), 0),
                sa.func.count(sa.distinct(AgentSession.user_id)),
            ).where(*scope)
        )
    ).one()
    failed = await session.scalar(
        sa.select(sa.func.count()).where(
            *scope, AgentSession.status == SessionStatus.FAILED
        )
    )

    day = sa.func.date(AgentSession.created_at)
    per_day = (
        await session.execute(
            sa.select(day, sa.func.count(), sa.func.coalesce(sa.func.sum(tokens), 0))
            .where(*scope)
            .group_by(day)
        )
    ).all()
    counted = {as_date(row[0]): (row[1], row[2]) for row in per_day}

    return AgentUsageResponse(
        days=days,
        totals=AgentUsageTotals(
            sessions=totals_row[0],
            tokens_in=int(totals_row[1]),
            tokens_out=int(totals_row[2]),
            users=totals_row[3],
            failed=failed or 0,
        ),
        by_day=[
            AgentUsagePoint(
                date=first_day + datetime.timedelta(days=offset),
                sessions=counted.get(
                    first_day + datetime.timedelta(days=offset), (0, 0)
                )[0],
                tokens=int(
                    counted.get(first_day + datetime.timedelta(days=offset), (0, 0))[1]
                ),
            )
            for offset in range(days)
        ],
        top_users=await top_actors(session, scope, by_user=True) if admin else [],
        top_chats=await top_actors(session, scope, by_user=False),
        spent_today=await AgentSessionRepository(session).tokens_since(
            current_user.id, day_start()
        ),
    )


async def top_actors(
    session: SessionDep, scope: list, *, by_user: bool
) -> list[AgentUsageActor]:
    """Кто (или какой чат) израсходовал больше всех."""
    key = AgentSession.user_id if by_user else AgentSession.chat_id
    tokens = AgentSession.tokens_in + AgentSession.tokens_out

    rows = (
        await session.execute(
            sa.select(key, sa.func.count(), sa.func.coalesce(sa.func.sum(tokens), 0))
            .where(*scope)
            .group_by(key)
            .order_by(sa.func.coalesce(sa.func.sum(tokens), 0).desc())
            .limit(TOP_SIZE)
        )
    ).all()
    if not rows:
        return []

    ids = [row[0] for row in rows]
    if by_user:
        found = (
            await session.scalars(sa.select(ChatUser).where(ChatUser.id.in_(ids)))
        ).all()
        titles = {user.id: user.display_name for user in found}
    else:
        found = (await session.scalars(sa.select(Chat).where(Chat.id.in_(ids)))).all()
        titles = {chat.id: chat.title or chat.id for chat in found}

    return [
        AgentUsageActor(
            id=row[0],
            name=titles.get(row[0], row[0]),
            sessions=row[1],
            tokens=int(row[2]),
        )
        for row in rows
    ]
