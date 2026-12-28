"""Фабрика OpenAI-совместимой модели провайдера."""

from __future__ import annotations

from typing import Any

import httpx2
import pytest

from vkt_agent import openai_compatible_model
from vkt_agent import models as agent_models


class TestOpenAICompatibleModel:
    """``openai_compatible_model``."""

    def test_without_proxy_uses_default_http_client(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        captured: dict[str, Any] = {}

        def fake_provider(**kwargs: Any) -> Any:
            captured.update(kwargs)
            return original_provider(**kwargs)

        original_provider = agent_models.OpenAIProvider
        monkeypatch.setattr(agent_models, "OpenAIProvider", fake_provider)

        openai_compatible_model(
            "openai/gpt-4.1",
            api_key="sk-test",
            base_url="https://openrouter.ai/api/v1",
        )

        assert captured["http_client"] is None

    def test_with_http_proxy_creates_httpx2_client_with_proxy(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        captured: dict[str, Any] = {}
        client_kwargs: dict[str, Any] = {}

        original_client = httpx2.AsyncClient
        original_provider = agent_models.OpenAIProvider

        class SpyClient(original_client):
            def __init__(self, **kwargs: Any) -> None:
                client_kwargs.update(kwargs)
                super().__init__(**kwargs)

        def fake_provider(**kwargs: Any) -> Any:
            captured.update(kwargs)
            return original_provider(**kwargs)

        monkeypatch.setattr(agent_models.httpx2, "AsyncClient", SpyClient)
        monkeypatch.setattr(agent_models, "OpenAIProvider", fake_provider)

        openai_compatible_model(
            "openai/gpt-4.1",
            api_key="sk-test",
            base_url="https://openrouter.ai/api/v1",
            http_proxy="  http://proxy.internal:8080  ",
        )

        assert client_kwargs["proxy"] == "http://proxy.internal:8080"
        assert isinstance(captured["http_client"], original_client)

    def test_blank_proxy_treated_as_none(self, monkeypatch: pytest.MonkeyPatch) -> None:
        captured: dict[str, Any] = {}
        original_provider = agent_models.OpenAIProvider

        def fake_provider(**kwargs: Any) -> Any:
            captured.update(kwargs)
            return original_provider(**kwargs)

        monkeypatch.setattr(agent_models, "OpenAIProvider", fake_provider)

        openai_compatible_model(
            "openai/gpt-4.1",
            api_key="sk-test",
            base_url="https://openrouter.ai/api/v1",
            http_proxy="   ",
        )

        assert captured["http_client"] is None
