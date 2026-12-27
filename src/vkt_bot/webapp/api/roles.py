import math
from uuid import UUID

import sqlalchemy as sa
from fastapi import APIRouter, HTTPException, status
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from vkt_bot.core.events import Actor, EventType, emit
from vkt_bot.core.models.event import EntityType
from vkt_bot.core.models.role import Role, RoleAssignment, RoleManager
from vkt_bot.core.repositories.role import (
    CreateRoleAssignmentSchema,
    CreateRoleManagerSchema,
    CreateRoleSchema,
    RoleAssignmentRepository,
    RoleManagerRepository,
    RoleRepository,
)
from vkt_bot.core.repositories.user import ChatUserRepository
from vkt_bot.core.roles import (
    can_manage_role,
    is_bot_user,
    is_global_admin,
    is_system_role,
    is_unassignable_role,
    managed_role_ids,
)
from vkt_bot.db.exceptions import NotFoundError
from vkt_bot.webapp.dependencies import CurrentAdminUser, CurrentUser, SessionDep
from vkt_bot.webapp.schemas.role import (
    AddRoleMemberRequest,
    PaginatedRolesResponse,
    RoleCreate,
    RoleMemberResponse,
    RoleResponse,
    RoleUpdate,
    RoleWithMembersResponse,
)

router = APIRouter(prefix="/api/roles", tags=["roles"])

#: Число участников роли — скалярный подзапрос, чтобы не тянуть назначения.
MEMBER_COUNT = (
    sa.select(sa.func.count(RoleAssignment.id))
    .where(RoleAssignment.role_id == Role.id)
    .correlate(Role)
    .scalar_subquery()
)

#: Число менеджеров роли.
MANAGER_COUNT = (
    sa.select(sa.func.count(RoleManager.id))
    .where(RoleManager.role_id == Role.id)
    .correlate(Role)
    .scalar_subquery()
)


def role_response(
    role: Role,
    *,
    member_count: int,
    manager_count: int,
    can_manage: bool,
) -> RoleResponse:
    """Ответ по роли с посчитанным составом и правами."""
    return RoleResponse(
        id=role.id,
        name=role.name,
        member_count=member_count,
        manager_count=manager_count,
        can_manage=can_manage,
        is_system=is_system_role(role),
    )


async def count_members(session: AsyncSession, role_id: UUID) -> int:
    """Сколько участников у роли."""
    return (
        await session.scalar(
            sa.select(sa.func.count(RoleAssignment.id)).where(
                RoleAssignment.role_id == role_id
            )
        )
        or 0
    )


async def count_managers(session: AsyncSession, role_id: UUID) -> int:
    """Сколько менеджеров у роли."""
    return (
        await session.scalar(
            sa.select(sa.func.count(RoleManager.id)).where(
                RoleManager.role_id == role_id
            )
        )
        or 0
    )


@router.get("", response_model=PaginatedRolesResponse)
async def list_roles(
    session: SessionDep,
    current_user: CurrentUser,
    page: int = 1,
    size: int = 20,
) -> PaginatedRolesResponse:
    """List all roles with pagination."""
    # Get total count
    count_stmt = sa.select(sa.func.count()).select_from(Role)
    total = await session.scalar(count_stmt) or 0

    # Get paginated roles
    stmt = (
        sa.select(
            Role,
            MEMBER_COUNT.label("member_count"),
            MANAGER_COUNT.label("manager_count"),
        )
        .order_by(Role.name)
        .offset((page - 1) * size)
        .limit(size)
    )
    rows = (await session.execute(stmt)).all()

    admin = await is_global_admin(session, current_user.id, user=current_user)
    managed_ids = set() if admin else await managed_role_ids(session, current_user.id)

    def _can_manage(role: Role) -> bool:
        if is_unassignable_role(role):
            return False
        if admin:
            return True
        if is_system_role(role):
            return False
        return role.id in managed_ids

    return PaginatedRolesResponse(
        items=[
            role_response(
                role,
                member_count=member_count,
                manager_count=manager_count,
                can_manage=_can_manage(role),
            )
            for role, member_count, manager_count in rows
        ],
        total=total,
        page=page,
        size=size,
        pages=math.ceil(total / size) if total > 0 else 0,
    )


@router.get("/{role_id}", response_model=RoleWithMembersResponse)
async def get_role(
    role_id: UUID,
    session: SessionDep,
    current_user: CurrentUser,
) -> RoleWithMembersResponse:
    """Get role by ID with its members and managers."""
    stmt = (
        sa.select(Role)
        .where(Role.id == role_id)
        .options(
            selectinload(Role.assignments).selectinload(RoleAssignment.user),
            selectinload(Role.managers).selectinload(RoleManager.user),
        )
    )
    role = await session.scalar(stmt)

    if not role:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Role not found",
        )

    members = [
        RoleMemberResponse(
            user_id=assignment.user.id,
            display_name=assignment.user.display_name,
            is_bot=assignment.user.is_bot,
            photo_url=assignment.user.photo_url,
        )
        for assignment in role.assignments
    ]
    members.sort(key=lambda member: member.display_name.lower())

    managers = [
        RoleMemberResponse(
            user_id=manager.user.id,
            display_name=manager.user.display_name,
            is_bot=manager.user.is_bot,
            photo_url=manager.user.photo_url,
        )
        for manager in role.managers
    ]
    managers.sort(key=lambda manager: manager.display_name.lower())

    admin = await is_global_admin(session, current_user.id, user=current_user)
    can_manage = await can_manage_role(
        session, current_user.id, role, user=current_user
    )

    return RoleWithMembersResponse(
        id=role.id,
        name=role.name,
        member_count=len(members),
        manager_count=len(managers),
        can_manage=can_manage,
        can_manage_managers=admin and not is_system_role(role),
        is_system=is_system_role(role),
        members=members,
        managers=managers,
    )


