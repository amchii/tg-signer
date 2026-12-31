import logging
from datetime import datetime, timedelta, timezone
from unittest.mock import AsyncMock, Mock

import pytest
from pyrogram import raw
from pyrogram.types import Message

from tg_signer.automation.handlers import (
    ai_reply,
    blacklist_filter,
    extract_regex,
    load_plugins,
    random_pick,
    schedule_next,
    timer_chat_ids,
)
from tg_signer.automation.models import AutomationContext, Event, RuleStateStore
from tg_signer.config import HandlerConfig, RuleConfig, TimerTriggerConfig

NOW = datetime(2024, 1, 1, tzinfo=timezone.utc)


@pytest.fixture
def ctx(tmp_path):
    logger = logging.getLogger("test")
    return AutomationContext(
        vars={},
        state=RuleStateStore(tmp_path / "state.json", logger),
        client=None,
        logger=logger,
        worker=Mock(send_message=AsyncMock()),
        workdir=tmp_path,
    )


def message_event(text, *, chat_id=1, message_id=1):
    return Event(
        type="message",
        chat_id=chat_id,
        message=Message(id=message_id, text=text),
        now=NOW,
        trigger_id="t1",
        rule_id="r1",
    )


def test_timer_chat_ids_use_only_sending_actions():
    rule = RuleConfig(
        id="r",
        triggers=[TimerTriggerConfig(type="timer")],
        handlers=[
            HandlerConfig(handler="send_text", params={"chat_id": 10}),
            HandlerConfig(handler="reply_text", params={"reply_to_message_id": 4}),
            HandlerConfig(handler="ai_reply", params={"chat_id": 20}),
            HandlerConfig(handler="random_pick", params={"chat_id": 30}),
            HandlerConfig(
                handler="send_text", trigger_type="message", params={"chat_id": 40}
            ),
            HandlerConfig(
                handler="ai_reply", params={"chat_id": 50, "store_var": "answer"}
            ),
            HandlerConfig(handler="random_pick", params={"chat_id": 60, "var": "pick"}),
        ],
    )
    assert timer_chat_ids(rule, -100) == [10, -100, 20, 30]


@pytest.mark.asyncio
async def test_extract_regex_sets_var(ctx):
    event = message_event("cooldown 42", chat_id=123)
    await extract_regex(event, ctx, {"pattern": r"cooldown (\d+)", "var": "x"})
    assert ctx.vars["x"] == "42"


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "params, expected_seconds",
    [
        ({"delay_seconds": 30}, 30),
        ({"from_var": "missing", "from_var_unit": "minutes", "delay_seconds": 30}, 30),
        (
            {
                "from_var": "missing",
                "from_var_minutes": True,
                "delay_minutes": 2,
                "offset_seconds": 15,
            },
            135,
        ),
        (
            {"from_var": "cooldown", "from_var_unit": "minutes", "offset_seconds": 30},
            330,
        ),
    ],
    ids=[
        "fixed-delay",
        "fallback-seconds",
        "fallback-minutes",
        "minutes-from-variable-plus-offset",
    ],
)
async def test_schedule_next_writes_state(ctx, params, expected_seconds):
    ctx.vars["cooldown"] = "5"
    event = Event(
        type="timer", chat_id=None, message=None, now=NOW, trigger_id="t1", rule_id="r1"
    )
    await schedule_next(event, ctx, params)
    assert ctx.state.get_trigger_next_run("r1", "t1") == NOW + timedelta(
        seconds=expected_seconds
    )


@pytest.mark.asyncio
async def test_random_pick_sets_var_without_sending(ctx):
    await random_pick(message_event("hi"), ctx, {"choices": ["a", "b"], "var": "pick"})
    assert ctx.vars["pick"] in {"a", "b"}
    ctx.worker.send_message.assert_not_awaited()


@pytest.mark.asyncio
async def test_blacklist_filter_source_var(ctx):
    ctx.vars["ai_text"] = "This contains BAD word"
    result = await blacklist_filter(
        message_event("safe text"),
        ctx,
        {"source_var": "ai_text", "keywords": ["bad"], "ignore_case": True},
    )
    assert result == "stop"


@pytest.mark.asyncio
async def test_ai_reply_uses_recent_messages(
    ctx, signer_factory, telegram_server, monkeypatch
):
    """ai_reply 可按 recent_limit 读取历史消息作为输入。"""
    worker = signer_factory(session_string=telegram_server.session_string)
    ai_tools = Mock(get_reply=AsyncMock(return_value="AI-RESP"))
    monkeypatch.setattr(worker, "get_ai_tools", lambda: ai_tools)
    history = [
        telegram_server.message(
            id=2,
            text="最新消息",
            from_id=raw.types.PeerUser(user_id=1),
        ),
        telegram_server.message(
            id=1,
            text="更早消息",
            from_id=raw.types.PeerUser(user_id=2),
        ),
    ]
    telegram_server.responses[raw.functions.messages.GetHistory] = (
        raw.types.messages.Messages(
            messages=history,
            topics=[],
            chats=[telegram_server.channel],
            users=[
                raw.types.User(id=1, first_name="Neo", username="neo"),
                raw.types.User(id=2, first_name="Trinity", username="trinity"),
            ],
        )
    )
    telegram_server.responses[raw.functions.messages.SendMessage] = (
        telegram_server.echo_message
    )
    await worker.login(num_of_dialogs=1, print_chat=False)
    event = message_event("当前消息", chat_id=-1000000000005, message_id=99)
    ctx.worker, ctx.client = worker, worker.app

    async with worker.app:
        result = await ai_reply(
            event,
            ctx,
            {
                "prompt": "你是测试助手",
                "recent_limit": 2,
                "store_var": "ai_text",
            },
        )
    assert result == "continue"
    assert ctx.vars["ai_text"] == "AI-RESP"
    ai_tools.get_reply.assert_awaited_once()
    prompt, query = ai_tools.get_reply.await_args.args
    assert prompt == "你是测试助手"
    assert not telegram_server.calls(raw.functions.messages.SendMessage)
    assert "[@trinity] 更早消息" in query
    assert "[@neo] 最新消息" in query


def test_load_plugins_registers_handlers(tmp_path):
    """插件加载后应可通过 get_handler 获取到注册函数。"""
    handlers_dir = tmp_path / "handlers"
    handlers_dir.mkdir(parents=True, exist_ok=True)
    plugin_path = handlers_dir / "plugin.py"
    plugin_path.write_text(
        "async def hello(event, ctx, params):\n"
        "    return 'continue'\n\n"
        "HANDLERS = {'plugin_hello': hello}\n",
        encoding="utf-8",
    )

    load_plugins(handlers_dir, logging.getLogger("test"))

    from tg_signer.automation.handlers import get_handler

    assert get_handler("plugin_hello") is not None
