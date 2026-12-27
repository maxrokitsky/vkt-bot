from __future__ import annotations

import datetime
import uuid

from pydantic import BaseModel, Field

from vkt_bot.core.models.reminder import ReminderDeliveryMode, ReminderStatus


class ReminderUserRef(BaseModel):
    id: str
    display_name: str
    photo_url: str | None = None


class ReminderRoleRef(BaseModel):
    id: str
    name: str


class ReminderResponse(BaseModel):
    id: int
    chat_id: str
    chat_title: str
    parent_chat_id: str | None = None
    source_msg_id: str | None = None
    created_by: str
    creator: ReminderUserRef
    mention_user_ids: list[str]
    mentions: list[ReminderUserRef]
    mention_role_ids: list[str]
    mention_roles: list[ReminderRoleRef]
    text: str | None = None
    context_summary: str | None = None
    remind_at: datetime.datetime
    recurrence_cron: str | None = None
    recurrence_label: str | None = None
    recurrence_end_at: datetime.datetime | None = None
    delivery_mode: ReminderDeliveryMode
    status: ReminderStatus
    run_count: int
    attempts: int
    max_attempts: int
    last_sent_at: datetime.datetime | None = None
    last_sent_msg_id: str | None = None
    last_sent_text: str | None = None
    last_agent_session_id: uuid.UUID | None = None
    error: str | None = None
    created_at: datetime.datetime
    updated_at: datetime.datetime
    cancelled_at: datetime.datetime | None = None
    cancelled_by: str | None = None
    can_manage: bool = False


class ReminderCounts(BaseModel):
    pending: int = 0
    processing: int = 0
    paused: int = 0
    sent: int = 0
    failed: int = 0
    cancelled: int = 0
    total: int = 0


class ReminderListResponse(BaseModel):
    items: list[ReminderResponse]
    total: int
    counts: ReminderCounts
    timezone: str


class ReminderCreateRequest(BaseModel):
    chat_id: str = Field(..., min_length=1, max_length=128)
    text: str | None = Field(default=None, max_length=2000)
    remind_at: datetime.datetime | None = None
    mention_user_ids: list[str] = Field(default_factory=list)
    mention_role_ids: list[str] = Field(default_factory=list)
    context_summary: str | None = Field(default=None, max_length=2000)
    recurrence_cron: str | None = Field(default=None, max_length=64)
    recurrence_label: str | None = Field(default=None, max_length=128)
    recurrence_end_at: datetime.datetime | None = None
    delivery_mode: ReminderDeliveryMode = ReminderDeliveryMode.AGENT


class ReminderUpdateRequest(BaseModel):
    text: str | None = Field(default=None, max_length=2000)
    remind_at: datetime.datetime | None = None
    mention_user_ids: list[str] | None = None
    mention_role_ids: list[str] | None = None
    recurrence_cron: str | None = Field(default=None, max_length=64)
    clear_recurrence: bool = False
    recurrence_label: str | None = Field(default=None, max_length=128)
    recurrence_end_at: datetime.datetime | None = None
    clear_recurrence_end_at: bool = False
    delivery_mode: ReminderDeliveryMode | None = None
