import asyncio
import json
import logging
from functools import partial
from http.server import BaseHTTPRequestHandler, HTTPServer
from io import BytesIO
from threading import Thread
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from openai import AsyncOpenAI
from pyrogram import raw
from pyrogram.types import (
    Chat,
    Folder,
    ForumTopic,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    Message,
    User,
)

from tests.telegram import make_dialog, make_photo, make_raw_topic
from tg_signer import ai_tools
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
    ChatType,
    chat_has_forum_topics,
    get_client,
    readable_chat,
)
from tg_signer.utils import UserInput


def test_signer_cli_configures_prompts_per_action(signer_factory, monkeypatch):
    answers = iter(["1", "checkin", "y", "4", "看中间", "y", "5", "忽略编号", "n"])
    monkeypatch.setattr("builtins.input", lambda _: next(answers))
    actions = signer_factory()._ask_actions(UserInput())
    assert actions[1].prompt == "看中间"
    assert actions[2].prompt == "忽略编号"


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


def collect_outputs(monkeypatch, core):
    outputs = []

    def fake_print_to_user(message=""):
        outputs.append(message)

    monkeypatch.setattr(core, "print_to_user", fake_print_to_user)
    return outputs


def patch_client_methods(
    monkeypatch,
    core,
    *,
    start=None,
    stop=None,
    get_me=None,
    get_dialogs=None,
    get_folders=None,
):
    async def fake_start(self):
        await asyncio.sleep(0)

    async def fake_stop(self):
        await asyncio.sleep(0)

    async def fake_get_me(self):
        await asyncio.sleep(0)
        return User(id=123456)

    async def fake_get_dialogs(self, limit):
        del limit
        for _ in ():
            yield

    async def fake_get_folders(self):
        return []

    monkeypatch.setattr(core.Client, "start", start or fake_start)
    monkeypatch.setattr(core.Client, "stop", stop or fake_stop)
    monkeypatch.setattr(core.Client, "get_me", get_me or fake_get_me)
    monkeypatch.setattr(core.Client, "get_dialogs", get_dialogs or fake_get_dialogs)
    monkeypatch.setattr(core.Client, "get_folders", get_folders or fake_get_folders)


def setup_login_test(monkeypatch, core, dialogs):
    async def fake_get_dialogs(self, limit):
        del limit
        for chat in dialogs:
            yield make_dialog(chat=chat)

    patch_client_methods(monkeypatch, core, get_dialogs=fake_get_dialogs)
    return collect_outputs(monkeypatch, core)


def test_get_client_caching(tmp_path):
    """get_client 应为相同键返回同一实例，为不同键返回不同实例。"""
    import tg_signer.core as core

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


@pytest.mark.parametrize(
    ("chat_type", "expected"),
    [
        pytest.param(ChatType.FORUM, "论坛群组", id="forum"),
        pytest.param(ChatType.DIRECT, "频道私信", id="direct"),
    ],
)
def test_readable_chat_supports_new_chat_types(chat_type, expected):
    chat = Chat(
        id=-2001,
        title="test-chat",
        type=chat_type,
        username=None,
        first_name=None,
    )

    assert f"type: {expected}" in readable_chat(chat)


@pytest.mark.parametrize(
    ("chat", "expected"),
    [
        pytest.param(
            Chat(id=1, type="private", is_forum=False),
            False,
            id="private",
        ),
        pytest.param(
            Chat(id=1, type=None, is_forum=False),
            False,
            id="unknown",
        ),
    ],
)
def test_chat_has_forum_topics_returns_false_for_non_forum_chat(chat, expected):
    assert chat_has_forum_topics(chat) is expected


@pytest.mark.parametrize(
    "chat",
    [
        pytest.param(
            Chat(id=1, type=ChatType.SUPERGROUP, is_forum=True),
            id="forum-supergroup",
        ),
        pytest.param(
            Chat(id=1, type=ChatType.FORUM, is_forum=False),
            id="forum",
        ),
    ],
)
def test_chat_has_forum_topics_returns_true_for_forum_chat(chat):
    assert chat_has_forum_topics(chat) is True


def test_chat_has_forum_topics_returns_false_for_direct_chat():
    chat = Chat(id=1, type=ChatType.DIRECT, is_forum=False)

    assert chat_has_forum_topics(chat) is False


