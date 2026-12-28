"""Сборка агента, кэш раннеров и проверка подключения.

``AgentRunner`` кэшируется по кортежу параметров подключения, системной
инструкции, разрешённых инструментов и параметров генерации: пока настройки
в панели не менялись, экземпляр переиспользуется и кэш префикса попадает.
"""

from __future__ import annotations

import asyncio
import functools
import hashlib
import time
from typing import TYPE_CHECKING, Any

import aiohttp
import structlog
from pydantic_ai import Agent

from vkt_agent import AgentRunner, Policy, openai_compatible_model

from .config import RuntimeAiConfig, get_ai_settings, load_ai_config
from .prompts import SYSTEM_PROMPT
from .tools import registry

if TYPE_CHECKING:
    from pydantic_ai.models import Model
    from sqlalchemy.ext.asyncio import AsyncSession

logger = structlog.get_logger("vkt_ai")


def _build_instructions(custom_prompt: str) -> str:
    extra = custom_prompt.strip()
    if not extra:
        return SYSTEM_PROMPT
    return f"{SYSTEM_PROMPT}\n\nДополнительные указания администратора:\n{extra}"


@functools.lru_cache(maxsize=8)
def _cached_runner(
    model: str,
    api_key: str,
    base_url: str,
    http_proxy: str,
    max_steps: int,
    timeout_seconds: float,
    custom_system_prompt: str,
    enabled_tools: tuple[str, ...] | None,
    max_output_tokens: int,
    temperature: float | None,
) -> AgentRunner:
    model_settings: dict[str, Any] = {}
    if max_output_tokens > 0:
        model_settings["max_tokens"] = max_output_tokens
    if temperature is not None:
        model_settings["temperature"] = temperature

    return AgentRunner(
        openai_compatible_model(
            model,
            api_key=api_key,
            base_url=base_url,
            http_proxy=http_proxy or None,
        ),
        registry=registry,
        instructions=_build_instructions(custom_system_prompt),
        policy=Policy(auto_approve_mutations=True),
        max_steps=max_steps,
        timeout=timeout_seconds,
        enabled_tools=enabled_tools,
        model_settings=model_settings or None,
    )


@functools.lru_cache(maxsize=16)
def _cached_model(
    model: str, api_key: str, base_url: str, http_proxy: str = ""
) -> Model:
    return openai_compatible_model(
        model,
        api_key=api_key,
        base_url=base_url,
        http_proxy=http_proxy or None,
    )


def get_runner(
    config: RuntimeAiConfig | None = None, *, allow_mutations: bool = True
) -> AgentRunner:
    """Агент с актуальными настройками и разрешёнными инструментами."""
    all_specs = registry.specs()
    if config is None:
        settings = get_ai_settings()
        enabled_tools = (
            None
            if allow_mutations
            else tuple(spec.name for spec in all_specs if not spec.mutates)
        )
        return _cached_runner(
            settings.model,
            settings.api_key,
            settings.base_url,
            settings.http_proxy.strip(),
            settings.max_steps,
            settings.timeout_seconds,
            settings.custom_system_prompt,
            enabled_tools,
            settings.max_output_tokens,
            settings.temperature,
        )
    allowed_specs = (
        all_specs if allow_mutations else [s for s in all_specs if not s.mutates]
    )
    all_tool_names = tuple(spec.name for spec in allowed_specs)
    return _cached_runner(
        config.model,
        config.api_key,
        config.base_url,
        config.http_proxy,
        config.max_steps,
        config.timeout_seconds,
        config.custom_system_prompt,
        config.enabled_tool_names(all_tool_names),
        config.max_output_tokens,
        config.temperature,
    )


def get_triage_model(config: RuntimeAiConfig | None = None) -> Model:
    """Дешёвая модель для проактивного триажа."""
    if config is None:
        settings = get_ai_settings()
        model_name = settings.triage_model.strip() or settings.model
        return _cached_model(
            model_name,
            settings.api_key,
            settings.base_url,
            settings.http_proxy.strip(),
        )
    return _cached_model(
        config.effective_triage_model,
        config.api_key,
        config.base_url,
        config.http_proxy,
    )


def get_memory_model(config: RuntimeAiConfig | None = None) -> Model:
    """Модель для фонового обновления памяти."""
    if config is None:
        settings = get_ai_settings()
        model_name = (
            settings.memory_model.strip()
            or settings.triage_model.strip()
            or settings.model
        )
        return _cached_model(
            model_name,
            settings.api_key,
            settings.base_url,
            settings.http_proxy.strip(),
        )
    return _cached_model(
        config.effective_memory_model,
        config.api_key,
        config.base_url,
        config.http_proxy,
    )


