from datetime import time

import pytest
from pydantic import ValidationError

from tg_signer.config import (
    ChooseOptionByImageAction,
    ClickKeyboardByTextAction,
    ReplyByCalculationProblemAction,
    SendDiceAction,
    SendTextAction,
    SignChatV2,
    SignChatV3,
    SignConfigV1,
    SignConfigV2,
    SignConfigV3,
)


@pytest.mark.parametrize(
    "old_chat, actions",
    [
        (
            SignChatV2(chat_id=123, sign_text="Hello", delete_after=10),
            [SendTextAction(text="Hello")],
        ),
        (
            SignChatV2(chat_id=123, sign_text="🎲", as_dice=True),
            [SendDiceAction(dice="🎲")],
        ),
        (SignChatV2(chat_id=123, sign_text=""), []),
        (
            SignChatV2(
                chat_id=123,
                sign_text="签到",
                text_of_btn_to_click="点击",
                choose_option_by_image=True,
                has_calculation_problem=True,
            ),
            [
                SendTextAction(text="签到"),
                ClickKeyboardByTextAction(text="点击"),
                ChooseOptionByImageAction(),
                ReplyByCalculationProblemAction(),
            ],
        ),
    ],
    ids=["text", "dice", "empty", "ordered-actions"],
)
def test_load_v2_chat(old_chat, actions):
    old = SignConfigV2(
        chats=[old_chat], sign_at="08:00", random_seconds=300, sign_interval=5
    )
    current, migrated = SignConfigV3.load(old.to_jsonable())

    assert migrated
    assert current == SignConfigV3(
        chats=[
            SignChatV3(
                chat_id=123,
                message_thread_id=None,
                delete_after=old_chat.delete_after,
                actions=actions,
            )
        ],
        sign_at="08:00",
        random_seconds=300,
        sign_interval=5,
    )
    assert SignConfigV3.load(current.to_jsonable()) == (current, False)


def test_convert_multiple_chats():
    old = SignConfigV2(
        chats=[
            SignChatV2(chat_id=1, sign_text="Chat1"),
            SignChatV2(chat_id=2, sign_text="Chat2"),
        ],
        sign_at="08:00",
    )
    assert SignConfigV2.to_current(old).chats == [
        SignChatV3(chat_id=1, actions=[SendTextAction(text="Chat1")]),
        SignChatV3(chat_id=2, actions=[SendTextAction(text="Chat2")]),
    ]


def test_convert_from_v1():
    old = SignConfigV1(
        chat_id=123, sign_text="Old config", sign_at=time(8, 0), random_seconds=300
    )
    assert SignConfigV2.to_current(old) == SignConfigV3(
        chats=[
            SignChatV3(
                chat_id=123,
                message_thread_id=None,
                actions=[SendTextAction(text="Old config")],
            )
        ],
        sign_at="08:00:00",
        random_seconds=300,
    )


@pytest.mark.parametrize(
    "chat_id, expected, topic",
    [
        (-1001234567890, -1001234567890, 1),
        ("@neo", "@neo", None),
        ("-1001234567890", -1001234567890, None),
    ],
)
def test_v3_chat_target(chat_id, expected, topic):
    chat = SignChatV3(
        chat_id=chat_id,
        message_thread_id=topic,
        actions=[SendTextAction(text="checkin")],
    )
    assert isinstance(chat.chat_id, type(expected))
    assert chat.chat_id == expected
    assert chat.message_thread_id == topic


def test_sign_chat_v3_rejects_username_without_at_prefix():
    with pytest.raises(ValidationError):
        SignChatV3(chat_id="neo", actions=[SendTextAction(text="checkin")])
