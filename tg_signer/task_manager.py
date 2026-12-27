import asyncio
import logging
import sqlite3
from contextlib import asynccontextmanager
from dataclasses import dataclass, field, replace
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Awaitable, Callable, Literal
from uuid import uuid4

from .core import SignResult, WorkerError
from .locks import LockUnavailableError
from .services import (
    MAX_RUN_LOG_TAIL,
    RunLog,
    SignLog,
    TaskHistoryStore,
    TaskLog,
    validate_resource_name,
)

TaskKind = Literal["signer", "monitor", "automation"]
TaskMode = Literal["one_shot", "persistent"]
TaskStatus = Literal[
    "starting",
    "running",
    "paused",
    "stopping",
    "completed",
    "stopped",
    "failed",
]
TERMINAL_STATUSES: set[TaskStatus] = {"completed", "stopped", "failed"}
STATUS_MESSAGES = {
    "starting": "正在启动任务",
    "running": "任务运行中",
    "paused": "任务已暂停",
    "stopping": "正在停止任务",
    "completed": "任务已完成",
    "stopped": "任务已停止",
    "failed": "任务执行失败",
}

logger = logging.getLogger("tg-signer")


class TaskConflictError(RuntimeError):
    pass


class TaskNotFoundError(KeyError):
    pass


class TaskStopTimeoutError(TimeoutError):
    pass


@dataclass(frozen=True)
class TaskSpec:
    kind: TaskKind
    mode: TaskMode
    task_name: str
    account: str
    num_of_dialogs: int = 20
    folder: str | None = None
    options: dict[str, Any] = field(default_factory=dict)
    on_folder_warning: Callable[[str], None] | None = field(
        default=None, repr=False, compare=False
    )
    on_progress: Callable[[str, str], None] | None = field(
        default=None, repr=False, compare=False
    )
    on_login: Callable[[int], None] | None = field(
        default=None, repr=False, compare=False
    )
    on_schedule: Callable[[datetime | None], None] | None = field(
        default=None, repr=False, compare=False
    )
    on_result: Callable[[SignResult], None] | None = field(
        default=None, repr=False, compare=False
    )
    on_retry_ready: Callable[[asyncio.Event | None], None] | None = field(
        default=None, repr=False, compare=False
    )
    restored: bool = False

    @property
    def active_key(self) -> tuple[TaskKind, str, str]:
        return self.kind, self.account, self.task_name

    def parameters(self) -> dict[str, Any]:
        return {
            "kind": self.kind,
            "task_name": self.task_name,
            "account": self.account,
            "num_of_dialogs": self.num_of_dialogs,
            "folder": self.folder,
        }


@dataclass
class ManagedTask:
    id: str
    spec: TaskSpec
    status: TaskStatus
    stop_event: asyncio.Event
    started_at: datetime
    user_id: int | None = None
    asyncio_task: asyncio.Task[Any] | None = None
    finished_at: datetime | None = None
    result: Any = None
    error: str | None = None
    warning: str | None = None
    log: RunLog = field(default_factory=RunLog, repr=False)
    pause_requested: bool = False
    next_run_at: datetime | None = None
    failed_targets: list[tuple[int, int | str, int | None]] = field(
        default_factory=list
    )
    retry_event: asyncio.Event | None = field(default=None, repr=False)
    sign_summary: dict | None = None

    @property
    def can_retry(self) -> bool:
        return bool(self.failed_targets) and (
            not self.active
            or (
                self.status == "running"
                and self.retry_event is not None
                and not self.retry_event.is_set()
            )
        )

    def set_retry_event(self, event: asyncio.Event | None) -> None:
        self.retry_event = event

    def set_schedule(self, value: datetime | None) -> None:
        self.next_run_at = value

    def record_sign(self, value: SignResult) -> None:
        self.failed_targets = value.failed_targets
        self.result = self.sign_summary = value.to_dict()

    def set_warning(self, message: str) -> None:
        self.warning = message

    @property
    def active(self) -> bool:
        return self.status not in TERMINAL_STATUSES

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            **self.spec.parameters(),
            "mode": self.spec.mode,
            "status": self.status,
            "started_at": self.started_at,
            "finished_at": self.finished_at,
            "next_run_at": self.next_run_at,
            "can_retry": self.can_retry,
            "result": self.result,
            "error": self.error,
            "warning": self.warning,
        }

    @classmethod
    def from_history(cls, data: dict[str, Any]) -> "ManagedTask":
        return cls(
            id=data["id"],
            spec=TaskSpec(
                kind=data["kind"],
                mode=data["mode"],
                task_name=data["task_name"],
                account=data["account"],
                num_of_dialogs=data["num_of_dialogs"],
                folder=data["folder"],
            ),
            status=data["status"],
            stop_event=asyncio.Event(),
            started_at=datetime.fromisoformat(data["started_at"]),
            finished_at=datetime.fromisoformat(data["finished_at"]),
            result=data["result"],
            sign_summary=data["result"],
            user_id=data.get("user_id"),
            failed_targets=data.get("failed_targets", []),
            error=data["error"],
            warning=data["warning"],
            log=RunLog(data["lines"]),
        )


