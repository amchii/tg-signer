import re
from datetime import time
from enum import Enum
from typing import (
    Annotated,
    Any,
    ClassVar,
    Dict,
    List,
    Literal,
    Optional,
    Tuple,
    Type,
    Union,
)

from croniter import croniter
from pydantic import (
    AnyHttpUrl,
    BaseModel,
    ConfigDict,
    Field,
    ValidationError,
    field_validator,
)
from pyrogram.types import Chat, Message
from typing_extensions import Self, TypeAlias

ChatId: TypeAlias = Union[int, str]


class SafeFormatDict(dict):
    def __missing__(self, key):
        return "{" + key + "}"


def normalize_chat_username(value: str) -> str:
    return value.strip().lstrip("@").lower()


def parse_chat_id_or_username(value: Union[int, str]) -> ChatId:
    if isinstance(value, int):
        return value
    value = str(value).strip()
    if not value:
        raise ValueError("chat_id cannot be empty")
    if value.startswith("@"):
        if len(value) == 1:
            raise ValueError("username cannot be empty")
        return value
    return int(value)


def get_display_width(text: str) -> int:
    """计算文本在终端中的显示宽度（考虑中文字符占2个字符位）"""
    width = 0
    for char in text:
        if ord(char) > 127:  # 非ASCII字符（包括中文）
            width += 2
        else:
            width += 1
    return width


def pad_text_to_width(text: str, target_width: int, align: str = "left") -> str:
    """将文本填充到指定宽度"""
    current_width = get_display_width(text)
    padding_needed = target_width - current_width

    if padding_needed <= 0:
        return text

    if align == "left":
        return text + " " * padding_needed
    elif align == "right":
        return " " * padding_needed + text
    else:  # 居中
        left_padding = padding_needed // 2
        right_padding = padding_needed - left_padding
        return " " * left_padding + text + " " * right_padding


class BaseJSONConfig(BaseModel):
    version: ClassVar[Union[str, int]] = 0
    olds: ClassVar[Optional[List[Type["BaseJSONConfig"]]]] = None
    is_current: ClassVar[bool] = False

    @classmethod
    def valid(cls, d):
        try:
            instance = cls.model_validate(d)
        except (ValidationError, TypeError):
            return None
        return instance

    def to_jsonable(self):
        return self.model_dump(mode="json")

    @classmethod
    def to_current(cls, obj: Self):
        return obj

    @classmethod
    def load(cls, d: dict) -> Optional[Tuple[Self, bool]]:
        if instance := cls.valid(d):
            return instance, False
        for old in cls.olds or []:
            if old_inst := old.valid(d):
                return old.to_current(old_inst), True
        return None


class SignConfigV1(BaseJSONConfig):
    version = 1

    chat_id: int
    sign_text: str
    sign_at: time
    random_seconds: int

    @classmethod
    def to_current(cls, obj: "SignConfigV1"):
        return SignConfigV2(
            chats=[
                SignChatV2(
                    chat_id=obj.chat_id,
                    sign_text=obj.sign_text,
                    delete_after=None,
                )
            ],
            sign_at=str(obj.sign_at),
            random_seconds=obj.random_seconds,
        )


class SignChatV2(BaseJSONConfig):
    version: ClassVar = 2
    chat_id: int
    delete_after: Optional[int] = None
    sign_text: Union[str, Literal["🎲", "🎯", "🏀", "⚽", "🎳", "🎰"]]
    as_dice: bool = False  # 作为Dice类型的emoji进行发送
    text_of_btn_to_click: Optional[str] = None  # 需要点击的按钮的文本
    choose_option_by_image: bool = False  # 需要根据图片选择选项
    has_calculation_problem: bool = False  # 是否有计算题

    @property
    def need_response(self):
        return (
            bool(self.text_of_btn_to_click)
            or self.choose_option_by_image
            or self.has_calculation_problem
        )