@pytest.mark.asyncio
async def test_client_context_manager_reference_counting_and_start_stop(
    monkeypatch, tmp_path
):
    """验证进入和退出异步上下文管理器时会更新引用计数。

    嵌套进入时只调用一次 start，并在最后退出后调用 stop。通过 monkeypatch
    替换 start 和 stop，以避免网络操作。
    """
    import tg_signer.core as core

    start_stop_calls = []

    async def fake_start(self):
        # 主动让出一次事件循环，确保异步行为正确。
        await asyncio.sleep(0)
        start_stop_calls.append("start")
        self._fake_started = True

    async def fake_stop(self):
        await asyncio.sleep(0)
        start_stop_calls.append("stop")
        self._fake_started = False

    monkeypatch.setattr(core.Client, "start", fake_start)
    monkeypatch.setattr(core.Client, "stop", fake_stop)

    name = "acct"
    client = get_client(
        name=name,
        workdir=tmp_path,
    )
    key = client.key
    assert len(core._CLIENT_INSTANCES) == 1
    assert key in core._CLIENT_INSTANCES

    # 进入外层上下文。
    async with client as c1:
        assert c1 is client
        # 引用计数应为 1。
        assert core._CLIENT_REFS[key] == 1
        assert getattr(client, "_fake_started", False) is True

        # 嵌套进入时不应再次调用 start。
        async with client as c2:
            assert c2 is client
            assert core._CLIENT_REFS[key] == 2
            assert getattr(client, "_fake_started", False) is True

        # 退出内层上下文后引用计数恢复为 1，Client 仍保持启动。
        assert core._CLIENT_REFS[key] == 1
        assert getattr(client, "_fake_started", False) is True

    # 退出外层上下文后引用计数应为 0，并且应已调用 stop。
    assert core._CLIENT_REFS[key] == 0
    assert getattr(client, "_fake_started", False) is False

    # 确保 start 和 stop 都只调用一次。
    assert start_stop_calls.count("start") == 1
    assert start_stop_calls.count("stop") == 1

    # 缓存已停止的实例，使同一 Server 进程中的后续 worker 可以为该 Telegram session
    # 复用同一个 Client。
    assert core._CLIENT_INSTANCES[key] is client


@pytest.mark.asyncio
async def test_client_context_manager_releases_lease_on_connection_error_during_start(
    monkeypatch, tmp_path
):
    import tg_signer.core as core

    start_calls = 0

    async def fake_start(self):
        del self
        nonlocal start_calls
        start_calls += 1
        raise ConnectionError("temporary network issue")

    monkeypatch.setattr(core.Client, "start", fake_start)

    client = get_client(name="acct", workdir=tmp_path)
    key = client.key

    with pytest.raises(ConnectionError, match="temporary network issue"):
        async with client:
            pytest.fail("未启动的客户端不能进入上下文")
    assert core._CLIENT_REFS[key] == 0
    assert client._session_lease is None

    assert start_calls == 1
    assert core._CLIENT_INSTANCES[key] is client


@pytest.mark.asyncio
async def test_client_context_manager_ignores_connection_error_during_stop(
    monkeypatch, tmp_path
):
    import tg_signer.core as core

    stop_calls = 0

    async def fake_start(self):
        self._started = True

    async def fake_stop(self):
        del self
        nonlocal stop_calls
        stop_calls += 1
        raise ConnectionError("temporary network issue")

    monkeypatch.setattr(core.Client, "start", fake_start)
    monkeypatch.setattr(core.Client, "stop", fake_stop)

    client = get_client(name="acct", workdir=tmp_path)
    key = client.key

    async with client:
        assert core._CLIENT_REFS[key] == 1

    assert stop_calls == 1
    assert core._CLIENT_INSTANCES[key] is client


@pytest.mark.asyncio
async def test_login_bootstrap_is_shared_between_concurrent_workers(
    monkeypatch, signer_factory
):
    """同一账户的并发 worker 应只执行一次 get_me/get_dialogs 登录初始化。"""
    import tg_signer.core as core

    calls = {"get_me": 0, "get_dialogs": 0}

    async def fake_get_me(self):
        calls["get_me"] += 1
        await asyncio.sleep(0)
        return User(id=123456)

    async def fake_get_dialogs(self, limit):
        del limit
        calls["get_dialogs"] += 1
        chat = Chat(
            id=10001,
            title="test-chat",
            type="private",
            username=None,
            first_name="test",
            last_name=None,
        )
        yield make_dialog(chat=chat)

    patch_client_methods(
        monkeypatch,
        core,
        get_me=fake_get_me,
        get_dialogs=fake_get_dialogs,
    )

    signer1 = signer_factory(task_name="task_a")
    signer2 = signer_factory(
        task_name="task_b",
    )

    await asyncio.gather(
        signer1.login(num_of_dialogs=20, print_chat=False),
        signer2.login(num_of_dialogs=20, print_chat=False),
    )

    assert calls["get_me"] == 1
    assert calls["get_dialogs"] == 1
    assert signer1.user.id == signer2.user.id == 123456


