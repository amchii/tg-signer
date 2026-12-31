import asyncio
import json
import logging
from functools import partial
from http.server import BaseHTTPRequestHandler, HTTPServer
from io import BytesIO
from threading import Thread
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest
from openai import AsyncOpenAI
from pyrogram import raw
from pyrogram.types import (
    Chat,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    Message,
    User,
)

from tests.telegram import make_photo
from tg_signer import ai_tools, core
from tg_signer.cli import signer as signer_cli
from tg_signer.config import (
    ChooseOptionByImageAction,
    ClickKeyboardByTextAction,
    ReplyByCalculationProblemAction,
    SendTextAction,
    SignChatV3,
    SignConfigV3,
)
from tg_signer.core import (
    BaseUserWorker,
    get_client,
)
from tg_signer.locks import SESSION_LEASES
from tg_signer.utils import UserInput


def test_signer_cli_configures_prompts_per_action(signer_factory, monkeypatch):
    answers = iter(["1", "checkin", "y", "4", "看中间", "y", "5", "忽略编号", "n"])
    monkeypatch.setattr("builtins.input", lambda _: next(answers))
    actions = signer_factory()._ask_actions(UserInput())
    assert actions[1].prompt == "看中间"
    assert actions[2].prompt == "忽略编号"


def test_monitor_cli_configures_sender_chat_and_reply(signer_factory, monkeypatch):
    answers = iter(["123", "all", "", "y", "y", "ok", "", "", "", "", "y", "", ""])
    monkeypatch.setattr("builtins.input", lambda _: next(answers))
    item = signer_factory(cls=core.UserMonitor).ask_one()
    assert item.ignore_sender_chat and item.reply_to_message
    assert item.always_ignore_me and item.default_send_text == "ok"


class TestBaseUserWorker:
    def test_initializes_defaults(self, signer_factory):
        worker = signer_factory(cls=BaseUserWorker, task_name=None)

        assert worker.task_name == "my_task"
        assert worker.context == {}
        assert worker.app.key.endswith("/acct")

    @pytest.mark.parametrize("closed_loop", [False, True])
    def test_creates_default_loop_when_needed(self, signer_factory, closed_loop):
        previous_loop = asyncio.get_event_loop()
        current_loop = None
        if closed_loop:
            current_loop = asyncio.new_event_loop()
            current_loop.close()
        asyncio.set_event_loop(current_loop)
        try:
            worker = signer_factory()
            assert worker.loop is asyncio.get_event_loop()
            assert not worker.loop.is_closed()
        finally:
            asyncio.get_event_loop().close()
            asyncio.set_event_loop(previous_loop)


def test_get_client_caching(tmp_path):
    """get_client 应为相同键返回同一实例，为不同键返回不同实例。"""
    name = "acct"
    client1 = get_client(name=name, workdir=tmp_path)
    client2 = get_client(name=name, workdir=tmp_path)
    assert client1 is client2

    # 不同名称对应不同键和不同实例。
    client3 = get_client(name="other", workdir=tmp_path)
    assert client3 is not client1

    assert core._CLIENT_INSTANCES[client1.key] is client1


def test_get_client_isolated_by_workdir(tmp_path):
    client1 = get_client(name="acct", workdir=tmp_path / "one")
    client2 = get_client(name="acct", workdir=tmp_path / "two")

    assert client1 is not client2
    assert client1.key != client2.key


def test_get_client_reuses_same_session_string_across_aliases(tmp_path):
    client1 = get_client(
        name="first",
        workdir=tmp_path / "one",
        session_string="shared-session",
        in_memory=True,
    )
    client2 = get_client(
        name="second",
        workdir=tmp_path / "two",
        session_string="shared-session",
        in_memory=True,
    )

    assert client1 is client2


@pytest.mark.asyncio
async def test_client_context_manager_reference_counting_and_start_stop(tmp_path):
    client = get_client(name="acct", workdir=tmp_path)
    client.start = AsyncMock()
    client.stop = AsyncMock()
    key = client.key
    assert core._CLIENT_INSTANCES == {key: client}

    async with client as outer:
        assert outer is client
        client.start.assert_awaited_once()
        assert core._CLIENT_REFS[key] == 1
        async with client as inner:
            assert inner is client
            assert core._CLIENT_REFS[key] == 2
        assert core._CLIENT_REFS[key] == 1
        client.stop.assert_not_awaited()

    client.start.assert_awaited_once()
    client.stop.assert_awaited_once()
    assert core._CLIENT_REFS[key] == 0
    SESSION_LEASES.acquire(tmp_path, "acct", exclusive=True).release()
    assert core._CLIENT_INSTANCES[key] is client


