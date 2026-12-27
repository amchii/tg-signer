import hashlib
import json
import os
import re
import sqlite3
import tempfile
from collections import deque
from contextlib import closing
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable, Literal, Optional

from croniter import croniter
from pydantic import BaseModel, Field, ValidationError

from tg_signer.automation.config_io import (
    ConfigFormatError,
    automation_path,
    dump_yaml,
    parse_yaml,
    read_automation,
)
from tg_signer.config import (
    AutomationConfig,
    BaseJSONConfig,
    MonitorConfig,
    SignConfigV3,
    parse_sign_schedule,
)
from tg_signer.sign_record_store import SignRecordStore
from tg_signer.utils import get_now

ConfigKind = Literal["signer", "monitor", "automation"]

CONFIG_META: dict[ConfigKind, tuple[str, type[BaseJSONConfig]]] = {
    "signer": ("signs", SignConfigV3),
    "monitor": ("monitors", MonitorConfig),
    "automation": ("automations", AutomationConfig),
}
MAX_LOG_TAIL = 2_000
MAX_RUN_LOG_TAIL = 500


@dataclass(frozen=True)
class ConfigEntry:
    name: str
    path: Path
    updated_from_old: bool
    payload: dict[str, Any]
    cfg: BaseJSONConfig
    yaml_source: str | None = None


@dataclass(frozen=True)
class UserInfo:
    user_id: str
    data: dict[str, Any]
    latest_chats: list[dict[str, Any]]


@dataclass(frozen=True)
class SignRecord:
    task: str
    user_id: Optional[str]
    records: list[tuple[str, str]]
    source: Literal["sqlite", "json"]


def get_workdir(workdir: Path | str, *, create: bool = False) -> Path:
    path = Path(workdir).expanduser().resolve()
    if create:
        path.mkdir(parents=True, exist_ok=True)
    return path


def validate_resource_name(name: str) -> str:
    normalized = name.strip()
    if not normalized or normalized in {".", ".."}:
        raise ValueError("名称不能为空或使用 '.'、'..'")
    if "\x00" in normalized or "/" in normalized or "\\" in normalized:
        raise ValueError("名称不能包含路径分隔符")
    if Path(normalized).is_absolute():
        raise ValueError("名称不能是绝对路径")
    return normalized


def _ensure_within(path: Path, root: Path) -> Path:
    resolved_root = root.resolve()
    resolved_path = path.resolve()
    if not resolved_path.is_relative_to(resolved_root):
        raise ValueError("目标路径超出允许目录")
    return resolved_path


def config_root(kind: ConfigKind, workdir: Path | str) -> Path:
    try:
        directory, _ = CONFIG_META[kind]
    except KeyError as exc:
        raise ValueError(f"不支持的配置类型: {kind}") from exc
    return get_workdir(workdir) / directory


def config_path(kind: ConfigKind, name: str, workdir: Path | str) -> Path:
    safe_name = validate_resource_name(name)
    root = config_root(kind, workdir)
    directory = root / safe_name
    path = (
        automation_path(directory)
        if kind == "automation"
        else directory / "config.json"
    )
    return _ensure_within(path, root)


def list_accounts(session_dir: Path) -> list[str]:
    """只列出当前会话模式可用的文件名，不打开会话或验证登录。"""
    suffix = ".session"
    if not session_dir.is_dir():
        return []
    names = []
    for path in session_dir.iterdir():
        if not path.name.endswith(suffix) or path.is_symlink() or not path.is_file():
            continue
        name = path.name.removesuffix(suffix)
        try:
            if validate_resource_name(name) == name:
                names.append(name)
        except ValueError:
            continue
    return sorted(names, key=str.casefold)


def list_task_names(kind: ConfigKind, workdir: Path | str) -> list[str]:
    root = config_root(kind, workdir)
    if not root.is_dir():
        return []
    return sorted(
        path.name
        for path in root.iterdir()
        if path.is_dir()
        and not path.is_symlink()
        and (
            automation_path(path) if kind == "automation" else path / "config.json"
        ).is_file()
    )


def atomic_json_write(
    path: Path, payload: dict[str, Any] | list[dict[str, Any]]
) -> None:
    atomic_text_write(path, json.dumps(payload, ensure_ascii=False, indent=2) + "\n")


