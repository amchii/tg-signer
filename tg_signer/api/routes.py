import asyncio
import json
from datetime import date
from typing import Any, Literal

from croniter import CroniterBadCronError
from fastapi import APIRouter, Body, Depends, Query, Request, Response, status
from pyrogram import errors
from pyrogram.types import Object

from tg_signer import __version__
from tg_signer.automation.config_io import ConfigFormatError, dump_yaml
from tg_signer.automation.preview import preview_matches, trigger_status
from tg_signer.config import parse_chat_id_or_username
from tg_signer.core import UserSigner
from tg_signer.locks import LockUnavailableError
from tg_signer.services import (
    MAX_LOG_TAIL,
    MAX_RUN_LOG_TAIL,
    AccountCache,
    ChatSnapshot,
    ConfigKind,
    FolderSnapshot,
    clear_user_cache,
    delete_config,
    list_accounts,
    list_task_names,
    load_config,
    load_recent_chats,
    load_sign_records,
    load_user_infos,
    migrate_sign_records,
    preview_schedule,
    rename_config,
    save_config,
    validate_config,
    validate_resource_name,
)
from tg_signer.sign_record_store import SignRecordStore
from tg_signer.task_manager import (
    ManagedTask,
    TaskConflictError,
    TaskManager,
    TaskNotFoundError,
    TaskSpec,
    TaskStopTimeoutError,
)
from tg_signer.utils import get_now

from .schemas import (
    AccountListResponse,
    AccountRequest,
    ChatRefreshRequest,
    ConfigRenameRequest,
    ConfigResponse,
    ConfigSummary,
    ConfigValidationResponse,
    FolderRefreshRequest,
    HealthResponse,
    LoginVerification,
    LogResponse,
    PhoneLoginRequest,
    RulePreviewRequest,
    RunOnceRequest,
    ScheduleMessagesRequest,
    SendDiceRequest,
    SendTextRequest,
    SessionImportRequest,
    SignRecordResponse,
    TaskCreateRequest,
    TaskLogResponse,
    TaskResponse,
    UserResponse,
)
from .security import ApiError, require_api_token
from .settings import router as settings_router

health_router = APIRouter(prefix="/api/v1/health", tags=["health"])
api_router = APIRouter(
    prefix="/api/v1",
    dependencies=[Depends(require_api_token)],
)

api_router.include_router(settings_router)


def _settings(request: Request):
    return request.app.state.settings


def _manager(request: Request) -> TaskManager:
    return request.app.state.task_manager


def _jsonable(value: Any) -> Any:
    if value is None:
        return None
    return json.loads(json.dumps(value, default=Object.default, ensure_ascii=False))


def _task_response(task: ManagedTask) -> TaskResponse:
    data = task.to_dict()
    data["result"] = _jsonable(data["result"])
    return TaskResponse.model_validate(data)


def _service_error(exc: Exception) -> ApiError:
    if isinstance(exc, ConfigFormatError):
        return ApiError(422, "invalid_config", str(exc))
    if isinstance(exc, FileExistsError):
        return ApiError(409, "name_taken", "目标名称已有配置、目录或签到记录")
    if isinstance(exc, CroniterBadCronError):
        return ApiError(422, "invalid_schedule", "请检查签到时间或 Cron 表达式")
    if isinstance(exc, FileNotFoundError):
        return ApiError(404, "not_found", "请求的资源不存在")
    if isinstance(exc, (ValueError, TypeError, json.JSONDecodeError)):
        return ApiError(422, "invalid_data", "配置或请求参数无效，请检查输入")
    return ApiError(500, "service_error", "服务处理失败")


def _account(value: str | None, settings) -> str:
    try:
        name = validate_resource_name(value or settings.account)
    except ValueError as exc:
        raise _service_error(exc) from exc
    if settings.session_string and name != settings.account:
        raise ApiError(422, "fixed_account", "服务已绑定会话，无法切换账户")
    return name


def _chat_id(value: str):
    try:
        return parse_chat_id_or_username(value)
    except ValueError as exc:
        raise _service_error(exc) from exc


def _signer(request: Request, account: str | None, task_name: str = "api-action"):
    settings = _settings(request)
    name = _account(account, settings)
    return UserSigner(
        task_name=task_name,
        account=name,
        proxy=settings.proxy,
        session_dir=settings.session_dir,
        workdir=settings.workdir,
        session_string=request.app.state.runtime.session_for(name),
        in_memory=settings.in_memory,
        loop=asyncio.get_running_loop(),
        interactive=False,
    )