@pytest.mark.asyncio
@pytest.mark.parametrize("folder_selector", ["Sign", "7"])
async def test_login_loads_explicit_folder_chats(
    monkeypatch, signer_factory, folder_selector
):
    import tg_signer.core as core

    chat_a = Chat(
        id=1001,
        title="A",
        type="private",
        username="chat_a",
        first_name="A",
        last_name=None,
    )
    chat_b = Chat(
        id=1002,
        title="B",
        type="private",
        username="chat_b",
        first_name="B",
        last_name=None,
    )
    folder = Folder(
        id=7,
        name="Sign",
        pinned_chats=[chat_a, None],
        included_chats=[None, chat_a, chat_b],
        exclude_archived=True,
    )
    calls = {"get_dialogs": 0, "get_folders": 0}

    async def fake_get_dialogs(self, limit):
        del self, limit
        calls["get_dialogs"] += 1
        for _ in ():
            yield

    async def fake_get_folders(self):
        del self
        calls["get_folders"] += 1
        return [folder]

    patch_client_methods(
        monkeypatch,
        core,
        get_dialogs=fake_get_dialogs,
        get_folders=fake_get_folders,
    )
    outputs = collect_outputs(monkeypatch, core)
    signer = signer_factory()

    await signer.login(folder=folder_selector, print_chat=True)

    latest_chats_file = signer.get_user_dir(signer.user) / "latest_chats.json"
    assert not latest_chats_file.exists()
    assert calls == {"get_dialogs": 0, "get_folders": 1}
    assert [line.split(",")[0] for line in outputs if line.startswith("id: ")] == [
        "id: 1001",
        "id: 1002",
    ]
    assert any("Folder: id: 7, name: Sign" in str(message) for message in outputs)


@pytest.mark.asyncio
async def test_login_rejects_folder_with_dynamic_rules(monkeypatch, signer_factory):
    import tg_signer.core as core

    folder = Folder(
        id=7,
        name="Personal",
        pinned_chats=[],
        included_chats=[],
        excluded_chats=[],
        include_contacts=True,
    )

    async def fake_get_folders(self):
        del self
        return [folder]

    patch_client_methods(monkeypatch, core, get_folders=fake_get_folders)
    signer = signer_factory()

    with pytest.raises(core.ChatFolderError, match="仅支持手动添加对话"):
        await signer.login(folder="Personal")


@pytest.mark.asyncio
async def test_login_reports_available_folders_when_selection_is_missing(
    monkeypatch, signer_factory
):
    import tg_signer.core as core

    folder = Folder(id=7, name="Sign")

    async def fake_get_folders(self):
        del self
        return [folder]

    patch_client_methods(monkeypatch, core, get_folders=fake_get_folders)
    signer = signer_factory()

    with pytest.raises(core.ChatFolderError, match="7:Sign"):
        await signer.login(folder="Missing")


def test_user_signer_load_sign_record_migrates_legacy_json(signer_factory):
    signer = signer_factory(task_name="linuxdo")
    signer.user = User(id=123456)
    legacy_record_file = signer.task_dir / "sign_record.json"
    legacy_record_file.write_text(
        json.dumps({"2026-03-17": "2026-03-17T06:00:00+08:00"}),
        encoding="utf-8",
    )

    records = signer.load_sign_record()

    assert records == {"2026-03-17": "2026-03-17T06:00:00+08:00"}
    assert signer.sign_record_store.load_records("linuxdo", "123456") == records


def test_user_signer_load_sign_record_logs_migration_hint(monkeypatch, signer_factory):
    signer = signer_factory(task_name="linuxdo")
    signer.user = User(id=123456)
    legacy_record_file = signer.task_dir / "sign_record.json"
    legacy_record_file.write_text(
        json.dumps({"2026-03-17": "2026-03-17T06:00:00+08:00"}),
        encoding="utf-8",
    )
    messages = []

    def fake_log(message, level="INFO", **kwargs):
        del kwargs
        messages.append((level, message))

    monkeypatch.setattr(signer, "log", fake_log)

    signer.load_sign_record()

    assert any(
        level == "WARNING" and "migrate-sign-records" in message
        for level, message in messages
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


@pytest.mark.asyncio
async def test_login_skips_topics_for_non_forum_supergroup(monkeypatch, signer_factory):
    import tg_signer.core as core

    chat = Chat(
        id=-1001,
        title="plain-supergroup",
        type=core.ChatType.SUPERGROUP,
        username=None,
        first_name=None,
        last_name=None,
        is_forum=False,
    )
    outputs = setup_login_test(monkeypatch, core, [chat])

    signer = signer_factory()
    signer.get_forum_topics = AsyncMock(return_value=[])

    await signer.login(num_of_dialogs=20, print_chat=True)

    signer.get_forum_topics.assert_not_awaited()
    assert any("plain-supergroup" in str(message) for message in outputs)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("chat_type", "is_forum"),
    [
        pytest.param(ChatType.SUPERGROUP, True, id="legacy-forum-supergroup"),
        pytest.param(ChatType.FORUM, False, id="forum"),
    ],
)
async def test_login_prints_topics_for_forum_chat(
    monkeypatch, signer_factory, chat_type, is_forum
):
    import tg_signer.core as core

    chat = Chat(
        id=-1002,
        title=f"{chat_type.name.lower()}-chat",
        type=chat_type,
        username=None,
        first_name=None,
        last_name=None,
        is_forum=is_forum,
    )
    outputs = setup_login_test(monkeypatch, core, [chat])

    signer = signer_factory()
    signer.get_forum_topics = AsyncMock(
        return_value=[
            ForumTopic(
                id=1,
                name="General",
                is_closed=False,
                is_pinned=False,
            )
        ]
    )

    await signer.login(num_of_dialogs=20, print_chat=True)

    signer.get_forum_topics.assert_awaited_once_with(chat.id, limit=20)
    assert any(
        "message_thread_id: 1, title: General" in str(message) for message in outputs
    )


