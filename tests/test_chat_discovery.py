"""登录时发现对话、选择 Folder 和读取论坛话题。"""

import asyncio
from io import BytesIO
from unittest.mock import AsyncMock, Mock

import pytest
from pyrogram import errors, raw
from pyrogram.types import Chat, Folder, ForumTopic, Message, User

from tests.telegram import make_dialog, make_raw_topic
from tg_signer.core import (
    ChatFolderError,
    ChatType,
    chat_has_forum_topics,
    readable_chat,
)


@pytest.mark.parametrize(
    "chat_type, expected", [(ChatType.FORUM, "论坛群组"), (ChatType.DIRECT, "频道私信")]
)
def test_readable_chat_supports_new_chat_types(chat_type, expected):
    chat = Chat(id=-2001, title="test-chat", type=chat_type)
    assert f"type: {expected}" in readable_chat(chat)


@pytest.mark.parametrize(
    "chat_type, is_forum, expected",
    [
        ("private", False, False),
        (None, False, False),
        (ChatType.SUPERGROUP, True, True),
        (ChatType.FORUM, False, True),
        (ChatType.DIRECT, False, False),
    ],
)
def test_chat_has_forum_topics(chat_type, is_forum, expected):
    chat = Chat(id=1, type=chat_type, is_forum=is_forum)
    assert chat_has_forum_topics(chat) is expected


@pytest.fixture
def signer(signer_factory, no_api_delay):
    worker = signer_factory()
    worker.app.start = AsyncMock()
    worker.app.stop = AsyncMock()
    worker.app.get_me = AsyncMock(return_value=User(id=123456))
    worker.app.get_folders = AsyncMock(return_value=[])
    return worker


def set_dialogs(signer, *chats):
    async def dialogs(limit):
        for chat in chats[:limit]:
            yield make_dialog(chat)

    signer.app.get_dialogs = Mock(side_effect=dialogs)


@pytest.mark.asyncio
async def test_login_bootstrap_is_shared_between_concurrent_workers(
    signer, signer_factory
):
    async def get_me():
        await asyncio.sleep(0)
        return User(id=123456)

    signer.app.get_me = AsyncMock(side_effect=get_me)
    set_dialogs(
        signer, Chat(id=10001, title="test-chat", type="private", first_name="test")
    )
    other = signer_factory(task_name="other")
    await asyncio.gather(signer.login(print_chat=False), other.login(print_chat=False))

    signer.app.get_me.assert_awaited_once()
    signer.app.get_dialogs.assert_called_once_with(limit=20)
    assert signer.user.id == other.user.id == 123456


