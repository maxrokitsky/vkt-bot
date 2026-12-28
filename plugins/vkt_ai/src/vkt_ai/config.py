"""Настройки агента: значения по умолчанию из ``.env`` и переопределения в БД.

Свой ``BaseSettings`` с префиксом ``AI_`` задаёт начальные значения, а
веб-панель хранит правки в ``bot_settings`` (ключи ``ai_enabled`` и
``ai_cfg:*``), поэтому все параметры агента меняются без перезапуска.
"""

from __future__ import annotations

import dataclasses
import functools
from typing import TYPE_CHECKING, Any

import sqlalchemy as sa
from pydantic_settings import BaseSettings, SettingsConfigDict

from vkt_agent import DEFAULT_BASE_URL
from vkt_bot.core.constants import AI_ENABLED_SETTING
from vkt_bot.core.models.bot_settings import BotSettings
from vkt_bot.core.repositories.bot_settings import (
    FALSE_VALUES,
    TRUE_VALUES,
    BotSettingsRepository,
)

if TYPE_CHECKING:
    from collections.abc import Mapping

    from sqlalchemy.ext.asyncio import AsyncSession

#: Префикс ключей настроек ИИ-агента в ``bot_settings``.
AI_CFG_PREFIX = "ai_cfg:"

#: Префикс ключа проактивного режима для конкретного чата (opt-in).
PROACTIVE_CHAT_SETTING_PREFIX = "ai_proactive:"


class AiSettings(BaseSettings):
    """Начальная конфигурация ИИ-агента из ``.env``."""

    enabled: bool = False
    base_url: str = DEFAULT_BASE_URL
    api_key: str = ""
    #: HTTP/HTTPS-прокси для запросов к провайдеру ИИ (пусто = напрямую).
    http_proxy: str = ""
    model: str = "anthropic/claude-sonnet-5"
    #: Дешёвая модель для проактивного триажа. Пустая строка — основная ``model``.
    triage_model: str = ""
    #: Отдельная модель для обновления памяти. Пустая строка — ``triage_model``.
    memory_model: str = ""

    #: Дополнительная системная инструкция (тон, правила команды).
    custom_system_prompt: str = ""
    #: Дополнительные правила проактивного триажа (когда вмешиваться / молчать).
    proactive_instructions: str = ""

    #: Параметры генерации (0 / None — значения по умолчанию модели).
    max_output_tokens: int = 0
    temperature: float | None = None

    max_steps: int = 8
    timeout_seconds: float = 120.0
    max_concurrent: int = 3

    reply_on_mention: bool = True
    reply_on_reply: bool = True
    reply_in_private: bool = False

    context_messages: int = 20
    context_chars: int = 8_000
    #: Потолок чтения обсуждения целиком (треды не запоминаются).
    thread_context_messages: int = 80
    thread_context_chars: int = 16_000

    #: Пауза тишины перед проактивной проверкой пачки сообщений (сек).
    proactive_debounce_seconds: float = 15.0
    #: Пауза после проактивного ответа в том же чате (сек).
    proactive_cooldown_seconds: float = 180.0
    #: Порог уверенности триажа для проактивного ответа (0..1).
    proactive_confidence_threshold: float = 0.75

    #: Включить автообновление динамической памяти чатов.
    memory_enabled: bool = True
    #: Разрешить боту автоматически пополнять глобальную память.
    global_memory_auto_update: bool = True
    #: Обновлять память чата каждые N новых сообщений.
    memory_update_interval: int = 5
    #: Максимальный размер одного досье памяти (символов).
    memory_max_chars: int = 2_500

    #: Отключённые инструменты (имена через запятую).
    disabled_tools: str = ""

    retention_days: int = 30

    model_config = SettingsConfigDict(
        env_prefix="AI_",
        env_file=".env",
        env_file_encoding="utf-8",
        case_sensitive=False,
        extra="ignore",
    )


@functools.lru_cache(maxsize=1)
def get_ai_settings() -> AiSettings:
    """Настройки агента из ``.env``; валидируются при первом обращении."""
    return AiSettings()