async def _with_timeout(awaitable, timeout: float):
    try:
        return await asyncio.wait_for(awaitable, timeout=timeout)
    except LockUnavailableError as exc:
        raise ApiError(
            409, "session_busy", "Telegram 会话正在使用，请先停止相关任务"
        ) from exc
    except asyncio.TimeoutError as exc:
        raise ApiError(504, "operation_timeout", "Telegram 操作执行超时") from exc


@health_router.get("/live", response_model=HealthResponse)
async def live() -> HealthResponse:
    return HealthResponse(status="ok", version=__version__)


@health_router.get("/ready", response_model=HealthResponse)
async def ready(request: Request, response: Response) -> HealthResponse:
    if not getattr(request.app.state, "ready", False):
        response.status_code = status.HTTP_503_SERVICE_UNAVAILABLE
        return HealthResponse(status="not_ready", version=__version__)
    return HealthResponse(status="ok", version=__version__)


def _account_cache(request: Request, name: str) -> AccountCache:
    settings = _settings(request)
    return AccountCache(
        settings.workdir,
        settings.session_dir,
        name,
        settings.in_memory,
        request.app.state.runtime.session_for(name),
    )


def _account_names(request: Request) -> list[str]:
    settings = _settings(request)
    if settings.session_string:
        return [_account(None, settings)]
    if settings.in_memory:
        return sorted(request.app.state.runtime.sessions, key=str.casefold)
    return list_accounts(settings.session_dir)


@api_router.get("/accounts", response_model=AccountListResponse)
async def accounts(request: Request):
    settings = _settings(request)
    names = _account_names(request)
    profiles = {
        name: profile
        for name in names
        if (profile := _account_cache(request, name).profile())
    }
    return AccountListResponse(
        default_account=_account(None, settings),
        fixed=bool(settings.session_string),
        in_memory=settings.in_memory or bool(settings.session_string),
        accounts=names,
        profiles=profiles,
    )


def _existing_account(request: Request, account: str | None) -> str:
    settings = _settings(request)
    name = _account(account, settings)
    if name not in _account_names(request):
        raise ApiError(404, "account_not_found", "未找到对应会话，请先登录账户")
    return name


def _require_mutable_account(request: Request):
    if _settings(request).session_string:
        raise ApiError(409, "fixed_account", "服务已绑定固定会话，无法更改账户")


async def _account_operation(request: Request, operation, *, wait: int = 0):
    try:
        return await _with_timeout(operation, _settings(request).request_timeout + wait)
    except errors.FloodWait as exc:
        raise ApiError(429, "flood_wait", f"请在 {exc.value} 秒后重试") from exc
    except errors.PhoneNumberInvalid as exc:
        raise ApiError(422, "invalid_phone", "请检查手机号和国际区号") from exc
    except errors.PhoneCodeExpired as exc:
        raise ApiError(410, "login_expired", "验证码已过期，请重新登录") from exc
    except errors.Unauthorized as exc:
        raise ApiError(409, "login_required", "会话已失效，请重新登录") from exc
    except (errors.RPCError, OSError) as exc:
        raise ApiError(
            502, "account_error", "Telegram 操作失败，请检查对话、访问权限或网络"
        ) from exc


@api_router.post("/accounts/login")
async def login(request: Request, payload: PhoneLoginRequest | SessionImportRequest):
    _require_mutable_account(request)
    settings = _settings(request)
    if not payload.replace and payload.account in _account_names(request):
        raise ApiError(409, "account_exists", "该账户已存在，请选择重新登录")
    worker = UserSigner(
        account=payload.account,
        workdir=settings.workdir,
        session_dir=settings.session_dir,
        proxy=settings.proxy,
        in_memory=settings.in_memory,
        interactive=False,
        session_string=payload.session_string.get_secret_value()
        if isinstance(payload, SessionImportRequest)
        else None,
        fresh_session=True,
    )
    phone = payload.phone if isinstance(payload, PhoneLoginRequest) else None
    return await _account_operation(
        request, request.app.state.logins.start(worker, payload.replace, phone)
    )