TaskRunner = Callable[[TaskSpec, asyncio.Event], Awaitable[Any]]


class TaskManager:
    def __init__(
        self,
        runner: TaskRunner,
        *,
        stop_timeout: float = 10.0,
        cancel_timeout: float | None = None,
        retention: timedelta | None = None,
        max_terminal_tasks: int = 200,
        history: TaskHistoryStore | None = None,
    ) -> None:
        self._runner = runner
        self._stop_timeout = stop_timeout
        self._cancel_timeout = (
            stop_timeout if cancel_timeout is None else cancel_timeout
        )
        self._retention = retention
        self._max_terminal_tasks = max_terminal_tasks
        self._history = history
        self._active_dirty = False
        self._history_writes: set[asyncio.Future[None]] = set()
        self._tasks: dict[str, ManagedTask] = {}
        if history is not None:
            for data in history.recent(max_terminal_tasks):
                self._tasks[data["id"]] = ManagedTask.from_history(data)
        self._active_keys: dict[tuple[TaskKind, str, str], str] = {}
        self._lock = asyncio.Lock()
        self._shutting_down = False
        self.task_log = TaskLog()

    def _record_status(self, task: ManagedTask) -> None:
        self.task_log.record(task.id, task.spec.kind, task.spec.mode, task.status)
        if task.status == "failed":
            task.log.record("ERROR", task.error or STATUS_MESSAGES[task.status])
        else:
            task.log.record("INFO", STATUS_MESSAGES[task.status])

    def _save_active(self, changed: ManagedTask | None = None) -> None:
        if self._history is None:
            return
        tasks = []
        for task in self._tasks.values():
            if task.spec.mode != "persistent":
                continue
            data = {**task.spec.parameters(), "user_id": task.user_id}
            if task.status == "paused" or task.pause_requested:
                tasks.append({**data, "paused": True})
            elif task.status in {"starting", "running"} and task.user_id is not None:
                tasks.append(data)
        try:
            self._history.save_active(tasks)
            self._active_dirty = False
        except OSError:
            self._active_dirty = True
            message = (
                "无法更新自动恢复列表，重启后可能遗漏运行中的任务或恢复已停止的任务"
            )
            logger.exception(message)
            if changed is not None:
                changed.set_warning(message)
                changed.log.record("WARNING", message)

    def _bind_user(self, task: ManagedTask, user_id: int) -> None:
        if task.user_id is not None:
            if task.user_id != user_id:
                raise WorkerError(
                    "Telegram 用户与原任务不一致，已取消自动恢复，请核对账户"
                )
            return
        task.user_id = user_id
        if (
            task.spec.mode == "persistent"
            and not self._shutting_down
            and not task.stop_event.is_set()
        ):
            self._save_active(task)

    async def restore(self) -> None:
        if self._history is None:
            return
        for params in self._history.active():
            try:
                spec = TaskSpec(
                    kind=params["kind"],
                    mode="persistent",
                    restored=True,
                    task_name=validate_resource_name(params["task_name"]),
                    account=validate_resource_name(params["account"]),
                    num_of_dialogs=params["num_of_dialogs"],
                    folder=params["folder"],
                )
                await self.start(
                    spec,
                    restore_user_id=params["user_id"],
                    paused=params.get("paused", False),
                )
            except Exception:
                logger.exception("无法恢复持久任务")

    async def start(
        self,
        spec: TaskSpec,
        *,
        restore_user_id: int | None = None,
        paused: bool = False,
    ) -> ManagedTask:
        async with self._lock:
            if self._shutting_down:
                raise RuntimeError("TaskManager 正在关闭")
            self._prune_locked()
            existing_id = self._active_keys.get(spec.active_key)
            if existing_id is not None:
                raise TaskConflictError(
                    "任务已在运行: "
                    f"kind={spec.kind}, account={spec.account}, "
                    f"task_name={spec.task_name}, task_id={existing_id}"
                )
            managed = ManagedTask(
                id=uuid4().hex,
                spec=spec,
                status="paused" if paused else "starting",
                stop_event=asyncio.Event(),
                started_at=datetime.now(timezone.utc),
                user_id=restore_user_id,
            )
            if restore_user_id is not None and not paused and spec.mode == "persistent":
                managed.log.record(
                    "INFO", "自动恢复持久任务" if spec.restored else "重新启动持久任务"
                )
            self._tasks[managed.id] = managed
            self._record_status(managed)
            self._active_keys[spec.active_key] = managed.id
            if not paused:
                self._launch(managed)
            return managed

    def _launch(self, task: ManagedTask) -> None:
        spec = task.spec
        task.asyncio_task = asyncio.create_task(
            self._run(task),
            name=f"tg-signer:{spec.kind}:{spec.account}:{spec.task_name}",
        )

    async def resume(self, task_id: str) -> ManagedTask:
        async with self._lock:
            task = self._tasks.get(task_id)
            if not task:
                raise TaskNotFoundError(task_id)
            if self._shutting_down or task.status != "paused":
                raise TaskConflictError("只能恢复已暂停的任务")
            task.stop_event = asyncio.Event()
            task.status = "starting"
            task.pause_requested = False
            task.error = task.warning = None
            self._record_status(task)
            self._save_active(task)
            self._launch(task)
            return task

    async def restart(self, task_id: str) -> ManagedTask:
        task = await self.get(task_id)
        if task.spec.mode != "persistent" or task.status == "stopping":
            raise TaskConflictError("只能重新启动持久任务，请先等待停止完成")
        if task.active:
            await self.stop(task.id)
        return await self.start(
            replace(task.spec, restored=False), restore_user_id=task.user_id
        )

    async def retry_failed(self, task_id: str) -> ManagedTask:
        task = await self.get(task_id)
        if not task.can_retry:
            raise TaskConflictError("当前没有可重试的失败对话，请等待签到结束")
        if task.retry_event is not None:
            task.retry_event.set()
            return task
        spec = replace(
            task.spec, mode="one_shot", options={"retry_targets": task.failed_targets}
        )
        return await self.start(spec, restore_user_id=task.user_id)

    async def _run(self, managed: ManagedTask) -> None:
        try:
            if managed.stop_event.is_set():
                managed.status = "stopped"
                return
            managed.status = "running"
            self._record_status(managed)
            spec = replace(
                managed.spec,
                on_progress=managed.log.record,
                on_schedule=managed.set_schedule,
                on_result=managed.record_sign,
                on_retry_ready=managed.set_retry_event,
                restored=managed.user_id is not None
                and managed.spec.mode == "persistent",
                on_login=lambda user_id: self._bind_user(managed, user_id),
            )
            if spec.kind == "signer" and spec.folder is not None:
                spec = replace(spec, on_folder_warning=managed.set_warning)
            result = await self._runner(spec, managed.stop_event)
        except asyncio.CancelledError:
            managed.status = "stopped"
        except BaseException as exc:  # noqa: BLE001
            managed.status = "failed"
            if isinstance(exc, WorkerError):
                managed.error = str(exc)
            elif isinstance(exc, LockUnavailableError):
                managed.error = "Telegram 会话正被其他进程使用"
            else:
                managed.error = (
                    f"任务执行失败（{type(exc).__name__}），请查看服务端日志"
                )
            logger.exception(
                "托管任务异常: task_id=%s kind=%s account=%s task_name=%s",
                managed.id,
                managed.spec.kind,
                managed.spec.account,
                managed.spec.task_name,
            )
        else:
            managed.status = "stopped" if managed.stop_event.is_set() else "completed"
            if isinstance(result, SignResult):
                managed.record_sign(result)
                if result.error and managed.status == "completed":
                    managed.status = "failed"
                    managed.error = result.error
            elif result is not None:
                managed.result = result
        finally:
            managed.next_run_at = None
            if managed.pause_requested and managed.status == "stopped":
                # Worker 已经释放连接和监听器。保留任务 ID 和占用键，恢复时重新读配置。
                managed.status = "paused"
                managed.asyncio_task = None
                self._record_status(managed)
            else:
                await self._finish(managed)

    async def _finish(self, managed: ManagedTask) -> None:
        managed.finished_at = datetime.now(timezone.utc)
        self._record_status(managed)
        async with self._lock:
            self._active_keys.pop(managed.spec.active_key, None)
            if not self._shutting_down and managed.spec.mode == "persistent":
                if managed.pause_requested or (
                    managed.user_id is not None and not managed.stop_event.is_set()
                ):
                    managed.pause_requested = False
                    self._save_active(managed)
        if self._history is not None:
            # 只保留签到统计，定时消息的请求参数和返回值可能包含消息正文。
            snapshot = managed.to_dict()
            snapshot.update(
                started_at=managed.started_at.isoformat(),
                finished_at=managed.finished_at.isoformat(),
                result=managed.sign_summary,
                failed_targets=managed.failed_targets,
                user_id=managed.user_id,
                lines=managed.log.tail(MAX_RUN_LOG_TAIL),
            )
            write = asyncio.get_running_loop().run_in_executor(
                None, self._history.save, snapshot, self._max_terminal_tasks
            )
            self._history_writes.add(write)
            try:
                await write
            except sqlite3.Error:
                logger.exception("无法保存任务历史: task_id=%s", managed.id)
            finally:
                self._history_writes.discard(write)

    async def stop(self, task_id: str, *, pause: bool = False) -> ManagedTask:
        async with self._lock:
            managed = self._tasks.get(task_id)
            if managed is None:
                raise TaskNotFoundError(task_id)
            if pause and (managed.spec.mode != "persistent" or not managed.active):
                raise TaskConflictError("只能暂停运行中的持久任务")
            if not managed.active or (pause and managed.status == "paused"):
                return managed
            was_paused = managed.status == "paused"
            if not managed.stop_event.is_set() or was_paused:
                managed.pause_requested = pause
                managed.status = "stopping"
                self._record_status(managed)
                managed.stop_event.set()
                if self._shutting_down:
                    managed.log.record("INFO", "服务正在关闭")
                elif managed.spec.mode == "persistent":
                    self._save_active(managed)
            elif pause != managed.pause_requested and not self._shutting_down:
                raise TaskConflictError("正在停止或暂停，请稍后再试")
            asyncio_task = managed.asyncio_task

        if was_paused:
            managed.status = "stopped"
            await self._finish(managed)
            return managed
        if asyncio_task is None:
            return managed
        try:
            await asyncio.wait_for(
                asyncio.shield(asyncio_task),
                timeout=self._stop_timeout,
            )
        except asyncio.TimeoutError:
            # Worker 已退出时只剩历史写入，交给 shutdown 等待。
            if not managed.active:
                return managed
            asyncio_task.cancel()
            try:
                await asyncio.wait_for(
                    asyncio.shield(asyncio_task),
                    timeout=self._cancel_timeout,
                )
            except asyncio.TimeoutError as exc:
                if not managed.active:
                    return managed
                message = f"任务取消清理超时: task_id={task_id}"
                managed.error = message
                managed.log.record("ERROR", message)
                logger.error(message)
                raise TaskStopTimeoutError(message) from exc
        return managed

    async def get(self, task_id: str) -> ManagedTask:
        async with self._lock:
            self._prune_locked()
            managed = self._tasks.get(task_id)
            if managed is None:
                raise TaskNotFoundError(task_id)
            return managed

    async def list(self) -> list[ManagedTask]:
        async with self._lock:
            self._prune_locked()
            return sorted(
                self._tasks.values(),
                key=lambda item: item.started_at,
                reverse=True,
            )

    async def clear_history(self) -> int:
        async with self._lock:
            ids = [t.id for t in self._tasks.values() if not t.active]
            if self._history is not None:
                await asyncio.gather(*self._history_writes, return_exceptions=True)
                await asyncio.to_thread(self._history.delete, ids)
            for key in ids:
                self._tasks.pop(key, None)
            return len(ids)

    async def has_active_config(
        self, kind: TaskKind, task_name: str, *, include_paused: bool = True
    ) -> bool:
        async with self._lock:
            return any(
                task.spec.kind == kind
                and task.spec.task_name == task_name
                and task.active
                and (include_paused or task.status != "paused")
                for task in self._tasks.values()
            )

    @asynccontextmanager
    async def config_update(self, kind: TaskKind, name: str, *, restart: bool):
        """只恢复本次为保存配置而暂停的 Worker，手动暂停的任务保持暂停。"""
        tasks = [
            t
            for t in await self.list()
            if t.spec.kind == kind
            and t.spec.task_name == name
            and t.active
            and t.status != "paused"
        ]
        if tasks and not restart:
            raise TaskConflictError("运行中的任务不能修改配置")
        if any(t.spec.mode != "persistent" or t.status == "stopping" for t in tasks):
            raise TaskConflictError("请等待一次性任务或停止中的任务结束")
        paused = []
        try:
            for task in tasks:
                await self.stop(task.id, pause=True)
                paused.append(task)
            if await self.has_active_config(kind, name, include_paused=False):
                raise TaskConflictError("有新任务启动，请重试")
            yield
        finally:
            for task in paused:
                if task.status == "paused" and not self._shutting_down:
                    await self.resume(task.id)

    async def shutdown(self) -> None:
        async with self._lock:
            if self._active_dirty:
                self._save_active()
            self._shutting_down = True
            task_ids = [task.id for task in self._tasks.values() if task.active]
        await asyncio.gather(
            *(self.stop(task_id) for task_id in task_ids),
            return_exceptions=True,
        )
        await asyncio.gather(*self._history_writes, return_exceptions=True)

    def _prune_locked(self) -> None:
        now = datetime.now(timezone.utc)
        terminal = sorted(
            (
                task
                for task in self._tasks.values()
                if not task.active and task.finished_at is not None
            ),
            key=lambda item: item.finished_at or item.started_at,
            reverse=True,
        )
        keep_ids = {
            task.id
            for index, task in enumerate(terminal)
            if index < self._max_terminal_tasks
            and (
                self._retention is None
                or now - (task.finished_at or task.started_at) <= self._retention
            )
        }
        for task in terminal:
            if task.id not in keep_ids:
                self._tasks.pop(task.id, None)