@pytest.mark.asyncio
async def test_login_skips_topics_for_direct_chat(monkeypatch, signer_factory):
    import tg_signer.core as core

    chat = Chat(
        id=-1004,
        title="direct-chat",
        type=ChatType.DIRECT,
        username=None,
        first_name=None,
        last_name=None,
        is_forum=False,
    )
    outputs = setup_login_test(monkeypatch, core, [chat])

    signer = signer_factory()
    signer.get_forum_topics = AsyncMock(return_value=[])

    await signer.login(num_of_dialogs=20, print_chat=True)

    signer.get_forum_topics.assert_not_awaited()
    assert any("type: 频道私信" in str(message) for message in outputs)


@pytest.mark.asyncio
async def test_login_loads_forum_topics_after_dialog_fetch(monkeypatch, signer_factory):
    import tg_signer.core as core

    async def fake_get_dialogs(self, limit):
        del limit
        yield make_dialog(
            chat=Chat(
                id=-1005,
                title="forum-chat",
                type=core.ChatType.FORUM,
                username=None,
                first_name=None,
                last_name=None,
                is_forum=False,
            )
        )

    async def fake_get_forum_topics(self, chat_id, limit=20):
        del chat_id, limit
        yield ForumTopic(
            id=1,
            name="General",
            is_closed=False,
            is_pinned=False,
        )

    active_operation = None

    async def guarded_call(self, operation, call, **kwargs):
        del kwargs
        nonlocal active_operation
        assert active_operation is None, (
            f"nested api call detected: {active_operation} -> {operation}"
        )
        active_operation = operation
        try:
            return await call()
        finally:
            active_operation = None

    outputs = collect_outputs(monkeypatch, core)

    patch_client_methods(monkeypatch, core, get_dialogs=fake_get_dialogs)
    monkeypatch.setattr(core.Client, "get_forum_topics", fake_get_forum_topics)
    monkeypatch.setattr(core.BaseUserWorker, "_call_telegram_api", guarded_call)

    signer = signer_factory()

    await signer.login(num_of_dialogs=20, print_chat=True)

    assert any("message_thread_id: 1" in str(message) for message in outputs)


@pytest.mark.asyncio
@pytest.mark.parametrize("entrypoint", ["login", "list_topics"])
async def test_topic_output_uses_kurigram_parser(
    monkeypatch, signer_factory, entrypoint
):
    import tg_signer.core as core

    chat = Chat(id=-1005, title="forum-chat", type=ChatType.FORUM)
    outputs = setup_login_test(monkeypatch, core, [chat])
    signer = signer_factory()
    topic = raw.types.ForumTopic(
        id=7,
        date=0,
        peer=raw.types.PeerChannel(channel_id=5),
        title="Check-in",
        icon_color=0,
        top_message=10,
        read_inbox_max_id=0,
        read_outbox_max_id=0,
        unread_count=0,
        unread_mentions_count=0,
        unread_reactions_count=0,
        unread_poll_votes_count=0,
        from_id=raw.types.PeerUser(user_id=123456),
        notify_settings=raw.types.PeerNotifySettings(),
        closed=True,
        pinned=True,
    )
    response = raw.types.messages.ForumTopics(
        count=2,
        topics=[topic, raw.types.ForumTopicDeleted(id=8)],
        messages=[],
        chats=[],
        users=[],
        pts=0,
    )
    monkeypatch.setattr(signer.app, "resolve_peer", AsyncMock(return_value=topic.peer))
    monkeypatch.setattr(signer.app, "invoke", AsyncMock(return_value=response))

    if entrypoint == "login":
        await signer.login(num_of_dialogs=20, print_chat=True)
    else:
        topics = await signer.list_topics(chat.id)
        assert isinstance(topics[0], ForumTopic)
        assert topics[0].name == "Check-in"
        assert topics[1].is_deleted

    assert any(
        "message_thread_id: 7, title: Check-in, closed: True, pinned: True"
        in str(message)
        for message in outputs
    )
    assert any(
        "message_thread_id: 8, title: -, closed: False, pinned: False" in str(message)
        for message in outputs
    )


