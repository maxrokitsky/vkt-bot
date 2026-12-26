"""``/api/api-logs`` и очистка журнала сырых запросов VK Teams API."""

from __future__ import annotations

import datetime
from typing import TYPE_CHECKING

import pytest
import sqlalchemy as sa

from vkt_bot.core.api_logs import purge_old_api_logs
from vkt_bot.core.models.api_log import ApiLog

from tests.conftest import auth_headers

if TYPE_CHECKING:
    import httpx
    from sqlalchemy.ext.asyncio import AsyncSession

    from vkt_bot.core.models import ChatUser


def make_log(
    *,
    method: str = "GET",
    path: str = "/messages/sendText",
    status_code: int | None = 200,
    ok: bool | None = True,
    duration_ms: int = 42,
    request_params: dict | None = None,
    response_body: dict | None = None,
    error: str | None = None,
    trace_id: str | None = None,
    ts: datetime.datetime | None = None,
) -> ApiLog:
    return ApiLog(
        ts=ts or datetime.datetime(2026, 12, 26, 12, 0, tzinfo=datetime.UTC),
        method=method,
        path=path,
        status_code=status_code,
        ok=ok,
        duration_ms=duration_ms,
        request_params=request_params,
        response_body=response_body,
        error=error,
        trace_id=trace_id,
    )


@pytest.fixture
async def seeded_logs(session: AsyncSession) -> list[ApiLog]:
    rows = [
        make_log(
            path="/messages/sendText",
            ok=True,
            request_params={"chatId": "111@chat.agent", "text": "hello"},
            response_body={"ok": True, "msgId": "1"},
            ts=datetime.datetime(2026, 12, 26, 12, 1, tzinfo=datetime.UTC),
        ),
        make_log(
            path="/threads/subscribers/get",
            ok=False,
            request_params={"threadId": "222@chat.agent"},
            response_body={"ok": False, "description": "Incorrect threadId"},
            error="Incorrect threadId",
            trace_id="trace-err-1",
            ts=datetime.datetime(2026, 12, 26, 12, 2, tzinfo=datetime.UTC),
        ),
        make_log(
            method="POST",
            path="/messages/sendFile",
            ok=True,
            request_params={"chatId": "111@chat.agent", "filename": "report.pdf"},
            response_body={"ok": True, "fileId": "f1", "msgId": "2"},
            ts=datetime.datetime(2026, 12, 26, 12, 3, tzinfo=datetime.UTC),
        ),
    ]
    session.add_all(rows)
    await session.commit()
    return rows


class TestApiLogsAccess:
    """Журнал сырых запросов доступен только администраторам."""

    async def test_regular_user_forbidden(
        self, client: httpx.AsyncClient, user: ChatUser
    ) -> None:
        response = await client.get("/api/api-logs", headers=auth_headers(user.id))
        assert response.status_code == 403

        paths_resp = await client.get(
            "/api/api-logs/paths", headers=auth_headers(user.id)
        )
        assert paths_resp.status_code == 403

        del_resp = await client.delete("/api/api-logs", headers=auth_headers(user.id))
        assert del_resp.status_code == 403