@api_router.post("/accounts/login/{login_id}")
async def verify_login(request: Request, login_id: str, payload: LoginVerification):
    return await _account_operation(
        request,
        request.app.state.logins.verify(login_id, payload.value.get_secret_value()),
    )


@api_router.delete("/accounts/login/{login_id}", status_code=204)
async def cancel_login(request: Request, login_id: str):
    await request.app.state.logins.cancel(login_id)


@api_router.post("/accounts/check")
async def check_account(request: Request, payload: AccountRequest):
    worker = _signer(request, _existing_account(request, payload.account))
    return await _account_operation(request, worker.check_account())


@api_router.post("/accounts/logout", status_code=204)
async def logout(request: Request, payload: AccountRequest):
    _require_mutable_account(request)
    worker = _signer(request, _existing_account(request, payload.account))
    await _account_operation(request, request.app.state.logins.logout(worker))


@api_router.get("/folders", response_model=FolderSnapshot)
async def folders(request: Request, account: str | None = None):
    name = _existing_account(request, account)
    return _account_cache(request, name).read()


@api_router.post("/folders/refresh", response_model=FolderSnapshot)
async def refresh_folders(request: Request, payload: FolderRefreshRequest):
    name = _existing_account(request, payload.account)
    try:
        worker = _signer(request, name)
        _, snapshot = await _with_timeout(
            worker.refresh_folders(), _settings(request).request_timeout
        )
        return snapshot
    except (errors.RPCError, OSError) as exc:
        raise ApiError(
            502, "folder_error", "无法从 Telegram 获取 Folder，请稍后重试"
        ) from exc


@api_router.get("/chats", response_model=ChatSnapshot)
async def recent_chats(request: Request, account: str | None = None):
    name = _existing_account(request, account)
    cache = _account_cache(request, name)
    profile = cache.profile()
    if profile is None:
        return ChatSnapshot()
    return load_recent_chats(cache.workdir / "users" / str(profile.user_id))


@api_router.post("/chats/refresh", response_model=list[dict[str, Any]])
async def refresh_chats(request: Request, payload: ChatRefreshRequest):
    worker = _signer(request, _existing_account(request, payload.account))
    chats = await _account_operation(
        request, worker.refresh_chats(payload.num_of_dialogs, payload.folder)
    )
    return _jsonable(chats)


@api_router.get("/configs/{kind}", response_model=list[ConfigSummary])
async def list_configs(kind: ConfigKind, request: Request):
    settings = _settings(request)
    try:
        names = list_task_names(kind, settings.workdir)
    except Exception as exc:  # noqa: BLE001
        raise _service_error(exc)
    return [ConfigSummary(kind=kind, name=name) for name in names]


@api_router.get("/configs/{kind}/{name}", response_model=ConfigResponse)
async def get_config(kind: ConfigKind, name: str, request: Request):
    try:
        entry = load_config(kind, name, _settings(request).workdir)
    except Exception as exc:  # noqa: BLE001
        raise _service_error(exc)
    return ConfigResponse(
        kind=kind,
        name=entry.name,
        payload=entry.payload,
        yaml_source=entry.yaml_source,
        updated_from_old=entry.updated_from_old,
    )


@api_router.put("/configs/{kind}/{name}", response_model=ConfigResponse)
async def put_config(
    kind: ConfigKind,
    name: str,
    request: Request,
    payload: dict[str, Any] | str = Body(),
    restart: bool = False,
):
    manager = _manager(request)
    try:
        name = validate_resource_name(name)
        if restart:
            validate_config(kind, payload)
        async with manager.config_update(kind, name, restart=restart):
            entry = save_config(kind, name, payload, _settings(request).workdir)
    except TaskConflictError as exc:
        raise ApiError(409, "config_in_use", str(exc)) from exc
    except TaskStopTimeoutError as exc:
        raise ApiError(504, "task_stop_timeout", str(exc)) from exc
    except Exception as exc:  # noqa: BLE001
        raise _service_error(exc)
    return ConfigResponse(
        kind=kind,
        name=entry.name,
        payload=entry.payload,
        yaml_source=entry.yaml_source,
        updated_from_old=False,
    )