@dataclasses.dataclass(slots=True)
class RuntimeAiConfig:
    """Актуальные настройки агента (БД поверх ``.env``)."""

    enabled: bool
    base_url: str
    api_key: str
    http_proxy: str
    model: str
    triage_model: str
    memory_model: str
    custom_system_prompt: str
    proactive_instructions: str
    max_output_tokens: int
    temperature: float | None
    max_steps: int
    timeout_seconds: float
    max_concurrent: int
    reply_on_mention: bool
    reply_on_reply: bool
    reply_in_private: bool
    context_messages: int
    context_chars: int
    thread_context_messages: int
    thread_context_chars: int
    proactive_debounce_seconds: float
    proactive_cooldown_seconds: float
    proactive_confidence_threshold: float
    memory_enabled: bool
    global_memory_auto_update: bool
    memory_update_interval: int
    memory_max_chars: int
    disabled_tools: tuple[str, ...]
    retention_days: int

    @property
    def configured(self) -> bool:
        """Хватает ли подключения и модели, чтобы запускать агента."""
        return bool(self.api_key and self.model and self.base_url)

    @property
    def active(self) -> bool:
        """Агент включён и настроен."""
        return bool(self.enabled and self.configured)

    @property
    def effective_triage_model(self) -> str:
        """Модель для проактивного триажа."""
        return self.triage_model.strip() or self.model

    @property
    def effective_memory_model(self) -> str:
        """Модель для обновления памяти."""
        return self.memory_model.strip() or self.effective_triage_model

    def enabled_tool_names(self, all_names: tuple[str, ...]) -> tuple[str, ...]:
        """Отсортированный кортеж разрешённых инструментов (хэшируемый ключ кэша)."""
        disabled = set(self.disabled_tools)
        return tuple(sorted(name for name in all_names if name not in disabled))

    def build_model_settings(self) -> dict[str, Any] | None:
        """Параметры генерации для pydantic-ai."""
        out: dict[str, Any] = {}
        if self.max_output_tokens > 0:
            out["max_tokens"] = self.max_output_tokens
        if self.temperature is not None:
            out["temperature"] = self.temperature
        return out or None


_SETTING_DESCRIPTIONS: dict[str, str] = {
    "base_url": "URL OpenAI-совместимого шлюза ИИ-агента",
    "api_key": "API-ключ шлюза ИИ-агента",
    "http_proxy": "HTTP-прокси для запросов к провайдеру ИИ",
    "model": "Основная модель ИИ-агента",
    "triage_model": "Дешёвая модель для проактивного триажа",
    "memory_model": "Модель для обновления памяти",
    "custom_system_prompt": "Дополнительная системная инструкция агента",
    "proactive_instructions": "Дополнительные правила проактивного режима",
    "max_output_tokens": "Максимум токенов в ответе агента (0 = без лимита)",
    "temperature": "Температура генерации (пусто = по умолчанию модели)",
    "max_steps": "Максимум вызовов инструментов за сессию",
    "timeout_seconds": "Таймаут сессии ИИ-агента (сек)",
    "max_concurrent": "Максимум одновременных сессий ИИ-агента",
    "reply_on_mention": "Отвечать на упоминания бота",
    "reply_on_reply": "Отвечать на реплаи к сообщениям бота",
    "reply_in_private": "Отвечать на все сообщения в личке",
    "context_messages": "Сообщений чата в автоконтексте",
    "context_chars": "Максимум символов автоконтекста чата",
    "thread_context_messages": "Сообщений обсуждения в контексте",
    "thread_context_chars": "Максимум символов контекста обсуждения",
    "proactive_debounce_seconds": "Задержка дебаунса проактивной проверки (сек)",
    "proactive_cooldown_seconds": "Пауза после проактивного ответа (сек)",
    "proactive_confidence_threshold": "Порог уверенности проактивного ответа (0..1)",
    "memory_enabled": "Включить автообновление динамической памяти",
    "global_memory_auto_update": "Разрешить автопополнение глобальной памяти",
    "memory_update_interval": "Обновлять память чата каждые N сообщений",
    "memory_max_chars": "Максимум символов в блоке памяти",
    "disabled_tools": "Отключённые инструменты ИИ-агента (через запятую)",
    "retention_days": "Срок хранения диалогов ИИ-агента (дней)",
}