@pytest.mark.asyncio
async def test_client_get_forum_topics_handles_missing_top_message(
    monkeypatch, signer_factory
):
    signer = signer_factory()
    messages = [
        raw.types.Message(
            id=10,
            peer_id=raw.types.PeerChannel(channel_id=5),
            date=1767225600,
            message="latest",
        )
    ]
    response = raw.types.messages.ForumTopics(
        count=2,
        topics=[
            make_raw_topic(1, "A"),
            make_raw_topic(1, "A duplicate"),
            make_raw_topic(2, "B", top_message=99),
        ],
        messages=messages,
        users=[],
        chats=[
            raw.types.Channel(
                id=5,
                title="Topic test",
                photo=raw.types.ChatPhotoEmpty(),
                date=0,
                megagroup=True,
            )
        ],
        pts=0,
    )
    monkeypatch.setattr(
        signer.app,
        "resolve_peer",
        AsyncMock(return_value=raw.types.InputPeerChannel(channel_id=5, access_hash=1)),
    )
    invoke = AsyncMock(return_value=raw.core.TLObject.read(BytesIO(response.write())))
    monkeypatch.setattr(signer.app, "invoke", invoke)

    topics = await signer.get_forum_topics(-100123, limit=20)

    assert all(isinstance(topic, ForumTopic) for topic in topics)
    assert [topic.id for topic in topics] == [1, 2]
    assert isinstance(topics[0].top_message, Message)
    assert topics[1].top_message is None
    invoke.assert_awaited_once()


@pytest.mark.asyncio
@pytest.mark.parametrize("error_kind", ["timeout", "rpc"])
async def test_login_ignores_topic_lookup_failures(
    monkeypatch, signer_factory, error_kind
):
    import tg_signer.core as core

    chat = Chat(
        id=-1003,
        title="forum-supergroup",
        type=core.ChatType.SUPERGROUP,
        username=None,
        first_name=None,
        last_name=None,
        is_forum=True,
    )
    outputs = setup_login_test(monkeypatch, core, [chat])

    signer = signer_factory()
    if error_kind == "timeout":
        error = asyncio.TimeoutError()
    else:
        error = core.errors.RPCError("boom")
    signer.get_forum_topics = AsyncMock(side_effect=error)

    await signer.login(num_of_dialogs=20, print_chat=True)

    signer.get_forum_topics.assert_awaited_once_with(chat.id, limit=20)
    assert signer.user.id == 123456
    assert not any("message_thread_id:" in str(message) for message in outputs)


@pytest.mark.asyncio
async def test_call_telegram_api_retries_floodwait(monkeypatch, signer_factory):
    import tg_signer.core as core

    monkeypatch.setattr(core, "_API_MIN_INTERVAL_SECONDS", 0.0)
    monkeypatch.setattr(core, "_API_FLOODWAIT_PADDING_SECONDS", 0.0)
    monkeypatch.setattr(core, "_API_MAX_FLOODWAIT_RETRIES", 2)

    waits = []
    real_sleep = core.asyncio.sleep

    async def fake_sleep(seconds):
        waits.append(seconds)
        await real_sleep(0)

    monkeypatch.setattr(core.asyncio, "sleep", fake_sleep)

    signer = signer_factory()

    called = 0

    async def flaky_api():
        nonlocal called
        called += 1
        if called == 1:
            raise core.errors.FloodWait(2)
        return "ok"

    result = await signer._call_telegram_api("test", flaky_api)

    assert result == "ok"
    assert called == 2
    assert waits == [2]


@pytest.mark.asyncio
async def test_call_telegram_api_raises_after_max_floodwait_retries(
    monkeypatch, signer_factory
):
    import tg_signer.core as core

    monkeypatch.setattr(core, "_API_MIN_INTERVAL_SECONDS", 0.0)
    monkeypatch.setattr(core, "_API_FLOODWAIT_PADDING_SECONDS", 0.0)
    monkeypatch.setattr(core, "_API_MAX_FLOODWAIT_RETRIES", 1)

    waits = []
    real_sleep = core.asyncio.sleep

    async def fake_sleep(seconds):
        waits.append(seconds)
        await real_sleep(0)

    monkeypatch.setattr(core.asyncio, "sleep", fake_sleep)

    signer = signer_factory()
    called = 0

    async def always_floodwait():
        nonlocal called
        called += 1
        raise core.errors.FloodWait(2)

    with pytest.raises(core.errors.FloodWait):
        await signer._call_telegram_api("test", always_floodwait)

    assert called == 2
    assert waits == [2]
    assert signer.app.key in core._API_LAST_CALL_AT