@pytest.mark.asyncio
async def test_failed_start_releases_lease(tmp_path):
    client = get_client(name="acct", workdir=tmp_path)
    client.start = AsyncMock(side_effect=ConnectionError("temporary network issue"))

    with pytest.raises(ConnectionError, match="temporary network issue"):
        async with client:
            pytest.fail("未启动的客户端不能进入上下文")

    client.start.assert_awaited_once()
    assert core._CLIENT_REFS[client.key] == 0
    SESSION_LEASES.acquire(tmp_path, "acct", exclusive=True).release()
    assert core._CLIENT_INSTANCES[client.key] is client


@pytest.mark.asyncio
async def test_disconnect_during_stop_releases_lease(tmp_path):
    client = get_client(name="acct", workdir=tmp_path)
    client.start = AsyncMock()
    client.stop = AsyncMock(side_effect=ConnectionError("temporary network issue"))

    async with client:
        assert core._CLIENT_REFS[client.key] == 1

    client.stop.assert_awaited_once()
    assert core._CLIENT_REFS[client.key] == 0
    SESSION_LEASES.acquire(tmp_path, "acct", exclusive=True).release()
    assert core._CLIENT_INSTANCES[client.key] is client


@pytest.fixture
def signer_with_legacy_record(signer_factory):
    signer = signer_factory(task_name="linuxdo")
    signer.user = User(id=123456)
    (signer.task_dir / "sign_record.json").write_text(
        json.dumps({"2026-03-17": "2026-03-17T06:00:00+08:00"}),
        encoding="utf-8",
    )
    return signer


def test_user_signer_load_sign_record_migrates_legacy_json(signer_with_legacy_record):
    signer = signer_with_legacy_record
    records = signer.load_sign_record()
    assert records == {"2026-03-17": "2026-03-17T06:00:00+08:00"}
    assert signer.sign_record_store.load_records("linuxdo", "123456") == records


def test_user_signer_load_sign_record_logs_migration_hint(signer_with_legacy_record):
    signer = signer_with_legacy_record
    signer.log = Mock()
    signer.load_sign_record()
    assert any(
        call.kwargs.get("level") == "WARNING" and "migrate-sign-records" in call.args[0]
        for call in signer.log.call_args_list
    )


def test_user_signer_persist_sign_record_writes_sqlite_only_by_default(signer_factory):
    signer = signer_factory(task_name="linuxdo")
    signer.user = User(id=123456)
    sign_record = {}

    signer.persist_sign_record(
        sign_record,
        "2026-03-17",
        "2026-03-17T06:00:00+08:00",
    )

    assert sign_record == {"2026-03-17": "2026-03-17T06:00:00+08:00"}
    assert signer.sign_record_store.load_records("linuxdo", "123456") == sign_record
    assert not signer.sign_record_file.exists()


@pytest.fixture
def core_asyncio(monkeypatch):
    # 只替换 core 中的引用，保留事件循环和第三方库的正常调度。
    module = SimpleNamespace(**vars(asyncio))
    monkeypatch.setattr(core, "asyncio", module)
    return module


@pytest.fixture
def api_clock(core_asyncio):
    clock = SimpleNamespace(now=0.0)

    async def advance(seconds):
        clock.now += seconds

    clock.time = lambda: clock.now
    clock.sleep = AsyncMock(side_effect=advance)
    core_asyncio.get_running_loop = lambda: clock
    core_asyncio.sleep = clock.sleep
    return clock


@pytest.mark.asyncio
async def test_call_telegram_api_waits_only_for_remaining_interval_per_account(
    signer_factory, api_clock
):
    signer = signer_factory()
    same_account = signer_factory(task_name="other")
    other_account = signer_factory(account="other")
    call = AsyncMock()
    interval = core._API_MIN_INTERVAL_SECONDS

    await signer._call_telegram_api("first", call)
    api_clock.now += interval / 2
    await other_account._call_telegram_api("independent", call)
    api_clock.sleep.assert_not_awaited()

    await same_account._call_telegram_api("second", call)
    assert api_clock.now == interval
    api_clock.now += interval
    await signer._call_telegram_api("third", call)
    api_clock.sleep.assert_awaited_once_with(interval / 2)


@pytest.mark.asyncio
async def test_call_telegram_api_retries_floodwait(signer_factory, api_clock):
    call = AsyncMock(side_effect=[core.errors.FloodWait(2), "ok"])
    result = await signer_factory()._call_telegram_api("test", call)

    assert result == "ok"
    assert call.await_count == 2
    api_clock.sleep.assert_awaited_once_with(2 + core._API_FLOODWAIT_PADDING_SECONDS)


@pytest.mark.asyncio
async def test_call_telegram_api_raises_after_max_floodwait_retries(
    monkeypatch, signer_factory, api_clock
):
    monkeypatch.setattr(core, "_API_MAX_FLOODWAIT_RETRIES", 1)
    signer = signer_factory()
    call = AsyncMock(side_effect=core.errors.FloodWait(2))

    with pytest.raises(core.errors.FloodWait):
        await signer._call_telegram_api("test", call)

    assert call.await_count == 2
    api_clock.sleep.assert_awaited_once_with(2 + core._API_FLOODWAIT_PADDING_SECONDS)
    assert signer.app.key in core._API_LAST_CALL_AT


