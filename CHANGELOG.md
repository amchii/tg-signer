# Changelog / 版本变动日志

## 版本变动日志

### 0.11.0

从 `0.11.0b1` 升级后，主要有以下变化。

- 监控和自动化设置了发送者白名单时，以频道或群组身份发言的消息不再绕过白名单。未指定发送者时，可开启 `ignore_sender_chat` 过滤这类消息（#108）
- 监控项开启 `reply_to_message` 后，文本、模板和 AI 回复会引用原消息并保留论坛话题。发往其他对话时只发文本（#116）
- 自动化动作可用 `trigger_type` 限定为消息、定时或启动时执行。[动态签到示例](./docs/examples/cooldown.json) 只处理指定机器人对自己的回复，提取冷却分钟数并加上固定延迟，到点后发送一次签到指令（#105）
- 更换定时动作的发送目标后，重启任务会清除旧排期。仅修改消息内容、目标顺序或用户名大小写时保留排期。修复 `schedule_next` 在变量缺失时将默认延迟放大 60 倍的问题
- 修复指定 `--log-dir` 时因当前目录缺少 `logs/` 而无法启动的问题。主日志默认写入指定目录，显式设置的 `--log-file` 优先

从 `0.10.0` 升级时，还请留意以下变化。

- Web 控制台支持中英文切换、配置示例、模拟消息、批量备份和多账户启动。可暂停和恢复持久任务，服务重启后已暂停的任务保持暂停
- 新增签到日历、成功率统计和 CSV 导出。可只重试失败的对话，不改变下一轮计划。重试会从第一个动作开始，可能重复发送部分消息
- 自动化状态按 Telegram 用户隔离。**多账户共用配置时，请先用原账户和原配置单独运行一次**，以保留旧版 `state.json` 的归属和已有排期
- 控制台可发送消息、安排 Telegram 定时消息、查询成员和话题，管理大模型、代理和文件中的 API Token。Docker 镜像 `ghcr.io/amchii/tg-signer:0.11.0` 和 `latest` 均包含 YAML 支持

### 0.11.0b1

- Web 控制台支持中英文切换，改进手机布局。可从示例创建签到、监控和自动化配置，预览执行时间，启动前核对账户和动作
- 三类配置均支持表单和 JSON 编辑、导入导出与批量备份。自动化配置还支持 YAML，直接编辑原文可保留注释。可用模拟消息测试规则匹配，无需发送消息或调用 AI
- 支持多账户批量启动、暂停和恢复持久任务。服务重启后已暂停的任务保持暂停。修改运行中的配置时，可确认重启相关任务以应用更改
- 签到失败后可只重试失败的对话，不改变下一轮计划。重试会从第一个动作开始，可能重复发送消息。新增签到日历、按对话统计的成功率和 CSV 导出
- 控制台新增消息工具，可发送文本和骰子、安排 Telegram 定时消息、查询成员和话题。设置页可管理大模型、代理和文件中的 API Token
- 自动化状态按 Telegram 用户隔离，定时规则变更后重新计算下次执行时间。升级后，旧版 `state.json` 会关联到首次加载它的用户。**多账户共用配置时，请先用原账户单独运行一次**
- 安装预发布版可运行 `pip install -U "tg-signer[api,yaml]==0.11.0b1"`。Docker 镜像 `ghcr.io/amchii/tg-signer:0.11.0b1` 已包含 YAML 支持，`latest` 仍指向稳定版

### 0.10.0

本次正式版与 `0.10.0b2` 功能一致。从 `0.9.3` 升级时请留意以下变化。

