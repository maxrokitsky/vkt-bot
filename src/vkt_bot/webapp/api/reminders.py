"""Веб-API напоминаний.

Администраторы видят и управляют всеми напоминаниями. Обычные пользователи
видят напоминания, которые создали сами или в которых упомянуты напрямую,
могут создавать напоминания в своих чатах/личке и управлять созданными ими.
"""

from __future__ import annotations

import datetime
import uuid
from typing import Annotated

import sqlalchemy as sa
from fastapi import APIRouter, HTTPException, Query, Response, status
from sqlalchemy.ext.asyncio import AsyncSession

from vkt_bot.core.chats import resolve_chat_titles
from vkt_bot.core.events import Actor
from vkt_bot.core.models.event import EventSource
from vkt_bot.core.models import ChatMembership, ChatUser, Reminder, Role
from vkt_bot.core.models.reminder import ReminderStatus
from vkt_bot.core.queries.reminder import (
    ReminderChatQuery,
    ReminderCreatorQuery,
    ReminderDateRangeQuery,
    ReminderOrderQuery,
    ReminderSearchQuery,
    ReminderStatusQuery,
    ReminderVisibilityQuery,
)
from vkt_bot.core.reminders import (
    ReminderError,
    cancel_reminder as cancel_reminder_service,
    create_reminder as create_reminder_service,
    get_bot_timezone,
    pause_reminder as pause_reminder_service,
    resume_reminder as resume_reminder_service,
    retry_reminder as retry_reminder_service,
    update_reminder as update_reminder_service,
)
from vkt_bot.core.repositories.chat import ChatRepository
from vkt_bot.core.repositories.reminder import ReminderRepository
from vkt_bot.webapp.dependencies import (
    CurrentAdminUser,
    CurrentUser,
    SessionDep,
    is_admin,
)
from vkt_bot.webapp.schemas.reminder import (
    ReminderCounts,
    ReminderCreateRequest,
    ReminderListResponse,
    ReminderResponse,
    ReminderRoleRef,
    ReminderUpdateRequest,
    ReminderUserRef,
)

router = APIRouter(prefix="/api/reminders", tags=["reminders"])


def _can_view(user: ChatUser, reminder: Reminder) -> bool:
    if is_admin(user):
        return True
    if reminder.created_by == user.id:
        return True
    return user.id in (reminder.mention_user_ids or ())


def _can_manage(user: ChatUser, reminder: Reminder) -> bool:
    return is_admin(user) or reminder.created_by == user.id


async def _serialize_many(
    session: AsyncSession,
    rows: list[Reminder],
    current_user: ChatUser,
) -> list[ReminderResponse]:
    if not rows:
        return []

    user_ids: set[str] = set()
    role_uuids: set[uuid.UUID] = set()
    chat_ids: set[str] = set()
    for row in rows:
        user_ids.add(row.created_by)
        user_ids.update(row.mention_user_ids or ())
        for raw_rid in row.mention_role_ids or ():
            try:
                role_uuids.add(uuid.UUID(str(raw_rid)))
            except ValueError:
                continue
        chat_ids.add(row.parent_chat_id or row.chat_id)
        chat_ids.add(row.chat_id)

    users_map: dict[str, ChatUser] = {}
    if user_ids:
        u_rows = (
            await session.scalars(sa.select(ChatUser).where(ChatUser.id.in_(user_ids)))
        ).all()
        users_map = {u.id: u for u in u_rows}

    roles_map: dict[str, Role] = {}
    if role_uuids:
        r_rows = (
            await session.scalars(sa.select(Role).where(Role.id.in_(role_uuids)))
        ).all()
        roles_map = {str(r.id): r for r in r_rows}

    chats = (
        await session.scalars(
            sa.select(ChatRepository(session).model).where(
                ChatRepository(session).model.id.in_(chat_ids)
            )
        )
    ).all()
    titles = await resolve_chat_titles(session, list(chats))

    def _user_ref(uid: str) -> ReminderUserRef:
        user = users_map.get(uid)
        return ReminderUserRef(
            id=uid,
            display_name=user.display_name if user else uid,
            photo_url=user.photo_url if user else None,
        )

    items: list[ReminderResponse] = []
    for row in rows:
        chat_key = row.parent_chat_id or row.chat_id
        chat_title = titles.get(chat_key) or titles.get(row.chat_id) or chat_key
        if row.parent_chat_id:
            chat_title = f"{chat_title} (обсуждение)"

        m_user_ids = list(row.mention_user_ids or ())
        m_role_ids = [str(rid) for rid in (row.mention_role_ids or ())]

        items.append(
            ReminderResponse(
                id=row.id,
                chat_id=row.chat_id,
                chat_title=chat_title,
                parent_chat_id=row.parent_chat_id,
                source_msg_id=row.source_msg_id,
                created_by=row.created_by,
                creator=_user_ref(row.created_by),
                mention_user_ids=m_user_ids,
                mentions=[_user_ref(uid) for uid in m_user_ids],
                mention_role_ids=m_role_ids,
                mention_roles=[
                    ReminderRoleRef(id=rid, name=roles_map[rid].name)
                    for rid in m_role_ids
                    if rid in roles_map
                ],
                text=row.text,
                context_summary=row.context_summary,
                remind_at=row.remind_at,
                recurrence_cron=row.recurrence_cron,
                recurrence_label=row.recurrence_label,
                recurrence_end_at=row.recurrence_end_at,
                delivery_mode=row.delivery_mode,
                status=row.status,
                run_count=row.run_count,
                attempts=row.attempts,
                max_attempts=row.max_attempts,
                last_sent_at=row.last_sent_at,
                last_sent_msg_id=row.last_sent_msg_id,
                last_sent_text=row.last_sent_text,
                last_agent_session_id=row.last_agent_session_id,
                error=row.error,
                created_at=row.created_at,
                updated_at=row.updated_at,
                cancelled_at=row.cancelled_at,
                cancelled_by=row.cancelled_by,
                can_manage=_can_manage(current_user, row),
            )
        )
    return items