@pytest.mark.asyncio
async def test_call_telegram_api_without_floodwait_retry_raises_immediately(
    signer_factory, api_clock
):
    signer = signer_factory()
    call = AsyncMock(side_effect=core.errors.FloodWait(3))

    with pytest.raises(core.errors.FloodWait):
        await signer._call_telegram_api("test", call, retry_on_floodwait=False)

    call.assert_awaited_once()
    api_clock.sleep.assert_not_awaited()
    assert signer.app.key in core._API_LAST_CALL_AT


@pytest.mark.asyncio
async def test_call_telegram_api_is_serialized_for_same_account(
    signer_factory, no_api_delay
):
    signer1 = signer_factory(task_name="task_a")
    signer2 = signer_factory(task_name="task_b")

    active = 0
    max_active = 0

    async def critical_api():
        nonlocal active, max_active
        active += 1
        max_active = max(max_active, active)
        await asyncio.sleep(0)
        active -= 1
        return "done"

    await asyncio.gather(
        signer1._call_telegram_api("critical", critical_api),
        signer2._call_telegram_api("critical", critical_api),
    )

    assert max_active == 1


@pytest.mark.asyncio
async def test_wait_for_send_text_passes_message_thread_id(signer_factory):
    signer = signer_factory()
    signer.send_message = AsyncMock(return_value=None)
    chat = SignChatV3(
        chat_id=-1003763902761,
        message_thread_id=1,
        delete_after=10,
        actions=[SendTextAction(text="checkin")],
    )

    await signer.wait_for(chat, chat.actions[0])

    signer.send_message.assert_awaited_once_with(
        -1003763902761,
        "checkin",
        10,
        message_thread_id=1,
    )


@pytest.mark.asyncio
async def test_resolve_chat_route_key_supports_username(monkeypatch, signer_factory):
    signer = signer_factory()
    signer.context = signer.ensure_ctx()
    chat = SignChatV3(
        chat_id="@neo",
        actions=[SendTextAction(text="checkin")],
    )

    async def fake_get_chat(chat_id):
        assert chat_id == "@neo"
        return Chat(id=-1003763902761)

    monkeypatch.setattr(signer.app, "get_chat", fake_get_chat)

    route_key = await signer.resolve_chat_route_key(chat)

    assert route_key == (-1003763902761, None)
    assert signer.context.resolved_route_keys[("@neo", None)] == route_key


@pytest.fixture
def skip_message_poll_delay(core_asyncio):
    # 这些用例在轮询前已放入消息，只需让出事件循环。
    core_asyncio.sleep = lambda _: asyncio.sleep(0)


@pytest.mark.asyncio
async def test_wait_for_uses_resolved_route_key_for_username(
    signer_factory, skip_message_poll_delay
):
    signer = signer_factory()
    signer.context = signer.ensure_ctx()
    chat = SignChatV3(
        chat_id="@neo",
        actions=[ClickKeyboardByTextAction(text="签到")],
    )
    raw_key = signer.get_route_key("@neo", None)
    resolved_key = signer.get_route_key(-1003763902761, None)
    message = Message(id=99, text="签到", photo=None, reply_markup=None)
    signer.context.resolved_route_keys[raw_key] = resolved_key
    signer.context.chat_messages[resolved_key][99] = message
    signer._click_keyboard_by_text = AsyncMock(return_value=True)

    await signer.wait_for(chat, chat.actions[0], timeout=0.5)

    signer._click_keyboard_by_text.assert_awaited_once_with(chat.actions[0], message)
    assert signer.context.chat_messages[resolved_key][99] is None


@pytest.mark.asyncio
async def test_wait_for_skips_consumed_message_placeholders(
    signer_factory, skip_message_poll_delay
):
    signer = signer_factory()
    signer.context = signer.ensure_ctx()
    chat = SignChatV3(
        chat_id=123,
        actions=[ClickKeyboardByTextAction(text="签到")],
    )
    route_key = signer.get_route_key(123, None)
    message = Message(
        id=100,
        text="签到",
        photo=None,
        reply_markup=None,
    )
    signer.context.chat_messages[route_key][99] = None
    signer.context.chat_messages[route_key][100] = message
    signer._click_keyboard_by_text = AsyncMock(return_value=True)

    await signer.wait_for(chat, chat.actions[0], timeout=0.5)

    signer._click_keyboard_by_text.assert_awaited_once_with(chat.actions[0], message)
    assert signer.context.chat_messages[route_key][99] is None
    assert signer.context.chat_messages[route_key][100] is None