- FastAPI 和内置 Web 控制台取代 NiceGUI。安装 `tg-signer[api]` 后运行 `tg-signer serve`，在 `http://127.0.0.1:8080/console/` 登录 Telegram、编辑签到流程、管理任务和查看日志。原有 CLI 仍可独立使用，新增 `tg-signer server` 命令组用于远程管理
- API Server 重启时自动恢复运行中的持久任务，核对 Telegram 用户 ID，并为每次运行单独保存日志。一次性、已停止和已结束的任务不会恢复。自动化规则的 `startup` 触发器会再次执行，可能发送消息
- 普通模式使用 `.session`，`--in-memory` 登录仅在当前进程有效。程序不再自动读写 `.session_string` 文件，已有会话字符串可通过控制台导入或用 `--session-string`、`TG_SESSION_STRING` 提供
- 单次签到按对话报告结果，全部失败时不写入当天的签到记录。指定的 Folder 不存在时，记录警告并按配置中的 `chat_id` 签到，不扫描最近对话
- 默认模型改为 `gpt-6-luna`，图片题和计算题可按动作设置 `prompt`。新增 Server酱 Max 支持（#147）
- Docker 统一使用 `ghcr.io/amchii/tg-signer:0.10.0` 或 `latest`，默认启动 API Server。请去掉旧版 `-webui` 或 `-api` 后缀。长期运行 CLI 任务时可使用 `--no-healthcheck` 关闭 HTTP 健康检查

### 0.10.0b2

- API Server 重启时自动恢复运行中的持久任务，核对 Telegram 用户 ID 并创建独立的运行记录和日志。一次性任务、已手动停止或已结束的任务不会恢复。恢复自动化任务时会再次执行 `startup` 触发器，可能发送消息
- 恢复签到任务时根据最近一次成功记录和 Cron 判断是否到期，避免跨日重启导致提前签到。更新恢复列表失败时记录警告，仍可停止任务和保存历史
- CLI、API Server 和 Web 控制台合并为一个 Docker 镜像 `ghcr.io/amchii/tg-signer:0.10.0b2`，默认启动 API Server。升级时请去掉 `-api` 后缀。运行长期 CLI 任务时可用 `--no-healthcheck` 关闭 HTTP 健康检查
- 默认模型改为 `gpt-6-luna`，图片题和计算题请求不再指定 `temperature`。保留用户已配置的模型和接口地址
- 图片题和计算题支持按动作设置 `prompt`，可在命令行、控制台或 JSON 中配置。留空使用默认提示词，控制台切换这两种题型时保留已填写的内容
- 控制台顶部新增 GitHub 仓库链接

### 0.10.0b1

- 用 FastAPI 和内置 Web 控制台替换 NiceGUI，可选依赖由 `gui` 改为 `api`。运行 `pip install "tg-signer[api]==0.10.0b1"` 安装预发布版，再运行 `tg-signer serve` 并访问 `http://127.0.0.1:8080/console/`。已弃用的 `webgui` 命令会启动新服务
- 新增 `tg-signer server` 命令组，可通过 HTTP 管理签到、监控和自动化任务。控制台和命令行共用 API Token。默认情况下，服务首次启动时会将 Token 写入 `<workdir>/api.token`
- 控制台支持登录 Telegram、导入会话、浏览最近对话和选择论坛话题，可用表单编辑签到动作和执行时间，保存后直接运行
- 任务结束后保留最近 200 次运行记录，每次最多保存 500 条日志。服务重启后可查看历史记录并手动重启持久任务，服务不会自动恢复任务
- 调整 Telegram 会话存储。普通模式使用 `.session`，`--in-memory` 仅在当前进程保留登录。程序不再自动读写 `.session_string` 文件，已有会话字符串仍可通过 `--session-string` 或 `TG_SESSION_STRING` 提供
- 签到时若找不到指定的 Folder，记录警告并继续按配置中的 `chat_id` 执行，不扫描最近对话
- 单次签到按对话报告结果。全部失败或未配置对话时，不写入当天的签到记录，`run-once` 和等待结果的 `server run-once` 返回非零退出码
- 支持 Server酱 Max 的 `scx-` SendKey（#147）
- Docker 镜像后缀由 `-webui` 改为 `-api`。本次预发布提供 `0.10.0b1` 和 `0.10.0b1-api`，仅稳定版更新 `latest` 和 `latest-api`

### 0.9.3

- 修复单个聊天签到失败（例如大模型请求出错）导致整轮签到中断的问题。跳过失败的聊天后继续签到其余聊天，并清理消息等待状态（#146）