@router.post("", response_model=RoleResponse, status_code=status.HTTP_201_CREATED)
async def create_role(
    role_data: RoleCreate,
    session: SessionDep,
    current_admin: CurrentAdminUser,
) -> RoleResponse:
    """Create new role. Admin only."""
    role_repo = RoleRepository(session)

    # Check if role with this name already exists
    try:
        existing_role = await role_repo.get_by_name(role_data.name)
        if existing_role:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Role with this name already exists",
            )
    except NotFoundError:
        pass

    # Create role
    create_schema = CreateRoleSchema(name=role_data.name)
    role = await role_repo.create(create_schema, commit=False)
    # id проставляется только на flush: без него в аудит уходит "None".
    await session.flush()

    await emit(
        session,
        EventType.ROLE_CREATED,
        actor=Actor.from_user(current_admin),
        entity=(EntityType.ROLE, str(role.id)),
        payload={"role": role.name},
    )

    await session.commit()
    await session.refresh(role)

    return role_response(
        role,
        member_count=0,
        manager_count=0,
        can_manage=not is_unassignable_role(role),
    )


@router.patch("/{role_id}", response_model=RoleResponse)
async def update_role(
    role_id: UUID,
    role_data: RoleUpdate,
    session: SessionDep,
    current_admin: CurrentAdminUser,
) -> RoleResponse:
    """Update role. Admin only."""
    role_repo = RoleRepository(session)

    # Check if role exists
    role = await role_repo.get_or_none(role_id)
    if not role:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Role not found",
        )

    if is_system_role(role):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="System role cannot be modified",
        )

    # Update name if provided
    if role_data.name is not None:
        # Check if new name is already taken
        try:
            existing = await role_repo.get_by_name(role_data.name)
            if existing and existing.id != role_id:
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail="Role with this name already exists",
                )
        except NotFoundError:
            pass

        old_name = role.name
        role.name = role_data.name
        session.add(role)

        await emit(
            session,
            EventType.ROLE_UPDATED,
            actor=Actor.from_user(current_admin),
            entity=(EntityType.ROLE, str(role_id)),
            payload={"role": role.name, "old_name": old_name},
            summary=f"{current_admin.display_name} переименовал роль "
            f"{old_name} в {role.name}",
        )

        await session.commit()
        await session.refresh(role)

    return role_response(
        role,
        member_count=await count_members(session, role_id),
        manager_count=await count_managers(session, role_id),
        can_manage=not is_unassignable_role(role),
    )


@router.delete("/{role_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_role(
    role_id: UUID,
    session: SessionDep,
    current_admin: CurrentAdminUser,
) -> None:
    """Delete role. Admin only."""
    role_repo = RoleRepository(session)

    # Check if role exists
    role = await role_repo.get_or_none(role_id)
    if not role:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Role not found",
        )

    if is_system_role(role):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="System role cannot be deleted",
        )

    role_name = role.name
    await session.execute(
        sa.delete(RoleAssignment).where(RoleAssignment.role_id == role_id)
    )
    await session.execute(sa.delete(RoleManager).where(RoleManager.role_id == role_id))
    await role_repo.delete(role_id, commit=False)

    await emit(
        session,
        EventType.ROLE_DELETED,
        actor=Actor.from_user(current_admin),
        entity=(EntityType.ROLE, str(role_id)),
        payload={"role": role_name},
    )

    await session.commit()


@router.post("/{role_id}/members", status_code=status.HTTP_201_CREATED)
async def add_role_member(
    role_id: UUID,
    data: AddRoleMemberRequest,
    session: SessionDep,
    current_user: CurrentUser,
) -> RoleMemberResponse:
    """Add member to role. Admin or role manager."""
    role_repo = RoleRepository(session)
    user_repo = ChatUserRepository(session)
    assignment_repo = RoleAssignmentRepository(session)

    role = await role_repo.get_or_none(role_id)
    if not role:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Role not found",
        )

    if is_unassignable_role(role):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="This role cannot be assigned",
        )

    if not await can_manage_role(session, current_user.id, role, user=current_user):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Not enough permissions to manage this role",
        )

    user = await user_repo.get_or_none(data.user_id)
    if not user:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Chat user not found",
        )
    if await is_bot_user(session, user.id, user=user):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Bots cannot be assigned roles",
        )

    existing = await session.scalar(
        sa.select(RoleAssignment).where(
            RoleAssignment.role_id == role_id,
            RoleAssignment.user_id == user.id,
        )
    )
    if existing:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="User already has this role",
        )

    assignment = await assignment_repo.create(
        CreateRoleAssignmentSchema(role_id=role_id, user_id=user.id), commit=False
    )
    await session.flush()

    await emit(
        session,
        EventType.ROLE_ASSIGNED,
        actor=Actor.from_user(current_user),
        entity=(EntityType.ROLE_ASSIGNMENT, str(assignment.id)),
        payload={
            "role": role.name,
            "role_id": str(role_id),
            "target": user.display_name,
            "target_id": user.id,
        },
    )

    await session.commit()

    return RoleMemberResponse(
        user_id=user.id,
        display_name=user.display_name,
        is_bot=user.is_bot,
        photo_url=user.photo_url,
    )


