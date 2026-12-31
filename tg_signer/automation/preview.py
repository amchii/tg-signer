"""使用实际的消息匹配逻辑预览规则，不运行 handler 或访问 Telegram。"""

import logging
from pathlib import Path

from pyrogram.enums import ChatType
from pyrogram.types import Chat, Message, User

from tg_signer.config import AutomationConfig, MonitorConfig

from .config_io import ConfigFormatError
from .engine import UserAutomation
from .models import RuleStateStore


def preview_matches(
    config: MonitorConfig | AutomationConfig,
    *,
    chat_id: int | str,
    text: str,
    sender: int | str | None,
    is_self: bool,
    is_sender_chat: bool = False,
    reply_to_me: bool,
    reply_to_message_id: int | None,
) -> list[dict]:
    chat = Chat(
        id=chat_id if isinstance(chat_id, int) else 0,
        type=ChatType.GROUP,
        username=chat_id.lstrip("@") if isinstance(chat_id, str) else None,
    )
    user = User(
        id=int(sender) if sender and str(sender).isdigit() else 0,
        username=sender.lstrip("@") if isinstance(sender, str) else None,
        is_self=is_self,
    )
    reply = None
    if reply_to_me or reply_to_message_id:
        reply = Message(
            id=reply_to_message_id or 0, from_user=User(id=0, is_self=reply_to_me)
        )
    message = Message(
        id=1,
        chat=chat,
        text=text,
        from_user=None if is_sender_chat else user,
        sender_chat=Chat(id=0, type=ChatType.CHANNEL) if is_sender_chat else None,
        reply_to_message=reply,
    )
    if isinstance(config, AutomationConfig):
        return [
            {
                "rule": rule.id,
                "trigger": trigger,
                "handlers": [h.handler for h in rule.handlers_for("message")],
            }
            for rule, trigger in UserAutomation.matching_triggers(config, message)
        ]
    matches = []
    for index, item in enumerate(config.match_cfgs, 1):
        if not item.match(message):
            continue
        try:
            preview = None if item.requires_ai else item.get_send_text(text)
        except (IndexError, ValueError, AttributeError, KeyError) as exc:
            raise ConfigFormatError(
                f"请检查监控项 {index} 的提取分组和回复模板"
            ) from exc
        target = item.forward_to_chat_id or chat_id
        # 离线模拟只知道一个标识，不能判断 ID 和用户名是否指向同一对话。
        mixed_ids = isinstance(target, str) != isinstance(chat_id, str)
        if item.reply_to_message and mixed_ids:
            reply_to_message = None
        else:
            reply_to_message = item.should_reply_to_message(chat)
        matches.append(
            {
                "rule": str(index),
                "reply": preview,
                "reply_to_message": reply_to_message,
                "ai": item.requires_ai,
                "target": target,
                "external": [target.type for target in item.external_forwards or []],
                "server_chan": item.push_via_server_chan,
            }
        )
    return matches


def trigger_status(config: AutomationConfig, directory: Path) -> list[dict]:
    """仅展示触发统计，避免将持久化变量中的消息和敏感值传给前端。"""
    paths = [directory / "state.json", *sorted(directory.glob("state.*.json"))]
    stores = [RuleStateStore(path, logging.getLogger("tg-signer")) for path in paths]
    return [result for store in stores for result in _trigger_rows(config, store)]


def _trigger_rows(config: AutomationConfig, store: RuleStateStore):
    results = []
    for rule in config.rules:
        for index, trigger in enumerate(rule.triggers):
            key = UserAutomation.trigger_id(rule, trigger, index)
            data = store.get_trigger_state(rule.id, key)
            results.append(
                {
                    "user_id": store.user_id,
                    "rule": rule.id,
                    "trigger": key,
                    "type": trigger.type,
                    "enabled": rule.enabled,
                    "last_run_at": data.get("last_run_at"),
                    "next_run_at": data.get("next_run_at"),
                    "outcome": data.get("outcome"),
                    "count": data.get("count", 0),
                }
            )
    return results
