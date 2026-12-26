"""Хелперы обсуждений (``vkt_bot.core.threads``)."""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING

import pytest

from vkteams_client.types import ThreadAddResponse

from vkt_bot.core.threads import (
    build_message_url,
    build_thread_message_url,
    get_or_create_thread,
    normalize_invite_link,
)

if TYPE_CHECKING:
    from tests.conftest import FakeBot

CHAT_ID = "694348323@chat.agent"
MSG_ID = "7683820226256830640"
THREAD_ID = "693938330@chat.agent"


class TestGetOrCreateThread:
    """``get_or_create_thread``."""

    async def test_returns_thread_id(self, fake_bot: FakeBot) -> None:
        fake_bot.results["threads_add"] = ThreadAddResponse(ok=True, threadId=THREAD_ID)

        thread_id = await get_or_create_thread(fake_bot, CHAT_ID, MSG_ID)  # type: ignore[arg-type]

        assert thread_id == THREAD_ID
        (call,) = fake_bot.calls_of("threads_add")
        assert call.kwargs == {"chat_id": CHAT_ID, "msg_id": MSG_ID}

    async def test_repeated_call_gives_the_same_thread(self, fake_bot: FakeBot) -> None:
        """``threads/add`` — get-or-create, дублей на одно сообщение нет."""
        fake_bot.results["threads_add"] = ThreadAddResponse(ok=True, threadId=THREAD_ID)

        first = await get_or_create_thread(fake_bot, CHAT_ID, MSG_ID)  # type: ignore[arg-type]
        second = await get_or_create_thread(fake_bot, CHAT_ID, MSG_ID)  # type: ignore[arg-type]

        assert first == second == THREAD_ID
        assert len(fake_bot.calls_of("threads_add")) == 2

    async def test_refusal_returns_none(
        self, fake_bot: FakeBot, caplog: pytest.LogCaptureFixture
    ) -> None:
        """Вложенных обсуждений нет: в треде API отвечает отказом."""
        fake_bot.results["threads_add"] = ThreadAddResponse(
            ok=False, description="Bad request"
        )

        with caplog.at_level(logging.WARNING, logger="vkt_bot"):
            assert await get_or_create_thread(fake_bot, THREAD_ID, MSG_ID) is None  # type: ignore[arg-type]

        assert "thread.add_refused" in caplog.text
        assert "Bad request" in caplog.text

    async def test_ok_without_thread_id_returns_none(self, fake_bot: FakeBot) -> None:
        fake_bot.results["threads_add"] = ThreadAddResponse(ok=True)

        assert await get_or_create_thread(fake_bot, CHAT_ID, MSG_ID) is None  # type: ignore[arg-type]

    async def test_network_error_does_not_propagate(self, fake_bot: FakeBot) -> None:
        """Сбой не должен ронять обработчик, который просил тред."""
        fake_bot.errors["threads_add"] = TimeoutError("нет связи")

        assert await get_or_create_thread(fake_bot, CHAT_ID, MSG_ID) is None  # type: ignore[arg-type]


class TestBuildThreadMessageUrl:
    """``build_thread_message_url``."""

    def test_builds_regular_message_url(self) -> None:
        url = build_message_url(
            "https://icq.com/chat/AoLKkepSyR2fO5to2xA",
            "7723655807409061994",
        )
        assert (
            url
            == "https://myteam.mail.ru/message/v1/"
            "QW9MS2tlcFN5UjJmTzV0bzJ4QS83NzIzNjU1ODA3NDA5MDYxOTk0"
        )

    def test_builds_base64_message_url(self) -> None:
        url = build_thread_message_url(
            "https://myteam.mail.ru/profile/AoLKkepSyR2fO5to2xA",
            "7600337959082000423",
            "7723643893169782792",
        )
        assert (
            url
            == "https://myteam.mail.ru/message/v1/"
            "QW9MS2tlcFN5UjJmTzV0bzJ4QS83NjAwMzM3OTU5MDgyMDAwNDIzLzc3MjM2NDM4OTMxNjk3ODI3OTI="
        )

    def test_replaces_legacy_icq_domain_with_myteam(self) -> None:
        url = build_thread_message_url(
            "https://icq.com/chat/AoLKkepSyR2fO5to2xA",
            "7600337959082000423",
            "7723643893169782792",
        )
        assert (
            url
            == "https://myteam.mail.ru/message/v1/"
            "QW9MS2tlcFN5UjJmTzV0bzJ4QS83NjAwMzM3OTU5MDgyMDAwNDIzLzc3MjM2NDM4OTMxNjk3ODI3OTI="
        )
        assert (
            normalize_invite_link("https://icq.com/chat/AoLKkepSyR2fO5to2xA")
            == "https://myteam.mail.ru/profile/AoLKkepSyR2fO5to2xA"
        )

    @pytest.mark.parametrize("invite_link", [None, "", "not-a-url", "https://myteam.mail.ru/"])
    def test_returns_none_for_missing_or_invalid_invite_link(
        self, invite_link: str | None
    ) -> None:
        assert build_thread_message_url(invite_link, "1", "2") is None