@dataclass(frozen=True)
class WorkerRuntime:
    workdir: Path
    session_dir: Path
    proxy: dict[str, Any] | None = None
    session_string: str | None = None
    in_memory: bool = False
    sign_log: SignLog | None = None
    sessions: dict[str, str] = field(default_factory=dict, repr=False)
    fixed_account: str | None = None

    def session_for(self, account: str) -> str | None:
        return self.session_string or self.sessions.get(account)

    async def run(self, spec: TaskSpec, stop_event: asyncio.Event) -> Any:
        if self.fixed_account is not None and spec.account != self.fixed_account:
            raise WorkerError("服务已绑定其他账户，无法使用该任务的账户")
        common = {
            "task_name": spec.task_name,
            "account": spec.account,
            "proxy": self.proxy,
            "session_dir": self.session_dir,
            "workdir": self.workdir,
            "session_string": self.session_for(spec.account),
            "in_memory": self.in_memory,
            "loop": asyncio.get_running_loop(),
            "interactive": False,
            "on_progress": spec.on_progress,
            "on_login": spec.on_login,
        }
        if spec.kind == "signer":
            from tg_signer.core import UserSigner

            if spec.options.get("action") == "schedule_messages":
                worker = UserSigner(**common)
                action = spec.options["payload"]
                return await worker.schedule_messages(
                    action["chat_id"],
                    action["text"],
                    action["crontab"],
                    action["next_times"],
                    action["random_seconds"],
                    message_thread_id=action.get("message_thread_id"),
                )
            try:
                worker = UserSigner(**common)
                worker.folder_warning = spec.on_folder_warning
                worker.on_schedule = spec.on_schedule
                worker.on_sign_result = spec.on_result
                worker.retry_targets = spec.options.get("retry_targets")
                worker.on_retry_ready = spec.on_retry_ready
                if self.sign_log is not None:
                    worker.sign_progress = self.sign_log.record
                return await worker.run(
                    spec.num_of_dialogs,
                    only_once=spec.mode == "one_shot",
                    force_rerun=spec.mode == "one_shot",
                    resume=spec.restored,
                    stop_event=stop_event,
                    folder=spec.folder,
                )
            except Exception as exc:
                if self.sign_log is not None:
                    self.sign_log.record(
                        spec.account,
                        spec.task_name,
                        "ERROR",
                        str(exc)
                        if isinstance(exc, WorkerError)
                        else f"签到任务失败（{type(exc).__name__}），请查看任务详情",
                    )
                raise
        if spec.mode != "persistent":
            raise ValueError(f"{spec.kind} 不支持一次性运行模式")
        if spec.kind == "monitor":
            from tg_signer.core import UserMonitor

            worker = UserMonitor(**common)
            return await worker.run(
                spec.num_of_dialogs,
                stop_event=stop_event,
                folder=spec.folder,
            )
        if spec.kind == "automation":
            from tg_signer.automation import UserAutomation

            worker = UserAutomation(**common)
            worker.on_schedule = spec.on_schedule
            return await worker.run(
                spec.num_of_dialogs,
                stop_event=stop_event,
                folder=spec.folder,
            )
        raise ValueError(f"不支持的任务类型: {spec.kind}")