def atomic_text_write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temp_path: Path | None = None
    try:
        with tempfile.NamedTemporaryFile(
            "w",
            encoding="utf-8",
            dir=path.parent,
            prefix=f".{path.name}.",
            suffix=".tmp",
            delete=False,
        ) as file_obj:
            temp_path = Path(file_obj.name)
            file_obj.write(text)
            file_obj.flush()
            os.fsync(file_obj.fileno())
        os.replace(temp_path, path)
    finally:
        if temp_path is not None and temp_path.exists():
            temp_path.unlink()


def load_server_preferences(workdir: Path) -> dict:
    path = workdir / "server_settings.json"
    return json.loads(path.read_text(encoding="utf-8")) if path.is_file() else {}


def save_server_preferences(workdir: Path, data: dict) -> None:
    atomic_json_write(workdir / "server_settings.json", data)


class FolderInfo(BaseModel):
    id: int
    name: str
    dynamic_rules: list[str]
    chat_count: int | None


class FolderSnapshot(BaseModel):
    updated_at: datetime | None = None
    folders: list[FolderInfo] = Field(default_factory=list)


class ChatSnapshot(BaseModel):
    updated_at: datetime | None = None
    chats: list[dict[str, Any]] = Field(default_factory=list)


def load_recent_chats(user_dir: Path) -> ChatSnapshot:
    try:
        with (user_dir / "latest_chats.json").open(encoding="utf-8") as file_obj:
            modified = os.fstat(file_obj.fileno()).st_mtime
            return ChatSnapshot(
                updated_at=datetime.fromtimestamp(modified, timezone.utc),
                chats=json.load(file_obj),
            )
    except (OSError, ValueError):
        return ChatSnapshot()


def save_recent_chats(user_dir: Path, chats: list[dict[str, Any]]) -> None:
    atomic_json_write(user_dir / "latest_chats.json", chats)


class AccountProfile(BaseModel):
    user_id: int = Field(gt=0)
    name: str
    username: str | None = None


@dataclass(frozen=True)
class AccountCache:
    workdir: Path
    session_dir: Path
    account: str
    in_memory: bool
    session_string: str | None = field(repr=False)

    @property
    def profile_path(self) -> Path:
        # 同名账户可能来自不同的会话目录。显式会话只使用摘要，绝不写入原文。
        if self.session_string:
            identity = f"fixed:{self.session_string}"
        else:
            identity = str(self.session_dir.resolve() / (self.account + ".session"))
        key = hashlib.sha256(identity.encode()).hexdigest()
        return self.workdir / "users" / ".accounts" / f"{key}.json"

    def _revision(self) -> str:
        if self.session_string:
            return "fixed"
        stat = (self.session_dir / (self.account + ".session")).stat()
        return f"{stat.st_ino}:0"

    def profile(self) -> AccountProfile | None:
        try:
            data = json.loads(self.profile_path.read_text(encoding="utf-8"))
            if data["revision"] == self._revision():
                return AccountProfile.model_validate(data["profile"])
        except (OSError, ValueError, KeyError, TypeError):
            pass
        return None

    def bind(self, profile: AccountProfile) -> None:
        if self.in_memory and not self.session_string:
            return
        atomic_json_write(
            self.profile_path,
            {"profile": profile.model_dump(), "revision": self._revision()},
        )

    def read(self) -> FolderSnapshot:
        profile = self.profile()
        if profile is not None:
            path = self.workdir / "users" / str(profile.user_id) / "folders.json"
            try:
                return FolderSnapshot.model_validate_json(path.read_bytes())
            except (OSError, ValueError):
                pass
        return FolderSnapshot()

    def save(self, user_id: int, snapshot: FolderSnapshot) -> None:
        path = self.workdir / "users" / str(user_id) / "folders.json"
        atomic_json_write(path, snapshot.model_dump(mode="json"))


def load_config(kind: ConfigKind, name: str, workdir: Path | str) -> ConfigEntry:
    path = config_path(kind, name, workdir)
    if not path.is_file():
        raise FileNotFoundError(f"配置不存在: {kind}/{name}")
    yaml_source = None
    if kind == "automation":
        raw, yaml_source = read_automation(path)
    else:
        raw = json.loads(path.read_text(encoding="utf-8"))
    cfg_cls = CONFIG_META[kind][1]
    loaded = cfg_cls.load(raw)
    if loaded is None:
        raise ValueError(f"无法解析配置: {kind}/{name}")
    cfg, from_old = loaded
    if from_old:
        atomic_json_write(path, cfg.to_jsonable())
    return ConfigEntry(
        name=validate_resource_name(name),
        path=path,
        updated_from_old=from_old,
        payload=cfg.to_jsonable(),
        cfg=cfg,
        yaml_source=yaml_source,
    )


