"""Логирование сырых запросов и ответов VK Teams API через ``api_log_sink``."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

import aiohttp
import pytest

from tests.client.conftest import url_for

if TYPE_CHECKING:
    from aioresponses import aioresponses
    from vkteams_client import VKTeams


class TestApiLogSink:
    """Перехват запросов и сырых ответов через ``VKTeams.api_log_sink``."""

    async def test_logs_request_and_raw_response_without_token(
        self, vkteams: VKTeams, mock_api: aioresponses
    ) -> None:
        recorded: list[dict[str, Any]] = []

        async def sink(entry: dict[str, Any]) -> None:
            recorded.append(entry)

        vkteams.api_log_sink = sink
        mock_api.get(
            url_for("/messages/sendText"),
            payload={"ok": True, "msgId": "42", "undocumentedField": "secret-clue"},
        )

        await vkteams.send_text(chat_id="123@chat.agent", text="Привет")

        assert len(recorded) == 1
        entry = recorded[0]
        assert entry["method"] == "GET"
        assert entry["path"] == "/messages/sendText"
        assert entry["status_code"] == 200
        assert entry["ok"] is True
        assert entry["error"] is None
        assert entry["request_params"] == {"chatId": "123@chat.agent", "text": "Привет"}
        assert "token" not in entry["request_params"]
        # Сырой ответ сохраняет недокументированные поля.
        assert entry["response_body"]["undocumentedField"] == "secret-clue"

    async def test_skips_empty_events_poll(
        self, vkteams: VKTeams, mock_api: aioresponses
    ) -> None:
        recorded: list[dict[str, Any]] = []

        async def sink(entry: dict[str, Any]) -> None:
            recorded.append(entry)

        vkteams.api_log_sink = sink
        mock_api.get(url_for("/events/get"), payload={"ok": True, "events": []})

        await vkteams.get_events(last_event_id=10, poll_time=20)

        assert recorded == []

    async def test_logs_non_empty_events_poll(
        self, vkteams: VKTeams, mock_api: aioresponses
    ) -> None:
        recorded: list[dict[str, Any]] = []

        async def sink(entry: dict[str, Any]) -> None:
            recorded.append(entry)

        vkteams.api_log_sink = sink
        mock_api.get(
            url_for("/events/get"),
            payload={
                "ok": True,
                "events": [
                    {
                        "eventId": 11,
                        "type": "newMessage",
                        "payload": {
                            "chat": {"chatId": "123@chat.agent", "type": "group"},
                            "from": {
                                "userId": "u1",
                                "firstName": "A",
                                "lastName": "B",
                            },
                            "msgId": "1",
                            "text": "hi",
                            "timestamp": 1700000000,
                            "parentTopic": {"chatId": "parent@chat.agent"},
                        },
                    }
                ],
            },
        )

        await vkteams.get_events(last_event_id=10, poll_time=20)

        assert len(recorded) == 1
        assert recorded[0]["path"] == "/events/get"
        assert (
            recorded[0]["response_body"]["events"][0]["payload"]["parentTopic"][
                "chatId"
            ]
            == "parent@chat.agent"
        )

    async def test_logs_api_error_response(
        self, vkteams: VKTeams, mock_api: aioresponses
    ) -> None:
        recorded: list[dict[str, Any]] = []

        async def sink(entry: dict[str, Any]) -> None:
            recorded.append(entry)

        vkteams.api_log_sink = sink
        mock_api.get(
            url_for("/threads/subscribers/get"),
            payload={"ok": False, "description": "Incorrect threadId"},
        )

        await vkteams.threads_subscribers_get("123@chat.agent", page_size=1)

        assert len(recorded) == 1
        assert recorded[0]["ok"] is False
        assert recorded[0]["error"] == "Incorrect threadId"

    async def test_logs_network_exception_and_reraises(
        self, vkteams: VKTeams, mock_api: aioresponses
    ) -> None:
        recorded: list[dict[str, Any]] = []

        async def sink(entry: dict[str, Any]) -> None:
            recorded.append(entry)

        vkteams.api_log_sink = sink
        mock_api.get(
            url_for("/self/get"),
            exception=aiohttp.ClientConnectionError("network down"),
        )

        with pytest.raises(aiohttp.ClientConnectionError):
            await vkteams.get_self()

        assert len(recorded) == 1
        assert recorded[0]["status_code"] is None
        assert recorded[0]["ok"] is False
        assert "ClientConnectionError" in recorded[0]["error"]

    async def test_sink_failure_does_not_break_api_call(
        self, vkteams: VKTeams, mock_api: aioresponses
    ) -> None:
        async def broken_sink(_entry: dict[str, Any]) -> None:
            raise RuntimeError("db unavailable")

        vkteams.api_log_sink = broken_sink
        mock_api.get(
            url_for("/messages/sendText"),
            payload={"ok": True, "msgId": "99"},
        )

        result = await vkteams.send_text(chat_id="123@chat.agent", text="ok")
        assert result.ok is True
        assert result.msgId == "99"

    async def test_send_file_post_logs_metadata_without_bytes_or_token(
        self, vkteams: VKTeams, mock_api: aioresponses
    ) -> None:
        recorded: list[dict[str, Any]] = []

        async def sink(entry: dict[str, Any]) -> None:
            recorded.append(entry)

        vkteams.api_log_sink = sink
        mock_api.post(
            url_for("/messages/sendFile"),
            payload={"ok": True, "fileId": "f1", "msgId": "55"},
        )

        await vkteams.send_file(
            chat_id="123@chat.agent", file=b"binary-content", filename="doc.pdf"
        )

        assert len(recorded) == 1
        entry = recorded[0]
        assert entry["method"] == "POST"
        assert entry["path"] == "/messages/sendFile"
        assert entry["request_params"]["filename"] == "doc.pdf"
        assert entry["request_params"]["file_size"] == len(b"binary-content")
        assert "token" not in entry["request_params"]

    async def test_masks_token_in_exception_error(
        self, vkteams: VKTeams, mock_api: aioresponses
    ) -> None:
        recorded: list[dict[str, Any]] = []

        async def sink(entry: dict[str, Any]) -> None:
            recorded.append(entry)

        vkteams.api_log_sink = sink
        mock_api.get(
            url_for("/self/get"),
            exception=aiohttp.ClientConnectionError(
                f"Cannot connect to https://myteam.mail.ru/bot/v1/self/get?token={vkteams.token}&x=1"
            ),
        )

        with pytest.raises(aiohttp.ClientConnectionError):
            await vkteams.get_self()

        assert len(recorded) == 1
        assert vkteams.token not in recorded[0]["error"]
        assert "token=***" in recorded[0]["error"]

    async def test_logs_events_poll_when_events_key_is_missing(
        self, vkteams: VKTeams, mock_api: aioresponses
    ) -> None:
        recorded: list[dict[str, Any]] = []

        async def sink(entry: dict[str, Any]) -> None:
            recorded.append(entry)

        vkteams.api_log_sink = sink
        mock_api.get(url_for("/events/get"), payload={"ok": True})

        with pytest.raises(Exception):
            await vkteams.get_events(last_event_id=10, poll_time=20)

        assert len(recorded) == 1
        assert recorded[0]["response_body"] == {"ok": True}

    async def test_preserves_json_null_response_body(
        self, vkteams: VKTeams, mock_api: aioresponses
    ) -> None:
        recorded: list[dict[str, Any]] = []

        async def sink(entry: dict[str, Any]) -> None:
            recorded.append(entry)

        vkteams.api_log_sink = sink
        mock_api.get(url_for("/self/get"), body="null")

        with pytest.raises(Exception):
            await vkteams.get_self()

        assert len(recorded) == 1
        assert recorded[0]["response_body"] == {"value": None}
        assert recorded[0]["response_text"] is None