@pytest.fixture
def ai_signer(signer_factory):
    signer = signer_factory()
    ai = Mock(spec=ai_tools.AITools)
    signer.get_ai_tools = lambda: ai
    signer.request_callback_answer = AsyncMock(return_value=None)
    signer.send_message = AsyncMock(return_value=None)
    signer.app.download_media = AsyncMock(return_value=BytesIO(b"image-bytes"))
    return signer, ai


def answer_button(text, value=None):
    return InlineKeyboardButton(text, callback_data=f"answer:{value or text}")


@pytest.mark.parametrize(
    "answer", ["8", '"8"', "'8'", "“8”", "‘8’", "`8`", '  " 8 "  ']
)
@pytest.mark.asyncio
async def test_reply_by_calculation_problem_clicks_caption_inline_answer(
    ai_signer,
    answer,
):
    signer, ai = ai_signer
    ai.calculate_problem.return_value = answer
    message = Message(
        id=99,
        caption="17 - 9 = ?",
        chat=Chat(id=123),
        message_thread_id=1,
        reply_markup=InlineKeyboardMarkup([[answer_button("8"), answer_button("17")]]),
    )

    ok = await signer._reply_by_calculation_problem(
        ReplyByCalculationProblemAction(prompt="忽略题号"),
        message,
    )

    assert ok is True
    ai.calculate_problem.assert_awaited_once()
    assert ai.calculate_problem.await_args.kwargs == {"sys_prompt": "忽略题号"}
    query = ai.calculate_problem.await_args.args[0]
    assert "17 - 9 = ?" in query
    assert "可选答案" in query
    assert '"8"' in query
    assert '"17"' in query
    signer.request_callback_answer.assert_awaited_once_with(
        signer.app, 123, 99, "answer:8"
    )
    signer.send_message.assert_not_awaited()


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("answer", "options", "expected"),
    [
        ('"28"', ["26", "31", "28", "27"], "28"),
        ('"28"', ["28", '"28"'], '"28"'),
        ('"99"', ["26", "31", "28", "27"], None),
        ('"28', ["26", "31", "28", "27"], None),
        ("答案是28", ["26", "31", "28", "27"], None),
    ],
)
async def test_reply_by_calculation_problem_matches_quoted_answer(
    ai_signer, answer, options, expected
):
    signer, ai = ai_signer
    ai.calculate_problem.return_value = answer
    message = Message(
        id=99,
        text="请在60秒内点击正确答案：7 * 4 = ?",
        chat=Chat(id=123),
        reply_markup=InlineKeyboardMarkup(
            [
                [answer_button(text) for text in row]
                for row in [options[:2], options[2:]]
                if row
            ]
        ),
    )

    ok = await signer._reply_by_calculation_problem(
        ReplyByCalculationProblemAction(), message
    )

    assert ok is (expected is not None)
    if expected is None:
        signer.request_callback_answer.assert_not_awaited()
    else:
        signer.request_callback_answer.assert_awaited_once_with(
            signer.app, 123, 99, f"answer:{expected}"
        )
    signer.send_message.assert_not_awaited()


@pytest.mark.asyncio
async def test_reply_by_calculation_problem_clicks_non_numeric_inline_answer(
    ai_signer,
):
    signer, ai = ai_signer
    ai.calculate_problem.return_value = "选项B"
    message = Message(
        id=99,
        caption="请选择正确答案",
        chat=Chat(id=123),
        message_thread_id=1,
        reply_markup=InlineKeyboardMarkup(
            [[answer_button("选项A", "a"), answer_button("选项B", "b")]]
        ),
    )

    ok = await signer._reply_by_calculation_problem(
        ReplyByCalculationProblemAction(),
        message,
    )

    assert ok is True
    query = ai.calculate_problem.await_args.args[0]
    assert '"选项A"' in query
    assert '"选项B"' in query
    signer.request_callback_answer.assert_awaited_once_with(
        signer.app, 123, 99, "answer:b"
    )
    signer.send_message.assert_not_awaited()


@pytest.mark.asyncio
async def test_reply_by_calculation_problem_sends_caption_answer_without_keyboard(
    ai_signer,
):
    signer, ai = ai_signer
    ai.calculate_problem.return_value = "8"
    message = Message(
        id=99,
        caption="17 - 9 = ?",
        chat=Chat(id=123),
        message_thread_id=1,
    )

    ok = await signer._reply_by_calculation_problem(
        ReplyByCalculationProblemAction(),
        message,
    )

    assert ok is True
    ai.calculate_problem.assert_awaited_once_with("17 - 9 = ?", sys_prompt=None)
    signer.send_message.assert_awaited_once_with(123, "8", message_thread_id=1)
    signer.request_callback_answer.assert_not_awaited()


