"""Журнал сырых запросов и ответов VK Teams Bot API."""

from __future__ import annotations

import datetime
from typing import Any

import sqlalchemy as sa
from sqlalchemy import orm

from vkt_bot.db.base import Model


class ApiLog(Model):
    """Один HTTP-вызов VK Teams Bot API с параметрами и сырым ответом."""

    __tablename__ = "api_logs"
    __table_args__ = (
        sa.Index("ix_api_logs_path_ts", "path", "ts"),
        sa.Index("ix_api_logs_ok_ts", "ok", "ts"),
    )

    id: orm.Mapped[int] = orm.mapped_column(primary_key=True, autoincrement=True)
    ts: orm.Mapped[datetime.datetime] = orm.mapped_column(
        server_default=sa.func.now(), index=True
    )

    method: orm.Mapped[str] = orm.mapped_column(sa.String(16))
    path: orm.Mapped[str] = orm.mapped_column(sa.String(128), index=True)
    status_code: orm.Mapped[int | None] = orm.mapped_column(index=True, default=None)
    ok: orm.Mapped[bool | None] = orm.mapped_column(index=True, default=None)
    duration_ms: orm.Mapped[int] = orm.mapped_column(default=0)

    #: Параметры запроса без токена.
    request_params: orm.Mapped[dict[str, Any] | None] = orm.mapped_column(
        type_=sa.JSON, default=None
    )
    #: Сырой JSON-ответ сервера (включая недокументированные поля).
    response_body: orm.Mapped[dict[str, Any] | None] = orm.mapped_column(
        type_=sa.JSON, default=None
    )
    #: Текст ответа, если сервер вернул не JSON.
    response_text: orm.Mapped[str | None] = orm.mapped_column(sa.Text, default=None)
    #: Описание ошибки API или текст исключения.
    error: orm.Mapped[str | None] = orm.mapped_column(sa.Text, default=None)

    #: Связь с обработкой события и логами в Grafana.
    trace_id: orm.Mapped[str | None] = orm.mapped_column(
        sa.String(64), index=True, default=None
    )

    def __repr__(self) -> str:
        return f"<ApiLog {self.id} {self.method} {self.path} ok={self.ok}>"