async def _get_or_404(session: AsyncSession, reminder_id: int) -> Reminder:
    row = await ReminderRepository(session).get_or_none(reminder_id)
    if row is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Reminder not found",
        )
    return row


@router.get("", response_model=ReminderListResponse)
async def list_reminders(
    session: SessionDep,
    current_user: CurrentUser,
    status_filter: Annotated[ReminderStatus | None, Query(alias="status")] = None,
    chat_id: str | None = None,
    created_by: str | None = None,
    search: str | None = None,
    from_dt: datetime.datetime | None = None,
    to_dt: datetime.datetime | None = None,
    skip: Annotated[int, Query(ge=0)] = 0,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
) -> ReminderListResponse:
    """Список напоминаний (админам — все, пользователям — свои и с их упоминанием)."""
    admin = is_admin(current_user)
    scoped_user_id = None if admin else current_user.id

    repo = ReminderRepository(session)
    queries = [
        ReminderVisibilityQuery(user_id=scoped_user_id),
        ReminderStatusQuery(status=status_filter),
        ReminderChatQuery(chat_id=chat_id),
        ReminderCreatorQuery(created_by=created_by if admin else None),
        ReminderSearchQuery(search=search),
        ReminderDateRangeQuery(from_dt=from_dt, to_dt=to_dt),
    ]
    total = await repo.count_matching(*queries)
    rows = await repo.list_matching(
        *queries, ReminderOrderQuery(), limit=limit, offset=skip
    )
    counts_raw = await repo.status_counts(user_id=scoped_user_id)
    tz = await get_bot_timezone(session)

    items = await _serialize_many(session, rows, current_user)
    return ReminderListResponse(
        items=items,
        total=total,
        counts=ReminderCounts(**counts_raw),
        timezone=tz.key,
    )


@router.get("/{reminder_id}", response_model=ReminderResponse)
async def get_reminder(
    reminder_id: int,
    session: SessionDep,
    current_user: CurrentUser,
) -> ReminderResponse:
    """Подробная информация о напоминании."""
    row = await _get_or_404(session, reminder_id)
    if not _can_view(current_user, row):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Not enough permissions to view this reminder",
        )
    return (await _serialize_many(session, [row], current_user))[0]


@router.post("", response_model=ReminderResponse, status_code=status.HTTP_201_CREATED)
async def create_reminder(
    data: ReminderCreateRequest,
    session: SessionDep,
    current_user: CurrentUser,
) -> ReminderResponse:
    """Создать напоминание из веб-панели."""
    target_chat_id = data.chat_id.strip()
    if not is_admin(current_user) and target_chat_id != current_user.id:
        is_member = await session.scalar(
            sa.select(ChatMembership.id)
            .where(
                ChatMembership.chat_id == target_chat_id,
                ChatMembership.user_id == current_user.id,
            )
            .limit(1)
        )
        if not is_member:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="You can create reminders only in your own chats or DM",
            )

    if data.mention_role_ids:
        parsed_role_uuids: list[uuid.UUID] = []
        for raw_rid in data.mention_role_ids:
            try:
                parsed_role_uuids.append(uuid.UUID(str(raw_rid)))
            except ValueError as exc:
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail=f"Invalid role ID: {raw_rid}",
                ) from exc
        existing_roles = {
            str(rid)
            for rid in (
                await session.scalars(
                    sa.select(Role.id).where(Role.id.in_(parsed_role_uuids))
                )
            ).all()
        }
        missing = [
            str(uid) for uid in parsed_role_uuids if str(uid) not in existing_roles
        ]
        if missing:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"Unknown role IDs: {missing}",
            )

    try:
        row = await create_reminder_service(
            session,
            chat_id=target_chat_id,
            created_by=current_user.id,
            text=data.text,
            remind_at=data.remind_at,
            mention_user_ids=data.mention_user_ids,
            mention_role_ids=data.mention_role_ids,
            context_summary=data.context_summary,
            recurrence_cron=data.recurrence_cron,
            recurrence_label=data.recurrence_label,
            recurrence_end_at=data.recurrence_end_at,
            delivery_mode=data.delivery_mode,
            actor=Actor.from_user(current_user),
            source=EventSource.PANEL,
            check_quotas=not is_admin(current_user),
        )
    except ReminderError as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=str(exc),
        ) from exc

    await session.commit()
    return (await _serialize_many(session, [row], current_user))[0]


