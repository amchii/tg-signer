import asyncio
import contextlib
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import AsyncMock

import pytest
from pydantic import ValidationError
from pyrogram.enums import ChatType
from pyrogram.types import Chat, Message, User

from tg_signer.automation.engine import UserAutomation
from tg_signer.automation.handlers import register_builtin_handlers
from tg_signer.config import (
    AutomationConfig,
    FilterConfig,
    HandlerConfig,
    MessageTriggerConfig,
    RuleConfig,
    TimerTriggerConfig,
)


def make_worker(tmp_path):
    return UserAutomation(
        task_name="t",
        account="test_account",
        workdir=tmp_path,
        session_dir=tmp_path,
    )


def test_match_filter_variants(tmp_path):
    worker = make_worker(tmp_path)
    chat = Chat(type=ChatType.GROUP, id=1, username="room")
    user = User(id=2, username="Neo", is_self=False)
    msg = Message(id=1, text="Hello World", chat=chat, from_user=user)

    assert worker._match_filter(
        FilterConfig(text_rule="contains", text_value="world", ignore_case=True),
        msg,
    )
    assert worker._match_filter(
        FilterConfig(text_rule="exact", text_value="Hello World", ignore_case=True),
        msg,
    )
    assert not worker._match_filter(
        FilterConfig(text_rule="exact", text_value="hello", ignore_case=False),
        msg,
    )
    assert worker._match_filter(
        FilterConfig(text_rule="regex", text_value=r"Hello\s+World"),
        msg,
    )
    assert worker._match_filter(FilterConfig(text_rule="all"), msg)
    assert not worker._match_filter(
        FilterConfig(text_rule="contains", text_value=""), msg
    )


def test_match_message_trigger_and_user(tmp_path):
    worker = make_worker(tmp_path)
    chat = Chat(type=ChatType.GROUP, id=1, username="room")
    me = User(id=99, username="me", is_self=True)
    other = User(id=2, username="neo", is_self=False)
    replied = Message(id=1, text="hi", chat=chat, from_user=me)
    msg = Message(id=1, text="ok", chat=chat, from_user=other, reply_to_message=replied)

    trigger = MessageTriggerConfig(
        type="message", params={"chat_id": 1, "reply_to_me": True}
    )
    assert worker._match_message_trigger(trigger, msg)

    trigger = MessageTriggerConfig(type="message", params={"from_user_ids": ["neo", 2]})
    assert worker._match_message_trigger(trigger, msg)

    trigger = MessageTriggerConfig(type="message", params={"from_user_ids": ["me"]})
    assert not worker._match_message_trigger(trigger, msg)


@pytest.mark.parametrize(
    "params", [{"from_user_ids": [2]}, {"ignore_sender_chat": True}]
)
def test_sender_chat_filter_applies_to_triggers_and_filters(params):
    msg = Message(id=1, chat=Chat(id=1), sender_chat=Chat(id=-100002))
    trigger = MessageTriggerConfig(type="message", params=params)
    assert not UserAutomation._match_message_trigger(trigger, msg)
    assert not UserAutomation._match_filter(FilterConfig(**params), msg)
    assert UserAutomation._match_message_trigger(
        MessageTriggerConfig(type="message"), msg
    )
    assert UserAutomation._match_filter(FilterConfig(), msg)


def test_handler_trigger_type_is_optional_and_validated():
    rule = RuleConfig(
        id="r",
        triggers=[],
        handlers=[
            HandlerConfig(handler="first"),
            HandlerConfig(handler="only_on_start", trigger_type="startup"),
            HandlerConfig(handler="last"),
        ],
    )
    assert rule.handlers_for("startup") == rule.handlers
    assert [h.handler for h in rule.handlers_for("message")] == ["first", "last"]
    with pytest.raises(ValidationError):
        HandlerConfig.model_validate({"handler": "send_text", "trigger_type": "tmer"})


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "old_chat, new_chat, expected_sends",
    [
        (-100111, -100222, 0),
        ("@MyGroup", "@mygroup", 1),
        (-100111, -100111, 1),
    ],
)
async def test_restart_checks_timer_action_destination(
    signer_factory, telegram_server, old_chat, new_chat, expected_sends
):
    async def run_tick(chat_id, text):
        worker = signer_factory(
            cls=UserAutomation, session_string=telegram_server.session_string
        )
        worker.write_config(
            AutomationConfig(
                rules=[
                    RuleConfig(
                        id="r",
                        triggers=[TimerTriggerConfig(type="timer", id="t")],
                        handlers=[
                            HandlerConfig(
                                handler="send_text",
                                params={"chat_id": chat_id, "text": text},
                            )
                        ],
                    )
                ]
            )
        )
        worker.send_message = AsyncMock()
        stop = asyncio.Event()
        worker.on_schedule = lambda _: stop.set()
        await asyncio.wait_for(worker.run(1, stop_event=stop), timeout=3)
        return worker

    first = await run_tick(old_chat, "before")
    first.state.set_trigger_next_run(
        "r", "t", datetime(2024, 1, 1, tzinfo=timezone.utc)
    )
    first.state.save()
    restarted = await run_tick(new_chat, "after")
    assert restarted.send_message.await_count == expected_sends
    if expected_sends:
        assert restarted.send_message.await_args.args == (new_chat, "after")
    assert restarted.state.get_trigger_next_run("r", "t") is None


