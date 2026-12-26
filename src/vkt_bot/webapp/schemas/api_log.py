"""Схемы журнала запросов к VK Teams API."""

import datetime
from typing import Any

from pydantic import BaseModel, ConfigDict


class ApiLogResponse(BaseModel):
    """Одна запись о вызове VK Teams API."""

    id: int
    ts: datetime.datetime
    method: str
    path: str
    status_code: int | None
    ok: bool | None
    duration_ms: int
    request_params: dict[str, Any] | None
    response_body: dict[str, Any] | None
    response_text: str | None
    error: str | None
    trace_id: str | None

    model_config = ConfigDict(from_attributes=True)


class ApiLogFilters(BaseModel):
    """Фильтры журнала запросов к API."""

    path: str | None = None
    method: str | None = None
    ok: bool | None = None
    search_query: str | None = None


class PaginatedApiLogsResponse(BaseModel):
    """Постраничный ответ журнала запросов к API."""

    items: list[ApiLogResponse]
    total: int
    page: int
    size: int
    pages: int


class ClearApiLogsResponse(BaseModel):
    """Результат очистки журнала запросов к API."""

    deleted: int