@pytest.mark.asyncio
async def test_choose_option_by_image_uses_caption_and_option_index(ai_signer):
    signer, ai = ai_signer
    ai.choose_option_by_image.return_value = 1
    message = Message(
        id=99,
        caption="请点击图中的物品",
        chat=Chat(id=123),
        photo=make_photo(file_id="photo-id"),
        reply_markup=InlineKeyboardMarkup(
            [[answer_button("手机", "phone"), answer_button("电视盒子", "tv")]]
        ),
    )

    ok = await signer._choose_option_by_image(ChooseOptionByImageAction(), message)

    assert ok is True
    signer.app.download_media.assert_awaited_once_with("photo-id", in_memory=True)
    ai.choose_option_by_image.assert_awaited_once_with(
        b"image-bytes",
        "请点击图中的物品",
        [(0, "手机"), (1, "电视盒子")],
        sys_prompt=None,
    )
    signer.request_callback_answer.assert_awaited_once_with(
        signer.app, 123, 99, "answer:tv"
    )


@pytest.mark.asyncio
async def test_choose_option_by_image_uses_previous_photo_for_split_keyboard(
    ai_signer,
):
    signer, ai = ai_signer
    ai.choose_option_by_image.return_value = 1
    photo_message = Message(
        id=98,
        chat=Chat(id=123),
        photo=make_photo(file_id="photo-id"),
    )
    button_message = Message(
        id=99,
        text="请选择图中的物品",
        chat=Chat(id=123),
        reply_markup=InlineKeyboardMarkup(
            [[answer_button("手机", "phone"), answer_button("电视盒子", "tv")]]
        ),
    )

    ok = await signer._choose_option_by_image(
        ChooseOptionByImageAction(prompt="只看图中间的物品"),
        button_message,
        [photo_message, button_message],
    )

    assert ok is True
    signer.app.download_media.assert_awaited_once_with("photo-id", in_memory=True)
    ai.choose_option_by_image.assert_awaited_once_with(
        b"image-bytes",
        "请选择图中的物品",
        [(0, "手机"), (1, "电视盒子")],
        sys_prompt="只看图中间的物品",
    )
    signer.request_callback_answer.assert_awaited_once_with(
        signer.app, 123, 99, "answer:tv"
    )


@pytest.mark.asyncio
async def test_choose_option_by_image_rejects_invalid_option_index(ai_signer):
    signer, ai = ai_signer
    ai.choose_option_by_image.return_value = 9
    message = Message(
        id=99,
        caption="请点击图中的物品",
        chat=Chat(id=123),
        photo=make_photo(file_id="photo-id"),
        reply_markup=InlineKeyboardMarkup([[answer_button("手机", "phone")]]),
    )

    ok = await signer._choose_option_by_image(ChooseOptionByImageAction(), message)

    assert ok is False
    signer.request_callback_answer.assert_not_awaited()


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "target, topic, incoming_topic",
    [
        (-1003763902761, 11, 11),
        (-1003763902761, None, 22),
        ("@neo", None, None),
    ],
    ids=["topic", "fallback-to-chat", "resolved-username"],
)
async def test_on_message_routes_to_configured_chat(
    signer_factory, target, topic, incoming_topic
):
    signer = signer_factory()
    signer.context = signer.ensure_ctx()
    chat_id = -1003763902761
    key = signer.get_route_key(chat_id, topic)
    signer.context.sign_chats[key].append(
        SignChatV3(
            chat_id=target,
            message_thread_id=topic,
            actions=[SendTextAction(text="checkin")],
        )
    )
    message = Message(chat=Chat(id=chat_id), message_thread_id=incoming_topic, id=99)

    await signer._on_message(signer.app, message)

    assert signer.context.chat_messages[key][message.id] is message


@pytest.mark.asyncio
async def test_on_message_ignores_unexpected_chat(signer_factory):
    signer = signer_factory()
    signer.context = signer.ensure_ctx()
    message = Message(
        chat=Chat(id=-1003763902761),
        message_thread_id=22,
        id=100,
    )

    await signer._on_message(signer.app, message)

    assert signer.context.chat_messages == {}


def test_normal_run_skips_username_resolution_errors_per_chat(
    signer_factory, telegram_server
):
    signer = signer_factory(session_string=telegram_server.session_string)
    signer.user = User(id=1)
    good = SignChatV3(chat_id=123456, actions=[SendTextAction(text="good")])
    signer.write_config(
        SignConfigV3(
            chats=[
                SignChatV3(chat_id="@bad", actions=[SendTextAction(text="bad")]),
                good,
            ],
            sign_at="0 0 * * *",
            sign_interval=0,
        )
    )
    signer.sign_a_chat = AsyncMock()

    telegram_server.responses[raw.functions.contacts.ResolveUsername] = (
        core.errors.UsernameNotOccupied("bad")
    )

    signer.app_run(signer.normal_run(only_once=True))

    signer.sign_a_chat.assert_awaited_once_with(good)