@pytest.mark.asyncio
@pytest.mark.parametrize("folder_selector", ["Sign", "7"])
async def test_login_loads_explicit_folder_chats(signer, folder_selector, capsys):
    a = Chat(id=1001, title="A", type="private", username="chat_a", first_name="A")
    b = Chat(id=1002, title="B", type="private", username="chat_b", first_name="B")
    folder = Folder(
        id=7,
        name="Sign",
        pinned_chats=[a, None],
        included_chats=[None, a, b],
        exclude_archived=True,
    )
    signer.app.get_folders.return_value = [folder]
    set_dialogs(signer)

    await signer.login(folder=folder_selector)

    signer.app.get_dialogs.assert_not_called()
    signer.app.get_folders.assert_awaited_once()
    assert not (signer.get_user_dir(signer.user) / "latest_chats.json").exists()
    output = capsys.readouterr().out
    assert "Folder: id: 7, name: Sign" in output
    assert [
        line.split(",")[0] for line in output.splitlines() if line.startswith("id: ")
    ] == ["id: 1001", "id: 1002"]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "folder, selector, reason",
    [
        (
            Folder(id=7, name="Personal", include_contacts=True),
            "Personal",
            "仅支持手动添加对话",
        ),
        (Folder(id=7, name="Sign"), "Missing", "7:Sign"),
    ],
    ids=["dynamic-rules", "missing-folder"],
)
async def test_login_rejects_unusable_folder(signer, folder, selector, reason):
    signer.app.get_folders.return_value = [folder]
    with pytest.raises(ChatFolderError, match=reason):
        await signer.login(folder=selector)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "chat_type, expected",
    [(ChatType.SUPERGROUP, "plain-supergroup"), (ChatType.DIRECT, "type: 频道私信")],
)
async def test_login_skips_topics_for_non_forum_chat(
    signer, capsys, chat_type, expected
):
    set_dialogs(
        signer, Chat(id=-1001, title="plain-supergroup", type=chat_type, is_forum=False)
    )
    signer.get_forum_topics = AsyncMock(return_value=[])

    await signer.login()

    signer.get_forum_topics.assert_not_awaited()
    assert expected in capsys.readouterr().out


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "chat_type, is_forum", [(ChatType.SUPERGROUP, True), (ChatType.FORUM, False)]
)
async def test_login_prints_topics_for_forum_chat(signer, capsys, chat_type, is_forum):
    chat = Chat(id=-1002, title="forum", type=chat_type, is_forum=is_forum)
    set_dialogs(signer, chat)
    topic = ForumTopic(id=1, name="General", is_closed=False, is_pinned=False)
    signer.get_forum_topics = AsyncMock(return_value=[topic])

    await signer.login()

    signer.get_forum_topics.assert_awaited_once_with(chat.id, limit=20)
    assert "message_thread_id: 1, title: General" in capsys.readouterr().out


@pytest.mark.asyncio
async def test_login_loads_forum_topics_after_dialog_fetch(signer, capsys):
    set_dialogs(signer, Chat(id=-1005, title="forum-chat", type=ChatType.FORUM))

    async def topics(chat_id, limit=20):
        yield ForumTopic(id=1, name="General", is_closed=False, is_pinned=False)

    signer.app.get_forum_topics = topics
    # 话题查询和对话查询共享账户锁，嵌套调用会死锁。
    await asyncio.wait_for(signer.login(), timeout=5)
    assert "message_thread_id: 1" in capsys.readouterr().out


@pytest.mark.asyncio
@pytest.mark.parametrize("entrypoint", ["login", "list_topics"])
async def test_topic_output_uses_kurigram_parser(signer, capsys, entrypoint):
    chat = Chat(id=-1005, title="forum-chat", type=ChatType.FORUM)
    set_dialogs(signer, chat)
    topic = make_raw_topic(7, "Check-in")
    topic.closed = topic.pinned = True
    response = raw.types.messages.ForumTopics(
        count=2,
        topics=[topic, raw.types.ForumTopicDeleted(id=8)],
        messages=[],
        chats=[],
        users=[],
        pts=0,
    )
    signer.app.resolve_peer = AsyncMock(return_value=topic.peer)
    signer.app.invoke = AsyncMock(return_value=response)

    if entrypoint == "login":
        await signer.login()
    else:
        topics = await signer.list_topics(chat.id)
        assert isinstance(topics[0], ForumTopic)
        assert topics[0].name == "Check-in"
        assert topics[1].is_deleted

    output = capsys.readouterr().out
    assert "message_thread_id: 7, title: Check-in, closed: True, pinned: True" in output
    assert "message_thread_id: 8, title: -, closed: False, pinned: False" in output


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "error", [asyncio.TimeoutError(), errors.RPCError("boom")], ids=["timeout", "rpc"]
)
async def test_login_ignores_topic_lookup_failures(signer, capsys, error):
    chat = Chat(
        id=-1003, title="forum-supergroup", type=ChatType.SUPERGROUP, is_forum=True
    )
    set_dialogs(signer, chat)
    signer.get_forum_topics = AsyncMock(side_effect=error)

    await signer.login()

    signer.get_forum_topics.assert_awaited_once_with(chat.id, limit=20)
    assert signer.user.id == 123456
    assert "message_thread_id:" not in capsys.readouterr().out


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