@pytest.mark.asyncio
async def test_bot_cooldown_schedules_one_check_in_per_reply(tmp_path, monkeypatch):
    worker = make_worker(tmp_path)
    worker.send_message = AsyncMock()
    register_builtin_handlers()
    now = datetime(2026, 1, 1, tzinfo=timezone.utc)
    monkeypatch.setattr("tg_signer.automation.engine.get_now", lambda: now)
    example = Path(__file__).parents[1] / "docs/examples/cooldown.json"
    worker.config = AutomationConfig.model_validate_json(example.read_bytes())
    group = Chat(id=-1001234567890)
    original = Message(id=9, from_user=User(id=4, is_self=True))
    reply = Message(
        id=10,
        chat=group,
        from_user=User(id=2, username="other_bot"),
        text="5 分钟后再签到",
        reply_to_message=original,
    )
    await worker.on_message(None, reply)
    assert worker.state.get_trigger_next_run("cooldown", "checkin") is None
    original.from_user = User(id=3, is_self=False)
    reply.from_user = User(id=2, username="example_bot")
    await worker.on_message(None, reply)
    assert worker.state.get_trigger_next_run("cooldown", "checkin") is None
    original.from_user = User(id=4, is_self=True)
    await worker.on_message(None, reply)
    assert worker.state.get_trigger_next_run("cooldown", "checkin") == now + timedelta(
        minutes=7
    )
    reply.text = "8分钟后再签到"
    await worker.on_edited_message(None, reply)
    now += timedelta(minutes=10)
    assert worker.state.get_trigger_next_run("cooldown", "checkin") == now
    worker.send_message.assert_not_awaited()

    # 只运行一轮定时检查，验证不会拿持久化的旧变量自行续期。
    tick = asyncio.Event()
    worker.on_schedule = lambda _: tick.set()
    task = asyncio.create_task(worker.timer_loop())
    try:
        await asyncio.wait_for(tick.wait(), timeout=1)
    finally:
        task.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await task
    worker.send_message.assert_awaited_once()
    assert worker.send_message.await_args.args == (group.id, "/checkin")
    assert worker.state.get_trigger_next_run("cooldown", "checkin") is None
    reply.text = "签到成功"
    await worker.on_message(None, reply)
    assert worker.state.get_trigger_next_run("cooldown", "checkin") is None
    reply.text = "3分钟后再签到"
    await worker.on_message(None, reply)
    assert worker.state.get_trigger_next_run("cooldown", "checkin") == now + timedelta(
        minutes=5
    )
    worker.send_message.assert_awaited_once()


def test_match_chat_ids_and_username(tmp_path):
    worker = make_worker(tmp_path)
    chat = Chat(type=ChatType.GROUP, id=1, username="room")
    msg = Message(id=1, text="ok", chat=chat)

    assert worker._match_chat(msg, 1, None)
    assert worker._match_chat(msg, "@room", None)
    assert worker._match_chat(msg, None, ["@room", 2])
    assert not worker._match_chat(msg, None, ["@other"])


def test_compute_next_run_interval_and_cron(tmp_path):
    worker = make_worker(tmp_path)
    now = datetime(2024, 1, 1, 0, 0, tzinfo=timezone.utc)

    trigger = TimerTriggerConfig(type="timer", params={"interval_seconds": 60})
    assert worker._compute_next_run(trigger, now) == now + timedelta(seconds=60)

    trigger = TimerTriggerConfig(type="timer", params={"cron": "*/5 * * * *"})
    next_dt = worker._compute_next_run(trigger, now)
    assert next_dt is not None
    assert next_dt > now