@api_router.post("/configs/{kind}/{name}/rename", status_code=204)
async def rename_task_config(
    kind: ConfigKind, name: str, payload: ConfigRenameRequest, request: Request
):
    manager = _manager(request)
    if await manager.has_active_config(
        kind, name.strip()
    ) or await manager.has_active_config(kind, payload.name):
        raise ApiError(409, "config_in_use", "请先停止使用此配置的任务")
    try:
        rename_config(kind, name, payload.name, _settings(request).workdir)
    except (OSError, ValueError) as exc:
        raise _service_error(exc) from exc


@api_router.delete("/configs/{kind}/{name}", status_code=204)
async def remove_config(kind: ConfigKind, name: str, request: Request) -> Response:
    manager = _manager(request)
    if await manager.has_active_config(kind, name.strip()):
        raise ApiError(409, "config_in_use", "运行中的任务不能删除配置")
    try:
        delete_config(kind, name, _settings(request).workdir)
    except Exception as exc:  # noqa: BLE001
        raise _service_error(exc)
    return Response(status_code=204)


@api_router.post(
    "/configs/{kind}/{name}/validate",
    response_model=ConfigValidationResponse,
)
async def validate_config_payload(
    kind: ConfigKind,
    name: str,
    payload: dict[str, Any] | str = Body(),
    yaml: bool = False,
):
    try:
        validate_resource_name(name)
        cfg = validate_config(kind, payload)
        source = dump_yaml(cfg.to_jsonable()) if yaml and kind == "automation" else None
    except Exception as exc:  # noqa: BLE001
        raise _service_error(exc)
    return ConfigValidationResponse(payload=cfg.to_jsonable(), yaml_source=source)


@api_router.post("/rules/{kind}/preview")
async def preview_rules(
    kind: Literal["monitor", "automation"], payload: RulePreviewRequest
):
    try:
        config = validate_config(kind, payload.config)
        return preview_matches(config, **payload.model_dump(exclude={"config"}))
    except (ValueError, TypeError, CroniterBadCronError) as exc:
        raise _service_error(exc) from exc


@api_router.get("/configs/automation/{name}/triggers")
async def automation_triggers(name: str, request: Request):
    try:
        entry = load_config("automation", name, _settings(request).workdir)
        return trigger_status(entry.cfg, entry.path.parent)
    except (OSError, ValueError) as exc:
        raise _service_error(exc) from exc


@api_router.get("/users", response_model=list[UserResponse])
async def users(request: Request):
    return [
        UserResponse(
            user_id=user.user_id,
            data=user.data,
            latest_chats=user.latest_chats,
        )
        for user in load_user_infos(_settings(request).workdir)
    ]


@api_router.get("/users/{user_id}/chats", response_model=list[dict[str, Any]])
async def user_chats(user_id: str, request: Request):
    try:
        safe_user_id = validate_resource_name(user_id)
    except ValueError as exc:
        raise _service_error(exc) from exc
    for user in load_user_infos(_settings(request).workdir):
        if user.user_id == safe_user_id:
            return user.latest_chats
    raise ApiError(404, "user_not_found", f"用户不存在: {safe_user_id}")


@api_router.delete("/users/{user_id}/cache", status_code=204)
async def remove_user_cache(user_id: str, request: Request):
    try:
        clear_user_cache(_settings(request).workdir, user_id)
    except (OSError, ValueError) as exc:
        raise _service_error(exc) from exc


@api_router.get("/sign-records/stats")
async def sign_stats(request: Request, today_only: bool = False):
    store = SignRecordStore(_settings(request).workdir)
    today = get_now().date().isoformat()
    return {"today": today, "days": store.daily_stats(today if today_only else None)}


@api_router.post("/sign-records/migrate")
async def migrate_sign_history(
    request: Request, legacy_user_id: int | None = Query(None, gt=0)
):
    return migrate_sign_records(
        _settings(request).workdir, str(legacy_user_id) if legacy_user_id else None
    )


@api_router.delete("/sign-records")
async def clear_old_records(request: Request, before: date):
    return SignRecordStore(_settings(request).workdir).clear_before(before.isoformat())


@api_router.delete("/task-history")
async def clear_task_history(request: Request):
    return {"removed": await _manager(request).clear_history()}


@api_router.get("/sign-records", response_model=list[SignRecordResponse])
async def sign_records(
    request: Request,
    task_name: str | None = None,
    user_id: str | None = None,
):
    records = load_sign_records(_settings(request).workdir)
    return [
        SignRecordResponse(
            task=record.task,
            user_id=record.user_id,
            records=record.records,
            source=record.source,
        )
        for record in records
        if (task_name is None or record.task == task_name)
        and (user_id is None or record.user_id == user_id)
    ]


