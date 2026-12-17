import asyncio
import logging
from dataclasses import dataclass, field, replace
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Awaitable, Callable, Literal
from uuid import uuid4

from .core import SignResult, WorkerError
from .locks import LockUnavailableError
from .services import SignLog, TaskLog

TaskKind = Literal["signer", "monitor", "automation"]
TaskMode = Literal["one_shot", "persistent"]
TaskStatus = Literal[
    "starting",
    "running",
    "stopping",
    "completed",
    "stopped",
    "failed",
]
TERMINAL_STATUSES: set[TaskStatus] = {"completed", "stopped", "failed"}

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

    @property
    def active_key(self) -> tuple[TaskKind, str, str]:
        return self.kind, self.account, self.task_name


@dataclass
class ManagedTask:
    id: str
    spec: TaskSpec
    status: TaskStatus
    stop_event: asyncio.Event
    started_at: datetime
    asyncio_task: asyncio.Task[Any] | None = None
    finished_at: datetime | None = None
    result: Any = None
    error: str | None = None
    warning: str | None = None

    def set_warning(self, message: str) -> None:
        self.warning = message

    @property
    def active(self) -> bool:
        return self.status not in TERMINAL_STATUSES

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "kind": self.spec.kind,
            "mode": self.spec.mode,
            "task_name": self.spec.task_name,
            "account": self.spec.account,
            "num_of_dialogs": self.spec.num_of_dialogs,
            "folder": self.spec.folder,
            "status": self.status,
            "started_at": self.started_at,
            "finished_at": self.finished_at,
            "result": self.result,
            "error": self.error,
            "warning": self.warning,
        }


TaskRunner = Callable[[TaskSpec, asyncio.Event], Awaitable[Any]]


class TaskManager:
    def __init__(
        self,
        runner: TaskRunner,
        *,
        stop_timeout: float = 10.0,
        cancel_timeout: float | None = None,
        retention: timedelta = timedelta(hours=24),
        max_terminal_tasks: int = 200,
    ) -> None:
        self._runner = runner
        self._stop_timeout = stop_timeout
        self._cancel_timeout = (
            stop_timeout if cancel_timeout is None else cancel_timeout
        )
        self._retention = retention
        self._max_terminal_tasks = max_terminal_tasks
        self._tasks: dict[str, ManagedTask] = {}
        self._active_keys: dict[tuple[TaskKind, str, str], str] = {}
        self._lock = asyncio.Lock()
        self._shutting_down = False
        self.task_log = TaskLog()

    def _record_status(self, task: ManagedTask) -> None:
        self.task_log.record(task.id, task.spec.kind, task.spec.mode, task.status)

    async def start(self, spec: TaskSpec) -> ManagedTask:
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
                status="starting",
                stop_event=asyncio.Event(),
                started_at=datetime.now(timezone.utc),
            )
            self._tasks[managed.id] = managed
            self._record_status(managed)
            self._active_keys[spec.active_key] = managed.id
            managed.asyncio_task = asyncio.create_task(
                self._run(managed),
                name=f"tg-signer:{spec.kind}:{spec.account}:{spec.task_name}",
            )
            return managed

    async def _run(self, managed: ManagedTask) -> None:
        try:
            if managed.stop_event.is_set():
                managed.status = "stopped"
                return
            managed.status = "running"
            self._record_status(managed)
            spec = managed.spec
            if spec.kind == "signer" and spec.folder is not None:
                spec = replace(spec, on_folder_warning=managed.set_warning)
            managed.result = await self._runner(spec, managed.stop_event)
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
            if isinstance(managed.result, SignResult):
                result = managed.result
                managed.result = result.to_dict()
                if result.error and managed.status == "completed":
                    managed.status = "failed"
                    managed.error = result.error
        finally:
            managed.finished_at = datetime.now(timezone.utc)
            self._record_status(managed)
            async with self._lock:
                self._active_keys.pop(managed.spec.active_key, None)

    async def stop(self, task_id: str) -> ManagedTask:
        async with self._lock:
            managed = self._tasks.get(task_id)
            if managed is None:
                raise TaskNotFoundError(task_id)
            if not managed.active:
                return managed
            if not managed.stop_event.is_set():
                managed.status = "stopping"
                self._record_status(managed)
                managed.stop_event.set()
            asyncio_task = managed.asyncio_task

        if asyncio_task is None:
            return managed
        try:
            await asyncio.wait_for(
                asyncio.shield(asyncio_task),
                timeout=self._stop_timeout,
            )
        except asyncio.TimeoutError:
            asyncio_task.cancel()
            try:
                await asyncio.wait_for(
                    asyncio.shield(asyncio_task),
                    timeout=self._cancel_timeout,
                )
            except asyncio.TimeoutError as exc:
                message = f"任务取消清理超时: task_id={task_id}"
                managed.error = message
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

    async def has_active_config(self, kind: TaskKind, task_name: str) -> bool:
        async with self._lock:
            return any(
                key_kind == kind and key_task_name == task_name
                for key_kind, _account, key_task_name in self._active_keys
            )

    async def shutdown(self) -> None:
        async with self._lock:
            self._shutting_down = True
            task_ids = [task.id for task in self._tasks.values() if task.active]
        await asyncio.gather(
            *(self.stop(task_id) for task_id in task_ids),
            return_exceptions=True,
        )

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
            and now - (task.finished_at or task.started_at) <= self._retention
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

    def session_for(self, account: str) -> str | None:
        return self.session_string or self.sessions.get(account)

    async def run(self, spec: TaskSpec, stop_event: asyncio.Event) -> Any:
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
                if self.sign_log is not None:
                    worker.sign_progress = self.sign_log.record
                return await worker.run(
                    spec.num_of_dialogs,
                    only_once=spec.mode == "one_shot",
                    force_rerun=spec.mode == "one_shot",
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
            return await worker.run(
                spec.num_of_dialogs,
                stop_event=stop_event,
                folder=spec.folder,
            )
        raise ValueError(f"不支持的任务类型: {spec.kind}")