async def test_model_connection(
    *,
    base_url: str,
    api_key: str,
    model: str,
    http_proxy: str = "",
    timeout: float = 20.0,
) -> tuple[bool, int, str | None, str | None]:
    """Проверить подключение к шлюзу и модели коротким пинг-запросом."""
    started = time.monotonic()
    if not api_key or not model or not base_url:
        return False, 0, None, "Не заданы URL шлюза, API-ключ или модель."
    try:
        ping_agent: Agent[None, str] = Agent(
            openai_compatible_model(
                model,
                api_key=api_key,
                base_url=base_url,
                http_proxy=http_proxy.strip() or None,
            ),
            model_settings={"max_tokens": 16},
        )
        async with asyncio.timeout(timeout):
            result = await ping_agent.run("Ответь одним словом: ok")
        elapsed_ms = int((time.monotonic() - started) * 1000)
        return True, elapsed_ms, (result.output or "").strip()[:100], None
    except Exception as exc:
        elapsed_ms = int((time.monotonic() - started) * 1000)
        return False, elapsed_ms, None, f"{type(exc).__name__}: {exc}"


#: Кэш списка моделей шлюза: ``(base_url, key_hash, proxy_hash) -> (expires_at, items)``.
_models_cache: dict[tuple[str, str, str], tuple[float, list[dict[str, Any]]]] = {}
_MODELS_CACHE_TTL = 300.0


def _price_per_million(raw: Any) -> float | None:
    """Перевести цену за 1 токен (как у OpenRouter) в цену за 1M токенов."""
    if raw is None or raw == "":
        return None
    try:
        val = float(raw)
    except (TypeError, ValueError):
        return None
    if val < 0:
        return None
    return round(val * 1_000_000, 4)


async def fetch_available_models(
    *,
    base_url: str,
    api_key: str,
    http_proxy: str = "",
    force_refresh: bool = False,
    timeout: float = 15.0,
) -> tuple[list[dict[str, Any]], str | None]:
    """Загрузить список моделей с OpenAI-совместимого шлюза (``GET /models``)."""
    url = base_url.strip().rstrip("/")
    if not url:
        return [], "Не задан URL шлюза."

    proxy = http_proxy.strip() or None
    key_hash = hashlib.sha256(api_key.encode()).hexdigest()[:16] if api_key else ""
    proxy_hash = hashlib.sha256(proxy.encode()).hexdigest()[:16] if proxy else ""
    cache_key = (url, key_hash, proxy_hash)
    now = time.monotonic()
    if not force_refresh and cache_key in _models_cache:
        expires_at, cached = _models_cache[cache_key]
        if expires_at > now:
            return cached, None

    headers: dict[str, str] = {}
    if api_key:
        headers["Authorization"] = f"Bearer {api_key}"

    try:
        client_timeout = aiohttp.ClientTimeout(total=timeout)
        async with (
            aiohttp.ClientSession(timeout=client_timeout) as http,
            http.get(f"{url}/models", headers=headers, proxy=proxy) as resp,
        ):
            if resp.status >= 400:
                text = (await resp.text())[:200]
                return [], f"HTTP {resp.status}: {text}"
            payload = await resp.json(content_type=None)
    except Exception as exc:
        logger.warning("agent.models_fetch_failed", base_url=url, exc_info=True)
        return [], f"{type(exc).__name__}: {exc}"

    raw_items = payload.get("data", []) if isinstance(payload, dict) else []
    items: list[dict[str, Any]] = []
    for raw in raw_items:
        if not isinstance(raw, dict):
            continue
        model_id = str(raw.get("id") or "").strip()
        if not model_id:
            continue
        pricing = raw.get("pricing") if isinstance(raw.get("pricing"), dict) else {}
        ctx_raw = raw.get("context_length")
        context_length = (
            int(ctx_raw) if isinstance(ctx_raw, int) and ctx_raw > 0 else None
        )
        items.append(
            {
                "id": model_id,
                "name": str(raw.get("name") or model_id).strip(),
                "context_length": context_length,
                "prompt_price_per_m": _price_per_million(pricing.get("prompt")),
                "completion_price_per_m": _price_per_million(pricing.get("completion")),
            }
        )

    items.sort(key=lambda item: item["id"].lower())
    _models_cache[cache_key] = (now + _MODELS_CACHE_TTL, items)
    return items, None


def clear_runner_cache() -> None:
    """Сбросить кэш собранных раннеров и списка моделей (для тестов)."""
    _cached_runner.cache_clear()
    _cached_model.cache_clear()
    _models_cache.clear()


def configured() -> bool:
    """Хватает ли настроек в ``.env``, чтобы запускать агента."""
    settings = get_ai_settings()
    return bool(settings.enabled and settings.api_key and settings.model)


async def agent_enabled(session: AsyncSession) -> bool:
    """Включён ли и настроен ли агент (с учётом настроек веб-панели)."""
    config = await load_ai_config(session)
    return config.active
