"""Фильтры для журнала запросов к VK Teams API."""

import json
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
        # ``sa.JSON`` по умолчанию сохраняет не-ASCII символы как ``\uXXXX``,
        # поэтому ищем и по исходной строке, и по её JSON-экранированной форме.
        escaped = json.dumps(self.search_query, ensure_ascii=True)[1:-1]
        escaped_pattern = f"%{escaped}%"
        req_text = sa.cast(ApiLog.request_params, sa.Text)
        resp_text = sa.cast(ApiLog.response_body, sa.Text)
        conditions = [
            ApiLog.path.ilike(pattern),
            ApiLog.error.ilike(pattern),
            ApiLog.trace_id.ilike(pattern),
            req_text.ilike(pattern),
            resp_text.ilike(pattern),
            ApiLog.response_text.ilike(pattern),
        ]
        if escaped != self.search_query:
            conditions.extend(
                [
                    req_text.ilike(escaped_pattern),
                    resp_text.ilike(escaped_pattern),
                ]
            )
        return statement.where(sa.or_(*conditions))


class OrderByTs(ApiLogQuery):
    """Сортировка по времени (по умолчанию — свежие сверху)."""

    descending: bool = True

    def apply(self, statement: Statement) -> Statement:
        if self.descending:
            return statement.order_by(ApiLog.ts.desc(), ApiLog.id.desc())
        return statement.order_by(ApiLog.ts.asc(), ApiLog.id.asc())
