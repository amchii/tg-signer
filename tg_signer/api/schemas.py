from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

from tg_signer.config import parse_chat_id_or_username
from tg_signer.core import DICE_EMOJIS
from tg_signer.services import ConfigKind, validate_resource_name
from tg_signer.task_manager import TaskKind, TaskMode, TaskStatus


class ApiModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


class ErrorDetail(ApiModel):
    code: str
    message: str


class ErrorResponse(ApiModel):
    error: ErrorDetail


class HealthResponse(ApiModel):
    status: Literal["ok", "not_ready"]
    version: str


class ConfigSummary(ApiModel):
    kind: ConfigKind
    name: str


class ConfigResponse(ConfigSummary):
    payload: dict[str, Any]
    updated_from_old: bool = False


class ConfigValidationResponse(ApiModel):
    valid: bool = True
    payload: dict[str, Any]


class UserResponse(ApiModel):
    user_id: str
    data: dict[str, Any]
    latest_chats: list[dict[str, Any]]


class SignRecordResponse(ApiModel):
    task: str
    user_id: str | None
    records: list[tuple[str, str]]
    source: Literal["sqlite", "json"]


class LogResponse(ApiModel):
    name: str
    lines: list[str]


class TaskCreateRequest(ApiModel):
    kind: TaskKind
    task_name: str
    account: str | None = None
    num_of_dialogs: int = Field(default=20, ge=1, le=1_000)

    @field_validator("task_name")
    @classmethod
    def validate_task_name(cls, value: str) -> str:
        return validate_resource_name(value)

    @field_validator("account")
    @classmethod
    def validate_account(cls, value: str | None) -> str | None:
        return validate_resource_name(value) if value is not None else None


class TaskResponse(ApiModel):
    id: str
    kind: TaskKind
    mode: TaskMode
    task_name: str
    account: str
    num_of_dialogs: int
    status: TaskStatus
    started_at: datetime
    finished_at: datetime | None = None
    result: Any = None
    error: str | None = None


class RunOnceRequest(ApiModel):
    task_name: str
    account: str | None = None
    num_of_dialogs: int = Field(default=50, ge=1, le=1_000)

    @field_validator("task_name")
    @classmethod
    def validate_task_name(cls, value: str) -> str:
        return validate_resource_name(value)

    @field_validator("account")
    @classmethod
    def validate_account(cls, value: str | None) -> str | None:
        return validate_resource_name(value) if value is not None else None


class ChatTarget(ApiModel):
    chat_id: int | str

    @field_validator("chat_id", mode="before")
    @classmethod
    def validate_chat_id(cls, value: Any) -> int | str:
        return parse_chat_id_or_username(value)

    @field_validator("account", check_fields=False)
    @classmethod
    def validate_account(cls, value: str | None) -> str | None:
        return validate_resource_name(value) if value is not None else None


class SendTextRequest(ChatTarget):
    text: str = Field(min_length=1)
    account: str | None = None
    delete_after: int | None = Field(default=None, ge=0)
    message_thread_id: int | None = None


class SendDiceRequest(ChatTarget):
    emoji: str = "🎲"
    account: str | None = None
    delete_after: int | None = Field(default=None, ge=0)
    message_thread_id: int | None = None

    @field_validator("emoji")
    @classmethod
    def validate_emoji(cls, value: str) -> str:
        value = value.strip()
        if value not in DICE_EMOJIS:
            raise ValueError(f"emoji 必须是以下之一: {', '.join(DICE_EMOJIS)}")
        return value


class ScheduleMessagesRequest(ChatTarget):
    text: str = Field(min_length=1)
    crontab: str = Field(min_length=1)
    account: str | None = None
    next_times: int = Field(default=1, ge=1, le=1_000)
    random_seconds: int = Field(default=0, ge=0)
    message_thread_id: int | None = None
