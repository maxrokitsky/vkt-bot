"""Схемы API агента.

Поля ответов обязательные и без значений по умолчанию: иначе в сгенерированном
клиенте они становятся опциональными, и по фронтенду расползаются `?.`.
"""

from __future__ import annotations

import datetime
import uuid
from urllib.parse import urlparse

from pydantic import BaseModel, Field, field_validator

from vkteams_client.enums import ChatType

from .models import SessionStatus


class AgentSessionResponse(BaseModel):
    """Сессия в списке."""

    id: uuid.UUID
    chat_id: str
    chat_title: str | None
    user_id: str
    user_name: str
    thread_id: str | None
    status: SessionStatus
    created_at: datetime.datetime
    updated_at: datetime.datetime
    tokens_in: int
    tokens_out: int
    #: Первый вопрос диалога — без подложенной истории чата и памяти.
    question: str | None


class PaginatedAgentSessionsResponse(BaseModel):
    """Постраничный список сессий."""

    items: list[AgentSessionResponse]
    total: int
    page: int
    size: int
    pages: int


class AgentMessageResponse(BaseModel):
    """Сообщение диалога."""

    id: int
    role: str
    content: str | None
    tool_name: str | None
    created_at: datetime.datetime


class AgentSessionDetailResponse(BaseModel):
    """Сессия целиком, с ходом диалога."""

    session: AgentSessionResponse
    messages: list[AgentMessageResponse]


class AgentUsagePoint(BaseModel):
    """Расход за один день."""

    date: datetime.date
    sessions: int
    tokens: int


class AgentUsageActor(BaseModel):
    """Расход по участнику или чату."""

    id: str
    name: str
    sessions: int
    tokens: int


class AgentUsageTotals(BaseModel):
    """Итоги за период."""

    sessions: int
    tokens_in: int
    tokens_out: int
    users: int
    failed: int


class AgentUsageResponse(BaseModel):
    """Расход токенов."""

    days: int
    totals: AgentUsageTotals
    by_day: list[AgentUsagePoint]
    top_users: list[AgentUsageActor]
    top_chats: list[AgentUsageActor]
    spent_today: int


class AgentStatusResponse(BaseModel):
    """Состояние агента: включён ли и с какими параметрами."""

    configured: bool
    enabled: bool
    model: str
    triage_model: str
    max_steps: int
    context_messages: int
    retention_days: int


def _validate_http_proxy(value: str | None) -> str | None:
    """Проверить формат URL HTTP/HTTPS-прокси (пустая строка отключает прокси)."""
    if value is None:
        return None
    stripped = value.strip()
    if not stripped:
        return ""
    parsed = urlparse(stripped)
    if parsed.scheme not in {"http", "https"} or not parsed.hostname:
        msg = "URL прокси должен начинаться с http:// или https:// и содержать хост"
        raise ValueError(msg)
    return stripped


class AgentSettingsResponse(BaseModel):
    """Полные настройки ИИ-агента для веб-панели (без сырого API-ключа)."""

    enabled: bool
    base_url: str
    api_key_set: bool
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
    retention_days: int


class UpdateAgentSettingsRequest(BaseModel):
    """Частичное обновление настроек ИИ-агента из веб-панели."""

    enabled: bool | None = None
    base_url: str | None = None
    api_key: str | None = None
    http_proxy: str | None = None
    model: str | None = None
    triage_model: str | None = None
    memory_model: str | None = None
    custom_system_prompt: str | None = None
    proactive_instructions: str | None = None
    max_output_tokens: int | None = Field(default=None, ge=0, le=32_000)
    temperature: float | None = Field(default=None, ge=0.0, le=2.0)
    max_steps: int | None = Field(default=None, ge=1, le=50)
    timeout_seconds: float | None = Field(default=None, ge=5.0, le=600.0)
    max_concurrent: int | None = Field(default=None, ge=1, le=20)
    reply_on_mention: bool | None = None
    reply_on_reply: bool | None = None
    reply_in_private: bool | None = None
    context_messages: int | None = Field(default=None, ge=0, le=200)
    context_chars: int | None = Field(default=None, ge=0, le=100_000)
    thread_context_messages: int | None = Field(default=None, ge=1, le=300)
    thread_context_chars: int | None = Field(default=None, ge=500, le=100_000)
    proactive_debounce_seconds: float | None = Field(default=None, ge=0.0, le=300.0)
    proactive_cooldown_seconds: float | None = Field(default=None, ge=0.0, le=3600.0)
    proactive_confidence_threshold: float | None = Field(default=None, ge=0.0, le=1.0)
    memory_enabled: bool | None = None
    global_memory_auto_update: bool | None = None
    memory_update_interval: int | None = Field(default=None, ge=1, le=100)
    memory_max_chars: int | None = Field(default=None, ge=200, le=20_000)
    retention_days: int | None = Field(default=None, ge=0, le=365)

    @field_validator("http_proxy")
    @classmethod
    def _check_http_proxy(cls, value: str | None) -> str | None:
        return _validate_http_proxy(value)


class TestAiConnectionRequest(BaseModel):
    """Опциональные переопределения для проверки подключения (если не заданы — берутся сохранённые)."""

    base_url: str | None = None
    api_key: str | None = None
    http_proxy: str | None = None
    model: str | None = None

    @field_validator("http_proxy")
    @classmethod
    def _check_http_proxy(cls, value: str | None) -> str | None:
        return _validate_http_proxy(value)


class TestAiConnectionResponse(BaseModel):
    """Результат проверки подключения к LLM-шлюзу."""

    ok: bool
    model: str
    latency_ms: int
    reply: str | None
    error: str | None


class AiModelOption(BaseModel):
    """Модель, доступная на настроенном шлюзе."""

    id: str
    name: str
    context_length: int | None
    prompt_price_per_m: float | None
    completion_price_per_m: float | None


class AiModelsResponse(BaseModel):
    """Список моделей шлюза для диалога выбора в панели."""

    items: list[AiModelOption]
    error: str | None


class AiToolResponse(BaseModel):
    """Один инструмент агента и его состояние."""

    name: str
    title: str
    description: str
    enabled: bool
    admin_only: bool
    mutates: bool


class UpdateAiToolRequest(BaseModel):
    """Включение или выключение одного инструмента."""

    enabled: bool


class GlobalMemoryResponse(BaseModel):
    """Глобальная память агента."""

    content: str
    updated_at: datetime.datetime | None
    updated_by: str | None


class ChatMemoryResponse(BaseModel):
    """Память и статический контекст конкретного чата."""

    chat_id: str
    chat_title: str | None
    content: str
    static_context: str
    pending_messages: int
    updated_at: datetime.datetime | None
    updated_by: str | None


class AgentMemoriesResponse(BaseModel):
    """Глобальная память и список памяти по чатам."""

    global_memory: GlobalMemoryResponse
    chats: list[ChatMemoryResponse]


class UpdateMemoryRequest(BaseModel):
    """Обновление содержимого глобальной памяти."""

    content: str


class UpdateChatMemoryRequest(BaseModel):
    """Обновление динамической памяти и/или статического контекста чата."""

    content: str | None = None
    static_context: str | None = None


class ProactiveChatResponse(BaseModel):
    """Состояние проактивного режима, памяти и статического контекста чата."""

    chat_id: str
    chat_title: str | None
    chat_type: ChatType
    proactive_enabled: bool
    memory_content: str
    static_context: str
    memory_updated_at: datetime.datetime | None
    pending_messages: int


class UpdateProactiveChatRequest(BaseModel):
    """Переключение проактивного режима для чата."""

    enabled: bool