class SignConfigV2(BaseJSONConfig):
    version: ClassVar = 2
    olds: ClassVar = [SignConfigV1]
    is_current: ClassVar = False

    chats: List[SignChatV2]
    sign_at: str  # 签到时间，time或crontab表达式
    random_seconds: int = 0
    sign_interval: int = 1  # 连续签到的间隔时间，单位秒

    @classmethod
    def to_current(cls, obj: Union["SignConfigV2", "SignConfigV1"]):
        if isinstance(obj, SignConfigV1):
            obj = SignConfigV1.to_current(obj)
        v3_chats = []
        for chat in obj.chats:
            actions = []
            if chat.sign_text:
                if chat.as_dice:
                    actions.append(SendDiceAction(dice=chat.sign_text))
                else:
                    actions.append(SendTextAction(text=chat.sign_text))
            if chat.text_of_btn_to_click:
                actions.append(
                    ClickKeyboardByTextAction(text=chat.text_of_btn_to_click)
                )
            if chat.choose_option_by_image:
                actions.append(ChooseOptionByImageAction())
            if chat.has_calculation_problem:
                actions.append(ReplyByCalculationProblemAction())
            v3_chats.append(
                SignChatV3(
                    chat_id=chat.chat_id,
                    delete_after=chat.delete_after,
                    actions=actions,
                )
            )
        return SignConfigV3(
            sign_at=obj.sign_at,
            random_seconds=obj.random_seconds,
            sign_interval=obj.sign_interval,
            chats=v3_chats,
        )


class SupportAction(int, Enum):
    SEND_TEXT = 1  # 发送普通文本
    SEND_DICE = 2  # 发送Dice类型的emoji
    CLICK_KEYBOARD_BY_TEXT = 3  # 根据文本点击键盘
    CHOOSE_OPTION_BY_IMAGE = 4  # 根据图片选择选项
    REPLY_BY_CALCULATION_PROBLEM = 5  # 回复计算题

    @property
    def desc(self):
        return {
            SupportAction.SEND_TEXT: "发送普通文本",
            SupportAction.SEND_DICE: "发送Dice类型的emoji",
            SupportAction.CLICK_KEYBOARD_BY_TEXT: "根据文本点击键盘",
            SupportAction.CHOOSE_OPTION_BY_IMAGE: "根据图片选择选项",
            SupportAction.REPLY_BY_CALCULATION_PROBLEM: "回复计算题",
        }[self]


class SignAction(BaseModel):
    action: SupportAction


class SendTextAction(SignAction):
    action: Literal[SupportAction.SEND_TEXT] = SupportAction.SEND_TEXT
    text: str


class SendDiceAction(SignAction):
    action: Literal[SupportAction.SEND_DICE] = SupportAction.SEND_DICE
    dice: Union[Literal["🎲", "🎯", "🏀", "⚽", "🎳", "🎰"], str]


class ClickKeyboardByTextAction(SignAction):
    action: Literal[SupportAction.CLICK_KEYBOARD_BY_TEXT] = (
        SupportAction.CLICK_KEYBOARD_BY_TEXT
    )
    text: str


class ChooseOptionByImageAction(SignAction):
    action: Literal[SupportAction.CHOOSE_OPTION_BY_IMAGE] = (
        SupportAction.CHOOSE_OPTION_BY_IMAGE
    )
    prompt: str | None = Field(default=None, repr=False)


class ReplyByCalculationProblemAction(SignAction):
    action: Literal[SupportAction.REPLY_BY_CALCULATION_PROBLEM] = (
        SupportAction.REPLY_BY_CALCULATION_PROBLEM
    )
    prompt: str | None = Field(default=None, repr=False)


ActionT: TypeAlias = Union[
    SendTextAction,
    SendDiceAction,
    ClickKeyboardByTextAction,
    ChooseOptionByImageAction,
    ReplyByCalculationProblemAction,
]