### 0.9.2

- 固定依赖 `kurigram==2.2.27`，适配新版事件循环接口，修复登录和任务启动失败的问题（#145）
- 使用 `ForumTopic.name` 输出话题名称，修复登录和查询话题时的字段访问错误
- 修复登出时客户端尚未初始化导致会话无法清理的问题
- 保留省略端口的代理配置，SOCKS4/5 默认使用 `1080`，HTTP 默认使用 `8080`
- 修复计算题答案带引号时无法匹配 InlineKeyboard 按钮的问题（#144）

### 0.9.0
- 新增 `list-folders` 和 `--from-folder`，支持从 Telegram 普通对话 Folder 加载手动添加的对话
- 兼容 Kurigram 同步与异步论坛话题解析接口
- 修复连续动作处理中已消费消息占位导致 `wait_for` 崩溃的问题
- `根据图片选择选项` 动作支持图片与 InlineKeyboard 按钮分离的验证码场景
- 将版本变动日志从 README 移至独立的 `CHANGELOG.md`
- 监控配置支持 `send_text_template`，可将正则捕获结果或消息文本渲染到自动回复内容中
- 修复图片消息中的计算题无法识别 `caption` 的问题
- `回复计算题` 动作在存在 InlineKeyboard 选项时，会将按钮选项传给大模型并点击匹配按钮
- `根据图片选择选项` 动作会将消息文本或 `caption` 作为图片识别问题，并校验大模型返回的选项序号

### 0.8.6
- 支持 Telegram 论坛群组话题 `message_thread_id`
- 登录时可发现群组话题，新增 `list-topics` 用于查询话题 ID
- `send-text`、`send-dice`、`schedule-messages`、签到配置与 WebUI 支持发送到指定话题
- 签到记录迁移到 SQLite，新增 `list-sign-records` 与 `migrate-sign-records`
- 兼容读取旧版 `sign_record.json`，运行任务时可自动导入历史记录
- 发布官方 GHCR 镜像：`ghcr.io/amchii/tg-signer:<tag>` 与 `ghcr.io/amchii/tg-signer:<tag>-webui`
- 改进论坛群组、频道私信等场景下的话题发现与消息发送兼容性

### 0.8.5
- `kurigram>=2.2.19,<2.3.0`
- 单账户多任务时进行并发请求限流

### 0.8.4
- 新增 WebGUI
- 新增 `--log-dir` 选项，更改日志默认目录为 `logs`，warning 和 error 分为单独文件

### 0.8.2
- 支持持久化 OpenAI API 和模型配置
- Python 最小版本要求：3.10
- 支持处理编辑后的消息（如键盘）

### 0.8.0
- 支持单个账号同一进程内同时运行多个任务

