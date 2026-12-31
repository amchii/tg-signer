# Automation 使用说明

## 1. 它是做什么的
Automation 是一个“规则引擎”：
- 当某个事件发生（消息到来、定时到点、程序启动）
- 且满足过滤条件
- 就按顺序执行一串 handler（动作）

适合场景：
- 关键词自动回复
- 周期性发言
- 解析冷却时间并动态安排下次触发
- AI 生成回复后做黑名单拦截

## 2. 快速开始（第一次用）

默认目录（`workdir` 默认为 `.signer`）：
- 配置：`<workdir>/automations/<task>/config.json`
- 首个用户的状态保存在 `<workdir>/automations/<task>/state.json`，其他 Telegram 用户使用同目录下的 `state.<user_id>.json`。
- 插件：`<workdir>/handlers/*.py`

### 2.1 从控制台开始

启动 API Server 并连接控制台，打开「配置 → 自动化」（`/console/#/configs/automation`）。

1. 点击「新建」，可从「工作日提醒」「关键词转发」「启动提醒」填入示例，也可以自己添加规则。示例只填写表单，不会启动任务。每条规则使用独立 ID，可展开「规则 ID 与初始变量」查看。
2. 在「什么时候触发」选择触发方式。消息触发器可通过「选对话」「选成员」限定来源。「关键词转发」示例先选来源和转发目标。选择「不限来源对话」时请检查下方过滤条件，避免转发无关消息。
3. 设置消息过滤条件和依次执行的动作。例如匹配“签到结果”后用正则提取积分，再用「发送文本」输出变量。「执行预览」会随表单更新，便于核对目标和动作顺序。
4. 有消息触发器时，点击「模拟消息」。页面根据首个启用的消息触发器预填部分字段，可以改写文本测试命中与未命中的情况。预览只列出符合条件的消息触发器和动作名称，不会执行动作或修改状态。
5. 保存后点击「启动任务」，选择账户。启动触发器会在每次启动或恢复时执行。若要调试，打开「触发记录」查看上次结果和计划时间，再到任务列表打开本次运行日志。

表单可以配置内置动作。自定义 handler 可填写名称和 JSON 参数，Python 文件仍需放在服务端的 `handlers` 目录。
定时触发器可直接选每天、周一至周五、周末或每周某一天，也可以使用自定义 Cron、
固定间隔或由「安排下次触发」动作指定时间。「预览时间」按服务端时区计算未来五个计划时间，不含随机延迟。
定时或启动时发送文本，需要设置动作的目标对话或触发器的默认对话。
切换到 JSON 可编辑全部参数。使用 YAML 时安装 `tg-signer[api,yaml]`，配置文件按 `config.json`、
`config.yaml`、`config.yml` 的顺序读取。新配置用当前编辑格式，已有配置沿用原文件名。
直接保存 YAML 原文能保留注释，表单或 JSON 改写 YAML 时会重新序列化。

多账户使用同一套规则时，变量、定时计划和触发统计按 Telegram 用户 ID 隔离。
旧版 `state.json` 没有用户 ID，第一次成功加载时会将其关联到该用户。若有重要旧状态，升级后请先用原账户单独运行一次。
定时发送时，动作里的 `chat_id` 优先于定时触发器的默认对话。发送目标或时间参数改变后，下次启动会清除旧排期。固定周期任务重新计算时间，仅靠 `schedule_next` 排期的任务会等下一次有效触发。
只改消息内容、用户名大小写或未被使用的默认对话会保留排期。旧版状态没有记录对话，升级后首次启动会记下当前目标。若要换群，请先用原配置启动一次，以便识别后续变化。

### 2.2 用 CLI 生成模板
```sh
tg-signer automation init my_auto
```

### 2.3 编辑配置
默认编辑：`.signer/automations/my_auto/config.json`

如果想用 YAML：
```sh
pip install "tg-signer[yaml]"
# 使用 config.yaml / config.yml 也可被自动识别
```

### 2.4 先校验再运行
```sh
tg-signer automation validate my_auto
tg-signer automation run my_auto
```

如果需要从 Telegram 普通 Folder 发现对话，请先将目标对话手动加入该 Folder，然后运行：

```sh
tg-signer list-folders
tg-signer automation run --from-folder Sign my_auto
# 通过已启动的 API Server 运行同一任务
tg-signer server start automation my_auto --from-folder Sign
```