class SignChatV3(BaseJSONConfig):
    version: ClassVar = 3
    chat_id: ChatId
    message_thread_id: Optional[int] = None
    name: Optional[str] = None
    delete_after: Optional[int] = None
    actions: List[ActionT]
    action_interval: float = 1  # actions的间隔时间，单位秒

    @field_validator("chat_id", mode="before")
    @classmethod
    def _parse_chat_id(cls, value):
        return parse_chat_id_or_username(value)

    def __repr__(self) -> str:
        return (
            f"SignChatV3(chat_id={self.chat_id}, "
            f"message_thread_id={self.message_thread_id}, "
            f"delete_after={self.delete_after}, "
            f"actions=[{len(self.actions)} actions]),"
            f"action_interval={self.action_interval}"
        )

    def __str__(self) -> str:
        # 设置总宽度（不包括边框字符）
        content_width = 48

        # 构建边框
        top_border = "╔" + "═" * content_width + "╗"
        bottom_border = "╚" + "═" * content_width + "╝"
        separator = "╟" + "─" * content_width + "╢"

        # 构建标题部分
        chat_id_text = f"Chat ID: {self.chat_id}"
        title = f"║ {pad_text_to_width(chat_id_text, content_width - 2)} ║"

        # 构建name部分
        name_text = f"Name: {self.name or '-'}"
        name_info = f"║ {pad_text_to_width(name_text, content_width - 2)} ║"

        # 构建message_thread_id部分
        thread_id_text = f"Message Thread ID: {self.message_thread_id or '-'}"
        thread_id_info = f"║ {pad_text_to_width(thread_id_text, content_width - 2)} ║"

        # 构建删除时间部分
        delete_text = f"Delete After: {self.delete_after or '-'}"
        delete_info = f"║ {pad_text_to_width(delete_text, content_width - 2)} ║"

        # 构建actions部分
        actions_header_text = "Actions Flow:"
        actions_header = (
            f"║ {pad_text_to_width(actions_header_text, content_width - 2)} ║"
        )
        actions_lines = []

        for i, action in enumerate(self.actions, 1):
            action_type = action.action.desc
            details = ""

            if isinstance(action, SendTextAction):
                text_preview = (
                    action.text[:15] + "..." if len(action.text) > 15 else action.text
                )
                details = f"Text: {text_preview}"
            elif isinstance(action, SendDiceAction):
                details = f"Dice: {action.dice}"
            elif isinstance(action, ClickKeyboardByTextAction):
                text_preview = (
                    action.text[:15] + "..." if len(action.text) > 15 else action.text
                )
                details = f"Click: {text_preview}"

            if details:
                action_text = f"{i}. [{action_type}] {details}"
            else:
                action_text = f"{i}. [{action_type}]"

            action_line = f"║ {pad_text_to_width(action_text, content_width - 2)} ║"
            actions_lines.append(action_line)

        # 组合所有部分
        result = [
            top_border,
            title,
            name_info,
            thread_id_info,
            delete_info,
            separator,
            actions_header,
            *actions_lines,
            bottom_border,
        ]

        return "\n".join(result)

    @property
    def requires_ai(self) -> bool:
        ai_actions = {
            SupportAction.CHOOSE_OPTION_BY_IMAGE,
            SupportAction.REPLY_BY_CALCULATION_PROBLEM,
        }
        return any(action.action in ai_actions for action in self.actions)


def parse_sign_schedule(value: str) -> str:
    """CLI 和控制台共用签到时间解析，配置仍保留原始表示。"""
    value = value.replace("：", ":").strip()
    try:
        at = time.fromisoformat(value)
    except ValueError:
        croniter(value)
        return value
    return f"{at.minute} {at.hour} * * *"


class SignConfigV3(BaseJSONConfig):
    version: ClassVar = 3
    olds: ClassVar = [SignConfigV2]
    is_current: ClassVar = True

    _version: Literal[3] = 3
    chats: List[SignChatV3]
    sign_at: str  # 签到时间，time或crontab表达式
    random_seconds: int = 0
    sign_interval: int = 1  # 连续签到的间隔时间，单位秒

    @property
    def requires_ai(self) -> bool:
        return any(chat.requires_ai for chat in self.chats)


MatchRuleT: TypeAlias = Literal["exact", "contains", "regex", "all"]


class UDPForward(BaseModel):
    type: Literal["udp"] = "udp"
    host: str
    port: int


class HttpCallback(BaseModel):
    type: Literal["http"] = "http"
    url: AnyHttpUrl
    headers: Optional[Dict[str, str]] = None
    method: Literal["post"] = "post"


def _user_set(ids: list[ChatId] | None) -> set[ChatId]:
    return {
        "me"
        if u in ("me", "self")
        else normalize_chat_username(u)
        if isinstance(u, str)
        else u
        for u in ids or []
    }


def match_sender(
    message: Message, from_user_ids: list[ChatId] | None, ignore_sender_chat: bool
) -> bool:
    # 以频道或群组身份发言时，无法核实背后的个人用户。
    if message.sender_chat:
        return not ignore_sender_chat and not from_user_ids
    if not from_user_ids:
        return True
    user = message.from_user
    if not user:
        return False
    allowed = _user_set(from_user_ids)
    return bool(
        user.id in allowed
        or (user.username and normalize_chat_username(user.username) in allowed)
        or ("me" in allowed and user.is_self)
    )