def test_normal_run_skips_failing_chat_after_send_error(
    signer_factory, telegram_server
):
    signer = signer_factory(session_string=telegram_server.session_string)
    signer.user = User(id=1)
    signer.write_config(
        SignConfigV3(
            chats=[
                SignChatV3(
                    chat_id=1,
                    action_interval=0,
                    actions=[
                        SendTextAction(text="start"),
                        SendTextAction(text="must skip"),
                    ],
                ),
                SignChatV3(
                    chat_id=2, action_interval=0, actions=[SendTextAction(text="next")]
                ),
            ],
            sign_at="0 0 * * *",
            sign_interval=0,
        )
    )
    signer.send_message = AsyncMock(side_effect=[OSError("chat action failed"), None])

    signer.app_run(asyncio.wait_for(signer.run_once(0), timeout=5))

    assert [call.args[:2] for call in signer.send_message.await_args_list] == [
        (1, "start"),
        (2, "next"),
    ]
    assert signer.load_sign_record()


@pytest.mark.parametrize("transport_error", [ConnectionError, TimeoutError])
def test_normal_run_retries_after_telegram_transport_failure(
    signer_factory, telegram_server, monkeypatch, transport_error, core_asyncio
):
    signer = signer_factory(session_string=telegram_server.session_string)
    signer.user = User(id=1)
    signer.write_config(
        SignConfigV3(
            chats=[
                SignChatV3(
                    chat_id=chat_id,
                    action_interval=0,
                    actions=[SendTextAction(text="checkin")],
                )
                for chat_id in (1, 2)
            ],
            sign_at="0 0 * * *",
            sign_interval=0,
        )
    )
    attempts = []
    records_at_backoff = []

    async def send_message(chat_id, *_args, **_kwargs):
        connection = len(telegram_server.started)
        attempts.append((connection, chat_id))
        if connection == 1:
            raise transport_error("Telegram transport interrupted")

    async def skip_retry_delay(delay):
        if delay == 30:
            records_at_backoff.append(signer.load_sign_record())
        else:
            await asyncio.sleep(delay)

    monkeypatch.setattr(signer.app, "send_message", send_message)
    core_asyncio.sleep = skip_retry_delay

    signer.app_run(asyncio.wait_for(signer.normal_run(only_once=True), timeout=5))

    assert records_at_backoff == [{}]
    assert attempts == [(1, 1), (2, 1), (2, 2)]
    assert signer.load_sign_record()


@pytest.mark.parametrize("transport_error", [ConnectionError, TimeoutError])
def test_normal_run_does_not_replay_completed_chats_after_transport_failure(
    signer_factory, telegram_server, monkeypatch, transport_error, core_asyncio
):
    signer = signer_factory(session_string=telegram_server.session_string)
    signer.user = User(id=1)
    signer.write_config(
        SignConfigV3(
            chats=[
                SignChatV3(
                    chat_id=chat_id,
                    action_interval=0,
                    actions=[SendTextAction(text="checkin")],
                )
                for chat_id in (1, 2, 3)
            ],
            sign_at="0 0 * * *",
            sign_interval=0,
        )
    )
    attempts = []

    async def send_message(chat_id, *_args, **_kwargs):
        connection = len(telegram_server.started)
        attempts.append((connection, chat_id))
        if connection == 1 and chat_id == 2:
            raise transport_error("Telegram transport interrupted")

    async def skip_retry_delay(delay):
        if delay != 30:
            await asyncio.sleep(delay)

    monkeypatch.setattr(signer.app, "send_message", send_message)
    core_asyncio.sleep = skip_retry_delay

    result = signer.app_run(
        asyncio.wait_for(signer.normal_run(only_once=True), timeout=5)
    )

    assert attempts == [(1, 1), (1, 2), (2, 2), (2, 3)]
    assert result.outcome == "success"
    assert result.total == 3
    assert result.succeeded == 3
    stats = signer.sign_record_store.daily_stats()
    assert len(stats) == 1
    assert stats[0]["attempted"] == 3
    assert stats[0]["succeeded"] == 3
    assert signer.load_sign_record()