@router.delete("/{role_id}/members/{user_id}", status_code=status.HTTP_204_NO_CONTENT)
async def remove_role_member(
    role_id: UUID,
    user_id: str,
    session: SessionDep,
    current_user: CurrentUser,
) -> None:
    """Remove member from role. Admin or role manager."""
    role = await RoleRepository(session).get_or_none(role_id)
    if not role:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Role not found",
        )

    if is_unassignable_role(role):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="This role cannot be revoked",
        )

    if not await can_manage_role(session, current_user.id, role, user=current_user):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Not enough permissions to manage this role",
        )

    stmt = sa.select(RoleAssignment).where(
        RoleAssignment.role_id == role_id,
        RoleAssignment.user_id == user_id,
    )
    assignment = await session.scalar(stmt)

    if not assignment:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="User does not have this role",
        )

    assignment_id = assignment.id
    await session.delete(assignment)

    await emit(
        session,
        EventType.ROLE_UNASSIGNED,
        actor=Actor.from_user(current_user),
        entity=(EntityType.ROLE_ASSIGNMENT, str(assignment_id)),
        payload={"role": role.name, "role_id": str(role_id), "target_id": user_id},
    )

    await session.commit()


@router.post("/{role_id}/managers", status_code=status.HTTP_201_CREATED)
async def add_role_manager(
    role_id: UUID,
    data: AddRoleMemberRequest,
    session: SessionDep,
    current_user: CurrentUser,
) -> RoleMemberResponse:
    """Add manager to role. Global admin only."""
    if not await is_global_admin(session, current_user.id, user=current_user):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Not enough permissions. Admin access required.",
        )

    role_repo = RoleRepository(session)
    user_repo = ChatUserRepository(session)
    manager_repo = RoleManagerRepository(session)

    role = await role_repo.get_or_none(role_id)
    if not role:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Role not found",
        )

    if is_system_role(role):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="System roles cannot have managers",
        )

    user = await user_repo.get_or_none(data.user_id)
    if not user:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Chat user not found",
        )
    if await is_bot_user(session, user.id, user=user):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Bots cannot be role managers",
        )

    existing = await session.scalar(
        sa.select(RoleManager).where(
            RoleManager.role_id == role_id,
            RoleManager.user_id == user.id,
        )
    )
    if existing:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="User is already a manager of this role",
        )

    manager = await manager_repo.create(
        CreateRoleManagerSchema(role_id=role_id, user_id=user.id), commit=False
    )
    await session.flush()

    await emit(
        session,
        EventType.ROLE_MANAGER_ADDED,
        actor=Actor.from_user(current_user),
        entity=(EntityType.ROLE_MANAGER, str(manager.id)),
        payload={
            "role": role.name,
            "role_id": str(role_id),
            "target": user.display_name,
            "target_id": user.id,
        },
    )

    await session.commit()

    return RoleMemberResponse(
        user_id=user.id,
        display_name=user.display_name,
        is_bot=user.is_bot,
        photo_url=user.photo_url,
    )


@router.delete("/{role_id}/managers/{user_id}", status_code=status.HTTP_204_NO_CONTENT)
async def remove_role_manager(
    role_id: UUID,
    user_id: str,
    session: SessionDep,
    current_user: CurrentUser,
) -> None:
    """Remove manager from role. Global admin only."""
    if not await is_global_admin(session, current_user.id, user=current_user):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Not enough permissions. Admin access required.",
        )

    stmt = (
        sa.select(RoleManager)
        .where(
            RoleManager.role_id == role_id,
            RoleManager.user_id == user_id,
        )
        .options(selectinload(RoleManager.role), selectinload(RoleManager.user))
    )
    manager = await session.scalar(stmt)

    if not manager:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="User is not a manager of this role",
        )

    role_name = manager.role.name
    target_name = manager.user.display_name
    manager_id = manager.id

    await session.delete(manager)

    await emit(
        session,
        EventType.ROLE_MANAGER_REMOVED,
        actor=Actor.from_user(current_user),
        entity=(EntityType.ROLE_MANAGER, str(manager_id)),
        payload={
            "role": role_name,
            "role_id": str(role_id),
            "target": target_name,
            "target_id": user_id,
        },
    )

    await session.commit()