def _matches_chat(chat_id: ChatId, chat: Chat) -> bool:
    if isinstance(chat_id, int):
        return chat_id == chat.id
    if not chat.username:
        return False
    return normalize_chat_username(chat_id) == normalize_chat_username(chat.username)


class MatchConfig(BaseJSONConfig):
    chat_id: ChatId  # 聊天id或username
    rule: MatchRuleT = "exact"  # 匹配规则
    rule_value: Optional[str] = None  # 规则值
    from_user_ids: Optional[List[ChatId]] = (
        None  # 发送者id或username，为空时，匹配所有人
    )
    always_ignore_me: bool = False  # 总是忽略自己发送的消息
    ignore_sender_chat: bool = False  # 忽略以频道或群组身份发送的消息
    reply_to_message: bool = False  # 在原对话中引用匹配到的消息
    default_send_text: Optional[str] = None  # 默认发送内容
    ai_reply: bool = False  # 是否使用AI回复
    ai_prompt: Optional[str] = None
    send_text_search_regex: Optional[str] = None  # 用正则表达式从消息中提取发送内容
    send_text_template: Optional[str] = None  # 提取发送内容后的文本模板
    delete_after: Optional[int] = None
    ignore_case: bool = True  # 忽略大小写
    forward_to_chat_id: Optional[ChatId] = None  # 转发消息到该聊天，默认为消息来源
    external_forwards: Optional[List[Union[UDPForward, HttpCallback]]] = (
        None  # 转发到外部
    )
    push_via_server_chan: bool = False  # 将消息通过server酱推送
    server_chan_send_key: Optional[str] = None  # server酱的sendkey

    @field_validator("chat_id", mode="before")
    @classmethod
    def _parse_chat_id(cls, value):
        return parse_chat_id_or_username(value)

    @field_validator("forward_to_chat_id", mode="before")
    @classmethod
    def _parse_optional_chat_id(cls, value):
        if value is None:
            return None
        return parse_chat_id_or_username(value)

    def __str__(self):
        return (
            f"{self.__class__.__name__}(chat_id={self.chat_id}, rule={self.rule}, rule_value={self.rule_value}),"
            f" default_send_text={self.default_send_text}, send_text_search_regex={self.send_text_search_regex},"
            f" send_text_template={self.send_text_template}"
        )

    @property
    def from_user_set(self):
        return _user_set(self.from_user_ids)

    def match_user(self, message: "Message"):
        if self.always_ignore_me and message.from_user and message.from_user.is_self:
            return False
        return match_sender(message, self.from_user_ids, self.ignore_sender_chat)

    def match_text(self, text: str) -> bool:
        """
        根据`rule`校验`text`是否匹配
        """
        rule_value = self.rule_value
        if self.rule == "all":
            return True
        if self.rule == "exact":
            if self.ignore_case:
                return rule_value.lower() == text.lower()
            return rule_value == text
        elif self.rule == "contains":
            if self.ignore_case:
                return rule_value.lower() in text.lower()
            return rule_value in text
        elif self.rule == "regex":
            flags = re.IGNORECASE if self.ignore_case else 0
            return bool(re.search(rule_value, text, flags=flags))
        return False

    def match_chat(self, chat: "Chat"):
        return _matches_chat(self.chat_id, chat)

    def should_reply_to_message(self, chat: Chat) -> bool:
        return self.reply_to_message and (
            self.forward_to_chat_id is None
            or _matches_chat(self.forward_to_chat_id, chat)
        )

    def match(self, message: "Message"):
        return self.match_chat(message.chat) and bool(
            self.match_user(message) and self.match_text(message.text)
        )

    def _render_send_text_template(self, text: str, match: Optional[re.Match]) -> str:
        mapping: dict[str, Any] = SafeFormatDict(
            {
                "message_text": text,
                "text": text,
            }
        )
        if match:
            mapping["match"] = match.group(0)
            mapping["group0"] = match.group(0)
            for index, value in enumerate(match.groups(), start=1):
                mapping[f"group{index}"] = value or ""
            mapping.update(
                {key: value or "" for key, value in match.groupdict().items()}
            )
            mapping["extracted"] = mapping.get("group1", "")
        return self.send_text_template.format_map(mapping)

    def get_send_text(self, text: str) -> str:
        send_text = self.default_send_text
        if self.send_text_search_regex:
            m = re.search(self.send_text_search_regex, text)
            if not m:
                return send_text
            if self.send_text_template:
                return self._render_send_text_template(text, m)
            try:
                send_text = m.group(1)
            except IndexError as e:
                raise ValueError(
                    f"{self}: 消息文本: 「{text}」匹配成功但未能捕获关键词, 请检查正则表达式"
                ) from e
        elif self.send_text_template:
            send_text = self._render_send_text_template(text, None)
        return send_text

    @property
    def requires_ai(self) -> bool:
        return bool(self.ai_reply and self.ai_prompt)