def test_normal_run_preserves_prior_failure_after_transport_failure(
    signer_factory, telegram_server, monkeypatch, core_asyncio
):
    signer = signer_factory(session_string=telegram_server.session_string)
    signer.user = User(id=1)
    signer.write_config(
        SignConfigV3(
            chats=[
                SignChatV3(
                    chat_id=chat_id,
                    action_interval=0,
                    actions=[SendTextAction(text="checkin")],
                )
                for chat_id in (1, 2, 3)
            ],
            sign_at="0 0 * * *",
            sign_interval=0,
        )
    )
    attempts = []

    async def send_message(chat_id, *_args, **_kwargs):
        connection = len(telegram_server.started)
        attempts.append((connection, chat_id))
        if connection == 1 and chat_id == 1:
            raise OSError("chat action failed")
        if connection == 1 and chat_id == 3:
            raise ConnectionError("Telegram transport interrupted")

    async def skip_retry_delay(delay):
        if delay != 30:
            await asyncio.sleep(delay)

    monkeypatch.setattr(signer.app, "send_message", send_message)
    core_asyncio.sleep = skip_retry_delay

    result = signer.app_run(
        asyncio.wait_for(signer.normal_run(only_once=True), timeout=5)
    )

    assert attempts == [(1, 1), (1, 2), (1, 3), (2, 3)]
    assert result.outcome == "partial"
    assert result.total == 3
    assert result.succeeded == 2
    assert result.failed_chats == [1]
    assert result.failed_targets == [(0, 1, None)]
    stats = signer.sign_record_store.daily_stats()
    assert len(stats) == 1
    assert stats[0]["attempted"] == 3
    assert stats[0]["succeeded"] == 2
    assert signer.load_sign_record()


def test_normal_run_persists_record_when_retry_tail_fails_after_prior_success(
    signer_factory, telegram_server, monkeypatch, core_asyncio
):
    signer = signer_factory(session_string=telegram_server.session_string)
    signer.user = User(id=1)
    signer.write_config(
        SignConfigV3(
            chats=[
                SignChatV3(
                    chat_id=chat_id,
                    action_interval=0,
                    actions=[SendTextAction(text="checkin")],
                )
                for chat_id in (1, 2)
            ],
            sign_at="0 0 * * *",
            sign_interval=0,
        )
    )
    attempts = []

    async def send_message(chat_id, *_args, **_kwargs):
        connection = len(telegram_server.started)
        attempts.append((connection, chat_id))
        if connection == 1 and chat_id == 2:
            raise TimeoutError("Telegram transport interrupted")
        if connection == 2 and chat_id == 2:
            raise ValueError("image answer invalid")

    async def skip_retry_delay(delay):
        if delay != 30:
            await asyncio.sleep(delay)

    monkeypatch.setattr(signer.app, "send_message", send_message)
    core_asyncio.sleep = skip_retry_delay

    result = signer.app_run(
        asyncio.wait_for(signer.normal_run(only_once=True), timeout=5)
    )

    assert attempts == [(1, 1), (1, 2), (2, 2)]
    assert result.outcome == "partial"
    assert result.total == 2
    assert result.succeeded == 1
    assert result.failed_chats == [2]
    assert signer.load_sign_record()


def test_normal_run_retry_does_not_replay_completed_chats_after_transport_failure(
    signer_factory, telegram_server, monkeypatch
):
    signer = signer_factory(session_string=telegram_server.session_string)
    signer.user = User(id=1)
    signer.write_config(
        SignConfigV3(
            chats=[
                SignChatV3(
                    chat_id=chat_id,
                    action_interval=0,
                    actions=[SendTextAction(text="checkin")],
                )
                for chat_id in (1, 2, 3)
            ],
            sign_at="0 0 * * *",
            sign_interval=0,
        )
    )
    attempts = []
    results = []
    stop_event = asyncio.Event()

    async def send_message(chat_id, *_args, **_kwargs):
        connection = len(telegram_server.started)
        attempts.append((connection, chat_id))
        if connection == 1 and chat_id in (2, 3):
            raise ValueError("initial failure")
        if connection == 2 and chat_id == 3:
            raise ConnectionError("transport interrupted during retry")

    def on_sign_result(res):
        results.append((res.total, res.succeeded, res.failed_chats))
        if len(results) >= 2:
            stop_event.set()

    def on_retry_ready(event):
        if event is not None and len(results) == 1:
            event.set()

    async def skip_retry_delay(event, delay):
        if delay == 30:
            return False
        return await asyncio.wait_for(event.wait(), timeout=delay)

    signer.on_sign_result = on_sign_result
    signer.on_retry_ready = on_retry_ready
    monkeypatch.setattr(signer.app, "send_message", send_message)
    monkeypatch.setattr(signer, "sleep_or_stop", skip_retry_delay)

    signer.app_run(
        asyncio.wait_for(signer.normal_run(stop_event=stop_event), timeout=5)
    )

    assert attempts == [(1, 1), (1, 2), (1, 3), (2, 2), (2, 3), (3, 3)]
    assert results == [(3, 1, [2, 3]), (3, 3, [])]
    stats = signer.sign_record_store.daily_stats()
    assert len(stats) == 1
    assert stats[0]["attempted"] == 5
    assert stats[0]["succeeded"] == 3


