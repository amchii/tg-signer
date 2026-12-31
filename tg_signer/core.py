import asyncio
import inspect
import json
import logging
import os
import pathlib
import random
import sqlite3
import struct
import tempfile
import time
from collections import Counter, defaultdict
from contextlib import asynccontextmanager, closing, nullcontext
from contextvars import ContextVar
from dataclasses import dataclass, field, replace
from datetime import datetime, timedelta
from itertools import count
from traceback import format_tb
from typing import (
    Annotated,
    Any,
    Awaitable,
    BinaryIO,
    Callable,
    Generic,
    List,
    Optional,
    Type,
    TypeVar,
    Union,
)
from urllib import parse

import httpx2
from croniter import CroniterBadCronError, croniter
from pydantic import BaseModel, ConfigDict, Field, ValidationError
from pyrogram import Client as BaseClient
from pyrogram import errors, filters, raw
from pyrogram.enums import ChatMembersFilter, ChatType
from pyrogram.handlers import EditedMessageHandler, MessageHandler
from pyrogram.methods.utilities.idle import idle
from pyrogram.session import Session
from pyrogram.types import (
    Chat,
    Folder,
    ForumTopic,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    Message,
    ReplyParameters,
    User,
)

from tg_signer.config import (
    ActionT,
    BaseJSONConfig,
    ChatId,
    ChooseOptionByImageAction,
    ClickKeyboardByTextAction,
    HttpCallback,
    MatchConfig,
    MonitorConfig,
    ReplyByCalculationProblemAction,
    SendDiceAction,
    SendTextAction,
    SignChatV3,
    SignConfigV3,
    SupportAction,
    UDPForward,
    parse_chat_id_or_username,
    parse_sign_schedule,
)

from ._kurigram import SafeGetForumTopics
from .ai_tools import AIRequestError, AITools, OpenAIConfigManager
from .locks import (
    SESSION_LEASES,
    SessionLease,
    acquire_session_lease,
    session_resource_key,
)
from .notification.server_chan import sc_send
from .services import (
    AccountCache,
    AccountProfile,
    FolderInfo,
    FolderSnapshot,
    save_recent_chats,
)
from .sign_record_store import SignRecordStore
from .utils import UserInput, get_now, print_to_user
from .utils import get_timezone as _get_timezone

logger = logging.getLogger("tg-signer")

DICE_EMOJIS = ("🎲", "🎯", "🏀", "⚽", "🎳", "🎰")
_PROXY_DEFAULT_PORTS = {"socks4": 1080, "socks5": 1080, "http": 8080}

Session.START_TIMEOUT = 5  # 原始超时时间为2秒，但一些代理访问会超时，所以这里调大一点

OPENAI_USE_PROMPT = "当前任务需要配置大模型，请确保运行前正确设置`OPENAI_API_KEY`, `OPENAI_BASE_URL`, `OPENAI_MODEL`等环境变量，或通过`tg-signer llm-config`持久化配置。"

CHAT_TYPE_LABELS = {
    ChatType.BOT: "BOT",
    ChatType.GROUP: "群组",
    ChatType.SUPERGROUP: "超级群组",
    ChatType.CHANNEL: "频道",
    ChatType.FORUM: "论坛群组",
    ChatType.DIRECT: "频道私信",
}


class WorkerError(RuntimeError):
    """可以直接向调用方展示的操作提示，不包含内部异常或凭据。"""


class LoginRequired(WorkerError):
    def __init__(self):
        super().__init__(
            "Telegram 会话未登录或已失效，请在控制台「账户」重新登录。普通模式也可用 tg-signer login"
        )


class InvalidSession(WorkerError):
    def __init__(self):
        super().__init__(
            "无法读取 Telegram 会话，请检查文件权限和内容，或重新登录（控制台「账户」或 tg-signer login）"
        )


class ChatFolderError(WorkerError):
    """Raised when an explicit Telegram chat folder cannot be used."""


class FolderNotFound(ChatFolderError):
    """指定的 Folder 已不存在。"""


@dataclass
class SignResult:
    total: int
    failed_chats: list[ChatId]
    failed_targets: list[tuple[int, ChatId, int | None]] = field(default_factory=list)

    @property
    def succeeded(self) -> int:
        return self.total - len(self.failed_chats)

    @property
    def outcome(self) -> str:
        if not self.total:
            return "empty"
        if not self.succeeded:
            return "failed"
        return "partial" if self.failed_chats else "success"

    @property
    def error(self) -> str | None:
        if self.succeeded:
            return None
        return "所有聊天签到失败" if self.total else "未配置签到聊天"

    def to_dict(self) -> dict:
        return {
            "outcome": self.outcome,
            "total": self.total,
            "succeeded": self.succeeded,
            "failed": len(self.failed_chats),
            "failed_chats": self.failed_chats,
        }


def readable_message(message: Message):
    s = "\nMessage: "
    s += f"\n  text: {message.text or ''}"
    if message.photo:
        s += f"\n  图片: [({message.photo.width}x{message.photo.height}) {message.caption}]"
    if message.reply_markup:
        if isinstance(message.reply_markup, InlineKeyboardMarkup):
            s += "\n  InlineKeyboard: "
            for row in message.reply_markup.inline_keyboard:
                s += "\n   "
                for button in row:
                    s += f"{button.text} | "
    return s


def _get_message_text(message: Message) -> str:
    return getattr(message, "text", None) or getattr(message, "caption", None) or ""


def _normalize_option_text(text: str) -> str:
    return "".join(text.split())


def _get_inline_keyboard_buttons(message: Message) -> list[InlineKeyboardButton]:
    if not isinstance(getattr(message, "reply_markup", None), InlineKeyboardMarkup):
        return []
    return [
        button
        for row in message.reply_markup.inline_keyboard
        for button in row
        if button.text
    ]


def readable_chat(chat: Chat):
    type_ = CHAT_TYPE_LABELS.get(chat.type, "个人")

    none_or_dash = lambda x: x or "-"  # noqa: E731

    return f"id: {chat.id}, username: {none_or_dash(chat.username)}, title: {none_or_dash(chat.title)}, type: {type_}, name: {none_or_dash(chat.first_name)}"


def _folder_dynamic_rules(folder: Folder) -> list[str]:
    return [
        label
        for enabled, label in (
            (folder.include_contacts, "联系人"),
            (folder.include_non_contacts, "非联系人"),
            (folder.include_bots, "机器人"),
            (folder.include_groups, "群组"),
            (folder.include_channels, "频道"),
        )
        if enabled
    ]


def _explicit_folder_chats(folder: Folder) -> list[Chat]:
    dynamic_rules = _folder_dynamic_rules(folder)
    if dynamic_rules:
        rules = "、".join(dynamic_rules)
        raise ChatFolderError(
            f"Folder「{folder.name}」包含动态规则（{rules}），当前仅支持手动添加对话的普通 Folder。"
        )

    seen_chat_ids = set()
    chats = []
    for chat in [
        *(folder.pinned_chats or []),
        *(folder.included_chats or []),
    ]:
        if chat is None or chat.id in seen_chat_ids:
            continue
        seen_chat_ids.add(chat.id)
        chats.append(chat)
    return chats


def _select_chat_folder(folders: list[Folder], selector: str) -> Folder:
    selector = selector.strip()
    if selector.isdecimal():
        folder_id = int(selector)
        for folder in folders:
            if folder.id == folder_id:
                return folder

    matches = [folder for folder in folders if folder.name == selector]
    if len(matches) == 1:
        return matches[0]
    if len(matches) > 1:
        ids = "、".join(str(folder.id) for folder in matches)
        raise ChatFolderError(
            f"存在多个名为「{selector}」的 Folder，请改用 ID（{ids}）。"
        )

    available = "、".join(f"{folder.id}:{folder.name}" for folder in folders)
    if not available:
        available = "无"
    raise FolderNotFound(
        f"未找到 Folder「{selector}」。可用 Folder（ID:名称）：{available}"
    )


def chat_has_forum_topics(chat: Chat) -> bool:
    return chat.type == ChatType.FORUM or (
        chat.type == ChatType.SUPERGROUP and chat.is_forum
    )


def readable_topic(topic: ForumTopic) -> str:
    none_or_dash = lambda x: x or "-"  # noqa: E731
    return (
        f"message_thread_id: {topic.id}, title: {none_or_dash(topic.name)}, "
        f"closed: {bool(getattr(topic, 'is_closed', False))}, "
        f"pinned: {bool(getattr(topic, 'is_pinned', False))}"
    )


_CLIENT_INSTANCES: dict[str, "Client"] = {}

# 共享 Client 生命周期的引用计数和异步锁。
# 以账户名为键，通过 asyncio 锁串行化启动和停止操作，确保同一进程中的多个协程
# 可以安全共享同一个 Client。
_CLIENT_REFS: defaultdict[str, int] = defaultdict(int)
_CLIENT_ASYNC_LOCKS: dict[str, asyncio.Lock] = {}

# 以账户键保存登录初始化状态，避免并发任务针对同一账户重复调用
# get_me/get_dialogs。
_LOGIN_ASYNC_LOCKS: dict[str, asyncio.Lock] = {}
_LOGIN_USERS: dict[str, User] = {}

_API_ASYNC_LOCKS: dict[str, asyncio.Lock] = {}
_API_LAST_CALL_AT: dict[str, float] = {}
_API_MIN_INTERVAL_SECONDS = 0.35
_API_FLOODWAIT_PADDING_SECONDS = 0.5
_API_MAX_FLOODWAIT_RETRIES = 2

RouteKey = tuple[ChatId, Optional[int]]
get_timezone = _get_timezone


# Kurigram 的 start() 内部调用 authorize()。交互权限属于当前调用者，
# 同一会话的 CLI 与托管任务可复用 Client，但不能共享交互权限。
_INTERACTIVE_LOGIN = ContextVar("interactive_login", default=True)