@router.patch("/{reminder_id}", response_model=ReminderResponse)
async def update_reminder(
    reminder_id: int,
    data: ReminderUpdateRequest,
    session: SessionDep,
    current_user: CurrentUser,
) -> ReminderResponse:
    """Изменить напоминание."""
    row = await _get_or_404(session, reminder_id)
    if not _can_manage(current_user, row):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Not enough permissions to edit this reminder",
        )

    fields_set = data.model_fields_set
    try:
        row = await update_reminder_service(
            session,
            row,
            text=data.text,
            clear_text=("text" in fields_set and data.text is None),
            remind_at=data.remind_at,
            mention_user_ids=data.mention_user_ids,
            mention_role_ids=data.mention_role_ids,
            recurrence_cron=data.recurrence_cron,
            clear_recurrence=data.clear_recurrence,
            recurrence_label=data.recurrence_label,
            clear_recurrence_label=(
                "recurrence_label" in fields_set and data.recurrence_label is None
            ),
            recurrence_end_at=data.recurrence_end_at,
            clear_recurrence_end_at=data.clear_recurrence_end_at,
            delivery_mode=data.delivery_mode,
            actor=Actor.from_user(current_user),
            source=EventSource.PANEL,
        )
    except ReminderError as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=str(exc),
        ) from exc

    await session.commit()
    return (await _serialize_many(session, [row], current_user))[0]


@router.post("/{reminder_id}/cancel", response_model=ReminderResponse)
async def cancel_reminder(
    reminder_id: int,
    session: SessionDep,
    current_user: CurrentUser,
) -> ReminderResponse:
    """Отменить напоминание."""
    row = await _get_or_404(session, reminder_id)
    if not _can_manage(current_user, row):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Not enough permissions to cancel this reminder",
        )
    try:
        row = await cancel_reminder_service(
            session,
            row,
            cancelled_by=current_user.id,
            actor=Actor.from_user(current_user),
            source=EventSource.PANEL,
        )
    except ReminderError as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=str(exc),
        ) from exc

    await session.commit()
    return (await _serialize_many(session, [row], current_user))[0]


@router.post("/{reminder_id}/pause", response_model=ReminderResponse)
async def pause_reminder(
    reminder_id: int,
    session: SessionDep,
    current_user: CurrentUser,
) -> ReminderResponse:
    """Поставить напоминание на паузу."""
    row = await _get_or_404(session, reminder_id)
    if not _can_manage(current_user, row):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Not enough permissions to pause this reminder",
        )
    try:
        row = await pause_reminder_service(
            session,
            row,
            actor=Actor.from_user(current_user),
            source=EventSource.PANEL,
        )
    except ReminderError as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=str(exc),
        ) from exc

    await session.commit()
    return (await _serialize_many(session, [row], current_user))[0]


@router.post("/{reminder_id}/resume", response_model=ReminderResponse)
async def resume_reminder(
    reminder_id: int,
    session: SessionDep,
    current_user: CurrentUser,
) -> ReminderResponse:
    """Возобновить напоминание с паузы."""
    row = await _get_or_404(session, reminder_id)
    if not _can_manage(current_user, row):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Not enough permissions to resume this reminder",
        )
    try:
        row = await resume_reminder_service(
            session,
            row,
            actor=Actor.from_user(current_user),
            source=EventSource.PANEL,
        )
    except ReminderError as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=str(exc),
        ) from exc

    await session.commit()
    return (await _serialize_many(session, [row], current_user))[0]


@router.post("/{reminder_id}/retry", response_model=ReminderResponse)
async def retry_reminder(
    reminder_id: int,
    session: SessionDep,
    current_user: CurrentUser,
) -> ReminderResponse:
    """Повторно отправить упавшее напоминание."""
    row = await _get_or_404(session, reminder_id)
    if not _can_manage(current_user, row):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Not enough permissions to retry this reminder",
        )
    try:
        row = await retry_reminder_service(session, row)
    except ReminderError as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=str(exc),
        ) from exc

    await session.commit()
    return (await _serialize_many(session, [row], current_user))[0]


@router.delete(
    "/{reminder_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    response_class=Response,
)
async def delete_reminder(
    reminder_id: int,
    session: SessionDep,
    current_user: CurrentAdminUser,  # noqa: ARG001
) -> Response:
    """Удалить запись о напоминании (только администратор)."""
    row = await _get_or_404(session, reminder_id)
    await session.delete(row)
    await session.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)
