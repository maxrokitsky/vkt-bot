"""Фильтры для журнала запросов к VK Teams API."""

from typing import Any

import sqlalchemy as sa

from vkt_bot.core.models.api_log import ApiLog
from vkt_bot.db.query import Query

type Statement = sa.Select[Any]


class ApiLogQuery(Query): ...


class FilterByPath(ApiLogQuery):
    """Фильтр по пути метода API."""

    path: str

    def apply(self, statement: Statement) -> Statement:
        return statement.where(ApiLog.path == self.path)


class FilterByMethod(ApiLogQuery):
    """Фильтр по HTTP-методу."""

    method: str

    def apply(self, statement: Statement) -> Statement:
        return statement.where(ApiLog.method == self.method.upper())


class FilterByOk(ApiLogQuery):
    """Фильтр по признаку успешности."""

    ok: bool

    def apply(self, statement: Statement) -> Statement:
        return statement.where(ApiLog.ok.is_(self.ok))


class SearchApiLogs(ApiLogQuery):
    """Поиск по пути, ошибке, trace_id, параметрам запроса и телу ответа."""

    search_query: str

    def apply(self, statement: Statement) -> Statement:
        pattern = f"%{self.search_query}%"
        return statement.where(
            sa.or_(
                ApiLog.path.ilike(pattern),
                ApiLog.error.ilike(pattern),
                ApiLog.trace_id.ilike(pattern),
                sa.cast(ApiLog.request_params, sa.Text).ilike(pattern),
                sa.cast(ApiLog.response_body, sa.Text).ilike(pattern),
                ApiLog.response_text.ilike(pattern),
            )
        )


class OrderByTs(ApiLogQuery):
    """Сортировка по времени (по умолчанию — свежие сверху)."""

    descending: bool = True

    def apply(self, statement: Statement) -> Statement:
        if self.descending:
            return statement.order_by(ApiLog.ts.desc(), ApiLog.id.desc())
        return statement.order_by(ApiLog.ts.asc(), ApiLog.id.asc())