class Client(SafeGetForumTopics, BaseClient):
    def __init__(self, name: str, *args, **kwargs):
        key = kwargs.pop("key", None)
        super().__init__(name, *args, **kwargs)
        self.key = key or str(pathlib.Path(self.workdir).joinpath(self.name).resolve())
        self._session_lease: SessionLease | None = None
        self.forum_peers: dict[int, raw.types.Channel] = {}
        self._handler_group_counter = count(1)
        self._handler_cleanup_tasks: set[asyncio.Task] = set()

    async def handle_updates(self, updates):
        # 短连接查询没有消息消费者，避免为推送补拉频道差异时会话已经关闭。
        # 与签到、监控共享连接时，仍由 Kurigram 正常处理推送。
        if self.dispatcher.groups:
            await super().handle_updates(updates)

    async def authorize(self):
        if not _INTERACTIVE_LOGIN.get():
            raise LoginRequired()
        user = await super().authorize()
        if self.in_memory:
            # 同一 CLI 命令可能多次连接，临时授权只在此客户端内复用。
            self.storage.session_string = await self.export_session_string()
        return user

    async def load_session(self):
        try:
            await super().load_session()
        except (
            sqlite3.DatabaseError,
            struct.error,
            ValueError,
            KeyError,
            PermissionError,
        ) as exc:
            raise InvalidSession() from exc

    async def _rollback_start(self):
        # start() 可能在 connect() 与 initialize() 之间被取消。
        if self.is_initialized:
            await self.stop()
        elif self.is_connected:
            await self.disconnect()
        elif getattr(self.storage, "_conn", None) is not None:
            await self.storage.close()

    async def __aenter__(self):
        lock = _CLIENT_ASYNC_LOCKS.get(self.key)
        if lock is None:
            lock = asyncio.Lock()
            _CLIENT_ASYNC_LOCKS[self.key] = lock
        async with lock:
            if _CLIENT_REFS[self.key] == 0:
                if not _INTERACTIVE_LOGIN.get() and not self.session_string:
                    if self.in_memory or not self.storage.database.is_file():
                        raise LoginRequired()
                lease = acquire_session_lease(
                    self.workdir,
                    self.name,
                    self.session_string,
                )
                try:
                    await self.start()
                except BaseException:
                    try:
                        await self._rollback_start()
                    finally:
                        lease.release()
                    raise
                self._session_lease = lease
            _CLIENT_REFS[self.key] += 1
            return self

    async def __aexit__(self, exc_type, exc_val, exc_tb):
        lock = _CLIENT_ASYNC_LOCKS.get(self.key)
        if lock is None:
            return
        async with lock:
            _CLIENT_REFS[self.key] -= 1
            if _CLIENT_REFS[self.key] == 0:
                stop = asyncio.create_task(self.stop())
                try:
                    try:
                        await asyncio.shield(stop)
                    except asyncio.CancelledError:
                        # 请求超时也必须等断开完成，避免会话仍连接时释放租约。
                        await stop
                        raise
                except ConnectionError:
                    if self.is_connected and not self.is_initialized:
                        await self.disconnect()
                finally:
                    try:
                        await self.wait_for_handler_cleanups()
                    finally:
                        if self._session_lease is not None:
                            self._session_lease.release()
                            self._session_lease = None

    async def add_handler_async(self, handler, group: int = 0):
        """Kurigram 2.2.27 同步更新分组，保留 worker 的可等待接口。"""
        if handler not in self.dispatcher.groups.get(group, ()):
            self.add_handler(handler, group)
        return handler, group

    async def remove_handler_async(self, handler, group: int = 0) -> bool:
        """重复清理已移除的 handler 时返回 False。"""
        try:
            self.remove_handler(handler, group)
        except ValueError:
            return False
        return True

    def allocate_handler_group(self) -> int:
        """返回为单个 worker 实例保留的 dispatcher group。"""
        return next(self._handler_group_counter)

    def track_handler_cleanup(self, cleanup: Awaitable[None]) -> asyncio.Task:
        """托管脱离 worker 的 handler 清理任务，并读取其异常。"""
        loop = getattr(self, "loop", None) or asyncio.get_running_loop()
        task = loop.create_task(cleanup)
        tasks = getattr(self, "_handler_cleanup_tasks", None)
        if tasks is None:
            tasks = self._handler_cleanup_tasks = set()
        tasks.add(task)

        def cleanup_done(completed: asyncio.Task) -> None:
            tasks.discard(completed)
            if completed.cancelled():
                return
            error = completed.exception()
            if error is not None:
                logger.error(
                    "Telegram handler 后台清理失败",
                    exc_info=(type(error), error, error.__traceback__),
                )

        task.add_done_callback(cleanup_done)
        return task

    async def wait_for_handler_cleanups(self) -> None:
        """等待所有托管的 handler 清理操作结束。"""
        while tasks := tuple(getattr(self, "_handler_cleanup_tasks", ())):
            await asyncio.gather(*tasks, return_exceptions=True)


def get_api_config():
    api_id = int(os.environ.get("TG_API_ID", 611335))
    api_hash = os.environ.get("TG_API_HASH", "d524b414d21f4d37f08684c1df41ac9c")
    return api_id, api_hash


def get_proxy(proxy: str = None):
    proxy = proxy or os.environ.get("TG_PROXY")
    if proxy:
        r = parse.urlparse(proxy)
        return {
            "scheme": r.scheme,
            "hostname": r.hostname,
            "port": r.port or _PROXY_DEFAULT_PORTS.get(r.scheme),
            "username": r.username,
            "password": r.password,
        }
    return None


def forget_client(key: str):
    _LOGIN_USERS.pop(key, None)
    _CLIENT_INSTANCES.pop(key, None)


def get_client(
    name: str = "my_account",
    proxy: dict = None,
    workdir: Union[str, pathlib.Path] = ".",
    session_string: str = None,
    in_memory: bool = False,
    fresh_session: bool = False,
    **kwargs,
) -> Client:
    proxy = proxy or get_proxy()
    api_id, api_hash = get_api_config()
    key = session_resource_key(workdir, name, session_string)
    if in_memory and not session_string:
        key = f"memory:{key}"
    if not fresh_session and key in _CLIENT_INSTANCES:
        return _CLIENT_INSTANCES[key]
    client = Client(
        name,
        api_id=api_id,
        api_hash=api_hash,
        proxy=proxy,
        workdir=workdir,
        session_string=session_string,
        in_memory=in_memory,
        key=key,
        **kwargs,
    )
    if not fresh_session:
        _CLIENT_INSTANCES[key] = client
    return client


def make_dirs(path: pathlib.Path, exist_ok=True):
    path = pathlib.Path(path)
    if not path.is_dir():
        os.makedirs(path, exist_ok=exist_ok)
    return path


def get_event_loop() -> asyncio.AbstractEventLoop:
    try:
        loop = asyncio.get_event_loop()
    except RuntimeError:
        loop = None
    if loop is None or loop.is_closed():
        loop = asyncio.new_event_loop()
        asyncio.set_event_loop(loop)
    return loop


ConfigT = TypeVar("ConfigT", bound=BaseJSONConfig)
ApiCallResultT = TypeVar("ApiCallResultT")


class _HandlerRegistration:
    """dispatcher handler 的逻辑生命周期守卫。"""

    def __init__(self, handler):
        self.handler = handler
        self.active = False
        callback = handler.callback

        if inspect.iscoroutinefunction(callback):

            async def guarded_callback(*args, **kwargs):
                if not self.active:
                    return None
                return await callback(*args, **kwargs)

        else:

            def guarded_callback(*args, **kwargs):
                if not self.active:
                    return None
                return callback(*args, **kwargs)

        handler.callback = guarded_callback