class MonitorConfig(BaseJSONConfig):
    """监控配置"""

    version: ClassVar = 1
    is_current: ClassVar = True
    match_cfgs: List[MatchConfig]

    @property
    def chat_ids(self):
        return [cfg.chat_id for cfg in self.match_cfgs]

    @property
    def requires_ai(self) -> bool:
        return any(cfg.requires_ai for cfg in self.match_cfgs)


TextRuleT: TypeAlias = MatchRuleT


class MessageTriggerParams(BaseModel):
    model_config = ConfigDict(extra="forbid")

    chat_id: Optional[Union[int, str]] = None
    chat_ids: Optional[List[Union[int, str]]] = None
    from_user_ids: Optional[List[Union[int, str]]] = None
    ignore_sender_chat: bool = False
    reply_to_me: bool = False
    reply_to_message_id: Optional[int] = None
    ignore_case: bool = True


class TimerTriggerParams(BaseModel):
    model_config = ConfigDict(extra="forbid")

    chat_id: Optional[Union[int, str]] = None
    cron: Optional[str] = None
    interval_seconds: Optional[int] = None
    random_seconds: int = 0


class StartupTriggerParams(BaseModel):
    model_config = ConfigDict(extra="forbid")

    chat_id: Optional[Union[int, str]] = None


class BaseTriggerConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: Optional[str] = None


class MessageTriggerConfig(BaseTriggerConfig):
    type: Literal["message"]
    params: MessageTriggerParams = Field(default_factory=MessageTriggerParams)


class TimerTriggerConfig(BaseTriggerConfig):
    type: Literal["timer"]
    params: TimerTriggerParams = Field(default_factory=TimerTriggerParams)


class StartupTriggerConfig(BaseTriggerConfig):
    type: Literal["startup"]
    params: StartupTriggerParams = Field(default_factory=StartupTriggerParams)


TriggerConfig: TypeAlias = Annotated[
    Union[MessageTriggerConfig, TimerTriggerConfig, StartupTriggerConfig],
    Field(discriminator="type"),
]


class FilterConfig(BaseModel):
    chat_id: Optional[Union[int, str]] = None
    chat_ids: Optional[List[Union[int, str]]] = None
    from_user_ids: Optional[List[Union[int, str]]] = None
    ignore_sender_chat: bool = False
    text_rule: TextRuleT = "all"
    text_value: Optional[str] = None
    ignore_case: bool = True


class HandlerConfig(BaseModel):
    handler: str
    trigger_type: Literal["message", "timer", "startup"] | None = None
    params: Dict[str, Any] = Field(default_factory=dict)


class RuleConfig(BaseModel):
    id: str
    enabled: bool = True
    triggers: List[TriggerConfig]
    filters: Optional[FilterConfig] = None
    handlers: List[HandlerConfig]
    vars: Dict[str, Any] = Field(default_factory=dict)

    def handlers_for(self, event_type: str) -> list[HandlerConfig]:
        # 编辑消息和新消息由同一种 message 触发器处理。
        trigger_type = "message" if event_type == "edited_message" else event_type
        return [h for h in self.handlers if h.trigger_type in (None, trigger_type)]


class AutomationConfig(BaseJSONConfig):
    version: ClassVar = 1
    is_current: ClassVar = True

    rules: List[RuleConfig] = Field(default_factory=list)

    @property
    def requires_ai(self) -> bool:
        for rule in self.rules:
            for handler in rule.handlers:
                if handler.handler == "ai_reply":
                    return True
        return False