### 0.7.6
- fix: 监控多个聊天时消息转发至每个聊天 (#55)

### 0.7.5
- 捕获并记录执行任务期间的所有 RPC 错误
- bump kurigram version to 2.2.7

### 0.7.4
- 执行多个 action 时，支持固定时间间隔
- 通过 `crontab` 配置定时执行时不再限制每日执行一次

### 0.7.2
- 支持将消息转发至外部端点，通过：
  - UDP
  - HTTP
- 将 kurirogram 替换为 kurigram

### 0.7.0
- 支持每个聊天会话按序执行多个动作，动作类型：
  - 发送文本
  - 发送骰子
  - 按文本点击键盘
  - 通过图片选择选项
  - 通过计算题回复

### 0.6.6
- 增加对发送 DICE 消息的支持

### 0.6.5
- 修复使用同一套配置运行多个账号时签到记录共用的问题

### 0.6.4
- 增加对简单计算题的支持
- 改进签到配置和消息处理

### 0.6.3
- 兼容 kurigram 2.1.38 版本的破坏性变更
> Remove coroutine param from run method [a7afa32](https://github.com/KurimuzonAkuma/pyrogram/commit/a7afa32df208333eecdf298b2696a2da507bde95)

### 0.6.2
- 忽略签到时发送消息失败的聊天

### 0.6.1
- 支持点击按钮文本后继续进行图片识别

### 0.6.0
- Signer 支持通过 crontab 定时
- Monitor 匹配规则添加 `all` 支持所有消息
- Monitor 支持匹配到消息后通过 server 酱推送
- Signer 新增 `multi-run` 用于使用一套配置同时运行多个账号

### 0.5.2
- Monitor 支持配置 AI 进行消息回复
- 增加批量配置「Telegram 自带的定时发送消息功能」的功能

### 0.5.1
- 添加 `import` 和 `export` 命令用于导入导出配置

### 0.5.0
- 根据配置的文本点击键盘
- 调用 AI 识别图片点击键盘

## Changelog

### 0.11.0

Changes since `0.11.0b1` include the following.

- Sender allowlists now exclude messages sent as a channel or group. Without an allowlist, enable `ignore_sender_chat` to exclude those messages (#108).
- Enable `reply_to_message` on a monitor to link text, template and AI replies to the original message and keep its forum topic. Messages sent to a different chat omit the reply link (#116).
- Use `trigger_type` to run an action only on messages, timers or startup. The [dynamic check-in example](./docs/examples/cooldown.json) listens for a specific bot's replies to you, adds a fixed delay to the reported cooldown, and sends one command when the timer fires (#105).
- Restarting a task after changing its timer destinations clears the old schedule. Editing message text, reordering destinations or changing username capitalization preserves it. Fixed a bug that multiplied the fallback delay by 60 when a `schedule_next` variable was missing.
- Fixed a startup failure when using `--log-dir` without a local `logs/` directory. The main log now follows `--log-dir` unless you specify `--log-file`.

If you are upgrading from `0.10.0`, the following changes also apply.

- Switch between English and Chinese, start from examples, simulate messages, back up configurations and launch tasks across accounts in the web console. Persistent tasks can be paused and resumed. Paused tasks stay paused across server restarts.
- Explore the check-in calendar, review success rates and export CSV records. Retrying failed chats keeps the next scheduled run. A retry starts at the first action and may resend some messages.
- Automation state is now stored per Telegram user. **If multiple accounts share a configuration, run the original configuration with the original account alone first** to associate the legacy `state.json` with that account and preserve pending runs.
- Use the console to send and schedule Telegram messages, look up members and topics, and manage AI settings, the proxy and file-based API tokens. The Docker images `ghcr.io/amchii/tg-signer:0.11.0` and `latest` include YAML support.

### 0.11.0b1

- Switch between English and Chinese in the web console and use the improved mobile layout. Start with examples for check-ins, monitoring, and automation, preview schedules, and review accounts and actions before running a task.
- Edit all three configuration types in forms or JSON, import and export individual configurations, or back them up together. The raw YAML editor for automation preserves comments. Test rule matches with simulated messages without sending anything or calling AI.
- Launch tasks for multiple accounts, pause and resume persistent tasks, and keep paused tasks paused across server restarts. When saving a configuration, you can restart the affected tasks to apply changes.
- Retry only failed chats without changing the next scheduled check-in. Retries start from the first action and may resend messages. Explore the check-in calendar, review per-chat success rates, and export filtered records as CSV.
- Use the console to send text and dice, schedule Telegram messages, and look up members and topics. Manage AI settings, the proxy, and file-based API tokens in Settings.
- Automation now stores state separately for each Telegram user and recalculates the next run when a schedule changes. The first user to load a legacy `state.json` inherits it. **If several accounts share a configuration, run it with the original account alone first.**
- Install the prerelease with `pip install -U "tg-signer[api,yaml]==0.11.0b1"`. The Docker image `ghcr.io/amchii/tg-signer:0.11.0b1` includes YAML support. The `latest` tag stays on the stable release.

### 0.10.0

This stable release has the same functionality as `0.10.0b2`. The following changes apply when upgrading from `0.9.3`.

- FastAPI and a built-in web console replace NiceGUI. Install `tg-signer[api]`, run `tg-signer serve`, and open `http://127.0.0.1:8080/console/` to sign in to Telegram, edit check-in flows, manage tasks, and view logs. Existing CLI commands still run independently. Use `tg-signer server` for remote management.
- The API Server resumes active persistent tasks on restart, verifies the Telegram user ID, and keeps separate logs for each run. One-shot, stopped, and finished tasks do not resume. Automation `startup` triggers run again and may send messages.
- File sessions use `.session`. With `--in-memory`, sessions last only for the current process. The app no longer reads or writes `.session_string` files automatically. Import existing session strings in the console or supply them via `--session-string` or `TG_SESSION_STRING`.
- One-shot check-ins report per-chat results and skip the daily record if all chats fail. If the selected folder is missing, the task logs a warning and uses the configured chat IDs without scanning recent chats.
- The default model is now `gpt-6-luna`. Image and math questions support a per-action `prompt`. Notifications now support ServerChan Max (#147).
- Use the unified Docker image `ghcr.io/amchii/tg-signer:0.10.0` or `latest` without the old `-webui` or `-api` suffix. The API Server starts by default. For long-running CLI tasks, use `--no-healthcheck` to disable the HTTP health check.

### 0.10.0b2

- Automatically resume active persistent tasks after an API Server restart. Each task verifies the Telegram user ID and starts a new run with its own log. One-shot, manually stopped, and finished tasks stay stopped. Automation `startup` triggers run again and may send messages.
- Use the last successful check-in and the Cron schedule to avoid early check-ins after a restart across midnight. If saving the recovery list fails, warn the user and continue stopping tasks and saving history.
- Ship the CLI, API Server, and web console in one Docker image, `ghcr.io/amchii/tg-signer:0.10.0b2`. Drop the `-api` suffix when upgrading. The API Server starts by default. For long-running CLI tasks, use `--no-healthcheck` to disable the HTTP health check.
- Default to `gpt-6-luna` and omit `temperature` for image and math requests. Existing model and endpoint overrides still apply.
- Set a per-action `prompt` for image and math questions in the CLI, console, or JSON. Leave it blank to use the default. The console keeps the prompt when switching between these two actions.
- Add a GitHub repository link to the console header.

### 0.10.0b1

- Replace NiceGUI with FastAPI and a built-in web console. The `api` extra replaces `gui`. Install the prerelease with `pip install "tg-signer[api]==0.10.0b1"`, run `tg-signer serve`, and open `http://127.0.0.1:8080/console/`. The deprecated `webgui` command now starts the new server.
- Add `tg-signer server` to manage check-in, monitoring, and automation tasks over HTTP. The console and CLI share an API token. By default, the server generates it in `<workdir>/api.token` on first startup.
- Sign in to Telegram, import sessions, browse recent chats, and select forum topics in the console. Edit check-in actions and schedules in a form, then save and run the task.
- Keep the last 200 finished task runs with up to 500 log entries each. After a server restart, you can review past runs and manually relaunch persistent tasks. Tasks never resume automatically.
- Store Telegram sessions in `.session` files by default. With `--in-memory`, sessions last only for the current process. The app no longer reads or writes `.session_string` files automatically. You can still supply a session string via `--session-string` or `TG_SESSION_STRING`.
- If the selected Telegram folder is missing, log a warning and continue checking in using the configured chat IDs without scanning recent chats.
- Report check-in results per chat. If all chats fail or none are configured, skip writing the daily record and return a nonzero exit code from `run-once` and from `server run-once` when waiting for results.
- Support ServerChan Max SendKeys with the `scx-` prefix (#147).
- Switch the Docker image suffix from `-webui` to `-api`. This prerelease provides `0.10.0b1` and `0.10.0b1-api`. Only stable releases update `latest` and `latest-api`.

### 0.9.3

- Fix check-in runs ending early when one chat fails, such as after an AI request error. Skip the failed chat, clear its message wait state, and continue with the remaining chats (#146).

### 0.9.2

- Pin `kurigram==2.2.27` and adapt to its event loop changes to fix login and task startup failures (#145).
- Read topic names from `ForumTopic.name` to fix topic output during login and topic queries.
- Initialize the connected client before logout so session cleanup can complete.
- Preserve proxy URLs without an explicit port by defaulting SOCKS4/5 to `1080` and HTTP to `8080`.
- Fix InlineKeyboard button matching when calculation answers contain surrounding quotes (#144).

### 0.9.0
- Add `list-folders` and `--from-folder` to load manually added chats from regular Telegram folders
- Support both synchronous and asynchronous Kurigram forum topic parsers
- Fix `wait_for` crashes caused by consumed message placeholders during multi-action flows
- Support captcha flows where the image and InlineKeyboard buttons are sent as separate messages for `ChooseOptionByImageAction`
- Move the changelog out of README files and into standalone `CHANGELOG.md`
- Add `send_text_template` support for monitor configs, allowing regex captures or message text to be rendered into automatic replies
- Fix calculation questions in image messages not being detected from `caption`
- When `ReplyByCalculationProblemAction` sees InlineKeyboard options, pass those options to the LLM and click the matching button
- Pass message text or `caption` as the image-recognition question for `ChooseOptionByImageAction`, and validate the returned option index

### 0.8.6
- Support Telegram forum group topics via `message_thread_id`
- Discover group topics during login, and add `list-topics` for querying topic IDs
- `send-text`, `send-dice`, `schedule-messages`, check-in configuration, and WebUI now support sending to a specific topic
- Migrate check-in records to SQLite, and add `list-sign-records` plus `migrate-sign-records`
- Keep compatibility for reading the old `sign_record.json`, and auto-import legacy records when running tasks
- Publish official GHCR images: `ghcr.io/amchii/tg-signer:<tag>` and `ghcr.io/amchii/tg-signer:<tag>-webui`
- Improve compatibility for topic discovery and message delivery in forum groups, channel DMs, and similar scenarios

### 0.8.5
- `kurigram>=2.2.19,<2.3.0`
- Add concurrent request throttling when multiple tasks run under a single account

### 0.8.4
- Add WebGUI
- Add the `--log-dir` option, change the default log directory to `logs`, and split warning and error logs into separate files

### 0.8.2
- Support persistent OpenAI API and model configuration
- Minimum supported Python version is now 3.10
- Support handling edited messages (for example, updated keyboards)

### 0.8.0
- Support running multiple tasks in the same process for a single account

### 0.7.6
- Fix: when monitoring multiple chats, forwarded messages are delivered to each target chat correctly (#55)

### 0.7.5
- Capture and log all RPC errors during task execution
- Bump kurigram to version 2.2.7

### 0.7.4
- Support fixed intervals when executing multiple actions
- Remove the once-per-day limitation when scheduling with `crontab`

### 0.7.2
- Support forwarding messages to external endpoints through:
  - UDP
  - HTTP
- Replace kurirogram with kurigram

### 0.7.0
- Support executing multiple actions sequentially for each chat session. Supported action types:
  - Send text
  - Send dice
  - Click a keyboard button by text
  - Select an option by image
  - Reply to a math question

### 0.6.6
- Add support for sending DICE messages

### 0.6.5
- Fix shared check-in records when multiple accounts run with the same configuration

### 0.6.4
- Add support for simple math questions
- Improve check-in configuration and message handling

### 0.6.3
- Compatible with the breaking change introduced in kurigram 2.1.38
> Remove coroutine param from run method [a7afa32](https://github.com/KurimuzonAkuma/pyrogram/commit/a7afa32df208333eecdf298b2696a2da507bde95)

### 0.6.2
- Ignore chats where sending a check-in message fails

### 0.6.1
- Support continuing with image recognition after clicking a button by text

### 0.6.0
- Add crontab scheduling to Signer
- Add the `all` rule to Monitor for matching all messages
- Add ServerChan push support for Monitor
- Add `multi-run` so multiple accounts can run with one shared configuration

### 0.5.2
- Monitor supports AI-based replies
- Add batch configuration for Telegram's built-in scheduled messages

### 0.5.1
- Add `import` and `export` commands for configuration import/export

### 0.5.0
- Click keyboard buttons based on configured text
- Use AI to recognize images and click keyboard buttons