class BaseUserWorker(Generic[ConfigT]):
    _workdir = "."
    _tasks_dir = "tasks"
    cfg_cls: Type["ConfigT"] = BaseJSONConfig

    def __init__(
        self,
        task_name: str = None,
        session_dir: str = ".",
        account: str = "my_account",
        proxy=None,
        workdir=None,
        session_string: str = None,
        in_memory: bool = False,
        *,
        loop: Optional[asyncio.AbstractEventLoop] = None,
        interactive: bool = True,
        fresh_session: bool = False,
        on_progress: Callable[[str, str], None] | None = None,
        on_login: Callable[[int], None] | None = None,
    ):
        self.interactive = interactive
        self.on_progress = on_progress
        self.on_login = on_login
        self.task_name = task_name or "my_task"
        self._session_dir = pathlib.Path(session_dir)
        self._account = account
        self._proxy = proxy
        if workdir:
            self._workdir = pathlib.Path(workdir)
        self.account_cache = AccountCache(
            pathlib.Path(self._workdir),
            self._session_dir,
            account,
            in_memory,
            None if fresh_session else session_string,
        )
        self.loop = loop if loop is not None else get_event_loop()
        self.app = get_client(
            account,
            proxy,
            workdir=self._session_dir,
            session_string=session_string,
            in_memory=in_memory or fresh_session,
            fresh_session=fresh_session,
        )
        self.user: Optional[User] = None
        self._config = None
        self._handler_group: int | None = None
        self._handler_registrations = {}
        self.context = self.ensure_ctx()

    @asynccontextmanager
    async def client_session(self):
        token = _INTERACTIVE_LOGIN.set(self.interactive)
        try:
            async with self.app:
                yield self.app
        except errors.Unauthorized as exc:
            _LOGIN_USERS.pop(self.app.key, None)
            self.user = None
            raise LoginRequired() from exc
        finally:
            _INTERACTIVE_LOGIN.reset(token)

    def session_lease(self, *, exclusive: bool = False) -> SessionLease:
        return SESSION_LEASES.acquire(
            self._session_dir,
            self._account,
            self.app.session_string,
            exclusive=exclusive,
        )

    @staticmethod
    async def sleep_or_stop(
        stop_event: asyncio.Event | None,
        seconds: float,
    ) -> bool:
        if stop_event is None:
            await asyncio.sleep(max(0, seconds))
            return False
        if stop_event.is_set():
            return True
        try:
            await asyncio.wait_for(stop_event.wait(), timeout=max(0, seconds))
        except asyncio.TimeoutError:
            return False
        return True

    @staticmethod
    async def wait_until_stopped(stop_event: asyncio.Event | None) -> None:
        if stop_event is None:
            await idle()
        else:
            await stop_event.wait()

    @asynccontextmanager
    async def registered_handlers(self, *handlers):
        """将 worker 所属 handler 限定在活跃 Client 上下文内。"""
        if self._handler_group is None:
            allocate_group = getattr(self.app, "allocate_handler_group", None)
            self._handler_group = allocate_group() if allocate_group else 0
        group = self._handler_group
        registered = []
        registrations = []
        cancelled = False
        registrations_by_handler = getattr(self, "_handler_registrations", None)
        if registrations_by_handler is None:
            registrations_by_handler = self._handler_registrations = {}
        try:
            for handler in handlers:
                handler_key = id(handler)
                registration = registrations_by_handler.get(handler_key)
                if registration is None:
                    registration = _HandlerRegistration(handler)
                    registrations_by_handler[handler_key] = registration
                registration.active = True
                registrations.append(registration)
                add_handler_async = getattr(self.app, "add_handler_async", None)
                if add_handler_async is None:
                    self.app.add_handler(handler, group=group)
                else:
                    await add_handler_async(handler, group=group)
                registered.append(handler)
            yield
        except asyncio.CancelledError:
            cancelled = True
            raise
        finally:
            # 逻辑移除必须发生在第一个 await 之前。即使任务取消中断物理删除，后续更新
            # 仍无法进入该 worker 所属的 callback。
            for registration in registrations:
                registration.active = False

            if registered:
                cleanup = self._remove_registered_handlers(registered, group)
                track_cleanup = getattr(self.app, "track_handler_cleanup", None)
                if track_cleanup is None:
                    cleanup_task = asyncio.create_task(cleanup)
                else:
                    cleanup_task = track_cleanup(cleanup)

                if not cancelled:
                    await asyncio.shield(cleanup_task)

    async def _remove_registered_handlers(self, handlers, group: int) -> None:
        for handler in handlers:
            remove_handler_async = getattr(
                self.app,
                "remove_handler_async",
                None,
            )
            if remove_handler_async is None:
                self.app.remove_handler(handler, group=group)
            else:
                await remove_handler_async(handler, group=group)

    def ensure_ctx(self):
        return {}

    def app_run(self, coroutine):
        return self.loop.run_until_complete(coroutine)

    @property
    def workdir(self) -> pathlib.Path:
        workdir = self._workdir
        make_dirs(workdir)
        return pathlib.Path(workdir)

    @property
    def tasks_dir(self):
        tasks_dir = self.workdir / self._tasks_dir
        make_dirs(tasks_dir)
        return pathlib.Path(tasks_dir)

    @property
    def task_dir(self):
        task_dir = self.tasks_dir / self.task_name
        make_dirs(task_dir)
        return task_dir

    def get_user_dir(self, user: User):
        user_dir = self.workdir / "users" / str(user.id)
        make_dirs(user_dir)
        return user_dir

    @property
    def config_file(self):
        return self.task_dir.joinpath("config.json")

    @property
    def config(self) -> ConfigT:
        return self._config or self.load_config()

    @config.setter
    def config(self, value):
        self._config = value

    on_schedule: Callable[[datetime | None], None] | None = None
    folder_warning: Callable[[str], None] | None = None
    sign_progress: Callable[[str, str, str, str], None] | None = None

    def log_progress(
        self, message: str, *, level: str = "INFO", diagnostic: str | None = None
    ):
        """只向控制台发送显式选择的进度，动作参数和异常详情留在本机。"""
        self.log(diagnostic or message, level=level)
        if self.on_progress is not None:
            self.on_progress(level, message)
        if self.sign_progress is not None:
            self.sign_progress(self._account, self.task_name, level, message)

    def log(self, msg, level: str = "INFO", **kwargs):
        msg = f"账户「{self._account}」- 任务「{self.task_name}」: {msg}"
        if level.upper() == "INFO":
            logger.info(msg, **kwargs)
        elif level.upper() == "WARNING":
            logger.warning(msg, **kwargs)
        elif level.upper() == "ERROR":
            logger.error(msg, **kwargs)
        elif level.upper() == "CRITICAL":
            logger.critical(msg, **kwargs)
        else:
            logger.debug(msg, **kwargs)

    async def _call_telegram_api(
        self,
        operation: str,
        call: Callable[[], Awaitable[ApiCallResultT]],
        *,
        retry_on_floodwait: bool = True,
    ) -> ApiCallResultT:
        key = self.app.key
        lock = _API_ASYNC_LOCKS.get(key)
        if lock is None:
            lock = asyncio.Lock()
            _API_ASYNC_LOCKS[key] = lock

        retries_left = _API_MAX_FLOODWAIT_RETRIES
        while True:
            async with lock:
                loop = asyncio.get_running_loop()
                last_called_at = _API_LAST_CALL_AT.get(key)
                if last_called_at is not None:
                    wait_for = _API_MIN_INTERVAL_SECONDS - (
                        loop.time() - last_called_at
                    )
                    if wait_for > 0:
                        await asyncio.sleep(wait_for)
                try:
                    result = await call()
                    _API_LAST_CALL_AT[key] = loop.time()
                    return result
                except errors.FloodWait as e:
                    _API_LAST_CALL_AT[key] = loop.time()
                    if not retry_on_floodwait or retries_left <= 0:
                        raise
                    retries_left -= 1
                    wait_seconds = (
                        max(float(getattr(e, "value", 0) or 0), 0)
                        + _API_FLOODWAIT_PADDING_SECONDS
                    )
                    self.log_progress(
                        f"{operation} 触发 FloodWait，等待 {wait_seconds:.1f}s 后重试（剩余重试 {retries_left} 次）",
                        level="WARNING",
                    )
                    await asyncio.sleep(wait_seconds)

    def ask_for_config(self):
        raise NotImplementedError

    def write_config(self, config: BaseJSONConfig):
        with open(self.config_file, "w", encoding="utf-8") as fp:
            json.dump(config.to_jsonable(), fp, ensure_ascii=False)

    def reconfig(self):
        if not self.interactive:
            raise WorkerError("任务配置不存在，请先创建配置")
        config = self.ask_for_config()
        self.write_config(config)
        return config

    def load_config(self, cfg_cls: Type[ConfigT] = None) -> ConfigT:
        cfg_cls = cfg_cls or self.cfg_cls
        if not self.config_file.exists():
            config = self.reconfig()
        else:
            with open(self.config_file, "r", encoding="utf-8") as fp:
                config, from_old = cfg_cls.load(json.load(fp))
                if from_old:
                    self.write_config(config)
        self.config = config
        return config

    def get_task_list(self):
        signs = []
        for d in os.listdir(self.tasks_dir):
            if self.tasks_dir.joinpath(d).is_dir():
                signs.append(d)
        return signs

    def list_(self):
        for d in self.get_task_list():
            print_to_user(d)

    @staticmethod
    def _account_profile(me: User) -> AccountProfile:
        name = " ".join(part for part in (me.first_name, me.last_name) if part)
        return AccountProfile(user_id=me.id, name=name, username=me.username)

    async def _fetch_folders(self, me: User, *, cache_required: bool = False):
        folders = await self._call_telegram_api(
            "messages.GetDialogFilters", self.app.get_folders
        )
        options = []
        for folder in folders:
            rules = _folder_dynamic_rules(folder)
            options.append(
                FolderInfo(
                    id=folder.id,
                    name=folder.name or str(folder.id),
                    dynamic_rules=rules,
                    chat_count=None if rules else len(_explicit_folder_chats(folder)),
                )
            )
        snapshot = FolderSnapshot(updated_at=get_now(), folders=options)
        try:
            self.account_cache.save(me.id, snapshot)
            if cache_required:
                self.account_cache.bind(self._account_profile(me))
        except OSError as exc:
            if cache_required:
                raise WorkerError("无法保存 Folder 缓存，请检查工作目录权限") from exc
            self.log_progress("无法更新 Folder 缓存", level="WARNING")
        return folders, snapshot

    async def refresh_folders(self):
        async with self.client_session():
            me = self.app.me or await self._call_telegram_api(
                "users.GetFullUser", self.app.get_me
            )
            return await self._fetch_folders(me, cache_required=True)

    async def list_folders(self):
        self.log("开始获取对话 Folder...")
        folders, _ = await self.refresh_folders()
        if not folders:
            print_to_user("未找到普通 Folder。")
            return folders

        for folder in folders:
            dynamic_rules = _folder_dynamic_rules(folder)
            if dynamic_rules:
                support = f"不支持动态规则: {'、'.join(dynamic_rules)}"
                chat_count = "-"
            else:
                support = "支持"
                chat_count = str(len(_explicit_folder_chats(folder)))
            print_to_user(
                f"id: {folder.id}, name: {folder.name}, "
                f"chats: {chat_count}, mode: {support}"
            )
        return folders

    def set_me(self, user: User) -> AccountProfile:
        self.user = user
        profile = self._account_profile(user)
        try:
            path = self.get_user_dir(user) / "me.json"
            path.write_text(str(user), encoding="utf-8")
        except OSError:
            self.log("无法更新用户缓存", level="WARNING")
        try:
            self.account_cache.bind(profile)
        except OSError:
            self.log("无法更新账户缓存", level="WARNING")
        return profile

    async def login(
        self,
        num_of_dialogs=20,
        print_chat=True,
        folder: Optional[str] = None,
        *,
        allow_missing_folder: bool = False,
    ):
        self.log_progress("开始登录...")
        app = self.app
        key = app.key
        lock = _LOGIN_ASYNC_LOCKS.get(key)
        if lock is None:
            lock = asyncio.Lock()
            _LOGIN_ASYNC_LOCKS[key] = lock

        async with lock:
            me = _LOGIN_USERS.get(key)
            first_login = me is None
            if first_login or folder is not None:
                async with self.client_session():
                    if me is None:
                        me = await self._call_telegram_api(
                            "users.GetFullUser", app.get_me
                        )
                    if self.on_login is not None:
                        self.on_login(me.id)
                    try:
                        await self._discover_chats(
                            me, num_of_dialogs, print_chat, folder
                        )
                    except FolderNotFound:
                        if not allow_missing_folder:
                            raise
                        warning = f"Folder「{folder}」不存在，已跳过发现并按配置的 chat_id 签到，请重新选择 Folder。"
                        self.log_progress(warning, level="WARNING")
                        if self.folder_warning is not None:
                            self.folder_warning(warning)
                    if first_login:
                        _LOGIN_USERS[key] = me
            else:
                if self.on_login is not None:
                    self.on_login(me.id)
                self.log_progress("检测到同账号已完成登录初始化，复用已有会话信息")
            self.set_me(me)

    async def refresh_chats(self, num_of_dialogs: int, folder: str | None):
        async with self.client_session():
            me = self.app.me
            chats = await self._discover_chats(me, num_of_dialogs, False, folder)
            self.set_me(me)
            return chats

    async def _discover_chats(
        self, me: User, num_of_dialogs: int, print_chat: bool, folder: str | None
    ):
        app = self.app

        selected_folder = None
        if folder is not None:
            folders, _ = await self._fetch_folders(me)
            selected_folder = _select_chat_folder(folders, folder)
            chats = _explicit_folder_chats(selected_folder)
        else:

            async def load_recent():
                return [
                    dialog.chat
                    async for dialog in app.get_dialogs(limit=num_of_dialogs)
                ]

            chats = await self._call_telegram_api("messages.GetDialogs", load_recent)

        # 内存 SQLite 断开即清空。论坛信息只随当前会话复用，不写进对话列表。
        if app.storage.in_memory:
            for chat in chats:
                if chat_has_forum_topics(chat) and isinstance(
                    chat.raw, raw.types.Channel
                ):
                    app.forum_peers[chat.id] = chat.raw

        latest_chats = [
            {
                "id": chat.id,
                "title": chat.title,
                "type": str(chat.type) if chat.type is not None else None,
                "is_forum": bool(chat_has_forum_topics(chat)),
                "username": chat.username,
                "first_name": chat.first_name,
                "last_name": chat.last_name,
            }
            for chat in chats
        ]

        if print_chat:
            if selected_folder is not None:
                print_to_user(
                    f"Folder: id: {selected_folder.id}, name: {selected_folder.name}"
                )
            for chat in chats:
                print_to_user(readable_chat(chat))
                if chat_has_forum_topics(chat):
                    try:
                        topics = await asyncio.wait_for(
                            self.get_forum_topics(chat.id, limit=20),
                            timeout=5,
                        )
                        for topic in topics:
                            print_to_user(f"  {readable_topic(topic)}")
                    except errors.Unauthorized:
                        raise
                    except (asyncio.TimeoutError, errors.RPCError):
                        # 部分聊天不支持论坛主题，当前账户也可能没有读取权限；
                        # 忽略此类错误以保证登录初始化继续执行。
                        pass

        if selected_folder is None:
            save_recent_chats(self.get_user_dir(me), latest_chats)

        return latest_chats

    async def check_account(self):
        async with self.client_session():
            me = await self._call_telegram_api("users.GetFullUser", self.app.get_me)
            return self.set_me(me)

    async def save_login(
        self, me: User, *, replace_existing: bool, sessions: dict[str, str]
    ):
        """普通模式只持久化 SQLite，内存模式仅在当前服务内保留授权。"""
        directory = self._session_dir
        name = self._account
        memory = self.account_cache.in_memory
        target = directory / (name + ".session")
        if memory:
            session = await self.app.export_session_string()
        else:
            await self.app.storage.save()
        old = sessions.get(name)
        exists = old is not None if memory else target.exists()
        if exists and not replace_existing:
            raise WorkerError("该账户已存在，请选择重新登录")
        lease = (
            nullcontext()
            if memory and old is None
            else SESSION_LEASES.acquire(directory, name, old, exclusive=True)
        )
        with lease:
            if memory:
                sessions[name] = session
                self.account_cache = replace(self.account_cache, session_string=session)
            else:
                directory.mkdir(parents=True, exist_ok=True)
                with tempfile.TemporaryDirectory(dir=directory) as tmp:
                    path = pathlib.Path(tmp) / target.name
                    with closing(sqlite3.connect(path)) as db:
                        self.app.storage.conn.backup(db)
                    path.chmod(0o600)
                    path.replace(target)
            if old or not memory:
                forget_client(session_resource_key(directory, name, old))
            self.set_me(me)

    async def logout(self):
        self.log("开始登出...")
        with self.session_lease(exclusive=True):
            try:
                if not await self.app.connect():
                    await self.app.disconnect()
                    await self.app.storage.delete()
                    return None
                await self.app.initialize()
                return await self._call_telegram_api("auth.LogOut", self.app.log_out)
            finally:
                await self.app._rollback_start()
                forget_client(self.app.key)
                self.user = None

    async def send_message(
        self,
        chat_id: Union[int, str],
        text: str,
        delete_after: int = None,
        message_thread_id: Optional[int] = None,
        **kwargs,
    ):
        """
        发送文本消息
        :param chat_id:
        :param text:
        :param delete_after: 秒, 发送消息后进行删除，``None`` 表示不删除, ``0`` 表示立即删除.
        :param message_thread_id: 群组内话题ID
        :param kwargs:
        :return:
        """
        send_kwargs = dict(kwargs)
        if message_thread_id is not None:
            send_kwargs["message_thread_id"] = message_thread_id
        message = await self._call_telegram_api(
            "messages.SendMessage",
            lambda: self.app.send_message(chat_id, text, **send_kwargs),
        )
        if delete_after is not None:
            self.log(
                f"Message「{text}」 to {chat_id} will be deleted after {delete_after} seconds."
            )
            self.log("Waiting...")
            await asyncio.sleep(delete_after)
            await self._call_telegram_api("messages.DeleteMessages", message.delete)
            self.log(f"Message「{text}」 to {chat_id} deleted!")
        return message

    async def send_dice(
        self,
        chat_id: Union[int, str],
        emoji: str = "🎲",
        delete_after: int = None,
        message_thread_id: Optional[int] = None,
        **kwargs,
    ):
        """
        发送DICE类型消息
        :param chat_id:
        :param emoji: Should be one of "🎲", "🎯", "🏀", "⚽", "🎳", or "🎰".
        :param delete_after:
        :param kwargs:
        :return:
        """
        emoji = emoji.strip()
        if emoji not in DICE_EMOJIS:
            self.log(
                f"Warning, emoji should be one of {', '.join(DICE_EMOJIS)}",
                level="WARNING",
            )
        send_kwargs = dict(kwargs)
        if message_thread_id is not None:
            send_kwargs["message_thread_id"] = message_thread_id
        message = await self._call_telegram_api(
            "messages.SendMedia",
            lambda: self.app.send_dice(chat_id, emoji, **send_kwargs),
        )
        if message and delete_after is not None:
            self.log(
                f"Dice「{emoji}」 to {chat_id} will be deleted after {delete_after} seconds."
            )
            self.log("Waiting...")
            await asyncio.sleep(delete_after)
            await self._call_telegram_api("messages.DeleteMessages", message.delete)
            self.log(f"Dice「{emoji}」 to {chat_id} deleted!")
        return message

    async def search_members(
        self, chat_id: Union[int, str], query: str, admin=False, limit=10
    ):
        filter_ = ChatMembersFilter.SEARCH
        if admin:
            filter_ = ChatMembersFilter.ADMINISTRATORS
            query = ""
        async for member in self.app.get_chat_members(
            chat_id, query, limit=limit, filter=filter_
        ):
            yield member

    async def list_members(
        self, chat_id: Union[int, str], query: str = "", admin=False, limit=10
    ):
        async def collect():
            users = []
            async for member in self.search_members(chat_id, query, admin, limit):
                user = User(
                    id=member.user.id,
                    username=member.user.username,
                    first_name=member.user.first_name,
                    last_name=member.user.last_name,
                    is_bot=member.user.is_bot,
                )
                users.append(user)
                if self.interactive:
                    print_to_user(user)
            return users

        async with self.client_session():
            return await self._call_telegram_api("channels.GetParticipants", collect)

    async def get_forum_topics(self, chat_id: Union[int, str], limit: int = 20):
        topics = []

        async def _collect_topics():
            async for topic in self.app.get_forum_topics(chat_id, limit=limit):
                topics.append(topic)
            return topics

        return await self._call_telegram_api("channels.GetForumTopics", _collect_topics)

    async def fetch_topics(self, chat_id: Union[int, str], limit: int):
        async with self.client_session():
            if peer := self.app.forum_peers.get(chat_id):
                await self.app.fetch_peers([peer])
            return await self.get_forum_topics(chat_id, limit=limit)

    async def list_topics(self, chat_id: Union[int, str], limit: int = 20):
        if self.user is None:
            await self.login(print_chat=False)
        async with self.client_session():
            try:
                topics = await self.get_forum_topics(chat_id, limit=limit)
            except errors.Unauthorized:
                raise
            except errors.RPCError as e:
                print_to_user(f"获取话题失败: {e}")
                return []
            if not topics:
                print_to_user("未获取到话题，可能该聊天未开启话题或无权限。")
                return []
            for topic in topics:
                print_to_user(readable_topic(topic))
            return topics

    def export(self):
        with open(self.config_file, "r", encoding="utf-8") as fp:
            data = fp.read()
        return data

    def import_(self, config_str: str):
        with open(self.config_file, "w", encoding="utf-8") as fp:
            fp.write(config_str)

    def ask_one(self):
        raise NotImplementedError

    def ensure_ai_cfg(self):
        cfg_manager = OpenAIConfigManager(self.workdir)
        cfg = cfg_manager.load_config()
        if not cfg or not cfg.get("api_key"):
            if not self.interactive:
                raise WorkerError(OPENAI_USE_PROMPT)
            cfg = cfg_manager.ask_for_config()
        return cfg

    def get_ai_tools(self):
        return AITools(self.ensure_ai_cfg())


