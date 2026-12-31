import json
import logging
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import TYPE_CHECKING, Any, Dict, Iterable, Optional

from pyrogram.types import Message

from tg_signer.config import ChatId, TimerTriggerParams, normalize_chat_username
from tg_signer.services import atomic_json_write

if TYPE_CHECKING:
    from tg_signer.core import Client

    from .engine import UserAutomation


@dataclass
class Event:
    """一次规则执行的输入事件。"""

    type: str
    chat_id: Optional[int | str]
    message: Optional[Message]
    now: datetime
    trigger_id: str
    rule_id: str


@dataclass
class AutomationContext:
    """handler 链共享的运行上下文。"""

    vars: Dict[str, Any]
    state: "RuleStateStore"
    client: "Client"
    logger: logging.Logger
    worker: "UserAutomation"
    workdir: Path

    def log(self, msg: str, level: str = "INFO") -> None:
        normalized_level = level.upper()
        if normalized_level == "ERROR":
            self.logger.error(msg)
        elif normalized_level == "WARNING":
            self.logger.warning(msg)
        elif normalized_level == "CRITICAL":
            self.logger.critical(msg)
        elif normalized_level == "DEBUG":
            self.logger.debug(msg)
        else:
            self.logger.info(msg)


def _chat_keys(chat_ids: Iterable[ChatId | None]) -> set[ChatId | None]:
    return {
        normalize_chat_username(chat) if isinstance(chat, str) else chat
        for chat in chat_ids
    }


class RuleStateStore:
    """按 rule/trigger 维度持久化自动化运行状态。"""

    def __init__(self, path: Path, logger: logging.Logger) -> None:
        self.path = path
        self.logger = logger
        self._data: Dict[str, Any] = {"rules": {}}
        self._dirty = False
        self.load()

    @property
    def user_id(self) -> int | None:
        return self._data.get("user_id")

    @classmethod
    def for_user(
        cls, directory: Path, user_id: int, logger: logging.Logger
    ) -> "RuleStateStore":
        # 原有单账户沿用 state.json。登录后再读一次，避免并发启动时都认领旧状态。
        own_file = directory / f"state.{user_id}.json"
        store = cls(own_file if own_file.exists() else directory / "state.json", logger)
        if store.user_id not in (None, user_id):
            store = cls(own_file, logger)
        if store.user_id is None:
            store._data["user_id"] = user_id
            store.save(force=True)
        return store

    def load(self) -> None:
        if not self.path.is_file():
            self.logger.debug(f"状态文件不存在，使用空状态: {self.path}")
            return
        try:
            with open(self.path, "r", encoding="utf-8") as fp:
                self._data = json.load(fp)
            rules = self._data.get("rules", {})
            self.logger.debug("状态文件加载完成: %s (rules=%s)", self.path, len(rules))
        except (OSError, json.JSONDecodeError) as exc:
            self.logger.warning(f"无法读取状态文件: {self.path} ({exc})")

    def save(self, force: bool = False) -> None:
        # 无变更时跳过落盘，减少频繁 IO。
        if not self._dirty and not force:
            self.logger.debug("状态未变化，跳过写入: %s", self.path)
            return
        atomic_json_write(self.path, self._data)
        self._dirty = False
        self.logger.debug("状态文件写入完成: %s", self.path)

    def _rule_bucket(self, rule_id: str) -> Dict[str, Any]:
        # 结构：rules.<rule_id>.{vars,triggers}
        rules = self._data.setdefault("rules", {})
        return rules.setdefault(rule_id, {"vars": {}, "triggers": {}})

    def get_rule_vars(self, rule_id: str) -> Dict[str, Any]:
        return dict(self._rule_bucket(rule_id).get("vars") or {})

    def set_rule_vars(self, rule_id: str, vars_value: Dict[str, Any]) -> None:
        bucket = self._rule_bucket(rule_id)
        bucket["vars"] = vars_value
        self._dirty = True

    def get_trigger_state(self, rule_id: str, trigger_id: str) -> Dict[str, Any]:
        bucket = self._rule_bucket(rule_id)
        triggers = bucket.setdefault("triggers", {})
        return triggers.setdefault(trigger_id, {})

    def get_trigger_next_run(self, rule_id: str, trigger_id: str) -> Optional[datetime]:
        state = self.get_trigger_state(rule_id, trigger_id)
        raw = state.get("next_run_at")
        if not raw:
            return None
        try:
            return datetime.fromisoformat(raw)
        except ValueError:
            return None

    def sync_schedule(
        self,
        rule_id: str,
        trigger_id: str,
        params: TimerTriggerParams,
        chat_ids: list[ChatId] | None = None,
    ) -> None:
        """只在定时参数或发送目标变化时清除旧排期。"""
        state = self.get_trigger_state(rule_id, trigger_id)
        timing = [params.cron, params.interval_seconds, params.random_seconds]
        targets = _chat_keys(chat_ids or [params.chat_id])
        previous = state.get("schedule")
        # 旧版只保存前三项。首次补记目标时，时间参数未变就沿用原排期。
        if previous is not None and previous != timing:
            if previous[:3] == timing and _chat_keys(previous[3:]) == targets:
                return
            state.pop("next_run_at", None)
        state["schedule"] = [*timing, *sorted(targets, key=str)]
        self._dirty = True

    def set_trigger_next_run(
        self, rule_id: str, trigger_id: str, dt: Optional[datetime]
    ) -> None:
        state = self.get_trigger_state(rule_id, trigger_id)
        state["next_run_at"] = dt.isoformat() if dt else None
        self._dirty = True

    def set_trigger_last_run(
        self, rule_id: str, trigger_id: str, dt: Optional[datetime]
    ) -> None:
        state = self.get_trigger_state(rule_id, trigger_id)
        state["last_run_at"] = dt.isoformat() if dt else None
        self._dirty = True

    def record_run(
        self, rule_id: str, trigger_id: str, now: datetime, outcome: str
    ) -> None:
        self.set_trigger_last_run(rule_id, trigger_id, now)
        state = self.get_trigger_state(rule_id, trigger_id)
        state["outcome"] = outcome
        state["count"] = state.get("count", 0) + 1