@api_router.get("/logs", response_model=list[str])
async def logs(request: Request):
    return list(request.app.state.logs)


@api_router.get("/logs/{log_name}", response_model=LogResponse)
async def log_lines(
    log_name: str,
    request: Request,
    tail: int = Query(default=200, ge=1, le=MAX_LOG_TAIL),
):
    log = request.app.state.logs.get(log_name)
    if log is None:
        raise ApiError(404, "not_found", "日志不存在")
    return LogResponse(name=log.name, lines=log.tail(tail))


@api_router.get("/tasks", response_model=list[TaskResponse])
async def tasks(request: Request):
    return [_task_response(task) for task in await _manager(request).list()]


@api_router.post("/tasks", response_model=TaskResponse, status_code=201)
async def start_task(payload: TaskCreateRequest, request: Request):
    settings = _settings(request)
    account = _account(payload.account, settings)
    try:
        load_config(payload.kind, payload.task_name, settings.workdir)
    except Exception as exc:  # noqa: BLE001
        raise _service_error(exc) from exc
    try:
        task = await _manager(request).start(
            TaskSpec(
                kind=payload.kind,
                mode="persistent",
                task_name=payload.task_name,
                account=account,
                num_of_dialogs=payload.num_of_dialogs,
                folder=payload.folder,
            )
        )
    except TaskConflictError as exc:
        raise ApiError(409, "task_conflict", str(exc))
    return _task_response(task)


async def _get_task(request: Request, task_id: str) -> ManagedTask:
    try:
        return await _manager(request).get(task_id)
    except TaskNotFoundError:
        raise ApiError(404, "task_not_found", f"任务不存在: {task_id}")


@api_router.get("/tasks/{task_id}", response_model=TaskResponse)
async def get_task(task_id: str, request: Request):
    return _task_response(await _get_task(request, task_id))


@api_router.get("/tasks/{task_id}/logs", response_model=TaskLogResponse)
async def task_logs(
    task_id: str,
    request: Request,
    tail: int = Query(default=MAX_RUN_LOG_TAIL, ge=1, le=MAX_RUN_LOG_TAIL),
):
    task = await _get_task(request, task_id)
    return TaskLogResponse(
        task_id=task.id, status=task.status, lines=task.log.tail(tail)
    )


async def _control_task(request: Request, task_id: str, action: str):
    manager = _manager(request)
    try:
        if action == "resume":
            task = await manager.resume(task_id)
        elif action == "restart":
            task = await manager.restart(task_id)
        elif action == "retry-failed":
            task = await manager.retry_failed(task_id)
        elif action == "pause":
            task = await manager.stop(task_id, pause=True)
        else:
            task = await manager.stop(task_id)
        return _task_response(task)
    except TaskNotFoundError:
        raise ApiError(404, "task_not_found", f"任务不存在: {task_id}")
    except TaskConflictError as exc:
        raise ApiError(409, "task_conflict", str(exc)) from exc
    except TaskStopTimeoutError as exc:
        raise ApiError(504, "task_stop_timeout", str(exc)) from exc


@api_router.post("/tasks/{task_id}/stop", response_model=TaskResponse)
async def stop_task(task_id: str, request: Request):
    return await _control_task(request, task_id, "stop")


@api_router.post("/tasks/{task_id}/pause", response_model=TaskResponse)
async def pause_task(task_id: str, request: Request):
    return await _control_task(request, task_id, "pause")


@api_router.post("/tasks/{task_id}/resume", response_model=TaskResponse)
async def resume_task(task_id: str, request: Request):
    return await _control_task(request, task_id, "resume")


@api_router.post("/tasks/{task_id}/restart", response_model=TaskResponse)
async def restart_task(task_id: str, request: Request):
    return await _control_task(request, task_id, "restart")


@api_router.post(
    "/tasks/{task_id}/retry-failed", response_model=TaskResponse, status_code=202
)
async def retry_failed_task(task_id: str, request: Request):
    return await _control_task(request, task_id, "retry-failed")