class Waiter:
    def __init__(self):
        self.waiting_ids = set()
        self.waiting_counter = Counter()

    def add(self, elm):
        self.waiting_ids.add(elm)
        self.waiting_counter[elm] += 1

    def discard(self, elm):
        self.waiting_ids.discard(elm)
        self.waiting_counter.pop(elm, None)

    def sub(self, elm):
        self.waiting_counter[elm] -= 1
        if self.waiting_counter[elm] <= 0:
            self.discard(elm)

    def clear(self):
        self.waiting_ids.clear()
        self.waiting_counter.clear()

    def __bool__(self):
        return bool(self.waiting_ids)

    def __repr__(self):
        return f"<{self.__class__.__name__}: {self.waiting_counter}>"


class UserSignerWorkerContext(BaseModel):
    model_config = ConfigDict(arbitrary_types_allowed=True)

    waiter: Waiter
    sign_chats: defaultdict[RouteKey, list[SignChatV3]]  # 签到配置列表
    resolved_route_keys: dict[RouteKey, RouteKey]
    chat_messages: defaultdict[
        RouteKey,
        Annotated[
            dict[int, Optional[Message]],
            Field(default_factory=dict),
        ],
    ]  # 收到的消息，key为(chat id, message_thread_id)
    waiting_message: Optional[Message]  # 正在处理的消息