class TestApiLogsEndpoints:
    """Чтение, фильтрация и очистка ``/api/api-logs``."""

    async def test_list_and_filters(
        self,
        client: httpx.AsyncClient,
        superuser: ChatUser,
        seeded_logs: list[ApiLog],
    ) -> None:
        headers = auth_headers(superuser.id)

        resp = await client.get("/api/api-logs", headers=headers)
        assert resp.status_code == 200
        body = resp.json()
        assert body["total"] == 3
        # Свежие сверху
        assert body["items"][0]["path"] == "/messages/sendFile"

        # Фильтр по ok=false
        err_resp = await client.get(
            "/api/api-logs", params={"ok": "false"}, headers=headers
        )
        assert err_resp.json()["total"] == 1
        assert err_resp.json()["items"][0]["error"] == "Incorrect threadId"

        # Фильтр по path
        path_resp = await client.get(
            "/api/api-logs", params={"path": "/messages/sendText"}, headers=headers
        )
        assert path_resp.json()["total"] == 1

        # Фильтр по method
        post_resp = await client.get(
            "/api/api-logs", params={"method": "POST"}, headers=headers
        )
        assert post_resp.json()["total"] == 1
        assert post_resp.json()["items"][0]["path"] == "/messages/sendFile"

        # Поиск по тексту ответа / параметров
        search_resp = await client.get(
            "/api/api-logs", params={"search_query": "report.pdf"}, headers=headers
        )
        assert search_resp.json()["total"] == 1

    async def test_paths_and_get_single(
        self,
        client: httpx.AsyncClient,
        superuser: ChatUser,
        seeded_logs: list[ApiLog],
    ) -> None:
        headers = auth_headers(superuser.id)

        paths_resp = await client.get("/api/api-logs/paths", headers=headers)
        assert paths_resp.status_code == 200
        assert paths_resp.json() == [
            "/messages/sendFile",
            "/messages/sendText",
            "/threads/subscribers/get",
        ]

        one = await client.get(f"/api/api-logs/{seeded_logs[0].id}", headers=headers)
        assert one.status_code == 200
        assert one.json()["path"] == "/messages/sendText"

        missing = await client.get("/api/api-logs/999999", headers=headers)
        assert missing.status_code == 404

    async def test_clear_logs(
        self,
        client: httpx.AsyncClient,
        superuser: ChatUser,
        seeded_logs: list[ApiLog],
    ) -> None:
        headers = auth_headers(superuser.id)

        resp = await client.delete("/api/api-logs", headers=headers)
        assert resp.status_code == 200
        assert resp.json() == {"deleted": 3}

        after = await client.get("/api/api-logs", headers=headers)
        assert after.json()["total"] == 0

    async def test_rejects_invalid_pagination_size(
        self,
        client: httpx.AsyncClient,
        superuser: ChatUser,
    ) -> None:
        headers = auth_headers(superuser.id)
        resp = await client.get("/api/api-logs", params={"size": 0}, headers=headers)
        assert resp.status_code == 422

    async def test_search_matches_cyrillic_in_json(
        self,
        client: httpx.AsyncClient,
        superuser: ChatUser,
        session: AsyncSession,
    ) -> None:
        session.add(
            make_log(
                request_params={"text": "Привет команда"},
                response_body={"ok": True, "note": "Успешно"},
            )
        )
        await session.commit()
        headers = auth_headers(superuser.id)

        resp_req = await client.get(
            "/api/api-logs", params={"search_query": "Привет"}, headers=headers
        )
        assert resp_req.json()["total"] == 1

        resp_body = await client.get(
            "/api/api-logs", params={"search_query": "Успешно"}, headers=headers
        )
        assert resp_body.json()["total"] == 1


class TestApiLogsRetention:
    """Автоочистка старых записей по сроку хранения."""

    async def test_purge_old_api_logs(self, session: AsyncSession) -> None:
        now = datetime.datetime.now(datetime.UTC)
        old = make_log(ts=now - datetime.timedelta(days=10), path="/old")
        fresh = make_log(ts=now - datetime.timedelta(days=1), path="/fresh")
        session.add_all([old, fresh])
        await session.commit()

        removed = await purge_old_api_logs(session, days=7)
        assert removed == 1

        remaining = list((await session.scalars(sa.select(ApiLog))).all())
        assert [row.path for row in remaining] == ["/fresh"]

    async def test_purge_disabled_when_zero(self, session: AsyncSession) -> None:
        old = make_log(
            ts=datetime.datetime(2020, 1, 1, tzinfo=datetime.UTC), path="/ancient"
        )
        session.add(old)
        await session.commit()

        assert await purge_old_api_logs(session, days=0) == 0
