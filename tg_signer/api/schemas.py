from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, SecretStr, field_validator

from tg_signer.config import parse_chat_id_or_username
from tg_signer.core import DICE_EMOJIS
from tg_signer.services import AccountProfile, ConfigKind, validate_resource_name
from tg_signer.task_manager import TaskKind, TaskMode, TaskStatus


class ApiModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


def _normalize_folder(value: str | None) -> str | None:
    """规范化 Folder 选择器（名称或 ID）。

    Folder 名称允许空格等普通字符，因此不复用文件资源名校验，只做空白与空字符
    级别的防御；选择器最终由 ``core._select_chat_folder`` 解析。
    """
    if value is None:
        return None
    normalized = value.strip()
    if not normalized:
        raise ValueError("folder 不能为空字符串")
    if "\x00" in normalized:
        raise ValueError("folder 不能包含空字符")
    return normalized


class ErrorDetail(ApiModel):
    code: str
    message: str


class ErrorResponse(ApiModel):
    error: ErrorDetail


class HealthResponse(ApiModel):
    status: Literal["ok", "not_ready"]
    version: str


class AccountListResponse(ApiModel):
    default_account: str
    fixed: bool
    in_memory: bool
    accounts: list[str]
    profiles: dict[str, AccountProfile] = Field(default_factory=dict)


class AccountRequest(ApiModel):
    account: str

    _account = field_validator("account")(validate_resource_name)


class PhoneLoginRequest(AccountRequest):
    phone: str = Field(min_length=1)
    replace: bool = False


class SessionImportRequest(AccountRequest):
    session_string: SecretStr = Field(min_length=1)
    replace: bool = False


class LoginVerification(ApiModel):
    value: SecretStr = Field(min_length=1)


class FolderRefreshRequest(ApiModel):
    account: str | None = None


class ChatRefreshRequest(FolderRefreshRequest):
    num_of_dialogs: int = Field(default=50, ge=1, le=1_000)
    folder: str | None = None

    _folder = field_validator("folder")(_normalize_folder)


class ConfigSummary(ApiModel):
    kind: ConfigKind
    name: str


class ConfigResponse(ConfigSummary):
    payload: dict[str, Any]
    updated_from_old: bool = False
    yaml_source: str | None = None


class ConfigRenameRequest(ApiModel):
    name: str

    _name = field_validator("name")(validate_resource_name)


class ConfigValidationResponse(ApiModel):
    valid: bool = True
    payload: dict[str, Any]
    yaml_source: str | None = None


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


class TaskLogResponse(ApiModel):
    task_id: str
    status: TaskStatus
    lines: list[str]


class TaskCreateRequest(ApiModel):
    kind: TaskKind
    task_name: str
    account: str | None = None
    num_of_dialogs: int = Field(default=20, ge=1, le=1_000)
    folder: str | None = None

    @field_validator("task_name")
    @classmethod
    def validate_task_name(cls, value: str) -> str:
        return validate_resource_name(value)

    @field_validator("account")
    @classmethod
    def validate_account(cls, value: str | None) -> str | None:
        return validate_resource_name(value) if value is not None else None

    @field_validator("folder")
    @classmethod
    def validate_folder(cls, value: str | None) -> str | None:
        return _normalize_folder(value)


class TaskResponse(ApiModel):
    id: str
    kind: TaskKind
    mode: TaskMode
    task_name: str
    account: str
    num_of_dialogs: int
    folder: str | None = None
    status: TaskStatus
    started_at: datetime
    finished_at: datetime | None = None
    next_run_at: datetime | None = None
    can_retry: bool = False
    result: Any = None
    error: str | None = None
    warning: str | None = None


class RunOnceRequest(ApiModel):
    task_name: str
    account: str | None = None
    num_of_dialogs: int = Field(default=50, ge=1, le=1_000)
    folder: str | None = None

    @field_validator("task_name")
    @classmethod
    def validate_task_name(cls, value: str) -> str:
        return validate_resource_name(value)

    @field_validator("account")
    @classmethod
    def validate_account(cls, value: str | None) -> str | None:
        return validate_resource_name(value) if value is not None else None

    @field_validator("folder")
    @classmethod
    def validate_folder(cls, value: str | None) -> str | None:
        return _normalize_folder(value)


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


class RulePreviewRequest(ApiModel):
    config: dict[str, Any] | str
    chat_id: int | str
    text: str
    sender: int | str | None = None
    is_self: bool = False
    is_sender_chat: bool = False
    reply_to_me: bool = False
    reply_to_message_id: int | None = None

    _chat = field_validator("chat_id")(parse_chat_id_or_username)
