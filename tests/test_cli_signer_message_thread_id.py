from unittest.mock import AsyncMock

import pytest

from tg_signer.core import UserSigner


@pytest.mark.parametrize(
    "command, method, text",
    [
        ("send-text", "send_text", "checkin"),
        ("send-dice", "send_dice_cli", "🎲"),
    ],
)
@pytest.mark.parametrize("chat_id, topic", [(123456, 1), ("@neo", None)])
def test_send_to_chat_or_topic(
    invoke_cli, monkeypatch, command, method, text, chat_id, topic
):
    send = AsyncMock()
    monkeypatch.setattr(UserSigner, method, send)
    options = ["--message-thread-id", str(topic)] if topic else []

    result = invoke_cli(command, *options, str(chat_id), text)

    assert result.exit_code == 0, result.output
    send.assert_awaited_once_with(chat_id, text, None, message_thread_id=topic)


@pytest.mark.parametrize("chat_id, topic", [(123456, 1), ("@neo", None)])
def test_schedule_messages(invoke_cli, monkeypatch, chat_id, topic):
    schedule = AsyncMock()
    monkeypatch.setattr(UserSigner, "schedule_messages", schedule)
    options = ["--message-thread-id", str(topic)] if topic else []

    result = invoke_cli(
        "schedule-messages", "--crontab", "0 6 * * *", *options, str(chat_id), "checkin"
    )

    assert result.exit_code == 0, result.output
    schedule.assert_awaited_once_with(
        chat_id, "checkin", "0 6 * * *", 1, 0, message_thread_id=topic
    )


def test_list_schedule_messages_accepts_username_chat_id(invoke_cli, monkeypatch):
    lookup = AsyncMock()
    monkeypatch.setattr(UserSigner, "get_schedule_messages", lookup)

    result = invoke_cli("list-schedule-messages", "@neo")

    assert result.exit_code == 0, result.output
    lookup.assert_awaited_once_with("@neo")


@pytest.mark.parametrize("chat_id", [-1003763902761, "@neo"])
def test_list_topics(invoke_cli, monkeypatch, chat_id):
    topics = AsyncMock()
    monkeypatch.setattr(UserSigner, "list_topics", topics)

    result = invoke_cli("list-topics", "--chat_id", str(chat_id), "--limit", "50")

    assert result.exit_code == 0, result.output
    topics.assert_awaited_once_with(chat_id, limit=50)