class UserSigner(BaseUserWorker[SignConfigV3]):
    _workdir = ".signer"
    _tasks_dir = "signs"
    cfg_cls = SignConfigV3
    context: UserSignerWorkerContext
    on_sign_result: Callable[[SignResult], None] | None = None
    retry_targets: list[tuple[int, ChatId, int | None]] | None = None
    on_retry_ready: Callable[[asyncio.Event | None], None] | None = None

    def ensure_ctx(self) -> UserSignerWorkerContext:
        return UserSignerWorkerContext(
            waiter=Waiter(),
            sign_chats=defaultdict(list),
            resolved_route_keys={},
            chat_messages=defaultdict(dict),
            waiting_message=None,
        )

    @property
    def sign_record_store(self) -> SignRecordStore:
        return SignRecordStore(self.workdir)

    @staticmethod
    def get_route_key(
        chat_id: ChatId, message_thread_id: Optional[int] = None
    ) -> RouteKey:
        return chat_id, message_thread_id

    async def resolve_chat_route_key(self, chat: SignChatV3) -> RouteKey:
        route_key = self.get_route_key(chat.chat_id, chat.message_thread_id)
        resolved_route_key = self.context.resolved_route_keys.get(route_key)
        if resolved_route_key is not None:
            return resolved_route_key
        if isinstance(chat.chat_id, int):
            resolved_route_key = route_key
        else:
            resolved_chat = await self._call_telegram_api(
                "contacts.ResolveUsername",
                lambda: self.app.get_chat(chat.chat_id),
            )
            resolved_route_key = self.get_route_key(
                resolved_chat.id, chat.message_thread_id
            )
        self.context.resolved_route_keys[route_key] = resolved_route_key
        return resolved_route_key

    def get_runtime_route_key(self, chat: SignChatV3) -> RouteKey:
        route_key = self.get_route_key(chat.chat_id, chat.message_thread_id)
        return self.context.resolved_route_keys.get(route_key, route_key)

    @property
    def sign_record_file(self):
        sign_record_dir = self.task_dir / str(self.user.id)
        make_dirs(sign_record_dir)
        return sign_record_dir / "sign_record.json"

    @property
    def legacy_sign_record_file(self):
        return self.task_dir / "sign_record.json"

    def _ask_actions(
        self, input_: UserInput, available_actions: List[SupportAction] = None
    ) -> List[ActionT]:
        print_to_user(f"{input_.index_str}开始配置<动作>，请按照实际签到顺序配置。")
        available_actions = available_actions or list(SupportAction)
        actions = []
        while True:
            try:
                local_input_ = UserInput()
                print_to_user(f"第{len(actions) + 1}个动作: ")
                for action in available_actions:
                    print_to_user(f"  {action.value}: {action.desc}")
                print_to_user()
                action_str = local_input_("输入对应的数字选择动作: ").strip()
                action = SupportAction(int(action_str))
                if action not in available_actions:
                    raise ValueError(f"不支持的动作: {action}")
                if len(actions) == 0 and action not in [
                    SupportAction.SEND_TEXT,
                    SupportAction.SEND_DICE,
                ]:
                    raise ValueError(
                        f"第一个动作必须为「{SupportAction.SEND_TEXT.desc}」或「{SupportAction.SEND_DICE.desc}」"
                    )
                if action == SupportAction.SEND_TEXT:
                    text = local_input_("输入要发送的文本: ")
                    actions.append(SendTextAction(text=text))
                elif action == SupportAction.SEND_DICE:
                    dice = local_input_("输入要发送的骰子（如 🎲, 🎯）: ")
                    actions.append(SendDiceAction(dice=dice))
                elif action == SupportAction.CLICK_KEYBOARD_BY_TEXT:
                    text_of_btn_to_click = local_input_("键盘中需要点击的按钮文本: ")
                    actions.append(ClickKeyboardByTextAction(text=text_of_btn_to_click))
                elif action == SupportAction.CHOOSE_OPTION_BY_IMAGE:
                    print_to_user(
                        "图片识别将使用大模型回答，请确保大模型支持图片识别。"
                    )
                    prompt = local_input_(
                        "图片题提示词（留空使用默认提示词）: "
                    ).strip()
                    actions.append(ChooseOptionByImageAction(prompt=prompt or None))
                elif action == SupportAction.REPLY_BY_CALCULATION_PROBLEM:
                    print_to_user("计算题将使用大模型回答。")
                    prompt = local_input_(
                        "计算题提示词（留空使用默认提示词）: "
                    ).strip()
                    actions.append(
                        ReplyByCalculationProblemAction(prompt=prompt or None)
                    )
                else:
                    raise ValueError(f"不支持的动作: {action}")
                if local_input_("是否继续添加动作？(y/N)：").strip().lower() != "y":
                    break
            except (ValueError, ValidationError) as e:
                print_to_user("错误: ")
                print_to_user(e)
        input_.incr()
        return actions

    def ask_one(self) -> SignChatV3:
        input_ = UserInput(numbering_lang="chinese_simple")
        chat_id = parse_chat_id_or_username(
            input_("Chat ID（登录时最近对话输出中的ID或@username）: ")
        )
        name = input_("Chat名称（可选）: ")
        use_message_thread = (
            input_("是否发送到话题（message_thread_id）？(y/N)：").strip().lower()
            == "y"
        )
        message_thread_id = None
        if use_message_thread:
            message_thread_id = int(input_("message_thread_id: "))
        actions = self._ask_actions(input_)
        delete_after = (
            input_(
                "等待N秒后删除消息（发送消息后等待进行删除, '0'表示立即删除, 不需要删除直接回车）, N: "
            )
            or None
        )
        if delete_after:
            delete_after = int(delete_after)
        cfgs = {
            "chat_id": chat_id,
            "message_thread_id": message_thread_id,
            "name": name,
            "delete_after": delete_after,
            "actions": actions,
        }
        return SignChatV3.model_validate(cfgs)

    def ask_for_config(self) -> "SignConfigV3":
        chats = []
        i = 1
        print_to_user(f"开始配置任务<{self.task_name}>\n")
        while True:
            print_to_user(f"第{i}个任务: ")
            try:
                chat = self.ask_one()
                print_to_user(chat)
                print_to_user(f"第{i}个任务配置成功\n")
                chats.append(chat)
            except Exception as e:
                print_to_user(e)
                print_to_user("配置失败")
                i -= 1
            continue_ = input("继续配置任务？(y/N)：")
            if continue_.strip().lower() != "y":
                break
            i += 1
        sign_at_prompt = "签到时间（time或crontab表达式，如'06:00:00'或'0 6 * * *'）: "
        sign_at_str = input(sign_at_prompt) or "06:00:00"
        while not (sign_at := self._validate_sign_at(sign_at_str)):
            print_to_user("请输入正确的时间格式")
            sign_at_str = input(sign_at_prompt) or "06:00:00"

        random_seconds_str = input("签到时间误差随机秒数（默认为0）: ") or "0"
        random_seconds = int(float(random_seconds_str))
        config = SignConfigV3.model_validate(
            {
                "chats": chats,
                "sign_at": sign_at,
                "random_seconds": random_seconds,
            }
        )
        if config.requires_ai:
            print_to_user(OPENAI_USE_PROMPT)
        return config

    def _validate_sign_at(self, sign_at_str: str) -> Optional[str]:
        try:
            return parse_sign_schedule(sign_at_str)
        except CroniterBadCronError:
            self.log(f"时间格式错误: {sign_at_str}", level="error")
            return None

    def load_sign_record(self):
        user_id = str(self.user.id)
        store = self.sign_record_store
        if not store.has_records(self.task_name, user_id):
            # 延迟导入旧版 JSON，使现有工作目录无需先显式迁移即可继续使用。
            imported_paths = []
            if store.import_json_file(
                self.task_name,
                user_id,
                self.sign_record_file,
                account=self._account,
            ):
                imported_paths.append(self.sign_record_file)
            if store.import_json_file(
                self.task_name,
                user_id,
                self.legacy_sign_record_file,
                account=self._account,
            ):
                imported_paths.append(self.legacy_sign_record_file)
            if imported_paths:
                joined_paths = ", ".join(str(path) for path in imported_paths)
                self.log(
                    f"检测到旧版签到记录文件，已自动导入 SQLite: {joined_paths}。建议执行 `tg-signer migrate-sign-records` 统一迁移历史记录。",
                    level="WARNING",
                )
        return store.load_records(self.task_name, user_id)

    def persist_sign_record(
        self, sign_record: dict[str, str], sign_date: str, signed_at: str
    ) -> None:
        sign_record[sign_date] = signed_at
        self.sign_record_store.upsert_record(
            self.task_name,
            str(self.user.id),
            sign_date,
            signed_at,
            account=self._account,
        )

    async def sign_a_chat(
        self,
        chat: SignChatV3,
    ):
        if not chat.actions:
            raise ValueError("未配置签到动作")
        target = f"聊天 {chat.chat_id}"
        if chat.name:
            target += f"（{chat.name}）"
        if chat.message_thread_id is not None:
            target += f" 话题 {chat.message_thread_id}"
        self.log_progress(
            f"开始执行 {target}，共 {len(chat.actions)} 个动作",
            diagnostic=f"开始执行: \n{chat}",
        )
        for index, action in enumerate(chat.actions, 1):
            step = f"{chat.chat_id} [{index}/{len(chat.actions)}] {action.action.desc}"
            self.log_progress(
                f"等待处理动作 {step}", diagnostic=f"等待处理动作: {action}"
            )
            await self.wait_for(chat, action)
            self.log_progress(f"处理完成 {step}", diagnostic=f"处理完成: {action}")
            await asyncio.sleep(chat.action_interval)

    async def run(
        self,
        num_of_dialogs=20,
        only_once: bool = False,
        force_rerun: bool = False,
        stop_event: asyncio.Event | None = None,
        folder: Optional[str] = None,
        resume: bool = False,
    ):
        with self.session_lease():
            if self.app.in_memory or self.app.session_string:
                return await self.in_memory_run(
                    num_of_dialogs,
                    only_once=only_once,
                    force_rerun=force_rerun,
                    stop_event=stop_event,
                    folder=folder,
                    resume=resume,
                )
            return await self.normal_run(
                num_of_dialogs,
                only_once=only_once,
                force_rerun=force_rerun,
                stop_event=stop_event,
                folder=folder,
                resume=resume,
            )

    async def in_memory_run(
        self,
        num_of_dialogs=20,
        only_once: bool = False,
        force_rerun: bool = False,
        stop_event: asyncio.Event | None = None,
        folder: Optional[str] = None,
        resume: bool = False,
    ):
        async with self.client_session():
            return await self.normal_run(
                num_of_dialogs,
                only_once=only_once,
                force_rerun=force_rerun,
                stop_event=stop_event,
                folder=folder,
                resume=resume,
            )

    async def _wait_for_retry(self, stop_event: asyncio.Event, seconds: float) -> bool:
        """仅在等待下轮调度时接收重试，避免同账户、同配置启动第二个 Worker。"""
        retry = asyncio.Event()
        self.on_retry_ready(retry)
        waiting = [asyncio.create_task(event.wait()) for event in (stop_event, retry)]
        try:
            await asyncio.wait(
                waiting, timeout=seconds, return_when=asyncio.FIRST_COMPLETED
            )
            return retry.is_set() and not stop_event.is_set()
        finally:
            self.on_retry_ready(None)
            for job in waiting:
                job.cancel()
            await asyncio.gather(*waiting, return_exceptions=True)

    async def normal_run(
        self,
        num_of_dialogs=20,
        only_once: bool = False,
        force_rerun: bool = False,
        stop_event: asyncio.Event | None = None,
        folder: Optional[str] = None,
        resume: bool = False,
    ):
        if self.user is None or folder is not None:
            await self.login(
                num_of_dialogs,
                print_chat=True,
                folder=folder,
                allow_missing_folder=True,
            )

        config = self.load_config(self.cfg_cls)
        chats = list(enumerate(config.chats))
        if self.retry_targets is not None:
            # 同一对话可配置多次，包含不同话题。重试前先核对全部目标，再发送。
            chats = []
            for index, chat_id, topic_id in self.retry_targets:
                if index >= len(config.chats) or (
                    config.chats[index].chat_id,
                    config.chats[index].message_thread_id,
                ) != (chat_id, topic_id):
                    raise WorkerError("签到目标已变更，请核对配置后重新运行")
                chats.append((index, config.chats[index]))
            self.log_progress(f"仅重试上轮失败的 {len(chats)} 个对话")
        if any(chat.requires_ai for _, chat in chats):
            self.ensure_ai_cfg()

        sign_record = self.load_sign_record()
        chat_ids = [chat.chat_id for _, chat in chats]

        async def sign_once(
            targets: list[tuple[int, SignChatV3]],
            *,
            pending: list[tuple[int, SignChatV3]] | None = None,
            failed_chats: list[ChatId] | None = None,
            failed_targets: list[tuple[int, ChatId, int | None]] | None = None,
            total: int | None = None,
        ) -> SignResult:
            # 跨连接重试时保留本轮已完成/已失败的对话，避免重复签到。
            result = SignResult(
                total=len(targets) if total is None else total,
                failed_chats=failed_chats if failed_chats is not None else [],
                failed_targets=failed_targets if failed_targets is not None else [],
            )
            remaining = list(targets) if pending is None else pending
            for index, chat in list(remaining):
                route_key = None
                try:
                    route_key = await self.resolve_chat_route_key(chat)
                    self.context.sign_chats[route_key].append(chat)
                    await self.sign_a_chat(chat)
                except (ConnectionError, TimeoutError, errors.Unauthorized):
                    # 连接异常由账号级循环重试，授权失效由 client_session 终止。
                    raise
                except Exception as exc:
                    result.failed_chats.append(chat.chat_id)
                    result.failed_targets.append(
                        (index, chat.chat_id, chat.message_thread_id)
                    )
                    detail = (
                        str(exc)
                        if isinstance(exc, AIRequestError)
                        else type(exc).__name__
                    )
                    stack = "".join(format_tb(exc.__traceback__)).rstrip()
                    self.log_progress(
                        f"聊天 {chat.chat_id} 签到失败，跳过当前聊天（{type(exc).__name__}）",
                        level="WARNING",
                        diagnostic=f"聊天 {chat.chat_id} 签到失败，跳过当前聊天（{detail}）\n{stack}",
                    )
                finally:
                    if route_key is not None:
                        self.context.chat_messages[route_key].clear()
                remaining.pop(0)
                await asyncio.sleep(config.sign_interval)
            if result.succeeded:
                self.persist_sign_record(sign_record, str(now.date()), now.isoformat())
            self.log_progress(
                f"本轮签到成功 {result.succeeded}/{result.total}，失败 {len(result.failed_chats)}"
            )
            self.sign_record_store.record_stats(
                self.task_name,
                str(self.user.id),
                str(now.date()),
                result.total,
                result.succeeded,
            )
            return result

        def need_sign(last_date_str):
            if force_rerun:
                return True
            if last_date_str not in sign_record:
                return True
            _last_sign_at = datetime.fromisoformat(sign_record[last_date_str])
            self.log_progress(f"上次执行时间: {_last_sign_at}")
            _cron_it = croniter(self._validate_sign_at(config.sign_at), _last_sign_at)
            _next_run: datetime = _cron_it.next(datetime)
            if _next_run > now:
                self.log_progress("当前未到下次执行时间，无需执行")
                return False
            return True

        self.log_progress(f"为以下Chat添加消息回调处理函数：{chat_ids}")
        message_handler = MessageHandler(self.on_message, filters.chat(chat_ids))
        edited_handler = EditedMessageHandler(
            self.on_edited_message,
            filters.chat(chat_ids),
        )
        retry_chats = None
        next_run = None
        pending_round: dict[str, Any] | None = None
        while stop_event is None or not stop_event.is_set():
            try:
                async with self.client_session():
                    async with self.registered_handlers(
                        message_handler,
                        edited_handler,
                    ):
                        now = get_now()
                        self.log_progress(f"当前时间: {now}")
                        # 跨日恢复时，按最近一次成功记录判断是否已经到达下个 Cron 时间。
                        last_date = (
                            max(sign_record)
                            if resume and sign_record
                            else str(now.date())
                        )
                        self.context = self.ensure_ctx()
                        if pending_round is not None:
                            self.log_progress(
                                f"连接恢复，继续本轮剩余的 {len(pending_round['pending'])} 个对话"
                            )
                            result = await sign_once(
                                pending_round["pending"],
                                pending=pending_round["pending"],
                                failed_chats=pending_round["failed_chats"],
                                failed_targets=pending_round["failed_targets"],
                                total=pending_round["total"],
                            )
                            if pending_round["is_retry"]:
                                # 任务详情仍展示整轮汇总，日统计按实际尝试次数累计。
                                result.total = len(chats)
                            pending_round = None
                        elif retry_chats is not None:
                            self.log_progress(
                                f"仅重试上轮失败的 {len(retry_chats)} 个对话"
                            )
                            pending_round = {
                                "pending": list(retry_chats),
                                "failed_chats": [],
                                "failed_targets": [],
                                "total": len(retry_chats),
                                "is_retry": True,
                            }
                            result = await sign_once(
                                retry_chats,
                                pending=pending_round["pending"],
                                failed_chats=pending_round["failed_chats"],
                                failed_targets=pending_round["failed_targets"],
                                total=pending_round["total"],
                            )
                            # 任务详情仍展示整轮汇总，日统计按实际尝试次数累计。
                            result.total = len(chats)
                            pending_round = None
                        elif need_sign(last_date):
                            pending_round = {
                                "pending": list(chats),
                                "failed_chats": [],
                                "failed_targets": [],
                                "total": len(chats),
                                "is_retry": False,
                            }
                            result = await sign_once(
                                chats,
                                pending=pending_round["pending"],
                                failed_chats=pending_round["failed_chats"],
                                failed_targets=pending_round["failed_targets"],
                                total=pending_round["total"],
                            )
                            pending_round = None
                        else:
                            result = None
                        if result and self.on_sign_result:
                            self.on_sign_result(result)
                        resume = False

            except OSError as e:
                logger.exception(e)
                self.log_progress("连接异常，30 秒后重试", level="WARNING")
                if await self.sleep_or_stop(stop_event, 30):
                    break
                continue

            if only_once:
                return result
            if retry_chats is None:
                cron_it = croniter(self._validate_sign_at(config.sign_at), now)
                next_run = cron_it.next(datetime) + timedelta(
                    seconds=random.randint(0, int(config.random_seconds))
                )
            self.log_progress(f"下次运行时间: {next_run}")
            if self.on_schedule:
                self.on_schedule(next_run)
            seconds = max(0, (next_run - get_now()).total_seconds())
            retry_chats = None
            if result and result.failed_targets and self.on_retry_ready and stop_event:
                if await self._wait_for_retry(stop_event, seconds):
                    retry_chats = [
                        (i, config.chats[i]) for i, _, _ in result.failed_targets
                    ]
            elif await self.sleep_or_stop(stop_event, seconds):
                break
            if self.on_schedule:
                self.on_schedule(None)

    async def run_once(self, num_of_dialogs, folder: Optional[str] = None):
        return await self.run(
            num_of_dialogs,
            only_once=True,
            force_rerun=True,
            folder=folder,
        )

    async def send_text(
        self,
        chat_id: Union[int, str],
        text: str,
        delete_after: int = None,
        message_thread_id: Optional[int] = None,
        **kwargs,
    ):
        if self.user is None:
            await self.login(print_chat=False)
        async with self.client_session():
            return await self.send_message(
                chat_id,
                text,
                delete_after,
                message_thread_id=message_thread_id,
                **kwargs,
            )

    async def send_dice_cli(
        self,
        chat_id: Union[str, int],
        emoji: str = "🎲",
        delete_after: int = None,
        message_thread_id: Optional[int] = None,
        **kwargs,
    ):
        if self.user is None:
            await self.login(print_chat=False)
        async with self.client_session():
            return await self.send_dice(
                chat_id,
                emoji,
                delete_after,
                message_thread_id=message_thread_id,
                **kwargs,
            )

    async def _on_message(self, client: Client, message: Message):
        message_thread_id = getattr(message, "message_thread_id", None)
        route_key = self.get_route_key(message.chat.id, message_thread_id)
        chats = self.context.sign_chats.get(route_key)
        if not chats and message_thread_id is not None:
            route_key = self.get_route_key(message.chat.id, None)
            chats = self.context.sign_chats.get(route_key)
        if not chats:
            self.log("忽略意料之外的聊天", level="WARNING")
            return
        self.context.chat_messages[route_key][message.id] = message

    async def on_message(self, client: Client, message: Message):
        self.log(
            f"收到来自「{message.from_user.username or message.from_user.id}」的消息: {readable_message(message)}"
        )
        await self._on_message(client, message)

    async def on_edited_message(self, client, message: Message):
        self.log(
            f"收到来自「{message.from_user.username or message.from_user.id}」对消息的更新，消息: {readable_message(message)}"
        )
        # 避免更新正在处理的消息，等待处理完成
        while (
            self.context.waiting_message
            and self.context.waiting_message.id == message.id
        ):
            await asyncio.sleep(0.3)
        await self._on_message(client, message)

    async def _click_keyboard_by_text(
        self, action: ClickKeyboardByTextAction, message: Message
    ):
        if reply_markup := message.reply_markup:
            if isinstance(reply_markup, InlineKeyboardMarkup):
                flat_buttons = (b for row in reply_markup.inline_keyboard for b in row)
                option_to_btn: dict[str, InlineKeyboardButton] = {}
                for btn in flat_buttons:
                    option_to_btn[btn.text] = btn
                    if action.text in btn.text:
                        self.log(f"点击按钮: {btn.text}")
                        await self.request_callback_answer(
                            self.app,
                            message.chat.id,
                            message.id,
                            btn.callback_data,
                        )
                        return True
        return False

    async def _reply_by_calculation_problem(
        self, action: ReplyByCalculationProblemAction, message
    ):
        text = _get_message_text(message)
        if text:
            self.log("检测到文本回复，尝试调用大模型进行计算题回答")
            self.log(f"问题: \n{text}")
            option_to_btn = {}
            buttons = _get_inline_keyboard_buttons(message)
            if buttons:
                option_to_btn = {
                    _normalize_option_text(btn.text): btn for btn in buttons
                }
            query = text
            if option_to_btn:
                options = [btn.text for btn in option_to_btn.values()]
                query = (
                    f"{text}\n\n"
                    f"可选答案：{json.dumps(options, ensure_ascii=False)}\n"
                    "请只从可选答案中选择最匹配的一项，并原样回复该选项文本。"
                )
            answer = await self.get_ai_tools().calculate_problem(
                query, sys_prompt=action.prompt
            )
            answer = answer.strip()
            self.log(f"回答为: {answer}")
            if option_to_btn:
                normalized_answer = _normalize_option_text(answer)
                target_btn = option_to_btn.get(normalized_answer)
                if not target_btn:
                    # 保留原样匹配的优先级，兼容模型为答案添加成对引号。
                    for opening, closing in [
                        ('"', '"'),
                        ("'", "'"),
                        ("“", "”"),
                        ("‘", "’"),
                        ("`", "`"),
                    ]:
                        if (
                            len(normalized_answer) >= 2
                            and normalized_answer.startswith(opening)
                            and normalized_answer.endswith(closing)
                        ):
                            target_btn = option_to_btn.get(normalized_answer[1:-1])
                            break
                if not target_btn:
                    self.log("未找到匹配的按钮", level="WARNING")
                    return False
                if not target_btn.callback_data:
                    self.log("匹配的按钮没有 callback_data，无法点击", level="WARNING")
                    return False
                self.log(f"点击按钮: {target_btn.text}")
                await self.request_callback_answer(
                    self.app,
                    message.chat.id,
                    message.id,
                    target_btn.callback_data,
                )
                return True
            await self.send_message(
                message.chat.id,
                answer,
                message_thread_id=getattr(message, "message_thread_id", None),
            )
            return True
        return False

    def _find_previous_photo_message(self, messages: list[Message], message: Message):
        try:
            message_index = next(
                index for index, item in enumerate(messages) if item is message
            )
        except StopIteration:
            return None
        for previous_message in reversed(messages[:message_index]):
            if previous_message and previous_message.photo:
                return previous_message
        return None

    async def _choose_option_by_image(
        self,
        action: ChooseOptionByImageAction,
        message,
        previous_messages: list[Message] = None,
    ):
        buttons = _get_inline_keyboard_buttons(message)
        photo_message = message
        if buttons and not message.photo and previous_messages:
            photo_message = self._find_previous_photo_message(
                previous_messages, message
            )
        if buttons and photo_message and photo_message.photo:
            options = [btn.text for btn in buttons]
            self.log("检测到图片，尝试调用大模型进行图片识别并选择选项")
            image_buffer: BinaryIO = await self.app.download_media(
                photo_message.photo.file_id, in_memory=True
            )
            image_buffer.seek(0)
            image_bytes = image_buffer.read()
            query = _get_message_text(message) or "选择正确的选项"
            result_index = await self.get_ai_tools().choose_option_by_image(
                image_bytes,
                query,
                list(enumerate(options)),
                sys_prompt=action.prompt,
            )
            if result_index < 0 or result_index >= len(buttons):
                self.log("图片识别返回的选项序号无效", level="WARNING")
                return False
            target_btn = buttons[result_index]
            self.log(f"选择结果为: {target_btn.text}")
            if not target_btn.callback_data:
                self.log("匹配的按钮没有 callback_data，无法点击", level="WARNING")
                return False
            await self.request_callback_answer(
                self.app,
                message.chat.id,
                message.id,
                target_btn.callback_data,
            )
            return True
        return False

    async def wait_for(self, chat: SignChatV3, action: ActionT, timeout=10):
        if isinstance(action, SendTextAction):
            return await self.send_message(
                chat.chat_id,
                action.text,
                chat.delete_after,
                message_thread_id=chat.message_thread_id,
            )
        elif isinstance(action, SendDiceAction):
            return await self.send_dice(
                chat.chat_id,
                action.dice,
                chat.delete_after,
                message_thread_id=chat.message_thread_id,
            )
        route_key = self.get_runtime_route_key(chat)
        self.context.waiter.add(route_key)
        try:
            start = time.perf_counter()
            last_message = None
            while time.perf_counter() - start < timeout:
                await asyncio.sleep(0.3)
                messages_dict = self.context.chat_messages.get(route_key)
                if not messages_dict:
                    continue
                messages = list(messages_dict.values())
                # 暂无新消息
                if messages[-1] == last_message:
                    continue
                last_message = messages[-1]
                for message in messages:
                    if message is None:
                        continue
                    self.context.waiting_message = message
                    ok = False
                    if isinstance(action, ClickKeyboardByTextAction):
                        ok = await self._click_keyboard_by_text(action, message)
                    elif isinstance(action, ReplyByCalculationProblemAction):
                        ok = await self._reply_by_calculation_problem(action, message)
                    elif isinstance(action, ChooseOptionByImageAction):
                        ok = await self._choose_option_by_image(
                            action, message, messages
                        )
                    if ok:
                        # 保留消息 ID 的位置，以便处理后续编辑。
                        self.context.chat_messages[route_key][message.id] = None
                        return None
                    self.log(f"忽略消息: {readable_message(message)}")
            raise WorkerError("等待签到消息超时")
        finally:
            self.context.waiter.sub(route_key)
            self.context.waiting_message = None

    async def request_callback_answer(
        self,
        client: Client,
        chat_id: Union[int, str],
        message_id: int,
        callback_data: Union[str, bytes],
        **kwargs,
    ):
        try:
            await self._call_telegram_api(
                "messages.GetBotCallbackAnswer",
                lambda: client.request_callback_answer(
                    chat_id,
                    message_id,
                    callback_data=callback_data,
                    **kwargs,
                ),
            )
            self.log("点击完成")
        except (errors.BadRequest, TimeoutError) as exc:
            raise WorkerError("签到按钮回调失败") from exc

    async def schedule_messages(
        self,
        chat_id: Union[int, str],
        text: str,
        crontab: str = None,
        next_times: int = 1,
        random_seconds: int = 0,
        message_thread_id: Optional[int] = None,
    ):
        now = get_now()
        it = croniter(crontab, start_time=now)
        if self.user is None:
            await self.login(print_chat=False)
        results = []
        async with self.client_session():
            for n in range(next_times):
                next_dt: datetime = it.next(ret_type=datetime) + timedelta(
                    seconds=random.randint(0, random_seconds)
                )
                results.append({"at": next_dt.isoformat(), "text": text})
                await self._call_telegram_api(
                    "messages.SendScheduledMessage",
                    lambda schedule_date=next_dt: self.app.send_message(
                        chat_id,
                        text,
                        schedule_date=schedule_date,
                        message_thread_id=message_thread_id,
                    ),
                )
                await asyncio.sleep(0.1)
                if self.interactive:
                    print_to_user(f"已配置次数：{n + 1}")
                elif next_times > 1:
                    self.log_progress(f"定时消息已创建 {n + 1}/{next_times}")
        self.log_progress(f"已配置定时发送消息，次数{next_times}")
        return results

    async def get_schedule_messages(self, chat_id: Union[int, str]):
        if self.user is None:
            await self.login(print_chat=False)
        async with self.client_session():
            messages = await self._call_telegram_api(
                "messages.GetScheduledHistory",
                lambda: self.app.get_scheduled_messages(chat_id),
            )
            for message in messages:
                print_to_user(f"{message.date}: {message.text}")
            return messages