@pytest.mark.asyncio
async def test_call_telegram_api_without_floodwait_retry_raises_immediately(
    monkeypatch, signer_factory
):
    import tg_signer.core as core

    monkeypatch.setattr(core, "_API_MIN_INTERVAL_SECONDS", 0.0)
    monkeypatch.setattr(core, "_API_FLOODWAIT_PADDING_SECONDS", 0.0)

    waits = []
    real_sleep = core.asyncio.sleep

    async def fake_sleep(seconds):
        waits.append(seconds)
        await real_sleep(0)

    monkeypatch.setattr(core.asyncio, "sleep", fake_sleep)

    signer = signer_factory()

    async def floodwait_once():
        raise core.errors.FloodWait(3)

    with pytest.raises(core.errors.FloodWait):
        await signer._call_telegram_api(
            "test",
            floodwait_once,
            retry_on_floodwait=False,
        )

    assert waits == []
    assert signer.app.key in core._API_LAST_CALL_AT


@pytest.mark.asyncio
async def test_call_telegram_api_is_serialized_for_same_account(
    monkeypatch, signer_factory
):
    import tg_signer.core as core

    monkeypatch.setattr(core, "_API_MIN_INTERVAL_SECONDS", 0.0)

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


@pytest.mark.asyncio
async def test_wait_for_uses_resolved_route_key_for_username(signer_factory):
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
async def test_wait_for_skips_consumed_message_placeholders(signer_factory):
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