def preview_schedule(expression: str, *, daily: bool = False) -> dict:
    now = get_now()
    expr = parse_sign_schedule(expression) if daily else expression
    iterator = croniter(expr, now)
    return {
        "timezone": str(now.tzinfo),
        "times": [iterator.next(datetime).isoformat() for _ in range(5)],
    }


def _check_patterns(config: BaseJSONConfig) -> None:
    try:
        if isinstance(config, MonitorConfig):
            for item in config.match_cfgs:
                if item.rule != "all" and item.rule_value is None:
                    raise ConfigFormatError("请填写监控匹配值")
                if item.rule == "regex":
                    re.compile(item.rule_value)
                if item.send_text_search_regex:
                    re.compile(item.send_text_search_regex)
        if isinstance(config, AutomationConfig):
            for rule in config.rules:
                if rule.filters and rule.filters.text_rule == "regex":
                    re.compile(rule.filters.text_value or "")
                for trigger in rule.triggers:
                    if trigger.type == "timer" and trigger.params.cron:
                        croniter(trigger.params.cron)
    except re.error as exc:
        raise ConfigFormatError(f"请检查正则表达式（{exc.msg}）") from exc


def validate_config(
    kind: ConfigKind,
    content: dict[str, Any] | str | BaseJSONConfig,
) -> BaseJSONConfig:
    cfg_cls = CONFIG_META[kind][1]
    if isinstance(content, BaseJSONConfig):
        if not isinstance(content, cfg_cls):
            raise ValueError(f"配置类型与 {kind} 不匹配")
        return content
    data = content
    if isinstance(content, str):
        data = parse_yaml(content) if kind == "automation" else json.loads(content)
    if kind == "automation" and (not isinstance(data, dict) or "rules" not in data):
        raise ConfigFormatError("自动化配置需要 rules 列表")
    loaded = cfg_cls.load(data)
    if loaded is None:
        # load 负责历史格式兼容，失败时再由当前模型给出具体字段。
        try:
            cfg_cls.model_validate(data)
        except ValidationError as exc:
            error = exc.errors(include_input=False)[0]
            location = ".".join(map(str, error["loc"]))
            raise ConfigFormatError(
                f"请检查配置字段 {location}（{error['type']}）"
            ) from exc
        raise ValueError("配置校验失败")
    config = loaded[0]
    if isinstance(config, SignConfigV3):
        parse_sign_schedule(config.sign_at)
    _check_patterns(config)
    return config


def save_config(
    kind: ConfigKind,
    name: str,
    content: dict[str, Any] | str | BaseJSONConfig,
    workdir: Path | str,
) -> ConfigEntry:
    cfg = validate_config(kind, content)
    path = config_path(kind, name, workdir)
    # 新配置按提交格式保存；编辑已有配置保持文件名和读取优先级。
    yaml_source = None
    if kind == "automation" and isinstance(content, str) and not path.exists():
        path = path.with_suffix(".yaml")
    if path.suffix in (".yaml", ".yml"):
        yaml_source = (
            content if isinstance(content, str) else dump_yaml(cfg.to_jsonable())
        )
        atomic_text_write(path, yaml_source)
    else:
        atomic_json_write(path, cfg.to_jsonable())
    return ConfigEntry(
        name=validate_resource_name(name),
        path=path,
        yaml_source=yaml_source,
        updated_from_old=False,
        payload=cfg.to_jsonable(),
        cfg=cfg,
    )


def rename_config(
    kind: ConfigKind, name: str, new_name: str, workdir: Path | str
) -> None:
    root = config_root(kind, workdir)
    source = root / validate_resource_name(name)
    target = root / validate_resource_name(new_name)
    if source.is_symlink() or not config_path(kind, name, workdir).is_file():
        raise FileNotFoundError(name)
    if target.exists():
        raise FileExistsError(new_name)
    # 目录中还可能有自动化状态和旧版签到记录，需一同移动。
    if kind == "signer":
        SignRecordStore(workdir).rename_task(source, target)
    else:
        source.rename(target)


def delete_config(kind: ConfigKind, name: str, workdir: Path | str) -> None:
    path = config_path(kind, name, workdir)
    if not path.is_file():
        raise FileNotFoundError(f"配置不存在: {kind}/{name}")
    if (
        kind == "automation"
        and sum(
            (path.parent / file).is_file()
            for file in ("config.json", "config.yaml", "config.yml")
        )
        > 1
    ):
        raise ConfigFormatError("目录内有多份自动化配置，请先在服务端确认要保留的文件")
    path.unlink()
    try:
        path.parent.rmdir()
    except OSError:
        pass