class UserMonitor(BaseUserWorker[MonitorConfig]):
    _workdir = ".monitor"
    _tasks_dir = "monitors"
    cfg_cls = MonitorConfig
    config: MonitorConfig

    def ask_one(self):
        input_ = UserInput()
        chat_id = (input_("Chat ID（登录时最近对话输出中的ID）: ")).strip()
        if not chat_id.startswith("@"):
            chat_id = int(chat_id)
        rules = ["exact", "contains", "regex", "all"]
        while rule := (input_(f"匹配规则({', '.join(rules)}): ") or "exact"):
            if rule in rules:
                break
            print_to_user("不存在的规则, 请重新输入!")
        rule_value = None
        if rule != "all":
            while not (rule_value := input_("规则值（不可为空）: ")):
                print_to_user("不可为空！")
                continue
        from_user_ids = (
            input_(
                "只匹配来自特定用户ID的消息（多个用逗号隔开, 匹配所有用户直接回车）: "
            )
            or None
        )
        always_ignore_me = input_("总是忽略自己发送的消息（y/N）: ").lower() == "y"
        ignore_sender_chat = (
            input_("忽略以频道或群组身份发送的消息（y/N）: ").lower() == "y"
        )
        if from_user_ids:
            from_user_ids = [
                i if i.startswith("@") else int(i) for i in from_user_ids.split(",")
            ]
        default_send_text = input_("默认发送文本（不需要则回车）: ") or None
        ai_reply = False
        ai_prompt = None
        use_ai_reply = input_("是否使用AI进行回复(y/N): ") or "n"
        if use_ai_reply.lower() == "y":
            ai_reply = True
            while not (ai_prompt := input_("输入你的提示词（作为`system prompt`）: ")):
                print_to_user("不可为空！")
                continue
            print_to_user(OPENAI_USE_PROMPT)

        send_text_search_regex = None
        if not ai_reply:
            send_text_search_regex = (
                input_("从消息中提取发送文本的正则表达式（不需要则直接回车）: ") or None
            )
        send_text_template = None
        if send_text_search_regex:
            send_text_template = (
                input_(
                    "发送文本模板（可用{extracted}/{group1}/命名分组；不需要则直接回车）: "
                )
                or None
            )

        reply_to_message = False
        if (
            default_send_text
            or ai_reply
            or send_text_search_regex
            or send_text_template
        ):
            delete_after = (
                input_(
                    "发送消息后等待N秒进行删除（'0'表示立即删除, 不需要删除直接回车）， N: "
                )
                or None
            )
            if delete_after:
                delete_after = int(delete_after)
            forward_to_chat_id = (
                input_("转发消息到该聊天ID，默认为消息来源：")
            ).strip()
            if forward_to_chat_id:
                if not forward_to_chat_id.startswith("@"):
                    forward_to_chat_id = int(forward_to_chat_id)
            else:
                forward_to_chat_id = None
            reply_to_message = (
                input_("在原对话中引用回复匹配到的消息（y/N）: ").lower() == "y"
            )
        else:
            delete_after = None
            forward_to_chat_id = None

        push_via_server_chan = (
            input_("是否通过Server酱推送消息(y/N): ") or "n"
        ).lower() == "y"
        server_chan_send_key = None
        if push_via_server_chan:
            server_chan_send_key = (
                input_(
                    "Server酱的SendKey（不填将从环境变量`SERVER_CHAN_SEND_KEY`读取）: "
                )
                or None
            )

        forward_to_external = (
            input_("是否需要转发到外部（UDP, Http）(y/N): ").lower() == "y"
        )
        external_forwards = None
        if forward_to_external:
            external_forwards = []
            if input_("是否需要转发到UDP(y/N): ").lower() == "y":
                addr = input_("请输入UDP服务器地址和端口（形如`127.0.0.1:1234`）: ")
                host, port = addr.split(":")
                external_forwards.append(
                    {
                        "host": host,
                        "port": int(port),
                    }
                )

            if input_("是否需要转发到Http(y/N): ").lower() == "y":
                url = input_("请输入Http地址（形如`http://127.0.0.1:1234`）: ")
                external_forwards.append(
                    {
                        "url": url,
                    }
                )

        return MatchConfig.model_validate(
            {
                "chat_id": chat_id,
                "rule": rule,
                "rule_value": rule_value,
                "from_user_ids": from_user_ids,
                "always_ignore_me": always_ignore_me,
                "ignore_sender_chat": ignore_sender_chat,
                "reply_to_message": reply_to_message,
                "default_send_text": default_send_text,
                "ai_reply": ai_reply,
                "ai_prompt": ai_prompt,
                "send_text_search_regex": send_text_search_regex,
                "send_text_template": send_text_template,
                "delete_after": delete_after,
                "forward_to_chat_id": forward_to_chat_id,
                "push_via_server_chan": push_via_server_chan,
                "server_chan_send_key": server_chan_send_key,
                "external_forwards": external_forwards,
            }
        )

    def ask_for_config(self) -> "MonitorConfig":
        i = 1
        print_to_user(f"开始配置任务<{self.task_name}>")
        print_to_user(
            "聊天chat id和用户user id均同时支持整数id和字符串username, username必须以@开头，如@neo"
        )
        match_cfgs = []
        while True:
            print_to_user(f"\n配置第{i}个监控项")
            try:
                match_cfgs.append(self.ask_one())
            except Exception as e:
                print_to_user(e)
                print_to_user("配置失败")
                i -= 1
            continue_ = input("继续配置？(y/N)：")
            if continue_.strip().lower() != "y":
                break
            i += 1
        config = MonitorConfig(match_cfgs=match_cfgs)
        if config.requires_ai:
            print_to_user(OPENAI_USE_PROMPT)
        return config

    @classmethod
    async def udp_forward(cls, f: UDPForward, message: Message):
        data = str(message).encode("utf-8")
        loop = asyncio.get_running_loop()
        transport, protocol = await loop.create_datagram_endpoint(
            lambda: _UDPProtocol(), remote_addr=(f.host, f.port)
        )
        try:
            transport.sendto(data)
        finally:
            transport.close()

    @classmethod
    async def http_api_callback(cls, f: HttpCallback, message: Message):
        headers = f.headers or {}
        headers.update({"Content-Type": "application/json"})
        content = str(message).encode("utf-8")
        async with httpx2.AsyncClient() as client:
            await client.post(
                str(f.url),
                content=content,
                headers=headers,
                timeout=10,
            )

    async def forward_to_external(self, match_cfg: MatchConfig, message: Message):
        if not match_cfg.external_forwards:
            return
        for forward in match_cfg.external_forwards:
            self.log(f"转发消息至{forward}")
            if isinstance(forward, UDPForward):
                asyncio.create_task(
                    self.udp_forward(
                        forward,
                        message,
                    )
                )
            elif isinstance(forward, HttpCallback):
                asyncio.create_task(
                    self.http_api_callback(
                        forward,
                        message,
                    )
                )

    async def on_message(self, client, message: Message):
        for match_cfg in self.config.match_cfgs:
            if not match_cfg.match(message):
                continue
            self.log_progress(
                f"聊天 {message.chat.id} 匹配到监控项",
                diagnostic=f"匹配到监控项：{match_cfg}",
            )
            await self.forward_to_external(match_cfg, message)
            try:
                send_text = await self.get_send_text(match_cfg, message)
                if not send_text:
                    self.log("发送内容为空", level="WARNING")
                else:
                    forward_to_chat_id = match_cfg.forward_to_chat_id or message.chat.id
                    self.log(f"发送文本：{send_text}至{forward_to_chat_id}")
                    reply = {}
                    if match_cfg.should_reply_to_message(message.chat):
                        reply["reply_parameters"] = ReplyParameters(
                            message_id=message.id
                        )
                        reply["message_thread_id"] = message.message_thread_id
                    await self.send_message(
                        forward_to_chat_id,
                        send_text,
                        delete_after=match_cfg.delete_after,
                        **reply,
                    )

                if match_cfg.push_via_server_chan:
                    server_chan_send_key = (
                        match_cfg.server_chan_send_key
                        or os.environ.get("SERVER_CHAN_SEND_KEY")
                    )
                    if not server_chan_send_key:
                        self.log("未配置Server酱的SendKey", level="WARNING")
                    else:
                        await sc_send(
                            server_chan_send_key,
                            f"匹配到监控项：{match_cfg.chat_id}",
                            f"消息内容为:\n\n{message.text}",
                        )
            except (IndexError, ValueError) as e:
                logger.exception(e)

    async def get_send_text(self, match_cfg: MatchConfig, message: Message) -> str:
        send_text = match_cfg.get_send_text(message.text)
        if match_cfg.ai_reply and match_cfg.ai_prompt:
            send_text = await self.get_ai_tools().get_reply(
                match_cfg.ai_prompt,
                message.text,
            )
        return send_text

    async def run(
        self,
        num_of_dialogs=20,
        stop_event: asyncio.Event | None = None,
        folder: Optional[str] = None,
    ):
        with self.session_lease():
            if self.user is None:
                await self.login(num_of_dialogs, print_chat=True, folder=folder)

            cfg = self.load_config(self.cfg_cls)
            if cfg.requires_ai:
                self.ensure_ai_cfg()

            handler = MessageHandler(
                self.on_message,
                filters.text & filters.chat(cfg.chat_ids),
            )
            async with self.client_session():
                async with self.registered_handlers(handler):
                    self.log_progress("开始监控...")
                    await self.wait_until_stopped(stop_event)


class _UDPProtocol(asyncio.DatagramProtocol):
    """内部使用的UDP协议处理类"""

    def __init__(self):
        self.transport = None

    def connection_made(self, transport):
        self.transport = transport

    def datagram_received(self, data, addr):
        pass  # 不需要处理接收的数据

    def error_received(self, exc):
        print(f"UDP error received: {exc}")