Folder 可以使用名称或 ID。`--from-folder` 表示从该 Folder 发现对话，指定后不会使用 `--num-of-dialogs`；不支持联系人、机器人、群组或频道等动态规则 Folder。

服务端每次启动任务都会查询显式指定的 Folder，同账号的其他任务不会跳过这一步。
控制台切换账户时仅读取本地 Folder 缓存，点击“刷新”或执行 `tg-signer list-folders`
才会主动查询 Telegram。自动化任务启动时也会更新缓存。同名 Folder 按 ID 区分。
自动化任务找不到指定 Folder 时仍会报错，跳过发现并继续执行的行为只适用于签到。
服务端的任务事件可在控制台的“运行日志 → 任务状态”中查看。授权失效时，请重新登录后再启动任务。
请提前登录并创建任务配置。使用 `ai_reply` 时还需配置 OpenAI，服务端不会提示输入凭据。

## 3. 先理解配置结构（心智模型）
一个规则长这样：

```json
{
  "id": "rule_id",
  "enabled": true,
  "triggers": [{"type": "message", "params": {"chat_id": -100123456}}],
  "filters": {"text_rule": "contains", "text_value": "关键词"},
  "handlers": [{"handler": "send_text", "params": {"text": "自动回复"}}],
  "vars": {}
}
```

字段解释：
- `triggers`: 什么时候触发
- `filters`: 触发后是否继续（可选）
- `handlers`: 真正做什么（按顺序执行）
- `vars`: 规则级变量（可在 handler 之间传值）

## 4. Trigger 写法（推荐）

推荐统一使用 `type + params`：

### 4.1 message 触发
```json
{
  "type": "message",
  "params": {
    "chat_id": -100123456,
    "chat_ids": ["@my_group", -100123456],
    "from_user_ids": [12345678, "@neo", "me"],
    "ignore_sender_chat": false,
    "reply_to_me": false,
    "reply_to_message_id": 100,
    "ignore_case": true
  }
}
```

指定非空的 `from_user_ids` 后只匹配列表中的个人用户。以频道或群组身份发言时，无法核实发送者的个人身份，不会命中该列表。
未限定发送者时，默认接受这类消息。设为 `ignore_sender_chat: true` 可排除它们，包括匿名群管理员的发言。这个选项也可写在规则的 `filters` 或传统监控的 `match_cfgs` 项中。

### 4.2 timer 触发
```json
{
  "type": "timer",
  "id": "timer_1",
  "params": {
    "cron": "0 9 * * *",
    "interval_seconds": 600,
    "random_seconds": 30,
    "chat_id": -100123456
  }
}
```

说明：
- `cron` 与 `interval_seconds` 二选一即可。
- 也可以先不配置两者，后续由 `schedule_next` 动态写入下次触发时间。

### 4.3 startup 触发
```json
{
  "type": "startup",
  "params": {"chat_id": -100123456}
}
```

## 5. Filter 与 Handler

### 5.1 Filter（可选）
- `text_rule`: `exact` | `contains` | `regex` | `all`
- `text_value`: 匹配值
- `chat_id` / `chat_ids` / `from_user_ids`
- `ignore_case`

### 5.2 常用内置 Handler

每个动作可在 `handler` 同级设置 `trigger_type`，值为 `message`（新消息或编辑消息）、`timer`（定时到点）或 `startup`（任务启动）。省略时沿用原行为，每次触发都执行。写在 `params` 内不会限制执行时机。规则命中时，按原顺序执行适用于这次触发的动作，内置动作和自定义 handler 均支持。

- `send_text`: 发文本
- `reply_text`: 回复指定消息
- `extract_regex`: 从文本提取变量
- `random_pick`: 从候选池随机挑选
- `delay`: 延迟执行
- `schedule_next`: 设置下次 timer 触发时间
- `ai_reply`: 调用大模型生成回复
- `blacklist_filter`: 黑名单拦截
- `forward` / `external_forward`: 转发到 Telegram 或外部
- `store_state` / `load_state`: 持久化变量

用 `schedule_next` 从消息安排定时任务时，`params.trigger_id` 要与同一规则中的定时触发器 ID 一致。重命名触发器时也要更新这里的引用。
`from_var_unit` 只决定如何换算变量值。如果变量缺失或无法转成数字，按 `delay_seconds` 或 `delay_minutes` 本身的单位计算默认延迟，再加上偏移量。