@pytest.mark.parametrize(
    "answer", ["8", '"8"', "'8'", "“8”", "‘8’", "`8`", '  " 8 "  ']
)
@pytest.mark.asyncio
async def test_reply_by_calculation_problem_clicks_caption_inline_answer(
    signer_factory,
    answer,
):
    signer = signer_factory()
    ai_tools = SimpleNamespace(calculate_problem=AsyncMock(return_value=answer))
    signer.get_ai_tools = lambda: ai_tools
    signer.request_callback_answer = AsyncMock(return_value=None)
    signer.send_message = AsyncMock(return_value=None)
    message = Message(
        id=99,
        text=None,
        caption="17 - 9 = ?",
        chat=Chat(id=123),
        message_thread_id=1,
        reply_markup=InlineKeyboardMarkup(
            [
                [
                    InlineKeyboardButton("8", callback_data="answer:8"),
                    InlineKeyboardButton("17", callback_data="answer:17"),
                ]
            ]
        ),
    )

    ok = await signer._reply_by_calculation_problem(
        ReplyByCalculationProblemAction(prompt="忽略题号"),
        message,
    )

    assert ok is True
    ai_tools.calculate_problem.assert_awaited_once()
    assert ai_tools.calculate_problem.await_args.kwargs == {"sys_prompt": "忽略题号"}
    query = ai_tools.calculate_problem.await_args.args[0]
    assert "17 - 9 = ?" in query
    assert "可选答案" in query
    assert '"8"' in query
    assert '"17"' in query
    signer.request_callback_answer.assert_awaited_once_with(
        signer.app,
        123,
        99,
        "answer:8",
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
    signer_factory, answer, options, expected
):
    signer = signer_factory()
    signer.get_ai_tools = lambda: SimpleNamespace(
        calculate_problem=AsyncMock(return_value=answer)
    )
    signer.request_callback_answer = AsyncMock()
    signer.send_message = AsyncMock()
    message = Message(
        id=99,
        text="请在60秒内点击正确答案：7 * 4 = ?",
        chat=Chat(id=123),
        reply_markup=InlineKeyboardMarkup(
            [
                [
                    InlineKeyboardButton(text, callback_data=f"answer:{text}")
                    for text in row
                ]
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
    signer_factory,
):
    signer = signer_factory()
    ai_tools = SimpleNamespace(calculate_problem=AsyncMock(return_value="选项B"))
    signer.get_ai_tools = lambda: ai_tools
    signer.request_callback_answer = AsyncMock(return_value=None)
    signer.send_message = AsyncMock(return_value=None)
    message = Message(
        id=99,
        text=None,
        caption="请选择正确答案",
        chat=Chat(id=123),
        message_thread_id=1,
        reply_markup=InlineKeyboardMarkup(
            [
                [
                    InlineKeyboardButton("选项A", callback_data="answer:a"),
                    InlineKeyboardButton("选项B", callback_data="answer:b"),
                ]
            ]
        ),
    )

    ok = await signer._reply_by_calculation_problem(
        ReplyByCalculationProblemAction(),
        message,
    )

    assert ok is True
    query = ai_tools.calculate_problem.await_args.args[0]
    assert '"选项A"' in query
    assert '"选项B"' in query
    signer.request_callback_answer.assert_awaited_once_with(
        signer.app,
        123,
        99,
        "answer:b",
    )
    signer.send_message.assert_not_awaited()


@pytest.mark.asyncio
async def test_reply_by_calculation_problem_sends_caption_answer_without_keyboard(
    signer_factory,
):
    signer = signer_factory()
    ai_tools = SimpleNamespace(calculate_problem=AsyncMock(return_value="8"))
    signer.get_ai_tools = lambda: ai_tools
    signer.request_callback_answer = AsyncMock(return_value=None)
    signer.send_message = AsyncMock(return_value=None)
    message = Message(
        id=99,
        text=None,
        caption="17 - 9 = ?",
        chat=Chat(id=123),
        message_thread_id=1,
        reply_markup=None,
    )

    ok = await signer._reply_by_calculation_problem(
        ReplyByCalculationProblemAction(),
        message,
    )

    assert ok is True
    ai_tools.calculate_problem.assert_awaited_once_with("17 - 9 = ?", sys_prompt=None)
    signer.send_message.assert_awaited_once_with(123, "8", message_thread_id=1)
    signer.request_callback_answer.assert_not_awaited()


@pytest.mark.asyncio
async def test_choose_option_by_image_uses_caption_and_option_index(signer_factory):
    signer = signer_factory()
    ai_tools = SimpleNamespace(choose_option_by_image=AsyncMock(return_value=1))
    signer.get_ai_tools = lambda: ai_tools
    signer.app.download_media = AsyncMock(return_value=BytesIO(b"image-bytes"))
    signer.request_callback_answer = AsyncMock(return_value=None)
    message = Message(
        id=99,
        text=None,
        caption="请点击图中的物品",
        chat=Chat(id=123),
        photo=make_photo(file_id="photo-id"),
        reply_markup=InlineKeyboardMarkup(
            [
                [
                    InlineKeyboardButton("手机", callback_data="answer:phone"),
                    InlineKeyboardButton("电视盒子", callback_data="answer:tv"),
                ]
            ]
        ),
    )

    ok = await signer._choose_option_by_image(ChooseOptionByImageAction(), message)

    assert ok is True
    signer.app.download_media.assert_awaited_once_with("photo-id", in_memory=True)
    ai_tools.choose_option_by_image.assert_awaited_once_with(
        b"image-bytes",
        "请点击图中的物品",
        [(0, "手机"), (1, "电视盒子")],
        sys_prompt=None,
    )
    signer.request_callback_answer.assert_awaited_once_with(
        signer.app,
        123,
        99,
        "answer:tv",
    )


@pytest.mark.asyncio
async def test_choose_option_by_image_uses_previous_photo_for_split_keyboard(
    signer_factory,
):
    signer = signer_factory()
    ai_tools = SimpleNamespace(choose_option_by_image=AsyncMock(return_value=1))
    signer.get_ai_tools = lambda: ai_tools
    signer.app.download_media = AsyncMock(return_value=BytesIO(b"image-bytes"))
    signer.request_callback_answer = AsyncMock(return_value=None)
    photo_message = Message(
        id=98,
        text=None,
        caption=None,
        chat=Chat(id=123),
        photo=make_photo(file_id="photo-id"),
        reply_markup=None,
    )
    button_message = Message(
        id=99,
        text="请选择图中的物品",
        caption=None,
        chat=Chat(id=123),
        photo=None,
        reply_markup=InlineKeyboardMarkup(
            [
                [
                    InlineKeyboardButton("手机", callback_data="answer:phone"),
                    InlineKeyboardButton("电视盒子", callback_data="answer:tv"),
                ]
            ]
        ),
    )

    ok = await signer._choose_option_by_image(
        ChooseOptionByImageAction(prompt="只看图中间的物品"),
        button_message,
        [photo_message, button_message],
    )

    assert ok is True
    signer.app.download_media.assert_awaited_once_with("photo-id", in_memory=True)
    ai_tools.choose_option_by_image.assert_awaited_once_with(
        b"image-bytes",
        "请选择图中的物品",
        [(0, "手机"), (1, "电视盒子")],
        sys_prompt="只看图中间的物品",
    )
    signer.request_callback_answer.assert_awaited_once_with(
        signer.app,
        123,
        99,
        "answer:tv",
    )


@pytest.mark.asyncio
async def test_choose_option_by_image_rejects_invalid_option_index(signer_factory):
    signer = signer_factory()
    ai_tools = SimpleNamespace(choose_option_by_image=AsyncMock(return_value=9))
    signer.get_ai_tools = lambda: ai_tools
    signer.app.download_media = AsyncMock(return_value=BytesIO(b"image-bytes"))
    signer.request_callback_answer = AsyncMock(return_value=None)
    message = Message(
        id=99,
        text=None,
        caption="请点击图中的物品",
        chat=Chat(id=123),
        photo=make_photo(file_id="photo-id"),
        reply_markup=InlineKeyboardMarkup(
            [[InlineKeyboardButton("手机", callback_data="answer:phone")]]
        ),
    )

    ok = await signer._choose_option_by_image(ChooseOptionByImageAction(), message)

    assert ok is False
    signer.request_callback_answer.assert_not_awaited()


@pytest.mark.asyncio
async def test_on_message_routes_by_chat_id_and_message_thread_id(signer_factory):
    signer = signer_factory()
    signer.context = signer.ensure_ctx()
    route_key = signer.get_route_key(-1003763902761, 11)
    signer.context.sign_chats[route_key].append(
        SignChatV3(
            chat_id=-1003763902761,
            message_thread_id=11,
            actions=[SendTextAction(text="checkin")],
        )
    )
    message = Message(
        chat=Chat(id=-1003763902761),
        message_thread_id=11,
        id=99,
    )

    await signer._on_message(signer.app, message)

    assert signer.context.chat_messages[route_key][99] is message


@pytest.mark.asyncio
async def test_on_message_falls_back_to_non_thread_route(signer_factory):
    signer = signer_factory()
    signer.context = signer.ensure_ctx()
    fallback_key = signer.get_route_key(-1003763902761, None)
    signer.context.sign_chats[fallback_key].append(
        SignChatV3(
            chat_id=-1003763902761,
            actions=[SendTextAction(text="checkin")],
        )
    )
    message = Message(
        chat=Chat(id=-1003763902761),
        message_thread_id=22,
        id=100,
    )

    await signer._on_message(signer.app, message)

    assert signer.context.chat_messages[fallback_key][100] is message


@pytest.mark.asyncio
async def test_on_message_routes_username_chat_by_resolved_chat_id(signer_factory):
    signer = signer_factory()
    signer.context = signer.ensure_ctx()
    resolved_key = signer.get_route_key(-1003763902761, None)
    signer.context.sign_chats[resolved_key].append(
        SignChatV3(
            chat_id="@neo",
            actions=[SendTextAction(text="checkin")],
        )
    )
    message = Message(
        chat=Chat(id=-1003763902761),
        message_thread_id=None,
        id=101,
    )

    await signer._on_message(signer.app, message)

    assert signer.context.chat_messages[resolved_key][101] is message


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
    import tg_signer.core as core

    signer = signer_factory(session_string=telegram_server.session_string)
    signer.user = User(id=1)
    signer.context = signer.ensure_ctx()
    signer._validate_sign_at = lambda *_: "0 0 * * *"
    signer.load_sign_record = lambda: {}
    signer.persist_sign_record = lambda *_args, **_kwargs: None

    config = SignConfigV3(
        chats=[
            SignChatV3(chat_id="@bad", actions=[SendTextAction(text="bad")]),
            SignChatV3(chat_id=123456, actions=[SendTextAction(text="good")]),
        ],
        sign_at="0 0 * * *",
        sign_interval=0,
    )
    signer.load_config = lambda _cls: config

    signed_chats = []

    async def fake_sign_a_chat(chat):
        signed_chats.append(chat.chat_id)

    signer.sign_a_chat = fake_sign_a_chat

    telegram_server.responses[raw.functions.contacts.ResolveUsername] = (
        core.errors.UsernameNotOccupied("bad")
    )

    asyncio.run(signer.normal_run(only_once=True))

    assert signed_chats == [123456]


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
    signer_factory, telegram_server, monkeypatch, transport_error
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
    sleep = asyncio.sleep

    async def send_message(chat_id, *_args, **_kwargs):
        connection = len(telegram_server.started)
        attempts.append((connection, chat_id))
        if connection == 1:
            raise transport_error("Telegram transport interrupted")

    async def skip_retry_delay(delay):
        if delay == 30:
            records_at_backoff.append(signer.load_sign_record())
        else:
            await sleep(delay)

    monkeypatch.setattr(signer.app, "send_message", send_message)
    monkeypatch.setattr(asyncio, "sleep", skip_retry_delay)

    signer.app_run(asyncio.wait_for(signer.normal_run(only_once=True), timeout=5))

    assert records_at_backoff == [{}]
    assert attempts == [(1, 1), (2, 1), (2, 2)]
    assert signer.load_sign_record()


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
