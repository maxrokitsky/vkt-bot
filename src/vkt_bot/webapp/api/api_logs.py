"""Журнал сырых запросов и ответов VK Teams API. Доступен только админам."""

import math

from fastapi import APIRouter, Depends, HTTPException, Query as QueryParam, status

from vkt_bot.core.api_logs import clear_api_logs
from vkt_bot.core.queries.api_log import (
    FilterByMethod,
    FilterByOk,
    FilterByPath,
    OrderByTs,
    SearchApiLogs,
)
from vkt_bot.core.repositories.api_log import ApiLogRepository
from vkt_bot.db.query import Query
from vkt_bot.webapp.dependencies import CurrentAdminUser, SessionDep
from vkt_bot.webapp.schemas.api_log import (
    ApiLogFilters,
    ApiLogResponse,
    ClearApiLogsResponse,
    PaginatedApiLogsResponse,
)

router = APIRouter(prefix="/api/api-logs", tags=["api-logs"])


def build_queries(filters: ApiLogFilters) -> list[Query]:
    """Собрать фильтры журнала."""
    queries: list[Query] = [OrderByTs(descending=True)]
    if filters.path:
        queries.append(FilterByPath(path=filters.path))
    if filters.method:
        queries.append(FilterByMethod(method=filters.method))
    if filters.ok is not None:
        queries.append(FilterByOk(ok=filters.ok))
    if filters.search_query:
        queries.append(SearchApiLogs(search_query=filters.search_query))
    return queries


@router.get("/paths", response_model=list[str])
async def list_api_log_paths(
    session: SessionDep,
    _: CurrentAdminUser,
) -> list[str]:
    """Список уникальных путей API, встречающихся в журнале."""
    return await ApiLogRepository(session).distinct_paths()


@router.get("", response_model=PaginatedApiLogsResponse)
async def list_api_logs(
    session: SessionDep,
    _: CurrentAdminUser,
    page: int = QueryParam(default=1, ge=1),
    size: int = QueryParam(default=25, ge=1, le=200),
    filters: ApiLogFilters = Depends(),
) -> PaginatedApiLogsResponse:
    """Постраничный список запросов к VK Teams API."""
    queries = build_queries(filters)
    result = (
        await ApiLogRepository(session).query(*queries).paginate(page=page, size=size)
    )
    return PaginatedApiLogsResponse(
        items=[ApiLogResponse.model_validate(item) for item in result.results],
        total=result.total,
        page=result.page,
        size=size,
        pages=math.ceil(result.total / size) if result.total > 0 else 0,
    )


@router.get("/{log_id}", response_model=ApiLogResponse)
async def get_api_log(
    log_id: int,
    session: SessionDep,
    _: CurrentAdminUser,
) -> ApiLogResponse:
    """Одна запись журнала."""
    record = await ApiLogRepository(session).get_or_none(log_id)
    if record is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="API log not found"
        )
    return ApiLogResponse.model_validate(record)


@router.delete("", response_model=ClearApiLogsResponse)
async def delete_api_logs(
    session: SessionDep,
    _: CurrentAdminUser,
) -> ClearApiLogsResponse:
    """Очистить журнал запросов к VK Teams API."""
    deleted = await clear_api_logs(session)
    return ClearApiLogsResponse(deleted=deleted)