常见模板变量：
- `{message.text}`
- `{chat_id}`
- `{now}`
- 你在 `vars` 或 `extract_regex` 中写入的变量

## 6. 直接可用的示例

### 6.1 关键词自动回复
```json
{
  "rules": [
    {
      "id": "auto_reply",
      "enabled": true,
      "triggers": [{"type": "message", "params": {"chat_id": -100123456}}],
      "filters": {"text_rule": "contains", "text_value": "签到"},
      "handlers": [{"handler": "send_text", "params": {"text": "已收到"}}]
    }
  ]
}
```

### 6.2 冷却时间 X + Y（分钟）

打开[完整的动态签到配置](./examples/cooldown.json)，在「配置 → 自动化」导入，或复制到新任务的 `.signer/automations/cooldown/config.json`。

**请使用支持 `trigger_type` 的版本。** `0.11.0b1` 会拒绝示例中的 `ignore_sender_chat`。请勿删除该字段来绕过校验，旧版会忽略动作的触发条件，可能在收到消息时立即发送签到指令。

1. 把两处 `chat_id` 都换成目标群 ID，`@example_bot` 换成机器人用户名，`/checkin` 换成实际指令。调整 `offset_minutes` 设置额外等待时间 Y，示例为 2 分钟。
2. 在「模拟消息」中以该机器人的身份输入「签到成功，5 分钟后才能再次签到」，勾选「回复我的消息」。应只看到「正则提取 → 安排下次触发」。取消勾选后应不再命中。
3. 保存并启动任务，在群里用当前账户**手动发送第一次签到指令**。机器人必须使用 Telegram 的回复功能回复你的消息。示例只处理指定机器人对你的回复，其他人的签到不会改变计划。
4. 消息动作提取 X 并设置 `checkin` 定时器。上例会在收到回复的 7 分钟后发送一次 `/checkin`。下一条有效回复会重新确定时间。若没有新的冷却提示，任务会继续监听，不会按旧值反复发送。

在表单中，「何时执行此动作」对应 `trigger_type`。提取和排期选择「收到或编辑消息」，发送指令选择「定时」。定时器的执行周期选择「由动作安排」，无需配置固定间隔。适配不同的回复格式时，同时修改消息过滤条件和提取正则，避免无关消息沿用上次的变量值。

需要在收到提示时引用原消息，可额外添加 `{"handler":"reply_text","trigger_type":"message","params":{"text":"已记录，冷却时间为 {x} 分钟"}}`，放在提取动作之后。该动作会立即回复机器人，请按需启用。

### 6.3 AI 最近消息 + 黑名单拦截
```json
{
  "rules": [
    {
      "id": "ai_chat_safe",
      "enabled": true,
      "triggers": [{"type": "timer", "params": {"interval_seconds": 600, "chat_id": -100123456}}],
      "handlers": [
        {
          "handler": "ai_reply",
          "params": {
            "prompt": "你是群聊活跃助手，请基于最近消息回复一句自然中文。",
            "recent_limit": 8,
            "store_var": "ai_text"
          }
        },
        {
          "handler": "blacklist_filter",
          "params": {
            "source_var": "ai_text",
            "keywords": ["广告", "引流", "返利"],
            "ignore_case": true
          }
        },
        {"handler": "send_text", "params": {"chat_id": -100123456, "text": "{ai_text}"}}
      ]
    }
  ]
}
```

## 7. Python 插件扩展 handler
在 `<workdir>/handlers/custom.py`：

```python
async def echo(event, ctx, params):
    await ctx.worker.send_message(event.chat_id, params.get("text", "hello"))
    return "continue"

HANDLERS = {"echo": echo}
```

配置中直接使用：

```json
{"handler": "echo", "params": {"text": "hi"}}
```

## 8. 常见问题

1. `validate` 通过但不触发？
- 先确认触发器是否命中（`chat_id`、`from_user_ids`、`reply_to_me`）。
- 再看 `filters` 是否把消息过滤掉了。

2. timer 不执行？
- 若只依赖 `schedule_next`，首次要先有事件把 `next_run_at` 写入状态。
- 可先给 timer 配一个 `interval_seconds`，确保至少触发一次。

3. YAML 读不出来？
- 确认已安装 `pyyaml`：`pip install "tg-signer[yaml]"`。

4. AI 相关 handler 报错？
- 在控制台「设置 → 大模型」保存配置，或设置 `OPENAI_API_KEY`、运行 `tg-signer llm-config`。
