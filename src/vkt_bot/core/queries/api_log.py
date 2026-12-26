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


def _like_pattern(text: str, *, escape: str = "!") -> str:
    """Собрать подстроковый шаблон LIKE с явным escape-символом.

    В PostgreSQL обратный слэш ``\\`` по умолчанию считается escape-символом
    в ``ILIKE``, из-за чего поиск ``\\uXXXX`` в JSON-строках не находит
    совпадений. Явный ``ESCAPE '!'`` делает ``\\`` обычным символом и в
    PostgreSQL, и в SQLite.
    """
    escaped = (
        text.replace(escape, escape + escape)
        .replace("%", f"{escape}%")
        .replace("_", f"{escape}_")
    )
    return f"%{escaped}%"


class SearchApiLogs(ApiLogQuery):
    """Поиск по пути, ошибке, trace_id, параметрам запроса и телу ответа."""

    search_query: str

    def apply(self, statement: Statement) -> Statement:
        escape = "!"
        pattern = _like_pattern(self.search_query, escape=escape)
        # ``sa.JSON`` по умолчанию сохраняет не-ASCII символы как ``\uXXXX``,
        # поэтому ищем и по исходной строке, и по её JSON-экранированной форме.
        json_escaped = json.dumps(self.search_query, ensure_ascii=True)[1:-1]
        escaped_pattern = _like_pattern(json_escaped, escape=escape)
        req_text = sa.cast(ApiLog.request_params, sa.Text)
        resp_text = sa.cast(ApiLog.response_body, sa.Text)
        conditions = [
            ApiLog.path.ilike(pattern, escape=escape),
            ApiLog.error.ilike(pattern, escape=escape),
            ApiLog.trace_id.ilike(pattern, escape=escape),
            req_text.ilike(pattern, escape=escape),
            resp_text.ilike(pattern, escape=escape),
            ApiLog.response_text.ilike(pattern, escape=escape),
        ]
        if json_escaped != self.search_query:
            conditions.extend(
                [
                    req_text.ilike(escaped_pattern, escape=escape),
                    resp_text.ilike(escaped_pattern, escape=escape),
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