def _parse_bool(raw: str, default: bool) -> bool:
    val = raw.strip().lower()
    if val in TRUE_VALUES:
        return True
    if val in FALSE_VALUES:
        return False
    return default


def _parse_int(raw: str, default: int) -> int:
    try:
        return int(raw.strip())
    except ValueError:
        return default


def _parse_float(raw: str, default: float) -> float:
    try:
        return float(raw.strip())
    except ValueError:
        return default


def _parse_optional_float(raw: str, default: float | None) -> float | None:
    stripped = raw.strip()
    if not stripped:
        return None
    try:
        return float(stripped)
    except ValueError:
        return default


async def load_ai_config(session: AsyncSession) -> RuntimeAiConfig:
    """Собрать актуальные настройки агента из ``bot_settings`` поверх ``.env``."""
    env = get_ai_settings()
    rows = (
        await session.scalars(
            sa.select(BotSettings).where(
                sa.or_(
                    BotSettings.key == AI_ENABLED_SETTING,
                    BotSettings.key.like(f"{AI_CFG_PREFIX}%"),
                )
            )
        )
    ).all()
    overrides = {row.key: row.value for row in rows}

    def _str(name: str, default: str) -> str:
        key = f"{AI_CFG_PREFIX}{name}"
        return overrides[key] if key in overrides else default

    def _bool(name: str, default: bool) -> bool:
        key = f"{AI_CFG_PREFIX}{name}"
        return _parse_bool(overrides[key], default) if key in overrides else default

    def _int(name: str, default: int) -> int:
        key = f"{AI_CFG_PREFIX}{name}"
        return _parse_int(overrides[key], default) if key in overrides else default

    def _float(name: str, default: float) -> float:
        key = f"{AI_CFG_PREFIX}{name}"
        return _parse_float(overrides[key], default) if key in overrides else default

    def _opt_float(name: str, default: float | None) -> float | None:
        key = f"{AI_CFG_PREFIX}{name}"
        return (
            _parse_optional_float(overrides[key], default)
            if key in overrides
            else default
        )

    enabled = (
        _parse_bool(overrides[AI_ENABLED_SETTING], env.enabled)
        if AI_ENABLED_SETTING in overrides
        else env.enabled
    )

    raw_temp = _opt_float("temperature", env.temperature)
    temperature = min(2.0, max(0.0, raw_temp)) if raw_temp is not None else None

    return RuntimeAiConfig(
        enabled=enabled,
        base_url=_str("base_url", env.base_url).strip() or env.base_url,
        api_key=_str("api_key", env.api_key),
        http_proxy=_str("http_proxy", env.http_proxy).strip(),
        model=_str("model", env.model).strip(),
        triage_model=_str("triage_model", env.triage_model).strip(),
        memory_model=_str("memory_model", env.memory_model).strip(),
        custom_system_prompt=_str(
            "custom_system_prompt", env.custom_system_prompt
        ).strip(),
        proactive_instructions=_str(
            "proactive_instructions", env.proactive_instructions
        ).strip(),
        max_output_tokens=max(0, _int("max_output_tokens", env.max_output_tokens)),
        temperature=temperature,
        max_steps=max(1, _int("max_steps", env.max_steps)),
        timeout_seconds=max(5.0, _float("timeout_seconds", env.timeout_seconds)),
        max_concurrent=max(1, _int("max_concurrent", env.max_concurrent)),
        reply_on_mention=_bool("reply_on_mention", env.reply_on_mention),
        reply_on_reply=_bool("reply_on_reply", env.reply_on_reply),
        reply_in_private=_bool("reply_in_private", env.reply_in_private),
        context_messages=max(0, _int("context_messages", env.context_messages)),
        context_chars=max(0, _int("context_chars", env.context_chars)),
        thread_context_messages=max(
            1, _int("thread_context_messages", env.thread_context_messages)
        ),
        thread_context_chars=max(
            500, _int("thread_context_chars", env.thread_context_chars)
        ),
        proactive_debounce_seconds=max(
            0.0,
            _float("proactive_debounce_seconds", env.proactive_debounce_seconds),
        ),
        proactive_cooldown_seconds=max(
            0.0,
            _float("proactive_cooldown_seconds", env.proactive_cooldown_seconds),
        ),
        proactive_confidence_threshold=min(
            1.0,
            max(
                0.0,
                _float(
                    "proactive_confidence_threshold",
                    env.proactive_confidence_threshold,
                ),
            ),
        ),
        memory_enabled=_bool("memory_enabled", env.memory_enabled),
        global_memory_auto_update=_bool(
            "global_memory_auto_update", env.global_memory_auto_update
        ),
        memory_update_interval=max(
            1, _int("memory_update_interval", env.memory_update_interval)
        ),
        memory_max_chars=max(200, _int("memory_max_chars", env.memory_max_chars)),
        disabled_tools=tuple(
            sorted(
                {
                    item.strip()
                    for item in _str("disabled_tools", env.disabled_tools).split(",")
                    if item.strip()
                }
            )
        ),
        retention_days=max(0, _int("retention_days", env.retention_days)),
    )