def load_user_infos(workdir: Path | str) -> list[UserInfo]:
    users_dir = get_workdir(workdir) / "users"
    if not users_dir.is_dir():
        return []
    users: list[UserInfo] = []
    for user_dir in sorted(path for path in users_dir.iterdir() if path.is_dir()):
        me_file = user_dir / "me.json"
        if not me_file.is_file():
            continue
        try:
            with me_file.open("r", encoding="utf-8") as file_obj:
                data = json.load(file_obj)
        except (json.JSONDecodeError, OSError):
            continue
        users.append(
            UserInfo(
                user_id=user_dir.name,
                data=data,
                latest_chats=load_recent_chats(user_dir).chats,
            )
        )
    return users


def clear_user_cache(workdir: Path, user_id: str) -> None:
    users = workdir / "users"
    directory = users / validate_resource_name(user_id)
    if directory.is_symlink() or not (directory / "me.json").is_file():
        raise FileNotFoundError(user_id)
    for name in ("latest_chats.json", "folders.json", "me.json"):
        (directory / name).unlink(missing_ok=True)
    for binding in (users / ".accounts").glob("*.json"):
        try:
            profile = json.loads(binding.read_text(encoding="utf-8"))["profile"]
            if str(profile["user_id"]) == user_id:
                binding.unlink()
        except (ValueError, KeyError, TypeError):
            continue


def migrate_sign_records(workdir: Path, legacy_user_id: str | None) -> dict:
    result = SignRecordStore(workdir).migrate_all_json_records(
        legacy_user_id=legacy_user_id,
        preserve_existing=True,
    )
    return {
        "files": result.migrated_files,
        "records": result.migrated_records,
        "skipped": [str(path.relative_to(workdir)) for path in result.skipped_files],
    }


def _legacy_record_target(path: Path, signs_root: Path) -> tuple[str, Optional[str]]:
    relative_parts = path.relative_to(signs_root).parts
    task = relative_parts[0]
    user_id = relative_parts[1] if len(relative_parts) > 2 else None
    return task, user_id


def load_sign_records(workdir: Path | str) -> list[SignRecord]:
    base = get_workdir(workdir)
    signs_dir = base / "signs"
    records: list[SignRecord] = []
    existing_keys: set[tuple[str, Optional[str]]] = set()

    store = SignRecordStore(base)
    if store.db_path.is_file():
        for group in store.list_record_groups():
            key = (group.task_name, group.user_id)
            existing_keys.add(key)
            records.append(
                SignRecord(
                    task=group.task_name,
                    user_id=group.user_id,
                    records=group.records,
                    source="sqlite",
                )
            )

    if not signs_dir.is_dir():
        return records

    for record_file in sorted(signs_dir.rglob("sign_record.json")):
        try:
            with record_file.open("r", encoding="utf-8") as file_obj:
                data = json.load(file_obj)
        except (json.JSONDecodeError, OSError):
            continue
        task, user_id = _legacy_record_target(record_file, signs_dir)
        if (task, user_id) in existing_keys:
            continue
        items: Iterable[tuple[str, str]] = (
            data.items() if isinstance(data, dict) else []
        )
        records.append(
            SignRecord(
                task=task,
                user_id=user_id,
                records=sorted(items, key=lambda item: item[0], reverse=True),
                source="json",
            )
        )
    return records


class ConsoleLog:
    """每个服务实例独立的有界日志，禁止转发原始诊断日志。"""

    def __init__(self, capacity: int = MAX_LOG_TAIL):
        self._lines: deque[str] = deque(maxlen=capacity)

    def tail(self, limit: int) -> list[str]:
        if not 1 <= limit <= MAX_LOG_TAIL:
            raise ValueError(f"tail 必须在 1..{MAX_LOG_TAIL} 之间")
        return list(self._lines)[-limit:]


class RunLog(ConsoleLog):
    """与单次任务一起创建、清理，只接收可在控制台展示的事件。"""

    def __init__(self, lines: Iterable[str] = ()):
        super().__init__(MAX_RUN_LOG_TAIL)
        self._lines.extend(lines)

    def record(self, level: str, message: str) -> None:
        now = datetime.now().astimezone().isoformat(sep=" ", timespec="seconds")
        line = f"{now} [{level}] {message}"
        self._lines.append(" ".join(line.splitlines())[:1500])


