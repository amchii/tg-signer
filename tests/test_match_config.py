import pytest
from pydantic import ValidationError
from pyrogram.enums import ChatType
from pyrogram.types import Chat, Message, User

from tg_signer.config import MatchConfig


def make_message(
    *,
    chat_id=123,
    chat_username=None,
    text="test",
    from_user=None,
):
    user = None
    if from_user is not None:
        defaults = {"id": 456, "username": None, "is_self": False}
        defaults.update(from_user)
        user = User(**defaults)
    return Message(
        id=1,
        chat=Chat(id=chat_id, type=ChatType.PRIVATE, username=chat_username),
        text=text,
        from_user=user,
    )


@pytest.mark.parametrize(
    "from_user_ids, message_from_user, expected",
    [
        ([456], {"id": 456}, True),
        (["@username"], {"username": "username"}, True),
        (None, {"id": 789}, True),
        ([456], {"id": 789}, False),
        (["@Username"], {"username": "username"}, True),
        (["@username"], {"username": "wrongusername"}, False),
        (["me"], {"is_self": True}, True),
    ],
)
def test_match_user(from_user_ids, message_from_user, expected):
    config = MatchConfig(chat_id=123, from_user_ids=from_user_ids)
    message = make_message(from_user=message_from_user)
    assert config.match_user(message) == expected


@pytest.mark.parametrize(
    "rule, rule_value, text, ignore_case, expected",
    [
        # 精确匹配。
        ("exact", "hello", "hello", False, True),
        ("exact", "hello", "hello", True, True),
        ("exact", "hello", "world", False, False),
        # 包含匹配。
        ("contains", "hello", "hello world", False, True),
        ("contains", "hello", "world hello", False, True),
        ("contains", "hello", "world", False, False),
        # 正则匹配。
        ("regex", r"\bhello\b", "hello world", False, True),
        ("regex", r"\bhello\b", "world hello", False, True),
        ("regex", r"\bhello\b", "world", False, False),
        # 忽略大小写。
        ("exact", "hello", "HELLO", True, True),
        ("contains", "hello", "HELLO WORLD", True, True),
        ("regex", r"\bhello\b", "HELLO WORLD", True, True),
    ],
)
def test_match_text(rule, rule_value, text, ignore_case, expected):
    config = MatchConfig(
        chat_id=123, rule=rule, rule_value=rule_value, ignore_case=ignore_case
    )
    assert config.match_text(text) == expected


@pytest.mark.parametrize(
    "regex, text, expected",
    [
        (None, "any text", "default text"),
        (r"hello (\w+)", "hello world", "world"),
        (r"hello (\w+)", "hello 123", "123"),
        (r"hello (\w+)", "hello", "default text"),
        (r"hello (\w+)", "goodbye world", "default text"),
    ],
)
def test_extract_reply_or_use_default(regex, text, expected):
    config = MatchConfig(
        chat_id=123, default_send_text="default text", send_text_search_regex=regex
    )
    assert config.get_send_text(text) == expected


def test_regex_without_capture_reports_the_message():
    config = MatchConfig(
        chat_id=123, send_text_search_regex=r"hello", default_send_text="default text"
    )
    with pytest.raises(ValueError, match="匹配成功但未能捕获关键词") as error:
        config.get_send_text("hello world")
    assert "hello world" in str(error.value)


@pytest.mark.parametrize(
    "regex, template, text, expected",
    [
        (
            r"参与关键词：「(.*?)」",
            "我要参加：{extracted}",
            "参与关键词：「抽奖」",
            "我要参加：抽奖",
        ),
        (r"code=(?P<code>\w+)", "验证码 {code}", "code=ABC123", "验证码 ABC123"),
        (
            r"hello (\w+)",
            "hello {group1} {missing}",
            "hello world",
            "hello world {missing}",
        ),
        (r"hello (\w+)", "hello {group1}", "goodbye world", "default text"),
        (None, "收到：{message_text}", "hello world", "收到：hello world"),
    ],
    ids=["first-group", "named-group", "unknown-field", "no-match", "message-text"],
)
def test_reply_template(regex, template, text, expected):
    config = MatchConfig(
        chat_id=123,
        default_send_text="default text",
        send_text_search_regex=regex,
        send_text_template=template,
    )
    assert config.get_send_text(text) == expected


def test_match_combines_chat_user_and_text():
    config = MatchConfig(
        chat_id="@target_chat",
        rule="contains",
        rule_value="hello",
        from_user_ids=["@alice"],
        ignore_case=True,
    )
    message = make_message(
        chat_username="target_chat",
        text="HELLO WORLD",
        from_user={"username": "alice"},
    )

    assert config.match(message) is True


def test_match_chat_accepts_at_prefixed_username():
    config = MatchConfig(chat_id="@Target_Chat", rule="all")
    message = make_message(chat_username="target_chat")

    assert config.match_chat(message.chat) is True


@pytest.mark.parametrize(
    "fields",
    [{}, {"chat_id": None}, {"chat_id": "target_chat"}],
    ids=["missing", "null", "bare-username"],
)
def test_rejects_invalid_chat_id(fields):
    with pytest.raises(ValidationError):
        MatchConfig(rule="all", **fields)


def test_match_config_coerces_numeric_string_chat_id_to_int():
    config = MatchConfig(chat_id="-1001234567890", rule="all")

    assert config.chat_id == -1001234567890
    assert isinstance(config.chat_id, int)


def test_match_rejects_self_when_always_ignore_me_enabled():
    config = MatchConfig(
        chat_id=123,
        rule="all",
        from_user_ids=["me"],
        always_ignore_me=True,
    )
    message = make_message(text="anything", from_user={"is_self": True})

    assert config.match(message) is False


def test_match_all_rule_accepts_message_without_sender():
    config = MatchConfig(chat_id=123, rule="all")
    message = make_message(chat_id=123, text=None, from_user=None)

    assert config.match(message) is True


def test_monitor_sender_chat_and_user_allowlist():
    message = make_message()
    allowed = MatchConfig(chat_id=123, rule="all", from_user_ids=[456])
    assert not allowed.match(message)
    message.sender_chat = Chat(id=-100456, type=ChatType.CHANNEL)
    assert not allowed.match(message)
    assert MatchConfig(chat_id=123, rule="all").match(message)
    personal = MatchConfig(chat_id=123, rule="all", ignore_sender_chat=True)
    assert not personal.match(message)
    assert personal.match(make_message(from_user={"id": 456}))