@pytest.mark.parametrize(
    ("action", "status_code", "payload", "expected_error"),
    [
        pytest.param(
            ReplyByCalculationProblemAction(),
            400,
            {"error": {"message": "invalid model with a test secret"}},
            "BadRequestError (HTTP 400)",
            id="invalid-model",
        ),
        pytest.param(
            ChooseOptionByImageAction(),
            200,
            {"choices": [{"message": {"content": '{"reason": "test secret"}'}}]},
            "KeyError",
            id="missing-image-option",
        ),
    ],
)
def test_multi_run_skips_only_chat_with_ai_failure(
    signer_factory,
    telegram_server,
    skip_message_poll_delay,
    monkeypatch,
    caplog,
    action,
    status_code,
    payload,
    expected_error,
):
    logger = logging.getLogger("tg-signer")
    monkeypatch.setattr(logger, "handlers", [])
    monkeypatch.setattr(logger, "propagate", True)
    caplog.set_level(logging.WARNING, logger=logger.name)

    failing = signer_factory(
        account="failing", session_string=telegram_server.session_string
    )
    failing.user = User(id=1)
    failing.write_config(
        SignConfigV3(
            chats=[
                SignChatV3(
                    chat_id=1,
                    action_interval=0,
                    actions=[
                        SendTextAction(text="start"),
                        action,
                        SendTextAction(text="must skip"),
                    ],
                ),
                SignChatV3(
                    chat_id=2, action_interval=0, actions=[SendTextAction(text="next")]
                ),
            ],
            sign_at="0 0 * * *",
            sign_interval=0,
        )
    )
    failing.ensure_ai_cfg = lambda: {"api_key": "test-key"}
    failing.app.download_media = AsyncMock(return_value=BytesIO(b"image"))
    failing.request_callback_answer = AsyncMock()
    message = Message(
        id=7,
        chat=Chat(id=1),
        caption="2 + 2 = ?",
        photo=make_photo(file_id="photo-id"),
        reply_markup=InlineKeyboardMarkup(
            [[InlineKeyboardButton("4", callback_data="four")]]
        ),
    )
    next_chat_started = asyncio.Event()
    healthy_finished = asyncio.Event()

    async def send_message(chat_id, text, *_args, **_kwargs):
        if chat_id == 1 and text == "start":
            await failing._on_message(failing.app, message)
        elif chat_id == 2:
            next_chat_started.set()

    async def run_healthy_account(*_args, **_kwargs):
        await asyncio.wait_for(next_chat_started.wait(), timeout=5)
        healthy_finished.set()

    failing.send_message = AsyncMock(side_effect=send_message)
    failing.run = partial(failing.run, only_once=True)

    # 让 OpenAI SDK 自行选择传输层，只在本机模拟 HTTP 响应。
    class ModelResponse(BaseHTTPRequestHandler):
        def do_POST(self):
            self.rfile.read(int(self.headers["Content-Length"]))
            self.send_response(status_code)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(json.dumps(payload).encode())

    server = HTTPServer(("127.0.0.1", 0), ModelResponse)
    server.timeout = 5
    thread = Thread(target=server.handle_request, daemon=True)
    thread.start()
    monkeypatch.setenv("NO_PROXY", "127.0.0.1")
    monkeypatch.setenv("no_proxy", "127.0.0.1")
    client = AsyncOpenAI(
        api_key="test-key",
        base_url=f"http://127.0.0.1:{server.server_port}/v1",
        max_retries=0,
    )
    monkeypatch.setattr(ai_tools, "get_openai_client", lambda **_kwargs: client)
    workers = {"failing": failing, "healthy": SimpleNamespace(run=run_healthy_account)}
    monkeypatch.setattr(
        signer_cli, "get_signer", lambda _task, ctx, loop: workers[ctx["account"]]
    )
    try:
        signer_cli.run_signers(
            [("task", {"account": account}) for account in workers], 0, None
        )
    finally:
        failing.loop.run_until_complete(client.close())
        thread.join()
        server.server_close()

    assert [call.args[:2] for call in failing.send_message.await_args_list] == [
        (1, "start"),
        (2, "next"),
    ]
    assert healthy_finished.is_set()
    failing.request_callback_answer.assert_not_awaited()
    assert failing.context.waiting_message is None
    assert not failing.context.waiter
    assert not failing.context.chat_messages[(1, None)]
    assert failing.load_sign_record()
    assert "聊天 1 签到失败，跳过当前聊天" in caplog.text
    assert expected_error in caplog.text
    assert "test secret" not in caplog.text


@pytest.mark.asyncio
async def test_signer_does_not_count_timeout_or_callback_failure(signer_factory):
    from tg_signer.core import WorkerError

    worker = signer_factory()
    action = ClickKeyboardByTextAction(text="签到")
    chat = SignChatV3(chat_id=1, actions=[action])
    with pytest.raises(WorkerError, match="等待签到消息超时"):
        await worker.wait_for(chat, action, timeout=0)
    assert not worker.context.waiter

    worker.app.request_callback_answer = AsyncMock(side_effect=TimeoutError)
    with pytest.raises(WorkerError, match="按钮回调失败"):
        await worker.request_callback_answer(worker.app, 1, 2, "callback")