class TaskHistoryStore:
    """运行历史写入 SQLite，待恢复的启动参数单独原子更新。"""

    def __init__(self, workdir: Path):
        self.path = get_workdir(workdir, create=True) / SignRecordStore.DB_FILENAME
        self.active_path = self.path.with_name("active_tasks.json")
        with closing(sqlite3.connect(self.path)) as db:
            db.execute(
                """CREATE TABLE IF NOT EXISTS task_runs (
                    id TEXT PRIMARY KEY,
                    finished_at TEXT NOT NULL,
                    snapshot TEXT NOT NULL
                )"""
            )

    def active(self) -> list[dict[str, Any]]:
        if not self.active_path.exists():
            return []
        return json.loads(self.active_path.read_text(encoding="utf-8"))

    def save_active(self, tasks: list[dict[str, Any]]) -> None:
        atomic_json_write(self.active_path, tasks)

    def save(self, snapshot: dict[str, Any], limit: int) -> None:
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute(
                "INSERT INTO task_runs (id, finished_at, snapshot) VALUES (?, ?, ?)",
                (
                    snapshot["id"],
                    snapshot["finished_at"],
                    json.dumps(snapshot, ensure_ascii=False),
                ),
            )
            db.execute(
                """DELETE FROM task_runs WHERE id IN (
                    SELECT id FROM task_runs ORDER BY finished_at DESC, rowid DESC LIMIT -1 OFFSET ?
                )""",
                (limit,),
            )

    def delete(self, ids: list[str]) -> None:
        with closing(sqlite3.connect(self.path)) as db, db:
            db.executemany(
                "DELETE FROM task_runs WHERE id = ?", ((key,) for key in ids)
            )

    def recent(self, limit: int) -> list[dict[str, Any]]:
        with closing(sqlite3.connect(self.path)) as db:
            rows = db.execute(
                "SELECT snapshot FROM task_runs ORDER BY finished_at DESC, rowid DESC LIMIT ?",
                (limit,),
            )
            return [json.loads(row[0]) for row in rows]


class TaskLog(ConsoleLog):
    name = "tasks.log"

    def record(self, task_id: str, kind: str, mode: str, status: str) -> None:
        now = datetime.now(timezone.utc).isoformat(timespec="seconds")
        self._lines.append(f"{now} {task_id} {kind}/{mode} {status}")


class SignLog(ConsoleLog):
    name = "signer.log"

    def record(self, account: str, task: str, level: str, message: str) -> None:
        now = datetime.now().astimezone().isoformat(timespec="seconds")
        line = f"[{level}] {now} 账户「{account}」- 任务「{task}」 {message}"
        self._lines.append(" ".join(line.splitlines())[:1500])


def tail_file(path: Path, limit: int = 200) -> list[str]:
    if limit < 1 or limit > MAX_LOG_TAIL:
        raise ValueError(f"tail 必须在 1..{MAX_LOG_TAIL} 之间")
    if not path.is_file():
        raise FileNotFoundError(f"日志不存在: {path.name}")

    buffer: deque[str] = deque()
    chunk_size = 8192
    with path.open("rb") as file_obj:
        file_obj.seek(0, os.SEEK_END)
        position = file_obj.tell()
        if position > 0:
            file_obj.seek(position - 1)
            if file_obj.read(1) == b"\n":
                position -= 1
        leftover = b""
        while position > 0 and len(buffer) < limit:
            read_size = min(chunk_size, position)
            position -= read_size
            file_obj.seek(position)
            data = file_obj.read(read_size) + leftover
            lines = data.split(b"\n")
            leftover = lines[0]
            for line in reversed(lines[1:]):
                buffer.appendleft(line.decode("utf-8", errors="replace").rstrip("\r"))
                if len(buffer) >= limit:
                    break
        if len(buffer) < limit and leftover:
            buffer.appendleft(leftover.decode("utf-8", errors="replace").rstrip("\r"))
    return list(buffer)


def list_log_names(log_dir: Path | str) -> list[str]:
    root = Path(log_dir).expanduser().resolve()
    if not root.is_dir():
        return []
    return sorted(path.name for path in root.glob("*.log") if path.is_file())


def load_log(log_dir: Path | str, log_name: str, limit: int = 200) -> list[str]:
    safe_name = validate_resource_name(log_name)
    root = Path(log_dir).expanduser().resolve()
    allowed_names = set(list_log_names(root))
    if safe_name not in allowed_names:
        raise FileNotFoundError(f"日志不存在: {safe_name}")
    return tail_file(_ensure_within(root / safe_name, root), limit=limit)