async def save_ai_config(
    session: AsyncSession, updates: Mapping[str, Any]
) -> RuntimeAiConfig:
    """Сохранить изменения настроек агента в ``bot_settings``."""
    repo = BotSettingsRepository(session)
    for name, value in updates.items():
        if name == "temperature" and value is None:
            # Явный сброс температуры к значению по умолчанию модели.
            await repo.set_value(
                f"{AI_CFG_PREFIX}temperature",
                "",
                description=_SETTING_DESCRIPTIONS["temperature"],
            )
            continue
        if value is None:
            continue
        if name == "enabled":
            await repo.set_value(
                AI_ENABLED_SETTING,
                "true" if bool(value) else "false",
                description="Включить ИИ-агента",
            )
            continue
        if name not in _SETTING_DESCRIPTIONS:
            continue
        if isinstance(value, bool):
            serialized = "true" if value else "false"
        elif isinstance(value, (list, tuple, set)):
            serialized = ",".join(
                sorted({str(v).strip() for v in value if str(v).strip()})
            )
        else:
            serialized = str(value).strip()
        await repo.set_value(
            f"{AI_CFG_PREFIX}{name}",
            serialized,
            description=_SETTING_DESCRIPTIONS[name],
        )
    return await load_ai_config(session)


def proactive_chat_key(chat_id: str) -> str:
    """Ключ настройки проактивного режима для чата."""
    return f"{PROACTIVE_CHAT_SETTING_PREFIX}{chat_id}"


async def proactive_enabled_for_chat(session: AsyncSession, chat_id: str) -> bool:
    """Включён ли проактивный режим для конкретного чата (по умолчанию выключен)."""
    return await BotSettingsRepository(session).get_bool(
        proactive_chat_key(chat_id), default=False
    )


async def set_chat_proactive(
    session: AsyncSession, chat_id: str, *, enabled: bool
) -> None:
    """Включить или выключить проактивный режим в конкретном чате."""
    await BotSettingsRepository(session).set_value(
        proactive_chat_key(chat_id),
        "true" if enabled else "false",
        description=f"Проактивный режим ИИ-агента для чата {chat_id}",
    )


async def list_proactive_chat_ids(session: AsyncSession) -> set[str]:
    """Множество ``chat_id``, в которых включён проактивный режим."""
    rows = (
        await session.scalars(
            sa.select(BotSettings).where(
                BotSettings.key.like(f"{PROACTIVE_CHAT_SETTING_PREFIX}%")
            )
        )
    ).all()
    enabled_ids: set[str] = set()
    prefix_len = len(PROACTIVE_CHAT_SETTING_PREFIX)
    for row in rows:
        if _parse_bool(row.value, False):
            enabled_ids.add(row.key[prefix_len:])
    return enabled_ids