@pytest.mark.asyncio
async def test_timer_schedule_next_override(tmp_path, monkeypatch):
    """验证 timer 触发后 schedule_next 能覆盖默认间隔计算。"""
    worker = make_worker(tmp_path)
    register_builtin_handlers()

    now = datetime(2024, 1, 1, 0, 0, tzinfo=timezone.utc)
    cfg = AutomationConfig(
        rules=[
            RuleConfig(
                id="r1",
                enabled=True,
                triggers=[
                    TimerTriggerConfig(
                        id="timer1",
                        type="timer",
                        params={"interval_seconds": 60},
                    )
                ],
                handlers=[
                    HandlerConfig(
                        handler="schedule_next",
                        params={"delay_seconds": 300},
                    )
                ],
            )
        ]
    )
    worker.config = cfg
    worker.state.set_trigger_next_run("r1", "timer1", now)

    import tg_signer.automation.engine as engine

    # 固定当前时间，避免定时循环受真实时间影响
    monkeypatch.setattr(engine, "get_now", lambda: now)

    # 运行一次 timer_loop 周期后取消，模拟单轮触发
    task = asyncio.create_task(worker.timer_loop())
    await asyncio.sleep(0.01)
    task.cancel()
    with contextlib.suppress(asyncio.CancelledError):
        await task

    next_run = worker.state.get_trigger_next_run("r1", "timer1")
    assert next_run == now + timedelta(seconds=300)


@pytest.mark.asyncio
async def test_on_edited_message_matches_message_trigger(tmp_path):
    """编辑消息应复用 message trigger 匹配链路。"""
    worker = make_worker(tmp_path)
    worker.config = AutomationConfig(
        rules=[
            RuleConfig(
                id="r1",
                enabled=True,
                triggers=[MessageTriggerConfig(type="message", params={"chat_id": 1})],
                handlers=[],
            )
        ]
    )
    events: list[tuple[str, str, int]] = []

    async def fake_run_rule(rule, event):
        events.append((rule.id, event.type, event.chat_id))

    worker._run_rule = fake_run_rule  # type: ignore[method-assign]
    msg = Message(
        id=1, text="edited", chat=Chat(type=ChatType.GROUP, id=1, username="room")
    )

    await worker.on_edited_message(None, msg)

    assert events == [("r1", "edited_message", 1)]


@pytest.mark.asyncio
async def test_on_edited_message_updates_cache(tmp_path):
    """编辑消息应覆盖缓存中的同 message_id 内容。"""
    worker = make_worker(tmp_path)
    worker.config = AutomationConfig(rules=[])

    original = Message(
        id=100, text="before", chat=Chat(type=ChatType.GROUP, id=1, username="room")
    )
    edited = Message(
        id=100, text="after", chat=Chat(type=ChatType.GROUP, id=1, username="room")
    )

    await worker.on_message(None, original)
    await worker.on_edited_message(None, edited)

    cached = worker.get_cached_messages(1)
    assert len(cached) == 1
    assert cached[0].text == "after"


def test_trigger_rejects_unknown_params_key():
    """强类型触发器应拒绝未定义字段，避免静默吞掉拼写错误。"""
    with pytest.raises(ValidationError):
        RuleConfig.model_validate(
            {
                "id": "invalid_trigger",
                "triggers": [
                    {
                        "type": "message",
                        "params": {"chat_id": 123, "interval_secondz": 1},
                    }
                ],
                "handlers": [{"handler": "send_text", "params": {"text": "ok"}}],
            }
        )


def test_trigger_rejects_legacy_flatten_fields():
    """只接受 type+params 结构，不再兼容平铺字段。"""
    with pytest.raises(ValidationError):
        RuleConfig.model_validate(
            {
                "id": "legacy_flatten",
                "triggers": [{"type": "message", "chat_id": 123, "reply_to_me": True}],
                "handlers": [{"handler": "send_text", "params": {"text": "ok"}}],
            }
        )


@pytest.mark.asyncio
async def test_rule_outcome_persisted_and_logged_without_inputs(tmp_path):
    worker = make_worker(tmp_path)
    worker.config = AutomationConfig(
        rules=[
            RuleConfig(
                id="hello",
                triggers=[MessageTriggerConfig(type="message")],
                handlers=[HandlerConfig(handler="missing", params={"key": "private"})],
            )
        ]
    )
    events = []
    worker.on_progress = lambda level, message: events.append((level, message))
    await worker.on_message(
        None, Message(id=1, text="private", chat=Chat(id=2, type=ChatType.GROUP))
    )
    state = worker.state.get_trigger_state("hello", "hello:0")
    assert state["count"] == 1 and state["outcome"] == "failed" and state["last_run_at"]
    assert "private" not in str(events)
    assert any("missing" in message for _, message in events)