@api_router.post(
    "/actions/run-once",
    response_model=TaskResponse,
    status_code=202,
)
async def run_once(payload: RunOnceRequest, request: Request):
    settings = _settings(request)
    try:
        load_config("signer", payload.task_name, settings.workdir)
        task = await _manager(request).start(
            TaskSpec(
                kind="signer",
                mode="one_shot",
                task_name=payload.task_name,
                account=_account(payload.account, settings),
                num_of_dialogs=payload.num_of_dialogs,
                folder=payload.folder,
            )
        )
    except TaskConflictError as exc:
        raise ApiError(409, "task_conflict", str(exc))
    except ApiError:
        raise
    except Exception as exc:  # noqa: BLE001
        raise _service_error(exc)
    return _task_response(task)


@api_router.get("/actions/preview-schedule")
async def schedule_preview(expression: str, daily: bool = False):
    try:
        return preview_schedule(expression, daily=daily)
    except (ValueError, KeyError, OverflowError) as exc:
        raise ApiError(
            422, "invalid_schedule", "请检查时间或 Cron 表达式，无法计算下次执行时间"
        ) from exc


@api_router.post("/actions/send-text")
async def send_text(payload: SendTextRequest, request: Request):
    worker = _signer(request, payload.account)
    message = await _account_operation(
        request,
        worker.send_text(
            payload.chat_id,
            payload.text,
            payload.delete_after,
            message_thread_id=payload.message_thread_id,
        ),
        wait=payload.delete_after or 0,
    )
    return {"message": _jsonable(message)}


@api_router.post("/actions/send-dice")
async def send_dice(payload: SendDiceRequest, request: Request):
    worker = _signer(request, payload.account)
    message = await _account_operation(
        request,
        worker.send_dice_cli(
            payload.chat_id,
            payload.emoji,
            payload.delete_after,
            message_thread_id=payload.message_thread_id,
        ),
        wait=payload.delete_after or 0,
    )
    return {"message": _jsonable(message)}


@api_router.get("/actions/topics")
async def topics(
    request: Request,
    chat_id: str,
    account: str | None = None,
    limit: int = Query(default=20, ge=1, le=200),
):
    worker = _signer(request, account)
    result = await _account_operation(
        request, worker.fetch_topics(_chat_id(chat_id), limit=limit)
    )
    return {"topics": _jsonable(result)}


@api_router.get("/actions/members")
async def members(
    request: Request,
    chat_id: str,
    account: str | None = None,
    query: str = "",
    admin: bool = False,
    limit: int = Query(default=10, ge=1, le=200),
):
    worker = _signer(request, account)
    result = await _account_operation(
        request,
        worker.list_members(
            _chat_id(chat_id),
            query,
            admin=admin,
            limit=limit,
        ),
    )
    return {"members": _jsonable(result)}


@api_router.post("/actions/schedule-messages")
async def schedule_messages(payload: ScheduleMessagesRequest, request: Request):
    settings = _settings(request)
    try:
        preview_schedule(payload.crontab)
    except (ValueError, KeyError, OverflowError) as exc:
        raise ApiError(
            422, "invalid_schedule", "无法计算定时消息发送时间，请检查 Cron 表达式"
        ) from exc
    if payload.next_times > settings.sync_schedule_limit:
        try:
            task = await _manager(request).start(
                TaskSpec(
                    kind="signer",
                    mode="one_shot",
                    task_name="schedule-messages",
                    account=_account(payload.account, settings),
                    options={
                        "action": "schedule_messages",
                        "payload": payload.model_dump(),
                    },
                )
            )
        except TaskConflictError as exc:
            raise ApiError(409, "task_conflict", str(exc))
        return Response(
            content=_task_response(task).model_dump_json(),
            status_code=202,
            media_type="application/json",
        )
    worker = _signer(request, payload.account)
    result = await _account_operation(
        request,
        worker.schedule_messages(
            payload.chat_id,
            payload.text,
            payload.crontab,
            payload.next_times,
            payload.random_seconds,
            message_thread_id=payload.message_thread_id,
        ),
    )
    return {"scheduled": result}


@api_router.get("/actions/scheduled-messages")
async def scheduled_messages(
    request: Request,
    chat_id: str,
    account: str | None = None,
):
    worker = _signer(request, account)
    result = await _account_operation(
        request,
        worker.get_schedule_messages(_chat_id(chat_id)),
    )
    return {"messages": _jsonable(result)}
